# One-message reply implementation plan

**Goal:** text, `@@attach` files and summary arrive as one Slack message.
**Spec:** docs/superpowers/specs/2026-12-23-one-message-reply-design.md
**Execution:** native (superpowers:executing-plans), one reviewer at the end.
**Constraints:** no new dependencies; no merge into `daily`, no restart.

**Review Focus:** attach refused; more than 10 files; no file uploadable;
`invalid_blocks` text fallback; long reply with table/code.

## Task 1: `attachments.upload_files`
`upload_files(slack_client, channel, thread_ts, paths, *, post_message=None,
session_factory=None) -> list[str]`, where `post_message: () -> (ts, kwargs)`.
With it: call it first, share batch 1 without a channel, then
`chat_update(channel, ts, file_ids, **kwargs)`; on failure upload batch 1 again
and share it in the thread. Remove `blocks`, `wait_until_shown` and the wait.
Tests (`tests/test_attachments.py`): post then attach; refused attach re-shares;
11th file follows; no uploadable file still posts; no `post_message` shares.

## Task 2: `SlackDaemon._deliver_response`
`_post_payload(channel, thread_ts, payload) -> (ts, kwargs_sent)`. The footer
goes on the last payload; delete `_post_footer` and `_blocks_fallback_text` if
unused. Tests (`tests/test_slack_daemon_attachments.py`): one post carrying
text + footer then an update with the files; footer-only; `invalid_blocks`
updates with the plain text. Update `docs/slack-guide.md`.

## Task 3: verify live
Run the real `_deliver_response` against the test thread.
