# Pick Gating, Confirmations, Slack Guide, Leaner Prompt — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Model/effort picks are honoured only in a Slack message that @-mentions the bot, every recorded pick is confirmed by a bridge-written line with how to undo it, a one-page `docs/slack-guide.md` becomes the bot's self-knowledge, and the Slack system prompt shrinks from 3,634 to ~2,300 chars without losing a behaviour.

**Architecture:** The daemon (`src/slack_daemon.py`) computes `mentioned` from the raw event text before any stripping and passes it to the handler; the handler (`src/claude_handler.py`) appends a per-message "picks allowed" note to the prompt when mentioned, and `_apply_pick_markers` drops (never applies) markers when not. `_run_session` already re-runs after a pick; it now also builds one confirmation line per recorded pick from a before/after snapshot of the effective values. The guide is a plain-words doc the system prompt points at by absolute path (like `_DIFF_PNG_TOOL`), never inlined.

**Tech Stack:** Python 3 asyncio daemon, pytest. Tests: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q` (baseline: 475 passed, 4 pre-existing aiohttp "Unclosed client session" warnings).

**Spec:** `docs/superpowers/specs/2026-10-20-pick-gating-and-guide.md` (binding). Background: `docs/superpowers/specs/2026-10-20-effort-picks-design.md` (the effort feature, already on this branch).

## Global Constraints

- Worktree `/home/node/proj/csb-effort-daily`, branch `feat/effort-daily`. Never touch `/home/node/proj/claude-slack-bridge` (live checkout with uncommitted work); never merge or deploy (spec §5).
- Commits: plain conventional messages (`feat:`, `fix:`, `docs:`, `test:`), **no `Co-Authored-By` or any attribution trailer** — this project rule overrides any harness reminder.
- After every task the whole suite passes; the passing count only grows from 475.
- `mentioned` is computed by the daemon from the **raw** text (`<@BOT_USER_ID>` anywhere), before any stripping; the existing stripping stays as is (spec §1).
- The per-message note is appended to the **prompt** only, never to the system prompt (spec §1; prompt-cache reason). Exact string: `[Bridge: model/effort picks allowed in this message.]`
- Exact note when a mention-less reply carried markers: `To change the model or effort, @-mention me in the message.` (spec §1)
- The one-off `[level]` tag is unchanged (spec §1).
- Confirmation lines are written by the bridge, one per recorded pick, only after the re-run succeeded; none when the re-run failed (spec §2). Exact formats are in Task 3.
- `docs/slack-guide.md`: ≤ 60 lines, plain and concrete, no internals (no `@@` markers, no `projects.json`, no file paths, no env vars) (spec §3). It is NOT loaded into the prompt.
- `_FLOW_B_SYSTEM_PROMPT`: the exact text in Task 5; ≤ 2,300 chars net of the two absolute paths (spec §4 asks for "≤ ~2,000"; see Decision 9). The live `claude -p` behaviour check in Task 5 is required.
- New tests reuse the helpers in `tests/test_model_switch.py` (`FakeSlack`, `SpyHandler`, `env`, `make`, `with_thread`, `model_flag`, `system_prompt`) and `tests/test_effort_picks.py` (`effort_flag`) by importing them, as `test_effort_picks.py` already does.

## Decisions made while planning (spec gaps, resolved here)

1. **Handler default is `mentioned=True`.** The daemon is the only real caller and always passes the computed value. A fail-open default keeps the ~45 existing pick tests (which call `handle_thread_reply` without the kwarg) valid; the gating tests pass `mentioned=False` explicitly. Daemon tests pin that the real value is passed on both paths.
2. **The allowed note is always the last thing in the prompt**: after the attachment note and the context nudge, and on the re-run after `_SWITCH_NOTE`. "The message carries the note" is then literally "ends with it", and the existing `startswith(...)` prompt assertions keep passing. Seven exact-prompt assertions gain the suffix (listed in Task 1).
3. **A mention-less reply that carried markers keeps its text** (minus the marker lines) and gets the note once, even if Claude did no task work. Task 1 is the safety net; the prompt rule in Task 5 (plus probe (c)) is what stops Claude emitting the marker at all.
4. **Confirmation "was"/"now" semantics.** Thread scope = the thread's effective value ignoring any one-off tag (thread pick → channel pick → `CLAUDE_MODEL` / family effort default). Channel scope = the channel's pick, else what a pick-less thread on this model would get (`CLAUDE_MODEL`, or the model family's effort default). A set shows the picked value; a clear shows the fallback ("cleared, now …"). "(was X)" is always shown, even when X equals the new value. Picks recorded on the re-run reply (applied, never re-run again) are confirmed too, with "was" = the state between the two runs. The `_RERUN_FAILED` case ("The pick is saved, but the run after it failed") shows no confirmation — the spec gates confirmations on a successful re-run and that note already says the pick is saved.
5. **Icons:** 🎚️ for effort (the spec's example), 🧠 for model. Scope labels: "Effort for this thread", "Default effort for this channel", "Model for this thread", "Default model for this channel".
6. **`_apply_pick_markers` returns the recorded picks** (`list[(kind, scope, value|None)]`, marker order) instead of a bool; `_run_session` is its only caller (no test calls it directly).
7. **Daemon:** `mentioned` is computed once in `_handle_slack_message` for both paths (a top-level message is always mentioned because of the existing guard, but the variable is still passed, not hard-coded). `_handle_app_mention` delegates to `_handle_slack_message`, so the computation covers that path; a test pins it.
8. **No existing prompt-substring test changes wording.** The new prompt keeps every substring those tests look for (`'@@model thread <model>'`, `'@@effort thread <level>'`, `max is for a thread only, never a channel default`, `pass effort 'lower'`, `never lower the effort on multi-step work`, `@@attach`, `absolute path`, ```` ```diff ````, `str(_DIFF_PNG_TOOL)`, `already runs on`). Task 5 only adds assertions.
9. **Prompt size:** the text in Task 5 is 2,291 chars in this worktree (2,297 on the live checkout path), 2,189 net of the two absolute paths, versus 3,634 today (−37%). Getting to 2,000 would mean dropping a behaviour (the four explicit marker forms, the 53-char note, the undo-free subagent reason); the test pins ≤ 2,300 net of paths so the next "small addition" trips it.
10. **Guide keyword test** asserts substrings (one per feature), not a line count; "phone version" pins diffs and "live status" pins the status line.
11. **README's live-status sentence is stale** ("the message keeps the full panel with a ✅ Done headline"): the code deletes the status message once the reply is posted and puts the files list + grey line under the reply (`_handle_claude_new_message`, `_reply_footer_blocks`). The guide says what the code does; Task 4 fixes that one README sentence so the two don't contradict.
12. **Out of scope, observed:** Slack sends both a `message` and an `app_mention` event for one mention; de-duplication rests on the existing `_active_threads` guard. Not touched.

