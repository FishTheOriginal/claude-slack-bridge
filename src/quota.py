"""Anthropic plan-quota (5-hour / weekly) lookup for the live status line.

Hits the same ``/api/oauth/usage`` endpoint the ``/usage`` slash command uses —
a plain account-metadata GET, so it costs **no tokens**. The OAuth access token
is read fresh from the Claude CLI credentials file on each refresh; the CLI keeps
that token current because the bridge runs ``claude`` constantly, so we never
have to refresh it ourselves.

Everything fails open: any error (no creds, expired token, network, bad JSON)
returns the last good value or ``None``, and the caller simply omits the quota
segment from the status line. Result is cached for ``QUOTA_TTL`` seconds
(default 300; set 0 to disable the feature) so a run's many status repaints share
one account-wide request.

The endpoint rate-limits: hit it too often and it returns HTTP 429 with a
``Retry-After`` (~30 min). We honor that — a 429 suspends fetches until it passes
— and poll only every 5 min so we stay well under the limit. Without this the
cache would keep serving the last good value forever and the meter looks frozen.
"""
from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone

_ENDPOINT = "https://api.anthropic.com/api/oauth/usage"
_OAUTH_BETA = "oauth-2025-04-20"
_TTL = float(os.environ.get("QUOTA_TTL", "300"))  # seconds; ≤0 disables the feature
_HTTP_TIMEOUT = 4.0                                # network cap (runs in a worker thread)
_BACKOFF_FALLBACK = 1800.0                         # 429 with no/bad Retry-After → wait 30 min

_lock = asyncio.Lock()
# ``at``: monotonic time (loop.time()) of the last fetch attempt. ``data``: last
# successful payload (kept across a failed refresh). ``retry_at``: while set and in
# the future, we're in 429 backoff and skip fetching.
_cache: dict = {"at": None, "data": None, "retry_at": None}


def _creds_path() -> str:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    return os.path.join(base, ".credentials.json")


def _token() -> "str | None":
    try:
        with open(_creds_path()) as fh:
            return json.load(fh)["claudeAiOauth"]["accessToken"]
    except (OSError, KeyError, ValueError):
        return None


def _fetch() -> "tuple[dict | None, float | None]":
    """Blocking GET of the usage payload (run in a thread).

    Returns ``(data, backoff)``: ``(dict, None)`` on success; ``(None, seconds)``
    when the endpoint rate-limits (HTTP 429, ``seconds`` from ``Retry-After``);
    ``(None, None)`` on any other failure.
    """
    token = _token()
    if not token:
        return None, None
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
        return (data if isinstance(data, dict) else None), None
    except urllib.error.HTTPError as e:
        if e.code == 429:
            try:
                return None, float(e.headers.get("Retry-After"))
            except (TypeError, ValueError):
                return None, _BACKOFF_FALLBACK
        return None, None
    except Exception:  # noqa: BLE001 — best-effort; never break the status line
        return None, None


async def get(now: float) -> "dict | None":
    """Return the cached usage payload, refreshing when older than ``_TTL``.

    *now* is monotonic seconds (pass ``loop.time()``). The fetch runs in a worker
    thread so the event loop never blocks. On a failed refresh the previous good
    payload is kept; on a 429 we back off (skip fetches) until ``Retry-After``.
    """
    if _TTL <= 0:
        return None
    async with _lock:
        retry_at = _cache["retry_at"]
        if retry_at is not None and now < retry_at:   # in 429 backoff — serve cache
            return _cache["data"]
        at = _cache["at"]
        if at is not None and (now - at) < _TTL:
            return _cache["data"]
        data, backoff = await asyncio.to_thread(_fetch)
        if data is not None:
            _cache["data"] = data
            _cache["retry_at"] = None
        elif backoff is not None:
            _cache["retry_at"] = now + backoff
        _cache["at"] = now
        return _cache["data"]


def _until(resets_at: "str | None", now: datetime) -> str:
    """Compact time-until-reset for an ISO-8601 ``resets_at``: ``40m`` / ``3h`` /
    ``4d``. ``""`` when missing/unparseable (fail open), ``now`` if already past."""
    if not resets_at:
        return ""
    try:
        t = datetime.fromisoformat(resets_at)
    except (ValueError, TypeError):
        return ""
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    secs = (t - now).total_seconds()
    if secs <= 0:
        return "now"
    if secs < 3600:
        return f"{int(secs // 60)}m"
    if secs < 86400:
        return f"{int(secs // 3600)}h"
    return f"{int(secs // 86400)}d"


def format_status(data: "dict | None", icon, now: "datetime | None" = None) -> "str | None":
    """Build the plan-quota status segment, e.g. ``🟢 5h 17% ⟳1h · 🟠 wk 52% ⟳4d · 🔴 Fable 70%``.

    Uses the API's ``limits`` list (forward-compatible): the 5-hour session bucket,
    the weekly all-models bucket, then any *active* model-scoped bucket (a model
    with its own special quota, e.g. Fable). ``icon`` maps a percent (int) → glyph;
    ``⟳`` marks the compact time until that window resets (5h + weekly only — the
    scoped bucket shares the weekly reset). Returns ``None`` when nothing usable.
    """
    if not isinstance(data, dict):
        return None
    limits = data.get("limits")
    if not isinstance(limits, list):
        return None
    if now is None:
        now = datetime.now(timezone.utc)
    session: "str | None" = None
    weekly: "str | None" = None
    scoped: list[str] = []
    for lim in limits:
        if not isinstance(lim, dict):
            continue
        kind = lim.get("kind")
        p = round(lim.get("percent") or 0)
        if kind == "session":
            r = _until(lim.get("resets_at"), now)
            session = f"{icon(p)} 5h {p}%" + (f" ⟳{r}" if r else "")
        elif kind == "weekly_all":
            r = _until(lim.get("resets_at"), now)
            weekly = f"{icon(p)} wk {p}%" + (f" ⟳{r}" if r else "")
        elif kind == "weekly_scoped" and lim.get("is_active"):
            name = (((lim.get("scope") or {}).get("model") or {}).get("display_name")) or "scoped"
            scoped.append(f"{icon(p)} {name} {p}%")
    segs = [s for s in (session, weekly) if s] + scoped
    return " · ".join(segs) or None


def demo() -> None:
    """Self-check: format_status parses a real payload and fails open. Run: ``python quota.py``."""
    now = datetime(2026, 8, 19, 22, 50, tzinfo=timezone.utc)
    sample = {"limits": [
        {"kind": "session", "percent": 17, "is_active": False,
         "resets_at": "2026-08-20T00:10:00+00:00"},           # +1h20m -> 1h
        {"kind": "weekly_all", "percent": 52, "is_active": False,
         "resets_at": "2026-08-24T14:00:00+00:00"},           # +4d15h -> 4d
        {"kind": "weekly_scoped", "percent": 70, "is_active": True,
         "scope": {"model": {"id": None, "display_name": "Fable"}}},
    ]}
    out = format_status(sample, lambda p: f"[{p}]", now=now)
    assert out == "[17] 5h 17% ⟳1h · [52] wk 52% ⟳4d · [70] Fable 70%", out
    assert _until("2026-08-19T23:20:00+00:00", now) == "30m"   # +30m
    assert _until(None, now) == "" and _until("garbage", now) == ""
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
