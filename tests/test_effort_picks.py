"""Per-run reasoning effort: defaults table, picks, one-off tags, --effort (claude_handler)."""

import asyncio
import json

import pytest

import claude_handler
import session_store
from claude_handler import (
    ClaudeHandler, _BUILTIN_MODEL_EFFORT, _EFFORT_NAME_RE, _PICKS_ALLOWED_NOTE, _ProgressTracker,
    _effort_display, _model_effort_default, _parse_leading_tags,
)
from test_model_switch import (  # noqa: F401  (env is a fixture)
    FakeSlack, SpyHandler, env, make, model_flag, system_prompt, with_thread,
)


ALLOWED = "\n\n" + _PICKS_ALLOWED_NOTE


def effort_flag(cmd):
    return cmd[cmd.index("--effort") + 1] if "--effort" in cmd else None


@pytest.mark.parametrize("name", ["low", "medium", "high", "xhigh", "max"])
def test_valid_effort_names(name):
    assert _EFFORT_NAME_RE.match(name)


@pytest.mark.parametrize("name", ["High", "auto", "ultra", "", "x-high", "high ", "high\n"])
def test_invalid_effort_names(name):
    assert not _EFFORT_NAME_RE.match(name)


class TestEffortTable:
    def test_repo_table_matches_the_decided_defaults(self):
        assert claude_handler._load_model_effort() == _BUILTIN_MODEL_EFFORT == {
            "fable": "xhigh", "opus": "xhigh", "sonnet": "xhigh", "haiku": "xhigh", "default": "xhigh"}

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
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "use xhigh for this thread, then do X"))
        assert reply.splitlines()[0] == "did X"
        assert len(h.runs) == 2
        assert h._thread_effort["T1"] == "xhigh"
        assert session_store.load(tmp_path / "sessions.json")["T1"]["effort"] == "xhigh"

    def test_thread_default_clears_pick(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread default", "back"]), tmp_path)
        h._thread_effort["T1"] = "max"
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "back to the default effort")).splitlines()[0] == "back"
        assert "T1" not in h._thread_effort
        assert session_store.load(tmp_path / "sessions.json")["T1"]["effort"] is None

    def test_max_is_allowed_for_a_thread(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread max", "ok"]), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "use max for this thread"))
        assert h._thread_effort["T1"] == "max"

    def test_channel_pick_writes_projects_json_and_reloads(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort channel high", "ok"],
                             mapping={"C1": str(tmp_path)}), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "make high this channel's default effort"))
        assert reply.splitlines()[0] == "ok"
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


class TestEffectiveEffort:
    def test_precedence_tag_thread_channel_default(self, tmp_path, env):
        h = make(tmp_path, env, replies=[], mapping={"C1": {"path": str(tmp_path), "effort": "low"}})
        assert h._effective_effort("T1", "C1", "fable") == ("low", "channel")
        h._thread_effort["T1"] = "xhigh"
        assert h._effective_effort("T1", "C1", "fable") == ("xhigh", "thread")
        assert h._effective_effort("T1", "C1", "fable", once="max") == ("max", "tag")
        assert h._effective_effort("T2", "C_OTHER", "fable") == ("high", "default")
        assert h._effective_effort("T2", "C_OTHER", "opus[1m]") == ("xhigh", "default")

    def test_no_model_uses_settings_model_family_then_default(self, tmp_path, env, monkeypatch):
        h = make(tmp_path, env, replies=[])
        assert h._effective_effort("T1", "C1", None) == ("high", "default")
        monkeypatch.setattr(claude_handler, "_SETTINGS_MODEL", "claude-opus-5-5[1m]")
        assert h._effective_effort("T1", "C1", None) == ("xhigh", "default")
        monkeypatch.setattr(claude_handler, "_MODEL_EFFORT", {"fable": "high"})
        assert h._effective_effort("T1", "C1", None) == (None, "")


class TestBuildCmdAndPrompt:
    def test_effort_flag_and_runs_on_sentence(self):
        cmd = ClaudeHandler._build_cmd(resume="sid", model="fable", effort="high")
        assert effort_flag(cmd) == "high"
        assert cmd.index("--effort") == cmd.index("--model") + 2
        assert system_prompt(cmd).endswith("This session currently runs on: fable at high effort.")

    def test_no_effort_means_no_flag(self):
        cmd = ClaudeHandler._build_cmd(session_id="sid", effort=None)
        assert "--effort" not in cmd
        assert system_prompt(cmd).endswith("This session currently runs on: the default model.")

    def test_prompt_teaches_effort_marker_and_subagent_lever(self):
        p = ClaudeHandler._FLOW_B_SYSTEM_PROMPT
        assert "'@@effort thread <level>'" in p and "'@@effort channel <level>'" in p
        assert "max is for a thread only, never a channel default" in p
        assert "pass effort 'lower'" in p and "'higher'" in p
        assert "never lower the effort on multi-step work" in p


