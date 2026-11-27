"""AuctionAgent 竞价验证（plan §6.2 / §7.3 / §16.4.5 / C5）。

职责：竞价阶段对照 ``hypothesis.verify_points.auction`` **逐条**打勾，
**纯规则判定，不调用 LLM**（§16.3）。遍历验证点，每点按 ``metric`` 从
``auction`` 数据取值，用 ``comparator`` + ``threshold_config`` 判定命中/未命中。
输出 :class:`VerificationVerdict`（stage=auction），由规则引擎判定
confirmed/falsified/pending，徽章只由验证 Agent 写入。

判定阈值（M-11 修复）：进 ``threshold_config``，不硬编码——原 "confirmed≥2 且
无 falsified" 是自造判定并伪引不存在的 plan §12.2。

硬边界：
- 不调用 LLM；不输出仓位数字 / 买卖指令。
- 判定只对照 ``verify_points``；无对应点 → pending。
"""

from __future__ import annotations

from kagent.contracts.market import YesterdayLimitPremium
from kagent.contracts.review import StructureHypothesis
from kagent.contracts.verification import VerificationVerdict, VerifyPoint
from kagent.runtime.ids import next_event_id
from kagent.rules.thresholds import threshold_config


def _verdict_result(confirmed: int, falsified: int, pending: int) -> str:
    """三段验证判定规则（M-11 修复）：

    ``falsified>0 → falsified``；
    ``confirmed≥threshold_config('verify.confirmed_min')`` 且
    ``pending≤threshold_config('verify.pending_max') → confirmed``；否则 pending。
    """
    if falsified > 0:
        return "falsified"
    confirmed_min = threshold_config("verify.confirmed_min", 2)
    pending_max = threshold_config("verify.pending_max", 1)
    if confirmed >= confirmed_min and pending <= pending_max:
        return "confirmed"
    return "pending"


def _compare(value, comparator: str, threshold_ref: str | None) -> bool | None:
    """按比较符判定；``bool`` 取真值；数值型需 ``threshold_ref`` 命中阈值。

    :returns: ``True/False`` 命中判定；``None`` 表示无法判定（无阈值 → 记 pending）。
    """
    if comparator == "bool":
        return bool(value)
    if threshold_ref is None:
        return None
    threshold = threshold_config(threshold_ref)
    if threshold is None:
        return None
    if comparator == "ge":
        return value >= threshold
    if comparator == "le":
        return value <= threshold
    if comparator == "eq":
        return value == threshold
    return None


class AuctionAgent:
    """竞价验证：对照 ``verify_points.auction`` 逐条指标打勾。"""

    def run(
        self,
        hypothesis: StructureHypothesis,
        *,
        auction: dict,
        premium: YesterdayLimitPremium | dict | None,
        sector_high_open_ratio: float | None,
    ) -> VerificationVerdict:
        """竞价验证（C5）。

        :param hypothesis: 结构假设卡（含 ``verify_points.auction``）。
        :param auction: 竞价数据（``{leader_open_pct, auction_volume_ratio, ...}``）。
        :param premium: 昨日涨停溢价（``YesterdayLimitPremium`` 或 dict）。
        :param sector_high_open_ratio: 板块高开家数占比（None=缺失）。
        :returns: VerificationVerdict（stage=auction）。
        """
        points: list[VerifyPoint] = (
            hypothesis.verify_points.get("auction", [])
            if isinstance(hypothesis.verify_points, dict)
            else []
        )
        prem_avg = self._premium_avg(premium)

        matched: list[str] = []
        failed: list[str] = []
        pending = 0
        refs: list[str] = []

        for p in points:
            value = self._resolve(p.metric, auction, prem_avg, sector_high_open_ratio)
            refs.append(p.metric)  # evidence_refs 用字段名（非中文句子）
            if value is None:
                if not p.optional:
                    pending += 1
                continue
            verdict = _compare(value, p.comparator, p.threshold_ref)
            if verdict is None:
                if not p.optional:
                    pending += 1
            elif verdict:
                matched.append(p.text)
            else:
                failed.append(p.text)

        confirmed = len(matched)
        falsified = len(failed)
        result = _verdict_result(confirmed, falsified, pending)

        event_id = next_event_id(hypothesis.date or "day", "auction")
        return VerificationVerdict(
            stage="auction",
            hypothesis_id=hypothesis.input_id,
            structure_type=hypothesis.structure_type,
            confirmed=confirmed,
            falsified=falsified,
            pending=pending,
            result=result,
            matched_points=matched,
            failed_points=failed,
            evidence_refs=refs,
            event_id=event_id,
            written_by="AuctionAgent",
        )

    @staticmethod
    def _resolve(metric, auction, prem_avg, sector_high_open_ratio):
        """按 metric 从阶段数据取值（C5 竞价白名单）。"""
        if metric == "leader_open_pct":
            return auction.get("leader_open_pct")
        if metric == "auction_volume_ratio":
            return auction.get("auction_volume_ratio")
        if metric == "sector_high_open_ratio":
            return (
                sector_high_open_ratio
                if sector_high_open_ratio is not None
                else auction.get("sector_high_open_ratio")
            )
        if metric == "premium":
            return prem_avg
        return None

    @staticmethod
    def _premium_avg(premium):
        if premium is None:
            return None
        if isinstance(premium, YesterdayLimitPremium):
            return premium.avg_premium
        if isinstance(premium, dict):
            return premium.get("avg_premium")
        return None
