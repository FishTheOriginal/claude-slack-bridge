"""Unit tests for src/attachments.py — Slack file download/upload + marker parsing."""

import asyncio
import json
import os

import attachments
from attachments import download_files
from claude_handler import _append_attachment_note


# ---------- fake aiohttp session ----------

class _FakeResponse:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self._body = body

    async def read(self) -> bytes:
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    """Stand-in for aiohttp.ClientSession. Records GET calls; returns queued responses."""

    def __init__(self, responses: dict[str, _FakeResponse]) -> None:
        self._responses = responses
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, headers: dict | None = None):
        self.calls.append((url, headers or {}))
        return self._responses[url]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _factory(session: FakeSession):
    def _make():
        return session
    return _make


# ---------- download_files ----------

class TestDownloadFiles:
    def test_downloads_to_per_thread_dir_and_returns_path_mimetype(self, tmp_path):
        files = [
            {"name": "diagram.png", "url_private": "https://files.slack/u1", "mimetype": "image/png"},
        ]
        session = FakeSession({"https://files.slack/u1": _FakeResponse(200, b"PNGDATA")})

        result = asyncio.run(
            download_files(
                files, thread_ts="T-1", bot_token="xoxb-secret",
                base_dir=str(tmp_path), session_factory=_factory(session),
            )
        )

        expected_path = str(tmp_path / "T-1" / "diagram.png")
        assert result == [(expected_path, "image/png")]
        assert os.path.exists(expected_path)
        with open(expected_path, "rb") as fh:
            assert fh.read() == b"PNGDATA"

    def test_sends_bearer_authorization_header(self, tmp_path):
        files = [{"name": "a.pdf", "url_private": "https://files.slack/u2", "mimetype": "application/pdf"}]
        session = FakeSession({"https://files.slack/u2": _FakeResponse(200, b"%PDF")})

        asyncio.run(
            download_files(
                files, thread_ts="T-2", bot_token="xoxb-tok",
                base_dir=str(tmp_path), session_factory=_factory(session),
            )
        )

        url, headers = session.calls[0]
        assert url == "https://files.slack/u2"
        assert headers["Authorization"] == "Bearer xoxb-tok"

    def test_skips_failed_download_gracefully(self, tmp_path):
        files = [
            {"name": "ok.png", "url_private": "https://files.slack/ok", "mimetype": "image/png"},
            {"name": "bad.png", "url_private": "https://files.slack/bad", "mimetype": "image/png"},
        ]
        session = FakeSession({
            "https://files.slack/ok": _FakeResponse(200, b"OK"),
            "https://files.slack/bad": _FakeResponse(403, b"forbidden"),
        })

        result = asyncio.run(
            download_files(
                files, thread_ts="T-3", bot_token="t",
                base_dir=str(tmp_path), session_factory=_factory(session),
            )
        )

        assert result == [(str(tmp_path / "T-3" / "ok.png"), "image/png")]

    def test_defaults_mimetype_when_absent(self, tmp_path):
        files = [{"name": "blob.bin", "url_private": "https://files.slack/b"}]
        session = FakeSession({"https://files.slack/b": _FakeResponse(200, b"x")})

        result = asyncio.run(
            download_files(
                files, thread_ts="T-4", bot_token="t",
                base_dir=str(tmp_path), session_factory=_factory(session),
            )
        )

        assert result == [(str(tmp_path / "T-4" / "blob.bin"), "application/octet-stream")]

    def test_empty_files_returns_empty(self, tmp_path):
        result = asyncio.run(
            download_files([], thread_ts="T-5", bot_token="t", base_dir=str(tmp_path))
        )
        assert result == []

    def test_traversal_name_is_contained_to_basename(self, tmp_path):
        # A malicious Slack filename must not escape the per-thread dir.
        files = [
            {"name": "../../evil.png", "url_private": "https://files.slack/ev", "mimetype": "image/png"},
        ]
        session = FakeSession({"https://files.slack/ev": _FakeResponse(200, b"X")})

        result = asyncio.run(
            download_files(
                files, thread_ts="T-6", bot_token="t",
                base_dir=str(tmp_path), session_factory=_factory(session),
            )
        )

        # Written as the basename inside the thread dir, NOT outside it.
        expected = str(tmp_path / "T-6" / "evil.png")
        assert result == [(expected, "image/png")]
        assert os.path.exists(expected)
        assert not os.path.exists(str(tmp_path / "evil.png"))

    def test_absolute_name_is_contained_to_basename(self, tmp_path):
        # An absolute filename must NOT be written to that absolute location.
        files = [
            {"name": "/etc/pwned.png", "url_private": "https://files.slack/ab", "mimetype": "image/png"},
        ]
        session = FakeSession({"https://files.slack/ab": _FakeResponse(200, b"X")})

        result = asyncio.run(
            download_files(
                files, thread_ts="T-7", bot_token="t",
                base_dir=str(tmp_path), session_factory=_factory(session),
            )
        )

        expected = str(tmp_path / "T-7" / "pwned.png")
        assert result == [(expected, "image/png")]
        assert os.path.exists(expected)


