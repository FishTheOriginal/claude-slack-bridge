# Using the Claude bot from Slack

One page for people who drive Claude Code from Slack. The bot works inside the project mapped to the channel.

## Start, continue, stop

- **Start a thread:** @-mention the bot in a channel, e.g. `@claude-bot fix the login redirect`. It answers in a thread.
- **Continue:** reply in that thread; no mention needed. The thread keeps its session, so Claude remembers the earlier messages and its work there. If it ever can't resume, the reply starts with `⚠️ New session:` and it only knows the thread's messages.
- **New topic, new thread.** Each message is answered with the whole thread in context, so long threads cost more per message. The status line says "consider a new session" once the context is more than half full.
- **Slash commands:** send `@claude-bot /<command> <args>` to run that Claude Code command; in a thread a space before the `/` also works (Slack won't send a message that starts with `/`).
- **Stop a run:** react 🛑 on the live status message (the bot pre-adds it) or on the message that started the run. The run is killed, `⏹️ Stopped.` is posted and the partial reply is dropped.

## When Claude is logged out

- If the bot's Claude login on the server has ended (signed out, expired, reached its time limit, revoked), the run replies with the error (`Not logged in`, `Failed to authenticate: this login reached its time limit`, …) and the bot follows with `🔑 Claude is logged out` and a **sign-in link**. Open it, approve, and **reply in that thread with the code** the page shows (just the code). `✅ Claude is signed in again` means it worked; send your message again.
- Only that link's code works: a code or link from `claude auth login` run by hand on the server is not accepted in Slack. No server access is needed.
- A wrong or stale code gets a fresh link (3 tries); a link waits 10 minutes. Reply `cancel` to stop, or `@claude-bot reauth` (in a thread: just `reauth`) to get a link at any time. Other messages in that thread leave the waiting link in place.
- When an error only might be the login (`authentication failed`), the bot checks; if it can't tell, it says `🔑 If Claude's login on the server has ended, reply reauth` instead of posting a link.
- Only one sign-in runs at a time; `reauth` in another thread moves it there. An admin can limit who may do this (`SECURITY_REAUTH_USERS`); by default anyone who can use the bot can.

## Model and effort

- **Model for this thread:** `@claude-bot use Fable for this thread` (also `opus`, `sonnet`, `haiku`). Undo: `@claude-bot back to the default model`.
- **Default for the whole channel:** `@claude-bot make Haiku this channel's default`; undo with `back to the default model for this channel`.
- **Which model a name runs:** `fable`, `opus`, `sonnet` and `haiku` run the newest of that line the bot's Claude CLI knows (Nov 2026: Fable 5.2, Opus 5.5, Sonnet 5.5, Haiku 5.5). For an exact version give its id, e.g. `use claude-haiku-4-5 for this thread`. Mythos has no short name: `claude-mythos-5-2`, and only with access.
- **Effort** is how hard it thinks: `low`, `medium`, `high`, `xhigh` or `max`. Same phrases: `use xhigh for this thread`, `make high this channel's default effort`, `back to the default effort`. `max` is for a thread or a single message, never a channel.
- **@-mention the bot in the message that asks.** A thread reply without the mention never changes the thread's or channel's model or effort, so you can discuss levels freely; a new thread's first message always carries the mention.
- **Confirmation:** after a change the reply ends with one line per change, e.g. `🎚️ Effort for this thread: xhigh (was high) — say "back to the default effort" to undo.` If a change couldn't be applied, a note says why instead.
- **Defaults** when nothing is picked: xhigh for every model.
- **One message only:** start it with `[xhigh]` or `[max]`, e.g. `[max] why does the signup test fail only on CI?`; nothing sticks, and in a thread reply it needs no @-mention. Writing `ultrathink` anywhere in a message asks for deeper reasoning on that turn.
- **Ask** "what model and effort are you on?" and it tells you.

## Worktrees

- Start a thread with `[<worktree>]` to work in that git worktree: `@claude-bot [hotfix] why is /healthz returning 500?`. The thread stays there; replies need no tag. An effort tag can go before or after it: `[hotfix] [max] …`. A label that matches no worktree is dropped and the thread runs in the channel's main checkout.

## Files and diffs

- **Attach files** to any message, new thread or reply: images are looked at, documents are read.
- **Files back:** ask for a file, screenshot or image and it is uploaded into the thread, in the same message as the reply text (up to 10 files per message; more follow in extra messages).
- **Diffs** come as `diff` code blocks: colored on desktop, plain on phones. Ask for a **phone version** to get them as PNG images, one per changed file (long ones split into pages).

## The live status message

- While a run works, one message in the thread is updated every ~10 s: `🔄 Working… · live status — not the reply`, the todo list, subagents, the latest actions (newest on top), changed files with +/− lines, errors, then a grey resource line: tools used, tokens (↑ in, ↓ out, ⚡ cache), `$ msg · $ total`, `ctx` used/window (%), turns, elapsed, model, effort and your plan's usage (5h, 7d, a per-model weekly limit).
- `⏳ idle …` means no activity for a while; a run with none for 30 minutes is stopped.
- When the reply is posted the status message is removed; the reply carries the changed-files list and the grey line as its footer. When the reply has files, that footer comes as its own small message right under them (Slack does not show it on a file message).
