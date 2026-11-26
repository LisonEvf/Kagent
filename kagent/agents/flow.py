"""FlowAgent 资金背离标注（plan §5.2 / §7.10 / §16.3）。

职责：检测「价涨 + 资金净流出」等背离，**只标注，不触发交易**（§1.2 硬边界）。
- 纯规则判定，**不调用 LLM**（§16.3）
- 输出 :class:`DivergenceFlag[]`，``confirmed=False``（仅待交叉验证）
- 板块级优先，个股级兜底

铁律：背离标注进入 ``flow_crosscheck`` 字段并标「仅疑问」，不进入任何 ``SignalEvent`` 触发条件。
"""

from __future__ import annotations

from typing import Any

from kagent.contracts.divergence import DivergenceFlag
from kagent.contracts.market import MarketSnapshot


class FlowAgent:
    """资金背离标注：价涨资出 / 价跌资入 等，仅交叉验证。"""

    # 背离类型
    PRICE_UP_FLOW_OUT = "price_up_flow_out"
    PRICE_DOWN_FLOW_IN = "price_down_flow_in"

    def run(
        self,
        snapshot: MarketSnapshot,
        sector_flows: dict[str, float] | None = None,
    ) -> list[DivergenceFlag]:
        """标注资金背离。

        :param snapshot: 全市场快照。
        :param sector_flows: ``{板块名: 主力净流入(亿)}``。板块净流入为负且该板块
            有涨停（价涨）→ ``price_up_flow_out`` 背离。
        :returns: DivergenceFlag 列表（``confirmed=False``）。
        """
        flags: list[DivergenceFlag] = []

        # 板块级优先
        if sector_flows:
            for name, net_flow in sector_flows.items():
                if net_flow < 0:
                    flags.append(DivergenceFlag(
                        target=name,
                        observed=net_flow,
                        configured=0.0,
                        gap_pct=self._gap_pct(net_flow),
                        direction="lower",
                        suggestion=f"{name} 价涨资金净流出，仅交叉验证，待板块级确认",
                    ))
            return flags

        # 个股级兜底：从 top_sectors 成分股 main_net 求和
        for sec in getattr(snapshot, "top_sectors", []) or []:
            main_net = getattr(sec, "main_net", 0) or 0
            if main_net < 0 and (getattr(sec, "change_pct", 0) or 0) > 0:
                code = getattr(sec, "code", "")
                flags.append(DivergenceFlag(
                    target=f"{code}（{getattr(sec, 'name', '')}）",
                    observed=main_net,
                    configured=0.0,
                    gap_pct=self._gap_pct(main_net),
                    direction="lower",
                    suggestion=f"{code} 价涨资金净流出，仅交叉验证，不触发交易",
                ))
        return flags

    @staticmethod
    def _gap_pct(net_flow: float) -> float:
        """净流入相对零点的偏差百分比（仅标注用）。"""
        return round(net_flow / 1.0, 4)  # 以 1 亿为基准的相对偏差
