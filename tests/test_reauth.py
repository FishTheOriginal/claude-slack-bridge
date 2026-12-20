"""Unit tests for src/reauth.py — re-authenticating the Claude CLI from Slack.

The CLI is a fake shell script speaking the real one's protocol: print a
sign-in link and a newline-less prompt, read one line, exit 0 or 1.
"""

import asyncio
import os
import stat

import pytest

import reauth
from claude_handler import _RUN_FAILURE_PREFIX, _classify_run_error
from reauth import ReauthManager

GOOD = "goodcode1234567890#state1234567890"
URL = "https://claude.com/cai/oauth/authorize?code=true&state=abc"

FAKE_CLI = f"""#!/bin/sh
if [ "$2" = "status" ]; then [ -f "$FAKE_DIR/in" ]; exit $?; fi
echo x >> "$FAKE_DIR/spawned"
echo "Opening browser to sign in…"
echo "If the browser didn't open, visit: {URL}"
printf "Paste code here if prompted > "
read code
if [ "$code" = "{GOOD}" ]; then touch "$FAKE_DIR/in"; echo "Login successful."; exit 0; fi
echo "Login failed: That code wasn't accepted."
exit 1
"""


# What the bot posted on 2026-12-20 when the login hit its time limit.
TIME_LIMIT_REPLY = (
    "Sorry, I encountered an error processing your request. (success Failed to "
    "authenticate: this login reached its time limit and cannot be renewed. Run "
    "claude auth login to sign in again, or use claude setup-token…)")


class FakeClient:
    def __init__(self):
        self.posted = []

    async def chat_postMessage(self, **kw):
        self.posted.append(kw)
        return {"ok": True}

    def texts(self):
        return [p["text"] for p in self.posted]


@pytest.fixture
def mgr(tmp_path, monkeypatch):
    cli = tmp_path / "claude"
    cli.write_text(FAKE_CLI)
    cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FAKE_DIR", str(tmp_path))
    monkeypatch.setattr(reauth, "CLAUDE_BIN", str(cli))
    monkeypatch.delenv("SECURITY_REAUTH_USERS", raising=False)
    monkeypatch.delenv("REAUTH_TIMEOUT_SECONDS", raising=False)
    m = ReauthManager(FakeClient())
    m.tmp = tmp_path
    return m


def spawned(m):
    f = m.tmp / "spawned"
    return len(f.read_text().split()) if f.exists() else 0


def run(coro):
    return asyncio.run(coro)


class TestPureHelpers:
    def test_logged_out_lines(self):
        assert reauth.looks_logged_out("Not logged in · Please run /login")
        assert reauth.looks_logged_out("  Login expired · Please run /login\n")
        assert not reauth.looks_logged_out("Sure! Here's the fix.")
        assert reauth.looks_logged_out(
            "Sorry, I encountered an error processing your request. (Not logged in · Please run /login)")
        # The reason may follow the result subtype and say "this login …".
        assert reauth.looks_logged_out(
            "Sorry, I encountered an error processing your request. (success Failed to "
            "authenticate: this login reached its time limit and cannot be renewed. Run "
            "claude auth login to sign in again, or use claude setup-token…)")
        assert reauth.looks_logged_out(TIME_LIMIT_REPLY)
        assert reauth.looks_logged_out("Invalid API key · Please run /login")
        # A real answer that quotes the line, or a long one, never triggers.
        assert not reauth.looks_logged_out("The CLI printed: Not logged in")
        assert not reauth.looks_logged_out("Not logged in" + " x" * 200)
        assert not reauth.looks_logged_out("Run `claude auth login` on the server, then /login.")

    @pytest.mark.parametrize("line", [
        # Every way CLI 2.1.352 words an ended login.
        "Not logged in · Please run /login",
        "Not logged in · Run /status for details",
        "Login expired · Please run /login",
        "Login expired · Sign in again to continue",
        "Login expired · Run /login to sign in again, or re-authenticate your Anthropic profile",
        "Login reached its time limit · Please run /login",
        "Failed to authenticate: this login reached its time limit · Sign in again to continue",
        "Failed to authenticate: this login reached its time limit and cannot be renewed. "
        "Run `claude auth login` to sign in again, or use `claude setup-token` and set "
        "CLAUDE_CODE_OAUTH_TOKEN for unattended jobs",
        "Failed to authenticate: OAuth token revoked. Log in again.",
        "OAuth token revoked · Please run /login",
        "OAuth access token has been revoked",
        "OAuth token has expired",
        "Session expired. Please run /login to sign in again.",
        "Your sign-in was not accepted. Run `claude auth login` (or /login in a local session), then try again.",
    ])
    def test_every_ended_login_wording(self, line):
        assert reauth.looks_logged_out(line)                    # the reply itself (rc 0)
        # … and as the bridge words a failed run: subtype + result text, clipped.
        reason = _classify_run_error(["success " + line])
        assert reauth.looks_logged_out(f"{_RUN_FAILURE_PREFIX} ({reason})"), reason

    def test_other_failures_are_not_login_trouble(self):
        for reason in ("rate limited — try again shortly",
                       "Claude usage limit reached — try again later or check the plan",
                       "a network problem — try again"):
            assert reauth._login_state(
                f"Sorry, I encountered an error processing your request. ({reason})") is None
        assert reauth._login_state("Sorry, I encountered an error processing your request.") is None

    def test_clean_code_strips_slack_dressing(self):
        assert reauth.clean_code(f" `{GOOD}` \n") == GOOD
        assert reauth.clean_code(f"<@U0BOT> *{GOOD}*") == GOOD

    def test_is_code(self):
        assert reauth.is_code(GOOD)
        assert not reauth.is_code("what is this link?")
        assert not reauth.is_code("ok")

    def test_allowlist_defaults_to_everyone(self, monkeypatch):
        monkeypatch.delenv("SECURITY_REAUTH_USERS", raising=False)
        assert reauth.may_reauth("U1")
        monkeypatch.setenv("SECURITY_REAUTH_USERS", " U1, U2 ,")
        assert reauth.may_reauth("U2") and not reauth.may_reauth("U3")


