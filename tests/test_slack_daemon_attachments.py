"""Outbound attachment delivery: the reply text and its @@attach files as one message."""

import asyncio
import types
from unittest.mock import AsyncMock, patch

import pytest
from slack_sdk.errors import SlackApiError

from slack_daemon import SlackDaemon, _meta_context_block, _reply_footer_blocks
from slack_markdown import build_markdown_payloads


class _Session:
    """Stands in for aiohttp.ClientSession while file bytes are sent."""

    def post(self, _url, data):
        return self

    status = 200

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _slack(post_errors=()):
    """A fake Slack client: message N gets ts ``N``, file N gets id ``FN``."""
    client = AsyncMock()
    stamps = iter(range(1, 1000))
    errors = list(post_errors)

    async def _post(**_kw):
        if errors:
            raise errors.pop(0)
        return {"ts": str(next(stamps))}

    async def _ticket(filename, length):
        n = next(ids)
        return {"upload_url": f"u{n}", "file_id": f"F{n}"}

    ids = iter(range(1, 1000))
    client.chat_postMessage.side_effect = _post
    client.files_getUploadURLExternal.side_effect = _ticket
    return client


def _run_deliver(response, *, client=None, footer_blocks=None):
    """Run the REAL _deliver_response and upload_files against a fake client.

    SlackDaemon.__init__ builds an AsyncSocketModeHandler that creates an
    aiohttp.ClientSession, which requires a running event loop — so the daemon
    MUST be constructed inside asyncio.run, not at module/helper top level.
    """
    client = client or _slack()

    async def _main():
        d = SlackDaemon(bot_token="xoxb-test", app_token="xapp-test")
        d._app = types.SimpleNamespace(client=client)  # stub the bolt app's client
        with patch("attachments.aiohttp.ClientSession", _Session):
            await d._deliver_response("C1", "T-1", response, footer_blocks=footer_blocks)

    asyncio.run(_main())
    return client


def _posts(client) -> list[dict]:
    return [c.kwargs for c in client.chat_postMessage.await_args_list]


def _shared(client) -> list[dict]:
    return [c.kwargs["data"] for c in client.api_call.await_args_list]


def _footer():
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": "*Changed files*"}},
        _meta_context_block("3 tools · 1m02s"),
    ]


@pytest.fixture
def chart(tmp_path):
    path = tmp_path / "chart.png"
    path.write_bytes(b"PNG")
    return path


class TestDeliverResponse:
    def test_text_footer_and_files_are_one_message(self, chart):
        footer = _footer()

        client = _run_deliver(f"Here.\n@@attach {chart}\nDone.", footer_blocks=footer)

        (post,) = _posts(client)
        assert post["blocks"] == [{"type": "markdown", "text": "Here.\nDone."}, *footer]
        assert post["thread_ts"] == "T-1"
        update = client.chat_update.await_args.kwargs
        assert (update["ts"], update["file_ids"]) == ("1", ["F1"])
        assert update["blocks"] == post["blocks"]  # the edit keeps what was posted
        assert "channel_id" not in _shared(client)[0]

    def test_summary_only_message_carries_the_files(self, chart):
        footer = _footer()

        client = _run_deliver(f"@@attach {chart}", footer_blocks=footer)

        (post,) = _posts(client)
        assert post["blocks"] == footer
        assert "3 tools · 1m02s" in post["text"]  # notification / fallback text
        assert client.chat_update.await_args.kwargs["file_ids"] == ["F1"]

    def test_files_alone_are_shared_without_a_message(self, chart):
        client = _run_deliver(f"@@attach {chart}")

        assert _posts(client) == []
        client.chat_update.assert_not_awaited()
        assert _shared(client)[0]["thread_ts"] == "T-1"

    def test_long_reply_files_go_on_the_last_piece(self, chart):
        text = "\n\n".join(f"paragraph {i} " + "x" * 400 for i in range(250))
        pieces = build_markdown_payloads(text)
        assert len(pieces) > 1

        client = _run_deliver(f"{text}\n@@attach {chart}")

        assert [p["blocks"] for p in _posts(client)] == [p["blocks"] for p in pieces]
        assert client.chat_update.await_args.kwargs["ts"] == str(len(pieces))

    def test_rejected_markdown_block_attaches_to_the_plain_text(self, chart):
        refusal = SlackApiError("no", {"error": "invalid_blocks"})

        client = _run_deliver(
            f"Here.\n@@attach {chart}", client=_slack([refusal]), footer_blocks=_footer(),
        )

        update = client.chat_update.await_args.kwargs
        assert update["text"] == "Here.\n*Changed files*\n3 tools · 1m02s"
        assert "blocks" not in update and "mrkdwn" not in update
        assert update["file_ids"] == ["F1"]

    def test_rejected_blocks_keep_the_whole_piece_and_the_summary(self, chart):
        refusal = SlackApiError("no", {"error": "invalid_blocks"})
        text = "\n\n".join(f"paragraph {i} " + "x" * 400 for i in range(40))
        (piece,) = build_markdown_payloads(text)
        assert len(piece["blocks"]) > 1

        client = _run_deliver(
            f"{text}\n@@attach {chart}", client=_slack([refusal]), footer_blocks=_footer(),
        )

        sent = _posts(client)[-1]["text"]
        assert "paragraph 0 " in sent and "paragraph 39 " in sent
        assert "3 tools · 1m02s" in sent

    def test_rejected_summary_only_message_posts_it_as_text(self, chart):
        refusal = SlackApiError("no", {"error": "invalid_blocks"})

        client = _run_deliver(
            f"@@attach {chart}", client=_slack([refusal]), footer_blocks=_footer(),
        )

        assert _posts(client)[-1]["text"] == "*Changed files*\n3 tools · 1m02s"
        assert client.chat_update.await_args.kwargs["file_ids"] == ["F1"]

    def test_failed_summary_post_is_not_raised_and_files_still_go_out(self, chart):
        client = _run_deliver(
            f"@@attach {chart}", client=_slack([RuntimeError("boom")]),
            footer_blocks=_footer(),
        )

        assert _shared(client)[0]["thread_ts"] == "T-1"

    def test_missing_file_still_posts_the_reply(self, tmp_path):
        client = _run_deliver(f"before\n@@attach {tmp_path / 'nope.png'}\nafter")

        (post,) = _posts(client)
        assert post["blocks"][0]["text"] == "before\nafter"
        client.chat_update.assert_not_awaited()

    def test_no_markers_posts_full_text(self):
        client = _run_deliver("just a normal reply")

        (post,) = _posts(client)
        assert post["blocks"][0]["text"] == "just a normal reply"
        client.files_getUploadURLExternal.assert_not_awaited()


