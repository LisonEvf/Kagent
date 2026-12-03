"""Agent 间事实冲突裁决（Area 5：事实类裁决通道）。

框架第四问：事实类冲突（数据/案例/事实分歧）→ **不争论、不投票**，强制回查权威
数据源（原始 snapshot / 涨停池 / 规则引擎重判），谁的结论有证据支撑谁成立。

铁律（与 plan §16.1 / §16.5 一致）：
- 裁决器只判定"谁的结论与权威数据源一致"，**不产生新结论、不做价值取舍**。
- 若双方都与权威源不一致 → 标记 ``unresolved``，升级为风险类（人工兜底）。
- 裁决基于**原始可核验数据**重算，而非另一 Agent 的缓存结论。

接线：``node_open_verify`` 在持仓存在、开盘验证给出确定性结论时，用
:meth:`recheck_open30_result` 从原始输入重算一次，回查 ``verdict.result`` 是否自洽；
结果写入 declared 键 ``conflict_records``（见 :class:`AgentState`）。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from kagent.agents.auction import _verdict_result


class ConflictOutcome(str, Enum):
    """事实冲突裁决结果。"""

    SIDE_A = "side_a"          # 甲方结论与权威源一致
    SIDE_B = "side_b"          # 乙方结论与权威源一致
    BOTH_RIGHT = "both_right"  # 双方一致且与权威源一致（无实质冲突）
    BOTH_WRONG = "both_wrong"  # 双方均与权威源不符 → 升级风险/人工
    UNRESOLVED = "unresolved"  # 权威源缺失，无法裁决


@dataclass
class FactConflict:
    """一次事实冲突裁决记录。"""

    field: str
    side_a: str
    side_b: str
    authoritative_value: object
    outcome: ConflictOutcome
    cross_checked: bool
    note: str

    def to_dict(self) -> dict:
        return {
            "field": self.field,
            "side_a": self.side_a,
            "side_b": self.side_b,
            "authoritative_value": self.authoritative_value,
            "outcome": self.outcome.value,
            "cross_checked": self.cross_checked,
            "note": self.note,
        }


def resolve_fact_conflict(
    field: str,
    side_a: str,
    side_b: str,
    authoritative_value: object,
    *,
    cross_checked: bool = True,
) -> FactConflict:
    """裁决一个事实类冲突：比较两个结论与权威数据源的一致性。

    :param field: 冲突字段名（如 ``open30_result``）。
    :param side_a: 甲方结论（如 Open30Agent 判定）。
    :param side_b: 乙方结论（如 AuctionAgent 的竞价朝向）。
    :param authoritative_value: 权威数据源重算的事实值。
    :param cross_checked: 本次是否真的用了**两个独立来源**。D11-04：只有当 side_a 与
        side_b 来自不同来源时才为 True；单源退化（side_b 就是权威重算值本身）
        必须传 False，否则 ``cross_checked=True`` 是一句假话。
    :returns: :class:`FactConflict`，含 ``outcome`` / ``cross_checked`` / ``note``。
    """
    a_match = str(side_a) == str(authoritative_value)
    b_match = str(side_b) == str(authoritative_value)

    if not a_match and not b_match:
        outcome = ConflictOutcome.BOTH_WRONG
        note = (
            f"{field}：双方结论均与权威源不符（a={side_a}, b={side_b}, "
            f"权威={authoritative_value}）→ 升级风险类/人工兜底"
        )
    elif a_match and b_match:
        outcome = ConflictOutcome.BOTH_RIGHT
        note = f"{field}：双方一致且与权威源一致（{authoritative_value}），无实质冲突"
    elif a_match:
        outcome = ConflictOutcome.SIDE_A
        note = f"{field}：回查权威源={authoritative_value} → 甲方({side_a}) 成立"
    else:
        outcome = ConflictOutcome.SIDE_B
        note = f"{field}：回查权威源={authoritative_value} → 乙方({side_b}) 成立"

    return FactConflict(
        field=field,
        side_a=str(side_a),
        side_b=str(side_b),
        authoritative_value=authoritative_value,
        outcome=outcome,
        cross_checked=cross_checked,
        note=note,
    )


def recheck_open30_result(
    sector_limit_up: int | None,
    leader_board_time_ok: bool,
    fail_limit_rate: float,
    advance_non_main: float | None,
    structure_type: str,
) -> str:
    """从**原始输入**重算开盘 30 分钟裁决（权威数据源，回查用）。

    与 :class:`kagent.agents.open30.Open30Agent` 逻辑对齐但不复用其缓存结论：
    独立跑一遍确认/证伪打分，返回 ``confirmed`` / ``falsified`` / ``pending``。
    这是「回查原始 snapshot/涨停池做数据核验」的落地。

    :raises ValueError: 所有判定参数均缺失（权威源不足）时抛出， caller 记 unresolved。
    """
    confirmed = 0
    falsified = 0
    missing = 0

    # 板块涨停家数（按结构阈值）
    if structure_type == "speculation":
        pass  # 妖股不适用
    elif sector_limit_up is None:
        missing += 1
    else:
        from kagent.rules.thresholds import threshold_config

        limit_threshold = threshold_config(
            f"open30.sector_limit_up.{structure_type}", default=6
        )
        if sector_limit_up >= limit_threshold:
            confirmed += 1
        else:
            falsified += 1

    # 龙头封板不晚于昨日
    if leader_board_time_ok:
        confirmed += 1
    else:
        falsified += 1

    # 非主线上涨家数不继续恶化
    if advance_non_main is None:
        missing += 1
    else:
        from kagent.rules.thresholds import threshold_config

        am_threshold = threshold_config(
            f"open30.advance_non_main.{structure_type}", default=0.0
        )
        if advance_non_main >= am_threshold:
            confirmed += 1
        else:
            falsified += 1

    # 炸板率>25% 为证伪
    from kagent.rules.thresholds import threshold_config

    fail_threshold = threshold_config("open30.fail_limit_max", default=0.25)
    if fail_limit_rate > fail_threshold:
        falsified += 1

    # 板块涨停 + 非主线两个可选判定参数均缺失 → 权威源不足（无法交叉核验）
    if sector_limit_up is None and advance_non_main is None:
        raise ValueError("open30 权威源不足：板块涨停与非主线参数均缺失")

    return _verdict_result(confirmed, falsified, missing)
