"""Area 5：节点间契约（plan §5.1 / B1/C1 防空转）。

断言三件事：
1. **输出契约**：每个节点的 `out["KEY"]` 键都在 ``AgentState`` 显式声明，
   否则会被 LangGraph 静默丢弃 → 状态机"空转"（B1/C1 铁律）。
2. **动态契约**：代表性节点以最小状态执行后，输出键 ⊆ 声明键。
3. **producer→consumer 链**：关键产出在其消费者节点被读取，链条不断。

AST 解析节点源码提取 ``out[...]`` 键，避免依赖每个节点的完整可执行态。
"""

from __future__ import annotations

import ast
import importlib
import inspect

import pytest

# 模块名 `orchestrator` 与包 __init__ 重导出的单例同名，需用 importlib 取模块对象。
orch = importlib.import_module("kagent.agents.orchestrator")
from kagent.agents.state import AgentState

DECLARED = set(AgentState.__annotations__)

# 所有节点函数（build_graph 注册的那些）
NODE_NAMES = [
    "node_idle",
    "node_after_hours",
    "node_plan_ready",
    "node_premarket",
    "node_auction",
    "node_open_verify",
    "node_intraday",
    "node_t_window",
    "node_close",
    "node_risk_halt",
    "node_plan_ready_blocked",
]


def _out_keys(source: str) -> set[str]:
    """从节点源码 AST 提取所有 ``out["KEY"]`` 字符串键。"""
    tree = ast.parse(source)
    keys: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "out"
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.ctx, ast.Store)
        ):
            keys.add(node.slice.value)
    return keys


@pytest.mark.parametrize("name", NODE_NAMES)
def test_node_output_keys_declared(name: str) -> None:
    """每个节点输出的键都在 AgentState 显式声明（防 LangGraph 静默丢弃）。"""
    node = getattr(orch, name)
    source = inspect.getsource(node)
    keys = _out_keys(source)
    undeclared = sorted(keys - DECLARED)
    assert not undeclared, f"{name} 输出未声明键：{undeclared}"


def test_after_hours_produces_structure_hypothesis() -> None:
    """AFTER_HOURS 产出 structure_hypothesis（PLAN_READY 消费，链不断）。"""
    out = orch.node_after_hours({"phase": "IDLE"})
    assert "structure_hypothesis" in out
    assert "review_card" in out


def test_plan_ready_consumes_structure_hypothesis() -> None:
    """PLAN_READY 读取 structure_hypothesis 并产出 scenario_plan。"""
    source = inspect.getsource(orch.node_plan_ready)
    assert "structure_hypothesis" in source  # 消费 AFTER_HOURS 产出
    assert 'out["scenario_plan"]' in source  # 产出供 T_WINDOW 消费


def test_open_verify_writes_verification_records() -> None:
    """OPEN_VERIFY 产出 verification_records（CLOSE 收口）。"""
    source = inspect.getsource(orch.node_open_verify)
    assert "verification_records" in source


def test_close_consumes_verification_records() -> None:
    """CLOSE 读取 verification_records（三段验证收口）。"""
    source = inspect.getsource(orch.node_close)
    assert "verification_records" in source


def test_dynamic_intraday_output_declared() -> None:
    """动态执行 node_intraday（无盘中数据快速跳过），输出键 ⊆ 声明键。"""
    out = orch.node_intraday({"phase": "IDLE"})
    undeclared = [k for k in out if k not in DECLARED]
    assert not undeclared, f"未声明键：{undeclared}"
