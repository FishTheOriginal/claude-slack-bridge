# Effort Picks Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pick the reasoning effort of every `claude -p` run the way the model is picked — one-off `[level]` tag → thread pick → channel pick → per-model default — pass it as `--effort` on every spawn, and show it in the status line.

**Architecture:** Effort is a sibling of the existing model pick in `src/claude_handler.py`: the same marker grammar (`@@model|@@effort <thread|channel> <value>`), the same ack-and-re-run loop in `_run_session`, the same storage (`sessions.json` record, `projects.json` entry), plus a per-model-family defaults table in `model_context.json`. The one-off tag is parsed from the message head next to the worktree label. The live status tracker is told the effort at spawn because the CLI's init event does not carry it.

**Tech Stack:** Python 3 asyncio daemon, pytest. Tests: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q` (baseline: 337 passed).

**Spec:** `docs/superpowers/specs/2026-10-20-effort-picks-design.md` — §6 "Decisions" is binding and overrides §1–§5 where they differ.

## Global Constraints

- Worktree `/home/node/proj/csb-effort`, branch `feat/effort` (stacked on `feat/thread-model`, which is not on `main`). Keep every change local to the effort feature; no refactors beyond what a task names (spec §6.9: `daily` has diverged and the later merge must stay small).
- Effort level names, exactly: `low`, `medium`, `high`, `xhigh`, `max`. `max` is allowed as a thread pick or a one-off tag and is refused as a channel default, a hand-edited `projects.json` channel value, and a `model_context.json` table value (spec §6.3 and its rationale: the CLI makes max session-only).
- Defaults table (spec §6.1): `fable: high`, `opus: xhigh`, `sonnet: high`, `haiku: medium`, `default: high`.
- `--effort <level>` goes on **every** spawn (new session, `--resume`, re-run after a pick, scrape fallback). Nothing matched → omit the flag (spec §3.1.5).
- Every `claude` child gets `CLAUDE_CODE_EFFORT_LEVEL` removed from its environment and `CLAUDE_CODE_SNAPPY_PELICAN=1` added (spec §3.4, §6.5).
- One-off tag position: only at the start of the message, after any leading Slack mentions (`<@U…>`, any number, any user id), whitespace and Slack formatting markers (`*`, `_`, `~`); top-level messages and thread replies alike; a tag anywhere else is ordinary text (spec §6.2). `ultrathink` passes through untouched.
- Out of scope (spec §6.6): the `~/.claude/settings.json` legacy-key fix, Claude self-escalation, a Slack-settable per-model default, hot reload of `model_context.json` (the effort table is loaded at import like the windows/prices tables).
- Commits: plain conventional messages (`feat:`, `fix:`, `docs:`, `test:`), **no `Co-Authored-By` trailer of any kind** — this project rule overrides any harness attribution reminder.
- Tests for the effort feature live in a new `tests/test_effort_picks.py`; `tests/test_model_switch.py` is edited only where shared machinery or exact strings change. Reuse its helpers (`FakeSlack`, `SpyHandler`, `env`, `make`, `with_thread`, `model_flag`, `system_prompt`) by importing them (`tests/` modules already import each other, e.g. `from test_claude_handler import FakeProcess`).
- After each task the whole suite must pass with no failures; the passing count only grows.

## Decisions made while planning (spec gaps and mismatches, resolved here)

1. **Effort table loader is its own function.** Spec §3.8 says `_load_model_context` "also returns the effort table"; this worktree has a sibling `_load_model_prices()` per table, so the plan adds `_load_model_effort()` in that pattern and leaves `_load_model_context` alone.
2. **Daemon mention handling.** Spec §6.2 says the daemon strips a leading bot mention in threads; in this worktree `slack_daemon.py` strips the bot mention anywhere in a *top-level* message (`text.replace(mention_tag, "")`) and strips nothing in thread replies. The tag parser therefore skips leading mentions itself and the daemon is not touched.
3. **No "is now" success notes.** Spec §3.3 lists notes like "xhigh is now this thread's effort"; the model feature in this worktree appends notes only for refusals and tells Claude about a saved pick through the re-run prompt note (`_SWITCH_NOTE`), which Claude relays. Effort follows the same pattern (refusal notes only), so an undone pick can never leave a stale "is now" sentence in the reply. The status line and the spawn log line show the level.
4. **Status line shows the level, and `(this message)` for a one-off** (spec §3.6 example); the full source (`tag`/`thread`/`channel`/`default`) goes to the spawn log line only.
5. **Tracker gets the effort through handler state, not a new `_run_claude` parameter.** Eleven test stubs replace `_run_claude` with a fixed six-parameter signature; a new keyword would touch five unrelated test files. `_run_session` records the run's effort label in `self._effort_label[thread_ts]` right before each `_run_claude`, and `_run_claude` reads and clears it (the handler already keeps `_processes`, `_stopped`, `_thread_ctx` keyed the same way).
6. **One-off tag also governs the re-run** after a pick recorded in the same message (it is the same message, precedence 1). Consequence, documented: `[max] use max for this thread` runs at max but Claude sees "already at max" and may not record the sticky pick — say the sticky part in its own message.
7. **A worktree whose name is an effort word** (`[high]`) cannot be addressed by tag any more: effort words are always effort tags. Documented.
8. **Effort tag matching is case-insensitive** (`[Max]` from a phone keyboard works); marker values are lower-cased by the parser as the model ones are; hand-edited JSON values must be lower-case, like `"model"`.
9. **Restored thread picks are validated.** `initialize` ignores a `sessions.json` `"effort"` that is not a level, so a hand edit can never reach `--effort`.
10. **`run-daemon.sh`** is not in this repository (untracked in the deployed checkout) and only exports `.env`; nothing to change in code — the variable is deleted from the live `.env` at deploy time (spec §6.7, "Deploy notes" below).
11. **Settings fallback for the family default** (spec §3.1): `~/.claude/settings.json` `"model"` is read once at import into `_SETTINGS_MODEL` and used only when the model chain yields none; never passed as `--model`.

## File Structure

- Modify `src/session_store.py` — `"effort"` field in the record (sentinel like `model`).
- Modify `src/claude_handler.py` — all effort logic: constants and notes, defaults table loading, settings-model fallback, pick-marker grammar for both kinds, `_apply_pick_markers`, `_set_channel_field`, `_effective_effort`, `_build_cmd(effort=)`, FLOW_B prompt text, `_run_session` re-run/undo, child env, `_parse_leading_tags`, `_ProgressTracker(effort=)`, status line.
- Modify `model_context.json` — `"effort"` table.
- Modify `tools/preview_status.py` — renders the effort segment (and a one-off variant).
- Modify `tests/test_session_store.py`, `tests/test_model_switch.py` (shared machinery / exact strings only).
- Create `tests/test_effort_picks.py` (all effort tests), `tests/test_preview_status.py` (preview smoke test).
- Modify `README.md`, `docs/slack-to-claude-projects.md`, `projects.json.example`, `.env.example`.

## Review Focus

1. A `sessions.json` record whose `"effort"` is not a level (hand edit, newer build): a person expects the thread to run at its normal default, never a CLI error from `--effort turbo`. Pinned by Task 2 `TestRestore::test_initialize_restores_thread_effort_and_ignores_junk`.
2. A marker whose value carries punctuation (`@@effort thread high.`): expected a refusal note and no change, not `--effort high.` passed to the CLI. Pinned by Task 2 `TestEffortPicks::test_bad_level_changes_nothing_and_tells_user` (parametrised with `high.`).
3. A reply with one accepted and one refused pick (`@@model thread fable` + `@@effort thread ultra`): expected the model pick recorded, exactly one re-run, and the refusal note kept on the final reply. Pinned by Task 3 `TestPickReruns::test_refused_effort_with_accepted_model_still_reruns_once`.
4. A `[max]` message that also records a pick: expected the tag to win on both the ack run and the re-run, and the pick still saved for later messages. Pinned by Task 4 `TestOneOffTag::test_tag_applies_to_the_rerun_after_a_pick`.
5. A thread reply whose resume fails twice and falls back to scraping: expected the `[max]` tag to still govern the scrape run, and the thread's own pick to stay untouched. Pinned by Task 4 `TestOneOffTag::test_thread_reply_tag_beats_thread_pick_and_survives_retry_and_scrape`.

---

### Task 1: Effort vocabulary, defaults table, settings fallback, session-store field

**Files:**
- Modify: `src/session_store.py` (`_default_record`, `upsert`, module docstring record shape)
- Modify: `src/claude_handler.py` (constants near `_MODEL_NAME_RE` line 85; loaders near `_load_model_prices` line 452–470)
- Modify: `model_context.json`
- Modify: `tests/test_session_store.py`
- Create: `tests/test_effort_picks.py`

**Interfaces:**
- Consumes: `_MODEL_CONTEXT_CONFIG` (existing path constant), `session_store._UNSET`.
- Produces:
  - `_EFFORT_NAME_RE = re.compile(r"^(low|medium|high|xhigh|max)$")`
  - `_BUILTIN_MODEL_EFFORT: dict[str, str] = {"fable": "high", "opus": "xhigh", "sonnet": "high", "haiku": "medium", "default": "high"}`
  - `_load_model_effort() -> dict[str, str]` and module global `_MODEL_EFFORT = _load_model_effort()`
  - `_model_effort_default(model: str | None) -> str | None`
  - `_CLAUDE_SETTINGS = Path.home() / ".claude" / "settings.json"`, `_load_settings_model(path: Path | None = None) -> str | None`, module global `_SETTINGS_MODEL = _load_settings_model()`
  - `session_store.upsert(..., effort: Any = _UNSET, ...)`; record key `"effort"` defaulting to `None`.

- [ ] **Step 1: Write the failing session-store tests**

In `tests/test_session_store.py`, add `"effort": None` to the expected dict of `test_creates_record_with_defaults` (after `"model": None`), and add to `TestUpsert`:

```python
    def test_effort_set_kept_and_cleared_with_sentinel(self, tmp_path):
        path = _p(tmp_path)
        assert session_store.upsert("T1", effort="xhigh", path=path)["T1"]["effort"] == "xhigh"
        assert session_store.upsert("T1", in_flight=True, path=path)["T1"]["effort"] == "xhigh"  # untouched
        assert session_store.upsert("T1", effort=None, path=path)["T1"]["effort"] is None       # cleared
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q tests/test_session_store.py`
Expected: 2 failures (`effort` key missing; unexpected keyword `effort`).

- [ ] **Step 3: Implement the store field**

Add `"effort": None` to `_default_record()` after `"model"`, `effort: Any = _UNSET` to `upsert` (merged exactly like `model`), and `"effort": "xhigh" | null,  # the thread's effort pick` to the record shape in the module docstring.

