
"""真实行情服务（本机 opentdxd C++ 服务，经 opentdx Socket 客户端解析）。

职责：
- 拉取全 A 快照 / 指数 / 板块 / 龙头 / 个股（K 线、分时、资金、所属板块）；
- 归一化为 UI v2 契约（数字带单位、口径与质量标记）；
- 磁盘缓存（离线/降级可用），TTL 控制实时刷新；
- 派生筹码分布（见 ``chips.py``）。

红线（plan §1.2 / §16）：本模块只做**数据**，不做判断；判断在 ``judgements.py``。
所有输出带 ``source`` / ``collected_at`` / ``quality`` / ``derived``。
"""
from __future__ import annotations

import logging

# 快照结构版本：**任何改变快照字段布局的改动都要 +1**。
# 磁盘缓存会记录该版本，不匹配时自动丢弃并重建（见 _read_disk）。
#   1 -> 2：theme_lines 增加 concept/members/kind/heat/primary 等字段
#   2 -> 3：breadth 增加 fail_limit / fail_rate / touched_limit；
#           leaders 增加 is_limit_up / boards / first_seal（观察池角色判定所需）
#   3 -> 4：rows / _candidates 增加 chg_5d / chg_20d（selection 的追高过滤与位置分
#           需要；此前 live 里恒为 None，规则实际没上线）
SNAPSHOT_SCHEMA = 4

log = logging.getLogger(__name__)

import json
import re
import threading
import time

CONCEPT_TIMEOUT_S = 8.0
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, ClassVar

import opentdx
from opentdx import ADJUST, BOARD_TYPE, MARKET, PERIOD

from kagent.live import pool_store
from kagent.live import cache_policy as _TTL
from kagent.live.chips import chip_distribution

from kagent.paths import data_root
CACHE_DIR = data_root() / "cache" / "live"

# 风格切换需要跨快照的排名历史（按交易日隔离）
_SHIFT_HISTORY: dict[str, list[list[str]]] = {}
_SHIFT_LOCK = threading.RLock()


def _boards_for_limit_ups(client, rows: list[dict]) -> dict[str, int]:
    """连板数 ``{code: n}``（1=首板），只给今日涨停票算。

    **为什么抽成独立函数**：它原先长在 ``_theme_lines_block`` 里面，
    于是「观察池角色」拿不到连板数据 → 只能退回按成交额排「龙头」。
    抽出来之后题材线与观察池**同一口径**，不会各算一套（连板口径分叉曾
    导致「8天5板」被算成「全是首板」，见 ``regime_factors.max_streak`` 文档）。
    """
    from kagent.live import regime_factors as rf

    ups = [r for r in rows if r.get("is_limit_up")]
    boards: dict[str, int] = {}
    for r in ups[:120]:          # 上限保护，涨停池通常 <120
        code = str(r["code"])
        try:
            kl = client.stock_kline(market_of(code), code, PERIOD.DAILY,
                                    start=0, count=60)   # W3：15根会截断>14连板
        except Exception as exc:  # noqa: BLE001 - 单只失败不影响整体
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.service:68', exc, kind="degraded")
            continue
        closes = [float(k.get("close") or 0) for k in (kl or [])]
        if len(closes) < 2:
            continue
        n = rf.consecutive_limit_ups(closes, code, str(r.get("name") or ""))
        if n > 0:
            boards[code] = n     # 连板数：1 = 首板
    return boards


def _theme_lines_block(svc: "LiveMarketService", rows: list[dict], trade_date: str,
                       degrade_reasons: list[str],
                       concept_pool: list[dict] | None = None,
                       boards_by_code: dict[str, int] | None = None) -> dict:
    """题材线 + 风格切换（可选增强：失败一律降级，不影响快照主链路）。

    ## 为什么放在这一层

    - **连板数据**：角色判定（龙头 = 连板最高）需要它。这里复用
      ``regime_factors.consecutive_limit_ups`` —— 它的契约是**收盘价列表**，
      且 opentdx 的 ``stock_kline`` 返回**升序**。上一代 bug 正是这两处各错一次，
      导致连板恒为 0（见 tests/test_streak_and_limit_price.py）。
    - **风格切换**：需要跨快照的排名历史，所以在模块级按交易日累积。

    任何一步失败都返回 ``available=False`` + 原因，绝不让快照整体失败。
    """
    out: dict = {"available": False, "lines": [], "shift": None, "stats": {}}
    try:
        from kagent.live import style_shift, theme_lines_source

        # ① 连板：只给今日涨停票算（角色判定只需要它们）。
        #    快照侧若已算过就**复用**（避免同一批票请求两遍日 K）；
        #    没传就自己算，保证本函数单独调用时行为不变。
        boards: dict[str, int] = (
            boards_by_code if boards_by_code is not None
            else _boards_for_limit_ups(svc.client(), rows)
        )
        # 概念线在后台线程另走 refresh_concept_lines，没有 snapshot 的函数参数；
        # 把已经算好的全量连板登记给同一进程的 concept 构建复用（W3 同口径）。
        theme_lines_source.register_board_counts(trade_date, boards)

        # ② 题材线（provider=None：命名走 fallback，避免快照里调 LLM 拖慢首屏）
        #    先把涨停价登记给封板时间用（「先锋」判定依赖它），再建线。
        try:
            theme_lines_source.register_seal_prices(rows)
        except Exception as exc:  # noqa: BLE001 - 登记失败只影响先锋判定精度
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.service:113', exc, kind="degraded")
        data = theme_lines_source.build_lines(
            svc, rows, as_of=trade_date, boards_by_code=boards)
        market_lines = data.get("lines") or []
        for ln in market_lines:
            ln.setdefault("kind", "market")
        out["stats"] = data.get("stats") or {}

        # ③ 方案 A：概念内聚类（与判断天然对齐）。
        #     慢（冷启动 ~20s，之后走 _RET_CACHE），且属于增强项：
        #     任何失败都退回"只有市场线"，绝不影响快照。
        concept_lines: list[dict] = []
        # 复用快照里已经算好的概念清单（不要重新枚举全市场板块）
        hot = concept_pool or []
        if hot:
            # ⚠ 这个调用在 warm_live() 里，**端口开放前**执行。
            #   串行取数要 20s+，必须设硬超时，否则整个后端起不来。
            #   超时只是"这次没有概念线"，快照照常返回。
            try:
                # **只读缓存**：真正的聚类在后台线程里做（见 start_concept_warmer），
                # 这条路径在 warm_live() 里、端口开放前执行，绝不能等待取数。
                concept_lines, cstats = theme_lines_source.concept_lines_cached()
                out["concept_stats"] = cstats
                if not concept_lines and cstats.get("warming"):
                    out["concept_stats"]["note"] = "概念线预热中，稍后刷新自动带上"
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults

                faults.record("live.theme_lines.concept", exc, kind="read_failed")
                out["concept_stats"] = {"error": str(exc)[:120]}

        out["lines"] = concept_lines + market_lines
        # 概念线跨日摘要：落盘当日快照（同日只写一次），供次日对比与回看
        if concept_lines:
            try:
                from kagent.live import theme_lines_history

                theme_lines_history.save(trade_date, concept_lines)
            except Exception as exc:  # noqa: BLE001 - 归档失败不影响快照
                from kagent.runtime import faults as _faults
                _faults.record('silent.live.service:154', exc, kind="degraded")

        # ③ 风格切换：按交易日累积排名历史
        with _SHIFT_LOCK:
            hist = _SHIFT_HISTORY.setdefault(trade_date, [])
            names = [str(ln.get("name") or ln.get("line_id")) for ln in out["lines"][:8]]
            if names:
                # 同一时点重复计算时覆盖，避免把一次行情记成两个"脉冲"
                if hist and len(hist[-1]) >= 2 and hist[-1][:2] == names[:2]:
                    hist[-1] = names
                else:
                    hist.append(names)
                del hist[:-style_shift.MAX_SNAPSHOTS]
            stability = {str(ln.get("name") or ""): float(ln.get("stability") or 0)
                         for ln in out["lines"]}
            res = style_shift.detect_shift([list(h) for h in hist], stability)
            out["shift"] = res.to_dict()
        out["available"] = bool(out["lines"])
    except Exception as exc:  # noqa: BLE001 - 题材线失败不拖垮快照
        from kagent.runtime import faults

        faults.record("live.snapshot.theme_lines", exc, kind="degraded")
        degrade_reasons.append(f"题材线不可用({type(exc).__name__})")
        out["reason"] = f"{type(exc).__name__}: {exc}"
    return out


# ---------------------------------------------------------------- helpers

def market_of(code: str) -> MARKET:
    """资金/股票/ETF 统一市场判定；ETF 5xxxxx 归上交所、1xxxxx 归深交所。"""
    from kagent.data.api import market_of_code

    m = market_of_code(code)
    if m == "SH":
        return MARKET.SH
    if m == "BJ":
        return MARKET.BJ
    return MARKET.SZ


def bare_code(code: str) -> str:
    c = code.strip().upper()
    return c[2:] if c[:2] in ("SH", "SZ", "BJ") else c


def is_st(name: str) -> bool:
    n = (name or "").upper().replace(" ", "")
    return "ST" in n or "退" in n


def limit_pct(code: str, name: str) -> float:
    """涨跌停幅度（%）：主板 10、创业板/科创 20、北交所 30、ST 5。

    ⚠️ **ST 优先但分板**：ST 的 5% 限制只适用于主板（10cm）与创业板（20cm）——
    它们是「在原涨停幅上打对折」还是「固定 5%」要分清：
      · 主板 ST：5%（10% → 5%）
      · 创业板/科创板 ST/*ST：**仍按 20%**（交易所只对风险警示股票沿用板块涨停幅）
      · 北交所 ST：30%
    旧实现一律返回 5%，会把创业板/科创板 ST 股 +12% 这种「真实涨停（20cm）」
    或者任意「涨幅 > 5%」误判成涨停 —— 实测 2026-12-08 因此多算 14 家 ST 涨停。
    """
    c = bare_code(code)
    # 只有**主板**的 ST 收窄到 5%；创业板/科创板（20%）与北交所（30%）的 ST 沿用板块涨停幅
    # （交易所只对主板风险警示股票打对折）。旧实现一律返回 5%，
    # 会让科创板 ST 股 +12% 这类"未到 20% 涨停"被当成异常，或反向虚增涨停数。
    is_main = not c.startswith(("300", "301", "688", "689", "4", "8", "92"))
    if is_st(name):
        return 5.0 if is_main else limit_pct_strip_st(c)
    if c.startswith(("300", "301", "688", "689")):
        return 20.0
    if c.startswith(("4", "8", "92")):
        return 30.0
    return 10.0


def limit_pct_strip_st(code: str) -> float:
    """按板块给出涨停幅（忽略 ST 身份）——给"非主板 ST"复用。"""
    c = bare_code(code)
    if c.startswith(("300", "301", "688", "689")):
        return 20.0
    if c.startswith(("4", "8", "92")):
        return 30.0
    return 10.0


# 涨停价判定容差（元）：交易所价格四舍五入到分，留半分容差防浮点误差
_LIMIT_TOL = 0.005


def _limit_up_price(code: str, name: str, pre_close: float) -> float:
    """涨停价 = round(昨收 × (1 + 涨停幅), 2)，涨停幅用**真实**值（10/20/30/5）。"""
    pct = limit_pct(code, name) / 100.0
    return round(pre_close * (1 + pct), 2)


def _limit_down_price(code: str, name: str, pre_close: float) -> float:
    """跌停价 = round(昨收 × (1 - 涨停幅), 2)。"""
    pct = limit_pct(code, name) / 100.0
    return round(pre_close * (1 - pct), 2)


def _is_at_limit(close: float, limit_price: float) -> bool:
    """收盘价是否**正好**在涨停/跌停价上（容差半分）。

    ⚠️ 必须是「等于」不是「大于等于」：用 ``close >= limit_price`` 时，
    任何涨幅超过涨停幅的都会被判成涨停（例如 ST 股 +12% 远超 5% 涨停价，
    那不是涨停，而是"涨幅异常"——通常意味着涨停幅算错了或数据异常）。
    容差取 0.005 元：交易所价格四舍五入到分，留半分吸收浮点误差。
    """
    return abs(close - limit_price) <= _LIMIT_TOL


def _f(v: Any, default: float = 0.0) -> float:
    try:
        if v is None:
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _round(v: float, n: int = 2) -> float:
    return float(f"{v:.{n}f}")


# 候选池字段：**下游要用的每一列都必须在这里**。
#
# P0-3a 的教训：这里原先把键列表写死在构建快照的表达式里，"下游新增一个输入"
# 与"候选池跟着补列"两件事没有任何关联，于是 ``entry_setups`` 需要市值、
# 候选池却从来没有 ``mv_yi`` → 中军模板在生产里恒判「市值 0 亿」、24/24 全灭，
# 而所有单元测试都是绿的（它们自己造了含市值的行）。
#
# 所以：候选池只在这里组装；新增消费方时，先往列表里加字段，再加一条
# ``tests/test_candidate_pool_fields.py`` 形态的用例钉住。
_CANDIDATE_FIELDS = (
    "code", "name", "chg", "close", "pre_close", "open", "high", "low",
    "amount", "amount_yi", "vol_ratio", "turnover", "main_net",
    # 主力净流入（亿）：两个名字都带——下游模板读 ``main_net_yi``，历史代码读
    # ``main_net_amount``；只给 ``main_net``（元）会让「主力净流入 >0」恒假。
    "main_net_yi", "main_net_amount",
    # 市值：中军模板（市值 ≥30 亿）与题材线的资金归属都要用
    "mv_yi",
    # 涨停价（交易所口径）：模板判「已涨停 / 涨停后开板」与目标位都靠它。
    # 少了它，下游只能按昨收自算，而自算会踩两类已知坑（浮点截断、ST 幅度过时）。
    "limit_up_price",
    # 5 / 20 日涨跌幅（%）：selection 的 MAX_GAIN_5D 追高过滤与 position 打分要用。
    # 由 _build_snapshot 用 opentdx 批量报价的 CHANGE_5D_PCT / CHANGE_20D_PCT 填充；
    # 取不到时保留 None（调用方按「缺数据」处理，不编 0）。
    "chg_5d", "chg_20d",
)


