# Slack → Claude (Project-Aware Bot)

Tag the bot directly in Slack to drive a Claude session inside a specific project. The daemon picks the project (and optionally a worktree) based on the channel and an optional `[label]` prefix.

> Day-to-day usage (mention rule, picks, tags, stop, status, files) is in the one-page [Slack guide](slack-guide.md); this page is the operator reference.

---

## How it works

1. You tag `@claude-bot` in a Slack channel (e.g. `#my-project`).
2. The daemon looks up the channel in `projects.json` to find the matching project directory.
3. It runs `claude -p` from that project directory inside the container — so Claude sees the project's `CLAUDE.md`, codebase, and full context.
4. The response is posted back as a thread reply.
5. You can continue the conversation by replying in the thread.

---

## Setup

### 1. Set `PROJECTS_DIR` in `.env`

Point it to the parent directory that contains all your projects:

```
PROJECTS_DIR=C:\Users\you\projects
```

This directory is mounted into the container at `/projects/`.

### 2. Create `projects.json`

Map each Slack channel to its project folder name (relative to `/projects/` inside the container):

```json
{
  "#my-project-channel": "/projects/my-project",
  "#another-channel": "/projects/another-project"
}
```

> **Tip:** The folder names must match the directory names inside `PROJECTS_DIR`. For example, if `PROJECTS_DIR=C:\Users\you\projects` and you have `C:\Users\you\projects\my-project`, then the container path is `/projects/my-project`.

See `projects.json.example` for a template.

### 3. Rebuild

```bash
docker compose up -d --build
```

### Adding new projects

Just add a line to `projects.json` and restart the daemon. No changes to `docker-compose.yml` needed.

---

## `projects.json` — channel → project routing

`projects.json` maps Slack channel keys to project configurations. It is gitignored and lives at the repo root.

### Channel key formats

| Format | Example | When to use |
|---|---|---|
| `#channel-name` | `#my-project` | Named public/private channels |
| Channel ID | `C012AB3CD45` | When you know the raw Slack channel ID |
| DM channel ID | `D095AGC9LLF` | Direct messages to the bot |

### Entry formats

**Plain string (legacy — still fully supported):**

```json
{
  "#my-project": "/path/to/project"
}
```

**Dict with optional `plugin_dir`:**

```json
{
  "#my-project": {
    "path": "/path/to/project",
    "plugin_dir": "/path/to/skill"
  }
}
```

**Optional `model`** — the channel's default Claude model (a CLI alias such as `fable`, `opus`, `haiku`, optionally `[1m]`, or a full `claude-…` id). Set it by hand and `./reload-mapping.sh`, or just tell the bot "make Fable this channel's default" — it writes this key itself. Model picks follow the same @-mention rule as effort picks (see [Sticky picks, in plain words](#sticky-picks-in-plain-words)).

```json
{
  "#my-project": { "path": "/path/to/project", "model": "fable" }
}
```

**Optional `effort`** — the channel's default reasoning effort: `low`, `medium`, `high` or `xhigh` (`max` is refused here — it is for a thread or a single message). Set it by hand and `./reload-mapping.sh`, or tell the bot "make high this channel's default effort". A thread's own pick wins over it.

```json
{
  "#my-project": { "path": "/path/to/project", "model": "fable", "effort": "high" }
}
```

Both formats can coexist in the same file. See `projects.json.example` for a full template.

### `plugin_dir` — loading Claude Code skills

When `plugin_dir` is set, the daemon passes `--plugin-dir <dir>` to `claude -p` so that a project-specific skill is loaded for every message in that channel.

**Use case:** You have a Claude Code skill — a directory with custom slash commands and a `CLAUDE.md` — that you want Claude to use automatically when someone messages the bot in a particular channel or DM.

**Worked example — PE Support Skill:**

The `pe-support-skill` handles Platform Engineering support tickets. It lives at `/Users/yen.chuang/repo/pe-support-skill` and its working directory is `/Users/yen.chuang/repo/pe-support-skill/pe-support-workspace`. When someone DMs the bot, the daemon runs:

```
claude -p --plugin-dir /Users/yen.chuang/repo/pe-support-skill \
          --dangerously-skip-permissions \
          --output-format stream-json --verbose
```

from the workspace directory, so the skill's commands and `CLAUDE.md` are active for every response.

`projects.json` entry:

```json
{
  "D095AGC9LLF": {
    "path": "/Users/yen.chuang/repo/pe-support-skill/pe-support-workspace",
    "plugin_dir": "/Users/yen.chuang/repo/pe-support-skill"
  }
}
```

---

## Reasoning effort

Every run has a reasoning effort: `low`, `medium`, `high`, `xhigh` or `max`. Higher levels think more and cost more.

### Sticky picks, in plain words

Ask the bot, in a new message or a thread reply:

```
@claude-bot use xhigh for this thread
@claude-bot make high this channel's default effort
@claude-bot back to the default effort
```

Claude answers with a marker line (`@@effort thread <level>` or `@@effort channel <level>`, with `default` in place of the level to clear a pick). The bridge records the pick, removes the line from the reply and re-runs your message with the pick in place. A thread pick is stored with the thread and survives a restart. A channel pick is written to the channel's `projects.json` entry as `"effort"` (see above) and applies to every thread without its own pick.

The message that asks must @-mention the bot — a top-level message always does, a thread reply only when you include it. Markers in a reply without the mention are removed and not applied, and the reply ends with `To change the model or effort, @-mention me in the message.` The same rule covers model picks. Every recorded pick is confirmed by one bridge-written line at the end of the reply, e.g. `🎚️ Effort for this thread: xhigh (was high) — say "back to the default effort" to undo.`; a cleared pick names what it falls back to.

Each run takes the first of these that is set:

