"""D14-01：``structure.decided_by`` 必须如实反映判定来源。

## 为什么需要这个用例

此前 ``decided_by`` 写死为 ``"rules:R_STRUCT_01..06"``，而 ``structure.type``
实际来自 ``classify_structure``（宽度口径）。两者会不一致：
2026-12-14 实测 ``type=撤退`` 而规则引擎 ``matched=["reversal","grouping"]``。

危险之处在于 ``reversal`` 与「撤退」字面接近，**看起来是对的**——
所以这类错不会被肉眼发现，只能靠用例钉死。
"""

from __future__ import annotations

import inspect
import re

import pytest

from kagent.live import service as service_mod


def _snapshot_decided_by() -> str | None:
    """从快照装配处取出 decided_by 的字面量。"""
    src = inspect.getsource(service_mod)
    m = re.search(r'"decided_by":\s*"([^"]+)"', src)
    return m.group(1) if m else None


def test_decided_by_names_the_actual_producer():
    """decided_by 必须点名 classify_structure，而不是规则引擎。"""
    assert _snapshot_decided_by() == "classify_structure"


def test_decided_by_does_not_claim_rule_engine():
    """防回归：不能再把 type 挂到规则引擎名下。"""
    got = _snapshot_decided_by()
    assert got is not None, "找不到 decided_by 字段"
    assert "rules:" not in got, (
        f"decided_by={got!r} 把 classify_structure 的结论挂到了规则引擎名下"
    )


def test_classify_structure_is_the_called_producer():
    """快照里确实调用了 classify_structure（而非只写了个标签）。"""
    src = inspect.getsource(service_mod)
    assert re.search(r"classify_structure\(", src), "快照装配处未调用 classify_structure"


@pytest.mark.parametrize(
    "breadth,expect_ok",
    [
        # 空横截面：必须判「数据缺失」，不能被当成撤退（D13 空数据修复的守卫）
        ({"n": 0, "up": 0, "down": 0, "limit_up": 0, "limit_down": 0, "up_ratio": 0.0}, True),
    ],
)
def test_empty_breadth_is_not_a_direction_call(breadth, expect_ok):
    """空数据不产生方向性结论——与 decided_by 修复配套。"""
    structure, _reasons = service_mod.classify_structure(
        breadth, 1.0, 0.0, tech_chg=0.0, prev_limit_up=None
    )
    assert structure == "数据缺失"
    assert expect_ok