class TestAppendAttachmentNote:
    def test_no_files_returns_prompt_unchanged(self):
        assert _append_attachment_note("hello", []) == "hello"

    def test_single_file_appended(self):
        out = _append_attachment_note("hi", [("/tmp/x/diagram.png", "image/png")])
        assert out == "hi\n\n[User attached: /tmp/x/diagram.png (image/png)]"

    def test_multiple_files_comma_joined(self):
        out = _append_attachment_note(
            "do it",
            [("/tmp/x/diagram.png", "image/png"), ("/tmp/x/spec.pdf", "application/pdf")],
        )
        assert out == (
            "do it\n\n[User attached: /tmp/x/diagram.png (image/png), "
            "/tmp/x/spec.pdf (application/pdf)]"
        )


# ---------- parse_attach_markers + upload_files ----------

from unittest.mock import AsyncMock, call

from attachments import parse_attach_markers, upload_files


class TestParseAttachMarkers:
    def test_no_markers_returns_text_and_empty(self):
        text, paths = parse_attach_markers("just a normal reply")
        assert text == "just a normal reply"
        assert paths == []

    def test_extracts_marker_and_strips_line(self):
        reply = "Here is the chart.\n@@attach /tmp/out/chart.png\nLet me know."
        text, paths = parse_attach_markers(reply)
        assert paths == ["/tmp/out/chart.png"]
        assert "@@attach" not in text
        assert text == "Here is the chart.\nLet me know."

    def test_multiple_markers_in_order(self):
        reply = "@@attach /a/one.png\nbody\n@@attach /b/two.pdf"
        text, paths = parse_attach_markers(reply)
        assert paths == ["/a/one.png", "/b/two.pdf"]
        assert text == "body"

    def test_marker_with_surrounding_whitespace(self):
        reply = "text\n   @@attach   /tmp/x/file.png   \nmore"
        text, paths = parse_attach_markers(reply)
        assert paths == ["/tmp/x/file.png"]
        assert text == "text\nmore"

    def test_only_markers_yields_empty_text(self):
        reply = "@@attach /tmp/x/only.png"
        text, paths = parse_attach_markers(reply)
        assert text == ""
        assert paths == ["/tmp/x/only.png"]


class _UploadResp:
    def __init__(self, status: int) -> None:
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeUploadSession:
    """Stand-in for aiohttp.ClientSession on the upload side: records POSTs."""

    def __init__(self, fail_urls: set[str] | None = None) -> None:
        self.posts: list[tuple[str, bytes]] = []
        self._fail = fail_urls or set()

    def post(self, url: str, data: bytes):
        self.posts.append((url, data))
        return _UploadResp(500 if url in self._fail else 200)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _upload_client(complete_side_effect=None):
    """AsyncMock Slack client: file N gets id ``F<N>`` and upload URL ``u<N>``."""
    client = AsyncMock()
    counter = iter(range(1, 1000))

    async def _get_url(filename, length):
        n = next(counter)
        return {"upload_url": f"u{n}", "file_id": f"F{n}"}

    client.files_getUploadURLExternal.side_effect = _get_url
    client.api_call.side_effect = complete_side_effect
    return client


