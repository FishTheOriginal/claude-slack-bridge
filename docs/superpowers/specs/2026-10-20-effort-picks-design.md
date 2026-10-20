# Effort picks for the Slack bridge — design proposal

## Recommendation (short version)

1. **Make effort a sibling of the model pick, end to end.** Per run: one-off message tag → thread pick → channel pick → per-model default. The bridge resolves it and passes an explicit `--effort <level>` on **every** `claude -p` spawn (new, `--resume`, re-run, scrape), and strips `CLAUDE_CODE_EFFORT_LEVEL` from the child environment.
2. **Defaults live in `model_context.json`** next to windows and prices: `fable: high`, `opus: xhigh`, `sonnet: high`, `haiku: medium`. Fable high is both your ask and Anthropic's recommendation; Opus xhigh is today's behaviour (one edit if you want it lower).
3. **Same plain-words flow as the model.** "use xhigh for this thread", "make high this channel's default", "back to the default effort" → Claude emits `@@effort thread|channel <level|default>`, the bridge records it and re-sends the message at the new effort (the existing ack-and-re-run loop, generalised to both kinds of pick).
4. **One-off:** start the message with `[xhigh]` or `[max]` (bridge-parsed, no extra round trip, applies to that run only), or just write `ultrathink` anywhere (the CLI's own per-turn nudge; works through the bridge untouched — measured).
5. **`max` is thread- or message-only, never a channel default.** Mirrors the CLI, where max is session-only.
6. **"Auto adjust": don't build self-escalation now.** Adaptive thinking already scales thinking per request *within* the level; nothing in the API or CLI lets the model raise its own level. Make escalation one word for you, let subagents inherit the thread's level, and revisit a one-step `@@effort once higher` experiment later.
7. **Show it.** Effort appears next to the model in the live status line and in the "This session currently runs on …" sentence, so "what effort are you on?" is answerable and switches are visible.
8. **Two fixes outside the bridge code** (both measured): delete `CLAUDE_CODE_EFFORT_LEVEL` from `.env` (it silently beats `--effort`), and replace the legacy `"effortLevel": "xhigh"` in `~/.claude/settings.json` with `modelSettings` entries (it is ignored by Opus 5.5 and pins interactive Fable to xhigh).

---

## 1. What you're asking for, and what's missing

**The ask, crisply:** *"Pick reasoning effort the way I pick the model — sticky per thread, per channel, globally — with Fable defaulting to high, and a way for me (or Claude) to turn it up for hard work without remembering a knob."*

Things the ask doesn't cover that the design should (my additions):

| Gap | Why it matters | What the design does |
|---|---|---|
| **Per-model defaults ≠ one global pin** | "Fable high" is a per-model statement; Opus 5.5's own default is medium and you run it at xhigh. One global level can't express both. | The "all" layer is a per-model-family table. |
| **Explicit beats implicit** | Today's effort comes from `.env` + `settings.json`, invisible in Slack and with surprising rules (§4). | Bridge always passes the resolved level; the CLI's fallbacks never decide. |
| **One-off vs sticky** | "Think hard about this one" must not change the thread. | `[max]` tag / `ultrathink` for one message; `@@effort` for sticky. |
| **`max` scope and cost** | CLI cost index: Fable max = 1.74× high, Opus max = 3.44× high. Easy to forget on a channel. | max allowed for thread/message only. |
| **Subagents** | Today the env var forces every subagent to xhigh *and* removes Claude's ability to run a subagent lower (the Agent tool's `effort` param disappears when the env var is set). | With `--effort`, subagents inherit the thread's level; Claude can name a lower level when instructed. |
| **Model switch × effort** | A sticky pick is a user intent; the default follows the model family. Older models lack xhigh/max and the CLI clamps silently. | Pick survives switches; default re-resolves; docs note the clamp. |
| **Resume** | Effort does **not** survive `--resume` (measured). | Passed on every run, like `--model`. |
| **Visibility** | The stream-json init event carries no effort field (measured). | Status line shows what the bridge passed, plus the source. |
| **Cache** | On Fable 5.1 / Opus 5.5 per-turn effort is active: changing effort mid-thread keeps the prompt cache (measured: ~46k cache reads across a change). | Switching is cheap; no context-size guard needed (unlike model). |
| **Quota** | Higher effort drains the Fable weekly bucket faster. | Already on the status line (`Fable 70%`) with the cost estimate. |
| **Length ≠ effort** | Lower effort makes tool use terser, not replies shorter (docs). | Prompt for length; don't lower effort for brevity. |