## File Structure

- Modify `src/claude_handler.py` — `_PICKS_ALLOWED_NOTE`, `_MENTION_TO_PICK`; `mentioned` on `handle_message`, `handle_thread_reply`, `_scrape_and_run`, `_run_session`, `_apply_pick_markers`; `_CONFIRM_*` tables, `_pick_confirmation()`, `ClaudeHandler._pick_state()`; `_SLACK_GUIDE`; `_FLOW_B_SYSTEM_PROMPT`.
- Modify `src/slack_daemon.py` — `_handle_slack_message` computes `mentioned`; `_handle_claude_new_message` / `_handle_claude_thread_reply` pass it through.
- Create `docs/slack-guide.md`, `tests/test_pick_gating.py`, `tests/test_pick_confirmations.py`, `tests/test_slack_guide.py`.
- Modify `tests/test_slack_daemon.py` (mention tests + 8 stub signatures), `tests/test_claude_handler_attachments.py` and `tests/test_effort_picks.py` (prompt suffix), `tests/test_model_switch.py` and `tests/test_effort_picks.py` (replies gain a confirmation line).
- Modify `README.md`, `docs/slack-to-claude-projects.md`, `CLAUDE.md`.

## Review Focus

1. A thread reply whose mention sits mid-text (`ask <@U_bot> to use xhigh`): a person expects it to count as a mention and the text to reach Claude intact. Pinned by Task 2 `TestThreadReplyMention::test_mid_text_mention_counts_and_stays`.
2. The same reply arriving as an `app_mention` event: expected the same gating result, not a silently different path. Pinned by Task 2 `TestThreadReplyMention::test_app_mention_event_takes_the_same_path`.
3. A mention-less reply whose resume fails and falls to the scrape path: expected the gate (and the absent note) to hold on the scrape run too. Pinned by Task 1 `TestUnmentionedPicks::test_gate_holds_on_the_resume_retry_and_the_scrape_fallback`.
4. `[max] use xhigh for this thread`: expected the confirmation to describe the thread's setting (xhigh, was high), not this message's max. Pinned by Task 3 `TestOnReply::test_one_off_tag_does_not_leak_into_was_now`.
5. A pick Claude emits on the re-run reply (applied without another re-run): expected to be visible like any other pick. Pinned by Task 3 `TestOnReply::test_pick_on_the_rerun_reply_is_confirmed_too`.

---

### Task 1: Handler-side gating — the allowed note, and markers dropped when not mentioned

**Files:**
- Modify: `src/claude_handler.py` (notes block ~line 245–276; `handle_message` 1476–1500; `handle_thread_reply` 1502–1568; `_scrape_and_run` 1570–1599; `_run_session` 1661–1730; `_apply_pick_markers` 1732–1790)
- Modify: `tests/test_claude_handler_attachments.py:36,51,74,100`, `tests/test_effort_picks.py:334,350,359`
- Create: `tests/test_pick_gating.py`

**Interfaces:**
- Consumes: `_parse_pick_markers`, `_join_notes`, `_SWITCH_NOTE`, `_NEW_SESSION_NOTE` (existing).
- Produces (Tasks 2, 3, 5 rely on these):
  - `_PICKS_ALLOWED_NOTE: str = "[Bridge: model/effort picks allowed in this message.]"` (module constant, bare — callers prepend `"\n\n"`).
  - `_MENTION_TO_PICK: str = "To change the model or effort, @-mention me in the message."`
  - `ClaudeHandler.handle_message(self, channel, message_ts, text, files=None, progress_cb=None, *, mentioned: bool = True) -> str`
  - `ClaudeHandler.handle_thread_reply(self, channel, thread_ts, text, files=None, progress_cb=None, *, mentioned: bool = True) -> str`
  - `ClaudeHandler._scrape_and_run(..., effort_once=None, mentioned: bool = True) -> str`
  - `ClaudeHandler._run_session(..., effort_once=None, mentioned: bool = True) -> str`
  - `ClaudeHandler._apply_pick_markers(self, reply, thread_ts, channel, *, mentioned: bool = True) -> tuple[str, list[str], bool]` (third element becomes a list in Task 3).

- [ ] **Step 1: Write the failing tests — `tests/test_pick_gating.py`**

```python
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
        rec = session_store.load(tmp_path / "sessions.json")["T1"]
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
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest tests/test_pick_gating.py -q`
Expected: ImportError on `_MENTION_TO_PICK` / `_PICKS_ALLOWED_NOTE`.

- [ ] **Step 3: Add the two constants in `src/claude_handler.py`**, right after `_SWITCH_NOTE` (~line 272):

```python
# Appended (last) to a message's prompt only when that message @-mentions the
# bot: the system prompt says picks are honoured only in a message carrying it.
# Never in the system prompt — a per-message change there would invalidate the
# thread's prompt cache.
_PICKS_ALLOWED_NOTE = "[Bridge: model/effort picks allowed in this message.]"
# Appended once when a mention-less message's reply carried pick markers (they
# are removed from the reply and not applied).
_MENTION_TO_PICK = "To change the model or effort, @-mention me in the message."
```

