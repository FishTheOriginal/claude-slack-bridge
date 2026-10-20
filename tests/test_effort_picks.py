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
