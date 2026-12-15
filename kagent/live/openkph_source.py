"""openkph 数据接入（补齐三层资金数据）。

方法论来源：``.hermes/skills/finance/deep-order-analysis`` 的**三层翻译**：
    Layer1 bsvolume   — 分时总买总卖（多空力量对比）
    Layer2 dadan_trend — 分时大单净额（主力资金方向，最核心）
    Layer3 weituo_detail — 大单委托明细（对倒/明卖暗买识别）

在 v2.0 之前，Kagent 只有 opentdx，拿不到这三层，事实表里一直诚实标注着
"资金层数据缺口"。本模块把缺口补上。

## 三条可靠性纪律（来自 references/openkph-data-reliability.md）

1. **只接历史/统计类接口**，绝不接 openkph 的竞价/板块实时排行
   （实测偏差可达 13%，用于盘前决策会出事）；
2. 本模块只用 **HTTP 接口**（``connect_socket=False``），不需要 socket 鉴权
   ——实测四个接口 0.1~0.3s 全部可用，socket 反而引入握手与鉴权风险；
3. **openkph 不可用时必须降级**：返回 ``available=False`` + 原因，
   事实表继续按"数据缺口"呈现，绝不能让主链路因此失败。

## 为什么不用 pip 安装 openkph

它的依赖是 ``protobuf>=7`` / ``fastmcp>=3`` / ``PySocks``，而 Kagent 只用 HTTP，
不需要 socket（那三个依赖主要为 socket 与 MCP server 服务）。
强行安装会给 Kagent 引入一个可能有版本冲突的重依赖树。
所以这里按**路径加载**，并把路径做成可配置（``OPENKPH_SRC`` 环境变量）。
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any

# openkph 源码位置：优先 ``OPENKPH_SRC`` 环境变量；否则在仓库同级目录里找。
# ⚠️ 不要把某个人的绝对路径写死在这里——既泄露目录结构，换台机器也必然失效。
_ROOT = Path(__file__).resolve().parents[2]
_CANDIDATES = (
    _ROOT.parent / "tickflow-stock-panel" / "backend" / "openkph" / "src",
    Path.home() / "openkph" / "src",
)


def _src_path() -> str:
    env = os.environ.get("OPENKPH_SRC")
    if env:
        return env
    for c in _CANDIDATES:
        try:
            if c.exists():
                return str(c)
        except OSError:
            continue
    return str(_CANDIDATES[0])

_LOCK = threading.RLock()
_client: Any = None
_client_error = ""
_client_ts = 0.0
CLIENT_TTL_S = 300.0        # 客户端重建周期（复用连接，避免每次新建 http 会话）

# 降级冷却：失败后这段时间内不再尝试，避免每次分析都卡在超时上
_FAIL_COOLDOWN_S = 60.0
_last_fail_ts = 0.0
_last_fail_reason = ""



def _import_openkph():
    """按路径加载 openkph（不依赖 pip 安装）。"""
    src = _src_path()
    if src and src not in sys.path:
        sys.path.insert(0, src)
    import openkph  # noqa: PLC0415 - 延迟导入，openkph 不存在时主链路不受影响

    return openkph


def get_client(timeout: float = 12.0):
    """取（或重建）KPHClient。失败返回 None，并在冷却期内快速失败。"""
    global _client, _client_error, _client_ts, _last_fail_ts, _last_fail_reason

    now = time.time()
    with _LOCK:
        if _client is not None and now - _client_ts < CLIENT_TTL_S:
            return _client
        # 冷却期内直接返回失败，不再尝试
        if _client is None and _last_fail_ts and now - _last_fail_ts < _FAIL_COOLDOWN_S:
            return None
        try:
            openkph = _import_openkph()
            # connect_socket=False：只用 HTTP，不需要 socket 鉴权与心跳
            _client = openkph.KPHClient(connect_socket=False, timeout=timeout)
            _client_ts = now
            _client_error = ""
            return _client
        except Exception as exc:  # noqa: BLE001 - 任何失败都降级
            _client = None
            _client_error = f"{type(exc).__name__}: {exc}"
            _last_fail_ts = now
            _last_fail_reason = _client_error
            from kagent.runtime import faults

            faults.record("openkph.client", exc, kind="degraded")
            return None


def reset_client() -> None:
    """测试用：清空客户端与冷却状态。"""
    global _client, _client_error, _client_ts, _last_fail_ts, _last_fail_reason
    with _LOCK:
        _client = None
        _client_error = ""
        _client_ts = 0.0
        _last_fail_ts = 0.0
        _last_fail_reason = ""


def available() -> tuple[bool, str]:
    """openkph 是否可用（供事实表决定是否标注数据缺口）。"""
    if get_client() is not None:
        return True, ""
    return False, _client_error or _last_fail_reason or "openkph 不可用"


# ---------------------------------------------------------------- 三层数据


@dataclass
class DadanPoint:
    time: str
    amount: int          # 大单净额（元，累计增量）


@dataclass
class BsPoint:
    time: str
    buy_amount: int
    sell_amount: int


@dataclass
class WeituoItem:
    time: str
    price: float
    amount: float
    direction: int       # 1=买 2=卖
    cancelled: bool


@dataclass
class FlowLayers:
    """三层资金数据 + 推导出的资金意图模式。"""

    available: bool = False
    reason: str = ""
    dadan: list[DadanPoint] = field(default_factory=list)
    bs: list[BsPoint] = field(default_factory=list)
    weituo: list[WeituoItem] = field(default_factory=list)
    duidao_total: float = 0.0
    # 推导
    mode: str = ""               # 见 FLOW_PATTERN_LABEL
    net_now: float = 0.0         # 当前累计大单净额
    net_peak: float = 0.0
    net_trough: float = 0.0
    buy_sell_ratio: float = 0.0  # 买额/卖额
    big_buy: int = 0             # 大单买入笔数
    big_sell: int = 0            # 大单卖出笔数
    cancelled_ratio: float = 0.0 # 撤单占比
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available, "reason": self.reason, "mode": self.mode,
            "net_now": round(self.net_now / 1e4, 1), "net_peak": round(self.net_peak / 1e4, 1),
            "net_trough": round(self.net_trough / 1e4, 1),
            "buy_sell_ratio": round(self.buy_sell_ratio, 2),
            "big_buy": self.big_buy, "big_sell": self.big_sell,
            "cancelled_ratio": round(self.cancelled_ratio, 3),
            "duidao_total_yi": round(self.duidao_total / 1e8, 2),
            "points": len(self.dadan), "note": self.note,
        }


# 大单净额的四种经典模式（deep-order-analysis Layer2）
FLOW_PATTERN_LABEL = {
    "pure_inflow": "💎 纯流入无逆转（最强：主力坚定做多）",
    "refill": "🟢 流出→回补（主力先砸后买，反转信号）",
    "reversal": "🔴 流入→逆转流出（主力先拉后出，诱多出货）",
    "pure_outflow": "⚫ 持续流出不休（最弱：主力持续抛售）",
    "flat": "资金中性（净额在零轴附近震荡）",
    "unknown": "数据不足",
}


def classify_dadan(points: list[DadanPoint]) -> tuple[str, float, float, float]:
    """按「先正后负 / 先负后正 / 全程单向」分类大单净额走势。

    返回 (mode, net_now, net_peak, net_trough)。

    这是 deep-order-analysis 的核心判据：
    - 全程流入而且不回头 → 最强；
    - 先负后正 → 反转（主力先砸后买）；
    - 先正后负 → 诱多出货（最危险）；
    - 全程负 → 最弱。
    """
    if not points:
        return "unknown", 0.0, 0.0, 0.0
    vals = [p.amount for p in points]
    now = float(vals[-1])
    peak, trough = float(max(vals)), float(min(vals))
    pos_seen = any(v > 0 for v in vals)
    neg_seen = any(v < 0 for v in vals)

    if not pos_seen and not neg_seen:
        return "flat", now, peak, trough
    if pos_seen and not neg_seen:
        return "pure_inflow", now, peak, trough
    if neg_seen and not pos_seen:
        return "pure_outflow", now, peak, trough

    # 两种都出现过：看**先后顺序**
    first_pos = next((i for i, v in enumerate(vals) if v > 0), None)
    first_neg = next((i for i, v in enumerate(vals) if v < 0), None)
    if first_pos is not None and first_neg is not None:
        if first_neg < first_pos and now > 0:
            # 先流出 → 后回补，且当前为正
            if now >= peak * 0.5:
                return "refill", now, peak, trough
            return "refill", now, peak, trough
        if first_pos < first_neg and now <= 0:
            return "reversal", now, peak, trough
        # 先正后负但当前仍为正：先拉后出，但还没翻负
        if first_pos < first_neg:
            return "reversal", now, peak, trough
    return "flat", now, peak, trough


def fetch_flow_layers(stock_id: str, timeout: float = 12.0) -> FlowLayers:
    """拉取三层资金数据。**永不抛异常**——失败返回 available=False。"""
    client = get_client(timeout=timeout)
    if client is None:
        ok, why = available()
        return FlowLayers(available=False, reason=why)

    sid = str(stock_id or "").strip()
    if len(sid) != 6:
        return FlowLayers(available=False, reason="股票代码非法")

    out = FlowLayers(available=True)
    errors: list[str] = []

    # Layer2：大单净额（最核心，先拉）
    try:
        raw = client.get_stock_dadan_trend(sid) or []
        out.dadan = [DadanPoint(time=str(x.time), amount=int(x.amount)) for x in raw]
    except Exception as exc:  # noqa: BLE001
        errors.append(f"dadan_trend: {type(exc).__name__}")

    # Layer1：分时总买总卖
    try:
        raw = client.get_stock_bsvolume(sid) or []
        out.bs = [BsPoint(time=str(x.time), buy_amount=int(x.buy_amount),
                          sell_amount=int(x.sell_amount)) for x in raw]
    except Exception as exc:  # noqa: BLE001
        errors.append(f"bsvolume: {type(exc).__name__}")

    # Layer3：大单委托明细
    try:
        raw = client.get_stock_weituo_detail(sid) or []
        out.weituo = [WeituoItem(time=str(x.time), price=float(x.price),
                                 amount=float(x.amount), direction=int(x.direction),
                                 cancelled=bool(x.cancelled)) for x in raw]
    except Exception as exc:  # noqa: BLE001
        errors.append(f"weituo_detail: {type(exc).__name__}")

    # 对倒检测（辅助：识别主力自买自卖）
    try:
        _, items = client.get_stock_duidao(sid)
        out.duidao_total = float(sum(getattr(x, "amount", 0) for x in (items or [])))
    except Exception as exc:  # noqa: BLE001 - 对倒是加分项，失败不影响主数据
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.openkph_source:284', exc, kind="degraded")

    if errors and not out.dadan and not out.bs and not out.weituo:
        return FlowLayers(available=False, reason="；".join(errors))

    # ---- 推导 ----
    out.mode, out.net_now, out.net_peak, out.net_trough = classify_dadan(out.dadan)

    if out.bs:
        buy = sum(p.buy_amount for p in out.bs)
        sell = sum(p.sell_amount for p in out.bs)
        out.buy_sell_ratio = (buy / sell) if sell else 0.0

    if out.weituo:
        out.big_buy = sum(1 for w in out.weituo if w.direction == 1 and not w.cancelled)
        out.big_sell = sum(1 for w in out.weituo if w.direction == 2 and not w.cancelled)
        total = len(out.weituo)
        out.cancelled_ratio = sum(1 for w in out.weituo if w.cancelled) / total if total else 0.0

    if errors:
        out.note = "部分数据缺失：" + "；".join(errors)
    return out


__all__ = [
    "FLOW_PATTERN_LABEL",
    "BsPoint",
    "DadanPoint",
    "FlowLayers",
    "WeituoItem",
    "available",
    "classify_dadan",
    "fetch_flow_layers",
    "get_client",
    "reset_client",
]
