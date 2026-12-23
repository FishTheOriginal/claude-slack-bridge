"""
attachments.py — Slack file download/upload helpers for the bridge.

The daemon (which holds the bot token) uses these helpers to:
  * INBOUND: download files a user attached in Slack (``url_private``) to a
    per-thread temp dir, so the local paths can be injected into Claude's prompt.
  * OUTBOUND: parse the agent's ``@@attach <abs_path>`` markers out of its reply,
    attach the existing paths to the reply message, so the text, summary and
    files land as one message.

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


async def upload_files(
    slack_client: Any,
    channel: str,
    thread_ts: str,
    paths: list[str],
    *,
    post_message: Callable[[], Any] | None = None,
    session_factory: Callable[[], Any] | None = None,
) -> list[str]:
    """Upload each EXISTING path into the thread, together in as few messages as possible.

    *post_message*, when given, posts the reply message and returns
    ``(ts, kwargs_sent)``; the first ``MAX_FILES_PER_MESSAGE`` files are then
    attached to it with ``chat.update``, so text, summary and files are one
    message. They are not put on the file share itself: Slack does not draw the
    grey context line there. If attaching fails, the files are uploaded again
    and shared as a file message under the reply.

    The upload is Slack's external one, step by step (reserve, send bytes,
    complete) because a file must be completed without a channel to be attached.

    Returns the uploaded paths. Missing paths and per-file upload errors are
    logged and skipped, not raised. *post_message* is called even when no file
    makes it; if it raises, the files are shared first and the error re-raised.
    """
    make_session = session_factory or aiohttp.ClientSession
    reserved = await _reserve(slack_client, paths, make_session)
    uploaded: list[str] = []

    if post_message is not None:
        try:
            ts, message = await post_message()
        except Exception:
            await _share_all(slack_client, reserved, channel, thread_ts)  # files still go out
            raise
        first, reserved = reserved[:MAX_FILES_PER_MESSAGE], reserved[MAX_FILES_PER_MESSAGE:]
        if first:
            try:
                await _complete(slack_client, first)
                await slack_client.chat_update(
                    channel=channel, ts=ts, file_ids=[fid for _, fid in first], **message
                )
                uploaded = [path for path, _ in first]
            except Exception as exc:
                logger.warning(
                    "Attaching files to the reply failed (%s) — sharing them under it.", exc
                )
                # A completed file cannot be completed again, so upload afresh.
                again = await _reserve(slack_client, [p for p, _ in first], make_session)
                reserved = again + reserved

    uploaded += await _share_all(slack_client, reserved, channel, thread_ts)

    for path in uploaded:
        logger.info("Uploaded %s to thread %s", path, thread_ts)
    return uploaded


async def _share_all(
    slack_client: Any, reserved: list[tuple[str, str]], channel: str, thread_ts: str
) -> list[str]:
    """Share *reserved* in the thread as file messages; return the paths that went out."""
    shared: list[str] = []
    for i in range(0, len(reserved), MAX_FILES_PER_MESSAGE):
        batch = reserved[i:i + MAX_FILES_PER_MESSAGE]
        try:
            await _complete(slack_client, batch, channel_id=channel, thread_ts=thread_ts)
        except Exception as exc:
            logger.warning(
                "Sharing %s failed (%s) — skipping.", ", ".join(p for p, _ in batch), exc
            )
            continue
        shared.extend(path for path, _ in batch)
    return shared


async def _reserve(
    slack_client: Any, paths: list[str], make_session: Callable[[], Any]
) -> list[tuple[str, str]]:
    """Reserve a file id for each existing path and send its bytes: ``(path, file_id)``."""
    reserved: list[tuple[str, str]] = []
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
    return reserved


async def _complete(slack_client: Any, batch: list[tuple[str, str]], **share: str) -> None:
    """Finish the upload of *batch*; with ``channel_id``/``thread_ts`` also post it."""
    files = json.dumps([{"id": fid, "title": os.path.basename(p)} for p, fid in batch])
    await slack_client.api_call("files.completeUploadExternal", data={"files": files, **share})