def _completes(client) -> list[dict]:
    """The ``data`` of each files.completeUploadExternal call, in order."""
    out = []
    for c in client.api_call.await_args_list:
        assert c.args == ("files.completeUploadExternal",)
        out.append(c.kwargs["data"])
    return out


def _upload(client, paths, session=None, **kw):
    session = session or FakeUploadSession()
    return asyncio.run(upload_files(
        client, channel="C1", thread_ts="T-1", paths=paths,
        session_factory=_factory(session), **kw,
    ))


class TestUploadFiles:
    def test_files_go_out_together_in_one_message(self, tmp_path):
        a, b = tmp_path / "a.png", tmp_path / "b.pdf"
        a.write_bytes(b"PNG")
        b.write_bytes(b"PDF!")
        client = _upload_client()
        session = FakeUploadSession()

        uploaded, blocks_posted = _upload(client, [str(a), str(b)], session)

        assert uploaded == [str(a), str(b)]
        assert blocks_posted is False
        assert [c.kwargs for c in client.files_getUploadURLExternal.await_args_list] == [
            {"filename": "a.png", "length": 3}, {"filename": "b.pdf", "length": 4},
        ]
        assert session.posts == [("u1", b"PNG"), ("u2", b"PDF!")]
        (data,) = _completes(client)
        assert json.loads(data["files"]) == [
            {"id": "F1", "title": "a.png"}, {"id": "F2", "title": "b.pdf"},
        ]
        assert data["channel_id"] == "C1"
        assert data["thread_ts"] == "T-1"
        assert "blocks" not in data

    def test_blocks_ride_on_the_same_message(self, tmp_path):
        a = tmp_path / "a.png"
        a.write_bytes(b"PNG")
        blocks = [{"type": "markdown", "text": "Here it is."}]
        client = _upload_client()

        uploaded, blocks_posted = _upload(client, [str(a)], blocks=blocks)

        assert uploaded == [str(a)]
        assert blocks_posted is True
        (data,) = _completes(client)
        # Sent in the POST body: Slack refuses a long reply in the query string.
        assert json.loads(data["blocks"]) == blocks

    def test_rejected_blocks_retry_without_them(self, tmp_path):
        a = tmp_path / "a.png"
        a.write_bytes(b"PNG")
        client = _upload_client(complete_side_effect=[RuntimeError("invalid_blocks"), {"ok": True}])

        uploaded, blocks_posted = _upload(
            client, [str(a)], blocks=[{"type": "markdown", "text": "x"}]
        )

        assert uploaded == [str(a)]
        assert blocks_posted is False
        first, second = _completes(client)
        assert "blocks" in first and "blocks" not in second

    def test_skips_nonexistent_path(self, tmp_path):
        good = tmp_path / "good.png"
        good.write_bytes(b"X")
        missing = str(tmp_path / "nope.png")
        client = _upload_client()

        uploaded, _ = _upload(client, [missing, str(good)])

        assert uploaded == [str(good)]
        assert client.files_getUploadURLExternal.await_count == 1
        (data,) = _completes(client)
        assert [f["title"] for f in json.loads(data["files"])] == ["good.png"]

    def test_skips_file_whose_upload_fails(self, tmp_path):
        a, b = tmp_path / "a.png", tmp_path / "b.png"
        a.write_bytes(b"A")
        b.write_bytes(b"B")
        client = _upload_client()

        uploaded, _ = _upload(client, [str(a), str(b)], FakeUploadSession(fail_urls={"u1"}))

        assert uploaded == [str(b)]
        (data,) = _completes(client)
        assert [f["id"] for f in json.loads(data["files"])] == ["F2"]

    def test_more_files_than_one_message_holds_spill_over(self, tmp_path):
        n = attachments.MAX_FILES_PER_MESSAGE + 2
        paths = []
        for i in range(n):
            p = tmp_path / f"f{i}.txt"
            p.write_bytes(b"x")
            paths.append(str(p))
        client = _upload_client()

        uploaded, blocks_posted = _upload(client, paths, blocks=[{"type": "markdown", "text": "x"}])

        assert uploaded == paths
        assert blocks_posted is True
        first, second = _completes(client)
        assert len(json.loads(first["files"])) == attachments.MAX_FILES_PER_MESSAGE
        assert len(json.loads(second["files"])) == 2
        assert "blocks" in first and "blocks" not in second  # text rides on the first

    def test_nothing_uploaded_means_blocks_not_posted(self, tmp_path):
        client = _upload_client()

        uploaded, blocks_posted = _upload(
            client, [str(tmp_path / "nope.png")], blocks=[{"type": "markdown", "text": "x"}]
        )

        assert (uploaded, blocks_posted) == ([], False)
        client.api_call.assert_not_awaited()

    def test_empty_paths_no_upload(self):
        client = _upload_client()
        assert _upload(client, []) == ([], False)
        client.files_getUploadURLExternal.assert_not_awaited()
        client.api_call.assert_not_awaited()


