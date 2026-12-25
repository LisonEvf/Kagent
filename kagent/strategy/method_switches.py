"""强弱 v2 的方法开关（W1）。

这些开关是**安全边界**，不是调参入口：

- ``KAGENT_ALLOC_AUTOMATION``：是否允许自动生成新的模拟/分配动作；
- ``KAGENT_REGIME_TRUSTED``：是否信任 live regime 作为分配依据；
- ``KAGENT_SETUP_ALLOC_ENABLED``：是否允许入场模板候选进 plans/allocations；
- ``KAGENT_IV_SCORE_ENABLED``：是否允许未验证的区间证据给 setup score 加分；
- ``KAGENT_STRENGTH_SHADOW``：是否记录新算法的影子结果。

默认值（2026-12-26 用户明确要求解除默认关闭的闸）：

- 三个**分配闸**（``ALLOC_AUTOMATION`` / ``REGIME_TRUSTED`` / ``SETUP_ALLOC``）
  默认 **True**——否则「主动发现可买入机会」会被总闸收起为「研究观察」；
- ``KAGENT_IV_SCORE_ENABLED`` 仍是 **False**：它给 setup score 加分，属于证据
  口径开关，不是分配闸，未过样本外验证前不打开；
- ``KAGENT_STRENGTH_SHADOW`` 默认 True：只记录、不改动作。

回到「研究观察」态只需把任一总闸显式设 0（如 ``KAGENT_ALLOC_AUTOMATION=0``）。
每次读取环境变量，便于热更新与测试隔离。仍然不接券商、不产生真实订单。
"""

from __future__ import annotations

import os
from typing import Any


def _flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on", "y")


def allocation_automation_enabled() -> bool:
    """默认 True（2026-12-26 解除闸门）：允许自动生成新仓/纸面分配。

    设 ``KAGENT_ALLOC_AUTOMATION=0`` 可回到研究观察态（只读计划与持仓风险）。
    """
    return _flag("KAGENT_ALLOC_AUTOMATION", True)


def regime_trusted() -> bool:
    """默认 True（2026-12-26 解除闸门）：live regime 参与自动分配判定。

    设 ``KAGENT_REGIME_TRUSTED=0`` 可让 regime 不再作为分配依据。
    """
    return _flag("KAGENT_REGIME_TRUSTED", True)


def setup_alloc_enabled() -> bool:
    """默认 True（2026-12-26 解除闸门）：入场模板候选可进 plans/allocations。

    设 ``KAGENT_SETUP_ALLOC_ENABLED=0`` 可只保留观察、不让模板进分配。
    """
    return _flag("KAGENT_SETUP_ALLOC_ENABLED", True)


def iv_score_enabled() -> bool:
    """默认 False：H-004/H-005 之后的区间证据只做展示，不给 score 加分。"""
    return _flag("KAGENT_IV_SCORE_ENABLED", False)


def shadow_enabled() -> bool:
    """默认 True：只记录、不改动作。"""
    return _flag("KAGENT_STRENGTH_SHADOW", True)


def snapshot() -> dict[str, Any]:
    """当前开关状态；用于 API/method_guard 白盒。"""
    return {
        "allocation_automation": allocation_automation_enabled(),
        "regime_trusted": regime_trusted(),
        "setup_alloc": setup_alloc_enabled(),
        "iv_score": iv_score_enabled(),
        "shadow": shadow_enabled(),
    }


def automation_allowed() -> bool:
    """自动分配需要两个独立开关同时打开，缺一不可。"""
    return allocation_automation_enabled() and regime_trusted()


def apply_playbook_guard(pb: dict) -> dict:
    """在剧本出完后加安全闸门。

    不重新计算 market/gate/plan，只收起「新开仓/分配/纸面买入」：

    - 原始动作与预算留在 ``method_guard.suppressed`` 供审计；
    - ``action`` 变为 ``NO_TRADE``，``can_open_new=False``，``max_total=0``；
    - **不清空 plans**：观察计划仍可读，但只是研究材料；
    - 不动 ``holdings`` / 止损 / 风险提醒；
    - ``alternatives.watch_only=True``，不再叫「可买」。

    当两个总闸都打开时原样返回（仅补一份开关快照）。
    """
    if not isinstance(pb, dict):
        return pb
    active = not automation_allowed()
    if not active:
        pb["method_guard"] = {
            "active": False,
            "reason_code": "",
            "summary": "自动分配开关已显式打开",
            "switches": snapshot(),
        }
        return pb

    before = {
        "action": pb.get("action"),
        "action_label": pb.get("action_label"),
        "can_open_new": pb.get("can_open_new"),
        "max_total": pb.get("max_total"),
        "allocations_n": len(pb.get("allocations") or []),
    }
    code = ("ALLOCATION_AUTOMATION_DISABLED"
            if not allocation_automation_enabled() else "REGIME_UNTRUSTED")
    summary = "证据口径校准中：暂停自动进入新仓，仅保留研究观察与持仓风险提醒"

    out = dict(pb)
    out["allocations"] = []
    out["sector_trims"] = []
    out["sector_exposure"] = []
    out["can_open_new"] = False
    out["max_total"] = 0.0
    out["new_positions"] = {"count": 0, "single_cap": 0.0, "single_pct": 0.0}
    out["action"] = "NO_TRADE"
    out["action_label"] = "研究观察 · 自动分配暂停"
    out["mode_label"] = "研究观察（不自动分配）"
    out["hysteresis_held"] = False
    out["headline"] = "研究观察：自动分配暂停（证据口径校准中），保留持仓风险与观察"
    out["why"] = list(out.get("why") or []) + [
        f"方法闸门（{code}）：{summary}。原始动作 {before.get('action_label') or before.get('action')} / "
        f"总仓 {before.get('max_total')} 已收起，不在本次自动分配。"
    ]
    out["gaps"] = list(out.get("gaps") or []) + [
        "当前为研究模式：计划为阅读材料，不是可开新仓/纸面买入指令；"
        "恢复需要显式开关并完成口径验证。"
    ]
    alts = dict(out.get("alternatives") or {})
    alts["watch_only"] = True
    out["alternatives"] = alts
    out["method_guard"] = {
        "active": True,
        "reason_code": code,
        "summary": summary,
        "switches": snapshot(),
        "suppressed": before,
    }
    return out


__all__ = [
    "allocation_automation_enabled", "regime_trusted", "setup_alloc_enabled",
    "iv_score_enabled", "shadow_enabled", "snapshot", "automation_allowed",
    "apply_playbook_guard",
]
