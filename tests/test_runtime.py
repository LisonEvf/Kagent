"""T0-5 运行时基础设施测试（clock + ids）。

验收（plan T0-5）：
- 同秒生成 100 个 ID 全唯一；
- 冻结 14:00 得到正确 TTL（到次日 8:30）。
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from kagent.runtime.clock import Clock
from kagent.runtime.ids import next_event_id, next_hypothesis_id, reset_counters


@pytest.fixture(autouse=True)
def _reset_clock_and_ids():
    """每个测试前后冻结/恢复时钟并清空计数器。"""
    Clock.freeze(datetime(2026, 11, 25, 9, 30, 0))
    reset_counters()
    yield
    Clock.unfreeze()
    reset_counters()


# ---------- ids ----------


def test_event_ids_unique_same_second():
    """同秒生成 100 个 ID 全唯一（序号自增保证）。"""
    ids = {next_event_id("2026-11-25", "AUCTION") for _ in range(100)}
    assert len(ids) == 100
    # 格式：EVT-{date}-{phase}-{seq:02d}
    assert list(ids)[0].startswith("EVT-2026-11-25-AUCTION-")


def test_event_id_sequence_resets_per_day():
    """跨日序号从 1 重置。"""
    a = next_event_id("2026-11-25", "AUCTION")
    b = next_event_id("2026-11-26", "AUCTION")
    assert a.endswith("-01")
    assert b.endswith("-01")


def test_hypothesis_id_format():
    assert next_hypothesis_id("2026-11-25", 3) == "H-2026-11-25-03"


# ---------- clock ----------


def test_clock_freeze_now():
    Clock.freeze(datetime(2026, 11, 25, 14, 0, 0))
    assert Clock.now() == datetime(2026, 11, 25, 14, 0, 0)
    assert Clock.today() == "2026-11-25"


def test_ttl_next_0830_after_0830():
    """已过 8:30：目标为次日 8:30（14:00 → 次日 8:30 = 18.5h）。"""
    Clock.freeze(datetime(2026, 11, 25, 14, 0, 0))
    assert Clock.ttl_until_next_0830() == timedelta(hours=18, minutes=30)


def test_ttl_next_0830_before_0830():
    """早于 8:30：目标为当日 8:30（06:00 → 当日 8:30 = 2.5h）。"""
    Clock.freeze(datetime(2026, 11, 25, 6, 0, 0))
    assert Clock.ttl_until_next_0830() == timedelta(hours=2, minutes=30)


def test_unfreeze_restores_realtime():
    Clock.freeze(datetime(2026, 11, 25, 14, 0, 0))
    Clock.unfreeze()
    # 实时时钟不应等于冻结的过去时刻
    assert Clock.now() != datetime(2026, 11, 25, 14, 0, 0)
