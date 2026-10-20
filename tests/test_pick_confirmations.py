"""Bridge-written confirmation lines after a recorded pick (claude_handler)."""

import asyncio

import pytest

from claude_handler import _pick_confirmation
from test_effort_picks import effort_flag
from test_model_switch import env, make, with_thread  # noqa: F401  (env is a fixture)

FAIL = "Sorry, I encountered an error processing your request."
T_EFFORT_XHIGH = '🎚️ Effort for this thread: xhigh (was high) — say "back to the default effort" to undo.'
T_MODEL_FABLE = '🧠 Model for this thread: fable (was the default model) — say "back to the default model" to undo.'


class TestFormat:
    @pytest.mark.parametrize("args, line", [
        (("effort", "thread", "xhigh", "high", "xhigh"), T_EFFORT_XHIGH),
        (("effort", "channel", "medium", "high", "medium"),
         '🎚️ Default effort for this channel: medium (was high) — say "back to the default effort for this channel" to undo.'),
        (("model", "thread", "fable", None, "fable"), T_MODEL_FABLE),
        (("model", "channel", "haiku", "opus", "haiku"),
         '🧠 Default model for this channel: haiku (was opus) — say "back to the default model for this channel" to undo.'),
        (("effort", "thread", None, "max", "high"),
         '🎚️ Effort for this thread: cleared, now high (was max) — say "use max for this thread" to restore it.'),
        (("effort", "channel", None, "low", "high"),
         '🎚️ Default effort for this channel: cleared, now high (was low) — say "make low this channel\'s default effort" to restore it.'),
        (("model", "thread", None, "fable", None),
         '🧠 Model for this thread: cleared, now the default model (was fable) — say "use fable for this thread" to restore it.'),
        (("model", "channel", None, None, None),
         '🧠 Default model for this channel: cleared, now the default model (was the default model).'),
    ])
    def test_lines(self, args, line):
        assert _pick_confirmation(*args) == line


class TestOnReply:
    def test_thread_effort_pick(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread xhigh\nOK.", "did X"]), tmp_path)
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "use xhigh for this thread, then do X")) == \
            "did X\n" + T_EFFORT_XHIGH

    def test_model_and_effort_in_one_message_in_marker_order(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@model thread fable\n@@effort thread xhigh", "did X"]), tmp_path)
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "go")) == "did X\n" + T_MODEL_FABLE + "\n" + T_EFFORT_XHIGH

    def test_model_switch_reresolves_the_effort_fallback(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@model thread opus\n@@effort thread default", "ok"]), tmp_path)
        h._thread_model["T1"] = "fable"
        h._thread_effort["T1"] = "low"
        lines = asyncio.run(h.handle_thread_reply("C1", "T1", "go")).splitlines()
        assert lines == [
            "ok",
            '🧠 Model for this thread: opus (was fable) — say "back to the default model" to undo.',
            '🎚️ Effort for this thread: cleared, now xhigh (was low) — say "use low for this thread" to restore it.',
        ]

    def test_clear_thread_effort_names_the_channel_fallback(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread default", "back"],
                             mapping={"C1": {"path": str(tmp_path), "effort": "medium"}}), tmp_path)
        h._thread_effort["T1"] = "max"
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "back to the default effort")) == \
            'back\n🎚️ Effort for this thread: cleared, now medium (was max) — say "use max for this thread" to restore it.'

    def test_channel_effort_pick_was_is_the_family_default(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort channel medium", "ok"],
                             mapping={"C1": {"path": str(tmp_path), "model": "fable"}}), tmp_path)
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "make medium the channel default")) == \
            'ok\n🎚️ Default effort for this channel: medium (was high) — say "back to the default effort for this channel" to undo.'

    def test_channel_effort_was_follows_the_channel_model_not_the_threads(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort channel xhigh", "ok"],
                             mapping={"C1": {"path": str(tmp_path), "model": "haiku"}}), tmp_path)
        h._thread_model["T1"] = "fable"                   # fable's default is high, haiku's medium
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "make xhigh this channel's default effort")) == \
            'ok\n🎚️ Default effort for this channel: xhigh (was medium) — say "back to the default effort for this channel" to undo.'

    def test_channel_model_clear_falls_back_to_env_model(self, tmp_path, env, monkeypatch):
        monkeypatch.setenv("CLAUDE_MODEL", "opus")
        h = with_thread(make(tmp_path, env, replies=["@@model channel default", "ok"],
                             mapping={"C1": {"path": str(tmp_path), "model": "haiku"}}), tmp_path)
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "back")) == \
            'ok\n🧠 Default model for this channel: cleared, now opus (was haiku) — say "make haiku this channel\'s default model" to restore it.'

    def test_one_off_tag_does_not_leak_into_was_now(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread xhigh", "ok"]), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "[max] use xhigh for this thread, then go"))
        assert [effort_flag(r["cmd"]) for r in h.runs] == ["max", "max"]
        assert reply == "ok\n" + T_EFFORT_XHIGH

    def test_pick_on_the_rerun_reply_is_confirmed_too(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@model thread fable", "@@model thread haiku\nok"]), tmp_path)
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "hi")) == (
            "ok\n" + T_MODEL_FABLE + "\n"
            '🧠 Model for this thread: haiku (was fable) — say "back to the default model" to undo.')
        assert len(h.runs) == 2

    def test_confirmation_precedes_refusal_notes(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@model thread fable\n@@effort thread ultra", "ok"]), tmp_path)
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "hi")) == (
            "ok\n" + T_MODEL_FABLE + "\n"
            "`ultra` isn't an effort level. Use low, medium, high, xhigh or max.")

    def test_no_line_when_the_rerun_fails(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread max", FAIL, FAIL]), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "hi"))
        assert reply.startswith("Couldn't run on the default model at max effort, so the switch was undone")
        assert "🎚️" not in reply
        h = with_thread(make(tmp_path, env, replies=["@@effort thread high", FAIL, FAIL]), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "use high for this thread"))
        assert reply.startswith("The pick is saved, but the run after it failed") and "🎚️" not in reply

    def test_unmentioned_message_gets_no_confirmation(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread xhigh\nok"]), tmp_path)
        assert "🎚️" not in asyncio.run(h.handle_thread_reply("C1", "T1", "hi", mentioned=False))