def candidate_rows(rows: list[dict]) -> list[dict]:
    """把全 A 行裁成候选池（只保留下游需要的列，**含市值**）。

    与 ``_rows`` 同源同值；``snap["_candidates"]`` 是它的唯一出口。
    """
    return [{k: r[k] for k in _CANDIDATE_FIELDS if k in r} for r in (rows or [])]


def _chgnum(ix: dict | None) -> float | None:
    """指数的 chg；盘前无行情时为 None（**不要**当成 0 或 -100 参与计算）。"""
    if not ix:
        return None
    v = ix.get("chg")
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _norm_index_quotes(client) -> list[dict]:
    specs = [
        (MARKET.SH, "000001", "上证指数"),
        (MARKET.SZ, "399001", "深证成指"),
        (MARKET.SZ, "399006", "创业板指"),
        (MARKET.SH, "000688", "科创50"),
        (MARKET.SH, "000852", "中证1000"),
        (MARKET.SH, "000016", "上证50"),
    ]
    out = []
    for mk, code, name in specs:
        try:
            raw = client.stock_symbol_info(mk, code)
            info = raw[0] if isinstance(raw, list) and raw else (raw or {})
        except Exception:  # noqa: BLE001
            info = {}
        pre = _f(info.get("pre_close"))
        close = _f(info.get("close"))
        # 盘前（或该指数当日尚无撮合）时行情源给 close=0、pre_close 仍是昨收：
        # 直接算 (close/pre-1) 会得到 -100%，在盯盘台上一眼就是"市场崩了"。
        # 这里明确区分"没有行情"和"跌了 100%"，前端据此显示「待开盘」。
        no_quote = close <= 0
        out.append({
            "code": code,
            "name": name,
            "close": _round(close, 2),
            "pre_close": _round(pre, 2),
            "chg": None if no_quote else (_round((close / pre - 1) * 100, 2) if pre else 0.0),
            "no_quote": no_quote,
            "amount_yi": _round(_f(info.get("amount")) / 1e8, 1),
            "high": _round(_f(info.get("high")), 2),
            "low": _round(_f(info.get("low")), 2),
            "open": _round(_f(info.get("open")), 2),
        })
    return out


def _index_history(client, days: int = 40) -> dict[str, list[dict]]:
    specs = [
        (MARKET.SH, "000001", "sh"),
        (MARKET.SZ, "399001", "sz"),
        (MARKET.SZ, "399006", "cyb"),
        (MARKET.SH, "000688", "kc50"),
        (MARKET.SH, "000852", "zz1000"),
        (MARKET.SH, "000016", "sz50"),
    ]
    out: dict[str, list[dict]] = {}
    for mk, code, key in specs:
        try:
            kl = client.stock_kline(mk, code, PERIOD.DAILY, start=0, count=days, adjust=ADJUST.NONE) or []
        except Exception:  # noqa: BLE001
            kl = []
        out[key] = [
            {
                "d": str(k.get("datetime"))[:10],
                "o": _f(k.get("open")),
                "h": _f(k.get("high")),
                "l": _f(k.get("low")),
                "c": _f(k.get("close")),
                "v": _f(k.get("vol")),
                "amt": _f(k.get("amount")),
            }
            for k in kl
        ]
    return out


def _daily_context(hist: dict[str, list[dict]], n: int = 8) -> list[dict]:
    """把指数历史对齐成「按日上下文」，供置信度演化用（真实口径）。"""
    base = hist.get("cyb") or []
    if not base:
        return []
    dates = [b["d"] for b in base][-n:]
    idx_by_key = {k: {x["d"]: x for x in v} for k, v in hist.items()}
    rows: list[dict] = []
    amounts: list[float] = []
    for d in dates:
        cyb = idx_by_key["cyb"].get(d)
        sh = idx_by_key["sh"].get(d)
        sz = idx_by_key["sz"].get(d)
        kc = idx_by_key["kc50"].get(d)
        zz = idx_by_key["zz1000"].get(d)
        s50 = idx_by_key["sz50"].get(d)
        if not cyb:
            continue
        amt_total = _f(sh and sh["amt"]) + _f(sz and sz["amt"])

        # 相邻交易日差分（真实前收）
        def pct(key: str) -> float:
            seq = [s for s in hist.get(key, []) if s["d"] <= d]
            if len(seq) < 2:
                return 0.0
            prev = seq[-2]["c"]
            return (seq[-1]["c"] / prev - 1) * 100 if prev else 0.0

        rows.append({
            "d": d,
            "cyb_chg": _round(pct("cyb"), 2),
            "sh_chg": _round(pct("sh"), 2),
            "kc_chg": _round(pct("kc50"), 2),
            "spread": _round(pct("zz1000") - pct("sz50"), 2),
            "amt_total_yi": _round(amt_total / 1e8, 1),
        })
    # 量能倍数：当日 / 前 5 日均值
    for i, r in enumerate(rows):
        prev = [x["amt_total_yi"] for x in rows[max(0, i - 5):i]]
        r["amt_ratio"] = _round(r["amt_total_yi"] / (sum(prev) / len(prev)), 2) if prev else 1.0
        r["tech_strength"] = _round(0.6 * r["kc_chg"] + 0.4 * r["cyb_chg"], 2)
    return rows


# ---------------------------------------------------------------- service