- [ ] **Step 4: Run the store tests to verify they pass**

Run: same command as Step 2. Expected: all pass.

- [ ] **Step 5: Write the failing vocabulary/table/settings tests**

Create `tests/test_effort_picks.py`:

```python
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
```

- [ ] **Step 6: Run them to verify they fail**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q tests/test_effort_picks.py`
Expected: ImportError on `_BUILTIN_MODEL_EFFORT` / `_EFFORT_NAME_RE`.

- [ ] **Step 7: Implement the vocabulary, table and settings fallback in `src/claude_handler.py`**

- `_EFFORT_NAME_RE` next to `_MODEL_NAME_RE`, with a one-line comment that `max` is thread/message-only.
- `_BUILTIN_MODEL_EFFORT` next to `_BUILTIN_MODEL_PRICES`.
- `_load_model_effort()` modelled on `_load_model_prices()`: read `cfg.get("effort")`; keep entries whose `str(v).lower()` matches `_EFFORT_NAME_RE` and is not `"max"`, lower-cased; log one `logger.warning` per dropped entry naming the key and value; return the kept dict when non-empty, else `dict(_BUILTIN_MODEL_EFFORT)` (also on `OSError`/`ValueError`/`TypeError`, with the same warning style as the other loaders). Assign `_MODEL_EFFORT = _load_model_effort()` next to `_MODEL_PRICES`.
- `_model_effort_default(model)`: substring match of every key except `"default"` against `(model or "").lower()`, in table order, like `_model_window`; fall back to `_MODEL_EFFORT.get("default")`.
- `_CLAUDE_SETTINGS`, `_load_settings_model(path=None)`: `json.load` the file, return `cfg["model"]` when it is a non-empty `str`, else `None`; any `OSError`/`ValueError`/`TypeError` → `None` (debug log). `_SETTINGS_MODEL = _load_settings_model()` right after `_MODEL_EFFORT`.

- [ ] **Step 8: Add the table to `model_context.json`**

Append after `"prices"` (keep the file valid JSON):

```json
  "_effort_comment": "Default reasoning effort per model family, used when neither the message tag, the thread nor the channel picks one (low|medium|high|xhigh; max is thread/message-only and is ignored here). Keys matched as substrings of the model id; 'default' when no key matches.",
  "effort": {
    "fable": "high",
    "opus": "xhigh",
    "sonnet": "high",
    "haiku": "medium",
    "default": "high"
  }
