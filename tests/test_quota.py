"""Unit tests for src/quota.py — plan-quota formatting + the 60s fetch cache."""

import asyncio
from datetime import datetime, timezone

import quota

_NOW = datetime(2026, 8, 19, 22, 50, tzinfo=timezone.utc)


def _icon(p):
    return f"[{p}]"


def test_format_session_weekly_and_active_scoped():
    data = {"limits": [
        {"kind": "session", "percent": 17, "is_active": False,
         "resets_at": "2026-08-20T00:10:00+00:00"},
        {"kind": "weekly_all", "percent": 52, "is_active": False,
         "resets_at": "2026-08-24T14:00:00+00:00"},
        {"kind": "weekly_scoped", "percent": 70, "is_active": True,
         "scope": {"model": {"id": None, "display_name": "Fable"}}},
    ]}
    assert quota.format_status(data, _icon, now=_NOW) == \
        "[17] 5h 17% ⟳1h · [52] wk 52% ⟳4d · [70] Fable 70%"


def test_until_units_and_fail_open():
    assert quota._until("2026-08-19T23:20:00+00:00", _NOW) == "30m"
    assert quota._until("2026-08-20T01:50:00+00:00", _NOW) == "3h"
    assert quota._until("2026-08-23T22:50:00+00:00", _NOW) == "4d"
    assert quota._until("2026-08-19T22:00:00+00:00", _NOW) == "now"   # already past
    assert quota._until(None, _NOW) == "" and quota._until("nope", _NOW) == ""


def test_inactive_scoped_dropped_and_name_fallback():
    # inactive scoped bucket is omitted
    assert quota.format_status(
        {"limits": [{"kind": "weekly_all", "percent": 3},
                    {"kind": "weekly_scoped", "percent": 9, "is_active": False}]},
        _icon) == "[3] wk 3%"
    # active scoped with no model name falls back to "scoped"
    assert quota.format_status(
        {"limits": [{"kind": "weekly_scoped", "percent": 9, "is_active": True, "scope": {}}]},
        _icon) == "[9] scoped 9%"


def test_fail_open_returns_none():
    for bad in (None, {}, {"limits": None}, {"limits": []}, {"limits": [42]}, "nope"):
        assert quota.format_status(bad, _icon) is None


def _fresh_cache(monkeypatch, ttl=60.0):
    monkeypatch.setattr(quota, "_TTL", ttl)
    monkeypatch.setattr(quota, "_cache", {"at": None, "data": None, "retry_at": None})


def test_get_caches_within_ttl(monkeypatch):
    calls = {"n": 0}

    def fake_fetch():
        calls["n"] += 1
        return {"limits": [{"kind": "weekly_all", "percent": calls["n"]}]}, None

    monkeypatch.setattr(quota, "_fetch", fake_fetch)
    _fresh_cache(monkeypatch)

    async def run():
        a = await quota.get(1000.0)          # miss → fetch #1
        b = await quota.get(1030.0)          # within TTL → cached, no fetch
        c = await quota.get(1070.0)          # 70s later → miss → fetch #2
        return a, b, c

    a, b, c = asyncio.run(run())
    assert calls["n"] == 2
    assert a is b                            # same cached object within TTL
    assert c["limits"][0]["percent"] == 2    # refreshed value


def test_429_backoff_serves_stale_and_suppresses_fetches(monkeypatch):
    calls = {"n": 0}

    def fake_fetch():
        calls["n"] += 1
        if calls["n"] == 1:
            return {"limits": [{"kind": "weekly_all", "percent": 42}]}, None  # good
        return None, 1800.0                                                   # 429, retry 30m

    monkeypatch.setattr(quota, "_fetch", fake_fetch)
    _fresh_cache(monkeypatch)

    async def run():
        good = await quota.get(0.0)          # fetch #1 → cache 42%
        after429 = await quota.get(100.0)    # TTL expired → fetch #2 → 429, backoff to 1900
        blocked = await quota.get(500.0)     # within backoff → NO fetch, serves stale
        resumed = await quota.get(2000.0)    # past retry_at → fetch #3
        return good, after429, blocked, resumed

    good, after429, blocked, resumed = asyncio.run(run())
    assert calls["n"] == 3                                    # the 500.0 call did NOT fetch
    assert good["limits"][0]["percent"] == 42
    assert after429 is good and blocked is good              # stale value kept through 429


def test_get_disabled_when_ttl_zero(monkeypatch):
    monkeypatch.setattr(quota, "_TTL", 0.0)
    monkeypatch.setattr(quota, "_fetch", lambda: ({"limits": []}, None))
    assert asyncio.run(quota.get(1.0)) is None