def _post_with_capture(footer_blocks):
    """Run the REAL _post_response with a capturing client; return posted kwargs."""
    async def _main():
        posts: list[dict] = []

        class _C:
            async def chat_postMessage(self, **kw):
                posts.append(kw)
                return {"ts": "1"}

        d = SlackDaemon(bot_token="xoxb-test", app_token="xapp-test")
        d._app = types.SimpleNamespace(client=_C())  # stub the bolt app's client
        await d._post_response("C1", "T1", "hello world", footer_blocks=footer_blocks)
        return posts

    return asyncio.run(_main())


class _FakeProg:
    def __init__(self, meta="", files=""):
        self.meta = meta
        self.files = files


class _FakeReporter:
    def __init__(self, progress):
        self.last_progress = progress


class TestReplyFooter:
    def test_footer_blocks_appended_under_last_message(self):
        footer = [
            {"type": "section", "text": {"type": "mrkdwn", "text": "📝 *2 files changed*"}},
            _meta_context_block("3 tools · 1m02s"),
        ]
        blocks = _post_with_capture(footer)[-1]["blocks"]
        assert blocks[-2]["type"] == "section" and "2 files changed" in blocks[-2]["text"]["text"]
        assert blocks[-1]["type"] == "context"
        assert blocks[-1]["elements"][0]["text"] == "3 tools · 1m02s"

    def test_no_footer_means_only_markdown_blocks(self):
        blocks = _post_with_capture([])[-1]["blocks"]
        assert all(b["type"] == "markdown" for b in blocks)

    def test_meta_context_block_helper(self):
        assert _meta_context_block("") is None
        blk = _meta_context_block("a · b")
        assert blk["type"] == "context" and blk["elements"][0]["text"] == "a · b"

    def test_footer_from_reporter_has_files_then_meta_with_subagents_and_skills(self):
        r = _FakeReporter(_FakeProg(
            meta="3 tools · 🤖 1 subagent · 🧩 brainstorming",
            files="📝 *1 file changed*\n• `x.py`",
        ))
        blocks = _reply_footer_blocks(r)
        assert blocks[0]["type"] == "section" and "1 file changed" in blocks[0]["text"]["text"]
        meta_text = blocks[1]["elements"][0]["text"]
        assert "subagent" in meta_text and "brainstorming" in meta_text  # counts + skills

    def test_long_changed_files_list_fits_a_section(self):
        # Slack refuses a section over 3000 characters, and with it the reply.
        files = "\n".join(f"• `some_rather_long_module_name_{i}.py`  +1/−1" for i in range(99))

        (block,) = _reply_footer_blocks(_FakeReporter(_FakeProg(files=files)))

        shown = block["text"]["text"]
        assert len(shown) <= 3000
        assert shown.endswith("\n…")
        assert files.startswith(shown[:-2])  # cut at a line end

    def test_footer_empty_without_progress(self):
        assert _reply_footer_blocks(None) == []
        assert _reply_footer_blocks(_FakeReporter(None)) == []