def _shares(*channels):
    """A files.info reply whose file is shared into *channels* (none: not yet)."""
    return {"file": {"shares": {"private": {ch: [{"ts": "1.1"}] for ch in channels}}}}


class TestWaitUntilShown:
    # completeUploadExternal returns before Slack posts the file message (images,
    # videos and PDFs are processed first), so anything posted right after it,
    # like the reply footer, lands ABOVE the files. With wait_until_shown the
    # upload returns only once files.info lists the share in the channel.
    def test_waits_for_the_share_of_the_last_file(self, tmp_path):
        a = tmp_path / "a.png"
        a.write_bytes(b"PNG")
        client = _upload_client()
        client.files_info.side_effect = [_shares(), _shares("C-other"), _shares("C1")]
        sleeps: list[float] = []

        async def _sleep(s):
            sleeps.append(s)

        uploaded, _ = _upload(client, [str(a)], wait_until_shown=True, sleep=_sleep)

        assert uploaded == [str(a)]
        assert [c.kwargs for c in client.files_info.await_args_list] == [{"file": "F1"}] * 3
        assert len(sleeps) == 2

    def test_gives_up_after_the_timeout(self, tmp_path, caplog):
        a = tmp_path / "a.png"
        a.write_bytes(b"PNG")
        client = _upload_client()
        client.files_info.return_value = _shares()

        async def _sleep(_s):
            pass

        uploaded, _ = _upload(
            client, [str(a)], wait_until_shown=True, sleep=_sleep, share_timeout=1.0,
        )

        assert uploaded == [str(a)]
        assert client.files_info.await_count == int(1.0 / attachments.SHARE_POLL_INTERVAL)
        assert "not shown" in caplog.text

    def test_files_info_errors_do_not_raise(self, tmp_path):
        a = tmp_path / "a.png"
        a.write_bytes(b"PNG")
        client = _upload_client()
        client.files_info.side_effect = RuntimeError("missing_scope")

        async def _sleep(_s):
            pass

        uploaded, _ = _upload(client, [str(a)], wait_until_shown=True, sleep=_sleep)

        assert uploaded == [str(a)]
        client.files_info.assert_awaited_once()  # no point retrying a refusal

    def test_no_wait_by_default(self, tmp_path):
        a = tmp_path / "a.png"
        a.write_bytes(b"PNG")
        client = _upload_client()

        _upload(client, [str(a)])

        client.files_info.assert_not_awaited()

    def test_nothing_shared_nothing_to_wait_for(self, tmp_path):
        client = _upload_client()
        _upload(client, [str(tmp_path / "missing.png")], wait_until_shown=True)
        client.files_info.assert_not_awaited()
