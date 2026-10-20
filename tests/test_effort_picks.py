"""Per-run reasoning effort: defaults table, picks, one-off tags, --effort (claude_handler)."""

import asyncio
import json

import pytest

import claude_handler
import session_store
from claude_handler import (
    ClaudeHandler, _BUILTIN_MODEL_EFFORT, _EFFORT_NAME_RE, _model_effort_default,
)
from test_model_switch import (  # noqa: F401  (env is a fixture)
    FakeSlack, SpyHandler, env, make, model_flag, system_prompt, with_thread,
)


def effort_flag(cmd):
    return cmd[cmd.index("--effort") + 1] if "--effort" in cmd else None


@pytest.mark.parametrize("name", ["low", "medium", "high", "xhigh", "max"])
def test_valid_effort_names(name):
    assert _EFFORT_NAME_RE.match(name)


@pytest.mark.parametrize("name", ["High", "auto", "ultra", "", "x-high", "high "])
def test_invalid_effort_names(name):
    assert not _EFFORT_NAME_RE.match(name)


class TestEffortTable:
    def test_repo_table_matches_the_decided_defaults(self):
        assert claude_handler._MODEL_EFFORT == _BUILTIN_MODEL_EFFORT == {
            "fable": "high", "opus": "xhigh", "sonnet": "high", "haiku": "medium", "default": "high"}

    def test_family_default_substring_match_and_default(self):
        assert _model_effort_default("fable") == "high"
        assert _model_effort_default("claude-fable-5-1") == "high"
        assert _model_effort_default("opus[1m]") == "xhigh"
        assert _model_effort_default("claude-opus-5-5[1m]") == "xhigh"
        assert _model_effort_default("opusplan") == "xhigh"
        assert _model_effort_default("haiku") == "medium"
        assert _model_effort_default("best") == "high"       # unknown family -> "default"
        assert _model_effort_default(None) == "high"

    def test_missing_file_falls_back_to_builtins(self, monkeypatch, tmp_path):
        monkeypatch.setattr(claude_handler, "_MODEL_CONTEXT_CONFIG", tmp_path / "nope.json")
        assert claude_handler._load_model_effort() == _BUILTIN_MODEL_EFFORT

    def test_bad_entries_are_dropped_and_values_lowercased(self, monkeypatch, tmp_path, caplog):
        cfg = tmp_path / "model_context.json"
        cfg.write_text(json.dumps({"effort": {"fable": "HIGH", "opus": "max", "haiku": 3, "sonnet": "ultra"}}))
        monkeypatch.setattr(claude_handler, "_MODEL_CONTEXT_CONFIG", cfg)
        assert claude_handler._load_model_effort() == {"fable": "high"}
        assert "opus" in caplog.text and "sonnet" in caplog.text and "haiku" in caplog.text

    def test_table_without_default_yields_none_for_unknown_family(self, monkeypatch):
        monkeypatch.setattr(claude_handler, "_MODEL_EFFORT", {"fable": "high"})
        assert _model_effort_default("fable") == "high"
        assert _model_effort_default("opus") is None
        assert _model_effort_default(None) is None


class TestSettingsModel:
    def test_reads_model_key(self, tmp_path):
        p = tmp_path / "settings.json"
        p.write_text(json.dumps({"model": "claude-opus-5-5[1m]", "effortLevel": "xhigh"}))
        assert claude_handler._load_settings_model(p) == "claude-opus-5-5[1m]"

    @pytest.mark.parametrize("content", [None, "{not json", json.dumps({"theme": "dark"}), json.dumps({"model": 7})])
    def test_missing_malformed_or_modelless_is_none(self, tmp_path, content):
        p = tmp_path / "settings.json"
        if content is not None:
            p.write_text(content)
        assert claude_handler._load_settings_model(p) is None