@dataclass
class LiveMarketService:
    """行情快照服务（线程安全 + 磁盘缓存）。"""

    ttl_s: int = 90
    #: 磁盘缓存目录。``None`` = 用**模块级** ``CACHE_DIR``（在实例创建时读取）。
    #:
    #: ⚠️ 曾经写成 ``cache_dir: Path = CACHE_DIR``，这是**类定义时求值**的默认值：
    #: 之后 ``service.CACHE_DIR = tmp`` 对新建实例**无效**，
    #: 于是 ``tests/conftest.py`` 的隔离形同虚设 —— **跑一次全量就写 7 个生产缓存文件**
    #: （实测复现）。与上面 ``retry_backoff`` 是同一类坑，修法不同：
    #: 这里是"延迟到实例化时求值"，用 ``__post_init__`` 兜。
    cache_dir: Path | None = None
    _client: Any = None
    _lock: threading.RLock = field(default_factory=threading.RLock)
    _build_lock: threading.Lock = field(default_factory=threading.Lock)
    _mem: dict[str, tuple[float, Any]] = field(default_factory=dict)
    quality: str = "ok"
    degraded_reason: str = ""
    _pool_saved_date: str = ""
    # D11-07：构建器本轮声明的质量标记（cached() 读取后复位）
    _pending_quality: dict | None = None

    #: 取数重试的退避尺度。生产保持 1.0（退避 0.7/1.4/2.1/2.8s）；
    #: 测试注入 0.0 可让「stub 返回空 → 走 4 次重试」的用例从 7s 降到 ~0s。
    #:
    #: ⚠️ **故意不做成 dataclass 字段**：作为字段时，实例化会用默认值覆盖类属性，
    #: 于是 ``LiveMarketService.retry_backoff = 0.0`` 对**新建实例无效**（实测踩到：
    #: 改了类属性，测试仍然慢 138s）。这里必须是普通类属性，patch 才能穿透到实例。
    retry_backoff: ClassVar[float] = 1.0

    def __post_init__(self) -> None:
        # 延迟求值：实例创建时才读模块级 CACHE_DIR，让 patch 能穿透。
        if self.cache_dir is None:
            self.cache_dir = CACHE_DIR

    # ---- client
    def client(self):
        if self._client is None:
            from kagent.config import settings
            from kagent.data import api as market_data

            # 2026-12-24：单共享 socket（全进程串行）→ 每调用租借的会话池。
            # 并发不再靠「不要改成并发」的注释来维持；同一会话仍一次只服务一个调用。
            # 池大小由应用配置显式注入，数据层不再反向读取 kagent.config。
            client = market_data.make_session_pool(size=settings.opentdx_pool_size)
            # 首连握手：opentdx 新建连接后第一次请求可能被丢（返回 None），
            # 先用一次廉价调用把连接打热，避免首屏快照拿到空数据。
            try:
                client.stock_symbol_info(MARKET.SH, "000001")
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record('silent.live.service:479', exc, kind="degraded")
            self._client = client
        return self._client

    def _retry(self, fn: Callable[[], Any], tries: int = 4, delay: float = 0.7,
               validate: Callable[[Any], bool] | None = None) -> Any:
        """带校验的重试（行情服务器窗口限流时首次请求可能返回 None/空）。

        ``delay`` 会再乘以 ``self.retry_backoff``，测试可把它设成 0 跳过等待。
        """
        delay = delay * getattr(self, "retry_backoff", 1.0)
        last = None
        for i in range(tries):
            try:
                last = fn()
            except Exception:  # noqa: BLE001
                last = None
            ok = (validate(last) if validate else (last is not None and last != []))
            if ok:
                return last
            time.sleep(delay * (i + 1))
        return last

    def _disk_path(self, key: str) -> Path:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        root = self.cache_dir.resolve()
        path = (self.cache_dir / f"{key}.json").resolve()
        try:
            path.relative_to(root)
        except ValueError as exc:
            # 代码/板块/日期等 key 都来自外部输入；反斜杠在 Windows 上是分隔符，
            # 必须拦截，否则会被拼成缓存目录外的任意 *_w0.json 写盘。
            raise ValueError(f"非法缓存键：{key!r}") from exc
        return path

    def _read_disk(self, key: str) -> Any | None:
        p = self._disk_path(key)
        if not p.exists():
            return None
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None
        # 结构版本校验：旧快照的字段布局可能已经变了，读出来只会制造"空数据"假象。
        if isinstance(raw, dict):
            got = raw.get("_schema")
            if got != SNAPSHOT_SCHEMA:
                log.warning("[cache] %s 结构版本不符（%s != %s），丢弃磁盘缓存",
                            key, got, SNAPSHOT_SCHEMA)
                try:
                    p.unlink(missing_ok=True)
                except Exception as exc:  # noqa: BLE001
                    from kagent.runtime import faults as _faults
                    _faults.record('silent.live.service:525', exc, kind="degraded")
                with self._lock:
                    self._mem.pop(key, None)
                return None
            return raw.get("value")
        return raw

    def _write_disk(self, key: str, value: Any) -> None:
        try:
            p = self._disk_path(key)
            p.write_text(
                json.dumps({"_schema": SNAPSHOT_SCHEMA, "value": value},
                           ensure_ascii=False, default=str),
                encoding="utf-8",
            )
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.service:543', exc, kind="degraded")

    def cached(self, key: str, ttl: int, fn: Callable[[], Any], disk: bool = True) -> Any:
        """带 TTL + 磁盘降级的取数。

        D11-07：``fn()`` 内部产生的**质量标记**（见 :meth:`_take_quality`）会被
        打在本条缓存上；降级兜底读磁盘时，质量标记同样随缓存条目走。
        这样「这份数据可不可信」跟着**数据本身**，而不是 service 上的一个
        共享可变字段（旧实现的 ``self.quality`` 会被其它 key 的成功取数冲掉）。

        2026-12-24：single-flight 从「所有 key 共用一把 ``_build_lock``」改为
        **per-key**（``_key_lock(key)``）——慢的全 A 快照构建（几十秒）不再
        阻塞股票详情/竞价等其它 key 的构建。``_build_lock`` 字段保留兼容
        （测试/旧调用可能仍设置它），但不再作为跨 key 的互斥锁。
        """
        now = time.time()
        with self._lock:
            hit = self._mem.get(key)
            if hit and now - hit[0] < ttl:
                return hit[1]
        # 单飞：并发请求（预热线程 + 首个请求）只跑一次真实取数
        with self._key_lock(key):
            with self._lock:
                hit = self._mem.get(key)
                if hit and time.time() - hit[0] < ttl:
                    return hit[1]
            try:
                value = fn()
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults

                self.quality = "degraded"
                self.degraded_reason = f"{type(exc).__name__}: {exc}"
                faults.record("live.cached", exc, kind="fetch_failed")
                value = self._read_disk(key) if disk else None
                if value is None:
                    raise
                # 磁盘兜底同样标记为降级（它毕竟是旧数据）
                self._mark_quality(value, "degraded",
                                   f"实时取数失败，回退磁盘缓存：{self.degraded_reason}")
                if isinstance(value, dict):
                    value["stale"] = True
            else:
                q = self._take_quality()
                self.quality = q["quality"]
                self.degraded_reason = q["reason"]
            with self._lock:
                self._mem[key] = (time.time(), value)
            if disk:
                self._write_disk(key, value)
            return value

    def _key_lock(self, key: str) -> threading.Lock:
        """每个语义 key 一把互斥锁（按需创建）；延迟建以免旧测试夹具缺字段。"""
        with self._lock:
            locks = getattr(self, "_flight_locks", None)
            if locks is None:
                locks = {}
                self._flight_locks = locks
            lock = locks.get(key)
            if lock is None:
                lock = threading.Lock()
                locks[key] = lock
            return lock

    def prune_disk_cache(self, *, max_age_days: int | None = None,
                         max_files: int | None = None) -> dict:
        """清过期/超量的磁盘缓存（启动预热时调用；也可手动跑）。

        - 超过 ``max_age_days``（默认 14）的文件删除（离线降级只对最近数据有意义）；
        - 剩余仍超过 ``max_files``（默认 1500）时按 mtime 最旧优先删；
        - 原子写失败残留的 ``*.tmp`` 一并清掉。

        返回 ``{"removed": n, "kept": m, "removed_bytes": b}``。
        """
        from kagent.config import settings

        age_days = settings.cache_max_age_days if max_age_days is None else max_age_days
        cap = settings.cache_max_files if max_files is None else max_files
        now = time.time()
        removed = 0
        removed_bytes = 0
        try:
            cache_dir = Path(self.cache_dir)
            if not cache_dir.exists():
                return {"removed": 0, "kept": 0, "removed_bytes": 0}
            files: list[tuple[float, int, Path]] = []
            for p in cache_dir.glob("*.json"):
                try:
                    st = p.stat()
                except OSError:
                    continue
                files.append((st.st_mtime, st.st_size, p))
            # 1) 过期（只删 *.json；tmp 单独清）
            keep: list[tuple[float, int, Path]] = []
            for mtime, size, p in files:
                if age_days and age_days > 0 and now - mtime > age_days * 86400:
                    try:
                        p.unlink()
                        removed += 1
                        removed_bytes += size
                    except OSError:
                        keep.append((mtime, size, p))
                else:
                    keep.append((mtime, size, p))
            # 2) 容量上限：最旧的先删
            if cap and cap > 0 and len(keep) > cap:
                keep.sort(key=lambda x: x[0])
                for mtime, size, p in keep[: len(keep) - cap]:
                    try:
                        p.unlink()
                        removed += 1
                        removed_bytes += size
                    except OSError:
                        pass
                keep = keep[len(keep) - cap:]
            for p in cache_dir.glob("*.tmp"):
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    pass
            return {"removed": removed, "kept": len(keep), "removed_bytes": removed_bytes}
        except Exception as exc:  # noqa: BLE001 - 清理失败不能影响预热
            from kagent.runtime import faults as _faults
            _faults.record("silent.live.service.prune_disk_cache", exc, kind="degraded")
            return {"removed": removed, "kept": 0, "removed_bytes": removed_bytes}

    # ---- 快照质量标记（D11-07）：跟着数据走，不跟着 service 实例走 ----
    def _mark_quality(self, value: Any, quality: str, reason: str = "") -> None:
        """给**本次构建的**快照打质量标记。只对 dict 生效（快照/个股详情都是 dict）。"""
        if not isinstance(value, dict):
            return
        cur = value.get("quality")
        # 一旦降级，不被后续的 ok 覆盖（保守方向）
        if cur == "degraded":
            return
        value["quality"] = quality
        if reason:
            value["quality_reason"] = reason

    def _take_quality(self) -> dict:
        """从构建器读取「本快照自带的质量标记」，缺省 ok。

        构建器在关键取数失败时调用 ``self._mark_quality(snap, "degraded", ...)``，
        这里只做读取与复位，保证下一个快照不继承上一个的降级。
        """
        q = getattr(self, "_pending_quality", None) or {"quality": "ok", "reason": ""}
        self._pending_quality = None
        return q

    # ---- snapshot
    def _snap_ttl(self) -> int:
        """快照 TTL 分时段（D7-15）：竞价/开盘验证/盘中 30s、收盘 120s、盘后 300s。

        数据刷新频率跟「数据变化速度」对齐：验证窗口每分钟都在变，盘后快照
        不再变化。后台脉冲（pulse.poll_interval）按同样节奏驱动刷新。
        TTL 常量统一在 ``cache_policy``，这里不再散落魔法数字。
        """
        phase = session_phase()[0]
        if phase in ("AUCTION", "OPEN_VERIFY"):
            return _TTL.SNAPSHOT_LIVE
        if phase in ("INTRADAY_MONITOR", "T_WINDOW"):
            return _TTL.SNAPSHOT_LIVE
        if phase == "CLOSE_JOURNAL":
            return _TTL.SNAPSHOT_CLOSE
        return max(self.ttl_s, _TTL.SNAPSHOT_OFF)

    def invalidate_snapshot(self) -> None:
        """让内存快照失效，下次请求重建。

        用于"某个增强块（如概念线）后算好了，但快照里还是旧版本"的场景：
        IDLE 阶段快照 TTL 是 5 分钟，不失效就要等满 5 分钟才看得到新数据。
        **只清内存，不动磁盘**——磁盘缓存负责离线降级。
        """
        with self._lock:
            self._mem.pop("market_snapshot", None)

    def snapshot_peek(self) -> dict | None:
        """只读内存快照（不触发构建），供 1s 逐笔层避免被全 A 取数阻塞。"""
        with self._lock:
            hit = self._mem.get("market_snapshot")
            return hit[1] if hit else None

    def market_snapshot(self, force: bool = False, *, require_fresh: bool = False) -> dict:
        """全 A 市场快照。

        ``require_fresh=True``（融合方案 A4 / 硬约束 C3）：**跳过磁盘缓存与内存
        缓存**，直接现取一次。区间边界做横截面时必须这样取——否则会用到最多
        60 秒前的旧快照，导致不同标的落在不同时刻，横截面 z 分失真。

        注意：``require_fresh`` 不写入磁盘缓存（避免把边界时刻的快照当「当日
        快照」喂给首屏）；但它会写内存缓存，所以在同一个 tick 内的连续调用
        共享同一次取数。
        """
        key = "market_snapshot"
        ttl = self._snap_ttl()
        if require_fresh:
            with self._lock:
                self._mem.pop(key, None)
            # disk=False：边界时刻的快照不落盘，避免覆盖「当日收盘快照」
            return self.cached(key, ttl, self._build_snapshot, disk=False)
        if force:
            with self._lock:
                self._mem.pop(key, None)
        else:
            # 先看内存
            with self._lock:
                hit = self._mem.get(key)
                if hit and time.time() - hit[0] < ttl:
                    return hit[1]
            # 再看磁盘：收盘后当日快照不会变，直接返回并后台刷新（stale-while-revalidate），
            # 保证进程重启后首屏不必等 2s 的全 A 取数。盘中仅允许 60s 的磁盘陈旧度。
            disk = self._read_disk(key)
            if disk:
                age = self._disk_age(key)
                max_stale = 60 if session_phase()[0] not in ("IDLE", "CLOSE_JOURNAL") else 4 * 3600
                if age <= max_stale:
                    # 从磁盘恢复的旧快照必须显式标 stale：以前它带着落盘时的
                    # quality="ok" 直接返回，消费方只能靠自己比对 collected_at。
                    if isinstance(disk, dict):
                        disk["stale"] = True
                    with self._lock:
                        self._mem[key] = (time.time(), disk)
                    self._refresh_bg()
                    return disk
        return self.cached(key, ttl, self._build_snapshot)

    def etf_rows(self) -> list[dict]:
        """全市场搜索用的 ETF 列表（不并入全 A 快照）。

        ``stock_board_members(CATEGORY.ETF)`` 实测 1,800+ 只、约 0.8 秒。
        它有独立的 ``kind='etf'`` 标记，不进入 breadth / 涨停 / 结构统计，
        避免影响全 A 的宽度和五档模型。搜索端点按需合并，缓存 120 秒。
        """
        return self.cached("search_etf_rows", _TTL.ETF, self._build_etf_rows)

    def _build_etf_rows(self) -> list[dict]:
        c = self.client()
        raw = self._retry(
            lambda: c.stock_board_members(opentdx.CATEGORY.ETF),
            tries=3, delay=0.6, validate=lambda r: bool(r),
        ) or []
        out: list[dict] = []
        for m in raw:
            pre = _f(m.get("pre_close"))
            close = _f(m.get("close"))
            code = str(m.get("code") or "")
            name = str(m.get("name") or "").strip()
            if not code or not name or pre <= 0 or close <= 0:
                continue
            out.append({
                "code": code,
                "name": name,
                "chg": _round((close / pre - 1) * 100, 2),
                "close": close,
                "amount": _f(m.get("amount")),
                "amount_yi": _round(_f(m.get("amount")) / 1e8, 2),
                "is_limit_up": False,
                "sector": "",
                "kind": "etf",
            })
        return out

    def _disk_age(self, key: str) -> float:
        p = self._disk_path(key)
        try:
            return max(0.0, time.time() - p.stat().st_mtime)
        except OSError:
            return float("inf")

    def _refresh_bg(self) -> None:
        """后台刷新快照（单飞，不阻塞请求）。"""
        if getattr(self, "_refreshing", False):
            return
        self._refreshing = True

        def run() -> None:
            try:
                with self._lock:
                    self._mem.pop("market_snapshot", None)
                self.cached("market_snapshot", self._snap_ttl(), self._build_snapshot)
            except Exception:  # noqa: BLE001
                self.quality = "degraded"
            finally:
                self._refreshing = False

        threading.Thread(target=run, name="live-refresh", daemon=True).start()

    def _build_snapshot(self) -> dict:
        # 顶部导入：下面逐只判炸板（L707）与整体统计（L750）都要用，
        # 只在统计处导入会让前面的调用变成 UnboundLocalError。
        from kagent.live import seal_stats

        c = self.client()
        members = self._retry(
            lambda: c.stock_board_members(opentdx.CATEGORY.A),
            tries=4, delay=0.8,
            validate=lambda r: bool(r) and len(r) > 1000,
        ) or []
        if len(members) < 1000:
            raise RuntimeError(f"全A快照为空（{len(members)} 行），行情源降级")
        rows: list[dict] = []
        for m in members:
            pre = _f(m.get("pre_close"))
            close = _f(m.get("close"))
            if pre <= 0 or close <= 0:
                continue
            code = str(m.get("code") or "")
            name = str(m.get("name") or "").strip()
            chg = (close / pre - 1) * 100
            lp = limit_pct(code, name)
            # 涨停/跌停判定的价格来源：**优先用交易所直接给的 buy/sell_price_limit**。
            #
            # 为什么必须优先用交易所口径（2026-12-11 实测两类误判）：
            #  1. **浮点截断**：数据源的 pre_close 是 float32 转来的，如 21.55 存成
            #     21.549999237。自己算 round(21.549999*1.10, 2) = 23.70，而交易所是
            #     23.71 —— 差 1 分钱，涨停股被漏判。
            #  2. **ST 幅度已过时**：本项目 ``limit_pct`` 假设「主板 ST = 5%」，但实测
            #     全 A 180 只 ST 股，buy_price_limit/pre_close-1 清一色是 10% / 20% /
            #     30%（无一只 5%）。按 5% 算会把 ST 涨停股全部漏判。
            # 两项合计导致 8 只涨停股被漏判、炸板率被高估。
            # 交易所字段覆盖 5581/5586 只；缺失时才退回自算（并保持原有容差）。
            exch_lu = _f(m.get("buy_price_limit"))
            exch_ld = _f(m.get("sell_price_limit"))
            lu_price = exch_lu if exch_lu > 0 else _limit_up_price(code, name, pre)
            ld_price = exch_ld if exch_ld > 0 else _limit_down_price(code, name, pre)
            # N 字新股/次新没有涨跌幅限制，不该算涨停。
            # ⚠️ 判据只能是**名称**，不能是「交易所没给 limit 价」：
            # 限价字段缺失 ≠ 无涨跌幅限制（缺数据与「本来就没有」是两件事），
            # 用 `(exch_lu<=0 and exch_ld<=0)` 当条件会把「数据源没给这个字段」
            # 整批误判成无涨跌停，涨停家数直接归零。
            no_limit = bool(re.match(r"^[NC]", name))
            is_up = (not no_limit) and _is_at_limit(close, lu_price)
            is_down = (not no_limit) and _is_at_limit(close, ld_price)
            # 炸板：**盘中最高价触板但收盘未封**（high 触板才是「封了又开」的直接证据；
            # 用「chg 接近涨停」近似会把单纯大涨的票也算成炸板）。
            #
            # ⚠️ 必须走 `seal_stats.classify_seal`，不能在这里另写一遍。
            # 早先这里是独立的第二个口径（`not is_up and high >= lu - tol`），
            # 与 `summarize()` 用的判据在边界上会分叉（`_is_at_limit` 的容差与
            # `_LIMIT_TOL` 不同），于是「逐只的炸板标记」和「市场炸板率」能对不上。
            # 两套口径算同一件事，是这类统计最容易长期错下去的方式。
            is_fail_limit = seal_stats.classify_seal(
                limit_up_price=lu_price, high=_f(m.get("high")), close=close,
            ) == seal_stats.FAILED
            rows.append({
                "code": code,
                "name": name,
                "pre_close": pre,
                "open": _f(m.get("open")),
                "high": _f(m.get("high")),
                "low": _f(m.get("low")),
                "close": close,
                "chg": _round(chg, 2),
                "amount": _f(m.get("amount")),
                "amount_yi": _round(_f(m.get("amount")) / 1e8, 2),
                "vol": _f(m.get("vol")),
                "turnover": _round(_f(m.get("turnover")), 2),
                "vol_ratio": _round(_f(m.get("vol_ratio")), 2),
                "main_net": _f(m.get("main_net_amount")),
                "is_limit_up": is_up,
                "is_limit_down": is_down,
                "is_fail_limit": is_fail_limit,
                "limit_pct": round(lp, 2),
                "is_st": is_st(name),
                "is_bj": bare_code(code).startswith(("4", "8", "92")),
                "is_new_listing": bool(re.match(r"^[NC]", name)),  # 新股/N 字无涨跌停限制
                "mv_yi": _round(_f(m.get("total_market_cap_ab")) / 1e8, 1),
                # 涨停价：炸板率（seal_stats）要用它判「摸到板了吗」。
                # 与上面 is_up 用**同一个** lu_price，避免算两遍算出两个数。
                # 无涨跌幅限制（N 字新股）→ 置 0，seal_stats 会跳过。
                "limit_up_price": 0.0 if no_limit else lu_price,
            })

        # 5 / 20 日涨跌幅：selection 的追高过滤与位置分需要；快照原始行没有这两个
        # 字段。opentdx 批量报价有现成列，一次 80 只，全市场 ~1.5s；失败则保留
        # None（下游按缺数据处理），不影响快照主链路。D15-30。
        try:
            from kagent.strategy import history_data as _history_data

            _gains = _history_data.batch_change([r["code"] for r in rows], c)
            for r in rows:
                g = _gains.get(r["code"]) or {}
                r["chg_5d"] = g.get("chg_5d")
                r["chg_20d"] = g.get("chg_20d")
        except Exception as exc:  # noqa: BLE001 - 多日涨幅只是选股增强项
            from kagent.runtime import faults

            faults.record("live.snapshot.chg5d20d", exc, kind="degraded")
            for r in rows:
                r.setdefault("chg_5d", None)
                r.setdefault("chg_20d", None)

        chgs = [r["chg"] for r in rows]
        total_amount = sum(r["amount"] for r in rows)
        main_net = sum(r["main_net"] for r in rows)

        # ---- 炸板率（P0 修复）----
        # 旧实现从 ``breadth.get("fail_limit")`` 取值，但 breadth 从没算过这个键，
        # 于是 fail_limit 恒为 0 → 规则引擎的「撤退 / 情绪高潮 / 混沌」三条
        # 全部失去炸板率这一维（撤退永不命中、情绪高潮恒真）。见
        # ``kagent.live.seal_stats`` 模块文档。
        seal = seal_stats.summarize(rows)
        breadth = {
            "n": len(rows),
            "up": sum(1 for x in chgs if x > 0),
            "down": sum(1 for x in chgs if x < 0),
            "flat": sum(1 for x in chgs if x == 0),
            "limit_up": sum(1 for r in rows if r["is_limit_up"]),
            "limit_down": sum(1 for r in rows if r["is_limit_down"]),
            # 炸板家数 / 炸板率（分母只含触板样本）——原先缺失的字段
            "fail_limit": seal["fail_limit"],
            "up_gt5": sum(1 for x in chgs if x >= 5),
            "down_lt5": sum(1 for x in chgs if x <= -5),
            "median": _round(stat_median(chgs), 2),
            "mean": _round(sum(chgs) / len(chgs), 2) if chgs else 0.0,
            "amount_yi": _round(total_amount / 1e8, 1),
            "main_net_yi": _round(main_net / 1e8, 1),
        }
        breadth["up_ratio"] = _round(breadth["up"] / max(breadth["n"], 1), 4)
        breadth["limit_up_ratio"] = _round(breadth["limit_up"] / max(breadth["n"], 1), 4)
        # 炸板率：直接取 seal_stats 的结果，与 rules/engine.py 的
        # ``fail_limit_ratio``（denom = limit_up + fail_limit）完全同一口径，
        # 不要在这里另立一套算法。无触板样本时给 None 而非 0——
        # 「没有样本」不能被读成「0% 炸板」。
        breadth["fail_rate"] = seal["fail_rate"]
        breadth["fail_limit_ratio"] = seal["fail_rate"]
        breadth["touched_limit"] = seal["sealed"] + seal["failed"]


        # 竞价高开家数（open vs pre_close；真实可算，无需额外接口）
        open_rows = [r for r in rows if r["open"] > 0]
        open_up = sum(1 for r in open_rows if r["open"] > r["pre_close"])
        open_flat = sum(1 for r in open_rows if r["open"] == r["pre_close"])
        breadth["open_n"] = len(open_rows)
        breadth["open_up"] = open_up
        breadth["open_flat"] = open_flat
        breadth["open_down"] = len(open_rows) - open_up - open_flat
        breadth["open_ratio"] = _round(open_up / max(len(open_rows), 1), 4)

        # 指数
        indexes = self._retry(lambda: _norm_index_quotes(c), tries=3, delay=0.5,
                              validate=lambda r: bool(r)) or []
        hist = self._retry(lambda: _index_history(c), tries=3, delay=0.5,
                           validate=lambda r: bool(r.get("cyb"))) or {}
        daily = _daily_context(hist)
        for ix in indexes:
            key = {"000001": "sh", "399001": "sz", "399006": "cyb",
                   "000688": "kc50", "000852": "zz1000", "000016": "sz50"}.get(ix["code"], "")
            spark = [x["c"] for x in hist.get(key, [])][-20:]
            ix["spark"] = spark
            ma20 = hist.get(key, [])[-20:]
            if ma20:
                avg = sum(x["c"] for x in ma20) / len(ma20)
                ix["ma20"] = _round(avg, 2)
                ix["dev_ma20"] = _round((ix["close"] / avg - 1) * 100, 2) if avg else 0.0

        # 板块：概念 + 行业（价格/前收取涨幅）
        def board_rows(bt) -> list[dict]:
            try:
                lst = self._retry(lambda: c.stock_board_list(bt), tries=3, delay=0.6,
                                  validate=lambda r: bool(r)) or []
            except Exception:  # noqa: BLE001
                return []
            out = []
            for b in lst:
                pre = _f(b.get("pre_close"))
                price = _f(b.get("price"))
                if pre <= 0 or price <= 0:
                    continue
                out.append({
                    "code": str(b.get("code") or ""),
                    "name": str(b.get("name") or ""),
                    "chg": _round((price / pre - 1) * 100, 2),
                    "lead_code": str(b.get("symbol_code") or ""),
                    "lead_name": str(b.get("symbol_name") or ""),
                    "lead_chg": _round(_f(b.get("symbol_rise_speed")), 2),
                })
            # 并列时按代码，和 history_dataset.persist_ratio 的排序规则一致；
            # 否则 top40 边界票会因 provider 返回顺序不同而造成 parity 漂移。
            out.sort(key=lambda x: (-x["chg"], x["code"]))
            return out

        concepts = board_rows(BOARD_TYPE.GN)
        industries = board_rows(BOARD_TYPE.HY)

        # 龙头：非 BJ / 非 ST，涨幅靠前且成交额大
        pool = [r for r in rows if not r["is_bj"] and not r["is_st"]]
        candidates = sorted(
            [r for r in pool if r["is_limit_up"] or r["chg"] >= 9.0],
            key=lambda r: r["amount"], reverse=True,
        )[:26]

        # ---- A3：板块轮动聚合（D7-24）----
        # 复用 belong_board 自带的「涨停数/跌停数」，按板块累加成分股的
        # 涨跌停计数与主力净流入，得到「哪个板块在吸金、哪个在失血」。
        # 这是今天最重要、而旧引擎完全看不见的维度：资金从 AI 硬件切向地产链。
        # 取数失败返回 available=False，绝不猜。
        rotation = _build_rotation(rows, candidates, self, c)
        # D14-03：接入板块轮动追踪（``analysis/sector_rotation``，此前零引用）。
        # 需要昨日排名，所以先把今日榜落库、再与昨日比——顺序不能反。
        try:
            from kagent.analysis.sector_rotation import track_sector_rotation

            _today_rank = [*rotation.get("strong", []), *rotation.get("weak", [])]
            # 注意：``trade_date`` 在本函数更靠后才赋值（L961），此处不能用它，
            # 否则 UnboundLocalError 被 except 吞掉 → tracking 恒为 None（已实测踩到）。
            _rank_date = daily[-1]["d"] if daily else datetime.now().strftime("%Y-%m-%d")
            _prev_rank = pool_store.prev_sector_ranking(_rank_date)
            if _today_rank:
                rotation["tracking"] = track_sector_rotation(
                    _today_rank, _prev_rank).model_dump()
                # 落库放在比较**之后**：否则当天榜会覆盖成"昨日"，轮动恒为 0
                pool_store.save_sector_ranking(_rank_date, _today_rank)
            else:
                rotation["tracking"] = None
        except Exception as exc:  # noqa: BLE001 - 轮动失败不影响快照
            from kagent.runtime import faults

            faults.record("live.snapshot.sector_rotation", exc, kind="degraded")
            rotation["tracking"] = None

        # 用「所属板块」反查抱团概念（真实 board 归属，不是关键词硬编码）
        concept_hits: dict[str, dict] = {}
        for r in candidates[:22]:
            try:
                boards = self._retry(
                    lambda r=r: c.stock_belong_board(market_of(r["code"]), bare_code(r["code"])),
                    tries=2, delay=0.4, validate=lambda b: bool(b)) or []
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record('silent.live.service:931', exc, kind="degraded")
                continue
            r["boards"] = []
            for b in boards:
                bname = str(b.get("board_symbol_name") or "")
                btype = str(b.get("board_type") or "")
                if not bname:
                    continue
                r["boards"].append(bname)
                if btype != "4":  # 4=概念
                    continue
                slot = concept_hits.setdefault(bname, {"name": bname, "code": "", "count": 0,
                                                      "codes": [], "limit_ups": 0, "amount_yi": 0.0})
                if not slot["code"]:
                    slot["code"] = str(b.get("board_symbol") or "")
                slot["count"] += 1
                slot["codes"].append(r["code"])
                slot["amount_yi"] = _round(slot["amount_yi"] + r["amount_yi"], 1)
                try:
                    slot["limit_ups"] = max(slot["limit_ups"], int(b.get("涨停数") or 0))
                except (TypeError, ValueError):
                    pass

        hot_concepts = sorted(concept_hits.values(), key=lambda x: (x["count"], x["limit_ups"]),
                              reverse=True)[:6]
        # 概念内聚类要的概念清单（比 hot_concepts 多取一些，聚类会自己筛）
        concept_pool = sorted(concept_hits.values(),
                              key=lambda x: (x["limit_ups"], x["count"], x["amount_yi"]),
                              reverse=True)[:12]
        top_concept_names = {x["name"] for x in hot_concepts[:3]}

        # 连板数：角色判定（龙头 = 连板最高）的唯一依据。
        # 这里算一次并传给题材线复用，避免同一批涨停票请求两遍日 K。
        boards_by_code: dict[str, int] = {}
        try:
            boards_by_code = _boards_for_limit_ups(c, rows)
        except Exception as exc:  # noqa: BLE001 - 连板不可得不影响快照，角色退化为成交额口径
            # 不留痕的降级最危险：角色会**静默**退化回「成交额最大 = 龙头」，
            # 而那正是被修掉的旧行为。必须记账，让人能从 faults 里看见。
            from kagent.runtime import faults

            faults.record("live.snapshot.boards", exc, kind="degraded")
            boards_by_code = {}

        leaders = []
        for r in candidates:
            in_hot = [b for b in r.get("boards", []) if b in top_concept_names]
            if in_hot and len(leaders) < 8:
                leaders.append({
                    "code": r["code"],
                    "name": r["name"],
                    "chg": r["chg"],
                    "close": _round(r["close"], 2),
                    "amount_yi": r["amount_yi"],
                    "turnover": r["turnover"],
                    "main_net_yi": _round(r["main_net"] / 1e8, 2),
                    "concepts": in_hot[:4],
                    "sector": in_hot[0] if in_hot else "",
                    "sector_limit_ups": max(
                        (concept_hits[b]["limit_ups"] for b in in_hot if b in concept_hits),
                        default=0,
                    ),
                    # 角色判定所需的**事实字段**（不是角色本身）。
                    # 观察池角色由 ``kagent.live.roles`` 按规则算，不按下标发。
                    "is_limit_up": bool(r["is_limit_up"]),
                })
        if len(leaders) < 4:
            for r in candidates:
                if r["code"] in {x["code"] for x in leaders}:
                    continue
                leaders.append({
                    "code": r["code"], "name": r["name"], "chg": r["chg"],
                    "close": _round(r["close"], 2), "amount_yi": r["amount_yi"],
                    "turnover": r["turnover"],
                    "main_net_yi": _round(r["main_net"] / 1e8, 2),
                    "concepts": r.get("boards", [])[:4], "sector": "",
                    "sector_limit_ups": 0,
                    "is_limit_up": bool(r["is_limit_up"]),
                })
                if len(leaders) >= 6:
                    break

        # 把连板数挂到 leaders 上（角色判定的依据）。
        for s in leaders:
            s["boards"] = int(boards_by_code.get(s["code"], 0) or 0)
            s.setdefault("first_seal", "")

        # W3：市场情绪龙头从**全量涨停池**算，不再拿成交额 leaders 截断。
        # 先不带封板时间取最高板，再把它并入后续首封时间取数。
        from kagent.live import roles as _role_rules

        _market_pre = _role_rules.market_emotion_leaders(
            rows, boards_by_code=boards_by_code)
        market_emotion_leaders: list[dict] = []

        # 封板时间：给 leaders 的市场情绪龙头 + 观察名单取（每票一次分时）。
        # 取不到就留空——「先锋」判定会如实退化为「涨停中涨幅最高」，不会编造。
        #
        # ⚠️ 顺序有讲究：``_seal_times`` 要用**涨停价**判「哪一分钟摸到板」，
        # 而涨停价来自 ``register_seal_prices``。必须先登记再取数，
        # 否则 _SEAL_LU_PRICE 为空 → 每只票都 `lu <= 0` 被跳过 → 封板时间全空
        # （实测踩过：首封列整列是 "-"，而角色判定默默退化，看起来"没错"）。
        try:
            from kagent.live import theme_lines_source as _tls

            _tls.register_seal_prices(rows)
            _seal_want = (
                [s["code"] for s in leaders if s["is_limit_up"]]
                + [x["code"] for x in _market_pre]
            )
            _seal_map = _tls.refresh_seal_times(
                self, _seal_want,
                date=daily[-1]["d"] if daily else "")
            for s in leaders:
                s["first_seal"] = _seal_map.get(s["code"], "")
            market_emotion_leaders = _role_rules.market_emotion_leaders(
                rows, boards_by_code=boards_by_code, seal_by_code=_seal_map)
            _league_by_code = {x["code"]: x for x in leaders}
            for x in market_emotion_leaders:
                ref = _league_by_code.get(x["code"]) or {}
                x.setdefault("concepts", list(ref.get("concepts") or []))
                x.setdefault("sector", ref.get("sector") or "")
                x.setdefault("sector_limit_ups", int(ref.get("sector_limit_ups") or 0))
        except Exception as exc:  # noqa: BLE001 - 封板时间不可得不影响角色主链路
            # 同上：封板时间缺失会让「先锋」永远选不出来（退化成成交额序），
            # 而且是**看起来正常**的空列。只 pass 等于把这个失效藏起来。
            from kagent.runtime import faults

            faults.record("live.snapshot.seal_times", exc, kind="degraded")
            market_emotion_leaders = _market_pre

        # 涨跌幅榜（主板口径，BJ 单列）
        main_rows = [r for r in pool if abs(r["chg"]) < 100]
        top = sorted(main_rows, key=lambda r: r["chg"], reverse=True)[:12]
        bottom = sorted(main_rows, key=lambda r: r["chg"])[:8]

        # 涨停池持久化 + 昨日涨停溢价（同一交易日只写一次）
        trade_date = daily[-1]["d"] if daily else datetime.now().strftime("%Y-%m-%d")
        premium = None
        # D11-07：本快照的降级原因（跟着 snap 走，不跟着 service 实例走）
        degrade_reasons: list[str] = []
        try:
            if self._pool_saved_date != trade_date:
                pool_store.save_limit_up(trade_date, [r for r in rows if r["is_limit_up"]])
                self._pool_saved_date = trade_date
            premium = pool_store.premium(trade_date, rows)
        except Exception as exc:  # noqa: BLE001 - 落库失败不影响快照
            from kagent.runtime import faults

            faults.record("live.snapshot.limit_up_pool", exc, kind="persist_failed")
            premium = None
            degrade_reasons.append(f"涨停池落库失败({type(exc).__name__})")

        # ---- 情绪持续性两维（此前只在 analysis/sentiment_cycle 里定义、从未计算）----
        #
        # 晋级率：昨日涨停今日**仍然涨停**的比例。它度量「昨天最强的钱今天有没有
        # 接住」，比涨停家数更早反映接力断裂。
        # 亏钱效应：昨日涨停股今日平均涨幅的**负值**（正数 = 在亏钱）。
        # 两者都依赖昨日涨停池；取不到时给 None，**不要用 0 冒充**——
        # 「0% 晋级率」与「没有样本」是两件事（与 fail_rate 同一处理原则）。
        _promo = (premium or {}).get("promotion_rate")
        _avg_close = (premium or {}).get("avg_close")
        breadth["promotion_rate"] = _round(_promo, 2) if _promo is not None else None
        breadth["loss_effect"] = (_round(-float(_avg_close), 2)
                                  if _avg_close is not None else None)
        breadth["prev_pool_n"] = (premium or {}).get("matched_n")

        # 流动性：两市成交额（上证指数 + 深证成指口径）
        today_amt = breadth["amount_yi"]
        liq_ratio_full_day = daily[-1]["amt_ratio"] if daily else 1.0
        liq_ratio = liq_ratio_full_day
        liq_state = "EXPANDING" if liq_ratio >= 1.15 else ("CONTRACTING" if liq_ratio <= 0.85 else "NEUTRAL")
        # 2026-12-23：盘中累计/前5日全天均不是同时点。用 data/intraday 的
        # 前5日同一 HH:MM 累计成交额重算 ratio_same_time；有它就用它替代
        # 方向性的 ratio/state（旧值保留在 ratio_full_day 供审计）。
        _now = datetime.now()
        try:
            from kagent.data.calendar import is_trading_day

            _same_day = trade_date == _now.date().isoformat()
            _intraday_partial = bool(
                is_trading_day(_now) and _same_day
                and _now.hour * 60 + _now.minute < 15 * 60)
        except Exception:  # noqa: BLE001 - 日历失败保守按无同时点处理
            _intraday_partial = False
        _same_time_meta = None
        if (_intraday_partial
                and _now.hour * 60 + _now.minute >= 9 * 60 + 30):
            try:
                from kagent.live import same_time as _same_time

                _meta = _same_time.compute(trade_date, today_amt, now=_now)
                if _meta.get("available"):
                    _same_time_meta = _meta
                    liq_ratio = float(_meta["ratio"])
                    liq_state = str(_meta.get("state") or "NEUTRAL")
            except Exception as exc:  # noqa: BLE001 - 同时点失败回退旧口径
                from kagent.runtime import faults

                faults.record("live.snapshot.same_time_ratio", exc, kind="degraded")

        # 大小盘
        zz = next((x for x in indexes if x["code"] == "000852"), {"chg": 0.0})
        s50 = next((x for x in indexes if x["code"] == "000016"), {"chg": 0.0})
        _zz_c, _s50_c = _chgnum(zz), _chgnum(s50)
        spread = (_round(_zz_c - _s50_c, 2)
                  if _zz_c is not None and _s50_c is not None else None)
        size_state = ("UNKNOWN" if spread is None
                      else "SMALL_HOT" if spread >= 1.0
                      else "LARGE_HOT" if spread <= -1.0 else "BALANCED")

        # 结构判定（规则引擎，plan §6.1）
        # A2（D7-23）：补科技强度与昨日涨停家数，才能命名「高潮退潮 / 高位杀跌」
        tech_chg = None
        _kc = next((x for x in indexes if x["code"] == "000688"), None)
        _cyb = next((x for x in indexes if x["code"] == "399006"), None)
        _kc_c, _cyb_c = _chgnum(_kc), _chgnum(_cyb)
        if _kc_c is not None and _cyb_c is not None:
            tech_chg = _round(0.6 * _kc_c + 0.4 * _cyb_c, 2)
        _prev_lu: int | None = None
        try:
            _pd, _prows = pool_store.prev_limit_up(trade_date)
            if _pd and _prows:
                _prev_lu = len(_prows)
        except Exception as exc:  # noqa: BLE001 - 涨停池不可用时不判「退潮」，退回旧口径
            from kagent.runtime import faults

            faults.record("live.snapshot.prev_limit_up", exc, kind="read_failed")
            _prev_lu = None
            # 缺昨日涨停家数 → 防御判据少一条，结构判定可靠性下降
            degrade_reasons.append("昨日涨停家数缺失")
        # W4：旧宽度标签降级为 reference_only。结构标签唯一来源是 RuleEngine，
        # 且两者都只是「参考」，动作只由 playbook 生成。
        legacy_label, legacy_reasons = legacy_breadth_label(
            breadth, liq_ratio, spread, tech_chg=tech_chg, prev_limit_up=_prev_lu)

        from kagent.live.market_read import RULE_STRUCTURE_LABEL

        _streak_max = max(boards_by_code.values()) if boards_by_code else 0
        structure_ref: dict | None = None
        rule_tags: list[str] = []
        rule_basis = "unavailable"
        structure = "未知"
        structure_reasons: list[str] = ["市场宽度不可用，结构标签不判定"]
        structure_code = "unknown"
        structure_evidence: float | None = None
        structure_missing: list[str] = ["breadth"]
        structure_available = False
        try:
            from kagent.rules.engine import RuleEngine

            rr = RuleEngine().evaluate_all(
                _snapshot_for_rules(breadth, legacy_label,
                                    large_cap_change=_zz_c, small_cap_change=_s50_c,
                                    large_small_diff=spread),
                max_boards=_streak_max,
                top_sector_limit_up=hot_concepts[0]["limit_ups"] if hot_concepts else 0)
            rule_tags, rule_basis = rr.matched, rr.basis
            structure_available = bool(rr.available)
            structure_code = rr.structure_type if rr.available else "unknown"
            structure = (RULE_STRUCTURE_LABEL.get(structure_code, structure_code)
                         if rr.available else "未知")
            structure_reasons = [hit.detail for hit in rr.rule_hits
                                 if hit.result and hit.detail]
            structure_evidence = rr.evidence_strength
            structure_missing = list(rr.missing_inputs)
            structure_ref = {
                "code": structure_code,
                "label": structure,
                "source": "RuleEngine.evaluate_all",
                "matched": list(rr.matched),
                "basis": rr.basis,
                "evidence_strength": rr.evidence_strength,
                "missing_inputs": list(rr.missing_inputs),
                "available": bool(rr.available),
                "reference_only": True,
            }
        except Exception as _exc:  # noqa: BLE001 - 规则引擎异常不阻断快照
            from kagent.runtime import faults

            faults.record("live.snapshot.rule_engine", _exc)
            structure_ref = None
            rule_tags, rule_basis = [], "unavailable"

        try:
            from kagent.data import api as _data_api

            _daemon = _data_api.opentdxd_status().get("running")
        except Exception:  # noqa: BLE001
            _daemon = False
        snap = {
            "as_of": daily[-1]["d"] if daily else datetime.now().strftime("%Y-%m-%d"),
            "collected_at": datetime.now().isoformat(timespec="seconds"),
            "source": (
                "opentdxd C++ 语义服务（TDX Socket 兼容口）"
                if _daemon else "opentdx 0.2.4 Python 客户端（直连）"
            ),
            "quality": "ok",
            "breadth": breadth,
            "indexes": indexes,
            "daily": daily,
            "concepts": concepts[:14],
            # 持续度因子需要“今日涨幅前40”这个样本；concepts 只是 UI 的14条展示。
            # 若只拿展示列表，live 的 top8 永远包含在14条里，和回测的全板块排名
            # 根本不可比（W2 修复）。以下划线开头，不进入前端展示。
            "_concepts_all": concepts[:40],
            "industries": industries[:10],
            "rotation": rotation,
            # D14-03：最高连板高度。此前 ``boards_by_code`` 只喂给角色判定
            # 与题材线，**从未汇总成市场级指标**，导致 streak_max 恒缺失。
            # 情绪周期判定需要它（"连板高度 ≥5" 是「高潮」的核心判据），
            # 这里直接取已有结果的最大值，零新增取数。
            "streak_max": max(boards_by_code.values()) if boards_by_code else None,
            "hot_concepts": hot_concepts,
            "leaders": leaders,
            # W3：leaders 只是「成交额活跃股」的兼容别名，不能再当龙头读。
            "active_amount_leaders": leaders,
            "market_emotion_leaders": market_emotion_leaders,
            "market_emotion_leader": market_emotion_leaders[0] if market_emotion_leaders else None,
            "market_emotion_leaders_meta": {
                "version": _role_rules.ROLE_DEFINITION_VERSION,
                "status": ("ok" if market_emotion_leaders else
                           "no_limit_up" if not any(r.get("is_limit_up") for r in rows) else
                           "first_board_only" if _streak_max < 2 else
                           "unknown"),
                "leaders_n": len(market_emotion_leaders),
            },
            "role_definition_version": _role_rules.ROLE_DEFINITION_VERSION,
            "theme_lines": _theme_lines_block(self, rows, trade_date, degrade_reasons,
                                              concept_pool=concept_pool,
                                              boards_by_code=boards_by_code),
            "top_list": top,
            "bottom_list": bottom,
            "liquidity": {
                "amount_yi": today_amt,
                "ratio": liq_ratio,
                "state": liq_state,
                # 同时点口径（盘中）；旧全天静态值仍保留供审计/收盘使用。
                "ratio_basis": ("same_time_intraday" if _same_time_meta
                                else "full_day_static"),
                "ratio_full_day": liq_ratio_full_day,
                "ratio_same_time": (_same_time_meta["ratio"]
                                    if _same_time_meta else None),
                "ratio_same_time_meta": _same_time_meta,
                "intraday_partial": _intraday_partial,
                "main_net_yi": breadth["main_net_yi"],
            },
            "size_bias": {"spread": spread, "state": size_state,
                          "small": _zz_c, "large": _s50_c},
            "structure": {"type": structure, "reasons": structure_reasons,
                          # W4：唯一结构标签来源是 RuleEngine；旧宽度标签降为
                          # reference_only，不能冒充「结构判定」。
                          "code": structure_code,
                          "decided_by": "RuleEngine.evaluate_all",
                          # D11-06：全部命中标签（多标签）+ 阈值口径（ratio/absolute）
                          "matched": rule_tags, "basis": rule_basis,
                          "evidence_strength": structure_evidence,
                          "missing_inputs": structure_missing,
                          "available": structure_available,
                          "reference_only": True,
                          "legacy_breadth_label": legacy_label},
            "legacy_breadth_label": {
                "type": legacy_label,
                "reasons": legacy_reasons,
                "source": "legacy_breadth_label",
                "reference_only": True,
            },
            "limit_up_premium": premium,
            # 策略层（kagent.strategy）取因子用：全 A 行 + 昨日涨停家数。
            # 以 "_" 开头表示「内部字段」，API 输出前会剥离，不改变对外契约。
            "_rows": rows,
            "_prev_limit_up": _prev_lu,
            # 盘中快照的成交额是“今日累计”，不是收盘值；卡片/分析必须据此
            # 停止把累计/全天均倍数当缩量信号。
            "_intraday_partial": _intraday_partial,
            # 候选池：结构行的最小子集（不含成交额榜/龙头明细），供「同主线可购买候选」使用
            "_candidates": candidate_rows(pool),
        }

        # D14-03：情绪周期聚合（``analysis/sentiment_cycle``，此前零引用）。
        # 必须放在 ``streak_max`` 之后——它是「高潮」判据的核心输入。
        # 证据不足时返回 available=False，**不落 cooling 兜底**。
        try:
            from kagent.live import sentiment_wiring

            snap["sentiment"] = sentiment_wiring.build_sentiment(snap)
        except Exception as exc:  # noqa: BLE001 - 聚合失败不影响快照
            from kagent.runtime import faults

            faults.record("live.snapshot.sentiment", exc, kind="degraded")
            snap["sentiment"] = {"available": False, "phase": None,
                                 "description": "情绪周期聚合失败", "missing": ["exception"]}

        # W4：四维市场读数（宽度 / 情绪 / 量能 / 主线+风格）。不造综合分；
        # 唯一动作入口仍是 playbook。角色/结构旧字段仅放 reference_only。
        try:
            from kagent.live.market_read import build_market_read

            snap["market_read"] = build_market_read(
                snap, structure_ref=structure_ref,
                legacy_ref={"label": legacy_label, "reasons": legacy_reasons},
            )
        except Exception as exc:  # noqa: BLE001 - 市场读数失败不阻断快照
            from kagent.runtime import faults

            faults.record("live.snapshot.market_read", exc, kind="degraded")
            snap["market_read"] = {"available": False, "dimensions": {},
                                   "decision_entry": "playbook", "is_decision": False,
                                   "no_composite_score": True, "error": str(exc)}

        # D11-07：质量标记跟着**这份快照**走。旧实现把 quality 挂在 service
        # 实例上，A key 成功刷新会把 B key 的 degraded 冲掉；并发下快照与标记
        # 根本对不上号。现在由构建器自己声明，cached() 只读取与复位。
        if degrade_reasons:
            snap["quality"] = "degraded"
            snap["quality_reason"] = "；".join(degrade_reasons)
            self._pending_quality = {"quality": "degraded",
                                     "reason": snap["quality_reason"]}
        else:
            snap["quality"] = "ok"
            snap.pop("quality_reason", None)
            self._pending_quality = {"quality": "ok", "reason": ""}

        # 历史记忆：每日快照摘要落盘（同日幂等）。
        # 没有它，昨天的判断卡就只剩「标题 + 置信度」——历史页翻回去看不出当时
        # 的市场宽度、量能、结构。落盘失败绝不影响行情主链路。
        try:
            from kagent.live import archive
            archive.save(snap["as_of"], snap)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults

            faults.record("live.archive.save", exc, kind="persist_failed")
        # 分钟复盘中间件：把当日的昨收 / 涨跌停价留一份（只是一天一份，很小）。
        # 否则次日想回补「昨天的分钟事件」时，昨天的快照已经被今天的覆盖，
        # 连「昨天的涨停价是多少」都推不出来（12-15 就踩了这一次）。
        try:
            from kagent.live import minute_review

            minute_review.capture_snapshot_state(snap)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults

            faults.record("live.minute_review.capture_state", exc, kind="degraded")
        return snap

    # ---- 个股
    def stock(self, code: str, chip_window: int | None = None) -> dict:
        code = bare_code(code)
        if not (len(code) == 6 and code.isdigit()):
            raise ValueError(f"非法股票代码：{code!r}")
        # 筹码窗口进缓存键：不同周期各自缓存，互不覆盖
        key = f"stock_{code}_w{chip_window or 0}"
        snap = self.market_snapshot()
        # D7-15：交易时段个股缓存收紧到 45s（止损/做 T 告警不能吃 5 分钟旧价）
        phase = session_phase()[0]
        ttl = _TTL.STOCK_LIVE if phase in (
            "AUCTION", "OPEN_VERIFY", "INTRADAY_MONITOR", "T_WINDOW") \
            else max(self.ttl_s, _TTL.SNAPSHOT_OFF)
        return self.cached(key, ttl, lambda: self._build_stock(code, snap, chip_window, ttl))

    def _build_stock(self, code: str, snap: dict, chip_window: int | None = None,
                     ttl_s: int | None = None) -> dict:
        from kagent.live.freshness import stamp

        # 真正的抓取时刻（旧 data_quality.collected_at 写的是响应时的 now()，
        # 缓存命中时看起来比数据本身新 45s/300s）。
        observed_at = datetime.now().isoformat(timespec="seconds")
        c = self.client()
        mk = market_of(code)
        try:
            info_raw = c.stock_symbol_info(mk, code)
            info = info_raw[0] if isinstance(info_raw, list) and info_raw else (info_raw or {})
        except Exception:  # noqa: BLE001
            info = {}
        try:
            kl = self._retry(lambda: c.stock_kline(mk, code, PERIOD.DAILY, start=0, count=250,
                                                   adjust=ADJUST.QFQ),
                             tries=3, delay=0.5, validate=lambda r: bool(r)) or []
        except Exception:  # noqa: BLE001
            kl = []
        try:
            tick = self._retry(lambda: c.stock_tick_chart(mk, code),
                               tries=3, delay=0.5, validate=lambda r: bool(r)) or []
        except Exception:  # noqa: BLE001
            tick = []
        try:
            flow = c.stock_capital_flow(mk, code) or {}
        except Exception:  # noqa: BLE001
            flow = {}
        try:
            boards = self._retry(lambda: c.stock_belong_board(mk, code),
                                 tries=3, delay=0.5, validate=lambda r: bool(r)) or []
        except Exception:  # noqa: BLE001
            boards = []

        bars = [
            {"d": str(k.get("datetime"))[:10], "o": _round(_f(k.get("open"))),
             "h": _round(_f(k.get("high"))), "l": _round(_f(k.get("low"))),
             "c": _round(_f(k.get("close"))), "v": _f(k.get("vol")),
             "amt": _f(k.get("amount")), "turnover": _round(_f(k.get("turnover")), 2)}
            for k in kl
        ]
        # 分时：均价用累计额/量重建（opentdx tick 无 avg 字段）
        intraday = []
        cum_amt = 0.0
        cum_vol = 0.0
        for t in tick:
            price = _f(t.get("price"))
            vol = _f(t.get("vol"))
            ts = str(t.get("time") or "")
            cum_vol += vol
            cum_amt += price * vol
            intraday.append({
                "t": ts[-8:-3] if len(ts) >= 8 else ts,
                "p": _round(price),
                "avg": _round(cum_amt / cum_vol, 2) if cum_vol else _round(price),
                "v": vol,
            })

        pre = _f(info.get("pre_close"))
        close = _f(info.get("close"))
        # 筹码窗口 = 参与计算的日线根数。
        # 以前是写死 120，于是"分时/5分/日K"看到的是同一套筹码，界面上的周期标注是假的。
        _win = int(chip_window) if chip_window else 120
        _win = max(1, min(_win, max(len(bars), 1)))
        chips = chip_distribution(bars, bins=56, window=_win)
        chips["window"] = _win
        chips["window_src"] = "request" if chip_window else "default"

        # 关键位（昨高/今开/20 日均/筹码峰）
        key_levels = []
        if len(bars) >= 2:
            key_levels.append({"type": "prev_high", "label": "昨高",
                               "value": bars[-2]["h"], "source": "日K"})
            key_levels.append({"type": "prev_close", "label": "昨收",
                               "value": bars[-2]["c"], "source": "日K"})
        if bars:
            key_levels.append({"type": "open", "label": "今开",
                               "value": bars[-1]["o"], "source": "日K"})
            ma20 = bars[-20:]
            key_levels.append({"type": "ma20", "label": "MA20",
                               "value": _round(sum(b["c"] for b in ma20) / len(ma20), 2),
                               "source": "日K"})
        if chips.get("peak"):
            key_levels.append({"type": "chip_peak", "label": "筹码峰",
                               "value": chips["peak"], "source": "筹码分布(派生)"})

        concepts = [str(b.get("board_symbol_name")) for b in boards
                    if str(b.get("board_type")) == "4" and b.get("board_symbol_name")][:8]
        industry = [str(b.get("board_symbol_name")) for b in boards
                    if str(b.get("board_type")) == "3" and b.get("board_symbol_name")][:3]
        limit_ups = 0
        for b in boards:
            try:
                limit_ups = max(limit_ups, int(b.get("涨停数") or 0))
            except (TypeError, ValueError):
                pass

        flow_main = _f(flow.get("今日主力净流入"))
        _missing = [name for name, ok in
                    (("quote", info), ("kline", kl), ("intraday", tick)) if not ok]
        _stock_quality = "ok" if not _missing else "degraded"
        _stock_quality_reason = ("核心数据缺失：" + ",".join(_missing)) if _missing else ""
        return {
            "code": code,
            "market": {MARKET.SH: "SH", MARKET.SZ: "SZ", MARKET.BJ: "BJ"}[mk],
            "name": str(info.get("name") or ""),
            "as_of": snap.get("as_of"),
            "quote": {
                "close": _round(close, 2),
                "pre_close": _round(pre, 2),
                "open": _round(_f(info.get("open")), 2),
                "high": _round(_f(info.get("high")), 2),
                "low": _round(_f(info.get("low")), 2),
                "chg": _round((close / pre - 1) * 100, 2) if pre else 0.0,
                "amount_yi": _round(_f(info.get("amount")) / 1e8, 2),
                # 策略层（可执行性判定）需要「原始元」而不是「亿元」：
                # 封单强度 = 买一量 × 买一价 ÷ 成交额，单位必须一致。
                "amount": _f(info.get("amount")),
                "bid_price": _round(_f(info.get("bid_price")), 2),
                "bid_volume": _f(info.get("bid_volume")),
                "ask_price": _round(_f(info.get("ask_price")), 2),
                "bid_ask_ratio": _round(_f(info.get("bid_ask_ratio")), 2),
                "turnover": _round(_f(info.get("turnover")), 2),
                "vol_ratio": _round(_f(info.get("vr")), 2),
                "main_net_yi": _round(flow_main / 1e8, 2),
                "main_net_5d_yi": _round(_f(flow.get("5日主力净流入")) / 1e8, 2),
            },
            # 返回全部 250 根：MA233（格兰三位一体的核心均线）需要 ≥233 根，
            # 截断到 120 会让 MA233 永远算不出来。前端图表自己按需截取（MiniChart 只用近端）。
            "kline": bars[-250:],
            "intraday": intraday,
            "chip": chips,
            "key_levels": key_levels,
            "flow": {
                "main_in_yi": _round(_f(flow.get("今日主力流入")) / 1e8, 2),
                "main_out_yi": _round(_f(flow.get("今日主力流出")) / 1e8, 2),
                "main_net_yi": _round(flow_main / 1e8, 2),
                "retail_net_yi": _round(_f(flow.get("今日散户净流入")) / 1e8, 2),
                "note": "仅交叉验证，不进入触发条件",
                "derived": True,
            },
            "sector": {
                "concepts": concepts,
                "industry": industry,
                "sector_limit_ups": limit_ups,
            },
            "data_quality": {"source": "opentdx", "quality": _stock_quality,
                             "collected_at": observed_at},
            "meta": dict(
                stamp(observed_at=observed_at, ttl_s=ttl_s, finalized=False,
                      stale=False, source="opentdx", quality=_stock_quality),
                **({"quality_reason": _stock_quality_reason} if _stock_quality_reason else {}),
            ),
        }

    # ---- 竞价 / 板块高开
    def auction(self, code: str) -> dict:
        """单只标的的集合竞价快照（9:15–9:25）。竞价时段 15s 刷新（D7-15）。"""
        code = bare_code(code)
        ttl = (_TTL.AUCTION_AUCTION if session_phase()[0] == "AUCTION"
               else _TTL.AUCTION_OFF)
        return self.cached(f"auction_{code}", ttl, lambda: self._build_auction(code, ttl))

    def _build_auction(self, code: str, ttl_s: int | None = None) -> dict:
        from kagent.live.freshness import stamp

        observed_at = datetime.now().isoformat(timespec="seconds")
        c = self.client()
        mk = market_of(code)
        raw = self._retry(lambda: c.stock_auction(mk, code), tries=3, delay=0.5,
                          validate=lambda r: bool(r)) or {}
        items = raw.get("items", []) if isinstance(raw, dict) else []
        try:
            info = c.stock_symbol_info(mk, code)
            info = info[0] if isinstance(info, list) and info else (info or {})
        except Exception:  # noqa: BLE001
            info = {}
        quality = "ok" if info else "degraded"
        return {"code": code, "name": str(info.get("name") or ""),
                "pre_close": _round(_f(info.get("pre_close")), 2), "items": items,
                "meta": stamp(observed_at=observed_at, ttl_s=ttl_s, finalized=False,
                              stale=False, source="opentdx", quality=quality)}

    def board_members(self, board_symbol: str, count: int = 500) -> list[dict]:
        """板块成分股原始行情（用于「高开家数」统计）。竞价时段 60s 刷新。"""
        ttl = (_TTL.BOARD_AUCTION if session_phase()[0] == "AUCTION"
               else _TTL.REFERENCE)
        return self.cached(
            f"board_members_{board_symbol}_{count}", ttl,
            lambda: self._retry(
                lambda: self.client().stock_board_members(board_symbol, count=count),
                tries=3, delay=0.5, validate=lambda r: bool(r)) or [],
        )

    # ---- 预热
    def warm(self) -> None:
        # 先治理磁盘缓存：防止 data/cache/live 无限膨胀（约 127MB / 2,339 文件）。
        try:
            stats = self.prune_disk_cache()
            if stats.get("removed"):
                log.info("[cache] 启动清理：删除 %s 个缓存文件（%s bytes）",
                         stats["removed"], stats.get("removed_bytes", 0))
        except Exception as exc:  # noqa: BLE001 - 清理失败不影响预热
            from kagent.runtime import faults as _faults
            _faults.record("silent.live.service.warm.prune", exc, kind="degraded")
        try:
            self.market_snapshot()
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.service:1402', exc, kind="degraded")


