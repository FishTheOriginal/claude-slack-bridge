"""
attachments.py — Slack file download/upload helpers for the bridge.

The daemon (which holds the bot token) uses these helpers to:
  * INBOUND: download files a user attached in Slack (``url_private``) to a
    per-thread temp dir, so the local paths can be injected into Claude's prompt.
  * OUTBOUND: parse the agent's ``@@attach <abs_path>`` markers out of its reply,
    upload the existing paths into the thread with the remaining text, so the
    reply and its files land as one message.

The ``claude -p`` subprocess never has the bot token (it is stripped from its
env in ``claude_handler._run_claude``), so ALL Slack file I/O lives here and is
driven by the daemon, not the subprocess.
"""

import asyncio
import json
import logging
import os
import re
from typing import Any, Callable

import aiohttp

logger = logging.getLogger(__name__)

DEFAULT_INBOUND_DIR = "/tmp/slack-bridge/in"
_DEFAULT_MIMETYPE = "application/octet-stream"


async def download_files(
    files: list[dict],
    thread_ts: str,
    bot_token: str,
    *,
    base_dir: str = DEFAULT_INBOUND_DIR,
    session_factory: Callable[[], Any] | None = None,
) -> list[tuple[str, str]]:
    """Download each Slack file's ``url_private`` into ``base_dir/<thread_ts>/<name>``.

    Returns a list of ``(local_path, mimetype)`` for files that downloaded OK.
    Failures (non-200, network error) are logged and skipped, not raised, so one
    bad file never blocks the run.
    """
    if not files:
        return []

    dest_dir = os.path.join(base_dir, thread_ts)
    os.makedirs(dest_dir, exist_ok=True)

    make_session = session_factory or aiohttp.ClientSession
    headers = {"Authorization": f"Bearer {bot_token}"}
    results: list[tuple[str, str]] = []

    real_dest = os.path.realpath(dest_dir)

    async with make_session() as session:
        for f in files:
            url = f.get("url_private")
            # The Slack-provided name is attacker-influenced (a workspace member
            # chooses the uploaded filename). Reduce it to a bare basename so a
            # name like "../../etc/x" or "/etc/x" cannot escape the thread dir.
            name = os.path.basename(f.get("name") or "")
            if name in ("", ".", ".."):
                name = "attachment"
            mimetype = f.get("mimetype") or _DEFAULT_MIMETYPE
            if not url:
                logger.warning("Slack file %r has no url_private — skipping.", name)
                continue
            try:
                async with session.get(url, headers=headers) as resp:
                    if resp.status != 200:
                        logger.warning(
                            "Download of %s failed (status %s) — skipping.", name, resp.status
                        )
                        continue
                    data = await resp.read()
            except Exception as exc:
                logger.warning("Download of %s failed (%s) — skipping.", name, exc)
                continue

            local_path = os.path.join(dest_dir, name)
            # Defence in depth: never write outside the per-thread dir even if
            # the basename sanitisation above is somehow bypassed.
            if os.path.realpath(local_path) != os.path.join(real_dest, name):
                logger.warning("Refusing to write %s outside %s — skipping.", name, real_dest)
                continue
            with open(local_path, "wb") as out:
                out.write(data)
            results.append((local_path, mimetype))
            logger.info("Downloaded Slack file %s -> %s (%s)", name, local_path, mimetype)

    return results


# A line that is exactly ``@@attach <path>`` (leading/trailing whitespace ok).
_ATTACH_RE = re.compile(r"^\s*@@attach\s+(.+?)\s*$")


def parse_attach_markers(reply: str) -> tuple[str, list[str]]:
    """Split *reply* into (clean_text, attach_paths).

    ``@@attach <absolute_path>`` lines are removed and their paths collected in
    order; the remaining text is rejoined and stripped of surrounding blank lines.
    """
    kept: list[str] = []
    paths: list[str] = []
    for line in reply.splitlines():
        m = _ATTACH_RE.match(line)
        if m:
            paths.append(m.group(1))
        else:
            kept.append(line)
    return "\n".join(kept).strip(), paths


# Slack shows at most 10 files on one message; more spill into follow-up ones.
MAX_FILES_PER_MESSAGE = 10
# How long upload_files(wait_until_shown=True) waits for Slack to post the file
# message, and how often it asks. Images, videos and PDFs take ~1s.
SHARE_TIMEOUT = 10.0
SHARE_POLL_INTERVAL = 0.5


