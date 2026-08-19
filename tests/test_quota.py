"""Unit tests for src/quota.py — plan-quota formatting + the 60s fetch cache."""

import asyncio

import quota


def _icon(p):
    return f"[{p}]"


def test_format_session_weekly_and_active_scoped():
    data = {"limits": [
        {"kind": "session", "percent": 17, "is_active": False},
        {"kind": "weekly_all", "percent": 52, "is_active": False},
        {"kind": "weekly_scoped", "percent": 70, "is_active": True,
         "scope": {"model": {"id": None, "display_name": "Fable"}}},
    ]}
    assert quota.format_status(data, _icon) == "[17] 5h 17% · [52] wk 52% · [70] Fable 70%"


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


def test_get_caches_within_ttl(monkeypatch):
    calls = {"n": 0}

    def fake_fetch():
        calls["n"] += 1
        return {"limits": [{"kind": "weekly_all", "percent": calls["n"]}]}

    monkeypatch.setattr(quota, "_fetch", fake_fetch)
    monkeypatch.setattr(quota, "_TTL", 60.0)
    monkeypatch.setattr(quota, "_cache", {"at": None, "data": None})

    async def run():
        a = await quota.get(1000.0)          # miss → fetch #1
        b = await quota.get(1030.0)          # within TTL → cached, no fetch
        c = await quota.get(1070.0)          # 70s later → miss → fetch #2
        return a, b, c

    a, b, c = asyncio.run(run())
    assert calls["n"] == 2
    assert a is b                            # same cached object within TTL
    assert c["limits"][0]["percent"] == 2    # refreshed value


def test_get_disabled_when_ttl_zero(monkeypatch):
    monkeypatch.setattr(quota, "_TTL", 0.0)
    monkeypatch.setattr(quota, "_fetch", lambda: {"limits": []})
    assert asyncio.run(quota.get(1.0)) is None
