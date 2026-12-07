"""资金意图与位置判断（EVF 四层漏斗 + 深度分析的降级版）。

方法论来源：
- ``.hermes/skills/finance/evf-stock-selection``：大单净额判断矩阵、涨幅位置表
- ``.hermes/skills/finance/deep-order-analysis``：三层翻译（bsvolume/dadan/weituo）
- ``references/detect-fake-accumulation.md``：明卖暗买三支柱

## 数据现实（必须诚实）

完整三层翻译需要 openkph 的 ``dadan_trend``（大单净额时序）、``bsvolume``（分钟买卖量）、
``weituo_detail``（大单委托明细）。**Kagent 目前只有 opentdx 0.2.4**，能拿到的是：

- 当日主力净额**单点值**（``flow.main_net_yi``）
- 5 日主力净额（``quote.main_net_5d_yi``）
- 日 K 的量价关系

所以本模块只能做**两层**：用"当日 + 5 日"推断趋势方向，用日 K 推断量价配合。
输出里会带 ``data_gap`` 说明缺什么，让 LLM 知道资金层面的判断置信度应降低——
这比假装有三层数据诚实得多。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 涨幅位置窗口（EVF 原文口径）
POSITION_WINDOWS = [
    (2.0, 4.0, "best", "★ 最佳建仓窗口（吸筹初期，盈亏比最优）"),
    (5.0, 8.0, "wait_pullback", "等回踩关键支撑再建仓"),
    (8.0, 10.0, "near_limit", "接近涨停，T+1 风险高"),
    (10.0, 15.0, "no_chase", "不追（主升已过半）"),
    (15.0, 999.0, "never", "绝对不追（接盘风险）"),
]

FLOW_MODES = {
    "pure_inflow": "纯流入无逆转（最强：主力坚定做多）",
    "flip_negative": "先正后负（出货陷阱：主力先拉后出）",
    "flip_positive": "由负转正（反转信号：需持续确认）",
    "pure_outflow": "持续流出（最弱：主力持续抛售）",
    "divergence": "价涨资金流出（量价背离，出货）",
    "unknown": "资金数据不足",
}


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return default if v is None else float(v)
    except (TypeError, ValueError):
        return default


@dataclass
class FlowResult:
    """资金意图判定（两层降级版）。"""

    mode: str = "unknown"
    main_net_yi: float = 0.0
    main_net_5d_yi: float = 0.0
    chg: float = 0.0
    layers: Any = None             # openkph FlowLayers（可用时）
    layers_net: float = 0.0        # 三层序列的当前累计净额（亿）
    consistent: bool = False       # 当日与 5 日方向是否一致
    divergence: bool = False       # 价涨但资金流出（量价背离）
    volume_price: str = ""         # 量价配合描述
    data_gap: list[str] = field(default_factory=list)
    iron_rule_hit: bool = False    # 是否触发"大单净额转负不碰"铁律

    @property
    def label(self) -> str:
        return FLOW_MODES.get(self.mode, self.mode)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode, "label": self.label,
            "main_net_yi": round(self.main_net_yi, 2),
            "main_net_5d_yi": round(self.main_net_5d_yi, 2),
            "chg": round(self.chg, 2),
            "layers_net": round(self.layers_net, 2),
            "layers": self.layers.to_dict() if self.layers is not None else None,
            "consistent": self.consistent,
            "divergence": self.divergence,
            "volume_price": self.volume_price,
            "iron_rule_hit": self.iron_rule_hit,
            "data_gap": self.data_gap,
        }


@dataclass
class PositionResult:
    """涨幅位置判定（EVF 涨幅表）。"""

    window: str = "unknown"
    advice: str = ""
    chg: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"window": self.window, "advice": self.advice, "chg": round(self.chg, 2)}


def classify_position(chg: float) -> PositionResult:
    """按涨幅归类建仓窗口。

    <2% 归入"蓄势"，2-4% 是原文明确的最佳窗口。
    负涨幅单独标注（下跌中的位置判断要看结构，不能只看涨幅）。
    """
    if chg < 0:
        return PositionResult("declining", "回调/下跌中：看结构是否破坏，不只看跌幅", chg)
    if chg < 2.0:
        return PositionResult("coiling", "涨幅温和（<2%）：蓄势或无人关注，需资金确认", chg)
    for lo, hi, key, advice in POSITION_WINDOWS:
        if lo <= chg < hi:
            return PositionResult(key, advice, chg)
    return PositionResult("unknown", "涨幅异常", chg)


def classify_flow(quote: dict[str, Any], flow: dict[str, Any] | None = None,
                  bars: list[dict[str, Any]] | None = None,
                  layers: Any = None) -> FlowResult:
    """判定资金意图模式。

    **铁律**：主力净额转负的标的绝对不碰（``iron_rule_hit``）。
    这条来自 evf skill，是用户明确写死的，不能被"主观判断"覆盖。

    ``layers``：openkph 的三层数据（``FlowLayers``）。**有它时以它为主**——
    单点净额会被"先流出后回补"或"先流入后出逃"掩盖，
    只有分时序列才能分辨 deep-order-analysis 里的四种经典模式。
    """
    q = quote or {}
    fl = flow or {}
    main = _f(fl.get("main_net_yi", q.get("main_net_yi")))
    main_5d = _f(q.get("main_net_5d_yi"))
    chg = _f(q.get("chg"))

    res = FlowResult(main_net_yi=main, main_net_5d_yi=main_5d, chg=chg)

    # 三层数据可用时，用它判定模式（更准），并据此重算"数据缺口"
    if layers is not None and getattr(layers, "available", False):
        res.layers = layers
        res.data_gap = []
        # 以分时序列的当前累计值为准（opentdx 的 main_net 与本序列同源但不完全一致）
        res.layers_net = float(getattr(layers, "net_now", 0.0)) / 1e8
        res.iron_rule_hit = main < 0 or (res.layers_net < 0)
        res.mode = str(getattr(layers, "mode", "") or "unknown")
        res.divergence = chg > 0 and (main < 0 or res.layers_net < 0)
        if getattr(layers, "note", ""):
            res.data_gap.append(layers.note)
        res.consistent = (main > 0) == (main_5d > 0)
    else:
        if layers is not None:
            res.data_gap = [f"openkph 不可用（{getattr(layers, 'reason', '')}）：三层资金数据缺失"]
        else:
            res.data_gap = [
                "缺 openkph dadan_trend（大单净额分钟级时序）：无法判断反转是否持续",
                "缺 bsvolume（分钟主动买卖量）：无法做买卖量背离验证",
                "缺 weituo_detail（大单委托明细）：无法识别对倒/明卖暗买",
            ]
        # 单点净额只能做粗判
        res.iron_rule_hit = main < 0
        if main > 0 and main_5d > 0:
            res.mode = "pure_inflow"
        elif main > 0 and main_5d < 0:
            res.mode = "flip_positive"
        elif main < 0 and main_5d > 0:
            res.mode = "flip_negative"
        elif main < 0 and main_5d < 0:
            res.mode = "pure_outflow"
        else:
            res.mode = "unknown"
        res.divergence = chg > 0 and main < 0
        if res.divergence and res.mode == "pure_outflow":
            res.mode = "divergence"
        res.consistent = (main > 0) == (main_5d > 0)

    # 量价配合（用日 K 的"最新一根量 vs 前五日均量"）
    if bars and len(bars) >= 6:
        vols = [_f(b.get("v")) for b in bars]
        avg5 = sum(vols[-6:-1]) / 5
        ratio = vols[-1] / avg5 if avg5 else 0.0
        if ratio >= 1.5:
            res.volume_price = f"放量（{ratio:.2f}x 五日均量）"
        elif ratio <= 0.7:
            res.volume_price = f"缩量（{ratio:.2f}x 五日均量）"
        else:
            res.volume_price = f"量能平稳（{ratio:.2f}x 五日均量）"

    return res


@dataclass
class FlowContext:
    """资金层的完整事实（供事实表使用）。"""

    flow: FlowResult = field(default_factory=lambda: FlowResult())
    position: PositionResult = field(default_factory=lambda: PositionResult(0.0))

    def to_dict(self) -> dict[str, Any]:
        return {"flow": self.flow.to_dict(), "position": self.position.to_dict()}


def analyze_flow(stock: dict[str, Any], with_layers: bool = True) -> FlowContext:
    """从 ``service.stock()`` 的结果提取资金与位置判定。

    :param with_layers: 是否拉 openkph 三层数据（测试可关掉以避免网络）。
    """
    quote = stock.get("quote") or {}
    flow = stock.get("flow") or {}
    bars = stock.get("kline") or []

    layers = None
    if with_layers:
        try:
            from kagent.live.openkph_source import fetch_flow_layers

            layers = fetch_flow_layers(str(stock.get("code") or ""))
        except Exception:  # noqa: BLE001 - 三层数据失败必须降级，不影响主分析
            layers = None

    return FlowContext(
        flow=classify_flow(quote, flow, bars, layers=layers),
        position=classify_position(_f(quote.get("chg"))),
    )


__all__ = [
    "FLOW_MODES",
    "FlowContext",
    "FlowResult",
    "POSITION_WINDOWS",
    "PositionResult",
    "analyze_flow",
    "classify_flow",
    "classify_position",
]