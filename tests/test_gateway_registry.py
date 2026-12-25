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

    def fake_make(size=None, **_kwargs):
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


class _FakeTdxClient:
    def __init__(self):
        self.closed = False

    def stock_board_members(self, *_a, **_kw):
        return []


def test_get_pool_grows_existing_pool_in_place(monkeypatch):
    """先由发现池 size=1 创建，随后要 8 条必须原地扩容（2026-12-25 空库实测）。"""
    gw.reset_pools_for_tests()
    made: list[_FakeTdxClient] = []

    def fake_new_client(**_kwargs):
        c = _FakeTdxClient()
        made.append(c)
        return c

    monkeypatch.setattr(gw, "new_tdx_client", fake_new_client)
    first = gw.get_pool("canonical-ingest", size=1)
    assert first.size == 1 and len(made) == 1
    grown = gw.get_pool("canonical-ingest", size=8)
    assert grown is first
    assert grown.size == 8
    assert len(made) == 8
    # 再要更小的 size 不回缩
    gw.get_pool("canonical-ingest", size=2)
    assert grown.size == 8
    gw.release_pool("canonical-ingest")