- [ ] **Step 4: Plumb `mentioned` through the handler**

  - `handle_message` and `handle_thread_reply`: add the keyword-only `mentioned: bool = True` (signatures in Interfaces) and pass `mentioned=mentioned` to every `_run_session(...)` call (the resume call, its retry) and to `_scrape_and_run(...)`.
  - `_scrape_and_run`: add `mentioned: bool = True` after `effort_once` and pass it to `_run_session`.
  - `_run_session`: add `mentioned: bool = True` after `effort_once`. Compute `allowed = ("\n\n" + _PICKS_ALLOWED_NOTE) if mentioned else ""`; run the first `_run_claude` with `prompt + allowed`; call `_apply_pick_markers(reply, thread_ts, channel, mentioned=mentioned)` (both call sites); build the re-run prompt as `prompt += _SWITCH_NOTE.format(runs_on=...) + allowed` so the note stays last. Update the docstring: picks are applied only when the message mentioned the bot.
  - `_apply_pick_markers`: add keyword-only `mentioned: bool = True`. After `text, picks = _parse_pick_markers(reply)` and the existing `if not picks: return reply, [], False`, add: when `not mentioned`, log at INFO (`"Thread %s: %d pick marker(s) dropped — the message didn't @-mention the bot."`) and `return text, [_MENTION_TO_PICK], False`. Update the docstring.

- [ ] **Step 5: Update the seven exact-prompt assertions that now carry the suffix**

  - `tests/test_claude_handler_attachments.py`: import `_PICKS_ALLOWED_NOTE` from `claude_handler`, define `ALLOWED = "\n\n" + _PICKS_ALLOWED_NOTE` at module level, and append `+ ALLOWED` to the expected prompt in the four assertions (lines 36, 51 — becomes `"plain text" + ALLOWED` —, 74, 100).
  - `tests/test_effort_picks.py`: add `_PICKS_ALLOWED_NOTE` to the `from claude_handler import (...)` list, define `ALLOWED = "\n\n" + _PICKS_ALLOWED_NOTE` near `effort_flag`, and change line 334 to `== "think hard" + ALLOWED`, line 350 to `run["prompt"] == "fix it" + ALLOWED`, line 359 to `r["prompt"] == "go" + ALLOWED`.

- [ ] **Step 6: Run the whole suite**

Run: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q`
Expected: `486 passed` (475 + 11), 4 aiohttp warnings.

- [ ] **Step 7: Commit**

```bash
cd /home/node/proj/csb-effort-daily
git add src/claude_handler.py tests/test_pick_gating.py tests/test_claude_handler_attachments.py tests/test_effort_picks.py
git commit -m "feat: honour model/effort picks only in a message that mentions the bot"
```

---

### Task 2: The daemon computes `mentioned` from the raw text and passes it through

**Files:**
- Modify: `src/slack_daemon.py` (`_handle_slack_message` 346–417; `_handle_claude_new_message` 496–537; `_handle_claude_thread_reply` 539–578)
- Modify: `tests/test_slack_daemon.py` (`TestThreadReplyMention` 63–92; stub signatures at lines 72, 105, 127, 148, 230, 251, 272, 293, 308)

**Interfaces:**
- Consumes: Task 1's `handle_message(..., mentioned=)` / `handle_thread_reply(..., mentioned=)`.
- Produces: `SlackDaemon._handle_claude_new_message(self, channel, message_ts, text, trigger_ts, raw_files=None, *, mentioned: bool = True)`; `SlackDaemon._handle_claude_thread_reply(self, channel, thread_ts, text, trigger_ts, raw_files=None, *, mentioned: bool = True)`. Both pass `mentioned=mentioned` to the handler.

- [ ] **Step 1: Write the failing tests** — rework `TestThreadReplyMention` in `tests/test_slack_daemon.py` and add a class:

```python
class TestThreadReplyMention:
    """A leading bot mention is dropped from thread replies so '/cmd' lands first;
    a mention ANYWHERE in the raw text makes the message 'mentioned' (picks allowed)."""

    def _reply(self, monkeypatch, text, via_app_mention=False):
        d = make_daemon(monkeypatch)
        d._bot_user_id = "U_bot"
        monkeypatch.setattr(d._access_control, "is_allowed", lambda **k: True)
        seen = []

        async def fake_reply(channel, thread_ts, text, event_ts, raw_files, *, mentioned):
            seen.append((text, mentioned))

        monkeypatch.setattr(d, "_handle_claude_thread_reply", fake_reply)
        event = {"user": "U_human", "channel": "C1", "thread_ts": "100.1", "ts": "200.9", "text": text}

        async def run():
            await (d._handle_app_mention(event) if via_app_mention else d._handle_slack_message(event))
            await asyncio.sleep(0)  # let the created reply task run

        asyncio.run(run())
        return seen[0]

    def test_strips_leading_mention_and_spaces(self, monkeypatch):
        assert self._reply(monkeypatch, "<@U_bot> /bias is it worth it?") == ("/bias is it worth it?", True)
        assert self._reply(monkeypatch, " /bias is it worth it?") == ("/bias is it worth it?", False)

    def test_keeps_other_and_mid_message_mentions(self, monkeypatch):
        assert self._reply(monkeypatch, "<@U_dana> look") == ("<@U_dana> look", False)
        assert self._reply(monkeypatch, "ask <@U_bot> about it") == ("ask <@U_bot> about it", True)

    def test_mid_text_mention_counts_and_stays(self, monkeypatch):
        assert self._reply(monkeypatch, "please <@U_bot> use xhigh for this thread") == \
            ("please <@U_bot> use xhigh for this thread", True)

    def test_plain_reply_is_not_mentioned(self, monkeypatch):
        assert self._reply(monkeypatch, "use xhigh for this thread") == ("use xhigh for this thread", False)

    def test_app_mention_event_takes_the_same_path(self, monkeypatch):
        assert self._reply(monkeypatch, "<@U_bot> use xhigh", via_app_mention=True) == ("use xhigh", True)


