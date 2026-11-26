"""docs/slack-guide.md is the bot's self-knowledge: it must exist where the prompt
points and cover every Slack-facing feature the code supports."""

from pathlib import Path

import pytest

from claude_handler import ClaudeHandler, _DIFF_PNG_TOOL, _PICKS_ALLOWED_NOTE, _SLACK_GUIDE

ROOT = Path(__file__).resolve().parent.parent
# One substring per feature; add a row when you add a feature (see CLAUDE.md).
KEYWORDS = {
    "mention rule": "@-mention",
    "model pick": "back to the default model",
    "effort pick": "back to the default effort",
    "one-off [level] tag": "[max]",
    "ultrathink": "ultrathink",
    "worktree tag": "worktree",
    "stop reaction": "🛑",
    "status line": "live status",
    "files both ways": "Attach",
    "files with the reply text": "same message as the reply",
    "diffs / phone PNG": "phone version",
    "pick confirmation + undo": "to undo",
    "slash commands": "@claude-bot /<command>",
    "re-auth from Slack": "@claude-bot reauth",
}


def test_guide_is_where_the_prompt_points():
    assert _SLACK_GUIDE == ROOT / "docs" / "slack-guide.md"
    assert _SLACK_GUIDE.is_absolute() and _SLACK_GUIDE.is_file()


@pytest.mark.parametrize("feature, needle", list(KEYWORDS.items()), ids=list(KEYWORDS))
def test_guide_covers(feature, needle):
    assert needle in _SLACK_GUIDE.read_text(encoding="utf-8"), f"slack-guide.md no longer covers: {feature}"


def test_readme_and_projects_doc_link_the_guide():
    assert "docs/slack-guide.md" in (ROOT / "README.md").read_text(encoding="utf-8")[:3000]   # near the top
    assert "slack-guide.md" in (ROOT / "docs" / "slack-to-claude-projects.md").read_text(encoding="utf-8")


def test_claude_md_carries_the_same_commit_rule():
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert "docs/slack-guide.md" in text and "same commit" in text


class TestLeanPrompt:
    def test_points_at_the_guide_without_inlining_it(self):
        p = ClaudeHandler._FLOW_B_SYSTEM_PROMPT
        assert str(_SLACK_GUIDE) in p and "answer from it" in p
        assert "Start a thread" not in p                      # guide text is not inlined

    def test_teaches_the_allowed_note_and_ask_vs_discuss(self):
        p = ClaudeHandler._FLOW_B_SYSTEM_PROMPT
        assert _PICKS_ALLOWED_NOTE in p
        assert "not discuss or ask about it" in p
        assert "do NOT start the task" in p
        assert "without the note, switch nothing (no marker) and say it needs an @-mention, then do the task" in p

    def test_keeps_the_hard_rules(self):
        p = ClaudeHandler._FLOW_B_SYSTEM_PROMPT
        assert "Never call mcp__claude-slack-bridge__ask_on_slack" in p
        assert "claude-slack-bridge server" in p and "Docker" not in p

    def test_is_lean(self):
        p = ClaudeHandler._FLOW_B_SYSTEM_PROMPT
        assert len(p.replace(str(_DIFF_PNG_TOOL), "").replace(str(_SLACK_GUIDE), "")) <= 2300