class TestEveryRunCarriesEffort:
    def test_new_thread_resume_and_scrape(self, tmp_path, env):
        h = make(tmp_path, env, replies=["a", "b", "c"],
                 mapping={"C1": {"path": str(tmp_path), "effort": "medium"}})
        asyncio.run(h.handle_message("C1", "T1", "hi"))
        assert effort_flag(h.runs[0]["cmd"]) == "medium" and "--session-id" in h.runs[0]["cmd"]
        with_thread(h, tmp_path)
        h._thread_effort["T1"] = "xhigh"
        asyncio.run(h.handle_thread_reply("C1", "T1", "hi"))
        assert effort_flag(h.runs[1]["cmd"]) == "xhigh" and "--resume" in h.runs[1]["cmd"]
        h._thread_config["T9"] = (str(tmp_path), None)    # no session -> scrape path
        asyncio.run(h.handle_thread_reply("C1", "T9", "hi"))
        assert effort_flag(h.runs[2]["cmd"]) == "medium" and "--session-id" in h.runs[2]["cmd"]

    def test_spawn_log_names_model_effort_and_source(self, tmp_path, env, caplog):
        h = make(tmp_path, env, replies=["ok"], mapping={"C1": {"path": str(tmp_path), "model": "fable"}})
        with caplog.at_level("INFO", logger="claude_handler"):
            asyncio.run(h.handle_message("C1", "T1", "hi"))
        assert "model=fable effort=high (default)" in caplog.text


class TestChildEnv:
    def test_effort_env_popped_and_relative_effort_enabled(self, tmp_path, monkeypatch):
        from test_claude_handler import FakeProcess
        monkeypatch.setenv("CLAUDE_CODE_EFFORT_LEVEL", "xhigh")
        seen = {}

        async def _create(*args, **kwargs):
            seen["env"] = kwargs["env"]
            return FakeProcess([json.dumps({"type": "result", "result": "hi"}).encode() + b"\n"])
        monkeypatch.setattr("claude_handler.asyncio.create_subprocess_exec", _create)
        h = ClaudeHandler(FakeSlack(), store_path=tmp_path / "sessions.json")
        assert asyncio.run(h._run_claude(["claude"], "p", cwd=None, thread_ts="T1")) == "hi"
        assert "CLAUDE_CODE_EFFORT_LEVEL" not in seen["env"]
        assert seen["env"]["CLAUDE_CODE_SNAPPY_PELICAN"] == "1"