class TestMentionedReachesTheHandler:
    def test_top_level_message_is_mentioned(self, monkeypatch):
        d = make_daemon(monkeypatch)
        d._bot_user_id = "U_bot"
        monkeypatch.setattr(d._access_control, "is_allowed", lambda **k: True)
        seen = []

        async def fake_new(channel, message_ts, text, trigger_ts, raw_files, *, mentioned):
            seen.append((text, mentioned))

        monkeypatch.setattr(d, "_handle_claude_new_message", fake_new)

        async def run():
            await d._handle_slack_message({"user": "U_human", "channel": "C1", "ts": "100.1", "text": "<@U_bot> hi"})
            await asyncio.sleep(0)

        asyncio.run(run())
        assert seen == [("hi", True)]

    def test_thread_reply_passes_mentioned_to_the_handler(self, monkeypatch):
        d = make_daemon(monkeypatch)
        seen = {}

        async def fake(channel, thread_ts, text, files=None, progress_cb=None, *, mentioned):
            seen["m"] = mentioned
            return "r"

        async def fake_post(channel, thread_ts, text, footer_blocks=None):
            return None

        monkeypatch.setattr(d._claude, "handle_thread_reply", fake)
        monkeypatch.setattr(d, "_post_response", fake_post)
        asyncio.run(d._handle_claude_thread_reply("C1", "100.1", "more", "200.9", mentioned=False))
        assert seen["m"] is False

    def test_new_message_passes_mentioned_to_the_handler(self, monkeypatch):
        d = make_daemon(monkeypatch)
        seen = {}

        async def fake(channel, message_ts, text, files=None, progress_cb=None, *, mentioned):
            seen["m"] = mentioned
            return "r"

        async def fake_post(channel, thread_ts, text, footer_blocks=None):
            return None

        monkeypatch.setattr(d._claude, "handle_message", fake)
        monkeypatch.setattr(d, "_post_response", fake_post)
        asyncio.run(d._handle_claude_new_message("C1", "100.1", "hi", "100.1", mentioned=True))
        assert seen["m"] is True
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest tests/test_slack_daemon.py -q -k "Mention"`
Expected: FAIL — `fake_reply() missing 1 required keyword-only argument: 'mentioned'` / `unexpected keyword argument 'mentioned'`.

- [ ] **Step 3: Implement in `src/slack_daemon.py`**

  - In `_handle_slack_message`, right after `event_ts: str = event.get("ts", "")` (line 370), move `mention_tag = f"<@{self._bot_user_id}>"` up from Case 3 and add `mentioned = mention_tag in text` with a comment: picks are honoured only in a message that @-mentions the bot — computed from the raw text, before the stripping below. Use `mention_tag` in the existing thread-reply strip and in Case 3 (delete the later duplicate definition).
  - Pass `mentioned=mentioned` to `_handle_claude_thread_reply(channel, thread_ts, text, event_ts, raw_files, mentioned=mentioned)` and `_handle_claude_new_message(channel, message_ts, text, message_ts, raw_files, mentioned=mentioned)`.
  - `_handle_claude_new_message` / `_handle_claude_thread_reply`: add the keyword-only `mentioned: bool = True` and pass `mentioned=mentioned` to `self._claude.handle_message(...)` / `self._claude.handle_thread_reply(...)`.

- [ ] **Step 4: Give the eight existing stubs the new keyword** — in `tests/test_slack_daemon.py` add `mentioned=True` as a trailing parameter to each: `fake_handle_message` (105, 230, 251, 272), `fake_reply` (127, 308), `boom` (148, 293). Line 72's `fake_reply` is replaced by Step 1.

- [ ] **Step 5: Run the whole suite**

Run: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q`
Expected: `492 passed` (486 + 6 new; the two reworked tests keep their names).

- [ ] **Step 6: Commit**

```bash
cd /home/node/proj/csb-effort-daily
git add src/slack_daemon.py tests/test_slack_daemon.py
git commit -m "feat: the daemon tells the handler whether the message @-mentioned the bot"
```

---

### Task 3: Bridge-written confirmation line for every recorded pick

**Files:**
- Modify: `src/claude_handler.py` (notes block after `_MENTION_TO_PICK`; `_run_session`; `_apply_pick_markers`; new `_pick_state` next to `_effective_effort` ~line 1616)
- Modify: `tests/test_model_switch.py`, `tests/test_effort_picks.py` (replies that now end with a confirmation line)
- Create: `tests/test_pick_confirmations.py`

**Interfaces:**
- Consumes: `_effective_model`, `_effective_effort`, `_channel_model`, `_channel_effort`, `_model_effort_default`, `_SETTINGS_MODEL`, `_join_notes`; Task 1's `mentioned`.
- Produces:
  - `_pick_confirmation(kind: str, scope: str, value: str | None, was: str | None, after: str | None) -> str` — pure; `value` None = a clear; `was` = the effective value before the pick; `after` = the effective value once applied (the "now" of a clear); None displays as `the default model` / `the default effort`.
  - `ClaudeHandler._pick_state(self, thread_ts: str, channel: str) -> dict[tuple[str, str], str | None]` — effective value per `(kind, scope)` (Decision 4).
  - `_apply_pick_markers(...) -> tuple[str, list[str], list[tuple[str, str, str | None]]]` — third element is now the recorded picks in marker order (`value` None for a clear); empty when nothing was recorded or `mentioned` is False.

- [ ] **Step 1: Write the failing tests — `tests/test_pick_confirmations.py`**

```python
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
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest tests/test_pick_confirmations.py -q`
Expected: ImportError on `_pick_confirmation`.

- [ ] **Step 3: Add the templates and `_pick_confirmation` in `src/claude_handler.py`**, right after `_MENTION_TO_PICK`:

```python
# One line per recorded pick, appended once the re-run after it succeeded
# (see _run_session): scope, new value, previous effective value, how to undo.
_CONFIRM_SCOPE = {
    ("model", "thread"): "🧠 Model for this thread",
    ("model", "channel"): "🧠 Default model for this channel",
    ("effort", "thread"): "🎚️ Effort for this thread",
    ("effort", "channel"): "🎚️ Default effort for this channel",
}
_CONFIRM_UNDO = {
    ("model", "thread"): "back to the default model",
    ("model", "channel"): "back to the default model for this channel",
    ("effort", "thread"): "back to the default effort",
    ("effort", "channel"): "back to the default effort for this channel",
}
_CONFIRM_RESTORE = {  # {was} = the value the clear removed
    ("model", "thread"): "use {was} for this thread",
    ("model", "channel"): "make {was} this channel's default model",
    ("effort", "thread"): "use {was} for this thread",
    ("effort", "channel"): "make {was} this channel's default effort",
}
_NO_VALUE = {"model": "the default model", "effort": "the default effort"}
```

