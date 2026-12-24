"""上游行情网关：Kagent **唯一**创建 TdxClient 的入口（2026-12-24）。

为什么需要它
------------

``opentdx 0.2.4`` 的 ``TdxClient`` 默认 ``share_connection=True``：**整个进程的
所有调用共用同一对 socket**，Transport 用一把锁把一次 send+recv 全包住。于是：

- 全 A 快照的 ~178 次串行 RPC 在跑时，1 秒逐笔层 / 个股页 / 分时页只能在锁上排队；
- 反过来，任何一处的慢请求都会拖慢整条链路；
- 上游坏一台时只有一个主机可重试（选服缓存 300s）。

这里用 **N 个独立 ``TdxClient(share_connection=False)`` 会话** 放在一个队列里，
每次上游方法调用租一个会话、用完归还。不同调用可以并行，同一会话永远一次只服务
一个调用（不跨线程共用 socket，避开 ``WinError 10038``）。

统一架构（详见 docs/MARKET_DATA_PATH.md）
--------------------------------------
所有行情都走同一条 TDX 二进制协议；区别只在「谁在说」和「数据放哪」：

- **实时/盘中**：本网关的会话池 → ``LiveMarketService``（慢层快照）、``FastTicker``
  （快层逐笔）、``ivchannel``（区间扫描/历史回补）、健康探活/旧适配器，全部在这里
  租会话；不再有第二套实时客户端实现（streamTDX 服务/tdxview 旧 opentdx 均不启用）。
- **历史**：tdxview 迁入的 canonical Parquet 仓库 + DuckDB ``DataService``
  （``kagent.data.tdxview_bridge``），只读、不联网、不再发 TDX 请求。

命名池（``get_pool``）只做**按用途隔离连接**（快层不能被慢层堵住、区间扫描 8 条
连接独立等），不是另起协议栈；所有池共用本模块的 ``new_tdx_client``。

还没做的（需要 opentdx 客户端侧）：多端点候选表、每端点节流、失败冷却/换点。
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from typing import Any


def new_tdx_client():
    """创建一个不共享连接的 TdxClient。

    兼容旧版 opentdx / 测试替身：它们可能不接受 ``share_connection`` 关键字，
    此时退回无参构造（旧版仍共享连接，但不会因此崩溃）。
    """
    import opentdx

    try:
        return opentdx.TdxClient(share_connection=False)
    except TypeError:
        return opentdx.TdxClient()


class TdxSessionPool:
    """按调用租借的 TdxClient 会话池；对外透传客户端的任意公开方法。"""

    def __init__(self, size: int = 4, factory: Callable[[], Any] | None = None):
        self.size = max(1, int(size or 1))
        self._factory = factory or new_tdx_client
        self._q: queue.Queue[Any] = queue.Queue()
        self._clients: list[Any] = []
        for _ in range(self.size):
            c = self._factory()
            self._clients.append(c)
            self._q.put(c)
        self._closed = False
        self._close_lock = threading.Lock()

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        if self._closed:
            raise RuntimeError("TdxSessionPool 已关闭")

        def _call(*args, **kwargs):
            client = self._q.get()
            try:
                method = getattr(client, name)
                return method(*args, **kwargs)
            finally:
                self._q.put(client)

        _call.__name__ = name
        _call.__doc__ = f"租用一个 Tdx 会话调用 {name}(*args, **kwargs)"
        return _call

    def close(self) -> None:
        """断开所有会话（尽力而为；重复调用安全）。"""
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        for c in self._clients:
            try:
                if hasattr(c, "closed"):
                    continue
                # TdxClient 没有 close()；__exit__ 对 share_connection=False 会 disconnect
                if hasattr(c, "__exit__"):
                    c.__exit__(None, None, None)
            except Exception as exc:  # noqa: BLE001 - 关闭失败不应阻塞进程退出
                from kagent.runtime import faults as _faults

                _faults.record("silent.data.gateway.close", exc, kind="degraded")


def make_session_pool(size: int | None = None) -> TdxSessionPool:
    """按配置创建会话池（配置读取延迟到调用时，便于测试/环境变量）。"""
    if size is None:
        try:
            from kagent.config import settings

            size = settings.opentdx_pool_size
        except Exception:  # noqa: BLE001
            size = 4
    return TdxSessionPool(size=int(size or 4))


_pools: dict[str, TdxSessionPool] = {}
_pools_lock = threading.Lock()


def get_pool(name: str, *, size: int | None = None) -> TdxSessionPool:
    """按用途取一个进程级命名会话池（同一 name 复用；关闭后可重建）。

    name 只表达「连接车道」（iv-scan / iv-backfill 等），不是第二套数据源。
    """
    with _pools_lock:
        pool = _pools.get(name)
        if pool is None or getattr(pool, "_closed", False):
            pool = make_session_pool(size=size)
            _pools[name] = pool
        return pool


def release_pool(name: str) -> None:
    """关闭并移除一个命名池（幂等；关闭失败只记 fault）。"""
    with _pools_lock:
        pool = _pools.pop(name, None)
    if pool is not None:
        try:
            pool.close()
        except Exception as exc:  # noqa: BLE001 - 关闭失败不应阻塞退出
            from kagent.runtime import faults as _faults

            _faults.record("silent.data.gateway.release_pool", exc, kind="degraded")


def reset_pools_for_tests() -> None:
    """测试隔离：关闭并清空所有命名池。"""
    with _pools_lock:
        names = list(_pools)
    for name in names:
        release_pool(name)


__all__ = [
    "TdxSessionPool", "get_pool", "make_session_pool", "new_tdx_client",
    "release_pool", "reset_pools_for_tests",
]
