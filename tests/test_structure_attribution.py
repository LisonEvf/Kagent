"""W4：结构标签只有一个来源（RuleEngine.evaluate_all），旧宽度标签只作参考。

原 D14-01 用例要求 ``structure.decided_by`` 点名 ``classify_structure``。
W4 把旧 ``classify_structure`` 降为 ``legacy_breadth_label``（reference_only），
因此这里改成：快照结构的 ``type`` 必须点名 RuleEngine，且旧函数仍是兼容别名、
空数据不产生方向性结论。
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


def test_decided_by_names_rule_engine():
    """W4：结构 type 的来源是 RuleEngine，不再是旧的宽度标签函数。"""
    assert _snapshot_decided_by() == "RuleEngine.evaluate_all"


def test_structure_is_marked_reference_only():
    """结构标签仍保留给旧读取方，但必须明确不是动作入口。"""
    src = inspect.getsource(service_mod)
    assert '"reference_only": True' in src
    assert "唯一动作入口仍是 playbook" in src


def test_legacy_label_is_called_only_for_reference():
    src = inspect.getsource(service_mod)
    assert re.search(r"legacy_breadth_label\(", src)
    assert "legacy_label, legacy_reasons = legacy_breadth_label(" in src


def test_classify_structure_is_only_a_legacy_alias():
    assert service_mod.classify_structure is service_mod.legacy_breadth_label
    src = inspect.getsource(service_mod)
    assert re.search(r"classify_structure\s*=\s*legacy_breadth_label", src)


@pytest.mark.parametrize(
    "breadth,expect_ok",
    [
        # 空横截面：必须判「数据缺失」，不能被当成撤退（D13 空数据修复的守卫）
        ({"n": 0, "up": 0, "down": 0, "limit_up": 0, "limit_down": 0, "up_ratio": 0.0}, True),
    ],
)
def test_empty_breadth_is_not_a_direction_call(breadth, expect_ok):
    """空数据不产生方向性结论——与 W4 降级旧宽度标签配套。"""
    structure, _reasons = service_mod.legacy_breadth_label(
        breadth, 1.0, 0.0, tech_chg=0.0, prev_limit_up=None
    )
    assert structure == "数据缺失"
    assert expect_ok