class TestPickReruns:
    def test_model_and_effort_in_one_message_rerun_once_with_both_flags(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@model thread fable\n@@effort thread xhigh\nOn it.", "did X"]), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "use fable at xhigh for this thread, then do X"))
        assert reply.splitlines()[0] == "did X"
        assert len(h.runs) == 2
        assert (model_flag(h.runs[1]["cmd"]), effort_flag(h.runs[1]["cmd"])) == ("fable", "xhigh")
        assert "[Bridge: the pick is saved; this session runs on fable at xhigh effort." in h.runs[1]["prompt"]

    def test_model_switch_keeps_thread_effort_pick(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@model thread opus", "ok"]), tmp_path)
        h._thread_effort["T1"] = "low"
        asyncio.run(h.handle_thread_reply("C1", "T1", "switch to opus"))
        assert [effort_flag(r["cmd"]) for r in h.runs] == ["low", "low"]

    def test_model_switch_without_pick_reresolves_family_default(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@model thread opus", "ok"]), tmp_path)
        h._thread_model["T1"] = "fable"
        asyncio.run(h.handle_thread_reply("C1", "T1", "switch to opus"))
        assert [effort_flag(r["cmd"]) for r in h.runs] == ["high", "xhigh"]
        assert "runs on opus at xhigh effort." in h.runs[1]["prompt"]

    def test_channel_effort_pick_is_shadowed_by_thread_pick(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort channel low\nDone.", "did X"],
                             mapping={"C1": str(tmp_path)}), tmp_path)
        h._thread_effort["T1"] = "xhigh"
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "make low the channel default, then do X"))
        assert reply.splitlines()[0] == "did X"
        assert [effort_flag(r["cmd"]) for r in h.runs] == ["xhigh", "xhigh"]
        assert h._channel_effort("C1") == "low"

    def test_refused_effort_with_accepted_model_still_reruns_once(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@model thread fable\n@@effort thread ultra", "ok"]), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "hi"))
        assert reply == "ok\n🧠 Model for this thread: fable (was the default model) — " \
                        "say \"back to the default model\" to undo.\n" \
                        "`ultra` isn't an effort level. Use low, medium, high, xhigh or max."
        assert len(h.runs) == 2 and h._thread_model["T1"] == "fable" and "T1" not in h._thread_effort


FAIL = "Sorry, I encountered an error processing your request."


class TestEffortPickThatCannotRun:
    def test_rerun_failing_twice_undoes_thread_effort(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread max", FAIL, FAIL]), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "hi"))
        assert len(h.runs) == 3
        assert reply == "Couldn't run on the default model at max effort, so the switch was undone; " \
                        "this thread stays on the default model at high effort.\n" + FAIL
        assert "T1" not in h._thread_effort
        assert session_store.load(tmp_path / "sessions.json")["T1"]["effort"] is None

    def test_rerun_failing_twice_undoes_channel_effort(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort channel low", FAIL, FAIL],
                             mapping={"C1": str(tmp_path)}), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "hi"))
        assert json.loads(env.read_text()) == {"C1": str(tmp_path)}
        assert h._channel_effort("C1") is None

    def test_failed_rerun_on_unchanged_effort_keeps_the_pick(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread high", FAIL, FAIL]), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "use high for this thread"))
        assert reply == "The pick is saved, but the run after it failed; please send the message again.\n" + FAIL
        assert h._thread_effort["T1"] == "high"


class TestParseLeadingTags:
    @pytest.mark.parametrize("text, expected", [
        ("[hotfix] fix it", ("hotfix", None, "fix it")),
        ("[max] fix it", (None, "max", "fix it")),
        ("[hotfix] [max] fix it", ("hotfix", "max", "fix it")),
        ("[max] [hotfix] fix it", ("hotfix", "max", "fix it")),
        ("[XHigh] go", (None, "xhigh", "go")),
        ("<@U0123ABC> <@U9|bob>  [xhigh] go", (None, "xhigh", "go")),
        ("*[max]* go", (None, "max", "* go")),
        ("fix [max] it", (None, None, "fix [max] it")),
        ("[max] [xhigh] go", (None, "max", "[xhigh] go")),
        ("[a] [b] go", ("a", None, "[b] go")),
        ("[../etc] go", (None, None, "[../etc] go")),
        ("plain", (None, None, "plain")),
    ])
    def test_top_level(self, text, expected):
        assert _parse_leading_tags(text) == expected

    @pytest.mark.parametrize("text, expected", [
        ("[max] go", (None, "max", "go")),
        ("<@U0123ABC> [low] go", (None, "low", "go")),
        ("[hotfix] [max] go", (None, None, "[hotfix] [max] go")),
    ])
    def test_thread_reply_takes_effort_only(self, text, expected):
        assert _parse_leading_tags(text, labels=False) == expected


class TestOneOffTag:
    def test_top_level_tag_sets_effort_for_that_run_only(self, tmp_path, env):
        h = make(tmp_path, env, replies=["ok", "ok2"])
        asyncio.run(h.handle_message("C1", "T1", "[max] think hard"))
        assert effort_flag(h.runs[0]["cmd"]) == "max"
        assert h.runs[0]["prompt"] == "think hard" + ALLOWED
        assert "T1" not in h._thread_effort
        with_thread(h, tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "and now?"))
        assert effort_flag(h.runs[1]["cmd"]) == "high"        # back to the default

    def test_tag_and_worktree_label_together_in_either_order(self, tmp_path, env):
        wt = tmp_path / "hotfix"            # a sibling of the channel's checkout
        wt.mkdir()
        (wt / ".git").write_text("gitdir: elsewhere")
        (tmp_path / "main").mkdir()
        h = make(tmp_path, env, replies=["ok", "ok"], mapping={"C1": str(tmp_path / "main")})
        asyncio.run(h.handle_message("C1", "T1", "[hotfix] [xhigh] fix it"))
        asyncio.run(h.handle_message("C1", "T2", "[xhigh] [hotfix] fix it"))
        for ts, run in (("T1", h.runs[0]), ("T2", h.runs[1])):
            assert h._thread_config[ts] == (str(wt), None)
            assert effort_flag(run["cmd"]) == "xhigh" and run["prompt"] == "fix it" + ALLOWED

    def test_thread_reply_tag_beats_thread_pick_and_survives_the_resume_retry(self, tmp_path, env):
        # Both resumes fail: the error comes back and the session is kept (no scrape).
        h = with_thread(make(tmp_path, env, replies=[FAIL, FAIL]), tmp_path)
        h._thread_effort["T1"] = "low"
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "<@UBOT> [max] go")) == FAIL
        assert len(h.runs) == 2
        assert [effort_flag(r["cmd"]) for r in h.runs] == ["max", "max"]
        assert all("--resume" in r["cmd"] and r["prompt"] == "go" + ALLOWED for r in h.runs)
        assert h._sessions["T1"] == "sid-1"
        assert h._thread_effort["T1"] == "low"

    def test_thread_reply_tag_beats_thread_pick_on_the_scrape_fallback(self, tmp_path, env, monkeypatch):
        # The session's jsonl is gone, so the reply goes straight to the scrape path.
        monkeypatch.setattr(claude_handler, "_jsonl_path", lambda cwd, sid: tmp_path / "gone.jsonl")
        h = with_thread(make(tmp_path, env, replies=["scraped"]), tmp_path)
        h._thread_effort["T1"] = "low"
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "<@UBOT> [max] go"))
        assert reply == claude_handler._NEW_SESSION_NOTE + "scraped"
        assert len(h.runs) == 1
        assert effort_flag(h.runs[0]["cmd"]) == "max"
        assert "--session-id" in h.runs[0]["cmd"]
        assert h.runs[0]["prompt"].startswith("The following is a Slack conversation")
        assert h._sessions["T1"] != "sid-1"                    # the new session was swapped in
        assert h._thread_effort["T1"] == "low"

    def test_tag_applies_to_the_rerun_after_a_pick(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread high", "ok"]), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "[max] use high for this thread, then go"))
        assert [effort_flag(r["cmd"]) for r in h.runs] == ["max", "max"]
        assert h._thread_effort["T1"] == "high"
        assert h.runs[1]["prompt"].startswith("use high for this thread, then go")


class TestStatusLine:
    def test_effort_display(self):
        assert _effort_display("high", "thread") == "high"
        assert _effort_display("max", "tag") == "max (this message)"
        assert _effort_display(None, "") == ""

    def test_tracker_shows_effort_after_model_live_and_done(self):
        t = _ProgressTracker(start=0.0, effort="high")
        t.ingest({"type": "system", "subtype": "init", "model": "claude-fable-5-1"})
        assert "fable-5-1 · effort high" in t.snapshot(now=1.0).meta
        assert "effort high" in t.snapshot(now=2.0, done=True).meta
        assert "effort" not in _ProgressTracker(start=0.0).snapshot(now=1.0).meta

    def test_effort_sits_between_the_model_and_the_plan_quota(self):
        t = _ProgressTracker(start=0.0, effort="high")
        t.ingest({"type": "system", "subtype": "init", "model": "claude-fable-5-1"})
        t._usage = {"windows": [{"label": "5h", "pct": 3, "reset": None}], "scoped": None}
        resource_line = t.snapshot(now=1.0).meta.splitlines()[1]
        assert resource_line.endswith(f"fable-5-1 · effort high · {claude_handler._ctx_icon(3)} 5h 3%")

    def test_run_claude_builds_the_tracker_with_the_thread_label_and_clears_it(self, tmp_path, monkeypatch):
        from test_claude_handler import FakeProcess, _patch_subprocess
        made = {}

        class Spy(_ProgressTracker):
            def __init__(self, start, prior_cost=0.0, *, effort=""):
                made["effort"] = effort
                super().__init__(start, prior_cost, effort=effort)
        monkeypatch.setattr(claude_handler, "_ProgressTracker", Spy)
        _patch_subprocess(monkeypatch, FakeProcess([json.dumps({"type": "result", "result": "hi"}).encode() + b"\n"]))
        h = ClaudeHandler(FakeSlack(), store_path=tmp_path / "sessions.json")
        h._effort_label["T1"] = "max (this message)"
        assert asyncio.run(h._run_claude(["claude"], "p", cwd=None, thread_ts="T1")) == "hi"
        assert made["effort"] == "max (this message)"
        assert "T1" not in h._effort_label

    def test_run_session_labels_a_one_off_run_and_its_rerun(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread xhigh", "ok"]), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "[max] use xhigh for this thread"))
        assert [r["effort"] for r in h.runs] == ["max (this message)", "max (this message)"]

    def test_run_session_relabels_the_rerun_after_a_pick(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread xhigh", "ok"]), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "use xhigh for this thread"))
        assert [r["effort"] for r in h.runs] == ["high", "xhigh"]

    def test_run_session_labels_a_sticky_run(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["ok"]), tmp_path)
        h._thread_effort["T1"] = "xhigh"
        asyncio.run(h.handle_thread_reply("C1", "T1", "hi"))
        assert h.runs[0]["effort"] == "xhigh"
