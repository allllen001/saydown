"""守護程式：睡眠醒來不能把正常的 Saydown 當成卡住。"""

import saydown_guard as g


def test_hung_only_after_startup_grace():
    assert not g.is_hung(now=100, started=0, woke=None, age=10_000)
    assert g.is_hung(now=g.STARTUP_GRACE + 100, started=0, woke=None, age=g.STALE_SECONDS + 1)


def test_fresh_heartbeat_is_not_hung():
    assert not g.is_hung(now=10_000, started=0, woke=None, age=5)


def test_just_woke_from_sleep_is_not_hung():
    now = 10_000
    assert not g.is_hung(now=now, started=0, woke=now - 10, age=3_600)
    assert g.is_hung(now=now, started=0, woke=now - g.STALE_SECONDS - 1, age=3_600)