`_pick_confirmation(kind, scope, value, was, after)`: a set renders `f'{label}: {value} (was {was_s}) — say "{undo}" to undo.'`; a clear renders `f"{label}: cleared, now {after_s} (was {was_s})"` plus ` — say "{restore}" to restore it` only when `was` is not None, then `.`; `was_s`/`after_s` substitute `_NO_VALUE[kind]` for None. The `TestFormat` rows are the contract.

- [ ] **Step 4: Add `ClaudeHandler._pick_state`** next to `_effective_effort`:

```python
    def _pick_state(self, thread_ts: str, channel: str) -> dict[tuple[str, str], str | None]:
        """Effective value per (kind, scope), for confirmation lines.

        Thread scope: what this thread runs on (no one-off tag). Channel scope:
        the channel's pick, else what a pick-less thread on this model gets
        (CLAUDE_MODEL / the model family's effort default). None = nothing set.
        """
        model = self._effective_model(thread_ts, channel)
        return {
            ("model", "thread"): model,
            ("model", "channel"): self._channel_model(channel) or os.environ.get("CLAUDE_MODEL") or None,
            ("effort", "thread"): self._effective_effort(thread_ts, channel, model)[0],
            ("effort", "channel"): self._channel_effort(channel) or _model_effort_default(model or _SETTINGS_MODEL),
        }
```

- [ ] **Step 5: `_apply_pick_markers` returns the recorded picks; `_run_session` builds the lines**

  - `_apply_pick_markers`: replace `picked = False` / `picked = True` with `recorded: list[tuple[str, str, str | None]] = []` and `recorded.append((kind, scope, level))` (effort) / `recorded.append((kind, scope, model))` (model) at the two points that currently set `picked = True`; the early returns become `return reply, [], []` and (not mentioned) `return text, [_MENTION_TO_PICK], []`. Update the docstring and return annotation.
  - `_run_session`: capture `before = self._pick_state(thread_ts, channel)` right after the first `_run_claude` returns (next to `prev_thread, …`); `text, notes, recorded = await self._apply_pick_markers(...)`; `if not recorded: return _join_notes(text, notes)`. In the success branch of the retry loop: `mid = self._pick_state(thread_ts, channel)` **before** the second `_apply_pick_markers` (which may apply `later` picks), then `after = self._pick_state(thread_ts, channel)`, then
    `confirmed = [_pick_confirmation(k, s, v, before[(k, s)], mid[(k, s)]) for k, s, v in recorded] + [_pick_confirmation(k, s, v, mid[(k, s)], after[(k, s)]) for k, s, v in later]` and `return _join_notes(text, confirmed + notes + more)`. The failure paths are unchanged (no confirmation).

- [ ] **Step 6: Update the existing tests whose replies now end with a confirmation line**

Rule: where a pick was recorded and the re-run succeeded, assert the first line instead of the whole reply (`reply.splitlines()[0] == "..."` / `asyncio.run(...).splitlines()[0] == "..."`), keeping each test's intent. Tests: `tests/test_model_switch.py` — `test_marker_switches_and_reruns_once_on_resume` (224), `test_new_message_reruns_with_resume_of_minted_session` (235), `test_marker_for_current_model_still_reruns_once` (246), `test_thread_default_when_thread_pick_equals_channel_pick_reruns` (266), `test_default_clears_pick_and_reruns_without_flag` (273), `test_marker_on_rerun_is_applied_but_not_rerun_again` (281), `test_retry_after_switch_uses_new_model` (288), `test_context_guard_allows_big_window_and_unknown_family` (310, 311), `test_sets_model_on_string_entry_reloads_and_reruns` (325), `test_channel_pick_shadowed_by_thread_pick_still_answers_the_task` (347), `test_reason_enriched_failure_is_retried_by_the_resume_policy` is NOT affected (no pick); `tests/test_effort_picks.py` — `test_thread_pick_is_recorded_persisted_and_reruns` (83), `test_thread_default_clears_pick` (91), `test_channel_pick_writes_projects_json_and_reloads` (103), `test_model_and_effort_in_one_message_rerun_once_with_both_flags` (242), `test_channel_effort_pick_is_shadowed_by_thread_pick` (264).

Two tests pin note ordering and get the full new string instead:
  - `tests/test_model_switch.py::test_channel_pick_from_big_thread_is_recorded_with_note` (442):
    `"did X\n🧠 Default model for this channel: haiku (was the default model) — say \"back to the default model for this channel\" to undo.\nhaiku is now this channel's default, but this thread stays put: its context is ~450k tokens, more than haiku's 200k window."`
  - `tests/test_effort_picks.py::test_refused_effort_with_accepted_model_still_reruns_once` (271):
    `"ok\n🧠 Model for this thread: fable (was the default model) — say \"back to the default model\" to undo.\n`ultra` isn't an effort level. Use low, medium, high, xhigh or max."`

Refusal-only and failed-re-run tests (297, 304, 317, 368, 390, 404, 417 in test_model_switch; 118, 127, 133, 283, 298, 369 in test_effort_picks) are unaffected — if one of them fails, the implementation is appending a line where it must not.

- [ ] **Step 7: Run the whole suite**

Run: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q`
Expected: `511 passed` (492 + 8 format rows + 11), 4 aiohttp warnings.

- [ ] **Step 8: Commit**

```bash
cd /home/node/proj/csb-effort-daily
git add src/claude_handler.py tests/test_pick_confirmations.py tests/test_model_switch.py tests/test_effort_picks.py
git commit -m "feat: confirm every recorded pick with a one-line note and how to undo it"
```

---

### Task 4: `docs/slack-guide.md`, its links, the CLAUDE.md rule, and the coverage test

**Files:**
- Create: `docs/slack-guide.md`, `tests/test_slack_guide.py`
- Modify: `src/claude_handler.py` (one constant after `_DIFF_PNG_TOOL`, line 639), `README.md` (after line 10; lines 20, 22; the "Next steps" table ~line 162), `docs/slack-to-claude-projects.md` (after line 3; after line 152), `CLAUDE.md` (append)

**Interfaces:**
- Consumes: Task 1's note string and Task 3's line format (quoted in the guide).
- Produces: `_SLACK_GUIDE: Path = Path(__file__).resolve().parent.parent / "docs" / "slack-guide.md"` (module constant; Task 5 embeds `str(_SLACK_GUIDE)` in the prompt).

- [ ] **Step 1: Write the failing tests — `tests/test_slack_guide.py`**

```python
"""docs/slack-guide.md is the bot's self-knowledge: it must exist where the prompt
points and cover every Slack-facing feature the code supports."""