class TestFlow:
    def test_logged_out_reply_posts_link_then_code_signs_in(self, mgr):
        async def go():
            await mgr.start_if_logged_out("C1", "T1", "Not logged in · Please run /login")
            assert URL in mgr._client.texts()[-1] and mgr.pending_thread == "T1"
            assert await mgr.maybe_handle("C1", "T1", "U1", f"`{GOOD}`", event_ts="2")
            assert mgr._client.texts()[-1].startswith("✅")
            assert mgr.pending_thread is None and await reauth.logged_in()
        run(go())

    def test_normal_reply_starts_nothing(self, mgr):
        async def go():
            await mgr.start_if_logged_out("C1", "T1", "Done, tests pass.")
            assert not mgr._client.posted and spawned(mgr) == 0
        run(go())

    def test_bad_code_gets_a_fresh_link_then_gives_up(self, mgr):
        async def go():
            await mgr.start("C1", "T1")
            for i in range(reauth.MAX_ATTEMPTS):
                assert await mgr.maybe_handle("C1", "T1", "U1", "wrongcode" * 4, event_ts=str(i))
            texts = mgr._client.texts()
            assert sum(URL in t for t in texts) == reauth.MAX_ATTEMPTS == spawned(mgr)
            assert "wasn't accepted" in texts[-1] and "`reauth`" in texts[-1]
            assert mgr.pending_thread is None
        run(go())

    def test_chatter_in_the_thread_is_not_a_code(self, mgr):
        async def go():
            await mgr.start("C1", "T1")
            assert not await mgr.maybe_handle("C1", "T1", "U1", "which page do I open?")
            assert mgr.pending_thread == "T1"
            await mgr._end()
        run(go())

    def test_code_outside_the_waiting_thread_is_ignored(self, mgr):
        async def go():
            await mgr.start("C1", "T1")
            assert not await mgr.maybe_handle("C1", "T2", "U1", GOOD)
            assert not await mgr.maybe_handle("C1", "T9", "U1", GOOD)
            await mgr._end()
        run(go())

    def test_disallowed_user_is_refused(self, mgr, monkeypatch):
        monkeypatch.setenv("SECURITY_REAUTH_USERS", "UADMIN")
        async def go():
            await mgr.start("C1", "T1")
            assert await mgr.maybe_handle("C1", "T1", "U1", GOOD, event_ts="1")
            assert mgr._client.texts()[-1].startswith("🔒") and not await reauth.logged_in()
            assert await mgr.maybe_handle("C1", "T1", "UADMIN", GOOD, event_ts="2")
            assert await reauth.logged_in()
        run(go())

    def test_command_needs_a_mention_at_top_level_only(self, mgr):
        async def go():
            assert not await mgr.maybe_handle("C1", "T1", "U1", "reauth", top_level=True)
            assert await mgr.maybe_handle("C1", "T1", "U1", "<@U0BOT> reauth", event_ts="1", top_level=True)
            assert await mgr.maybe_handle("C1", "T1", "U1", "Reauth", event_ts="2")
            await mgr._end()
        run(go())

    def test_duplicate_event_does_not_start_twice(self, mgr):
        async def go():
            for _ in range(2):   # message + app_mention carry the same ts
                assert await mgr.maybe_handle("C1", "T1", "U1", "<@U0BOT> reauth", event_ts="5", top_level=True)
            assert spawned(mgr) == 1
            await mgr._end()
        run(go())

    def test_second_thread_is_pointed_at_the_first_and_command_moves_it(self, mgr):
        async def go():
            await mgr.start_if_logged_out("C1", "T1", "Not logged in · Please run /login")
            await mgr.start_if_logged_out("C1", "T2", "Not logged in · Please run /login")
            assert spawned(mgr) == 1 and len(mgr._client.posted) == 1   # no nagging
            assert await mgr.maybe_handle("C1", "T2", "U1", "reauth", event_ts="1")
            assert mgr.pending_thread == "T2" and spawned(mgr) == 2
            await mgr._end()
        run(go())

    def test_cancel_and_expiry_kill_the_process(self, mgr, monkeypatch):
        async def go():
            await mgr.start("C1", "T1")
            proc = mgr._flow.proc
            assert await mgr.maybe_handle("C1", "T1", "U1", "cancel", event_ts="1")
            await proc.wait()
            assert mgr.pending_thread is None
            monkeypatch.setenv("REAUTH_TIMEOUT_SECONDS", "0.1")
            await mgr.start("C1", "T1")
            proc = mgr._flow.proc
            await asyncio.sleep(0.4)
            await proc.wait()
            assert mgr.pending_thread is None and mgr._client.texts()[-1].startswith("⌛")
        run(go())

    def test_a_broken_flow_never_raises_into_message_handling(self, mgr, monkeypatch):
        async def boom(*a, **k):
            raise RuntimeError("boom")
        monkeypatch.setattr(mgr, "start", boom)
        async def go():
            assert not await mgr.maybe_handle("C1", "T1", "U1", "reauth", event_ts="1")
            await mgr.start_if_logged_out("C1", "T1", "Not logged in · Please run /login")
        run(go())

    def test_missing_cli_reports_instead_of_hanging(self, mgr, monkeypatch):
        monkeypatch.setattr(reauth, "CLAUDE_BIN", "/nonexistent/claude")
        async def go():
            await mgr.start("C1", "T1")
            assert mgr._client.texts()[-1].startswith("⚠️") and mgr.pending_thread is None
        run(go())

    def test_auth_trouble_asks_the_cli_then_links_or_hints(self, mgr):
        errs = [
            "Sorry, I encountered an error processing your request. (success Failed to authenticate: invalid token)",
            "Sorry, I encountered an error processing your request. (authentication failed — check the API key)",
            'Failed to authenticate. API Error: 401 {"type":"error","error":{"type":"authentication_error"}}',
            # How a failed run words "Invalid API key · Please run /login".
            "Sorry, I encountered an error processing your request. (%s)"
            % _classify_run_error(["success Invalid API key · Please run /login"]),
        ]
        async def go():
            for err in errs:
                await mgr.start_if_logged_out("C1", "T1", err)     # CLI says logged out
                assert mgr.pending_thread == "T1", err
                await mgr._end()
            (mgr.tmp / "in").touch()                                # CLI says logged in
            before = len(mgr._client.posted)
            for err in errs:
                await mgr.start_if_logged_out("C1", "T3", err)
            # No link (the stored login may be fine), one pointer at the command.
            assert mgr.pending_thread is None
            assert len(mgr._client.posted) == before + 1
            assert "`reauth`" in mgr._client.texts()[-1] and URL not in mgr._client.texts()[-1]
        run(go())

    def test_stored_login_does_not_veto_a_clear_logged_out_line(self, mgr):
        """A login that hit its time limit or was revoked can still be stored,
        so `claude auth status` is not asked when the line is clear."""
        (mgr.tmp / "in").touch()
        async def go():
            await mgr.start_if_logged_out("C1", "T1", TIME_LIMIT_REPLY)
            assert mgr.pending_thread == "T1" and URL in mgr._client.texts()[-1]
            await mgr._end()
        run(go())

    def test_failing_again_in_the_waiting_thread_keeps_its_link(self, mgr):
        async def go():
            await mgr.start_if_logged_out("C1", "T1", TIME_LIMIT_REPLY)
            proc = mgr._flow.proc
            await mgr.start_if_logged_out("C1", "T1", TIME_LIMIT_REPLY)   # e.g. a pasted link
            assert spawned(mgr) == 1 and mgr._flow.proc is proc
            assert "still logged out" in mgr._client.texts()[-1]
            assert await mgr.maybe_handle("C1", "T1", "U1", GOOD, event_ts="2")
            assert mgr._client.texts()[-1].startswith("✅")
        run(go())


