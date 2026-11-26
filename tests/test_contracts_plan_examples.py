"""B1 契约 golden fixtures：把 plan §7.1–§7.11 + §16.6 的 JSON 原样落成 fixtures，
逐条 ``model_validate`` 当前契约，暴露契约债（先红），B3 逐步转绿。

fixtures 是 plan §7 的“唯一真源”副本（docs/plan.md §7 / §16.6），
与实现解耦：契约改对 →  fixture 通过（绿）；契约不符 → fixture 化失败（红）。
"""

from __future__ import annotations

import importlib
import json
import os

import pytest

CONTRACT_FIXTURES = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "tests", "fixtures", "contracts",
)

# section -> (模块路径, 类名)。缺失契约（7.5/7.8）指向尚未创建的模块，
# 测试里自动 xfail（B3.9/B3.10 新增）。
CONTRACTS = {
    "7.1": ("kagent.contracts.base", "UnifiedEnvelope"),
    "7.2": ("kagent.contracts.review", "StructureHypothesis"),
    "7.3": ("kagent.contracts.verification", "VerificationVerdict"),
    "7.4": ("kagent.contracts.signal", "SignalEvent"),
    "7.5": ("kagent.contracts.chart", "ChartData"),            # B3.9 新增
    "7.6": ("kagent.contracts.review", "ReviewCard"),
    "7.7": ("kagent.contracts.plan", "ScenarioPlan"),
    "7.8": ("kagent.contracts.premarket", "PreMarketBrief"),   # B3.10 新增
    "7.9": ("kagent.contracts.risk", "TradeIntent"),
    "7.10": ("kagent.contracts.divergence", "DivergenceFlag"),
    "7.11": ("kagent.contracts.journal", "DeviationRecord"),
    "16.6": ("kagent.contracts.llm", "LLMCallRecord"),
}


def _load_fixture(section: str) -> dict:
    path = os.path.join(CONTRACT_FIXTURES, f"{section}.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _resolve_contract(section: str):
    module_path, class_name = CONTRACTS[section]
    try:
        module = importlib.import_module(module_path)
    except ImportError:
        return None
    return getattr(module, class_name, None)


@pytest.mark.parametrize("section", list(CONTRACTS.keys()))
def test_plan_contract_example(section: str) -> None:
    """plan §7/§16.6 的 golden JSON 必须能通过对应契约 model_validate。

    - 缺失契约（7.5/7.8）标 xfail（B3.9/B3.10 实现后转正）；
    - 当前不符的契约化失败 → 红（契约债），B3 修复后转绿。
    """
    fixture = _load_fixture(section)
    contract = _resolve_contract(section)
    if contract is None:
        pytest.xfail(f"契约 {section} 尚未实现（B3.9/B3.10 新增）")
    contract.model_validate(fixture)
