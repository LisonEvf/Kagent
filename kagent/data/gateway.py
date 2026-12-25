"""上游行情网关：Kagent **唯一**创建 TdxClient 的入口。

当前运行时优先把 TdxClient 指向本机 opentdxd（C++ 双入口行情服务，
``kagent/data/opentdxd.py``）的 TDX Socket 兼容口：

- 多上游端点、每端点会话池、节流、失败冷却与换点由 C++ 完成；
- Python 侧仍保留 ``TdxClient`` 做 TDX 帧的编解码，业务返回结构不变；
- 没有 opentdxd（测试、脚本、禁用环境变量）时自动退回 Python 直连。

每个 ``TdxSessionPool`` 仍用 N 个独立 ``TdxClient(share_connection=False)`` 会话，
保证同一 socket 不跨线程共用。命名池的用途隔离继续保留；其中批量车道
（``BATCH_POOL_NAMES``）默认绕开语义缓存直连上游：全市场区间扫描和入库是海量
一次性请求，写进 opentdxd 的 DuckDB 状态库只会放大磁盘和锁竞争。
"""

from __future__ import annotations

import logging
import os
import queue
import threading
from collections.abc import Callable
from typing import Any

log = logging.getLogger("kagent.data.gateway")

BATCH_POOL_NAMES = frozenset({"canonical-ingest", "iv-scan", "iv-backfill"})


def new_tdx_client(*, use_daemon: bool = True):
    """创建一个不共享连接的 TdxClient。

    ``use_daemon=True`` 且本进程 opentdxd 已就绪时，A 股与扩展市场两个逻辑
    客户端都连它的同一个 Socket 兼容端口；否则直连上游。兼容旧版测试替身：
    不接受 ``share_connection`` 关键字时退回无参构造。
    """
    import opentdx
    from kagent.data import opentdxd

    if use_daemon and os.environ.get("KAGENT_OPENTDX_DAEMON", "").strip().lower() in {
        "1", "on", "true", "yes",
    }:
        opentdxd.ensure_started()
    endpoint = opentdxd.active_endpoint() if use_daemon else None

    try:
        if endpoint:
            return opentdx.TdxClient(share_connection=False, endpoint=endpoint)
        return opentdx.TdxClient(share_connection=False)
    except TypeError:
        return opentdx.TdxClient()


class TdxSessionPool:
    """按调用租借的 TdxClient 会话池；对外透传客户端的任意公开方法。"""

    def __init__(self, size: int = 4, factory: Callable[[], Any] | None = None,
                 *, use_daemon: bool = True):
        self.size = max(1, int(size or 1))
        self.use_daemon = bool(use_daemon)
        self._factory = factory or (lambda: new_tdx_client(use_daemon=self.use_daemon))
        self._q: queue.Queue[Any] = queue.Queue()
        self._clients: list[Any] = []
        self._grow_lock = threading.Lock()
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

    def ensure_size(self, size: int) -> int:
        """把池扩到至少 ``size`` 条会话（只增不减，已借出的会话不受影响）。

        同一个 name 先被 size=1 创建、随后全市场落库要 size=8 时，旧实现会
        直接复用 1 条连接的池，``KAGENT_INGEST_WORKERS`` 实际失效。这里原地
        补齐新会话，不重建池（正在租用的调用不会拿到已关闭的连接）。
        """
        target = max(1, int(size))
        with self._grow_lock:
            if self._closed:
                raise RuntimeError("TdxSessionPool 已关闭")
            while len(self._clients) < target:
                c = self._factory()
                self._clients.append(c)
                self._q.put(c)
            self.size = len(self._clients)
        return self.size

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
                log.warning("关闭行情会话失败：%s: %s", type(exc).__name__, exc)


def make_session_pool(size: int | None = None, *, use_daemon: bool = True) -> TdxSessionPool:
    """按配置创建会话池；数据层只读环境变量，不依赖应用配置模块。"""
    if size is None:
        try:
            size = int(os.environ.get("KAGENT_OPENTDX_POOL_SIZE", "4") or 4)
        except (TypeError, ValueError):
            size = 4
    return TdxSessionPool(size=int(size or 4), use_daemon=use_daemon)


_pools: dict[str, TdxSessionPool] = {}
_pools_lock = threading.Lock()


def get_pool(name: str, *, size: int | None = None) -> TdxSessionPool:
    """按用途取一个进程级命名会话池（同一 name 复用；关闭后可重建）。

    name 只表达「连接车道」（iv-scan / iv-backfill 等），不是第二套数据源。
    """
    with _pools_lock:
        pool = _pools.get(name)
        if pool is None or getattr(pool, "_closed", False):
            pool = make_session_pool(size=size, use_daemon=name not in BATCH_POOL_NAMES)
            _pools[name] = pool
        elif size is not None and int(size) > int(getattr(pool, "size", 0) or 0):
            grow = getattr(pool, "ensure_size", None)
            if callable(grow):
                grow(int(size))
        return pool


def release_pool(name: str) -> None:
    """关闭并移除一个命名池（幂等；关闭失败只记 fault）。"""
    with _pools_lock:
        pool = _pools.pop(name, None)
    if pool is not None:
        try:
            pool.close()
        except Exception as exc:  # noqa: BLE001 - 关闭失败不应阻塞退出
            log.warning("释放行情会话池失败：%s: %s", type(exc).__name__, exc)


def reset_pools_for_tests() -> None:
    """测试隔离：关闭并清空所有命名池。"""
    close_pools()


def close_pools() -> None:
    """关闭并清空所有命名池（应用关闭时调用，避免守护进程退出后残留心跳重连）。"""
    with _pools_lock:
        names = list(_pools)
    for name in names:
        release_pool(name)


__all__ = [
    "TdxSessionPool", "close_pools", "get_pool", "make_session_pool", "new_tdx_client",
    "release_pool", "reset_pools_for_tests",
]