---

## 2. "Auto adjust" — what exists, what doesn't

| Mechanism | What it is | Real here? | Use it? |
|---|---|---|---|
| **Adaptive thinking** (API) | On by default on Fable 5.1 / Opus 5.5. Per request the model decides whether and how much to think, *within* the effort level. Effort is "soft guidance, not a budget". | Yes, already in use. | **This is the auto mode.** Nothing to build. |
| `/effort auto` (CLI) | Means "use the model's default level" (Fable high, Opus 5.5 medium). Not auto-adjust. `--effort auto` on the command line is rejected with a warning (measured). | Yes | No — omit the flag instead. |
| `ultrathink` keyword | CLI injects "requesting deeper reasoning on this turn. Reason as thoroughly as the task warrants." A nudge within the level. Measured: injected in `-p` mode too. | Yes | Yes, as the zero-cost one-off. |
| Per-message steering phrases | "Please think hard before responding." Documented, wording-sensitive. | Yes | Fine, same class as ultrathink. |
| Per-message effort (API beta) | `mid-conversation-output-config-2026-07-01`; the CLI already uses it (`per_turn_effort_active: true` on init). Makes `--resume --effort X` cache-friendly. | Yes | Implicitly — it is why switching is cheap. |
| Agent tool `effort: lower/higher` | One step relative to the parent. Behind a feature flag that is **off** on this build: measured no-op. | No | Not yet. Absolute levels work (measured) when the user/system prompt asks. |
| `ultracode` | Session-only mode: fan every task out to workflows, "token cost is not a constraint". Needs dynamic workflows. | Exists | Not for Slack by default. |
| Model raising its own level | — | **Does not exist** in API or CLI. | — |

**Recommendation: no self-escalation in v1.** Adaptive thinking already covers "harder problem → more thinking" within the level; a level change only adds readiness/depth (and at max, removes the cap). Models judge their own need for more effort poorly *before* doing the work, and a re-run only makes sense at the very start of a message. So: make escalation trivial for you (`[xhigh]`, `[max]`, `ultrathink`), keep subagents at the thread's level, and watch the status line for a while.

**Possible v2 (opt-in per channel):** Claude may answer a clearly capability-sensitive message with only `@@effort once higher`; the bridge re-runs one step up (capped at xhigh), and prefixes the reply with a one-line note. Cost: one short ack turn on a cache hit. Same loop as the sticky picks, so it is a small addition once they exist.

---

## 3. Design

### 3.1 Precedence, per run

1. **One-off tag** on the message: `[low|medium|high|xhigh|max]` — this run only (top-level messages and thread replies).
2. **Thread pick** — `data/sessions.json` record `"effort"`.
3. **Channel pick** — `projects.json` entry `"effort"`.
4. **Per-model default** — `model_context.json` `"effort"` table, substring-matched on the effective model id (`opus[1m]`, `claude-opus-5-5`, `opusplan` all hit `opus`), with a `"default"` entry.
5. Nothing matched → omit `--effort` (CLI/model default). Should not happen with a `"default"` entry.

