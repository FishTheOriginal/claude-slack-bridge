# Mention-gated picks, pick confirmations, Slack guide, leaner prompt — design

Follow-up to `2026-10-20-effort-picks-design.md`, on branch `feat/effort-daily` (daily + effort picks). Decided with the user on 2026-10-20. Binding.

## 1. Picks only when the bot is @-mentioned (model AND effort)

Problem: Claude records a sticky pick when a message merely *discusses* "use xhigh for this thread". Thread replies don't need a mention, so any reply can trigger one.

- A model or effort pick (`@@model …` / `@@effort …`, thread or channel scope) is honoured only when the triggering Slack message @-mentions the bot (`<@BOT_USER_ID>` anywhere in the raw text). Top-level messages always do (that is how a thread starts); thread replies only when the user includes the mention.
- The daemon computes `mentioned` from the raw text **before** any stripping and passes it to the handler. Existing stripping stays as is (top-level: mention removed; thread reply: leading mention removed so `@bot /cmd` still runs as a command). Check the `app_mention` event path too.
- Enforcement is in bridge code: in a message without the mention, pick markers are removed from the reply and **not** applied, and the bridge appends one note: `To change the model or effort, @-mention me in the message.`
- Claude learns that picks are allowed through a short note appended to **that message's prompt** only (e.g. `[Bridge: model/effort picks allowed in this message.]`), never through the system prompt (a per-message system-prompt change would invalidate the prompt cache for the whole thread). The system prompt says picks take effect only in messages carrying that note, and only when the user *asks* to change something, not when they discuss or ask about it.
- The one-off `[level]` tag is unchanged (explicit, start-of-message only).

## 2. Bridge-written confirmation on every pick

The safety net for any misfire is that it is visible at once. After a successful pick (the re-run succeeded), the bridge — not Claude — appends one line per recorded pick to the reply, naming the scope, the new value, the previous effective value, and how to undo, e.g.
`🎚️ Effort for this thread: xhigh (was high) — say "back to the default effort" to undo.`
and the model equivalent. Clearing a pick says what it falls back to. If the re-run fails and the pick is undone, no confirmation is shown (the existing undo note stands). Exact strings: planner's call, one line each, plain.

## 3. Slack guide = the bot's self-knowledge

- New `docs/slack-guide.md`: a concise cheat sheet (target ≤ 60 lines) for people using the bot from Slack: starting a thread and the mention rule, model and effort picks in plain words (+ confirmation/undo), the `[level]` one-off tag and `ultrathink`, `[worktree]` labels, 🛑 to stop, what the status line shows, files in both directions and diffs (phone PNG on request), the per-model effort defaults, and "start a new thread per topic" as a cost tip. Plain, concrete, no internals.
- README links it near the top as the place to start; `docs/slack-to-claude-projects.md` links it too (keep its operator-facing detail).
- The bot's system prompt gets ONE line pointing at the guide by absolute path (computed like the `diff_png.py` path) and saying: for questions about how to use this bot, read it and answer from it. The guide is NOT loaded into the prompt (saves ~1k tokens on every run).
- Repo `CLAUDE.md` gets a short rule: any change to what users can say, type or see in Slack (picks, tags, markers, reactions, status line, files) updates `docs/slack-guide.md` in the same commit.
- A test fails if the guide stops covering a feature the code supports (a keyword list: mention rule, model pick, effort pick, `[max]`/`[level]`, `ultrathink`, worktree tag, 🛑, status line, attach/files, diff).

## 4. Leaner Slack system prompt

`_FLOW_B_SYSTEM_PROMPT` is ~3.6k chars (~900 tokens); the model and effort pick paragraphs duplicate each other and the attach/diff text is wordy. Rewrite it to ≤ ~2,000 chars (~500 tokens) with the same behaviour: one merged "picks" paragraph (both marker grammars, values, default/clear, ask-vs-discuss, the allowed-note rule, already-current → just do the task, no task work in a pick reply), tightened attach/diff/phone-PNG text, the subagent effort sentence, the guide pointer, and the existing hard rules (never call ask_on_slack; don't mention MCP/Docker/the bridge). Update the tests that assert prompt substrings to the new wording, keeping each test's intent.

**Behaviour check (required):** with the final prompt, run a few live `claude -p` probes (cheap model/effort is fine for the probe, e.g. `--model sonnet --effort low`, prompt on stdin, `env -u CLAUDE_CODE_EFFORT_LEVEL -u CLAUDECODE`, `--append-system-prompt "<the built prompt>"`): (a) "use fable for this thread" + allowed note → only a `@@model thread fable` line (+ ≤1 sentence); (b) "what does xhigh effort do?" + allowed note → an answer, no marker; (c) "use xhigh for this thread" WITHOUT the note → no marker; (d) "how do I change the effort?" → it reads the guide (or answers correctly from it). Record the outputs.

## 5. Constraints

- Branch `feat/effort-daily`, worktree `/home/node/proj/csb-effort-daily`. Do not touch `/home/node/proj/claude-slack-bridge` (live checkout with someone's uncommitted work) or merge/deploy anything.
- Commits: plain conventional messages, no `Co-Authored-By` or other attribution trailer.
- Tests: `cd /home/node/proj/csb-effort-daily && /home/node/proj/claude-slack-bridge/.venv/bin/python -m pytest -q` (baseline 475 passed + 4 pre-existing aiohttp warnings).
