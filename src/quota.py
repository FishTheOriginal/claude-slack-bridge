"""Anthropic plan-quota (5-hour / weekly) lookup for the live status line.

Hits the same ``/api/oauth/usage`` endpoint the ``/usage`` slash command uses —
a plain account-metadata GET, so it costs **no tokens**. The OAuth access token
is read fresh from the Claude CLI credentials file on each refresh; the CLI keeps
that token current because the bridge runs ``claude`` constantly, so we never
have to refresh it ourselves.

Everything fails open: any error (no creds, expired token, network, bad JSON)
returns the last good value or ``None``, and the caller simply omits the quota
segment from the status line. Result is cached for ``QUOTA_TTL`` seconds
(default 60; set 0 to disable the feature) so a run's many status repaints share
one account-wide request per minute.
"""
from __future__ import annotations

import asyncio
import json
import os
import urllib.request

_ENDPOINT = "https://api.anthropic.com/api/oauth/usage"
_OAUTH_BETA = "oauth-2025-04-20"
_TTL = float(os.environ.get("QUOTA_TTL", "60"))   # seconds; ≤0 disables the feature
_HTTP_TIMEOUT = 4.0                                # network cap (runs in a worker thread)

_lock = asyncio.Lock()
# ``at`` is the monotonic time (loop.time()) of the last fetch attempt; ``data``
# is the last successful payload (kept across a failed refresh).
_cache: dict = {"at": None, "data": None}


def _creds_path() -> str:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    return os.path.join(base, ".credentials.json")


def _token() -> "str | None":
    try:
        with open(_creds_path()) as fh:
            return json.load(fh)["claudeAiOauth"]["accessToken"]
    except (OSError, KeyError, ValueError):
        return None


def _fetch() -> "dict | None":
    """Blocking GET of the usage payload (run in a thread). ``None`` on any failure."""
    token = _token()
    if not token:
        return None
    req = urllib.request.Request(
        _ENDPOINT,
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": _OAUTH_BETA,
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            data = json.load(resp)
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001 — best-effort; never break the status line
        return None


async def get(now: float) -> "dict | None":
    """Return the cached usage payload, refreshing when older than ``_TTL``.

    *now* is monotonic seconds (pass ``loop.time()``). The fetch runs in a worker
    thread so the event loop never blocks; on a failed refresh the previous good
    payload is kept, and the clock is stamped either way to throttle retries.
    """
    if _TTL <= 0:
        return None
    async with _lock:
        at = _cache["at"]
        if at is not None and (now - at) < _TTL:
            return _cache["data"]
        data = await asyncio.to_thread(_fetch)
        if data is not None:
            _cache["data"] = data
        _cache["at"] = now
        return _cache["data"]


def format_status(data: "dict | None", icon) -> "str | None":
    """Build the plan-quota status segment, e.g. ``🟢 5h 17% · 🟠 wk 52% · Fable 70%``.

    Uses the API's ``limits`` list (forward-compatible): the 5-hour session bucket,
    the weekly all-models bucket, then any *active* model-scoped bucket (a model
    with its own special quota, e.g. Fable). ``icon`` maps a percent (int) → glyph.
    Returns ``None`` when nothing usable is present.
    """
    if not isinstance(data, dict):
        return None
    limits = data.get("limits")
    if not isinstance(limits, list):
        return None
    session: "str | None" = None
    weekly: "str | None" = None
    scoped: list[str] = []
    for lim in limits:
        if not isinstance(lim, dict):
            continue
        kind = lim.get("kind")
        p = round(lim.get("percent") or 0)
        if kind == "session":
            session = f"{icon(p)} 5h {p}%"
        elif kind == "weekly_all":
            weekly = f"{icon(p)} wk {p}%"
        elif kind == "weekly_scoped" and lim.get("is_active"):
            name = (((lim.get("scope") or {}).get("model") or {}).get("display_name")) or "scoped"
            scoped.append(f"{icon(p)} {name} {p}%")
    segs = [s for s in (session, weekly) if s] + scoped
    return " · ".join(segs) or None


def demo() -> None:
    """Self-check: format_status parses a real payload and fails open. Run: ``python quota.py``."""
    sample = {"limits": [
        {"kind": "session", "percent": 17, "is_active": False},
        {"kind": "weekly_all", "percent": 52, "is_active": False},
        {"kind": "weekly_scoped", "percent": 70, "is_active": True,
         "scope": {"model": {"id": None, "display_name": "Fable"}}},
    ]}
    out = format_status(sample, lambda p: f"[{p}]")
    assert out == "[17] 5h 17% · [52] wk 52% · [70] Fable 70%", out
    # inactive scoped is dropped; unknown model name falls back to "scoped"
    assert format_status({"limits": [{"kind": "weekly_all", "percent": 3}]}, lambda p: "•") == "• wk 3%"
    assert format_status({"limits": [
        {"kind": "weekly_scoped", "percent": 9, "is_active": True, "scope": {}}]}, lambda p: "•") == "• scoped 9%"
    # fail-open: bad / empty inputs → None
    for bad in (None, {}, {"limits": None}, {"limits": []}, {"limits": [42]}):
        assert format_status(bad, lambda p: "•") is None, bad
    print("ok")


if __name__ == "__main__":
    demo()
