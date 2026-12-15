"""规则库：P2 批次 18 条（QUANT_SPEC §10）。

规则 1, 2, 5, 6, 7, 8, 9, 10, 12, 16, 19, 20, 21, 24, 25, 26, 27, 38。

## 铁律

- 每条规则是**纯函数**：输入 :class:`IvVector`，输出 :class:`Fired` 或 ``None``；
- **不出买卖信号**，只出「偏多候选 / 偏空候选 / 中性」+ 确认/否证条件；
- 阈值**全部**来自 `config/thresholds.yaml`，代码里不写字面数字（DEC-21）；
- 数据不足（``pending_missing``）时，除「记录类」规则外一律不触发（D3）。

## 证据等级（decisions.yaml EV-1）

- ``O``：一个完整区间已收盘可证；
- ``O1``：需第二个同向区间；
- ``M1``：只做形态记录；
- ``M2``：区间内脉冲级，仅排序用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from .config import THRESHOLDS_YAML, _load_yaml
from .features import IvVector


@dataclass
class Fired:
    """一次规则触发。"""

    rule_id: str
    rule_name: str
    direction: str                       # bullish | bearish | neutral | faking
    strength: float                      # 0..1
    evidence_level: str                  # O | O1 | M1 | M2
    basis: str = ""
    # 确认/否证条件。落库与展示都按**列表**用（``list(h.confirm or [])``），
    # 所以这里是 list[str]：曾经 rule_07 传的是裸字符串，摊平后变成
    # ``["放","量",...]`` 这样被拆散的字符数组，界面上根本读不成句。
    falsify: list[str] = field(default_factory=list)
    confirm: list[str] = field(default_factory=list)


RuleFn = Callable[[IvVector, "Thresholds"], Fired | None]


@dataclass(frozen=True)
class Thresholds:
    """规则阈值（从 thresholds.yaml 提取出的扁平结构）。"""

    z_vol_up: float = 1.5          # 「放量」的 z 下限
    z_vol_up_strong: float = 2.0
    z_vol_up_huge: float = 2.5
    z_vol_down: float = -0.8       # 「缩量」的 z 上限
    z_super: float = 2.0
    pctl_vol_up_min: float = 0.6
    pctl_vol_down_max: float = 0.4
    pctl_low_max: float = 0.05     # 极致地量
    shadow_long: float = 0.5
    shadow_flat: float = 0.1
    body_doji: float = 0.2
    body_long: float = 0.6
    close_strong: float = 0.7
    close_weak: float = 0.3
    stagnation_ret: float = 0.15
    roundtrip_ret: float = 0.05    # 对倒：|iv_ret| < 5%


def load_thresholds() -> Thresholds:
    """从 ``config/thresholds.yaml`` 读出规则所需阈值（唯一来源）。"""
    th = _load_yaml(THRESHOLDS_YAML)
    vol = th.get("volume") or {}
    defs = vol.get("definitions") or {}
    px = th.get("price") or {}
    bands = vol.get("z_bands") or {}

    def _num(d, *keys, default):
        cur = d
        for k in keys:
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        try:
            return float(cur)
        except (TypeError, ValueError):
            return default

    return Thresholds(
        z_vol_up=_num(defs, "放量", "z_min", default=1.5),
        z_vol_up_strong=_num(defs, "超放量", "z_min", default=2.0),
        z_vol_up_huge=_num(defs, "巨量", "z_min", default=2.5),
        z_vol_down=_num(defs, "缩量", "z_max", default=-0.8),
        z_super=_num(bands, "super", "z_min", default=2.0),
        pctl_vol_up_min=_num(defs, "放量", "pctl_min", default=0.6),
        pctl_vol_down_max=_num(defs, "缩量", "pctl_max", default=0.4),
        pctl_low_max=_num(bands, "extremely_low", "pctl_max", default=0.05),
        shadow_long=_num(px, "shadow_long_min", default=0.5),
        shadow_flat=_num(px, "shadow_flat_max", default=0.1),
        body_doji=_num(px, "body_doji_max", default=0.2),
        body_long=_num(px, "body_long_min", default=0.6),
        close_strong=_num(px, "close_pos_strong_min", default=0.7),
        close_weak=_num(px, "close_pos_weak_max", default=0.3),
        stagnation_ret=_num(px, "stagnation_ret_over_range", default=0.15),
    )


# ───────────────────────── 工具 ─────────────────────────
def _ready(v: IvVector) -> bool:
    """数据完整性门：量能与价格都必须可用。"""
    return not v.vol.pending_missing and np.isfinite(v.px.iv_ret)


def _z(v: IvVector) -> float:
    return v.vol.z_pts


def _is_vol_up(v: IvVector, th: Thresholds, strong: bool = False) -> bool:
    z = _z(v)
    if not np.isfinite(z):
        return False
    thr = th.z_vol_up_strong if strong else th.z_vol_up
    return z >= thr


def _is_vol_down(v: IvVector, th: Thresholds) -> bool:
    z = _z(v)
    return np.isfinite(z) and z <= th.z_vol_down


def _up(v: IvVector) -> bool:
    return np.isfinite(v.px.iv_ret) and v.px.iv_ret > 0


def _down(v: IvVector) -> bool:
    return np.isfinite(v.px.iv_ret) and v.px.iv_ret < 0


def _strong_close(v: IvVector, th: Thresholds) -> bool:
    return np.isfinite(v.px.close_pos) and v.px.close_pos >= th.close_strong


def _weak_close(v: IvVector, th: Thresholds) -> bool:
    return np.isfinite(v.px.close_pos) and v.px.close_pos <= th.close_weak


# ───────────────────────── 规则实现 ─────────────────────────
def rule_01(v: IvVector, th: Thresholds) -> Fired | None:
    """1★ 缩量下跌：买盘缺失或抛压衰竭，**必须由位置区分**。"""
    if not _ready(v) or not _down(v) or not _is_vol_down(v, th):
        return None
    if v.ctx.position == "low":
        return Fired("1★", "缩量下跌", "bullish", 0.45, "O1",
                     basis="低位缩量下跌，抛压衰竭候选（需放量阳线确认）",
                     confirm=["后验区间 z>0.8 且 iv_ret>0"],
                     falsify=["后区间 z>2 且 close<L_iv"])
    if v.ctx.position == "high":
        return Fired("1★", "缩量下跌", "bearish", 0.4, "O1",
                     basis="高位缩量下跌，买盘不足",
                     confirm=["缩量阴跌破关键位"],
                     falsify=["缩量后放量止跌收回"])
    return Fired("1★", "缩量下跌", "neutral", 0.25, "M1",
                 basis="中位缩量下跌，方向不预设（需位置与后续确认）")


def rule_02(v: IvVector, th: Thresholds) -> Fired | None:
    """2★ 放量下跌：**按收盘位置而非位置标签定性**（2b 分支，不单列编号）。"""
    if not _ready(v) or not _down(v) or not _is_vol_up(v, th, strong=True):
        return None
    if _weak_close(v, th):
        strength = 0.6 if v.ctx.position == "high" else 0.45
        return Fired("2★", "放量下跌", "bearish", strength, "O1",
                     basis="放量下跌且收盘在区间低位，出逃",
                     confirm=["后区间 close < L_iv"],
                     falsify=["后区间收复 C_iv 且 z>0.8"])
    if np.isfinite(v.px.lower_shadow) and v.px.lower_shadow >= th.shadow_long:
        # 长下影 + 收盘不在低位 = 剧烈抵抗失败 / 恐慌承接；高位低位通用但回退 1 级
        return Fired("2★", "放量下跌", "bullish", 0.35, "M1",
                     basis="放量下跌但长下影收回，恐慌承接候选（证据回退 1 级）",
                     confirm=["次日缩量回踩不破低"],
                     falsify=["次日放量破低"])
    return Fired("2★", "放量下跌", "bearish", 0.35, "M1",
                 basis="放量下跌，收盘居中，需次日确认",
                 confirm=["收盘破位、次日弱反抽"],
                 falsify=["长下影收回并次日放量收复"])


def rule_05(v: IvVector, th: Thresholds) -> Fired | None:
    """5★ 放量上涨：低位偏抢筹，高位巨量滞涨偏派发（**不可单义**）。"""
    if not _ready(v) or not _up(v) or not _is_vol_up(v, th):
        return None
    if v.ctx.position == "high" and (
        (np.isfinite(v.px.upper_shadow) and v.px.upper_shadow > th.shadow_long)
        or (np.isfinite(v.px.close_pos) and v.px.close_pos < th.close_weak)
    ):
        return Fired("5★", "放量上涨", "bearish", 0.5, "O1",
                     basis="高位放量上涨但长上影/收盘走弱，派发嫌疑",
                     confirm=["缩量回踩不破偏抢筹", "巨量滞涨长上影偏派发"],
                     falsify=["回踩放量破位"])
    if v.ctx.position in ("low", "mid") and _strong_close(v, th):
        return Fired("5★", "放量上涨", "bullish", 0.5, "O1",
                     basis="低位/中位放量上涨且收盘在区间高位，抢筹候选",
                     confirm=["突破后缩量回踩不破"],
                     falsify=["z>1.5 且 close<L_iv"])
    return Fired("5★", "放量上涨", "neutral", 0.3, "M1",
                 basis="放量上涨但结构不明，需回踩确认")


def rule_06(v: IvVector, th: Thresholds) -> Fired | None:
    """6★ 缩量上涨：低位偏锁仓，高位缩量加速警惕无量空涨。"""
    if not _ready(v) or not _up(v) or not _is_vol_down(v, th):
        return None
    if v.ctx.position == "high" and v.ctx.phase == "late":
        return Fired("6★", "缩量上涨", "bearish", 0.4, "O1",
                     basis="高位缩量上涨且处趋势末段，无量空涨警惕",
                     confirm=["放量滞涨/长上影"],
                     falsify=["缩量后放量补涨回落"])
    if v.ctx.position == "low":
        return Fired("6★", "缩量上涨", "bullish", 0.35, "M1",
                     basis="低位缩量上涨，锁仓/惜售候选",
                     confirm=["放量突破且回踩稳"],
                     falsify=["放量滞涨/长上影回落"])
    return None


def rule_07(v: IvVector, th: Thresholds) -> Fired | None:
    """7★ 放量上涨后缩量回落 → **健康回踩**（需要前序区间）。"""
    prev = v.__dict__.get("prev")
    if prev is None or not _ready(v) or not _ready(prev):
        return None
    if not (_is_vol_down(v, th) and _down(v)):
        return None
    if not (_is_vol_up(prev, th) and _up(prev)):
        return None
    if np.isfinite(v.px.close) and np.isfinite(prev.px.low) and v.px.close < prev.px.low:
        return Fired("7★", "放量上涨后缩量回落", "bearish", 0.5, "O1",
                     basis="缩量回踩但已跌破前一根放量阳线低点，突破失败",
                     falsify=["放量跌破放量阳线实体"])
    return Fired("7★", "放量上涨后缩量回落", "bullish", 0.45, "O1",
                 basis="放量上涨后缩量回落，健康回踩候选",
                 confirm=["缩量回踩支撑后放量再上"],
                 falsify=["放量跌破放量阳线实体"])


def rule_08(v: IvVector, th: Thresholds) -> Fired | None:
    """8★ 缩量上涨后放量回落：高位诱多派发，低位防洗盘。"""
    prev = v.__dict__.get("prev")
    if prev is None or not _ready(v) or not _ready(prev):
        return None
    if not (_is_vol_up(v, th, strong=True) and _down(v)):
        return None
    if not (_is_vol_down(prev, th) and _up(prev)):
        return None
    if v.ctx.position == "high":
        return Fired("8★", "缩量上涨后放量回落", "bearish", 0.55, "O1",
                     basis="高位缩量上涨后放量回落，诱多派发候选",
                     confirm=["放量跌破关键位且反抽无量"],
                     falsify=["放量急跌后快速缩量收回"])
    if np.isfinite(v.px.lower_shadow) and v.px.lower_shadow > th.shadow_long:
        return Fired("8★", "缩量上涨后放量回落", "bullish", 0.3, "M1",
                     basis="低位放量急跌但长下影，防洗盘（先防风险）",
                     falsify=["成交后快速缩量收回"])
    return None


def rule_09(v: IvVector, th: Thresholds) -> Fired | None:
    """9 低位缩量止跌：抛压衰竭候选（**唯一门控 low**）。"""
    if v.ctx.position != "low" or not _ready(v):
        return None
    if _down(v) and _is_vol_down(v, th) and _strong_close(v, th):
        return Fired("9", "低位缩量止跌", "bullish", 0.4, "O1",
                     basis="低位缩量下跌但收盘收回，抛压衰竭候选",
                     confirm=["放量阳线收复"],
                     falsify=["缩量后破位"])
    return None


def rule_10(v: IvVector, th: Thresholds) -> Fired | None:
    """10 低位放量止跌：承接增强候选。"""
    if v.ctx.position != "low" or not _ready(v):
        return None
    if _is_vol_up(v, th, strong=True) and _down(v) and \
            np.isfinite(v.px.lower_shadow) and v.px.lower_shadow >= th.shadow_long:
        return Fired("10", "低位放量止跌", "bullish", 0.45, "O1",
                     basis="低位放量下跌但长下影收回，承接增强",
                     confirm=["次日缩量回踩不破低"],
                     falsify=["次日放量破低"])
    return None


def rule_12(v: IvVector, th: Thresholds) -> Fired | None:
    """12 高位放量滞涨：派发嫌疑。"""
    if v.ctx.position != "high" or not _ready(v):
        return None
    if not _is_vol_up(v, th):
        return None
    if np.isfinite(v.px.range_pct) and np.isfinite(v.px.iv_ret):
        if abs(v.px.iv_ret) < th.stagnation_ret * max(v.px.range_pct, 1e-9):
            return Fired("12", "高位放量滞涨", "bearish", 0.5, "O1",
                         basis="高位放量但价格几乎不动，派发嫌疑",
                         confirm=["放量跌破区间低点"],
                         falsify=["缩量回踩后放量突破"])
    return None


def rule_16(v: IvVector, th: Thresholds) -> Fired | None:
    """16 放量突破后缩量回踩不破 → 有效突破候选。"""
    if not _ready(v) or not _is_vol_down(v, th) or not _down(v):
        return None
    if v.ctx.position not in ("low", "mid"):
        return None
    if _strong_close(v, th):
        return Fired("16", "放量突破后缩量回踩", "bullish", 0.4, "O1",
                     basis="缩量回踩但收在区间高位，有效突破候选",
                     confirm=["回踩后放量再上"],
                     falsify=["回踩放量跌破关键位"])
    return None


def rule_19(v: IvVector, th: Thresholds) -> Fired | None:
    """19 放量不涨：压力大 / 出货嫌疑。"""
    if not _ready(v) or not _is_vol_up(v, th):
        return None
    if np.isfinite(v.px.iv_ret) and abs(v.px.iv_ret) < th.roundtrip_ret:
        return Fired("19", "放量不涨", "bearish", 0.45, "O1",
                     basis="放量但价格几乎不涨，压力大/出货嫌疑",
                     confirm=["跌破放量区"],
                     falsify=["缩量回踩后放量突破"])
    return None


def rule_20(v: IvVector, th: Thresholds) -> Fired | None:
    """20 缩量不跌：惜售 / 控盘候选。"""
    if not _ready(v) or not _is_vol_down(v, th):
        return None
    if np.isfinite(v.px.iv_ret) and abs(v.px.iv_ret) < th.roundtrip_ret and _strong_close(v, th):
        return Fired("20", "缩量不跌", "bullish", 0.35, "M1",
                     basis="缩量且价格抗跌、收在高位，惜售/控盘候选",
                     confirm=["放量向上"],
                     falsify=["放量跌破支撑"])
    return None


def rule_21(v: IvVector, th: Thresholds) -> Fired | None:
    """21 放量不跌：承接增强候选。"""
    if not _ready(v) or not _is_vol_up(v, th, strong=True):
        return None
    if np.isfinite(v.px.iv_ret) and abs(v.px.iv_ret) < th.roundtrip_ret and _strong_close(v, th):
        return Fired("21", "放量不跌", "bullish", 0.4, "O1",
                     basis="放量但价格抗跌，承接增强候选",
                     confirm=["放量阳线突破"],
                     falsify=["放量后破位"])
    return None


def rule_24(v: IvVector, th: Thresholds) -> Fired | None:
    """24 价新高量不新高：顶背离嫌疑（需要滚动区间窗口）。"""
    win = v.__dict__.get("window")
    if not win or len(win) < 3 or not _ready(v):
        return None
    closes = [w.px.close for w in win if np.isfinite(w.px.close)]
    zs = [w.vol.z_pts for w in win if np.isfinite(w.vol.z_pts)]
    if len(closes) < 3 or len(zs) < 3:
        return None
    if closes[-1] >= max(closes[:-1]) and zs[-1] < max(zs[:-1]):
        return Fired("24", "价新高量不新高", "bearish", 0.4, "M1",
                     basis="价格创新高但量能未同步新高，顶背离嫌疑",
                     confirm=["放量破位"],
                     falsify=["放量突破新高"])
    return None


def rule_25(v: IvVector, th: Thresholds) -> Fired | None:
    """25 价新低量不新低：底背离候选。"""
    win = v.__dict__.get("window")
    if not win or len(win) < 3 or not _ready(v):
        return None
    closes = [w.px.close for w in win if np.isfinite(w.px.close)]
    zs = [w.vol.z_pts for w in win if np.isfinite(w.vol.z_pts)]
    if len(closes) < 3 or len(zs) < 3:
        return None
    if closes[-1] <= min(closes[:-1]) and zs[-1] > min(zs[:-1]):
        return Fired("25", "价新低量不新低", "bullish", 0.35, "M1",
                     basis="价格创新低但量能已不新低，底背离候选",
                     confirm=["放量收复"],
                     falsify=["缩量后继续放量新低"])
    return None


def rule_26(v: IvVector, th: Thresholds) -> Fired | None:
    """26 下跌趋势放量反弹不过均线 → 反抽。"""
    if not _ready(v) or v.ctx.trend != "down":
        return None
    if _is_vol_up(v, th) and _up(v) and not _strong_close(v, th):
        return Fired("26", "下跌趋势放量反弹", "bearish", 0.4, "M1",
                     basis="下跌趋势中放量反弹但收盘不强，反抽",
                     confirm=["不过均线再回落"],
                     falsify=["放量突破均线并站稳"])
    return None


def rule_27(v: IvVector, th: Thresholds) -> Fired | None:
    """27 上涨趋势缩量回调至支撑 → 正常回踩。"""
    if not _ready(v) or v.ctx.trend != "up":
        return None
    if _is_vol_down(v, th) and _down(v) and not _weak_close(v, th):
        return Fired("27", "上涨趋势缩量回调", "bullish", 0.35, "M1",
                     basis="上涨趋势中缩量回调，正常回踩",
                     confirm=["支撑止跌放量"],
                     falsify=["放量跌破支撑"])
    return None


def rule_38(v: IvVector, th: Thresholds) -> Fired | None:
    """38 对倒量：放量但价格几乎不动、实体极小。"""
    if not _ready(v) or not _is_vol_up(v, th, strong=True):
        return None
    if np.isfinite(v.px.iv_ret) and abs(v.px.iv_ret) < th.roundtrip_ret and \
            np.isfinite(v.px.body_ratio) and v.px.body_ratio < th.body_doji:
        return Fired("38", "对倒量", "neutral", 0.3, "M2",
                     basis="放量但价格滞涨且实体极小，对倒嫌疑（需盘口辅助）")


# ───────────────────────── 注册表 ─────────────────────────
P2_RULES: list[RuleFn] = [
    rule_01, rule_02, rule_05, rule_06, rule_07, rule_08, rule_09, rule_10,
    rule_12, rule_16, rule_19, rule_20, rule_21, rule_24, rule_25, rule_26,
    rule_27, rule_38,
]

RULE_NAMES = {
    "1★": "缩量下跌", "2★": "放量下跌", "5★": "放量上涨", "6★": "缩量上涨",
    "7★": "放量上涨后缩量回落", "8★": "缩量上涨后放量回落",
    "9": "低位缩量止跌", "10": "低位放量止跌", "12": "高位放量滞涨",
    "16": "放量突破后缩量回踩", "19": "放量不涨", "20": "缩量不跌",
    "21": "放量不跌", "24": "价新高量不新高", "25": "价新低量不新低",
    "26": "下跌趋势放量反弹", "27": "上涨趋势缩量回调", "38": "对倒量",
}


def evaluate(v: IvVector, th: Thresholds | None = None) -> list[Fired]:
    """对单个标的的单个区间触发全部 P2 规则。**不做互斥消解**（那是状态机的事）。"""
    th = th or load_thresholds()
    out: list[Fired] = []
    for fn in P2_RULES:
        try:
            fired = fn(v, th)
        except Exception as exc:  # noqa: BLE001 - 单条规则异常不得中断整批
            from kagent.runtime import faults as _faults
            _faults.record('silent.scanner_core.rules:451', exc, kind="degraded")
            continue
        if fired is not None:
            out.append(fired)
    return out


def gate_chain(v: IvVector) -> str:
    """门控链（SPEC §4.3）：返回拦截原因；空字符串表示放行。

    只实现前 5 道（数据 / 可交易 / 语境 / 价格可用 / 子段），
    连携武装与噪声门由调用方结合横截面判定。
    """
    if v.illiquid:
        return "illiquid"
    if v.vol.pending_missing:
        return "pending_missing"
    if not np.isfinite(v.px.iv_ret):
        return "price_missing"
    if not v.ctx.ctx_ok:
        return "context_missing"
    return ""


__all__ = [
    "Fired", "Thresholds", "load_thresholds", "evaluate", "gate_chain",
    "P2_RULES", "RULE_NAMES",
    "rule_01", "rule_02", "rule_05", "rule_06", "rule_07", "rule_08",
    "rule_09", "rule_10", "rule_12", "rule_16", "rule_19", "rule_20",
    "rule_21", "rule_24", "rule_25", "rule_26", "rule_27", "rule_38",
]