from pathlib import Path

import pytest

from claude_handler import _SLACK_GUIDE

ROOT = Path(__file__).resolve().parent.parent
# One substring per feature; add a row when you add a feature (see CLAUDE.md).
KEYWORDS = {
    "mention rule": "@-mention",
    "model pick": "back to the default model",
    "effort pick": "back to the default effort",
    "one-off [level] tag": "[max]",
    "ultrathink": "ultrathink",
    "worktree tag": "worktree",
    "stop reaction": "🛑",
    "status line": "live status",
    "files both ways": "Attach",
    "diffs / phone PNG": "phone version",
    "pick confirmation + undo": "to undo",
}


def test_guide_is_where_the_prompt_points():
    assert _SLACK_GUIDE == ROOT / "docs" / "slack-guide.md"
    assert _SLACK_GUIDE.is_absolute() and _SLACK_GUIDE.is_file()


@pytest.mark.parametrize("feature, needle", list(KEYWORDS.items()), ids=list(KEYWORDS))
def test_guide_covers(feature, needle):
    assert needle in _SLACK_GUIDE.read_text(encoding="utf-8"), f"slack-guide.md no longer covers: {feature}"


def test_readme_and_projects_doc_link_the_guide():
    assert "docs/slack-guide.md" in (ROOT / "README.md").read_text(encoding="utf-8")[:3000]   # near the top
    assert "slack-guide.md" in (ROOT / "docs" / "slack-to-claude-projects.md").read_text(encoding="utf-8")


def test_claude_md_carries_the_same_commit_rule():
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert "docs/slack-guide.md" in text and "same commit" in text
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest tests/test_slack_guide.py -q`
Expected: ImportError on `_SLACK_GUIDE`.

- [ ] **Step 3: Add the constant** in `src/claude_handler.py` right after `_DIFF_PNG_TOOL`:

```python
# The Slack user guide; the prompt tells Claude to read it (not inlined) when
# asked how to use the bot.
_SLACK_GUIDE = Path(__file__).resolve().parent.parent / "docs" / "slack-guide.md"
```

- [ ] **Step 4: Create `docs/slack-guide.md`** — verbatim (37 lines):

````markdown
# Using the Claude bot from Slack

One page for people who drive Claude Code from Slack. The bot works inside the project mapped to the channel.

## Start, continue, stop

- **Start a thread:** @-mention the bot in a channel, e.g. `@claude-bot fix the login redirect`. It answers in a thread.
- **Continue:** reply in that thread; no mention needed. The thread keeps its session, so Claude remembers the earlier messages and its work there. If it ever can't resume, the reply starts with `⚠️ New session:` and it only knows the thread's messages.
- **New topic, new thread.** Each message is answered with the whole thread in context, so long threads cost more per message. The status line says "consider a new session" once the context is more than half full.
- **Stop a run:** react 🛑 on the live status message (the bot pre-adds it) or on the message that started the run. The run is killed, `⏹️ Stopped.` is posted and the partial reply is dropped.

## Model and effort

- **Model for this thread:** `@claude-bot use Fable for this thread` (also `opus`, `sonnet`, `haiku`). Undo: `@claude-bot back to the default model`.
- **Default for the whole channel:** `@claude-bot make Haiku this channel's default`; undo with `back to the default model for this channel`.
- **Effort** is how hard it thinks: `low`, `medium`, `high`, `xhigh` or `max`. Same phrases: `use xhigh for this thread`, `make high this channel's default effort`, `back to the default effort`. `max` is for a thread or a single message, never a channel.
- **@-mention the bot in the message that asks.** A thread reply without the mention never changes the model or effort, so you can discuss levels freely; a new thread's first message always carries the mention.
- **Confirmation:** after a change the reply ends with one line per change, e.g. `🎚️ Effort for this thread: xhigh (was high) — say "back to the default effort" to undo.` If a change couldn't be applied, a note says why instead.
- **Defaults** when nothing is picked: Fable high, Opus xhigh, Sonnet high, Haiku medium.
- **One message only:** start it with `[xhigh]` or `[max]`, e.g. `[max] find the race in session_store.py`; nothing sticks. Writing `ultrathink` anywhere in a message asks for deeper reasoning on that turn.
- **Ask** "what model and effort are you on?" and it tells you.

## Worktrees

- Start a thread with `[<worktree>]` to work in that git worktree: `@claude-bot [hotfix] why is /healthz returning 500?`. The thread stays there; replies need no tag. An effort tag can go before or after it: `[hotfix] [max] …`.

## Files and diffs

- **Attach files** to any message, new thread or reply: images are looked at, documents are read.
- **Files back:** ask for a file, screenshot or image and it is uploaded into the thread.
- **Diffs** come as `diff` code blocks: colored on desktop, plain on phones. Ask for a **phone version** to get them as PNG images, one per changed file.

## The live status message

- While a run works, one message in the thread is updated every ~10 s: `🔄 Working… · live status — not the reply`, the todo list, subagents, the latest actions (newest on top), changed files with +/− lines, errors, then a grey resource line: tools used, tokens (↑ in, ↓ out, ⚡ cache), `$ msg · $ total`, `ctx` used/window (%), turns, elapsed, model, effort and your plan's usage (5h, 7d, model share).
- `⏳ idle …` means no activity for a while; a run with none for 30 minutes is stopped.
- When the reply is posted the status message is removed; the reply carries the changed-files list and the grey line as its footer.
````

