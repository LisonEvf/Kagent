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

from kagent.contracts.base import STATUS_BADGE
from kagent.contracts.verification import VerificationVerdict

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
    def from_verdict(verdict: VerificationVerdict) -> STATUS_BADGE:
        """从验证裁决映射徽章（100% 来自 verification_verdicts）。"""
        return VERDICT_TO_BADGE.get(verdict.result, "pending")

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
