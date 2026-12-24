"""上游会话池：并发租借、同会话互斥、旧客户端兼容（2026-12-24）。"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from kagent.data.gateway import TdxSessionPool, new_tdx_client


class _FakeClient:
    _ids = iter(range(100))

    def __init__(self):
        self.id = next(self._ids)
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()

    def slow(self, value: float = 0.15):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        time.sleep(value)
        with self.lock:
            self.active -= 1
        return self.id


def test_pool_runs_different_sessions_concurrently_and_serializes_each():
    clients: list[_FakeClient] = []

    def factory():
        c = _FakeClient()
        clients.append(c)
        return c

    pool = TdxSessionPool(size=2, factory=factory)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=2) as ex:
        outs = [f.result(timeout=3) for f in
                [ex.submit(pool.slow, 0.2) for _ in range(2)]]
    elapsed = time.time() - t0

    assert len(outs) == 2 and len(set(outs)) == 2, "两次调用应租到不同会话"
    assert elapsed < 0.35, f"两个会话应并行，不应串行 {elapsed:.2f}s"
    assert all(c.max_active <= 1 for c in clients), "同一会话不得并发使用"


def test_pool_serializes_calls_when_only_one_session():
    clients: list[_FakeClient] = []

    def factory():
        c = _FakeClient()
        clients.append(c)
        return c

    pool = TdxSessionPool(size=1, factory=factory)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=2) as ex:
        outs = [f.result(timeout=3) for f in
                [ex.submit(pool.slow, 0.15) for _ in range(2)]]
    assert time.time() - t0 >= 0.25
    assert len(set(outs)) == 1, "只有一个会话时复用同一个 client"
    assert clients[0].max_active == 1


def test_new_tdx_client_accepts_legacy_zero_arg_monkeypatch(monkeypatch):
    """旧版/测试替身 TdxClient 不接受 share_connection 关键字时退回无参构造。"""
    import opentdx

    fake = object()
    monkeypatch.setattr(opentdx, "TdxClient", lambda: fake)
    assert new_tdx_client() is fake