class TestEffortPicks:
    def test_thread_pick_is_recorded_persisted_and_reruns(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread xhigh\nOK.", "did X"]), tmp_path)
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "use xhigh for this thread, then do X")) == "did X"
        assert len(h.runs) == 2
        assert h._thread_effort["T1"] == "xhigh"
        assert session_store.load(tmp_path / "sessions.json")["T1"]["effort"] == "xhigh"

    def test_thread_default_clears_pick(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread default", "back"]), tmp_path)
        h._thread_effort["T1"] = "max"
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "back to the default effort")) == "back"
        assert "T1" not in h._thread_effort
        assert session_store.load(tmp_path / "sessions.json")["T1"]["effort"] is None

    def test_max_is_allowed_for_a_thread(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread max", "ok"]), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "use max for this thread"))
        assert h._thread_effort["T1"] == "max"

    def test_channel_pick_writes_projects_json_and_reloads(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort channel high", "ok"],
                             mapping={"C1": str(tmp_path)}), tmp_path)
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "make high this channel's default effort")) == "ok"
        assert json.loads(env.read_text()) == {"C1": {"path": str(tmp_path), "effort": "high"}}
        assert h._channel_id_to_project["C1"]["effort"] == "high"
        assert h._channel_effort("C1") == "high"

    def test_channel_default_removes_key_and_keeps_model(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort channel default", "ok"],
                             mapping={"C1": {"path": str(tmp_path), "model": "fable", "effort": "low"}}), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "back to the default effort"))
        assert json.loads(env.read_text()) == {"C1": {"path": str(tmp_path), "model": "fable"}}

    def test_channel_max_is_refused_with_note(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort channel max\nDone."],
                             mapping={"C1": str(tmp_path)}), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "make max the channel default"))
        assert reply == "Done.\nmax is for a thread or a single message — say 'use max for this thread' " \
                        "or start the message with [max]."
        assert len(h.runs) == 1
        assert json.loads(env.read_text()) == {"C1": str(tmp_path)}

    @pytest.mark.parametrize("bad", ["ultra", "high."])
    def test_bad_level_changes_nothing_and_tells_user(self, tmp_path, env, bad):
        h = with_thread(make(tmp_path, env, replies=[f"@@effort thread {bad}\nSwitching."]), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "hi"))
        assert reply == f"Switching.\n`{bad}` isn't an effort level. Use low, medium, high, xhigh or max."
        assert len(h.runs) == 1 and "T1" not in h._thread_effort

    def test_channel_pick_without_projects_entry_notes_user(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort channel high\nDone."]), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "hi"))
        assert reply == "Done.\nThis channel has no projects.json entry, so it can't hold a default model or effort."
        assert len(h.runs) == 1


class TestChannelEffortConfig:
    @pytest.mark.parametrize("bad", ["max", "High", "ultra", 3, ["high"]])
    def test_invalid_hand_edited_effort_is_ignored(self, tmp_path, env, bad, caplog):
        h = make(tmp_path, env, replies=[], mapping={
            "C1": {"path": str(tmp_path), "effort": bad}, "C2": {"path": str(tmp_path), "effort": "low"}})
        assert h._channel_id_to_project["C1"]["effort"] is None
        assert h._channel_id_to_project["C2"]["effort"] == "low"
        assert "invalid effort" in caplog.text

    def test_hand_edited_effort_applies_after_reload(self, tmp_path, env):
        h = make(tmp_path, env, replies=[], mapping={"C1": str(tmp_path)})
        env.write_text(json.dumps({"C1": {"path": str(tmp_path), "effort": "medium"}}))
        asyncio.run(h.reload_projects())
        assert h._channel_effort("C1") == "medium"


class TestRestore:
    def test_initialize_restores_thread_effort_and_ignores_junk(self, tmp_path, env):
        store = tmp_path / "sessions.json"
        session_store.upsert("T1", session_id="s", effort="xhigh", path=store)
        session_store.upsert("T2", session_id="s2", effort="turbo", path=store)
        h = ClaudeHandler(FakeSlack(), store_path=store)
        asyncio.run(h.initialize())
        assert h._thread_effort == {"T1": "xhigh"}