class TestAuthStatus:
    """`claude auth status` prints JSON; a login past loginExpiresAt is over."""

    def _cli(self, mgr, monkeypatch, body, rc=0):
        cli = mgr.tmp / "status-cli"
        cli.write_text(f"#!/bin/sh\ncat <<'EOF'\n{body}\nEOF\nexit {rc}\n")
        cli.chmod(0o755)
        monkeypatch.setattr(reauth, "CLAUDE_BIN", str(cli))

    @pytest.mark.parametrize("body, rc, expected", [
        ('{"loggedIn": true, "loginExpiresAt": "2999-01-18T21:25:12.378Z"}', 0, True),
        ('{"loggedIn": true, "loginExpiresAt": null}', 0, True),
        ('{"loggedIn": true, "loginExpiresAt": "2020-01-18T21:25:12.378Z"}', 0, False),
        ('{"loggedIn": false, "loginExpiresAt": null}', 1, False),
        ('{"loggedIn": false}', 0, False),
        ('Logged in as someone', 0, True),          # an older CLI: exit code only
        ('{"loggedIn": true, "loginExpiresAt": "soon"}', 0, True),
    ])
    def test_logged_in(self, mgr, monkeypatch, body, rc, expected):
        self._cli(mgr, monkeypatch, body, rc)
        assert run(reauth.logged_in()) is expected
