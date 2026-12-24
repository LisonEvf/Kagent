"""统一 gateway 的命名会话池：同 name 复用、release 后重建（2026-12-24）。"""

from __future__ import annotations

from kagent.data import gateway as gw


class _FakePool:
    def __init__(self, size=None):
        self.size = size
        self._closed = False
        self.closed = 0

    def close(self):
        self._closed = True
        self.closed += 1


def test_get_pool_reuses_by_name_and_release_recreates(monkeypatch):
    gw.reset_pools_for_tests()
    calls = []

    def fake_make(size=None):
        calls.append(size)
        return _FakePool(size)

    monkeypatch.setattr(gw, "make_session_pool", fake_make)
    p1 = gw.get_pool("iv-scan", size=8)
    p2 = gw.get_pool("iv-scan", size=8)
    assert p1 is p2
    p3 = gw.get_pool("iv-backfill", size=1)
    assert p3 is not p1 and calls == [8, 1]
    gw.release_pool("iv-scan")
    assert p1.closed == 1
    p4 = gw.get_pool("iv-scan", size=8)
    assert p4 is not p1 and calls == [8, 1, 8]
    gw.reset_pools_for_tests()
    assert p4.closed == 1

