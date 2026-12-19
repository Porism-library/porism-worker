import time

import pytest

from theon.pacer import Pacer, Reading, budget, flat, parse_curve, readings_from_event


def test_curve_and_budget():
    c = parse_curve("0:10,50:40,100:60")
    assert budget(c, 0) == 10 and budget(c, 25) == 25 and budget(c, 75) == 50 and budget(c, 100) == 60
    assert parse_curve("60:40") == [(0.0, 40.0), (60.0, 40.0), (100.0, 40.0)]
    with pytest.raises(ValueError):
        parse_curve("50")


def pacer(tmp_path, readings, curve=None):
    p = Pacer(tmp_path, curve or flat(50), margin=5, claude="/nonexistent/claude")
    p.record(readings)
    return p


def test_under_cap_starts(tmp_path):
    now = time.time()
    p = pacer(tmp_path, [Reading("five_hour", 20, now + 3600, now), Reading("seven_day", 30, now + 86400, now)])
    assert p.check(now).ok


def test_over_cap_waits_for_reset(tmp_path):
    now = time.time()
    p = pacer(tmp_path, [Reading("five_hour", 48, now + 3600, now), Reading("seven_day", 10, now + 86400, now)])
    v = p.check(now)
    assert not v.ok and 3600 <= v.wait_s <= 3700


def test_curve_frees_later_in_window(tmp_path):
    now = time.time()
    # Weekly window half gone; curve allows 40 at 50%, 60 at 100%: 45% used + 5 margin frees at 75%.
    p = pacer(tmp_path, [Reading("seven_day", 45, now + 3.5 * 86400, now)], parse_curve("0:10,50:40,100:60"))
    v = p.check(now)
    assert not v.ok
    assert abs(v.wait_s - 0.25 * 7 * 86400) < 0.01 * 7 * 86400


def test_unreadable_counts_as_full(tmp_path):
    p = Pacer(tmp_path, flat(50), claude="/nonexistent/claude")
    assert not p.check().ok


def test_reset_window_is_free(tmp_path):
    now = time.time()
    p = pacer(tmp_path, [Reading("five_hour", 99, now - 10, now - 4000)])
    assert p.check(now).ok


def test_event_shapes():
    ev = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "resets_at": 1900000000,
                                                          "rate_limit_type": "five_hour", "utilization": 0.42}}
    (r,) = readings_from_event(ev, 1.0)
    assert (r.window, round(r.used), r.resets_at) == ("five_hour", 42, 1900000000)
    rep = {"type": "assistant", "message": {"usage_report": {"rate_limits": {"limits": [
        {"kind": "session", "group": "session", "percent": 12, "resets_at": "2030-01-01T00:00:00Z"},
        {"kind": "weekly_all", "group": "weekly", "percent": 30, "resets_at": "2030-01-05T00:00:00Z"},
        {"kind": "weekly_scoped", "group": "weekly", "percent": 80, "resets_at": "2030-01-05T00:00:00Z"}]}}}}
    got = {r.window: r.used for r in readings_from_event(rep, 1.0)}
    assert got == {"five_hour": 12, "seven_day": 30}


def test_event_as_claude_code_writes_it():
    """A rate_limit_event copied from a real headless run (Claude Code 2.1.332)."""
    ev = {"type": "rate_limit_event", "rate_limit_info": {
        "status": "allowed", "resetsAt": 1797640800, "rateLimitType": "five_hour",
        "overageStatus": "rejected", "isUsingOverage": False,
        "unifiedWindows": {"five_hour": {"utilization": 0.39, "resetsAt": 1797640800, "status": "allowed"},
                           "seven_day": {"utilization": 0.17, "resetsAt": 1797764400, "status": "allowed"}}}}
    got = {r.window: (round(r.used), r.resets_at) for r in readings_from_event(ev, 1.0)}
    assert got == {"five_hour": (39, 1797640800), "seven_day": (17, 1797764400)}