def stat_median(xs: list[float]) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


# ---------------------------------------------------------------------------
# A3：板块轮动聚合（D7-24）
# ---------------------------------------------------------------------------

# 轮动判定阈值（纯规则，可被语义记忆覆盖；改动仍需人工确认）
ROTATION_MIN_SPREAD = 2.0      # 最强板块 − 最弱板块 ≥2pct 才算「有轮动」
ROTATION_MIN_SECTORS = 3       # 至少 3 个板块参与才算「有结构」
ROTATION_FLOW_YI = 3.0         # 板块主力净流入 ≥3 亿才算「明显吸金」
# 探针覆盖不足时**禁止用探针均值代表板块**（D12-01 实测教训见下）
ROTATION_MIN_PROBE = 5         # 参与「最强/最弱」排行的探针股下限
ROTATION_OFFICIAL_SOURCES = ("tdx", "members")   # 官方口径来源白名单


def _build_rotation(rows: list[dict], candidates: list[dict],
                    svc, client) -> dict:
    """按板块聚合涨跌停家数与主力资金，输出「强弱两极 + 轮动判定」。

    数据来源全部是 opentdx 既有字段：
    - ``belong_board`` 返回的 ``涨停数`` / ``跌停数``（板块自带计数）；
    - 成分股的 ``is_limit_up`` / ``is_limit_down`` / ``main_net``（本模块累加）。

    设计取舍（A4 边界）：
    - **只做板块级聚合**，单票资金流依旧不进入任何 SignalEvent（plan §1.2-2）；
      板块内正负相抵后噪音显著下降，才允许作为「轮动」的证据；
    - 取数失败一律返回 ``available=False``，绝不猜。

    :return: ``{available, strong, weak, spread, switching, flow_basis, note}``
    """
    if not rows:
        return {"available": False, "strong": [], "weak": [], "spread": 0.0,
                "switching": False, "flow_basis": "sector_sum", "note": "无全A数据"}

    # 探针池：**不能只取涨停股**。只取涨停股会让探针高度同质（今天涨停的
    # 全在少数几个题材），板块统计必然失真——实测曾出现「昨日首板」这类
    # 选股标签冒充「最强板块」。改为「成交额最大的活跃股」+「涨跌幅两端」，
    # 覆盖全市场风格，才谈得上「板块轮动」。
    probe_pool = [r for r in rows if not r.get("is_bj") and not r.get("is_st")]
    by_amt = sorted(probe_pool, key=lambda r: r["amount"], reverse=True)[:24]
    by_rise = sorted(probe_pool, key=lambda r: r["chg"], reverse=True)[:6]
    by_fall = sorted(probe_pool, key=lambda r: r["chg"])[:6]
    seen: set[str] = set()
    probe: list[dict] = []
    for r in [*by_amt, *by_rise, *by_fall]:
        if r["code"] in seen:
            continue
        seen.add(r["code"])
        probe.append(r)
    probe = probe[:36]
    sector: dict[str, dict] = {}
    # 板块级官方涨跌（D12-01）：belong_board 返回值里自带板块自身的
    # close / pre_close（板块指数行情），取数零成本，**优先于探针均值**。
    sector_quote: dict[str, float] = {}
    for r in probe:
        try:
            boards = svc._retry(
                lambda r=r: client.stock_belong_board(
                    market_of(r["code"]), bare_code(r["code"])),
                tries=2, delay=0.35, validate=lambda b: bool(b)) or []
        except Exception as exc:  # noqa: BLE001 - 单票查不到就跳过，不影响整体
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.service:1474', exc, kind="degraded")
            continue
        for b in boards:
            bname = str(b.get("board_symbol_name") or "")
            btype = str(b.get("board_type") or "")
            # 只保留**真实板块**：4=概念题材、12=行业分类。
            # 排除 3=地域板块，以及 5=通达信「选股条件标签」（新进指标股 /
            # 非周期股 / 基金重仓 / 最近多板 / 专精特新 / 昨日首板 …）。
            # 这些标签是选股筛选器产物，不是产业板块；放进来会让「昨日首板」
            # 「基金独门」「壳资源」冒充「最强板块」，轮动结论完全失真。
            if not bname or btype not in ("4", "12"):
                continue
            # 板块指数的涨跌幅只取决于 close/pre_close，与取到几次无关，重复覆盖安全
            if bname not in sector_quote:
                try:
                    _bc = float(b.get("close") or 0)
                    _bp = float(b.get("pre_close") or 0)
                    if _bc > 0 and _bp > 0:
                        sector_quote[bname] = _round((_bc / _bp - 1) * 100, 2)
                except (TypeError, ValueError):
                    pass
            slot = sector.setdefault(bname, {
                "name": bname, "code": str(b.get("board_symbol") or ""),
                "kind": "concept" if btype == "4" else "industry",
                "members": 0, "limit_up": 0, "limit_down": 0,
                "main_net_yi": 0.0, "chg_sum": 0.0, "leads": [],
                "chg_min": None, "chg_max": None,
            })
            slot["members"] += 1
            slot["limit_up"] += 1 if r["is_limit_up"] else 0
            slot["limit_down"] += 1 if r["is_limit_down"] else 0
            slot["main_net_yi"] += r["main_net"] / 1e8
            slot["chg_sum"] += r["chg"]
            slot["chg_min"] = r["chg"] if slot["chg_min"] is None else min(slot["chg_min"], r["chg"])
            slot["chg_max"] = r["chg"] if slot["chg_max"] is None else max(slot["chg_max"], r["chg"])
            slot["leads"].append({"code": r["code"], "name": r["name"], "chg": r["chg"]})
            # 板块自带的涨停/跌停计数取最大（同一板块多次返回同一数）
            try:
                slot["limit_up"] = max(slot["limit_up"], int(b.get("涨停数") or 0))
            except (TypeError, ValueError):
                pass
            try:
                slot["limit_down"] = max(slot["limit_down"], int(b.get("跌停数") or 0))
            except (TypeError, ValueError):
                pass

    if not sector:
        return {"available": False, "strong": [], "weak": [], "spread": 0.0,
                "switching": False, "flow_basis": "sector_sum", "note": "板块归属取数失败"}

    def finish(s: dict) -> dict:
        members = max(1, s["members"])
        leads = sorted(s["leads"], key=lambda x: x["chg"], reverse=True)[:3]
        # **主判据是涨跌停家数差**（板块自带计数，覆盖全板块成员），
        # 探针均涨幅只做参考。实测教训：若用探针均值排序，极端行情下
        # 稀土永磁 3 只探针全在 +17%~+20%，被算成「板块 +18.88%」，
        # 而全市场中位数只有 -1.10% —— 严重失真。
        net_limit = s["limit_up"] - s["limit_down"]
        probe_mean = _round(s["chg_sum"] / members, 2)
        official = sector_quote.get(s["name"])
        # D12-01：**板块涨跌幅优先用板块自身的指数行情**（close/pre_close），
        # 探针均值降级为参考。实测教训（2026-12-07 实盘）：光刻机板块 131 只
        # 成分股真实均值 -3.10%、板块指数 -3.18%，但探针池里恰好只挑到
        # 2 只跌幅榜前列的票（茂莱光学 -14.82 / 联合化学 -15.25），2 只均值
        # -14.82% 被卡片写成了「光刻机均跌 -14.9%」，夸大 4.8 倍；同一时刻
        # 人工智能板块真实 -0.36%，12 只探针里塞进两只涨停（+20.02/+20.01）
        # 后均值 +6.11%，硬造出「+19pct 结构切换」。探针池天然含涨幅榜前 6
        # 与跌幅榜前 6，均值必然被两端极值拉偏，不能代表板块。
        chg = official if official is not None else probe_mean
        return {
            "name": s["name"], "code": s["code"], "kind": s["kind"],
            "chg": chg,
            "chg_basis": "tdx_board_index" if official is not None else "probe_mean",
            "chg_source": "tdx" if official is not None else "probe",
            "probe_mean": probe_mean,        # 参考口径，永不参与排序与价差
            "probe_n": members,
            "chg_min": _round(s["chg_min"] or 0.0, 2),
            "chg_max": _round(s["chg_max"] or 0.0, 2),
            "limit_up": s["limit_up"], "limit_down": s["limit_down"],
            "net_limit": net_limit,          # 涨停 − 跌停（强弱主判据）
            "main_net_yi": _round(s["main_net_yi"], 2),
            "leads": leads,
        }

    profiled = [finish(s) for s in sector.values()]
    # 只保留**有代表性**的板块：探针股 ≥2 只。
    # 单探针板块（n=1）的"均涨幅"就是那一只票的涨幅，用它代表整个板块
    # 会得出荒谬结论（实测曾把某只涨停股所在的标签算成「最强板块 +19.99%」）。
    profiled = [x for x in profiled if x["probe_n"] >= 2]
    # D12-01：**两极只从官方口径的板块里选**。探针覆盖不足（<5 只）且拿不到
    # 板块指数的板块，其涨跌幅就是少数几只极端股的均值，不配当「最强/最弱」。
    official = [x for x in profiled if x["chg_source"] in ROTATION_OFFICIAL_SOURCES]
    if len(official) >= 2:
        ranked = official
    elif len(profiled) >= 2:
        # 官方口径不足两个板块时退回探针口径，但只接受探针覆盖达标的
        ranked = [x for x in profiled if x["probe_n"] >= ROTATION_MIN_PROBE] or profiled
    else:
        ranked = profiled
    # 排序：先比「涨停−跌停」，同分再比板块涨跌幅（官方口径优先）
    ranked.sort(key=lambda x: (x["net_limit"], x["chg"]), reverse=True)

    # 强弱两极**不重叠**：板块够多时取头尾各 3 个互不相交的板块
    n = len(ranked)
    if n >= 6:
        strong, weak = ranked[:3], ranked[-3:][::-1]
    elif n >= 2:
        half = max(1, n // 2)
        strong, weak = ranked[:half], ranked[-half:][::-1]
    else:
        strong, weak = ranked, ranked

    # 价差用**板块涨跌幅**（官方指数口径优先）衡量，与卡片展示同一口径，
    # 不再出现「展示值由 probe_mean 得出、结论却按另一个数说」的自相矛盾。
    spread = _round(strong[0]["chg"] - weak[0]["chg"], 2) if strong and weak else 0.0
    net_spread = (strong[0]["net_limit"] - weak[0]["net_limit"]) if strong and weak else 0
    # 轮动成立需要：价差够大 + 板块样本足够 + 两极的**涨跌停方向相反**（核心判据）
    switching = bool(
        spread >= ROTATION_MIN_SPREAD
        and net_spread >= 2
        and len(ranked) >= ROTATION_MIN_SECTORS
        and strong[0]["net_limit"] > 0
        and weak[0]["net_limit"] <= 0
    )
    note = (
        f"最强 {strong[0]['name']}（涨停 {strong[0]['limit_up']}/跌停 "
        f"{strong[0]['limit_down']}，净 {strong[0]['net_limit']:+d}，"
        f"{_chg_label(strong[0])}），vs 最弱 {weak[0]['name']}"
        f"（涨停 {weak[0]['limit_up']}/跌停 {weak[0]['limit_down']}，"
        f"净 {weak[0]['net_limit']:+d}，{_chg_label(weak[0])}），"
        f"净涨跌停差 {net_spread:+d}"
        if strong and weak else "板块样本不足"
    )
    return {
        "available": True,
        "strong": strong,
        "weak": weak,
        "spread": spread,
        "chg_basis": (strong[0]["chg_basis"] if strong else "probe_mean"),
        "net_spread": net_spread,       # 涨停−跌停 的两极差（更稳的强弱口径）
        "switching": switching,
        "flow_basis": "sector_sum",     # 板块级求和，非单票
        "note": note,
    }


def _chg_label(s: dict) -> str:
    """板块涨跌幅的带口径标签，**禁止把探针均值写成板块均涨**。"""
    if s.get("chg_source") == "tdx":
        return f"板块指数 {s['chg']:+.2f}%"
    return f"探针均涨 {s['chg']:+.2f}%（{s.get('probe_n', 0)} 只，口径不完整）"


def legacy_breadth_label(breadth: dict, liq_ratio: float, spread: float,
                         tech_chg: float | None = None,
                         prev_limit_up: int | None = None) -> tuple[str, list[str]]:
    """旧宽度标签（W4 起 **reference_only**，不再写进主 ``structure.type``）。

    旧名 ``classify_structure`` 仅为兼容别名保留；W4 的主结构标签来自
    ``RuleEngine.evaluate_all``，页面读 ``snap.market_read``。

    A2（D7-23）：原实现只有「情绪高潮 / 普涨 / 撤退 / 混沌」四档，全部是
    **宽度口径**（涨停家数、上涨占比），无法命名「高潮次日退潮」这种
    今天指数杀跌、昨天还是涨停潮的形态——它会落进「混沌」这个兜底桶。
    新增两档，且都排在「撤退」之前（它们比单纯弱势更具指向性）：

    - ``高潮退潮``：昨日涨停够多（≥150）+ 今日跌停抬头（≥10）+ 科技杀跌（≤−2%）
      ——典型「高位接力资金被套、获利盘兑现」；
    - ``高位杀跌``：科技跌幅大（≤−3%）且跌停显著（≥20）——杀跌更急的那一档。

    D12-01（2026-12-07 盘中实测教训）：
    当天上涨 1762 / 下跌 3678（32%）、涨停 55 / 跌停 50、创业板 −1.98%，
    是教科书级退潮，却被判成「混沌」。两个叠加原因：

    1. **「撤退」只认涨停家数**（``up_ratio<35% 且 limit_up<40``）——
       55 家涨停恰好卡在门槛上方，哪怕跌停 50 家、下跌 3678 家也不进撤退档；
    2. **「高潮退潮」要求昨日涨停 ≥150**——小基数市场（昨日 45 家）永远进不去。

    修正：把「有没有赚钱效应崩塌」与「涨停是涨还是跌」解耦成两条独立判据，
    并且都**不再被涨停家数反向否决**：

    - ``退潮``：上涨占比 ≤35%（宽度崩）+ **跌停 ≥40 家 或 跌停 ≥ 涨停**
      —— 跌停这么多说明有票在暴跌，涨停里有几只也说明不了赚钱效应；
    - ``高潮退潮``：昨日涨停不再要求 ≥150，改成「昨日涨停 ≥60 且今日腰斩」
      或「昨日 ≥150 且今日跌停抬头」任一成立即可。

    :param tech_chg: 科技强度（0.6×科创50 + 0.4×创业板）当日涨跌幅（%），
        ``None`` 时退化为不看科技维度的旧口径。
    :param prev_limit_up: 上一交易日涨停家数，``None`` 时无法判「退潮」。
    """
    from kagent.rules.thresholds import threshold_config as _tc

    def _t(key: str, default: float) -> float:
        try:
            return float(_tc("legacy_structure." + key, default))
        except (TypeError, ValueError):
            return float(default)

    up = breadth["up"]
    limit_up = breadth["limit_up"]
    limit_down = breadth["limit_down"]
    up_ratio = breadth["up_ratio"]
    # 炸板率：**这里的判定与 rules/engine.py 同口径**（炸板 /（涨停+炸板），
    # 分母只含触板样本）。修复前 breadth 从不带这个字段，本函数也就从不看它——
    # 于是「涨停不少但一半摸到板的都炸了」这种日子被判成混沌而不是撤退。
    fail_rate = breadth.get("fail_rate")
    reasons: list[str] = []

    # D12-14：空/缺失的横截面**不是**盘面结论。
    #
    # 盘前全A还没就绪时 up=limit_up=limit_down=up_ratio=0，旧实现在下面命中
    # 「up_ratio(0) < 0.35 且 limit_down(0) >= limit_up(0)」，于是把「没有数据」
    # 判成「撤退」，还给出「上涨占比 0%」「跌停 0 家 ≥涨停 0 家」这种
    # 自相矛盾的理由。与 strategy/regime.py 的修复同一口径：
    # 先确认宽度有数据，再谈结构。
    _n_total = int(breadth.get("n") or 0) or (
        int(up or 0) + int(breadth.get("down") or 0) + int(breadth.get("flat") or 0))
    if _n_total <= 0:
        return "数据缺失", ["横截面为空（全A快照未就绪或取数失败），不做结构判定"]

    if limit_up >= _t("euphoria_limit_up", 80) and up_ratio >= _t("euphoria_up_ratio", 0.70):
        reasons.append(f"涨停 {limit_up} 家 ≥{_t('euphoria_limit_up', 80):g}")
        reasons.append(f"上涨占比 {up_ratio:.0%} ≥{_t('euphoria_up_ratio', 0.70):.0%}")
        if spread >= _t("euphoria_spread", 1.0):
            reasons.append(f"小盘强于大盘 {spread:+.2f}pct")
        return "情绪高潮", reasons
    if (up >= _t("broad_advance", 3500) and limit_up >= _t("broad_limit_up", 60)
            and limit_down <= _t("broad_limit_down", 5)):
        reasons.append(f"上涨 {up} 家 ≥{_t('broad_advance', 3500):g}")
        reasons.append(f"涨停 {limit_up} 家、跌停 {limit_down} 家")
        return "普涨", reasons
    # ---- A2 新增：高潮次日退潮 / 高位杀跌 ----
    # D12-01：昨日涨停门槛从「≥150」放宽为「≥60 且今日腰斩」或「≥150 且跌停抬头」
    _prev_halved = (prev_limit_up is not None
                    and prev_limit_up >= _t("ebb_prev_halved_min", 60)
                    and limit_up <= prev_limit_up * _t("ebb_halved_ratio", 0.6))
    if (tech_chg is not None and prev_limit_up is not None
            and (prev_limit_up >= _t("ebb_prev_lu", 150) or _prev_halved)
            and limit_down >= _t("ebb_limit_down", 10)
            and tech_chg <= -_t("ebb_tech_drop", 2.0)):
        reasons.append(f"昨日涨停 {prev_limit_up} 家（高位筹码集中）")
        reasons.append(f"今日跌停 {limit_down} 家 ≥10")
        if _prev_halved:
            reasons.append(f"且今日涨停 {limit_up} 家已腰斩至昨日的 {limit_up / max(prev_limit_up, 1):.0%}")
        reasons.append(f"科技强度 {tech_chg:+.2f}% ≤−2%（获利盘兑现）")
        if liq_ratio <= _t("ebb_liq_ratio", 0.85):
            reasons.append(f"量能 {liq_ratio:.2f}x ≤0.85（缩量回踩）")
        return "高潮退潮", reasons
    if (tech_chg is not None and tech_chg <= -_t("selloff_tech_drop", 3.0)
            and limit_down >= _t("selloff_limit_down", 20)):
        reasons.append(f"科技强度 {tech_chg:+.2f}% ≤−3%")
        reasons.append(f"跌停 {limit_down} 家 ≥20")
        return "高位杀跌", reasons
    # ---- D12-01：退潮不再被「涨停家数」反向否决 ----
    # 旧判据 up_ratio<35% 且 limit_up<40：跌停 50 家、下跌 3678 家的日子
    # 只要涨停 ≥40 家就进不来，于是「崩塌」被写成「混沌」。
    # 现在：宽度崩 + 跌停显著（≥40 家或跌停多于涨停）即判退潮。
    # 跌停与涨停同为 0 时不得算作「恐慌」——0>=0 恒真会污染判据（D12-14）
    _panic = (limit_down >= _t("retreat_limit_down", 40)
              or (limit_down > 0 and limit_down >= limit_up))
    if up_ratio < _t("retreat_up_ratio", 0.35) and (
            _panic or limit_up < _t("retreat_limit_up", 40)):
        reasons.append(f"上涨占比 {up_ratio:.0%} <{_t('retreat_up_ratio', .35):.0%}"
                       f"（上涨 {up} / 下跌 {breadth.get('down', 0)}）")
        if _panic:
            reasons.append(f"跌停 {limit_down} 家（≥40 或 ≥涨停 {limit_up} 家）")
        else:
            reasons.append(f"涨停仅 {limit_up} 家")
        return "撤退", reasons
    # ---- 炸板率单独构成撤退：赚钱效应在盘中被打掉 ----
    # 与 rules/engine.py 的 R_STRUCT_01 同一阈值（25%）。缺样本（None）时不判，
    # 不能把「没触板样本」当成「0% 炸板」。
    if fail_rate is not None and fail_rate > _t("fail_retreat_rate", 0.25):
        reasons.append(f"炸板率 {fail_rate:.0%} >{_t('fail_retreat_rate', .25):.0%}"
                       f"（炸板 {breadth.get('fail_limit', 0)} 家 / "
                       f"触板 {breadth.get('touched_limit', 0)} 家）：盘中赚钱效应被打掉")
        reasons.append(f"涨停 {limit_up} 家 / 上涨占比 {up_ratio:.0%}")
        return "撤退", reasons
    reasons.append(f"涨停 {limit_up} 家 / 上涨占比 {up_ratio:.0%}")
    if fail_rate is not None:
        reasons.append(f"炸板率 {fail_rate:.0%}")
    # W4：只有**明确命中**「涨停少 + 高炸板」才叫混沌；其余回落为区间震荡。
    if (fail_rate is not None
            and limit_up < _t("chaos_limit_up", 40)
            and fail_rate >= _t("chaos_fail_rate", 0.20)):
        return "混沌", reasons
    return "震荡", reasons


# 旧名兼容：外部脚本/历史测试仍可能 import classify_structure；文档与新代码
# 一律把它当 legacy_breadth_label（reference_only），不再当主结构判定。
classify_structure = legacy_breadth_label


def _snapshot_for_rules(breadth: dict, structure_label: str = "", *,
                        large_cap_change: float | None = None,
                        small_cap_change: float | None = None,
                        large_small_diff: float | None = None) -> "MarketSnapshot":
    """把快照的 ``breadth`` dict 转成规则引擎要的 :class:`MarketSnapshot`。

    D11-04：只有带上 ``total_count``（全市场只数），规则引擎才能把
    「上涨 ≥3500 家」「涨停 ≥60 家」这类绝对阈值换算成占比比较——
    否则 A 股扩容后阈值会被动变松。
    """
    from kagent.contracts.market import MarketSnapshot

    _large = large_cap_change if large_cap_change is not None else breadth.get("large_chg")
    _small = small_cap_change if small_cap_change is not None else breadth.get("small_chg")
    _diff = (large_small_diff if large_small_diff is not None
             else breadth.get("large_small_diff"))
    return MarketSnapshot(
        as_of=str(breadth.get("as_of") or ""),
        limit_up=int(breadth.get("limit_up") or 0),
        limit_down=int(breadth.get("limit_down") or 0),
        fail_limit=int(breadth.get("fail_limit") or 0),
        limit_up_ratio=float(breadth.get("limit_up_ratio") or 0.0),
        advance_count=int(breadth.get("up") or 0),
        decline_count=int(breadth.get("down") or 0),
        large_cap_change=float(_large or 0.0),
        small_cap_change=float(_small or 0.0),
        large_small_diff=float(_diff or 0.0),
        total_count=int(breadth.get("n") or 0),
    )


def next_trading_day(now: datetime | None = None, n: int = 1) -> str:
    """"下一个交易日"的正确语义：**还没开盘时，今天就是下一个交易日**。

    ⚠️ 这里踩过一个会让整个"次日验证"错位的坑：
    ``calendar.next_trading_day`` 是**从次日起算**的（它自己的契约，没错），
    但本函数直接转手调用它，于是 12-09 早上 05:53（今天还是交易日）返回了 12-10。
    后果连锁：判断卡的「次日 09:15 验证」、行动台的「下一交易日计划」、
    验证清单的日期全部往后错一天。

    现在的口径（与交易者说"下一个交易日"一致）：

    - 今天是交易日且**尚未收盘**（<15:00）→ 返回**今天**；
    - 今天是交易日但已收盘 → 返回次日起算的下一个交易日；
    - 今天不是交易日（周末/休市）→ 返回次日起算的下一个交易日。

    :param n: ``n>=2`` 时表示"再往后数 n-1 个交易日"（在上一结果基础上递推）。
    """
    from kagent.data.calendar import is_trading_day
    from kagent.data.calendar import next_trading_day as _next

    now = now or datetime.now()
    n = max(1, int(n or 1))
    base = now
    # 今天仍是交易日且未收盘 → 今天就是"下一个交易日"
    if is_trading_day(now) and now.hour < 15:
        first = now.date().isoformat()
        if n == 1:
            return first
        # 往后递推 n-1 个
        return _next(now.date(), n - 1)
    return _next(now, n)


def next_phase_check(now: datetime | None = None) -> str:
    """下一个**尚未到点**的时间轴检查节点（YYYY-MM-DD HH:MM）。

    ``next_trading_day()`` 在 15:00 前返回“今天”，它表达的是“下一个交易日”，
    不是“下一次验证”。旧代码拿它拼 ``09:15``，于是 09:44 的页头还写
    “下一验证 09:15 · 已到点”。这里按当日时间轴向前找下一个节点：
    与 ``market_segment`` 使用同一条边界表：盘前 08:30 → 集合竞价 09:15 →
    等开盘 09:25 → 开盘 09:30 → 10:00 → 午休 11:30 → 午后重开 13:00 →
    13:05 → 尾盘 14:00 → 收盘竞价 14:57 → 15:00 → 复盘 15:30 → 16:30。
    过 16:30 或非交易日回到下一交易日 08:30。
    """
    from kagent.data.calendar import is_trading_day

    now = now or datetime.now()
    if not is_trading_day(now):
        return f"{next_trading_day(now)} 09:15"
    hm = now.hour * 60 + now.minute
    today = now.date().isoformat()
    for target in (8 * 60 + 30, 9 * 60 + 15, 9 * 60 + 25, 9 * 60 + 30,
                   10 * 60, 11 * 60 + 30, 13 * 60, 13 * 60 + 5,
                   14 * 60, 14 * 60 + 57, 15 * 60, 15 * 60 + 30, 16 * 60 + 30):
        if hm < target:
            return f"{today} {target // 60:02d}:{target % 60:02d}"
    return f"{next_trading_day(now)} 08:30"


def session_phase(now: datetime | None = None) -> tuple[str, str]:
    """返回 (phase, 说明)。周末/法定休市/盘后 → IDLE。

    ⚠️ 盘前（开盘前到 09:15 之前）**不是**"盘后空闲"。
    曾经 08:30~09:15 一律返回 IDLE「盘后空闲」，于是早晨打开系统时
    时间轴显示"今天已收盘"、竞价面板停在昨天的数据上——
    盘前和收盘后是两个完全不同的决策场景，必须分开。
    """
    from kagent.data.calendar import is_trading_day

    now = now or datetime.now()
    hm = now.hour * 60 + now.minute
    if now.weekday() >= 5:
        return "IDLE", "周末 · 复盘判断挂起，待下一交易日验证"
    if not is_trading_day(now):
        return "IDLE", "法定休市 · 复盘判断挂起，待下一交易日验证"
    if 510 <= hm < 555:      # 08:30-09:15：盘前（预案已出、等竞价）
        return "PREMARKET", "盘前 · 预案已就绪，等 09:15 竞价"
    if hm < 510:             # 08:30 之前：清晨，尚未进入盘前流程
        return "PREMARKET", "盘前 · 尚未到盘前流程（08:30 后出预案）"
    if 555 <= hm < 565:      # 09:15-09:25
        return "AUCTION", "集合竞价"
    if 565 <= hm < 570:
        # 注意是 `<` 不是 `<=`：570 = 09:30 已经是**开盘**，属于 OPEN_VERIFY。
        # 写成 `<=` 会让开盘第一分钟仍被标成"竞价撮合中"（实测的边界 bug）。
        return "AUCTION", "竞价撮合中"
    if 570 <= hm < 600:
        return "OPEN_VERIFY", "开盘 30 分钟验证"
    if 690 <= hm < 780:
        return "INTRADAY_MONITOR", "午间休市（13:00 恢复）"
    if 600 <= hm < 840:
        return "INTRADAY_MONITOR", "盘中监控"
    if 840 <= hm < 900:
        return "T_WINDOW", "尾盘 · 做 T 全天盘中可做（14:00 后收尾）"
    if 900 <= hm < 1020:
        return "CLOSE_JOURNAL", "收盘日志"
    return "IDLE", "盘后空闲 · 复盘判断挂起"


def market_segment(now: datetime | None = None) -> tuple[str, str]:
    """精确的市场机制时段（与 workflow 阶段分开）。

    ``session_phase`` 回答“用户现在在哪个工作台”，这里回答“交易所现在处于
    什么机制”：集合竞价、等开盘、开盘验证、上午、午休、午后重开、下午、
    尾盘、收盘集合竞价、收盘后、复盘/预案。两套轴分开后，午休不会被
    继续标成 ``INTRADAY_MONITOR``，9:25–9:30 也不会被叫“竞价撮合中”。

    这是后端唯一精确时间口径；UI 时段提示、LLM 门控和轮询节奏应从这里派生。
    """
    from kagent.data.calendar import is_trading_day

    now = now or datetime.now()
    hm = now.hour * 60 + now.minute
    if now.weekday() >= 5 or not is_trading_day(now):
        return "CLOSED", "非交易日"
    if hm < 8 * 60 + 30:
        return "PREMARKET", "盘前准备（08:30 进入流程）"
    if hm < 9 * 60 + 15:
        return "PREMARKET", "盘前 · 等 09:15 集合竞价"
    if hm < 9 * 60 + 25:
        return "CALL_AUCTION", "开盘集合竞价"
    if hm < 9 * 60 + 30:
        return "PREOPEN_WAIT", "开盘价已形成，等待 09:30 连续竞价"
    if hm < 10 * 60:
        return "OPENING", "开盘 30 分钟验证"
    if hm < 11 * 60 + 30:
        return "MORNING", "上午连续交易"
    if hm < 13 * 60:
        return "LUNCH", "午间休市 · 不调 LLM、不产生新方向"
    if hm < 13 * 60 + 5:
        return "PM_REOPEN", "午后重开观察 · 等数据稳定"
    if hm < 14 * 60:
        return "AFTERNOON", "下午连续交易"
    if hm < 14 * 60 + 57:
        return "TAIL", "尾盘收尾（14:57 起收盘集合竞价）"
    if hm < 15 * 60:
        return "CLOSE_AUCTION", "收盘集合竞价"
    if hm < 15 * 60 + 30:
        return "POST_CLOSE", "收盘确认 / 数据落定"
    if hm < 16 * 60 + 30:
        return "REVIEW_PLAN", "复盘与次日预案"
    return "CLOSED", "盘后"


def market_open_now(now: datetime | None = None) -> bool:
    """真实**连续竞价**是否进行中（排除周末、法定休市、午休）。

    ⚠️ 区间边界是踩过的坑（P0-3e）：原来写 ``555 <= hm < 690``，
    555 分钟 = **9:15**，于是集合竞价被当成开盘——9:15 只有虚拟撮合、没有连续
    成交，任何「盘中」口径（快照刷新、监控告警、持仓体检）在这 15 分钟里
    都在对一份并不存在的盘中数据工作。

    现在：``570``（**9:30**）起；下午 ``780``（13:00）– ``900``（15:00）。
    9:30 之前的集合竞价由 ``session_phase()`` 表达为 ``AUCTION``，
    「现在是不是竞价」与「现在是不是开盘」是两件事，不能共用一个判断。
    """
    from kagent.data.calendar import is_trading_day

    now = now or datetime.now()
    if not is_trading_day(now):
        return False
    hm = now.hour * 60 + now.minute
    return (570 <= hm < 690) or (780 <= hm < 900)


def is_lunch_break(now: datetime | None = None) -> bool:
    """是否处于午间休市（11:30–13:00）。

    午休没有新的成交，行情基本静止，但系统仍在轮询——若不降频，会持续
    消耗 opentdx 取数配额与 **LLM 调用**（阶段分析 / 叙述重算都按脉冲触发）。
    所有"该不该刷新/调模型"的判断统一走这里，避免各处时点写错。
    """
    from kagent.data.calendar import is_trading_day

    now = now or datetime.now()
    if now.weekday() >= 5 or not is_trading_day(now):
        return False
    hm = now.hour * 60 + now.minute
    return 690 <= hm < 780
