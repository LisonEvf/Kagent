"""AuctionAgent 竞价验证（plan §6.2 / §7.3 / §16.4.5）。

职责：竞价阶段对照验证点打勾，**纯规则判定，不调用 LLM**（§16.3）。
输出 :class:`VerificationVerdict`（stage=auction），由规则引擎判定
confirmed/falsified/pending，徽章只由验证 Agent 写入。

硬边界：
- 不调用 LLM；不输出仓位数字 / 买卖指令。
- 判定阈值来自 plan §6.2：龙头高开≥2% 且竞价量≥昨同期 1.2 倍；板块高开家数≥50%。
"""

from __future__ import annotations

from kagent.contracts.verification import VerificationVerdict


def _verdict_result(confirmed: int, falsified: int, pending: int) -> str:
    """三段验证判定规则（plan §12.2）：confirmed≥2 且无 falsified → confirmed；
    否则 falsified；否则 pending。"""
    if confirmed >= 2 and falsified == 0:
        return "confirmed"
    if falsified > 0:
        return "falsified"
    return "pending"


class AuctionAgent:
    """竞价验证：对照龙头高开 / 竞价量 / 板块高开家数打勾。"""

    # 阈值（plan §6.2）
    OPEN_PCT_MIN = 2.0        # 龙头高开≥2%
    VOLUME_RATIO_MIN = 1.2    # 竞价量≥昨同期 1.2 倍
    SECTOR_HIGH_OPEN_MIN = 0.5  # 板块高开家数≥50%

    def run(
        self,
        *,
        leader_open_pct: float | None,
        auction_volume_ratio: float | None,
        sector_high_open_ratio: float | None,
        structure_type: str,
        hypothesis_id: str,
    ) -> VerificationVerdict:
        """竞价验证。

        :param leader_open_pct: 龙头开盘相对昨收涨幅 %（None=数据缺失，记 pending）。
        :param auction_volume_ratio: 竞价量 / 昨日同期竞价量（None=缺失）。
        :param sector_high_open_ratio: 板块高开家数占比（None=缺失）。
        :param structure_type: 本轮规则引擎判定的结构（回写契约）。
        :param hypothesis_id: 被验证的假设卡 id（H-YYYYMMDD）。
        :returns: VerificationVerdict（stage=auction）。
        """
        matched: list[str] = []
        failed: list[str] = []
        confirmed = 0
        falsified = 0
        pending = 0
        refs: list[str] = []

        # 1. 龙头高开≥2%
        if leader_open_pct is None:
            pending += 1
            refs.append("leader_open_pct")
        elif leader_open_pct >= self.OPEN_PCT_MIN:
            confirmed += 1
            matched.append(f"龙头高开{leader_open_pct:.1f}%≥{self.OPEN_PCT_MIN:.0f}%")
            refs.append("leader_open_pct")
        else:
            falsified += 1
            failed.append(f"龙头高开{leader_open_pct:.1f}%<{self.OPEN_PCT_MIN:.0f}%")
            refs.append("leader_open_pct")

        # 2. 竞价量≥昨同期 1.2 倍
        if auction_volume_ratio is None:
            pending += 1
            refs.append("auction_volume_ratio")
        elif auction_volume_ratio >= self.VOLUME_RATIO_MIN:
            confirmed += 1
            matched.append(f"竞价量{auction_volume_ratio:.2f}×≥{self.VOLUME_RATIO_MIN}倍")
            refs.append("auction_volume_ratio")
        else:
            falsified += 1
            failed.append(f"竞价量{auction_volume_ratio:.2f}×<{self.VOLUME_RATIO_MIN}倍")
            refs.append("auction_volume_ratio")

        # 3. 板块高开家数≥50%
        if sector_high_open_ratio is None:
            pending += 1
            refs.append("sector_high_open_ratio")
        elif sector_high_open_ratio >= self.SECTOR_HIGH_OPEN_MIN:
            confirmed += 1
            matched.append(f"板块高开{sector_high_open_ratio * 100:.0f}%≥{int(self.SECTOR_HIGH_OPEN_MIN * 100)}%")
            refs.append("sector_high_open_ratio")
        else:
            falsified += 1
            failed.append(f"板块高开{sector_high_open_ratio * 100:.0f}%<{int(self.SECTOR_HIGH_OPEN_MIN * 100)}%")
            refs.append("sector_high_open_ratio")

        result = _verdict_result(confirmed, falsified, pending)
        return VerificationVerdict(
            stage="auction",
            hypothesis_id=hypothesis_id,
            structure_type=structure_type,
            confirmed=confirmed,
            falsified=falsified,
            pending=pending,
            result=result,
            matched_points=matched,
            failed_points=failed,
            evidence_refs=refs,
        )
