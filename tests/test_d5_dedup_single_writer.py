"""D5 单写者 + 去重（plan §5.4 / §16.7 · 验收）。

验收：
- 连续两次 invoke 同一事件 → DB 只有 1 条（append_event 幂等 + 单写者）；
- 并发 10 写 → 无重复（单写串行化）；
- 去重状态外置（修 N-02）：共享后端跨实例去重，Redis ``SET NX EX 1800``。
"""

from __future__ import annotations

import asyncio

from kagent.agents.event_dedup import (
    EventDedup,
    InMemoryDedupBackend,
    RedisDedupBackend,
    get_dedup,
    reset_dedup,
)
from kagent.contracts.signal import SignalEvent
from kagent.memory.store import InMemoryMemoryStore

# ─────────────── FakeRedis：模拟 SET NX EX/PX ───────────────

class FakeRedis:
    """最小 Redis 子集：记录 set/delete 调用并模拟 SET NX 语义。"""

    def __init__(self) -> None:
        self._store: dict[str, int] = {}
        self.set_calls: list[tuple] = []

    def set(self, key, value, nx=False, ex=None, px=None):
        self.set_calls.append((key, nx, ex, px))
        if nx and key in self._store:
            return False  # NX：键已存在 → 失败
        self._store[key] = value
        return True

    def delete(self, key):
        self._store.pop(key, None)


# ─────────────── EventDedup：去重键 ───────────────

def test_dedup_key_prefers_type_target():
    """plan §5.1：event_type + target 优先。"""
    e = SignalEvent(
        event_id="E1", type="intraday", target="600588",
        agent_id="X", kind="intraday", conclusion="a", code="600588", sector="机器人",
    )
    assert EventDedup.dedup_key(e) == "intraday:600588"


def test_dedup_key_falls_back_to_semantic():
    """无 type/target（旧事件）→ 回退完整语义，避免不同事件折叠。"""
    e = SignalEvent(
        event_id="E1", agent_id="IntradaySentinel", kind="intraday",
        conclusion="a", code="600588", sector="机器人",
    )
    assert EventDedup.dedup_key(e) == "IntradaySentinel|intraday|600588|机器人|a"


def test_dedup_30min_window_inmemory():
    """同事件 30 分钟不重复（now_ms 注入）。"""
    dedup = EventDedup(backend=InMemoryDedupBackend())
    now = 1_000_000.0
    e1 = SignalEvent(event_id="E1", type="intraday", target="600588",
                     agent_id="X", kind="intraday", conclusion="a")
    e2 = SignalEvent(event_id="E2", type="intraday", target="600588",
                     agent_id="X", kind="intraday", conclusion="a")
    assert dedup.should_emit(e1, now_ms=now) is True
    assert dedup.should_emit(e2, now_ms=now + 29 * 60 * 1000) is False
    assert dedup.suppress_count(e2) == 1
    assert dedup.should_emit(e2, now_ms=now + 31 * 60 * 1000) is True


# ─────────────── Redis SET NX EX 1800 ───────────────

def test_redis_dedup_sets_nx_ex_1800():
    """Redis 后端：SET NX EX 1800，key 带 dedup: 前缀。"""
    fake = FakeRedis()
    dedup = EventDedup(backend=RedisDedupBackend(fake))
    e1 = SignalEvent(event_id="E1", type="intraday", target="600588",
                     agent_id="X", kind="intraday", conclusion="a")
    assert dedup.should_emit(e1) is True
    key, nx, ex, _px = fake.set_calls[-1]
    assert nx is True
    assert ex == 1800
    assert key.startswith("dedup:")
    # 窗口内同事件 → NX 失败 → 抑制
    e2 = SignalEvent(event_id="E2", type="intraday", target="600588",
                     agent_id="X", kind="intraday", conclusion="a")
    assert dedup.should_emit(e2) is False


# ─────────────── N-02：跨实例/跨调用共享去重 ───────────────

def test_get_dedup_is_shared_singleton():
    """生产用共享长生命周期实例（跨调用去重）。"""
    d1 = get_dedup()
    d2 = get_dedup()
    assert d1 is d2


def test_n02_shared_backend_dedups_across_instances():
    """修 N-02：两个独立 EventDedup 实例共享后端 → 跨实例去重。"""
    backend = InMemoryDedupBackend()
    d1 = EventDedup(backend=backend)
    d2 = EventDedup(backend=backend)  # 模拟生产每次重建但共享 Redis/后端
    e1 = SignalEvent(event_id="E1", type="intraday", target="600588",
                     agent_id="X", kind="intraday", conclusion="a")
    e2 = SignalEvent(event_id="E2", type="intraday", target="600588",
                     agent_id="X", kind="intraday", conclusion="a")
    assert d1.should_emit(e1) is True
    assert d2.should_emit(e2) is False  # 跨实例去重


def test_n02_shared_singleton_dedups_across_calls():
    """get_dedup() 共享实例：连续两次调用同一事件 → 第二次抑制。"""
    d1 = get_dedup()
    d2 = get_dedup()
    e1 = SignalEvent(event_id="E1", type="intraday", target="600588",
                     agent_id="X", kind="intraday", conclusion="a")
    e2 = SignalEvent(event_id="E2", type="intraday", target="600588",
                     agent_id="X", kind="intraday", conclusion="a")
    assert d1.should_emit(e1) is True
    assert d2.should_emit(e2) is False


# ─────────────── 单写者：并发无重复 ───────────────

async def test_single_writer_concurrent_no_dup():
    """并发 10 写同一事件 → DB 只有 1 条（串行化 + event_id 幂等）。"""
    store = InMemoryMemoryStore()
    event = SignalEvent(event_id="EVT-DUP-1", type="intraday", target="600588")
    await asyncio.gather(*[store.append_event(event) for _ in range(10)])
    count = sum(1 for k in store._episodic if k == "EVT:EVT-DUP-1")
    assert count == 1


async def test_append_event_idempotent_by_event_id():
    """同 event_id 两次 append → 只存一条。"""
    store = InMemoryMemoryStore()
    e1 = SignalEvent(event_id="EVT-SAME", type="intraday", target="600588")
    e2 = SignalEvent(event_id="EVT-SAME", type="intraday", target="600588")
    await store.append_event(e1)
    await store.append_event(e2)
    count = sum(1 for k in store._episodic if k == "EVT:EVT-SAME")
    assert count == 1


# ─────────────── 单写者：Redis 锁 ───────────────

def test_redis_single_writer_acquire_success():
    """Redis：SET NX PX 5000 成功。"""
    fake = FakeRedis()
    sw = _single_writer_client(fake)
    assert asyncio.run(sw.acquire("2026-11-25")) is True
    key, nx, _ex, px = fake.set_calls[-1]
    assert nx is True
    assert px == 5000
    assert key == "lock:events:2026-11-25"
    sw.release()


def test_redis_single_writer_skip_when_locked():
    """Redis：锁被占用 → acquire 返回 False 并计数（跳过）。"""
    fake = FakeRedis()
    fake.set("lock:events:2026-11-25", 1)  # 预置：锁已持有
    sw = _single_writer_client(fake)
    assert asyncio.run(sw.acquire("2026-11-25")) is False
    assert sw.skipped == 1


def _single_writer_client(fake: FakeRedis):
    from kagent.runtime.single_writer import SingleWriter
    return SingleWriter(client=fake)


def test_reset_dedup_clears_singleton():
    """reset_dedup 后 get_dedup 返回新实例。"""
    d1 = get_dedup()
    reset_dedup()
    d2 = get_dedup()
    assert d1 is not d2
    reset_dedup()
