"""Picks are honoured only in a message that @-mentions the bot (claude_handler)."""

import asyncio
import json

import claude_handler
import session_store
from claude_handler import _MENTION_TO_PICK, _PICKS_ALLOWED_NOTE
from test_model_switch import env, make, with_thread  # noqa: F401  (env is a fixture)

ALLOWED = "\n\n" + _PICKS_ALLOWED_NOTE
FAIL = "Sorry, I encountered an error processing your request."


class TestAllowedNote:
    def test_mentioned_prompt_ends_with_the_note_on_every_path(self, tmp_path, env):
        h = make(tmp_path, env, replies=["a", "b", "c"])
        asyncio.run(h.handle_message("C1", "T1", "hi", mentioned=True))
        assert h.runs[0]["prompt"] == "hi" + ALLOWED
        with_thread(h, tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "more", mentioned=True))
        assert h.runs[1]["prompt"] == "more" + ALLOWED
        h._thread_config["T9"] = (str(tmp_path), None)            # no session -> scrape path
        asyncio.run(h.handle_thread_reply("C1", "T9", "x", mentioned=True))
        assert h.runs[2]["prompt"].startswith("The following is a Slack conversation")
        assert h.runs[2]["prompt"].endswith(ALLOWED)

    def test_note_comes_after_the_attachment_note(self, tmp_path, env):
        h = make(tmp_path, env, replies=["a"])
        asyncio.run(h.handle_message("C1", "T1", "hi", files=[("/tmp/x.png", "image/png")]))
        assert h.runs[0]["prompt"] == "hi\n\n[User attached: /tmp/x.png (image/png)]" + ALLOWED

    def test_unmentioned_prompt_has_no_note(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["a"]), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "hi", mentioned=False))
        assert h.runs[0]["prompt"] == "hi"

    def test_mentioned_is_the_default(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["a"]), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "hi"))
        assert h.runs[0]["prompt"] == "hi" + ALLOWED

    def test_rerun_prompt_keeps_the_note_last(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread xhigh", "ok"]), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "go", mentioned=True))
        assert h.runs[1]["prompt"].startswith(
            "go\n\n[Bridge: the pick is saved; this session runs on the default model at xhigh effort.")
        assert h.runs[1]["prompt"].endswith(ALLOWED)


class TestUnmentionedPicks:
    def test_markers_are_dropped_not_applied_and_noted_once(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@model thread fable\n@@effort thread xhigh\nSwitching."]), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "use fable at xhigh for this thread", mentioned=False))
        assert reply == "Switching.\n" + _MENTION_TO_PICK
        assert len(h.runs) == 1                                   # no re-run
        assert "T1" not in h._thread_model and "T1" not in h._thread_effort
        rec = session_store.load(tmp_path / "sessions.json").get("T1", {})  # nothing persisted
        assert rec.get("model") is None and rec.get("effort") is None

    def test_channel_marker_leaves_projects_json_alone(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort channel low\nDone."],
                             mapping={"C1": str(tmp_path)}), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "make low the channel default", mentioned=False))
        assert reply == "Done.\n" + _MENTION_TO_PICK
        assert json.loads(env.read_text()) == {"C1": str(tmp_path)}

    def test_marker_only_reply_becomes_just_the_note(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@model thread opus"]), tmp_path)
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "switch to opus", mentioned=False)) == _MENTION_TO_PICK

    def test_markerless_reply_is_untouched(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["plain answer"]), tmp_path)
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "hi", mentioned=False)) == "plain answer"

    def test_gate_holds_on_the_resume_retry_and_the_scrape_fallback(self, tmp_path, env, monkeypatch):
        # Resume fails once; the retry's reply carries a marker: still dropped.
        h = with_thread(make(tmp_path, env, replies=[FAIL, "@@effort thread max\nok"]), tmp_path)
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "hi", mentioned=False)) == "ok\n" + _MENTION_TO_PICK
        assert "T1" not in h._thread_effort
        # No resumable session: the scrape run is gated the same way.
        monkeypatch.setattr(claude_handler, "_jsonl_path", lambda cwd, sid: tmp_path / "gone.jsonl")
        h._scripted = ["@@effort thread max\nscraped"]
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "hi", mentioned=False))
        assert reply == claude_handler._NEW_SESSION_NOTE + "scraped\n" + _MENTION_TO_PICK
        assert "T1" not in h._thread_effort
        assert not h.runs[-1]["prompt"].endswith(ALLOWED)

    def test_mentioned_picks_still_apply(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread xhigh", "ok"]), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "use xhigh for this thread", mentioned=True))
        assert h._thread_effort["T1"] == "xhigh" and len(h.runs) == 2
