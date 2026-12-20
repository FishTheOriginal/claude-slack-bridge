"""
reauth.py — re-authenticate the Claude CLI from Slack, with no server access.

Purely mechanical (no model call — the CLI is logged out, so there is none to
make). The daemon starts ``claude auth login``, which prints a sign-in link whose
page shows a code instead of redirecting to localhost, and then waits on stdin.
The link goes to the Slack thread; the next code-looking reply there is written
to the waiting process. A rejected code or a dead process gets a fresh link (each
link and its code only work with the process that printed them).

Env (read on every use, so a live SECURITY_* reload applies):

SECURITY_REAUTH_USERS     Comma-separated Slack user IDs that may re-authenticate.
                          Empty/unset (default) = everyone who may use the bot.
REAUTH_TIMEOUT_SECONDS    How long a link waits for its code (default 600).
"""

import asyncio
import json
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

CLAUDE_BIN = "claude"
COMMAND = "reauth"
MAX_ATTEMPTS = 3          # links posted per flow before the user must ask again
URL_WAIT_SECONDS = 30     # for the CLI to print its link
EXIT_WAIT_SECONDS = 60    # for the CLI to exchange the code and exit

_URL_RE = re.compile(r"https://\S+/oauth/authorize\?\S+")
_CODE_RE = re.compile(r"[\w\-.~#+/=]{20,}")
_MENTION_RE = re.compile(r"<@[A-Z0-9]+>")
# How the CLI says its login is over. A login can end many ways (never signed
# in, expired, hit its time limit, revoked, not accepted) and the CLI words each
# differently in different places, so these are the stable fragments rather than
# whole lines.
_LOGGED_OUT = (
    "not logged in",
    "login expired",
    "session expired",
    "login reached its time limit",         # "Login reached its time limit · …"
    "this login reached its time limit",    # "Failed to authenticate: this login …"
    "token has expired",
    "token revoked",
    "token has been revoked",
    "sign-in was not accepted",
    "please run /login",
    "run /login to sign in",
    "claude auth login",
    "log in again",
    "sign in again",
)
# Auth trouble that may or may not mean logged out: `claude auth status` decides,
# and when it still says logged in (it cannot see a revoked token) the thread
# gets a one-line pointer at the `reauth` command instead of a link.
_AUTH_TROUBLE = (
    "authentication failed", "failed to authenticate", "authentication_error",
    "unauthorized", "/login", " 401",
)
# The bridge's own failure reply. Its bracketed reason is the CLI's error text
# (never the model's), possibly after the result subtype: "(success Failed to
# authenticate: this login reached its time limit …)".
_FAILURE_REPLY = "sorry, i encountered an error processing your request."
_MAX_NOTICE = 300       # a longer reply is an answer, not the CLI's error line
# What may precede a fragment at the start of a plain reply.
_OPENERS = ("failed to authenticate: ", "failed to authenticate. ", "api error: ",
            "invalid api key · ", "your ", "oauth ", "access ")


def _login_state(reply: str) -> "str | None":
    """"out" = the CLI said its login is over, "maybe" = auth trouble, else None.

    In the bridge's failure reply the fragments count anywhere. A plain reply
    could be Claude's own words, so there it must be short and open with one
    (after an optional opener such as "Failed to authenticate:").
    """
    text = (reply or "").strip().lower().replace("`", "")
    if text.startswith(_FAILURE_REPLY):
        if any(p in text for p in _LOGGED_OUT):
            return "out"
        return "maybe" if any(p in text for p in _AUTH_TROUBLE) else None
    if len(text) >= _MAX_NOTICE:
        return None
    head = text
    for opener in _OPENERS:
        head = head.removeprefix(opener)
    if head.startswith(_LOGGED_OUT):
        return "out"
    return "maybe" if text.startswith(_AUTH_TROUBLE[:2]) else None


def looks_logged_out(reply: str) -> bool:
    """True when *reply* is the CLI saying its login is over."""
    return _login_state(reply) == "out"