```

- [ ] **Step 9: Run the full suite**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q`
Expected: all pass (337 + the new tests).

- [ ] **Step 10: Commit**

```bash
git add src/session_store.py src/claude_handler.py model_context.json tests/test_session_store.py tests/test_effort_picks.py
git commit -m "feat: effort level vocabulary, per-model effort defaults, session store effort field"
```

---

### Task 2: `@@effort` markers — parse both pick kinds, record thread/channel effort picks

**Files:**
- Modify: `src/claude_handler.py` (`_MODEL_MARKER_RE`/`_parse_model_markers` lines 81–83, 179–193; notes 126–145; `__init__`/`initialize` 901–941; `_set_thread_model`/`_apply_model_markers`/`_set_channel_model` 1083–1216; `_resolve_channel_ids` 1345–1367; module docstring line 16–20)
- Modify: `tests/test_model_switch.py` (`TestParseModelMarkers`, two exact-string assertions)
- Modify: `tests/test_effort_picks.py`

**Interfaces:**
- Consumes: Task 1 names; `session_store.upsert(effort=)`.
- Produces:
  - `_PICK_MARKER_RE = re.compile(r"^\s*`?@@(model|effort)\s+(thread|channel)\s+([^\s`]+)`?\s*$", re.IGNORECASE)` — **replaces** `_MODEL_MARKER_RE`.
  - `_parse_pick_markers(reply: str) -> tuple[str, list[tuple[str, str, str]]]` yielding `(kind, scope, value)` lower-cased — **replaces** `_parse_model_markers`.
  - Notes: `_NOT_AN_EFFORT = "`{name}` isn't an effort level. Use low, medium, high, xhigh or max."`; `_MAX_NOT_FOR_CHANNEL = "max is for a thread or a single message — say 'use max for this thread' or start the message with [max]."`; `_NO_CHANNEL_ENTRY` becomes `"This channel has no projects.json entry, so it can't hold a default model or effort."`
  - `ClaudeHandler._thread_effort: dict[str, str]` (restored in `initialize` from records whose `"effort"` matches `_EFFORT_NAME_RE`).
  - `_set_thread_effort(self, thread_ts: str, level: str | None) -> None` (mirror of `_set_thread_model`).
  - `_channel_effort(self, channel: str) -> str | None` (mirror of `_channel_model`).
  - `async _set_channel_field(self, channel: str, key: str, value: str | None) -> str | None` — **replaces** `_set_channel_model`; same semantics (write/remove `key` on the entry, collapse to a plain string when only `path` is left, atomic save, `reload_projects`, returns a note or `None`).
  - `async _apply_pick_markers(self, reply, thread_ts, channel) -> tuple[str, list[str], bool]` — **replaces** `_apply_model_markers`.
  - Resolved channel config gains `"effort": str | None` (validated: a `str` matching `_EFFORT_NAME_RE` and not `"max"`, else warning `"Channel %s: ignoring invalid effort %r in projects.json."` and `None`).

- [ ] **Step 1: Update the marker tests in `tests/test_model_switch.py`**

Import `_parse_pick_markers` instead of `_parse_model_markers`; rename `TestParseModelMarkers` to `TestParsePickMarkers` with picks as 3-tuples (`("model", "thread", "fable")`, `("model", "channel", "default")`), and add:

```python
    def test_effort_and_model_markers_in_order(self):
        text, picks = _parse_pick_markers("@@effort thread XHIGH\n`@@model channel opus`\nok")
        assert text == "ok"
        assert picks == [("effort", "thread", "xhigh"), ("model", "channel", "opus")]

    def test_unknown_kind_is_text(self):
        assert _parse_pick_markers("@@speed thread fast") == ("@@speed thread fast", [])
```

Change the expected reply in `TestRefusals::test_channel_pick_without_projects_entry_notes_user` to end with `"so it can't hold a default model or effort."`, and add `assert h._channel_id_to_project["C1"]["effort"] is None` to `TestEffectiveModel::test_resolved_config_carries_model_and_key`.

- [ ] **Step 2: Write the failing effort-pick tests in `tests/test_effort_picks.py`**

```python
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
```

- [ ] **Step 3: Run both files to verify they fail**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q tests/test_model_switch.py tests/test_effort_picks.py`
Expected: ImportError on `_parse_pick_markers`; effort tests fail on missing attributes.

- [ ] **Step 4: Implement in `src/claude_handler.py`**

- Replace `_MODEL_MARKER_RE`/`_parse_model_markers` with `_PICK_MARKER_RE`/`_parse_pick_markers` (same shape; the tuple gains `kind` first; update the comment).
- Add the two notes; reword `_NO_CHANNEL_ENTRY`.
- `__init__`: `self._thread_effort: dict[str, str] = {}` next to `_thread_model`; `initialize`: restore `rec["effort"]` when it is a `str` matching `_EFFORT_NAME_RE`.
- `_set_thread_effort`, `_channel_effort`; rename `_set_channel_model` → `_set_channel_field(channel, key, value)` (parameterise the key in the body and the warning), and update its two existing callers (`_apply_…` and the undo in `_run_session`) to pass `"model"`.
- `_apply_pick_markers`: loop over `(kind, scope, value)`; `kind == "model"` keeps the existing body; `kind == "effort"`: `level = None if value == "default" else value`; a level not matching `_EFFORT_NAME_RE` → `_NOT_AN_EFFORT` note, `continue`; scope `thread` → `_set_thread_effort`; scope `channel` → `level == "max"` → `_MAX_NOT_FOR_CHANNEL` note, `continue`; else `refused = await self._set_channel_field(channel, "effort", level)` → note and `continue` when refused; otherwise `picked = True`. Update the docstring (both kinds) and the `_run_session` call site name.
- `_resolve_channel_ids`: `"effort": None` on string entries; on dict entries read and validate `value.get("effort")` as in the Interfaces block, mirroring the `model` validation.
- Module docstring: after the `model` sentence add `` ``effort`` is the channel's default reasoning effort (a thread's own pick wins; ``max`` is thread/message-only). ``

- [ ] **Step 5: Run the full suite**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/claude_handler.py tests/test_model_switch.py tests/test_effort_picks.py
git commit -m "feat: @@effort markers record per-thread and per-channel effort picks"
```

---

### Task 3: Resolve the run's effort and pass `--effort` on every spawn (prompt, env, re-run, undo)

**Files:**
- Modify: `src/claude_handler.py` (`_effective_model` 1060–1088; `_run_session` 1090–1140; `_FLOW_B_SYSTEM_PROMPT` 1402–1430; `_build_cmd` 1432–1464; `_run_claude` env block 1479–1483; notes `_SWITCH_FAILED`/`_RERUN_FAILED`/`_SWITCH_NOTE` 143–145)
- Modify: `tests/test_model_switch.py` (`env` fixture; exact strings)
- Modify: `tests/test_effort_picks.py`

**Interfaces:**
- Consumes: Task 1–2 names.
- Produces:
  - `_effective_effort(self, thread_ts: str, channel: str, model: str | None, once: str | None = None) -> tuple[str | None, str]` — `(level, source)`; source is one of `"tag"`, `"thread"`, `"channel"`, `"default"`, or `""` when `level` is `None`. Order: `once` → `_thread_effort` → `_channel_effort` → `_model_effort_default(model or _SETTINGS_MODEL)`.
  - `_runs_on(model: str | None, effort: str | None) -> str` (module-level): `"fable at high effort"`, `"the default model at high effort"`, `"fable"` when effort is `None`.
  - `ClaudeHandler._build_cmd(session_id=None, resume=None, plugin_dir=None, model=None, effort=None)` — appends `["--effort", effort]` right after the `--model` pair when `effort`; the system-prompt sentence becomes `f" This session currently runs on: {_runs_on(model, effort)}."`
  - `_run_session(..., effort_once: str | None = None)` keyword (callers wire it in Task 4).
  - Notes, exact: `_SWITCH_FAILED = "Couldn't run on {new}, so the switch was undone; this thread stays on {old}."` (formatted with `_runs_on` strings); `_RERUN_FAILED = "The pick is saved, but the run after it failed; please send the message again."`; `_SWITCH_NOTE = "\n\n[Bridge: the pick is saved; this session runs on {runs_on}. Now answer the message above.]"`.
  - Spawn log line (INFO), before every `_run_claude` in `_run_session`: `"Thread %s: model=%s effort=%s (%s)"` with `model or "default"`, `effort or "none"`, `source or "none"`.
  - FLOW_B prompt: two additions, verbatim, appended after the existing model paragraph (inside the parenthesised string, each starting with a space like the existing pieces):

    ```
     The user can likewise pick the reasoning effort for this thread or for the whole channel in plain words (e.g. 'use xhigh for this thread', 'think harder from now on', 'make high this channel's default effort', 'back to the default effort', ...). When they do, reply with ONLY a marker line — '@@effort thread <level>' or '@@effort channel <level>', or '@@effort thread default' / '@@effort channel default' to clear a pick — plus at most one short sentence, and do NOT start on the task: the bridge records the pick and re-sends the same message at the new effort. <level> is low, medium, high, xhigh or max; max is for a thread only, never a channel default. A model pick and an effort pick in one message take one marker line each. If the user asks for the effort this session already runs at, there is nothing to switch — just do what they asked.
    ```

    ```
     When delegating with the Agent tool, pass effort 'lower' for a mechanical, self-checkable brief (bounded search, grep-and-report, fetch-and-summarize) and 'higher' for one well-specified piece that needs more reasoning (planning, design, hard review); omit it otherwise, and never lower the effort on multi-step work — the extra turns cost more than the saved tokens.
    ```
  - Child env in `_run_claude`: after the token-strip loop, `env.pop("CLAUDE_CODE_EFFORT_LEVEL", None)` (comment: it beats `--effort` and removes the Agent tool's effort knob) and `env["CLAUDE_CODE_SNAPPY_PELICAN"] = "1"` (comment: unlocks the Agent tool's relative `effort: lower|higher`; harmless if a future CLI drops the flag).

- [ ] **Step 1: Pin the settings fallback in the shared fixture and update exact strings in `tests/test_model_switch.py`**

In the `env` fixture add `monkeypatch.setattr(claude_handler, "_SETTINGS_MODEL", None)` (so the family default comes from the model under test, or `"default"` → `high`). Then update:

- `TestThreadSwitch::test_marker_switches_and_reruns_once_on_resume`: prompt startswith `"use fable: do X\n\n[Bridge: the pick is saved; this session runs on fable at high effort."`
- `TestChannelPick::test_channel_pick_shadowed_by_thread_pick_still_answers_the_task`: `"the pick is saved; this session runs on opus at xhigh effort."`
- `TestSwitchThatCannotRun::test_rerun_failing_twice_undoes_thread_pick_and_keeps_session`: reply `== "Couldn't run on claude-opus-9-9 at xhigh effort, so the switch was undone; this thread stays on the default model at high effort.\n" + FAIL`
- `TestSwitchThatCannotRun::test_reason_enriched_failure_counts_as_a_failed_rerun`: startswith `"Couldn't run on claude-opus-9-9 at xhigh effort, so the switch was undone"`
- `TestSwitchThatCannotRun::test_failed_rerun_on_unchanged_model_keeps_the_pick`: reply `== "The pick is saved, but the run after it failed; please send the message again.\n" + FAIL`

(`test_default_clears_pick_and_reruns_without_flag` keeps `"runs on the default model" in prompt` and still passes.)

- [ ] **Step 2: Write the failing tests in `tests/test_effort_picks.py`**

```python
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
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "use fable at xhigh for this thread, then do X")) == "did X"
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
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "make low the channel default, then do X")) == "did X"
        assert [effort_flag(r["cmd"]) for r in h.runs] == ["xhigh", "xhigh"]
        assert h._channel_effort("C1") == "low"

    def test_refused_effort_with_accepted_model_still_reruns_once(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@model thread fable\n@@effort thread ultra", "ok"]), tmp_path)
        reply = asyncio.run(h.handle_thread_reply("C1", "T1", "hi"))
        assert reply == "ok\n`ultra` isn't an effort level. Use low, medium, high, xhigh or max."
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
```

- [ ] **Step 3: Run both files to verify they fail**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q tests/test_model_switch.py tests/test_effort_picks.py`
Expected: failures on `_effective_effort`, `--effort`, prompt text, env, and the changed strings.

- [ ] **Step 4: Implement in `src/claude_handler.py`**

- `_runs_on` (module-level, near `_join_notes`); the three notes reworded as in Interfaces.
- `_effective_effort` right after `_effective_model`/`_channel_model`.
- `_build_cmd(..., effort=None)`: the sentence and the flag as in Interfaces; update its comment to mention effort.
- `_FLOW_B_SYSTEM_PROMPT`: the two verbatim additions.
- `_run_claude`: the two env lines.
- `_run_session(..., effort_once=None)`: resolve `effort, source = self._effective_effort(thread_ts, channel, model, effort_once)` right after `model`; pass `effort=` to both `_build_cmd` calls on the first run; log the spawn line; snapshot `prev_thread_effort = self._thread_effort.get(thread_ts)` and `prev_channel_effort = self._channel_effort(channel)` next to the model snapshots; after a pick, `new_effort, new_source = self._effective_effort(thread_ts, channel, new_model, effort_once)`, rebuild `cmd` with both flags, log the spawn line again, `prompt += _SWITCH_NOTE.format(runs_on=_runs_on(new_model, new_effort))`; the "unchanged" branch tests `(new_model, new_effort) == (model, effort)`; the undo branch also restores the two effort picks (`_set_thread_effort` / `await self._set_channel_field(channel, "effort", prev_channel_effort)`) and formats `_SWITCH_FAILED` with `new=_runs_on(new_model, new_effort)`, `old=_runs_on(model, effort)`. Update the docstring to say "effective ``--model`` and ``--effort``".

- [ ] **Step 5: Run the full suite**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/claude_handler.py tests/test_model_switch.py tests/test_effort_picks.py
git commit -m "feat: resolve the run's effort and pass --effort on every claude spawn"
```

---

### Task 4: One-off `[level]` tag at the head of a message

**Files:**
- Modify: `src/claude_handler.py` (`_WORKTREE_TAG_RE`/`_parse_worktree_tag` lines 74–80, 161–176; `handle_message` 947–970; `handle_thread_reply` 972–1033; `_scrape_and_run` 1035–1058; module docstring 22–26)
- Modify: `tests/test_effort_picks.py`

**Interfaces:**
- Consumes: `_EFFORT_NAME_RE`, `_SAFE_LABEL_RE`, `_run_session(effort_once=)`.
- Produces:
  - `_LEADING_TAG_RE = re.compile(r"^(?:\s|[*_~]|<@[^>\s]+>)*\[([^\]]+)\]\s*")` — **replaces** `_WORKTREE_TAG_RE` (adds the mention alternative).
  - `_parse_leading_tags(text: str, *, labels: bool = True) -> tuple[str | None, str | None, str]` returning `(worktree_label, effort, remaining)` — **replaces** `_parse_worktree_tag`.
  - `_scrape_and_run(..., effort_once: str | None = None)`; `handle_message` and `handle_thread_reply` parse the tag and pass `effort_once` to every `_run_session` / `_scrape_and_run` call they make.

- [ ] **Step 1: Write the failing parser tests**

```python
from claude_handler import _parse_leading_tags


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
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q tests/test_effort_picks.py -k ParseLeadingTags`
Expected: ImportError on `_parse_leading_tags`.

- [ ] **Step 3: Implement `_parse_leading_tags`**

The prefix handling and the two-tag rule are not determined by the signature, so the body is fixed here:

```python
def _parse_leading_tags(text: str, *, labels: bool = True) -> tuple[str | None, str | None, str]:
    """Strip up to two leading ``[tag]``s: an effort level and/or a worktree label.

    Leading whitespace, Slack formatting markers and ``<@U…>`` mentions are
    skipped (and dropped with the tag). An effort word (any case) is always the
    one-off effort, never a label. With ``labels=False`` (thread replies) a
    non-effort tag stops parsing and stays in the text.
    """
    label = effort = None
    for _ in range(2):
        m = _LEADING_TAG_RE.match(text)
        if not m:
            break
        tag = m.group(1).strip()
        if _EFFORT_NAME_RE.match(tag.lower()):
            if effort is not None:
                break
            effort = tag.lower()
        elif labels and label is None and _SAFE_LABEL_RE.match(tag):
            label = tag
        else:
            break
        text = text[m.end():]
    return label, effort, text
```

Delete `_WORKTREE_TAG_RE` and `_parse_worktree_tag`; update the module docstring paragraph about `[label]` to mention the `[level]` effort tag (either order, thread replies take the effort tag only).

- [ ] **Step 4: Run the parser tests to verify they pass**

Run: same as Step 2. Expected: PASS.

- [ ] **Step 5: Write the failing end-to-end tests**

```python
class TestOneOffTag:
    def test_top_level_tag_sets_effort_for_that_run_only(self, tmp_path, env):
        h = make(tmp_path, env, replies=["ok", "ok2"])
        asyncio.run(h.handle_message("C1", "T1", "[max] think hard"))
        assert effort_flag(h.runs[0]["cmd"]) == "max"
        assert h.runs[0]["prompt"] == "think hard"
        assert "T1" not in h._thread_effort
        with_thread(h, tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "and now?"))
        assert effort_flag(h.runs[1]["cmd"]) == "high"        # back to the default

    def test_tag_and_worktree_label_together_in_either_order(self, tmp_path, env):
        wt = tmp_path / "hotfix"
        wt.mkdir()
        (wt / ".git").write_text("gitdir: elsewhere")
        h = make(tmp_path, env, replies=["ok", "ok"], mapping={"C1": str(tmp_path)})
        asyncio.run(h.handle_message("C1", "T1", "[hotfix] [xhigh] fix it"))
        asyncio.run(h.handle_message("C1", "T2", "[xhigh] [hotfix] fix it"))
        for ts, run in (("T1", h.runs[0]), ("T2", h.runs[1])):
            assert h._thread_config[ts] == (str(wt), None)
            assert effort_flag(run["cmd"]) == "xhigh" and run["prompt"] == "fix it"

    def test_thread_reply_tag_beats_thread_pick_and_survives_retry_and_scrape(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=[FAIL, FAIL, "scraped"]), tmp_path)
        h._thread_effort["T1"] = "low"
        assert asyncio.run(h.handle_thread_reply("C1", "T1", "<@UBOT> [max] go")) == "scraped"
        assert [effort_flag(r["cmd"]) for r in h.runs] == ["max", "max", "max"]
        assert h.runs[2]["prompt"].startswith("The following is a Slack conversation")  # scrape path
        assert h._thread_effort["T1"] == "low"

    def test_tag_applies_to_the_rerun_after_a_pick(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["@@effort thread high", "ok"]), tmp_path)
        asyncio.run(h.handle_thread_reply("C1", "T1", "[max] use high for this thread, then go"))
        assert [effort_flag(r["cmd"]) for r in h.runs] == ["max", "max"]
        assert h._thread_effort["T1"] == "high"
        assert h.runs[1]["prompt"].startswith("use high for this thread, then go")
```

- [ ] **Step 6: Run to verify they fail**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q tests/test_effort_picks.py -k OneOffTag`
Expected: FAIL (`--effort` is the default, tag text reaches the prompt).

- [ ] **Step 7: Wire the handlers**

- `handle_message`: `label, once, text = _parse_leading_tags(text)`; pass `effort_once=once` to `_run_session`.
- `handle_thread_reply`: first line `_, once, text = _parse_leading_tags(text, labels=False)`; pass `effort_once=once` to both `_run_session` calls and to `_scrape_and_run`.
- `_scrape_and_run(..., effort_once=None)`: pass through to `_run_session`.

- [ ] **Step 8: Run the full suite**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q`
Expected: all pass.

- [ ] **Step 9: Commit**

```bash
git add src/claude_handler.py tests/test_effort_picks.py
git commit -m "feat: a leading [level] tag sets the effort of that one message"
```

---

### Task 5: Effort in the live status line, previewable with `tools/preview_status.py`

**Files:**
- Modify: `src/claude_handler.py` (`_ProgressTracker.__init__` 555–585, `_meta` 805–842; `ClaudeHandler.__init__` 901–922; `_run_session`; `_run_claude` tracker construction 1546 and `finally` 1651–1653)
- Modify: `tools/preview_status.py`
- Modify: `tests/test_model_switch.py` (`SpyHandler._run_claude` records the label)
- Modify: `tests/test_effort_picks.py`
- Create: `tests/test_preview_status.py`

**Interfaces:**
- Consumes: `_effective_effort` `(level, source)` from Task 3.
- Produces:
  - `_effort_display(level: str | None, source: str) -> str` (module-level): `""` when `level` is `None`; `f"{level} (this message)"` when `source == "tag"`; else `level`.
  - `_ProgressTracker.__init__(self, start: float, *, effort: str = "")`; `_meta` appends `f"effort {self._effort}"` to the resource line (`line_b`) right after the model entry, only when non-empty. The `✅ Done` snapshot keeps it (same `_meta`).
  - `ClaudeHandler._effort_label: dict[str, str]` — thread_ts → display string of the run about to spawn; `_run_session` sets it immediately before each `_run_claude`; `_run_claude` builds `_ProgressTracker(loop.time(), effort=self._effort_label.get(thread_ts, ""))` and pops the key in its `finally` next to `_processes.pop`.
  - `tools/preview_status.py`: `run_scenario(effort: str) -> _ProgressTracker` feeds `SCENARIO` into a tracker built with that label; `main()` shows four panels titled `LIVE (while running)`, `LIVE (quiet — idle hint)`, `LIVE (one-off [max] message)` (from `run_scenario("max (this message)")`) and `FINAL SUMMARY (done)`, the first/second/fourth from `run_scenario("high")`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_model_switch.py`, make `SpyHandler._run_claude` record the label: `self.runs.append({"cmd": cmd, "prompt": prompt, "effort": self._effort_label.get(thread_ts, "")})` (signature unchanged).

In `tests/test_effort_picks.py`:

```python
from claude_handler import _ProgressTracker, _effort_display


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

    def test_run_claude_builds_the_tracker_with_the_thread_label_and_clears_it(self, tmp_path, monkeypatch):
        from test_claude_handler import FakeProcess, _patch_subprocess
        made = {}

        class Spy(_ProgressTracker):
            def __init__(self, start, *, effort=""):
                made["effort"] = effort
                super().__init__(start, effort=effort)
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

    def test_run_session_labels_a_sticky_run(self, tmp_path, env):
        h = with_thread(make(tmp_path, env, replies=["ok"]), tmp_path)
        h._thread_effort["T1"] = "xhigh"
        asyncio.run(h.handle_thread_reply("C1", "T1", "hi"))
        assert h.runs[0]["effort"] == "xhigh"
```

Create `tests/test_preview_status.py`:

```python
"""tools/preview_status.py renders the effort segment of the live status line."""

import subprocess
import sys
from pathlib import Path


def test_preview_status_shows_effort_segments():
    tool = Path(__file__).resolve().parent.parent / "tools" / "preview_status.py"
    out = subprocess.run([sys.executable, str(tool)], capture_output=True, text=True,
                         check=True, timeout=60).stdout
    assert "· effort high" in out
    assert "=== LIVE (one-off [max] message) ===" in out
    assert "· effort max (this message)" in out
```

- [ ] **Step 2: Run to verify they fail**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q tests/test_effort_picks.py -k StatusLine tests/test_preview_status.py tests/test_model_switch.py`
Expected: ImportError on `_effort_display`; `SpyHandler` fails on `_effort_label`; preview test fails on the missing panel.

- [ ] **Step 3: Implement**

- `_effort_display` near `_runs_on`.
- `_ProgressTracker`: keyword-only `effort` stored as `self._effort`; `_meta` line as in Interfaces (keep the model entry first).
- `ClaudeHandler.__init__`: `self._effort_label: dict[str, str] = {}` with a comment explaining the handoff (see "Decisions" 5).
- `_run_session`: `self._effort_label[thread_ts] = _effort_display(effort, source)` before the first `_run_claude`, and `_effort_display(new_effort, new_source)` before the re-run loop (inside the loop is fine too — set it before each call).
- `_run_claude`: tracker construction and the `finally` pop.
- `tools/preview_status.py`: `run_scenario`, the extra panel, and update the module docstring ("…and the effort segment, both sticky and one-off"). `SCENARIO` events are mutated in place by the usage fill-in; feeding them twice is fine (same values).

- [ ] **Step 4: Run the full suite and eyeball the preview**

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q`
Expected: all pass.

Run: `cd /home/node/proj/csb-effort && /home/node/proj/claude-slack-bridge/.venv/bin/python tools/preview_status.py`
Expected: the grey resource line reads `… · 12 turns · opus-4-8 · effort high` in the live/done panels and `… · effort max (this message)` in the one-off panel.

- [ ] **Step 5: Commit**

```bash
git add src/claude_handler.py tools/preview_status.py tests/test_model_switch.py tests/test_effort_picks.py tests/test_preview_status.py
git commit -m "feat: show the run's effort in the live status line; preview it with preview_status.py"
```

---

### Task 6: Documentation and example config

**Files:**
- Modify: `README.md` (lines 20–21), `docs/slack-to-claude-projects.md` (after the `model` block at line 89–95; a new section before `## Worktrees` at line 129), `projects.json.example`, `.env.example`.

**Interfaces:** none (prose only); terms must match the code: `@@effort`, `[level]`, `"effort"`, `model_context.json` `"effort"`, `CLAUDE_CODE_EFFORT_LEVEL`.

- [ ] **Step 1: README**

After the "Pick the model in plain words" bullet add:

```markdown
- **Pick the reasoning effort the same way** — "use xhigh for this thread", "make high this channel's default effort", "back to the default effort"; or start a message with `[xhigh]` / `[max]` to apply it to that one run (writing `ultrathink` in the text also works, as in the CLI). Per run: one-off tag → thread pick → channel `"effort"` in `projects.json` → per-model default in `model_context.json` (Fable high, Opus xhigh, Sonnet high, Haiku medium). `max` is for a thread or a single message, never a channel default. The bridge passes `--effort` on every run, so the CLI's own settings never decide; subagents inherit the level and Claude may step one down/up for delegated work.
```

In the "Live progress" bullet change `turns, model, elapsed` to `turns, model, effort, elapsed`.

- [ ] **Step 2: `docs/slack-to-claude-projects.md`**

After the `model` example block add:

```markdown
**Optional `effort`** — the channel's default reasoning effort: `low`, `medium`, `high` or `xhigh` (`max` is refused here — it is for a thread or a single message). Set it by hand and `./reload-mapping.sh`, or tell the bot "make high this channel's default effort". A thread's own pick wins over it.

```json
{
  "#my-project": { "path": "/path/to/project", "model": "fable", "effort": "high" }
}
```
```

Before `## Worktrees` add a `## Reasoning effort` section covering, in this order: (1) sticky picks in plain words (thread / channel / `default` to clear), with the precedence line "one-off tag → thread pick → channel `effort` → per-model default in `model_context.json` (`fable: high`, `opus: xhigh`, `sonnet: high`, `haiku: medium`, `default: high`; edit the file and restart to change it)"; (2) the one-off tag: `[low|medium|high|xhigh|max]` at the start of a top-level message **or** a thread reply, after any `@mentions`; combinable with a worktree label in either order (`[hotfix] [max] …` / `[max] [hotfix] …`); a tag anywhere else is plain text; `ultrathink` works as in the CLI; (3) `max`: thread or message only, and a `[max]` message spawns max subagents, which is where it gets expensive; (4) model switches: a sticky effort pick survives a model switch, with no pick the default follows the new model family; models without xhigh/max are clamped to high by the CLI silently; (5) two caveats: a worktree named after an effort word can't be tagged (`[high]` is an effort), and a `[max]` message that also asks for a sticky pick runs at max but may not record the pick — send the sticky request on its own; (6) what the bridge passes: `--effort` on every run, `CLAUDE_CODE_EFFORT_LEVEL` removed from the child env (it would silently override the flag), `CLAUDE_CODE_SNAPPY_PELICAN=1` so Claude can pass `effort: "lower" | "higher"` to subagents.

- [ ] **Step 3: `projects.json.example` and `.env.example`**

Add `"effort": "high"` after `"model": "fable"` in the `C012AB3CD45` entry.

In `.env.example`, after the `IDLE_TIMEOUT_SECONDS` line add:

```
# --- Reasoning effort ---
# The bridge passes --effort on every claude run (one-off [level] tag → thread
# pick → channel "effort" in projects.json → per-model table in model_context.json),
# so do NOT set CLAUDE_CODE_EFFORT_LEVEL here: it reaches every claude child and
# silently overrides the --effort flag (and removes the Agent tool's effort knob).
```

- [ ] **Step 4: Verify**

Run: `cd /home/node/proj/csb-effort && grep -c "effort" README.md docs/slack-to-claude-projects.md projects.json.example .env.example && python3 -c "import json; json.load(open('projects.json.example'))" && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q`
Expected: each file reports a count ≥ 1, the example parses, all tests pass.

- [ ] **Step 5: Commit**

```bash
git add README.md docs/slack-to-claude-projects.md projects.json.example .env.example
git commit -m "docs: pick the reasoning effort in plain words or with a [level] tag; projects.json \"effort\" key"
```

---

## Deploy notes (not tasks)

1. **Preview and approve the status line** before anything goes live: run `tools/preview_status.py` in the worktree and get the user's approval of the `effort …` segment (spec §6.8; project rule "preview before deploy").
2. **Delete `CLAUDE_CODE_EFFORT_LEVEL` from the live `.env`** at `/home/node/proj/claude-slack-bridge/.env` (spec §6.7). `run-daemon.sh` exports the whole `.env` into the daemon's environment at start, so until the daemon restarts the variable is still set in the parent — harmless, because `_run_claude` now pops it from every child.
3. **Merge order:** `feat/thread-model` must reach `daily` before or together with `feat/effort`; merge `feat/effort` into `daily`, then deploy with `setsid bash deploy-reload.sh &` (never a bare `pm2 reload` from a bridge session). Confirm via a new `Starting…` log line and a changed PID.
4. **Smoke check in Slack:** a `[max] …` message shows `effort max (this message)` in the status line; "use xhigh for this thread" re-runs the message and the next reply's status line shows `effort xhigh`; "make max this channel's default" is refused with the note.
5. **Interactive terminal sessions** keep reading the legacy `effortLevel: xhigh` from `~/.claude/settings.json` (spec §6.6: out of scope here).
