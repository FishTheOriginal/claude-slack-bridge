"""docs/slack-guide.md is the bot's self-knowledge: it must exist where the prompt
points and cover every Slack-facing feature the code supports."""

from pathlib import Path

import pytest

from claude_handler import _SLACK_GUIDE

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
    "diffs / phone PNG": "phone version",
    "pick confirmation + undo": "to undo",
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