async def upload_files(
    slack_client: Any,
    channel: str,
    thread_ts: str,
    paths: list[str],
    *,
    blocks: list[dict] | None = None,
    session_factory: Callable[[], Any] | None = None,
    wait_until_shown: bool = False,
    share_timeout: float = SHARE_TIMEOUT,
    sleep: Callable[[float], Any] = asyncio.sleep,
) -> tuple[list[str], bool]:
    """Upload each EXISTING path into the thread, together in as few messages as possible.

    Slack's external upload, step by step: reserve each file
    (``files.getUploadURLExternal``), send its bytes, then share them all with
    ONE ``files.completeUploadExternal`` per ``MAX_FILES_PER_MESSAGE`` files.
    *blocks* (the reply text) ride on the first share, so the text and its files
    land as one message. ``files_upload_v2`` is not used: it sends ``blocks`` in
    the query string, which Slack refuses past a couple of KB.

    Returns ``(uploaded_paths, blocks_posted)``. When Slack refuses the blocks the
    files are shared without them and ``blocks_posted`` is False, so the caller
    posts the text itself. Missing paths and per-file upload errors are logged
    and skipped, not raised.

    ``files.completeUploadExternal`` returns before Slack posts the file message
    (it processes images, videos and PDFs first), so a message the caller posts
    right after would land above the files. With *wait_until_shown* this returns
    only once the last share is in the channel, or after *share_timeout* seconds.
    """
    reserved: list[tuple[str, str]] = []  # (path, file_id)
    make_session = session_factory or aiohttp.ClientSession
    async with make_session() as session:
        for path in paths:
            if not os.path.isfile(path):
                logger.warning("@@attach path does not exist — skipping: %s", path)
                continue
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
                ticket = await slack_client.files_getUploadURLExternal(
                    filename=os.path.basename(path), length=len(data)
                )
                async with session.post(ticket["upload_url"], data=data) as resp:
                    if resp.status != 200:
                        raise RuntimeError(f"status {resp.status}")
            except Exception as exc:
                logger.warning("Upload of %s failed (%s) — skipping.", path, exc)
                continue
            reserved.append((path, ticket["file_id"]))

    uploaded: list[str] = []
    blocks_posted = False
    last_shared: str | None = None
    for i in range(0, len(reserved), MAX_FILES_PER_MESSAGE):
        batch = reserved[i:i + MAX_FILES_PER_MESSAGE]
        try:
            posted = await _share(
                slack_client, batch, channel, thread_ts, blocks if i == 0 else None
            )
        except Exception as exc:
            logger.warning(
                "Sharing %s failed (%s) — skipping.", ", ".join(p for p, _ in batch), exc
            )
            continue
        blocks_posted = blocks_posted or posted
        last_shared = batch[-1][1]
        for path, _ in batch:
            uploaded.append(path)
            logger.info("Uploaded %s to thread %s", path, thread_ts)
    if wait_until_shown and last_shared:
        await _wait_until_shared(slack_client, last_shared, channel, share_timeout, sleep)
    return uploaded, blocks_posted


async def _wait_until_shared(
    slack_client: Any,
    file_id: str,
    channel: str,
    timeout: float,
    sleep: Callable[[float], Any],
) -> None:
    """Wait until ``files.info`` lists *file_id*'s share in *channel*, at most *timeout* s.

    The share appears with the file message's ts, so a message posted after
    this lands under the files. Best-effort: a refusal or timeout is logged.
    """
    for _ in range(max(1, int(timeout / SHARE_POLL_INTERVAL))):
        try:
            info = await slack_client.files_info(file=file_id)
        except Exception as exc:
            logger.warning("Could not check that file %s is shown (%s).", file_id, exc)
            return
        shares = (info.get("file") or {}).get("shares") or {}
        if any(channel in by_channel for by_channel in shares.values()):
            return
        await sleep(SHARE_POLL_INTERVAL)
    logger.warning("File %s not shown in %s after %.0fs; posting on.", file_id, channel, timeout)


async def _share(
    slack_client: Any,
    batch: list[tuple[str, str]],
    channel: str,
    thread_ts: str,
    blocks: list[dict] | None,
) -> bool:
    """Post the reserved ``(path, file_id)`` *batch* as ONE message in the thread.

    *blocks*, when given, go above the files. Returns whether they went out: when
    Slack refuses them the files are shared without them (a second refusal
    raises). Sent as a POST body (``data=``) so a long reply fits.
    """
    data = {
        "files": json.dumps([{"id": fid, "title": os.path.basename(p)} for p, fid in batch]),
        "channel_id": channel,
        "thread_ts": thread_ts,
    }
    if blocks:
        try:
            await slack_client.api_call(
                "files.completeUploadExternal", data={**data, "blocks": json.dumps(blocks)}
            )
            return True
        except Exception as exc:
            logger.warning(
                "Slack refused the reply text with the files (%s) — sharing them without it.",
                exc,
            )
    await slack_client.api_call("files.completeUploadExternal", data=data)
    return False