`_effective_effort(thread_ts, channel, model, once)` sits next to `_effective_model`. It needs the effective model to pick the family default, so resolve the model first. When the model chain yields none (your setup: `CLAUDE_MODEL` unset, CLI falls back to settings.json's `claude-opus-5-5[1m]`), read `~/.claude/settings.json` `model` once at startup/reload purely to pick the family default — not to pass as `--model`.

### 3.2 Storage

| Scope | Where | Set by |
|---|---|---|
| message | not stored | `[max] …` tag |
| thread | `sessions.json` → `"effort"` (next to `"model"`, same `_UNSET` sentinel, restored at startup into `_thread_effort`) | `@@effort thread <level>` / `default` |
| channel | `projects.json` entry → `"effort"` (validated at load like `"model"`, written atomically like `_set_channel_model`, then `reload_projects`) | `@@effort channel <level>` / `default`, or hand edit + `./reload-mapping.sh` |
| per-model default ("all") | `model_context.json` → `"effort": {"fable": "high", "opus": "xhigh", "sonnet": "high", "haiku": "medium", "default": "high"}` | hand edit; restart (or extend the SIGHUP reload) |

`model_context.json` is already the bridge's per-model-family table, loaded by the handler, substring-matched — the natural home. A Slack-settable per-model default (`@@effort model high`) is an easy follow-up if you want it; it would write a tracked file, which is why I left it out.

### 3.3 Setting it from Slack

- **Plain words, same as the model.** One added paragraph in the FLOW_B system prompt: the user can pick the reasoning effort (low, medium, high, xhigh, max) for this thread or the whole channel in plain words; reply with ONLY `@@effort thread <level>` / `@@effort channel <level>` / `… default`, do not start the task; the bridge re-sends the message at the new effort. The existing sentence becomes **"This session currently runs on: fable at high effort."** so Claude can tell a no-op from a switch.
- **One marker grammar for both picks:** `^\s*`?@@(model|effort)\s+(thread|channel)\s+(\S+)`?\s*$` → `_parse_pick_markers` yields `(kind, scope, value)`; `_apply_pick_markers` dispatches; `_run_session` re-runs once if anything was recorded, with both `--model` and `--effort` rebuilt. Undo-on-double-failure stays as is.
- **Validation:** `_EFFORT_NAME_RE = ^(low|medium|high|xhigh|max)$`; a bad value gets a note like `_NOT_A_MODEL`. `@@effort channel max` is refused with "max is for a thread or a single message — say 'use max for this thread' or start the message with [max]".
- **One-off tag:** generalise `_parse_worktree_tag` into `_parse_leading_tags`: strip up to two leading `[…]` tags; one that is an effort level is the one-off effort, any other is the worktree label (`[hotfix] [max] fix it` and `[max] [hotfix] fix it` both work). Thread replies get the effort tag too (worktree labels stay top-level only, as today).
- **Reply notes**, like the model ones: "xhigh is now this thread's effort", "high is now this channel's default effort", refusals.

### 3.4 Passing it to claude

`--effort <level>` on every spawn, plus `env.pop("CLAUDE_CODE_EFFORT_LEVEL", None)` in `_run_claude` next to the token strip, plus removing the variable from `.env`.

| Carrier | Beats | Accepts max | Subagents get | Claude can lower a subagent |
|---|---|---|---|---|
| **`--effort` (chosen)** | settings | yes | the same level (measured) | yes — absolute level, when the user/system prompt asks (measured) |
| `CLAUDE_CODE_EFFORT_LEVEL` per child | everything, including `--effort` | yes | forced to that level (measured) | no — the Agent tool's `effort` parameter is removed when the var is set |
| settings / `--settings` JSON | nothing above | no (schema is low..xhigh; max is session-only) | — | — |

`run-daemon.sh` exports the whole `.env`, so as long as the variable is in `.env` it reaches every child and silently wins (measured: `--effort low` with env xhigh → 40). Keep a comment in `.env.example` saying the bridge sets effort per run and this variable would override it.

### 3.5 Subagents

Default: **inherit the thread's level** (a Fable-high thread spawns high subagents; a `[max]` message spawns max subagents — that is where max gets expensive; say so in the docs). Optional lever, one sentence in the system prompt: "Delegated work that is mechanical and self-checkable (bounded search, grep-and-report) may run with `effort: "medium"`; everything else inherits." Measured to work (parent high → subagent low). I'd leave it out of v1 and add it if the subagent share of cost is visible.

### 3.6 Status and visibility

- Resource line: after the model, e.g. `… · fable-5-1 · effort high`; a one-off run shows `effort max (this message)`. The tracker gets the value from the handler at spawn, because the init event only reports `per_turn_effort_active`, not the level.
- Spawn log line: model, effort, and source (`tag`/`thread`/`channel`/`default`).
- The "Done" panel keeps the line, as it does for the model.

### 3.7 Edge cases

- Model and effort picked in one message: both recorded, one re-run with both flags.
- Model switch alone: the thread's effort pick stays; with no pick, the default re-resolves for the new family (Opus → xhigh, Fable → high) and the "runs on" sentence makes it visible.
- Level the model doesn't support (xhigh/max on older ids): the CLI clamps to high silently. Document it; optionally warn when the family isn't in the table.
- Re-run cost: one short ack turn on a cache hit, and the re-run at the new level reuses the cache on Fable 5.1 / Opus 5.5 (per-turn effort).
- Scrape fallback / replaced session: the thread pick is in `sessions.json`, so it applies to the replacement session.
- A pick whose re-run fails twice is undone (reuse the model path).
- Invalid hand-edited `"effort"` in `projects.json`: ignored with a warning, like `"model"`.
- `default` clears a pick; the thread falls back to channel → table.
- 🛑 stop, crash recovery, worktrees: unaffected.

### 3.8 Code touchpoints

- `src/claude_handler.py`: `_EFFORT_NAME_RE`; `_PICK_MARKER_RE` + `_parse_pick_markers` (replace `_MODEL_MARKER_RE` / `_parse_model_markers`); notes; `_load_model_context` also returns the `effort` table + `_model_effort_default(model)`; `_thread_effort` + restore in `initialize`; `_effective_effort`; `_set_thread_effort`; `_set_channel_field(channel, key, value)` generalising `_set_channel_model`; `_apply_pick_markers`; `_run_session` (effort in every cmd, once-tag); `_build_cmd(effort=…)` + prompt sentence; `_run_claude` env pop; `_resolve_channel_ids` reads/validates `effort`; FLOW_B prompt text; `_parse_leading_tags`; `_ProgressTracker` effort + status line.
- `src/session_store.py`: `effort` in `_default_record` and `upsert` (sentinel like `model`).
- `model_context.json`: `effort` table. `.env` / `.env.example` / `run-daemon.sh`: drop the variable. README + `docs/slack-to-claude-projects.md`: `"effort"` key, phrases, `[max]` tag.
- Tests: extend `tests/test_model_switch.py` (parse, precedence, persistence, re-run, channel-max refusal, tag parse, env pop, status line). The existing `runs on` sentence assertions change.
- Rough size: ~250 lines including tests, mostly parallel to the model feature. Branch off `origin/main`, merge to `daily`, deploy via `deploy-reload.sh` as usual.

---

## 4. Probe results (CLI 2.1.304)

"Value" is the reasoning-effort number the model reports from its context. Calibration: Opus 5.5 low 5 / medium 10 / high 15 / xhigh 40 / max "max"; Fable 5.1 10 / 15 / 25 / 80 / "max". All probes with `CLAUDE_CODE_EFFORT_LEVEL`, `CLAUDE_EFFORT`, `CLAUDECODE` unset unless stated; `~/.claude/settings.json` has `effortLevel: xhigh` and `model: claude-opus-5-5[1m]`.

| # | Setup | Value | Conclusion |
|---|---|---|---|
| A | opus, no flag, no env | 10 | settings `effortLevel: xhigh` **ignored** on Opus 5.5 → model default (medium) |
| A2 | no `--model` at all (settings model) | 10 | same |
| A3 | fable, no flag, no env | **80** | the legacy `effortLevel` **does** apply to Fable 5.1 (interactive Fable runs at xhigh) |
| B | opus `--effort low` | 5 | flag beats settings |
| C | env xhigh + `--effort low` | **40** | **env beats the flag** |
| D | env `=unset` | 10 | "unset" sends no effort → model default |
| E | `--effort auto` | 10 + stderr warning | not a valid flag value |
| F1–F4 | `--session-id S --effort low` → `--resume S` → `--resume S --effort high` → `--resume S` | 5 → 10 → 15 → 10 | **effort does not survive resume**; cache reads stayed ~46k across the change (per-turn effort keeps the cache) |
| G4 | opus `--effort low`, Agent(model opus) | me 5 / sub 5 | subagent inherits the flag level |
| K4 | opus, no flag, Agent | 10 / 10 | inherits the default |
| I4 | fable `--effort xhigh`, Agent(model fable) | 80 / 80 | inherits on Fable |
| H4 | env xhigh + `--effort low`, Agent | 40 / 40 | env forces everything |
| M4 | `--effort high`, Agent(effort "lower") | 15 / 15 | relative effort is a no-op (feature flag off) |
| M5 | `--effort high`, Agent(effort "low") | 15 / **5** | absolute subagent level works |
| J | stream-json `system/init` (fable `--effort high`) | no `effort` field; `per_turn_effort_active: true` | bridge must display what it passed |
| L4 | message containing `ultrathink` | transcript has `attachment: ultrathink_effort` | keyword works in `-p` |

Source-level confirmations (CLI strings): resolver order is hook > `CLAUDE_CODE_EFFORT_LEVEL` > per-turn > session `--effort` > settings; the settings `effortLevel` schema is low..xhigh ("max is session-only"); the user-level `effortLevel` is "legacy" and applies only to a fixed model list that includes fable-5-1 and opus-5 but not opus-5-5; `maxEffortLevel` and `modelSettings[<model>].effortLevel/maxEffortLevel` exist (what `/effort` writes); the Agent tool's `effort` parameter is omitted when the env var is set; `lower/higher` sits behind `tengu_snappy_pelican`; catalog defaults Fable 5.1 high, Opus 5.5 medium; cost index Fable .75/.86/1/1.38/1.74, Opus .48/.66/1/1.66/3.44 (low..max, high = 1).

---

## 5. Open questions for you

1. **Opus 5.5 default:** keep xhigh (today's behaviour, 1.66× high) or drop to high (Anthropic suggests a sweep; medium is its own default)? My pick: keep xhigh, revisit once the status line shows effort for a week.
2. **`max` as a channel default:** allow with a warning, or refuse? My pick: refuse (thread/message only).
3. **One-off syntax:** `[max]` tag + `ultrathink`, or also a Claude-side `@@effort once <level>` for plain words? My pick: tag + ultrathink only in v1.
4. **Subagent lever:** tell Claude it may run mechanical subagents at medium? My pick: not in v1.
5. **Interactive settings (separate change):** replace the legacy `effortLevel` in `~/.claude/settings.json` with `modelSettings` (`claude-fable-5-1: high`, `claude-opus-5-5: xhigh`)? Without it your terminal Fable sessions run at xhigh and Opus 5.5 at medium.
6. **Hot reload** of `model_context.json` through the existing SIGHUP path, so defaults change without a restart?

---

## 6. Decisions (binding — the user's answers, 2026-10-20)

These override anything above where they differ.

1. **Defaults table:** `fable: high`, `opus: xhigh`, `sonnet: high`, `haiku: medium`, `default: high` (Fable's picks accepted).
2. **One-off tag position:** only at the **start** of the message. Any leading Slack user mentions (`<@U…>`, possibly several, any user id) and whitespace before the tag are skipped first — for top-level messages **and** thread replies (in a thread the daemon currently strips only a leading bot mention; a mention mid-text is not a tag position). A tag anywhere else in the text is ordinary text. `ultrathink` passes through untouched (CLI-native).
3. **`max`:** allowed as a thread pick or a one-off tag; **refused as a channel default** with a short note.
4. **One-off syntax:** `[level]` tag + `ultrathink` only. No Claude-side `@@effort once`.
5. **Subagent effort — enable Claude Code's built-in relative effort.** The bridge sets `CLAUDE_CODE_SNAPPY_PELICAN=1` in every `claude` child's environment (alongside popping `CLAUDE_CODE_EFFORT_LEVEL`). This unlocks the Agent tool's `effort: "lower" | "higher"` (one step from the parent's level; measured: Opus high → "lower" → medium, Fable high → "higher" → xhigh). It is an unreleased CLI flag: if a future CLI drops it, subagents just inherit the thread's level — no breakage. Add **one sentence** to the bridge's Slack system prompt, adapted from superpowers:subagent-driven-development "Model Selection": when delegating, pass effort "lower" for mechanical, self-checkable briefs (bounded search, grep-and-report, fetch-and-summarize) and "higher" for one well-specified piece that needs more reasoning (planning, design, hard review); omit otherwise; don't lower effort on multi-step work — extra turns cost more than the saved tokens.
6. **Out of scope for this change:** `~/.claude/settings.json` legacy-key fix; Claude self-escalation (`@@effort once higher`); Slack-settable per-model default; hot-reload of `model_context.json` (unless it falls out for free from the existing SIGHUP reload).
7. **`.env`:** the bridge's live `.env` drops `CLAUDE_CODE_EFFORT_LEVEL` at deploy time (deploy step, not a code task); `.env.example` gets the comment explained in §3.4.
8. **Live status preview:** the status-line change must be previewable with `tools/preview_status.py` before deploy (the user approves status-line changes before they go live).
9. **Base branch:** `feat/effort` is stacked on `feat/thread-model` (the model-pick feature is not on `main` yet). It will later be merged into `daily`, which has diverged (quota status segment, diff rendering, session-replace notice). Keep changes local to the effort feature to keep that merge small.