def allowed_users() -> frozenset[str]:
    raw = os.environ.get("SECURITY_REAUTH_USERS", "")
    return frozenset(p.strip() for p in raw.split(",") if p.strip())


def may_reauth(user_id: str) -> bool:
    """Empty list = everyone (who already passed the bot's access control)."""
    users = allowed_users()
    return not users or user_id in users


def _timeout() -> float:
    try:
        return float(os.environ.get("REAUTH_TIMEOUT_SECONDS", "600"))
    except ValueError:
        return 600.0


def clean_code(text: str) -> str:
    """Strip the Slack dressing from a pasted code: mentions, backticks, <>, spaces."""
    text = _MENTION_RE.sub("", text or "")
    return re.sub(r"[\s`*<>]", "", text)


def is_code(text: str) -> bool:
    return bool(_CODE_RE.fullmatch(clean_code(text)))


def _past(stamp: Any) -> bool:
    """True when the ISO time *stamp* (`loginExpiresAt`) has passed."""
    if not isinstance(stamp, str) or not stamp:
        return False
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when <= datetime.now(timezone.utc)


async def logged_in() -> bool:
    """Ask `claude auth status`: it exits 0 when logged in, 1 when not.

    A stored login may be past its time limit, so the `loginExpiresAt` it
    prints is checked as well.
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            CLAUDE_BIN, "auth", "status",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), 30)
    except (OSError, asyncio.TimeoutError) as exc:
        logger.warning("claude auth status failed: %s", exc)
        return False
    if proc.returncode != 0:
        return False
    try:
        status = json.loads(out.decode(errors="replace"))
    except ValueError:
        return True         # no JSON to refine the exit code with
    if not isinstance(status, dict):
        return True
    return status.get("loggedIn") is not False and not _past(status.get("loginExpiresAt"))


@dataclass
class _Flow:
    channel: str
    thread_ts: str
    attempts: int = 0
    proc: Any = None
    output: list[str] = field(default_factory=list)
    reader: "asyncio.Task | None" = None
    expiry: "asyncio.Task | None" = None
    busy: bool = False      # a code is being exchanged


class ReauthManager:
    """One login flow at a time — the login is machine-wide, not per thread."""

    def __init__(self, slack_client: Any) -> None:
        self._client = slack_client
        self._flow: "_Flow | None" = None
        self._lock = asyncio.Lock()
        self._last_event = ""   # Slack sends a mention twice (message + app_mention)
        self._hinted: set[str] = set()  # threads already pointed at the command

    @property
    def pending_thread(self) -> "str | None":
        return self._flow.thread_ts if self._flow else None

    # ---- entry points -------------------------------------------------

    async def maybe_handle(
        self, channel: str, thread_ts: str, user_id: str, text: str,
        *, event_ts: str = "", top_level: bool = False,
    ) -> bool:
        """Consume a Slack message that belongs to re-auth. True = handled.

        A top-level message counts only when it @-mentions the bot, like any
        other top-level message; a thread reply needs no mention.
        """
        try:
            return await self._maybe_handle(channel, thread_ts, user_id, text,
                                            event_ts=event_ts, top_level=top_level)
        except Exception as exc:
            # Re-auth must never take message handling down with it.
            logger.error("Re-auth handling failed for %s: %s", thread_ts, exc)
            return False

    async def _maybe_handle(
        self, channel: str, thread_ts: str, user_id: str, text: str,
        *, event_ts: str, top_level: bool,
    ) -> bool:
        word = _MENTION_RE.sub("", text or "").strip().lower()
        flow = self._flow
        in_flow = flow is not None and flow.thread_ts == thread_ts
        if top_level and not _MENTION_RE.search(text or ""):
            return False
        if word != COMMAND and not (in_flow and (word == "cancel" or is_code(text))):
            return False
        if event_ts and event_ts == self._last_event:
            return True     # the same message, delivered as a second event
        self._last_event = event_ts
        if not may_reauth(user_id):
            await self._say(channel, thread_ts,
                            "🔒 You are not allowed to re-authenticate this bot.")
            return True
        if word == COMMAND:
            await self.start(channel, thread_ts, move=True)
        elif word == "cancel":
            await self._end()
            await self._say(channel, thread_ts, "Re-auth cancelled.")
        else:
            await self._submit(flow, clean_code(text))
        return True

    async def start(self, channel: str, thread_ts: str, *, move: bool = False) -> None:
        """Begin a flow in this thread, or point at the one already waiting.

        *move* (the explicit command) takes over a flow waiting in another thread.
        """
        async with self._lock:
            flow = self._flow
            if flow is not None and flow.thread_ts != thread_ts and not move:
                await self._say(
                    channel, thread_ts,
                    "🔑 Claude is logged out. A sign-in link is already waiting in "
                    f"another thread; reply `{COMMAND}` here to move it to this one.",
                )
                return
            if flow is not None and flow.busy:
                return
            await self._end()
            self._flow = _Flow(channel, thread_ts)
            await self._post_link(self._flow)

    async def start_if_logged_out(self, channel: str, thread_ts: str, reply: str) -> None:
        """Hook for a finished run: offer the sign-in when its reply says logged out."""
        try:
            state = _login_state(reply)
            if state is None:
                return
            logger.info("Thread %s: reply reports a login problem (%s).", thread_ts, state)
            if state == "maybe" and await logged_in():
                # The CLI still holds a login; it may be dead all the same.
                if thread_ts not in self._hinted:
                    self._hinted.add(thread_ts)
                    await self._say(
                        channel, thread_ts,
                        "🔑 If Claude's login on the server has ended, reply "
                        f"`{COMMAND}` here for a sign-in link.")
                return
            flow = self._flow
            if flow is not None and flow.thread_ts != thread_ts:
                return      # one notice is enough; don't nag every failing thread
            if flow is not None and flow.proc is not None and flow.proc.returncode is None:
                # A link is already waiting here: a new one would kill it under
                # a user who is halfway through signing in.
                await self._say(
                    channel, thread_ts,
                    "🔑 Claude is still logged out. The sign-in link above is waiting "
                    f"for its code; reply `{COMMAND}` for a new link.")
                return
            await self.start(channel, thread_ts)
        except Exception as exc:
            logger.error("Could not start re-auth for %s: %s", thread_ts, exc)

    # ---- the flow -----------------------------------------------------

    async def _post_link(self, flow: _Flow) -> None:
        """Spawn `claude auth login`, post its link, arm the expiry timer."""
        flow.attempts += 1
        url = await self._spawn(flow)
        if url is None:
            tail = self._tail(flow)
            await self._end()
            await self._say(flow.channel, flow.thread_ts,
                            "⚠️ Could not start the Claude sign-in"
                            + (f": {tail}" if tail else ".")
                            + f" Reply `{COMMAND}` to try again.")
            return
        minutes = max(1, round(_timeout() / 60))
        await self._say(
            flow.channel, flow.thread_ts,
            "🔑 *Claude is logged out.* To sign it in again:\n"
            f"1. Open <{url}|this sign-in link> and approve.\n"
            "2. Reply in this thread with the code the page shows — just the code.\n"
            "Only this link's code works here, not one from a sign-in started elsewhere.\n"
            f"The link waits {minutes} min. Reply `cancel` to stop.",
        )
        flow.expiry = asyncio.create_task(self._expire(flow))

    async def _spawn(self, flow: _Flow) -> "str | None":
        try:
            # The CLI does not exit when its stdin closes, so a daemon that dies
            # mid-flow would leave it waiting forever: coreutils `timeout` ends
            # it regardless (and forwards our SIGTERM to it).
            cmd = [CLAUDE_BIN, "auth", "login"]
            guard = shutil.which("timeout")
            if guard:
                cmd = [guard, str(int(_timeout() + EXIT_WAIT_SECONDS + 60))] + cmd
            flow.proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except OSError as exc:
            flow.output.append(str(exc))
            return None
        flow.output = []
        found: asyncio.Future = asyncio.get_running_loop().create_future()

        async def read() -> None:
            # The prompt line has no newline, so read chunks, not lines.
            buf = ""
            while True:
                chunk = await flow.proc.stdout.read(4096)
                if not chunk:
                    break
                buf += chunk.decode(errors="replace")
                flow.output.append(chunk.decode(errors="replace"))
                m = _URL_RE.search(buf)
                # A chunk can end mid-link: wait for the whitespace after it.
                if m and not found.done() and m.end() < len(buf):
                    found.set_result(m.group(0))
            if not found.done():
                found.set_result(None)

        flow.reader = asyncio.create_task(read())
        try:
            return await asyncio.wait_for(asyncio.shield(found), URL_WAIT_SECONDS)
        except asyncio.TimeoutError:
            return None

    async def _submit(self, flow: _Flow, code: str) -> None:
        """Feed the code to the waiting CLI; on rejection post a fresh link."""
        if flow.busy:
            return
        flow.busy = True
        try:
            if flow.expiry:
                flow.expiry.cancel()
            proc = flow.proc
            ok = False
            if proc is not None and proc.returncode is None:
                flow.output = []
                try:
                    proc.stdin.write(code.encode() + b"\n")
                    await proc.stdin.drain()
                    rc = await asyncio.wait_for(proc.wait(), EXIT_WAIT_SECONDS)
                    if flow.reader:
                        await asyncio.wait({flow.reader}, timeout=5)
                    ok = rc == 0 and await logged_in()
                except (OSError, asyncio.TimeoutError) as exc:
                    logger.warning("Re-auth code exchange failed: %s", exc)
            if ok:
                logger.info("Claude CLI re-authenticated from Slack thread %s.", flow.thread_ts)
                self._hinted.clear()
                await self._end()
                await self._say(flow.channel, flow.thread_ts,
                                "✅ Claude is signed in again. Send your message again.")
                return
            reason = self._tail(flow) or "the sign-in did not complete"
            self._kill(flow)
            if flow.attempts >= MAX_ATTEMPTS:
                await self._end()
                await self._say(flow.channel, flow.thread_ts,
                                f"❌ Sign-in failed: {reason}\nReply `{COMMAND}` to start over.")
                return
            await self._say(flow.channel, flow.thread_ts,
                            f"❌ Sign-in failed: {reason}\nHere is a new link:")
            await self._post_link(flow)
        finally:
            flow.busy = False

    async def _expire(self, flow: _Flow) -> None:
        await asyncio.sleep(_timeout())
        if self._flow is flow and not flow.busy:
            flow.expiry = None
            await self._end()
            await self._say(flow.channel, flow.thread_ts,
                            f"⌛ The sign-in link expired. Reply `{COMMAND}` for a new one.")

    # ---- helpers ------------------------------------------------------

    @staticmethod
    def _tail(flow: _Flow) -> str:
        """The CLI's last meaningful output line (e.g. "Login failed: …"), no link."""
        text = "".join(flow.output)
        text = text.split("Paste code here if prompted >")[-1]
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        lines = [ln for ln in lines if not _URL_RE.search(ln)]
        return lines[-1][:300] if lines else ""

    @staticmethod
    def _kill(flow: _Flow) -> None:
        proc = flow.proc
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()    # not kill: `timeout` must pass it on
            except ProcessLookupError:
                pass
        if flow.reader:
            flow.reader.cancel()
        flow.proc = flow.reader = None

    async def _end(self) -> None:
        flow, self._flow = self._flow, None
        if flow is None:
            return
        if flow.expiry and flow.expiry is not asyncio.current_task():
            flow.expiry.cancel()
        self._kill(flow)

    async def _say(self, channel: str, thread_ts: str, text: str) -> None:
        try:
            await self._client.chat_postMessage(
                channel=channel, thread_ts=thread_ts, text=text,
                unfurl_links=False, unfurl_media=False,
            )
        except Exception as exc:
            logger.warning("Failed to post re-auth message to %s: %s", thread_ts, exc)