one-off tag → thread pick → channel `effort` → per-model default in `model_context.json` (`fable: high`, `opus: xhigh`, `sonnet: high`, `haiku: medium`, `default: high`; edit the file and restart to change it)

The table keys match parts of the model id. When the bridge passes no `--model` (no pick and no `CLAUDE_MODEL`), it uses the `model` from `~/.claude/settings.json`, which the bridge reads once at start; restart the bridge after editing that file.

### One message only: `[level]`

Start a message with `[low]`, `[medium]`, `[high]`, `[xhigh]` or `[max]` to use that level for this one run. No pick changes.

```
@claude-bot [max] find the race in session_store.py
@claude-bot [hotfix] [max] why is /healthz returning 500?
@claude-bot [max] [hotfix] why is /healthz returning 500?
```

In a thread, reply with e.g. `[xhigh] now try the other approach`.

The tag goes at the start of a top-level message or a thread reply, after any `@mentions`. Next to a worktree label (see [Worktrees](#worktrees)) it can go first or second. A thread reply only takes the effort tag, because the thread keeps its worktree. A tag anywhere else in the text is plain text.

Writing `ultrathink` in a message also works, as it does in the CLI. It asks for deeper reasoning on that turn and leaves the level unchanged.

The live status line shows the level the bridge asked for, e.g. `… · effort high`, or `effort max (this message)` for a one-off tag.

### `max`

`max` is for a thread pick or a single `[max]` message, never a channel default. Asking for it as a channel default is refused with a note, and `"effort": "max"` written by hand in `projects.json` or `model_context.json` is ignored with a warning in the log. Subagents inherit the run's level, so a `[max]` message spawns max subagents. That is where max gets expensive.

### Switching models

A sticky effort pick survives a model switch. With no pick, the default follows the new model family: an Opus thread switched to Fable goes from `xhigh` to `high`. Models that don't support `xhigh` or `max` are clamped to `high` by the CLI, silently; the status line still shows the requested level.

### Caveats

- A worktree named after an effort level can't be picked with a tag: `[high]` is always an effort.
- A `[max]` message that also asks for a sticky pick runs at max but may not record the pick. For example, in `[max] use max for this thread` Claude sees the run already at max and treats the request as done. Send the sticky request on its own.

### What the bridge passes to `claude`

- `--effort <level>` on every run: new thread, resume, re-run after a pick and scrape fallback. The CLI's own effort settings never decide. Keep a `default` row in `model_context.json`; without one, a model that matches no row runs with no `--effort`.
- `CLAUDE_CODE_EFFORT_LEVEL` is removed from the child's environment. It would silently override the flag.
- `CLAUDE_CODE_SNAPPY_PELICAN=1` is set, so Claude can pass `effort: "lower" | "higher"` (one step from the run's level) to the subagents it starts.

---

## Worktrees

The bridge understands `git worktree` checkouts so you can drive multiple branches of the same project from a single Slack channel without juggling configs. Worktrees flow in **both directions**:

- **Slack → Claude:** prefix a top-level message with `[<worktree>]` to route it to that worktree.
- **Claude → Slack:** when Claude (running inside a worktree) calls `ask_on_slack`, the bridge tags the first Slack post with the worktree name so concurrent sessions in the same channel are easy to tell apart.

### Calling a worktree from Slack

When you tag the bot in a channel, prepend the worktree name in square brackets:

```
@claude-bot [feature-auth] add a unit test for the new login flow
@claude-bot [hotfix] why is /healthz returning 500?
```

The bridge:

1. Parses the leading `[label]` from the message.
2. Looks for a directory named `<label>` *next to* the channel's default `path` and verifies it's a git checkout (has a `.git` file or directory).
3. Strips the `[label]` prefix and runs `claude -p` from that worktree's directory — so Claude sees that branch's code, `CLAUDE.md`, and uncommitted changes.
4. Locks the resulting Slack thread to that worktree. **Reply in the thread normally — no need to repeat the `[label]` prefix.**

Slack formatting around the tag is tolerated, so `*[feature-auth]* fix login` (bolded by Slack) works the same as the plain version.

Create worktrees with `git worktree add ../<label>` and they become routable instantly with no config edits. If the label doesn't resolve to a sibling git directory, the message falls back to the channel's default project path and a warning is logged — messages are never silently dropped.

> **Security note:** labels are restricted to `[A-Za-z0-9._-]` so a crafted message like `[../etc]` cannot escape the project parent directory.

### How Claude shows the worktree in replies

When Claude calls `ask_on_slack` from a session running inside a worktree, the MCP server reads the client's first MCP root and uses its basename as the worktree label. That label is prepended (bolded) to the **first** message of the Slack thread:

```
*[feature-auth]* Should I overwrite the existing migration file or generate a new one?
```

Subsequent posts in the same thread are not re-tagged — the prefix is only there so you can tell threads apart at a glance when several worktrees are asking questions in the same channel. If the MCP client doesn't expose roots (or none are set), the message is posted untagged.

### Example workflow

```bash
# In your project repo:
git worktree add ../myproject-feature-auth feature/auth
git worktree add ../myproject-hotfix       hotfix/login-500
```

In Slack:

```
You:        @claude-bot [myproject-feature-auth] write a test for the new login redirect
Claude-bot: *[myproject-feature-auth]* I've added tests/auth/test_login_redirect.py — want
            me to also cover the failure path?
You:        (reply in thread) yes, and run the suite to confirm
```

Meanwhile in the same channel:

```
You:        @claude-bot [myproject-hotfix] what's causing /healthz to 500?
Claude-bot: *[myproject-hotfix]* The healthcheck imports a module renamed in main but
            not yet on this branch. ...
```

Both threads run independently, each in its own worktree, with no config changes needed beyond `git worktree add`.