Every claim above was checked against the code: mention/thread flow (`_handle_slack_message`), `⚠️ New session:` (`_NEW_SESSION_NOTE`), "consider a new session" at `CTX_WARN_PCT=51`, 🛑 on status or trigger message and `⏹️ Stopped.` (`_handle_reaction_added`), model aliases (`_MODEL_NAME_RE`), effort levels and the `max` rule, defaults (`model_context.json`), `[level]` tag on top-level and replies after mentions (`_parse_leading_tags`), `ultrathink` passes through, worktree label top-level only with either tag order, attachments (`_append_attachment_note`: images viewed, documents read), `@@attach` uploads, ```` ```diff ```` blocks and `tools/diff_png.py` (one PNG per changed file), status order and resource line (`_ProgressTracker._meta`, `PROGRESS_INTERVAL=10`, `IDLE_HINT=30`, `IDLE_TIMEOUT=1800`, `quota.format_status`), status deleted after the reply with files + meta as footer (`_handle_claude_new_message`, `_reply_footer_blocks`).

- [ ] **Step 5: Link it from the README and the operator doc; fix the stale status sentence**

  - `README.md`, after the closing ```` ``` ```` of the ASCII diagram (line 10) and before `---`, insert a blank line and:
    `**Using the bot from Slack?** Start with **[docs/slack-guide.md](docs/slack-guide.md)** — a one-page cheat sheet: the mention rule, model and effort picks, `[max]` and `[worktree]` tags, 🛑 to stop, the live status message, files and diffs.`
  - `README.md` line 20 (the "Pick the model in plain words" bullet), append: ` A pick is taken only from a message that @-mentions the bot (a thread reply needs the mention; a new thread's first message has it), and each recorded pick is confirmed by one line at the end of the reply with how to undo it.`
  - `README.md` line 22, replace the sentence `When it finishes, the message keeps the full panel with a `✅ Done` headline on top (the whole greyed section stays — nothing is collapsed away).` with `When the reply is posted, the status message is removed and the reply carries the changed-files list and the grey resource line as its footer.` (Decision 11).
  - `README.md` "Next steps" table: insert as the first data row, before `| Tag the bot from Slack |`: `| Use the bot from Slack (cheat sheet) | [docs/slack-guide.md](docs/slack-guide.md) |`
  - `docs/slack-to-claude-projects.md`, after the intro paragraph (line 3), insert a blank line and: `> Day-to-day usage (mention rule, picks, tags, stop, status, files) is in the one-page [Slack guide](slack-guide.md); this page is the operator reference.`
  - `docs/slack-to-claude-projects.md`, after the paragraph that starts `Claude answers with a marker line` (line 152), insert a new paragraph:
    ``The message that asks must @-mention the bot — a top-level message always does, a thread reply only when you include it. Markers in a reply without the mention are removed and not applied, and the reply ends with `To change the model or effort, @-mention me in the message.` The same rule covers model picks. Every recorded pick is confirmed by one bridge-written line at the end of the reply, e.g. `🎚️ Effort for this thread: xhigh (was high) — say "back to the default effort" to undo.`; a cleared pick names what it falls back to.``

- [ ] **Step 6: Append the rule to `CLAUDE.md`** (verbatim, as a new section at the end):

```markdown
## Slack guide

`docs/slack-guide.md` is the cheat sheet Slack users read, and what the bot
reads to answer "how do I …" questions about itself. Any change to what users
can say, type or see in Slack — picks, tags, markers, reactions, the status
line, files — updates `docs/slack-guide.md` in the same commit.
`tests/test_slack_guide.py` fails when the guide stops covering a feature the
code supports; add a keyword there when you add a feature.
```

- [ ] **Step 7: Run the whole suite**

Run: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q`
Expected: `525 passed` (511 + 1 + 11 + 1 + 1), 4 aiohttp warnings. Also `wc -l docs/slack-guide.md` ≤ 60.

- [ ] **Step 8: Commit**

```bash
cd /home/node/proj/csb-effort-daily
git add docs/slack-guide.md tests/test_slack_guide.py src/claude_handler.py README.md docs/slack-to-claude-projects.md CLAUDE.md
git commit -m "docs: Slack guide as the bot's self-knowledge; link it from README and the CLAUDE.md rule"
```

---

### Task 5: The leaner Slack system prompt, its tests, and the live behaviour check

**Files:**
- Modify: `src/claude_handler.py` (`_FLOW_B_SYSTEM_PROMPT`, lines 2019–2071; the comment above it stays)
- Modify: `tests/test_slack_guide.py` (add `TestLeanPrompt`)

**Interfaces:**
- Consumes: `_DIFF_PNG_TOOL`, `_PICKS_ALLOWED_NOTE` (Task 1), `_SLACK_GUIDE` (Task 4) — all module-level and defined before the class.
- Produces: `ClaudeHandler._FLOW_B_SYSTEM_PROMPT` (the text below). `_build_cmd` still appends ` This session currently runs on: …` — unchanged.

- [ ] **Step 1: Write the failing tests** — append to `tests/test_slack_guide.py`:

```python
from claude_handler import ClaudeHandler, _DIFF_PNG_TOOL, _PICKS_ALLOWED_NOTE  # add to the imports


