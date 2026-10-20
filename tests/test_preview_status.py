"""tools/preview_status.py renders the effort segment of the live status line."""

import subprocess
import sys
from pathlib import Path


def test_preview_status_shows_effort_segments():
    tool = Path(__file__).resolve().parent.parent / "tools" / "preview_status.py"
    out = subprocess.run([sys.executable, str(tool)], capture_output=True, text=True,
                         check=True, timeout=60).stdout
    assert "· effort high" in out
    assert "opus-4-8 · effort high · " in out and "5h 3%" in out   # model · effort · quota
    assert "=== LIVE (one-off [max] message) ===" in out
    assert "· effort max (this message)" in out
    final = out.split("=== FINAL SUMMARY (done) ===", 1)[1]
    assert "· effort high" in final            # the done panel renders, effort included
