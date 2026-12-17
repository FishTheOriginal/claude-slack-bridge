"""Outbound attachment delivery: the reply text and its @@attach files as one message."""

import asyncio
import types
from unittest.mock import AsyncMock, patch

from slack_daemon import SlackDaemon, _meta_context_block, _reply_footer_blocks
from slack_markdown import build_markdown_payloads


def _run_deliver(
    response, *, upload_return=([], False), footer_blocks=None, order=None, post_error=None,
):
    """Run the REAL _deliver_response with a capturing client and a stubbed
    upload_files. Returns (upload_files mock, chat_postMessage kwargs list).

    SlackDaemon.__init__ builds an AsyncSocketModeHandler that creates an
    aiohttp.ClientSession, which requires a running event loop — so the daemon
    MUST be constructed inside asyncio.run, not at module/helper top level.
    """
    async def _main():
        posts: list[dict] = []

        log = order if order is not None else []

        class _C:
            async def chat_postMessage(self, **kw):
                log.append("post")
                if post_error is not None:
                    raise post_error
                posts.append(kw)
                return {"ts": "1"}

        async def _upload(*_a, **_kw):
            log.append("upload")
            return upload_return

        with patch(
            "slack_daemon.attachments.upload_files",
            new=AsyncMock(side_effect=_upload),
        ) as up:
            d = SlackDaemon(bot_token="xoxb-test", app_token="xapp-test")
            d._app = types.SimpleNamespace(client=_C())  # stub the bolt app's client
            await d._deliver_response("C1", "T-1", response, footer_blocks=footer_blocks)
            return up, posts

    return asyncio.run(_main())


class TestDeliverResponse:
    def test_text_rides_on_the_file_upload(self, tmp_path):
        chart = tmp_path / "chart.png"
        chart.write_bytes(b"PNG")
        reply = f"Here is the chart.\n@@attach {chart}\nDone."

        up, posts = _run_deliver(reply, upload_return=([str(chart)], True))

        up.assert_awaited_once()
        kwargs = up.await_args.kwargs
        assert kwargs["paths"] == [str(chart)]
        assert kwargs["channel"] == "C1"
        assert kwargs["thread_ts"] == "T-1"
        assert kwargs["blocks"] == build_markdown_payloads("Here is the chart.\nDone.")[0]["blocks"]
        assert posts == []  # the text went out with the file, not on its own

    def test_text_posted_on_its_own_when_upload_did_not_carry_it(self, tmp_path):
        missing = tmp_path / "nope.png"  # never created
        reply = f"text before\n@@attach {missing}\ntext after"

        up, posts = _run_deliver(reply, upload_return=([], False))

        assert up.await_args.kwargs["paths"] == [str(missing)]
        assert len(posts) == 1
        assert posts[0]["blocks"][0]["text"] == "text before\ntext after"
        assert "@@attach" not in posts[0]["text"]

    def test_long_reply_files_ride_on_the_last_piece(self, tmp_path):
        chart = tmp_path / "chart.png"
        chart.write_bytes(b"PNG")
        text = "\n\n".join(f"paragraph {i} " + "x" * 400 for i in range(250))
        pieces = build_markdown_payloads(text)
        assert len(pieces) > 1

        up, posts = _run_deliver(f"{text}\n@@attach {chart}", upload_return=([str(chart)], True))

        assert [p["blocks"] for p in posts] == [p["blocks"] for p in pieces[:-1]]
        assert up.await_args.kwargs["blocks"] == pieces[-1]["blocks"]

    def test_no_markers_posts_full_text_no_upload(self):
        up, posts = _run_deliver("just a normal reply")

        up.assert_not_awaited()
        assert len(posts) == 1
        assert posts[0]["blocks"][0]["text"] == "just a normal reply"

    def test_reply_only_marker_uploads_without_text(self, tmp_path):
        chart = tmp_path / "only.png"
        chart.write_bytes(b"X")

        up, posts = _run_deliver(f"@@attach {chart}", upload_return=([str(chart)], False))

        up.assert_awaited_once()
        assert up.await_args.kwargs["blocks"] is None
        assert posts == []  # no text remained, so no chat_postMessage

    # Slack keeps blocks other than rich text on a file message but does not
    # draw them, so the footer (changed files + grey meta line) never rides on
    # the files: it follows them as its own message.
    def test_footer_follows_the_file_message_on_its_own(self, tmp_path):
        chart = tmp_path / "chart.png"
        chart.write_bytes(b"PNG")
        footer = [
            {"type": "section", "text": {"type": "mrkdwn", "text": "*Changed files*"}},
            _meta_context_block("3 tools · 1m02s"),
        ]
        order: list[str] = []

        up, posts = _run_deliver(
            f"Here.\n@@attach {chart}", upload_return=([str(chart)], True),
            footer_blocks=footer, order=order,
        )

        assert up.await_args.kwargs["blocks"] == [{"type": "markdown", "text": "Here."}]
        assert len(posts) == 1
        assert posts[0]["blocks"] == footer
        assert posts[0]["thread_ts"] == "T-1"
        assert "3 tools · 1m02s" in posts[0]["text"]  # notification / fallback text
        assert order == ["upload", "post"]  # files message first, footer under it
        # ...and only once Slack shows the files: it posts them after the upload
        # call returns, so a footer sent at once would land above them.
        assert up.await_args.kwargs["wait_until_shown"] is True

    def test_files_only_reply_footer_follows_the_files(self, tmp_path):
        chart = tmp_path / "only.png"
        chart.write_bytes(b"X")
        footer = [_meta_context_block("3 tools · 1m02s")]

        up, posts = _run_deliver(
            f"@@attach {chart}", upload_return=([str(chart)], False), footer_blocks=footer,
        )

        assert up.await_args.kwargs["blocks"] is None
        assert len(posts) == 1
        assert posts[0]["blocks"] == footer
        assert up.await_args.kwargs["wait_until_shown"] is True

    def test_text_refused_on_the_files_posts_text_with_footer(self, tmp_path):
        chart = tmp_path / "chart.png"
        chart.write_bytes(b"PNG")
        footer = [_meta_context_block("3 tools · 1m02s")]

        up, posts = _run_deliver(
            f"Here.\n@@attach {chart}", upload_return=([str(chart)], False),
            footer_blocks=footer,
        )

        assert len(posts) == 1  # the text and its footer as one message
        assert up.await_args.kwargs["wait_until_shown"] is True  # text goes under the files
        assert posts[0]["blocks"] == [{"type": "markdown", "text": "Here."}, footer[0]]

    def test_footer_post_failure_is_not_raised(self, tmp_path):
        chart = tmp_path / "chart.png"
        chart.write_bytes(b"PNG")
        footer = [_meta_context_block("3 tools · 1m02s")]

        # The reply and files are already out; a failed footer must not error the run.
        up, posts = _run_deliver(
            f"Here.\n@@attach {chart}", upload_return=([str(chart)], True),
            footer_blocks=footer, post_error=RuntimeError("boom"),
        )

        up.assert_awaited_once()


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

    def test_footer_empty_without_progress(self):
        assert _reply_footer_blocks(None) == []
        assert _reply_footer_blocks(_FakeReporter(None)) == []
