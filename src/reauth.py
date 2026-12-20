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
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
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
# What a logged-out `claude -p` answers instead of a reply. Matched only at the
# start of a short reply (or of its bracketed error reason), so a real answer
# that merely quotes one never triggers.
_LOGGED_OUT_STARTS = (
    "not logged in",
    "login expired",
    "login reached its time limit",
    "oauth token has expired",
    "invalid api key · please run /login",
)


# Auth errors that may or may not mean logged out: `claude auth status` decides.
_AUTH_FAILED = ("authentication failed", "failed to authenticate")
# The bridge's own failure reply; its bracketed reason is the CLI's error text,
# which may carry a prefix such as the result subtype ("(success Failed to
# authenticate: this login reached its time limit …)").
_FAILURE_REPLY = "sorry, i encountered an error processing your request."


def looks_logged_out(reply: str) -> bool:
    """True when *reply* is the CLI's own "you are logged out" line."""
    text = (reply or "").strip().lower()
    if len(text) >= 300:
        return False
    if text.startswith(_LOGGED_OUT_STARTS) or any(f"({p}" in text for p in _LOGGED_OUT_STARTS):
        return True
    # Inside the bridge's error reply the phrase may sit anywhere in the reason.
    return text.startswith(_FAILURE_REPLY) and any(p in text for p in _LOGGED_OUT_STARTS)


def _auth_failed(reply: str) -> bool:
    text = (reply or "").lower()
    return len(text) < 300 and any(p in text for p in _AUTH_FAILED)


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


async def logged_in() -> bool:
    """`claude auth status` exits 0 when logged in, 1 when not."""
    try:
        proc = await asyncio.create_subprocess_exec(
            CLAUDE_BIN, "auth", "status",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        return await asyncio.wait_for(proc.wait(), 30) == 0
    except (OSError, asyncio.TimeoutError) as exc:
        logger.warning("claude auth status failed: %s", exc)
        return False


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
        """Hook for a finished run: start a flow when its reply says logged out."""
        try:
            if not looks_logged_out(reply):
                # The bridge's own "authentication failed" error reply: ask the CLI.
                if not _auth_failed(reply) or await logged_in():
                    return
            if self._flow is not None and self._flow.thread_ts != thread_ts:
                return      # one notice is enough; don't nag every failing thread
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