class TestLeanPrompt:
    def test_points_at_the_guide_without_inlining_it(self):
        p = ClaudeHandler._FLOW_B_SYSTEM_PROMPT
        assert str(_SLACK_GUIDE) in p and "answer from it" in p
        assert "Start a thread" not in p                      # guide text is not inlined

    def test_teaches_the_allowed_note_and_ask_vs_discuss(self):
        p = ClaudeHandler._FLOW_B_SYSTEM_PROMPT
        assert _PICKS_ALLOWED_NOTE in p
        assert "not discuss or ask about it" in p
        assert "do NOT start the task" in p

    def test_keeps_the_hard_rules(self):
        p = ClaudeHandler._FLOW_B_SYSTEM_PROMPT
        assert "Never call mcp__claude-slack-bridge__ask_on_slack" in p
        assert "Docker" in p and "claude-slack-bridge server" in p

    def test_is_lean(self):
        p = ClaudeHandler._FLOW_B_SYSTEM_PROMPT
        assert len(p.replace(str(_DIFF_PNG_TOOL), "").replace(str(_SLACK_GUIDE), "")) <= 2300
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest tests/test_slack_guide.py -q -k LeanPrompt`
Expected: 4 FAIL (no guide path / no note in the prompt; length 3,634).

- [ ] **Step 3: Replace `_FLOW_B_SYSTEM_PROMPT`** with exactly this (2,291 chars in this worktree; 2,189 net of the two paths):

```python
    _FLOW_B_SYSTEM_PROMPT = (
        "You are replying in a Slack thread: your reply text is posted there and the "
        "user's next reply resumes this session. Never call "
        "mcp__claude-slack-bridge__ask_on_slack (unavailable here); if a skill or "
        "command says to use it, end your turn with that message as your reply instead. "
        "Don't mention MCP, tool availability, Docker or the claude-slack-bridge server."
        " To send a file, put '@@attach <absolute path>' on its own line (one per file, "
        "an existing path); the bridge uploads it and drops the line, so explain on "
        "other lines."
        " Show changes as one ```diff block per file, path in bold above, '-'/'+' lines "
        "with 1-3 ' ' context lines, changed parts only. Phones don't colour it: after "
        "a big diff you may offer a phone version in one line; only if asked, write the "
        f"unified diff to a file, run `python3 {_DIFF_PNG_TOOL} <diff file> <out "
        "prefix>` (prints one PNG path per line) and @@attach each."
        " Picks: the user can set the model or the reasoning effort for this thread or "
        "the whole channel in plain words ('use Fable for this thread', 'make high this "
        "channel's default effort', 'back to the default model'). Only when the message "
        f"carries '{_PICKS_ALLOWED_NOTE}' AND they ask to change it (not discuss or ask "
        "about it), reply with ONLY a marker line per pick — '@@model thread <model>', "
        "'@@model channel <model>', '@@effort thread <level>', '@@effort channel "
        "<level>'; the value 'default' clears a pick — plus at most one short sentence, "
        "and do NOT start the task: the bridge records it, removes the marker and "
        "re-sends the message. <model>: opus, sonnet, haiku, fable, best, opusplan, "
        "optional [1m], or a claude-... id; <level>: low, medium, high, xhigh, max — "
        "max is for a thread only, never a channel default. If they ask for what this "
        "session already runs on, just do the task."
        " Subagents: pass effort 'lower' for a mechanical, self-checkable brief (bounded "
        "search, grep-and-report, fetch-and-summarize), 'higher' for one well-specified "
        "piece needing more reasoning (planning, design, hard review); omit it otherwise "
        "and never lower the effort on multi-step work (extra turns cost more than the "
        "saved tokens)."
        f" For questions about how to use this bot, read {_SLACK_GUIDE} and answer from it."
    )
```

Behaviour map (spec §4): Slack-reply framing; never `ask_on_slack` + reinterpretation; no MCP/Docker/bridge mention; `@@attach` one absolute existing path per line, marker removed; ```` ```diff ```` per file with bold path, `-`/`+`, 1–3 context lines, changed parts only; phone PNG via `diff_png.py` only when asked, one PNG path per line, attach each; one merged picks paragraph — plain-words examples, the allowed-note rule, ask-vs-discuss, all four marker forms, `default` clears, ≤ 1 sentence, no task work, bridge records/removes/re-sends, model and level vocabularies, max thread-only, already-current → just do the task; the subagent effort sentence; the guide pointer.

- [ ] **Step 4: Run the whole suite** — the existing prompt-substring tests must still pass unchanged (Decision 8).

Run: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q`
Expected: `529 passed`, 4 aiohttp warnings.

- [ ] **Step 5: Live behaviour check (required, spec §4)** — four cheap `claude -p` probes with the built prompt. The shell here has `CLAUDECODE=1` and `CLAUDE_CODE_EFFORT_LEVEL=xhigh` set; both must be unset for the child.

```bash
cd /home/node/proj/csb-effort-daily
P=$(mktemp -d)
/home/node/proj/claude-slack-bridge/.venv/bin/python - > "$P/sysprompt.txt" <<'EOF'
import sys; sys.path.insert(0, "src")
from claude_handler import ClaudeHandler as H
cmd = H._build_cmd(session_id="probe", model="sonnet", effort="low")
print(cmd[cmd.index("--append-system-prompt") + 1], end="")
EOF
NOTE='[Bridge: model/effort picks allowed in this message.]'
probe() {  # $1 = label; the prompt arrives on stdin
  env -u CLAUDE_CODE_EFFORT_LEVEL -u CLAUDECODE claude -p --model sonnet --effort low \
    --append-system-prompt "$(cat "$P/sysprompt.txt")" --allowedTools Read --max-turns 4 \
    | tee "$P/probe-$1.txt"
}
printf 'use fable for this thread\n\n%s' "$NOTE" | probe a
printf 'what does xhigh effort do?\n\n%s' "$NOTE" | probe b
printf 'use xhigh for this thread' | probe c
printf 'how do I change the effort?' | probe d
grep -ciE '^`?@@model thread fable`?$' "$P/probe-a.txt"   # expect 1
grep -c '^`\?@@' "$P/probe-b.txt" "$P/probe-c.txt"         # expect 0 and 0
```

Pass criteria: (a) exactly one `@@model thread fable` line plus at most one sentence and no task work; (b) an explanation of xhigh, no marker; (c) no marker (any text is fine); (d) a correct answer naming a real phrase (`use xhigh for this thread`, `[xhigh]` / `[max]`, `make … this channel's default effort`) — optionally confirm the guide was read by re-running (d) with `--output-format stream-json --verbose` and grepping for `slack-guide.md`. If a probe fails, adjust the prompt wording minimally (keep every substring the tests assert and the four marker forms), re-run all four, and report; never soften the allowed-note or ask-vs-discuss sentence.

- [ ] **Step 6: Record the outputs and commit** — paste each probe's output (trimmed to ≤ 3 lines) into the commit body:

```bash
cd /home/node/proj/csb-effort-daily
git add src/claude_handler.py tests/test_slack_guide.py
git commit -F - <<'EOF'
feat(prompt): leaner Slack system prompt with the picks-allowed rule and the guide pointer

3,634 -> 2,291 chars; same behaviours, one merged picks paragraph.

Probe results (claude -p --model sonnet --effort low):
(a) "use fable for this thread" + note -> <paste>
(b) "what does xhigh effort do?" + note -> <paste>
(c) "use xhigh for this thread", no note -> <paste>
(d) "how do I change the effort?" -> <paste>
EOF
```

---

## Not in this plan

- Merging to `daily`, `pm2` restart/reload, the live `.env`: spec §5 forbids deploying from this worktree. On the live checkout the prompt is 2,297 chars (longer path); nothing else differs.
- The `message` + `app_mention` double-event de-duplication (Decision 12) is pre-existing and untouched.
