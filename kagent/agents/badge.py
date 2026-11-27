"""徽章状态机（plan §7.5 / §16.10）。

徽章只由验证 Agent 写入（硬边界：徽章只能由验证 Agent 写入）。
:class:`BadgeMachine` 将 :class:`VerificationVerdict.result` 映射为结论卡徽章，
并支持「伪造成像」——当新结构证伪、旧假设卡被回写时，旧卡徽章从 ``confirmed``
迁移到 ``recompute``（⚠️/🔁），旧卡保留不删除。

映射（plan §7.5）：
    confirmed  → confirmed  (✅)
    falsified  → falsified  (❌)
    pending    → pending    (⏳)
"""

from __future__ import annotations

from typing import Any

from kagent.contracts.base import BadgeUpdate, STATUS_BADGE
from kagent.contracts.verification import VerificationVerdict

# 徽章写者白名单（B4/002 硬边界：徽章只能由验证 Agent 写入）
BADGE_WRITERS: frozenset[str] = frozenset({
    "AuctionAgent", "Open30Agent", "IntradaySentinel",
})

# 验证阶段顺序（用于「取最新记录」投影徽章）
STAGE_ORDER: dict[str, int] = {"auction": 0, "open30": 1, "intraday": 2}

# verdict.result → 徽章映射
VERDICT_TO_BADGE: dict[str, STATUS_BADGE] = {
    "confirmed": "confirmed",
    "falsified": "falsified",
    "pending": "pending",
}

# 徽章 → 显示字符（plan §7.5 结论卡徽章）
BADGE_TO_ICON: dict[str, str] = {
    "pending": "⏳",
    "confirmed": "✅",
    "falsified": "❌",
    "warning": "⚠️",
    "recompute": "🔁",
}


class BadgeMachine:
    """徽章状态机：只由验证 Agent 写入。"""

    @staticmethod
    def from_verdict(verdict: Any) -> STATUS_BADGE:
        """从验证裁决映射徽章（100% 来自 verification_verdicts）。

        兼容 ``VerificationVerdict`` 对象与含 ``result`` 的 dict（供
        :meth:`BadgeProjection.of` 投影裸记录）。
        """
        result = verdict.get("result") if isinstance(verdict, dict) else verdict.result
        return VERDICT_TO_BADGE.get(result, "pending")

    @staticmethod
    def recompute(old: STATUS_BADGE) -> STATUS_BADGE:
        """旧假设卡被新结构证伪时，旧卡徽章迁移到 recompute。

        仅当旧卡已是 ``confirmed`` 时迁移（✅ → 🔁）；否则原样返回。
        """
        if old == "confirmed":
            return "recompute"
        return old

    @staticmethod
    def icon(badge: STATUS_BADGE) -> str:
        """徽章 → 显示字符。"""
        return BADGE_TO_ICON.get(badge, "⏳")


def _field(record: Any, name: str) -> Any:
    """统一取 dict / BaseModel 的字段（供 BadgeProjection 兼容两种记录形态）。"""
    if isinstance(record, dict):
        return record.get(name)
    return getattr(record, name, None)


class BadgeProjection:
    """徽章投影（只读）：从 verification_verdicts 按假设卡投影徽章。

    硬边界（B4/002）：徽章只能由验证 Agent 写入。本类负责「读」——
    :meth:`of` 按 stage 顺序取最新记录投影徽章；:meth:`write_verdict` 负责
    「写」并校验写者白名单，越权抛 :exc:`PermissionError`。

    UI/API 只读投影（:meth:`of`），不允许直接写徽章。
    """

    WRITERS = BADGE_WRITERS

    @staticmethod
    def of(hypothesis_id: str, records: list[Any]) -> STATUS_BADGE:
        """按 stage 顺序取最新记录 → 徽章（O-05 / C11）。

        :param hypothesis_id: 被投影的假设卡 id。
        :param records: 该假设卡的验证记录（``VerificationVerdict`` 或含
            ``hypothesis_id``/``stage``/``result``/``superseded_by`` 的 dict）。
        :returns: STATUS_BADGE。若旧卡被新结构证伪（``superseded_by`` 非空）
            且徽章为 confirmed，则迁移到 recompute（旧卡保留不删除）。
        """
        mine = [r for r in records if _field(r, "hypothesis_id") == hypothesis_id]
        if not mine:
            return "pending"
        latest = max(mine, key=lambda r: STAGE_ORDER.get(_field(r, "stage"), 99))
        badge = BadgeMachine.from_verdict(latest)
        if _field(latest, "superseded_by") and badge == "confirmed":
            badge = BadgeMachine.recompute(badge)
        return badge

    @staticmethod
    def check_writer(writer: str | None) -> None:
        """校验写者白名单（B4/002 双保险）；越权抛 PermissionError。"""
        if writer not in BadgeProjection.WRITERS:
            raise PermissionError(
                f"{writer!r} 不是验证 Agent，不得写入 verification_verdicts"
                f"（允许写入：{sorted(BadgeProjection.WRITERS)}）"
            )

    @staticmethod
    def write_verdict(result: Any, verdict: VerificationVerdict) -> tuple[dict, BadgeUpdate]:
        """写裁决：仅验证 Agent 可写（B4/002）。

        返回 ``(record_dump, badge_update)``；越权抛 :exc:`PermissionError`。
        badge_update 的 ``from``=⏳（初始徽章），``to``=新徽章 emoji
        （plan §7.1 ``badge_update``：每次写裁决生成一次）。
        """
        BadgeProjection.check_writer(verdict.written_by)
        badge = BadgeMachine.from_verdict(verdict)
        # ``from`` 是 Python 关键字，用 dict 解包传 alias（契约序列化为 plan §7.1 的 ``from``）
        update = BadgeUpdate(**{"target": verdict.hypothesis_id, "from": "⏳",
                                "to": BadgeMachine.icon(badge)})
        record = dict(verdict.model_dump())
        record["overall_badge"] = badge
        return record, update
