"""UI v2 API：真实行情 + 挂起判断 + 证据链 + 讨论流。

对外只读为主，唯一写接口是人工对判断/告警的二次确认（留痕，不下单）。
所有响应带 ``meta.source / quality / collected_at``，前端据此显示数据质量角标。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import types
import time
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from typing import Callable

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from kagent.data.limit_rules import chase_open_max, t_dev_pct
from kagent.live import archive, decisions_store, fills_store, holdings_store, pool_store
from kagent.live.fast import FastTicker
from kagent.live.monitor import AlertHub, alert_to_message, evaluate
from kagent.live.verify import VerificationEngine
from kagent.live.action import build_action
from kagent.live.auction import auction_verdict, intraday_t, summarize_auction, summarize_board_open
from kagent.config import settings
from kagent.runtime import faults
from kagent.live.analyst import PROFILES, PhaseAnalyst, analysis_to_message
from kagent.live.decision_audit import (
    build as build_decision_audit,
    build_action_events as build_decision_action_events,
)
from kagent.live.judgements import (
    apply_narrative_fields,
    build_alerts,
    build_judgements,
    build_verification,
    build_watchlist,
)
from kagent.live.narrator import get_narrator
from kagent.live.pulse import TRADING_PHASES, llm_allowed, poll_interval
from kagent.live.service import (
    LiveMarketService,
    # ⚠️ 本模块里**没有直接调用** candidate_rows，但它是 ``kagent.live.api``
    # 对外暴露的一部分（测试与调用方写 ``api.candidate_rows``）。
    # ruff 的 F401 只看语法，看不到这种模块属性式的再导出 ——
    # 自动修复删掉它会让 ``api.candidate_rows`` 变成 AttributeError。
    # （本文件末尾还有 _LiveApiModule.__getattr__ 的转发机制，很容易误判。）
    candidate_rows,  # noqa: F401 - 模块级再导出（见上方说明），不要删
    is_lunch_break,
    market_open_now,
    market_segment,
    next_phase_check,
    next_trading_day,
    session_phase,
)
from kagent.data.enums import PERIOD
from kagent.strategy import gating, history_stats, kelly, playbook, regime
from kagent.strategy import selection as strategy_selection
from kagent.strategy.paper_engine import get_engine as get_paper_engine
from kagent.strategy.paper_engine import persist_engine as persist_paper_engine
from kagent.strategy.paper_engine import reset_engine as reset_paper_engine
from kagent.strategy.paper_engine import state_warning as paper_state_warning

router = APIRouter(prefix="/api/v2", tags=["ui-v2"])

# 热门前二概念的成分取数档位：500 档会把 芯片(949)/机器人概念(1245) 截掉一半，
# 导致「主线内还有可买票」直接漏掉（D15-30）。2000 档是 minute_review 同款。
HOT_CONCEPT_MEMBERS = 2000

# 入场模板的日 K 请求上限：0 = 不截断（只对通过「廉价模板粗筛」的票取日 K）。
# D15-30：旧值 24 把今天 321 只热概念粗筛候选 / 404 只全市场粗筛候选砍到 24，
# 194 个全市场模板命中只剩 2 个露出。截断必须显式（truncated_n），不能默认砍。
SETUP_KLINE_MAX = 0
# 模板命中输出上限：0 = 全部输出（rank 全量排序）。旧实现 rank(limit=5) 只露 5 只，
# 与 passed_n 不一致；现在 items 全部给出，前端按需折叠。
SETUP_OUTPUT_MAX = 0
# 进入盘中 7 闸确认（monitor）的 setup 候选上限：每只要 svc.stock（约 0.1-0.2s），
# 79 只都拉会拖慢 30s 脉冲；只把排名最靠前的 N 只接入盘中确认，其余仍在前端观察。
SETUP_MONITOR_MAX = 10
SETUP_PLAN_MAX = 10

# 日 K 进程内缓存：(today, id(client), code) -> bars。模板只需要「今天以前」的
# 20 日高点/回撤，同一天内不变；首次建仓/首屏一次取数，之后复用，避免 30s 脉冲
# 每次都为同一批候选重复请求日 K。
_KLINE_CACHE: dict[tuple[str, int, str], list[dict]] = {}
_KLINE_CACHE_DAY = ""
_KLINE_LOCK = threading.RLock()


def _daily_kline(code: str, client, today: str) -> list[dict]:
    """取 30 根日 K；同一天同一 client 的同一只票只请求一次。失败返回 []。"""
    global _KLINE_CACHE_DAY
    if client is None:
        return []
    key = (today, id(client), code)
    with _KLINE_LOCK:
        if _KLINE_CACHE_DAY != today:
            _KLINE_CACHE.clear()
            _KLINE_CACHE_DAY = today
        hit = _KLINE_CACHE.get(key)
    if hit is not None:
        return hit
    from kagent.live.service import market_of

    kl = client.stock_kline(market_of(code), code, PERIOD.DAILY, start=0, count=30) or []
    if kl:
        with _KLINE_LOCK:
            _KLINE_CACHE[key] = kl
    return kl

_service: LiveMarketService | None = None
_service_lock = threading.Lock()
# D11-08：被拆出去的子模块与这里必须用**同一个** dict，因此统一来自 api_state
from kagent.live import api_state
from kagent.live.api_state import (_cache, _narrative, _narrative_fail, get_analyst, set_analyst)
_decisions: list[dict] = []
_decisions_lock = threading.Lock()
# 叙述缓存：key -> (fields, meta)。
# key = f"{as_of}#{指纹}"，指纹来自**关键行情数值**（见 _narrative_key）。
# 旧实现只用 as_of（交易日）做 key，导致「一天只算一次」：盘中 09:45 生成的
# 叙述会一直沿用到 14:00，即使涨停从 43 家变到 200 家——这是「盘中缺少逻辑性」
# 的直接原因（问题 2 的第二层）。
# 现在行情关键数值一变就重新生成，但同一数值组合只算一次（成本可控）。
_enriching: set[str] = set()
BOOTSTRAP_TTL = 45          # 盘后/默认
BOOTSTRAP_TTL_TRADING = 30  # 交易时段（与快照脉冲对齐）

# 实时告警环（SSE 推送 + 后台轮询，交易时段才跑）
_alerts = AlertHub()
# 历史页首次打开时的「补建市场段」只做一次（进程级）
_archive_backfilled = False
# 测试模式（KAGENT_API_TEST_MODE=1）：禁止任何「写仓库 data/」的副作用
# （每日快照落盘、历史补建）。这些副作用会让测试污染工作区，也让用例依赖机器状态。
API_TEST_MODE = os.getenv("KAGENT_API_TEST_MODE") == "1"

# 盘中实时验证引擎（问题1）：按脉冲对判断卡的证伪/确认点求值，写徽章
_verifier = VerificationEngine()

# 1s 逐笔层 + 分阶段分析器（阶段分析按 profile 限频，LLM 不可用则模板）
_fast: FastTicker | None = None

_analysis_state: dict = {"seq": 0, "latest": None}
_analysis_lock = threading.Lock()

# 告警 → 讨论流消息环（同一告警只生成一次；SSE /messages 重连可补）
_messages: list[dict] = []
_msg_lock = threading.Lock()
MAX_MESSAGES = 80
NARRATIVE_RETRY_S = 300
NARRATIVE_RETRY_MAX_S = 1800
MAX_NARRATIVE_FAILS = 3

# 数据脉冲状态（D7-15）：每次后台刷新 + 告警评估完成后自增，
# SSE /stream 监测到 seq 变化就推一条轻量 pulse 事件，前端收到再拉 REST 缓存。
_pulse_state: dict = {"seq": 0, "phase": "", "collected_at": "", "alerts_seq": 0,
                      "last_run": "", "duration_ms": 0}
_pulse_lock = threading.Lock()
# action / bootstrap 都是重构建：并发请求（前端首屏 + pulse 里 4 次 action()）
# 必须单飞，避免同一秒内重复扫全市场/重复算策略。锁只包构建，不包返回。
_action_build_lock = threading.Lock()
_bootstrap_build_lock = threading.Lock()

# D11-10：上一交易日的动作档位（滞回输入）。按交易日隔离——跨日重置，
# 否则昨天的「开仓」会把今天的档位黏住。
_prev_action: dict = {"as_of": "", "action": ""}

# D11-29：建仓确认状态机（跨脉冲延续；跨交易日自动清零）。
# 它记录「每只票连续几次站在买点区间内」与「当日是否已作废」。
from kagent.live.entry_gate import EntryTracker as _EntryTracker  # noqa: E402

_entry_tracker = _EntryTracker()

# 自选持续观察（P_STOCK_01）：
# - ``_watch_session`` 保存「上一次看到的行情」，用来判定**变化**（而不是阈值）；
# - ``_watch_runner`` 是独立单线程消费者——LLM 慢绝不能拖住脉冲线程。
from kagent.live import watchlist as watchlist_mod  # noqa: E402

_watch_session = watchlist_mod.WatchSession()
_watch_runner: watchlist_mod.WatchRunner | None = None
_watch_lock = threading.RLock()
# 当日已入队过的 (code, kind)，避免同一天同一类事件重复排队（脉冲 30s 一次会重复命中）
_watch_fired: dict[str, set[str]] = {}


def _watch_as_of(snap: dict) -> str:
    return str((snap or {}).get("as_of") or datetime.now().strftime("%Y-%m-%d"))


def _watch_analyze(code: str, trigger: str) -> object:
    """复算回调（跑在 watch 线程里）。"""
    from kagent.live.api_stock_analysis import _holding_of
    from kagent.live.stock_analyst import get_analyst

    rec = get_analyst().analyze(code, trigger=trigger, holding=_holding_of(code))
    try:
        from kagent.live import stock_memory

        stock_memory.append(rec)
    except Exception as _exc:  # noqa: BLE001
        faults.record("api.watch.persist", _exc, kind="persist_failed")
    return rec


def _watch_on_result(code: str, analysis: object) -> None:
    """复算完成：写回自选摘要 + 进信号账本（可兑现样本）。"""
    try:
        watchlist_mod.update_after_analysis(code, analysis)
    except Exception as _exc:  # noqa: BLE001
        faults.record("api.watch.update", _exc, kind="persist_failed")
    try:
        from kagent.strategy import ledger as signal_ledger

        signal_ledger.freeze_stock_analysis(analysis)
    except Exception as _exc:  # noqa: BLE001
        faults.record("api.watch.ledger", _exc, kind="persist_failed")


def _watch_on_alert(alert: dict) -> None:
    """结论变化 → 走现有告警通道（SSE + 讨论流），前端零改动即可收到。"""
    try:
        fresh = _alerts.push([alert])
        _record_messages(fresh)
    except Exception as _exc:  # noqa: BLE001
        faults.record("api.watch.alert", _exc)


def _ensure_watch_runner() -> watchlist_mod.WatchRunner:
    global _watch_runner
    with _watch_lock:
        if _watch_runner is None:
            _watch_runner = watchlist_mod.WatchRunner(
                analyze_fn=_watch_analyze,
                on_result=_watch_on_result,
                on_alert=_watch_on_alert,
            )
            _watch_runner.start()
        return _watch_runner


def _observe_watchlist(snap: dict, phase: str) -> None:
    """脉冲里的自选观察。**永不抛**——观察失败不影响告警与纸面账户。"""
    try:
        items = watchlist_mod.list_items()
        if not items:
            return
        as_of = _watch_as_of(snap)

        # 跨日重置：结构类型与金额口径跨日不可比，基线清零
        if _watch_fired.get("__as_of__") != {as_of}:
            _watch_fired.clear()
            _watch_fired["__as_of__"] = {as_of}
            _watch_session.roll()

        hits = watchlist_mod.observe(snap, items, _watch_session)

        # 定时兜底：到点的也排进去（同样受日级去重，一天最多一次 due）
        for code in watchlist_mod.due(items):
            hits.append(watchlist_mod.ObserveHit(
                code, next((i.get("name") or "" for i in items if i["code"] == code), ""),
                "due", f"距上次分析已满 {int(poll_interval(phase))}s 观察窗口",
                "info", "watch"))

        if not hits:
            return
        # 午休不调 LLM（与 pulse.llm_allowed 同口径）：事件仍然记下，13:00 后补算
        if not llm_allowed():
            return

        runner = _ensure_watch_runner()
        for hit in hits:
            fired = _watch_fired.setdefault(hit.code, set())
            if hit.kind in fired:
                continue          # 当天同类事件只排一次
            fired.add(hit.kind)
            runner.submit(hit)
    except Exception as _exc:  # noqa: BLE001
        faults.record("api.watch.observe", _exc)


def _narrative_backoff(attempts: int) -> float:
    """失败冷却：300s 起指数退避，封顶 1800s。"""
    return min(NARRATIVE_RETRY_S * (2 ** max(attempts - 1, 0)), NARRATIVE_RETRY_MAX_S)


def get_service() -> LiveMarketService:
    global _service
    with _service_lock:
        if _service is None:
            _service = LiveMarketService()
        return _service


_CONCEPT_WARMER_STARTED = False


def _start_concept_warmer_once() -> None:
    """概念线预热线程：只启动一次，后台慢慢算，绝不阻塞首屏。"""
    global _CONCEPT_WARMER_STARTED
    if _CONCEPT_WARMER_STARTED:
        return
    _CONCEPT_WARMER_STARTED = True
    try:
        from kagent.live import theme_lines_source

        svc = get_service()

        def _hot() -> list[dict]:
            snap = svc.snapshot_peek() or {}
            return snap.get("hot_concepts") or []

        theme_lines_source.start_concept_warmer(svc, _hot)
    except Exception as exc:  # noqa: BLE001 - 预热失败不影响服务
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:265', exc, kind="degraded")


def warm() -> None:
    """后台预热（应用启动时调用，避免首个请求等 2–3 秒）。"""
    # 2026-12-24：tdxview 数据源/数据库（canonical Parquet + DuckDB DataService）。
    # 后台初始化 DuckDB 视图；缺失/失败仅记录日志，历史分时会回退本地 parquet。
    try:
        from kagent.data import api as market_data

        if market_data.warm():
            import logging

            logging.getLogger(__name__).info("[tdxview] 本地数据源已就绪（canonical warehouse）")
    except Exception as exc:  # noqa: BLE001 - 可选数据源不能阻塞预热
        from kagent.runtime import faults as _faults
        _faults.record("silent.live.api.warm.tdxview", exc, kind="degraded")
    try:
        get_service().warm()
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:275', exc, kind="degraded")
    # 概念线预热线程：独立于快照，慢慢算，绝不阻塞首屏
    _start_concept_warmer_once()


# ---------------------------------------------------------------- 策略层（kagent.strategy）
# 四件事：①今天的市场状态（结构市 / 无主线轮动）②判断门控（听哪张卡）
# ③这个标的今天买不买得到 ④凯利仓位。全部纯规则，LLM 不参与。

def _worst_index_chg(snap: dict) -> float | None:
    """主要指数当日最差涨跌幅（%）：创业板 / 科创50 / 中证1000 取最小。

    「指数破位」是盘中最早能看到的塌陷信号（2026-12-07 14:11 创业板 −2.07%
    先于宽度统计出现），因此用它作为防御态的联动输入（D12-03）。
    """
    idx = {x.get("code"): x for x in (snap.get("indexes") or [])}
    vals = [float(idx[c]["chg"]) for c in ("399006", "000688", "000852")
            if c in idx and idx[c].get("chg") is not None]
    return min(vals) if vals else None


def strategy_context(snap: dict, svc) -> dict:
    """取市场状态因子（带缓存）并给出 regime + 可选替代候选。

    取数放在 ``regime_factors.collect_cached``（按交易日缓存），任何一步失败都降级为
    ``None`` 因子，由 ``classify_regime`` 标注「证据不足」并压低仓位——不猜。
    """
    factors: dict = {}
    try:
        from kagent.live import regime_factors
        rows = (snap.get("_rows") or [])
        client = svc.client() if hasattr(svc, "client") else None
        if client is not None:
            factors = regime_factors.collect_cached(snap, rows, client, svc)
    except Exception:  # noqa: BLE001 - 因子取不到不影响行动台主体
        factors = {}
    rg = regime.classify_regime(
        snap.get("breadth") or {},
        persist_ratio=factors.get("persist_ratio"),
        concentration=factors.get("concentration"),
        streak_max=factors.get("streak_max"),
        dominance=factors.get("dominance"),
        prev_limit_up=snap.get("_prev_limit_up"),
        structure_type=(snap.get("structure") or {}).get("type"),
        concentration_basis=str(factors.get("concentration_basis") or ""),
        index_drop=_worst_index_chg(snap),
        streak_coverage=factors.get("streak_coverage"),
    )
    return {"regime": rg, "factors": factors, "service": svc, "snap": snap}


def _alternatives_for(snap: dict, svc, *, with_setups: bool = True) -> dict:
    """龙头封死时的替代候选 + 入场模板（2026-12-16 接线修复，D15-30）。

    旧链路有两个互相打架的预筛，导致「能买 + 赔率够」的机会被吞：
      * 先让全市场 5030 只过 ``selection.evaluate_member``（要求量比 ≥ 1.0），
        再用这个通过集去卡 ``_setups_for``；而回踩模板要求量比 ≤ 0.8 → 交集为空；
      * ``_setups_for`` 还丢掉 ``chg < 0``（回踩允许 > -6%），并按成交额只取前 24。

    现在：
      1. 候选 rows 统一取自快照 ``_candidates``（ST/北交已被排除，含 chg_5d/20d、
         mv_yi、main_net_yi 等完整字段），成员来自热概念 **全量档**（2000）；
      2. 选股打分（``selection.build_candidates``）与模板精算（``_setups_for``）
         **各自独立**地对同一批 rows 运行——不再拿 selection 的通过集当模板前置；
      3. 模板只按「不依赖日 K 的模板粗筛」决定补哪些日 K，不设 24 只/5 只截断；
         截断数量一律显式写进 ``truncated_n`` / ``output_truncated_n``。
    """
    hot = (snap.get("hot_concepts") or [])[:2]
    by_code = {
        str(r.get("code") or ""): r
        for r in (snap.get("_candidates") or []) if r.get("code")
    }
    rows: list[dict] = []
    seen: set[str] = set()
    if svc is not None:
        for h in hot:
            bcode = h.get("code")
            if not bcode:
                continue
            try:
                members = svc.board_members(bcode, count=HOT_CONCEPT_MEMBERS) or []
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record('silent.live.api:340', exc, kind="degraded")
                continue
            for m in members:
                code = str(m.get("code") or "")
                if not code or code in seen:
                    continue
                base = by_code.get(code)
                if base is None:
                    continue       # ST / 北交 / 快照没有基础字段 → 不属于候选池
                seen.add(code)
                row = dict(base)
                # ``_candidates`` 来自全 A 行，只有 ``main_net``（元）；模板/选股都读
                # ``main_net_yi``（亿）。这里补上，避免再出现「缺字段=净流出 0」。
                if row.get("main_net_yi") is None and row.get("main_net") is not None:
                    row["main_net_yi"] = float(row.get("main_net") or 0) / 1e8
                rows.append(row)

    if not rows:
        note = ("没有可用热概念，无法给替代候选" if not hot
                else "板块成分取数失败或候选池里没有可买的票")
        return {"items": [], "rejected_n": 0, "rejected_sample": [], "scanned_n": 0,
                "passed_n": 0, "note": note, "basis": "前置过滤：快照候选池",
                "hot_members_n": 0}
    out = strategy_selection.build_candidates(
        rows, sector_limit_ups=int(hot[0].get("limit_ups") or 0))
    out["basis"] = (f"来源：{' + '.join(h.get('name', '') for h in hot)} 真实成分"
                    f"（全量 {HOT_CONCEPT_MEMBERS} 档）· 快照候选池")
    out["hot_members_n"] = len(rows)
    # ---- 入场模板（中军蓄势 / 回踩确认）----
    # 2026-12-23 性能修复：模板会对粗筛候选逐只补日 K；当方法开关/regime/门控
    # 任一不允许开新仓时，setup 根本不会进入 plan/allocations，NO_TRADE 仍扫
    # 全市场 1437 只是纯浪费。此时只保留轻量的替代候选（watch_only），跳过模板。
    if not with_setups:
        out["setups"] = {"available": True, "items": [], "skipped": True,
                         "note": "仅观察模式：未允许自动开仓，跳过入场模板的逐只日K扫描"}
    else:
        try:
            out["setups"] = _setups_for(rows, svc, hot, today=str(snap.get("as_of") or ""))
        except Exception as exc:  # noqa: BLE001 - 模板失败不影响替代候选
            out["setups"] = {"available": False, "items": [],
                             "note": f"入场模板不可用（{type(exc).__name__}）"}
    return out


def _setups_for(rows: list[dict], svc, hot: list[dict], today: str = "") -> dict:
    """对候选行跑入场模板（中军蓄势 / 回踩确认）。

    D15-30 接线修复：
    - 预筛改用 ``entry_setups.cheap_setup_candidate``：中军/回踩**各自**的
      非日 K 条件，删除旧的 ``chg<0 → skip`` 与 selection 的 ``vol_ratio≥1`` 前置；
      回踩（量比 ≤0.8、允许 chg>-6%）因此真正可达；
    - 不再按成交额取前 24：所有过廉价粗筛的行都补日 K（``SETUP_KLINE_MAX=0``）；
    - 不再只输出前 5：``items`` 返回全部命中，``passed_n`` 与 ``len(items)`` 一致；
      截断时 ``truncated_n`` / ``output_truncated_n`` 显式报数。
    """
    from kagent.strategy import entry_setups as es

    if not rows or svc is None:
        return {"available": False, "items": [], "note": "无候选或服务不可用"}

    # 1) 不依赖日 K 的模板粗筛：只有「可能命中任一模板」的票才值得补日 K。
    #    按代码去重：一只票常同时属于多个热概念，不去重会重复出现在候选里。
    seen_codes: set[str] = set()
    pre: list[dict] = []
    for r in rows:
        code = str(r.get("code") or "")
        if not code or code in seen_codes:
            continue
        row = dict(r)
        if row.get("main_net_yi") is None and row.get("main_net") is not None:
            row["main_net_yi"] = float(row.get("main_net") or 0) / 1e8
        if not es.cheap_setup_candidate(row):
            continue
        seen_codes.add(code)
        pre.append(row)

    coarse_n = len(pre)
    truncated_n = 0
    if SETUP_KLINE_MAX and SETUP_KLINE_MAX > 0 and len(pre) > SETUP_KLINE_MAX:
        # 显式截断（默认 0=不截断）；若被外部调小，按成交额取前 N 并报数。
        pre.sort(key=lambda x: -(float(x.get("amount") or 0)))
        truncated_n = len(pre) - SETUP_KLINE_MAX
        pre = pre[:SETUP_KLINE_MAX]

    enriched: list[dict] = []
    client = svc.client() if hasattr(svc, "client") else None
    kline_failed: list[str] = []
    for r in pre:
        row = dict(r)
        try:
            if client is not None:
                kl = _daily_kline(str(r.get("code") or ""), client, today)
                if not kl:
                    raise ValueError("日K为空")
                # today 必须传：日 K 末根就是当日，不排除会让 dd_20d 变负
                row = es.enrich_with_kline(row, kl, today=today)
        except Exception as exc:  # noqa: BLE001 - 单只日 K 失败不影响其它
            # 关键区别：日 K 拿不到的票**不能**混进 enriched 当「不匹配」。
            # 少了 high_20d/dd_20d，它会以「距 20 日高点不符」这种理由被淘汰，
            # 用户看到的是「这票不行」，真相是「我们没数据」——两种结论方向相反。
            # 所以这里剔除并如实计入 kline_failed。
            from kagent.runtime import faults

            faults.record("live.setups.kline", exc, kind="degraded")
            kline_failed.append(str(r.get("code") or ""))
            continue
        enriched.append(row)

    sector_lu = int(hot[0].get("limit_ups") or 0) if hot else 0

    # P2-1（D15-14）：把当日区间证据真正递给入场模板。
    # 此前 ``entry_setups.evaluate_setup`` 有 ``iv_evidence`` 形参、``iv_evidence.py``
    # 有纯函数与测试，但生产代码**一处都没调用** —— ``entered_kagent`` 恒 0。
    # 只叠分（±15 上限），不改任何准入闸门；读不到 = 无证据，不是负面证据。
    # W1：区间证据方向/校准未过样本外验证，默认不参与 setup score。
    # 关闭时连读取都不做（避免无谓的 IO）；显式打开才回到旧路径。
    from kagent.strategy import method_switches

    _ev_map = {}
    if method_switches.iv_score_enabled():
        try:
            from kagent.live import iv_evidence as _iv_ev

            _ev_map = _iv_ev.evidence_for_codes(
                [str(r.get("code") or "") for r in enriched], str(today))
        except Exception as _exc:  # noqa: BLE001 - 证据只是加分项，失败不影响模板
            from kagent.runtime import faults as _faults

            _faults.record("live.setups.iv_evidence", _exc, kind="degraded")
            _ev_map = {}

    got: list[es.Setup] = []
    rejected: list[str] = []
    for r in enriched:
        s, why = es.evaluate_setup(
            r, sector_limit_ups=sector_lu,
            iv_evidence=_ev_map.get(str(r.get("code") or "")))
        if s is None:
            if len(rejected) < 5:
                rejected.append(f"{r.get('name') or r.get('code')}：{why}")
            continue
        got.append(s)

    ranked = es.rank(got, limit=(SETUP_OUTPUT_MAX if SETUP_OUTPUT_MAX > 0 else max(len(got), 1)))
    rows_by_code = {str(r.get("code") or ""): r for r in enriched}
    by_kind: dict[str, int] = {}
    for s in got:
        by_kind[s.kind] = by_kind.get(s.kind, 0) + 1

    # 模板命中 → 带买点区间与「此刻能不能买」的 actionability，供前端/monitor 直接使用。
    from kagent.strategy.actionability import classify_execution

    items: list[dict] = []
    for s in ranked:
        item = s.to_dict()
        row = rows_by_code.get(s.code) or {}
        zone = [round(s.entry * 0.99, 2), round(s.entry * 1.01, 2)]
        item["entry_zone"] = zone
        try:
            ex = classify_execution(
                code=s.code, name=s.name, close=s.close,
                pre_close=float(row.get("pre_close") or 0),
                high=row.get("high"), open_=row.get("open"), low=row.get("low"),
                chg=s.chg, amount=row.get("amount"),
                entry_zone=(zone[0], zone[1]),
            )
            item["actionability"] = ex.to_dict()
        except Exception as exc:  # noqa: BLE001 - 可执行性只是附加信息，不拦命中
            from kagent.runtime import faults

            faults.record("live.setups.actionability", exc, kind="degraded")
        items.append(item)

    return {
        "available": True,
        "items": items,
        "by_kind": by_kind,
        "scanned_n": len(enriched),
        "passed_n": len(got),
        "coarse_n": coarse_n,
        "truncated_n": truncated_n,
        "output_truncated_n": len(got) - len(items),
        # 取数失败数与「不匹配」分开报：两者都被排除，但原因相反
        "kline_failed_n": len(kline_failed),
        "kline_failed_sample": kline_failed[:5],
        "rejected_sample": rejected,
        "note": (f"入场模板命中 {len(got)} 只（{', '.join(f'{k} {v}' for k, v in by_kind.items())}）"
                 f"；按得分排序，仅列「形态可买 + 赔率≥2」的候选，不是买入信号——"
                 f"仍需盘中确认与剧本预算"
                 if got else
                 ("当前没有同时满足「能买 + 赔率够」的入场机会"
                  + (f"（另有 {len(kline_failed)} 只因日 K 取数失败未评估）"
                     if kline_failed else ""))),
    }


def _setup_plans_from_payload(payload: dict, *, limit: int | None = None) -> list[dict]:
    """把 ``playbook.alternatives.setups.items`` 转成 monitor 能消费的 plan 形状。

    D15-30：入场模板命中此前只在前端看不到的 payload 里；monitor 的
    ``entry_gate`` 只对 ``action().plans``（龙头）生效，因此模板候选从未经过
    「连续站稳 / 盘口 / 分时 / 空间」确认。这里用模板自带的 entry/stop/target
    构造与 ``build_plan`` 同构的 plan，供 ``_stage_action_prewarm`` 追加进
    ``ctx.plans``（仅剧本允许开仓时；HOLD_ONLY 当天只观察，不跑 7 闸）。
    """
    from kagent.data.limit_rules import chase_open_max

    pb = payload.get("playbook") or {}
    alts = pb.get("alternatives") or {}
    sets = alts.get("setups") or {}
    raw = sets.get("items") or []
    single_pct = float((pb.get("new_positions") or {}).get("single_pct") or 0.0)
    action = str(pb.get("action") or "")
    out: list[dict] = []
    seen: set[str] = set()
    for s in raw:
        code = str(s.get("code") or "")
        if not code or code in seen:
            continue
        entry = float(s.get("entry") or s.get("close") or 0)
        stop = float(s.get("stop") or 0)
        target = float(s.get("target") or 0)
        if entry <= 0 or stop <= 0 or target <= 0:
            continue
        seen.add(code)
        kind = str(s.get("kind") or "")
        zone = s.get("entry_zone") or [round(entry * 0.99, 2), round(entry * 1.01, 2)]
        ex = s.get("actionability") or {
            "tradable": True, "entry_unreachable": False, "level": "TRADABLE",
            "label": "可买", "reasons": [],
        }
        out.append({
            "code": code, "name": s.get("name") or code,
            "chg": s.get("chg") or 0.0, "close": s.get("close") or entry,
            "entry": {"zone": list(zone)},
            "stop": {"price": stop,
                     "pct": round((stop / entry - 1) * 100, 2) if entry else 0.0},
            "target": {"t1": target, "t2": target},
            "rr": s.get("risk_reward"),
            "chase_max": chase_open_max(code, str(s.get("name") or "")),
            "actionability": ex,
            "kelly": {"pct": single_pct, "binding": "setup_budget",
                      "reasons": ["入场模板命中：未单独做凯利，按单票预算上限"]},
            "size": {"pct": single_pct},
            "stance": f"入场模板·{kind}",
            "source": "setup", "kind": kind, "score": s.get("score"),
            "playbook_action": action,
        })
        if limit is not None and limit > 0 and len(out) >= limit:
            break
    return out


def _setup_strategy_plans(plans: list[dict], alternatives: dict, *,
                          max_total: float, max_new: int,
                          single_pct: float, limit: int = SETUP_PLAN_MAX) -> list[dict]:
    """L2：剧本允许开仓时，把 top 可成交模板候选并入策略计划池。

    只在 ``regime.can_open_new`` 且 gate 系数 >0 且预算>0 时由 attach_strategy 调用；
    原 ``plans``（龙头）保持在前，setup 按 score 排后；``build_playbook`` 的
    ``max_new`` / 凯利归一化 / 板块上限仍决定谁真正拿到 allocation。

    这里只挑 ``actionability.tradable`` 的候选（封死/不可成交不进池），
    最多 ``SETUP_PLAN_MAX`` 只，并与已有 plans 去重；不改变今日 NO_TRADE 的行为。
    """
    seen = {str(p.get("code") or "") for p in plans}
    tmp = {"playbook": {
        "action": "OPEN", "can_open_new": True, "max_total": max_total,
        "new_positions": {"count": max_new, "single_cap": 0.10,
                          "single_pct": single_pct},
        "alternatives": alternatives,
    }}
    out: list[dict] = []
    for p in _setup_plans_from_payload(tmp):
        code = str(p.get("code") or "")
        ex = p.get("actionability") or {}
        if not code or code in seen:
            continue
        if not ex.get("tradable") or ex.get("entry_unreachable"):
            continue
        out.append(p)
        seen.add(code)
        if len(out) >= limit:
            break
    return out


def _apply_setup_kelly(plans: list[dict], *, p_win: float, samples: int,
                       kelly_b: float, regime_budget: float,
                       confidence: float) -> None:
    """L2：给 setup plans 按与龙头 plan 同口径的凯利独立算仓位。

    此前 ``_setup_plans_from_payload`` 暂时把 kelly/size 都写成单票预算上限
    (``single_pct``)；这里用 setup 自己的止损幅度 + 同一份胜率/盈亏比样本/状态预算
    重新计算，避免「止损 4% 和止损 20% 的候选拿同样仓位」。
    """
    for p in plans:
        stop_pct = abs(float((p.get("stop") or {}).get("pct") or 0)) / 100.0
        if stop_pct <= 0.005:
            try:
                from kagent.data.limit_rules import max_stop_pct
                stop_pct = max_stop_pct(str(p.get("code") or ""), str(p.get("name") or "")) / 100.0
            except Exception:  # noqa: BLE001 - 异常数据退回 8%
                stop_pct = 0.08
        k = kelly.compute(
            stop_pct=stop_pct,
            b=kelly_b,
            p_win=p_win,
            samples=samples,
            cap=0.20,
            regime_budget=regime_budget,
            confidence=confidence,
        )
        d = k.to_dict()
        d.setdefault("reasons", []).append(
            "入场模板候选：按同口径凯利独立计算（非单票上限）")
        p["kelly"] = d
        p["size"] = {"pct": d.get("pct", 0.0)}


def _previous_action(as_of: str) -> str | None:
    """取同一交易日内上一次的动作档位（D11-10 滞回输入）；跨日返回 None。"""
    with _decisions_lock:
        if _prev_action.get("as_of") != as_of:
            return None
        return _prev_action.get("action") or None


def _remember_action(as_of: str, action: str) -> None:
    with _decisions_lock:
        _prev_action["as_of"] = as_of
        _prev_action["action"] = action


def attach_strategy(payload: dict, snap: dict, cards: list[dict], ctx: dict) -> dict:
    """把策略层结果挂到行动台上（就地修改并返回，便于测试）。

    顺序有讲究：先算 regime → 再用它约束凯利预算 → 再判可执行性 →
    最后合成 playbook，保证「仓位永远不超过状态预算」。

    凯利的胜率/盈亏比来自两处（口径见 ``kagent.strategy.history_stats`` 与
    ``kagent.strategy.ledger``）：① 成交回单 FIFO 配对；② 信号账本的回放。
    两边样本都不够时回到先验，并在 ``KellyResult.sample`` 里写明。
    """
    rg = ctx["regime"]
    plans = payload.get("plans") or []
    # 空 plans 时 `or []` 会新建列表；后续 L2 的 setup 追加必须写回 payload。
    payload["plans"] = plans
    holdings = payload.get("holdings") or []

    # ---- 凯利输入：账本样本够用账本，否则用成交回单，再否则先验 ----
    fills = fills_store.list_fills()
    kin = history_stats.kelly_inputs(fills)
    p_win, samples, kelly_b = kin["win_rate"], kin["samples"], kin["b"]
    try:
        from kagent.memory import history as memory_history
        from kagent.strategy import ledger as signal_ledger

        st = memory_history.stats(fills=fills, ledger_rows=signal_ledger.read(),
                                  client=(ctx.get("service").client()
                                          if hasattr(ctx.get("service"), "client") else None))
        chosen = st["kelly_inputs"]["chosen"]
        if chosen == "ledger":
            lg = st["kelly_inputs"]["from_ledger"]
            p_win, samples, kelly_b = lg["win_rate"], lg["samples"], lg["b"]
    except Exception:  # noqa: BLE001 - 账本不可用就用成交回单口径
        chosen = "fills" if samples else "prior"
    payload["kelly_inputs"] = {"win_rate": p_win, "samples": samples, "b": kelly_b,
                               "source": chosen}

    for p in plans:
        stock = p.get("_stock") or {}
        quote = stock.get("quote") or {}
        entry_zone = None
        try:
            entry_zone = (float(p["entry"]["zone"][0]), float(p["entry"]["zone"][1]))
        except (KeyError, IndexError, TypeError, ValueError):
            entry_zone = None
        from kagent.strategy.actionability import classify_execution
        ex = classify_execution(
            code=str(p.get("code") or ""), name=str(p.get("name") or ""),
            close=float(p.get("close") or quote.get("close") or 0),
            pre_close=float(quote.get("pre_close") or 0),
            high=quote.get("high"), open_=quote.get("open"), low=quote.get("low"),
            chg=float(p.get("chg") or 0),
            bid_volume=quote.get("bid_volume"), bid_price=quote.get("bid_price"),
            amount=quote.get("amount"), entry_zone=entry_zone,
            main_net_yi=quote.get("main_net_yi"),
        )
        p["actionability"] = ex.to_dict()

        stop_pct = abs(float(p.get("stop", {}).get("pct") or 0)) / 100.0
        # 止损幅度为 0（异常数据）时退回分板封顶，避免凯利被 1e-4 放大成天文数字
        if stop_pct <= 0.005:
            try:
                from kagent.data.limit_rules import max_stop_pct
                stop_pct = max_stop_pct(str(p.get("code") or ""), str(p.get("name") or "")) / 100.0
            except Exception:  # noqa: BLE001
                stop_pct = 0.08
        k = kelly.compute(
            stop_pct=stop_pct,
            b=kelly_b,
            p_win=p_win,
            samples=samples,
            cap=0.20,
            regime_budget=rg.max_total,
            confidence=rg.confidence,
        )
        p["kelly"] = k.to_dict()
        # 可执行性为「买不到」时，仓位归零并在依据里写明——不能出现「建议买 11% 但买不到」
        if not ex.tradable or ex.entry_unreachable:
            p["kelly"]["pct"] = 0.0
            p["kelly"]["binding"] = "untradable"
            p["kelly"]["reasons"].append("该标的今天买不到 → 建议仓位归零")

    gate_obj = gating.gate(cards)
    from kagent.strategy import method_switches

    _setup_allowed = bool(
        rg.can_open_new and gate_obj.factor > 0
        and method_switches.setup_alloc_enabled()
        and method_switches.automation_allowed()
    )
    alternatives = _alternatives_for(
        snap, ctx.get("service"), with_setups=_setup_allowed)
    # L2：只有市场状态与判断门控都允许开仓、且预算>0 时，才把 top 可成交模板候选
    # 并入策略计划池；今天（NO_TRADE / gate factor 0）走不到这里，行为不变。
    # 龙头 plans 保持在前，setup 排后，真正的 allocation 仍由 build_playbook 决定。
    # W1：模板候选进入分配链需要独立的 setup 开关；2026-12-26 起默认开启
    # （用户明确解除默认关闭的闸），KAGENT_SETUP_ALLOC_ENABLED=0 可关回观察态。
    if _setup_allowed:
        _setup_budget = round(max(0.0, rg.max_total * gate_obj.factor), 3)
        if _setup_budget > 0:
            _mode = playbook.MODE_OF_REGIME.get(rg.state, playbook.MODE_CONFIRM)
            _max_new = playbook.MAX_NEW_BY_MODE.get(_mode, 1)
            _single = round(min(0.10, _setup_budget / max(_max_new, 1)), 3)
            _setup_candidates = _setup_strategy_plans(
                plans, alternatives,
                max_total=_setup_budget, max_new=_max_new, single_pct=_single,
            )
            _apply_setup_kelly(
                _setup_candidates, p_win=p_win, samples=samples, kelly_b=kelly_b,
                regime_budget=rg.max_total, confidence=rg.confidence,
            )
            plans.extend(_setup_candidates)
    trading = market_open_now()
    # 动作被降档的首要原因：一句话回答「为什么没开仓」
    if not rg.can_open_new:
        blocked_by = f"市场状态 {rg.label} 不允许开仓"
    elif gate_obj.factor <= 0:
        blocked_by = f"判断门控 {gate_obj.label}（{gate_obj.reason}）"
    elif gate_obj.factor < 1.0:
        blocked_by = f"判断门控 {gate_obj.label}，仓位系数 ×{gate_obj.factor:.2f}"
    elif not plans:
        blocked_by = "今天没有可计划的标的"
    elif not any((p.get("actionability") or {}).get("tradable") for p in plans):
        blocked_by = "全部计划标的买不到（封死涨停 / 区间不可达）"
    else:
        blocked_by = ""
    pb = playbook.build_playbook(
        regime_obj=rg,
        gate_obj=gate_obj,
        plans=plans,
        holdings=holdings,
        alternatives=alternatives,
        next_trading_day=payload.get("next_trading_day") or next_trading_day(),
        phases=payload.get("windows") or [],
        trading=trading,
        blocked_by=blocked_by,
        # D11-10：同交易日内保持上一动作，避免档位在边界附近来回跳
        previous_action=_previous_action(str(payload.get("as_of") or snap.get("as_of") or "")),
        # D11-08：组合层板块暴露上限需要主线归属
        hot=snap.get("hot_concepts") or [],
    )
    pb_dict = method_switches.apply_playbook_guard(pb.to_dict())
    payload["playbook"] = pb_dict
    payload["method_guard"] = pb_dict.get("method_guard") or {}
    # 旧 `action.summary` 是 build_action 的排版字段（max_total=TOTAL_CAP 等），
    # 不读 playbook，会出现「summary 写按计划执行/0.6/2 只，playbook 却是 NO_TRADE/0%」的
    # 自相矛盾（2026-12-17 10:24 实测）。当前 v6 主界面用 playbook，但旧 ActionDesk
    # 与外部 API 消费方仍可能读 summary；这里在 attach_strategy 里统一以 playbook 为准。
    _pbd = payload["playbook"]
    _summary = payload.setdefault("summary", {})
    _summary["stance"] = _pbd.get("action_label") or _pbd.get("action") or ""
    _summary["max_total"] = float(_pbd.get("max_total") or 0.0)
    _summary["max_new_positions"] = int((_pbd.get("new_positions") or {}).get("count") or 0)
    # 用真实拿到的 allocations 数，而不是「此刻可成交」的 plan 数：
    # 否则会再次出现「1 只可执行 / 0 只新开」的语义打架（10:29 实测）。
    _summary["executable"] = len(_pbd.get("allocations") or [])
    _summary["headline"] = _pbd.get("headline") or _summary.get("headline") or ""
    # D15-30：把剧本动作写到每只 plan 上。monitor 的 entry_gate ⑦「剧本禁止」读
    # ``p.get("playbook_action")``（monitor.py:615），此前无人写入 → 永远 None →
    # 这道闸门形同虚设。必须在 monitor 读之前写（这里即 action 缓存的产物）。
    for p in plans:
        p["playbook_action"] = pb_dict["action"]
    _remember_action(str(payload.get("as_of") or snap.get("as_of") or ""), pb_dict["action"])
    payload["trading"] = trading
    # 信号账本：冻结当日计划/判断/信号（只追加、同日幂等）。失败不影响主链路。
    try:
        from kagent.strategy import ledger as signal_ledger

        as_of = str(payload.get("as_of") or snap.get("as_of") or "")
        signal_ledger.freeze(as_of=as_of, cards=cards, plans=plans,
                             playbook=payload["playbook"], regime=rg.to_dict())
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:619', exc, kind="degraded")
    # 剥离仅供策略层使用的原始行情，避免响应体里出现大段无关数据
    for p in plans:
        p.pop("_stock", None)
    return payload


def _timeline(snap: dict) -> list[dict]:
    """当日时间轴：跟 ``market_segment`` 同一张精确边界，不再用粗粒度工作台阶段。

    旧轴没有午休、9:25 等开盘、14:57 收盘集合竞价，且“三档预案”节点
    永远到不了 now（session_phase 在 15:00–17:00 都返回 CLOSE_JOURNAL）。
    """
    nxt = next_trading_day()
    seg, _ = market_segment()

    nodes = [
        {"id": "premarket", "time": "08:30", "label": "盘前归因",
         "focus": "看隔夜消息与竞价前的预案：今天打不打、打多大、哪些票在计划里"},
        {"id": "auction", "time": "09:15", "label": "竞价验证",
         "focus": "看竞价高开比例、昨涨停溢价、龙头是否给溢价——决定今天敢不敢接力"},
        {"id": "preopen", "time": "09:25", "label": "等开盘",
         "focus": "开盘价已形成，冻结数据并检查停复牌/涨跌停；不当作连续竞价"},
        {"id": "open30", "time": "09:30", "label": "开盘 30 分钟",
         "focus": "看主线能不能延续、炸板率高不高；只确认不追高"},
        {"id": "intraday", "time": "10:00", "label": "盘中监控",
         "focus": "看资金往哪条线切、持仓是否触及止损；做 T 全天盘中（09:30–15:00）都可做，只动已有仓位"},
        {"id": "lunch", "time": "11:30", "label": "午间休市",
         "focus": "冻结上午结果；不调 LLM、不发新方向；13:00 重开后用新的日内基准"},
        {"id": "afternoon", "time": "13:00", "label": "午后重开",
         "focus": "13:00–13:05 先等数据稳定；午后不继承上午的盘中方向"},
        {"id": "t_window", "time": "14:00", "label": "尾盘",
         "focus": "尾盘收尾：决定留不留过夜。做 T 不是 14:00 才开始——全天盘中都可做，14:00 后重点是把未了结的 T 仓平掉"},
        {"id": "close_auction", "time": "14:57", "label": "收盘竞价",
         "focus": "14:57–15:00 是收盘集合竞价，不是连续竞价；冻结收盘状态"},
        {"id": "close", "time": "15:00", "label": "收盘复盘",
         "focus": "看复盘报告：今日结构/宽度/成交 + 昨日判断的次日结算；判断卡已并入复盘报告"},
        {"id": "plan", "time": "16:30", "label": "三档预案",
         "focus": "出明天的超预期/符合/低于预期三档，附证伪条件"},
    ]

    SEGMENT_NODE = {
        "PREMARKET": "premarket",
        "CALL_AUCTION": "auction",
        "PREOPEN_WAIT": "preopen",
        "OPENING": "open30",
        "MORNING": "intraday",
        "LUNCH": "lunch",
        "PM_REOPEN": "afternoon",
        "AFTERNOON": "afternoon",
        "TAIL": "t_window",
        "CLOSE_AUCTION": "close_auction",
        "POST_CLOSE": "close",
        "REVIEW_PLAN": "plan",
        "CLOSED": "",
    }
    cur_id = SEGMENT_NODE.get(seg, "")
    cur = next((i for i, n in enumerate(nodes) if n["id"] == cur_id), -1)

    for i, n in enumerate(nodes):
        if cur < 0:                       # IDLE：盘后/周末，全部视为已完成
            n["state"] = "done"
            n["date"] = snap.get("as_of")
        elif i < cur:
            n["state"] = "done"
            n["date"] = snap.get("as_of")
        elif i == cur:
            n["state"] = "now"
            n["date"] = snap.get("as_of")
        elif i == cur + 1:
            n["state"] = "next"
            n["date"] = nxt
        else:
            n["state"] = "todo"
            n["date"] = nxt
    return nodes
def _bootstrap(snap: dict, cards: list[dict] | None = None) -> dict:
    # 先用**上一交易日冻结的预测**对今日快照求值。必须放在当前 card 生成之前：
    # 新预测不能拿自己的当前输入给自己打分。
    try:
        from kagent.live import prediction_ledger

        prediction_ledger.evaluate_due(snap)
    except Exception as exc:  # noqa: BLE001 - 预测评估只增账，不阻断首屏
        faults.record("api.predictions.evaluate", exc, kind="degraded")
    cards = cards or build_judgements(snap)
    # 判断 ↔ 题材线：按全量成员反查，结果写进卡片，供前端双向联动
    try:
        cards = _attach_theme_lines(cards, snap)
    except Exception as exc:  # noqa: BLE001 - 联动是增强项，失败不影响判断
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:695', exc, kind="degraded")
    # 问题1（D7-27）：盘中实时验证——按当前快照求值，把徽章与逐条结果写回卡片。
    # 纯规则、不调 LLM、不阻塞；验证不通过也绝不抛异常影响首屏。
    try:
        _verifier.run(snap, cards)
        cards = _verifier.apply(cards)
        cards = _attach_corrections(cards, snap)
    except Exception as exc:  # noqa: BLE001 - 验证层失败绝不影响判断卡
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:705', exc, kind="degraded")
    # 问题3（D7-29）：历史记忆落盘 + 生成「历史镜」（供分析与 LLM 参考）
    mirror: dict = {}
    try:
        from kagent.live import memory_mirror

        # ⚠️ 必须把当日的**结构判定**带进档案。
        # 曾经直接传 cards，而 `_structure` 是本函数临时附加给卡的字段
        # （只在 bootstrap 响应里存在），于是落盘时 structure 恒为 null ——
        # 表现是历史复盘里"每天的结构都是空的"，无法回答"今天相对昨天变没变"。
        structure_type = str((snap.get("structure") or {}).get("type") or "")
        enriched = [
            {**c, "_structure": c.get("_structure") or structure_type}
            for c in cards
        ]
        # 旧实现每次 bootstrap 都写 eod → 09:15 盘前就把临时状态当“日终”并
        # 自动结案/记校准样本（12-21 08:53、12-23 09:15 的坏样本均来自此）。
        # 15:05 前只写 trail（不结案）；收盘后才写最终 eod。
        if memory_mirror._after_close():
            memory_mirror.record(enriched, snap.get("as_of", ""))
            # 另起一本不可变预测账：只冻结此刻的最终卡，等 due_date 再验。
            # 旧 verdict_log 的同 ID/同日 nowcast 不再作为“预测准确率”来源。
            try:
                from kagent.live import prediction_ledger

                prediction_ledger.freeze_eod(enriched, snap.get("as_of", ""))
            except Exception as exc:  # noqa: BLE001
                faults.record("api.predictions.freeze", exc, kind="degraded")
        else:
            memory_mirror.record(enriched, snap.get("as_of", ""), force=True)
        mirror = memory_mirror.build_mirror()
    except Exception:  # noqa: BLE001 - 记忆层失败绝不影响判断卡
        mirror = {"accuracy": {}, "recent": [], "notes": [], "calibrated": False, "samples": 0}
    # 盘内验证：给每张卡挂上**当前阶段可验证**的时间点，并在盘中实时求值。
    # 原来的 next_check 全部指向次日，导致今天上午就能证伪的判断硬等到明天。
    try:
        cards = _attach_intraday_points(cards, snap)
    except Exception as _exc:  # noqa: BLE001 - 盘内点失败不影响主链路
        faults.record("api.intraday_points", _exc, kind="degraded")
    # **判断要基于复盘**：把历史上"同类判断的结算结果"挂到每张卡上，
    # 让今天的判断带着"上次这么判对不对"的证据，而不是每天从零开始。
    try:
        cards = _attach_review_context(cards)
    except Exception as _exc:  # noqa: BLE001 - 复盘上下文失败不影响主链路
        faults.record("api.review_context", _exc, kind="degraded")
    phase, phase_note = session_phase()
    segment, segment_note = market_segment()
    narrator = get_narrator()
    as_of = snap["as_of"]
    key = _narrative_key(snap)
    success = _narrative.get(key)
    failure = _narrative_fail.get(key)
    if success:
        apply_narrative_fields(cards, success[0], success[1])
        source, nmeta = "llm", success[1]
    elif failure:
        # 退避期内或已达当日失败上限（MAX_NARRATIVE_FAILS）：先用模板，
        # 是否自动重试由 _schedule_enrich 判定；手动 /llm/regenerate 可重置
        source, nmeta = "template", failure[1]
    else:
        source = "template"
        nmeta = {"provider": narrator.describe().get("provider", "offline"),
                 "model": narrator.describe().get("model", ""),
                 "reason": "pending" if narrator.enabled() else "offline"}
    from kagent.live.freshness import stamp as _fresh_stamp

    _snap_ttl_s = None
    try:
        _snap_ttl_s = get_service()._snap_ttl()
    except Exception as exc:  # noqa: BLE001 - 仅用于计算 expires_at
        from kagent.runtime import faults as _faults

        _faults.record("silent.live.api.snap_ttl", exc, kind="degraded")
    _fresh_meta = _fresh_stamp(
        observed_at=snap.get("collected_at"), ttl_s=_snap_ttl_s,
        finalized=False, stale=bool(snap.get("stale")),
        quality="ok" if snap.get("quality") == "ok" else "degraded",
    )
    payload = {
        "meta": {
            **_fresh_meta,
            "source": snap["source"],
            "quality": "ok" if snap.get("quality") == "ok" else "degraded",
            "collected_at": snap["collected_at"],
            "trade_date": as_of,
            "next_trading_day": next_trading_day(),
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "ttl_s": BOOTSTRAP_TTL_TRADING if phase in TRADING_PHASES else BOOTSTRAP_TTL,
            "data_mode": "live-opentdx",
            "narrative": {**nmeta, "source": source,
                          "enabled": narrator.enabled(),
                          "provider_info": narrator.describe()},
        },
        "phase": {"name": phase, "note": phase_note,
                  "segment": segment, "segment_note": segment_note,
                  "next_check": next_phase_check()},
        "market": {
            "date": snap["as_of"],
            "structure": snap["structure"],
            # W4：仅 reference_only；主读数看四维 market_read（无综合分）。
            "legacy_breadth_label": snap.get("legacy_breadth_label") or {},
            "market_read": snap.get("market_read") or {},
            "tone": ("ATTACK" if snap["structure"]["type"] in ("情绪高潮", "普涨", "抱团") else
                     "DEFEND" if snap["structure"]["type"] in
                     ("撤退", "高潮退潮", "高位杀跌") else "OBSERVE"),
            "indexes": snap["indexes"],
            "breadth": snap["breadth"],
            # D14-04：情绪周期（首板/晋级/炸板/连板高度聚合）。
            # 此前 ``snap["sentiment"]`` 已在快照里算好，但**没进 bootstrap**，
            # 于是前端永远拿不到——算出来没人看，等于没算。
            "sentiment": snap.get("sentiment") or {"available": False},
            # 最高连板高度：情绪周期的核心输入，也单独给出供卡片引用
            "streak_max": snap.get("streak_max"),
            "liquidity": snap["liquidity"],
            "size_bias": snap["size_bias"],
            "concepts": snap["concepts"],
            "industries": snap["industries"],
            "hot_concepts": snap["hot_concepts"],
            "leaders": snap["leaders"],  # deprecated alias；真名 active_amount_leaders
            "active_amount_leaders": snap.get("active_amount_leaders") or snap["leaders"],
            "market_emotion_leaders": snap.get("market_emotion_leaders") or [],
            "market_emotion_leader": snap.get("market_emotion_leader"),
            "market_emotion_leaders_meta": snap.get("market_emotion_leaders_meta") or {},
            "role_definition_version": snap.get("role_definition_version", "strength-roles-v1"),
            # 题材线（每条线各有各的龙头/先锋/中军）+ 风格切换判定
            "theme_lines": snap.get("theme_lines") or {"available": False, "lines": []},
            "top_list": snap["top_list"],
            "bottom_list": snap["bottom_list"],
            "daily": snap["daily"],
            # A3：板块轮动（板块级聚合；不可用时 available=False）
            "rotation": snap.get("rotation") or {"available": False},
        },
        "judgements": cards,
        # B：LLM 的「矛盾发现」观察（不进入判断卡，不改变规则结论）
        "observations": _observations(snap, cards),
        # 问题3：历史镜——过去几天的结论与准确率（当前分析的参考）
        "memory": mirror,
        "watchlist": build_watchlist(snap, cards, holdings_store.list_holdings(),
                                       get_service().stock),
        "alerts": build_alerts(snap, cards),
        # 旧 build_discussion() 的模板情景不再进入主接口；保留空数组只为
        # 老客户端/SSE 存储的兼容。新右栏使用 decision_audit。
        "discussion": [],
        "decision_audit": build_decision_audit(snap, cards),
        "verification": build_verification(snap, cards),
        "timeline": _timeline(snap),
        "risk": {
            "tone": ("WARN" if snap["structure"]["type"] in
                     ("情绪高潮", "撤退", "高潮退潮", "高位杀跌") else "OK"),
            "position_cap": 0.6,
            "position_pct": 0.0,
            "blocks": [],
            "notes": [
                f"规则引擎结构：{snap['structure']['type']}",
                "情绪高潮态仓位上限 60%，不允许满仓过夜",
                "无持仓：T 窗口不激活，做 T 建议为空",
            ],
        },
    }
    # 聚焦观察：从观察名单里剔除封死涨停，只看「加速上涨 / 题材线引领」的标的。
    # 只读派生（同一次快照算得出），失败不影响首屏；没有该字段时前端退化为不显示。
    try:
        from kagent.live import focus_watch

        payload["focus"] = focus_watch.build_focus(snap, payload)
    except Exception as exc:  # noqa: BLE001 - 聚焦是增强项，失败不拖垮 bootstrap
        faults.record("api.bootstrap.focus", exc, kind="degraded")
        payload["focus"] = {"as_of": as_of, "items": [], "summary": {"n": 0}, "note": "聚焦观察不可用"}
    return payload


# 矛盾发现的异步结果缓存：key(交易日+指纹) -> (ts, payload)
_obs_cache: dict[str, tuple[float, dict]] = {}
_obs_inflight: set[str] = set()
_obs_lock = threading.Lock()


def _observations(snap: dict, cards: list[dict]) -> dict:
    """B（D7-26）：RotationAnalyst 的矛盾发现结果（不进入判断卡）。

    **必须异步**：这是唯一在 ``/bootstrap`` 路径上的 LLM 同步调用。
    实测它超时可达 90s，会把首屏与 ``/monitor/check`` 一起拖死
    （曾经让一个测试跑了 180 秒）。因此改为：
    - 命中缓存 → 直接返回；
    - 未命中 → 起后台线程去算，本次立即返回 ``pending``（前端折叠显示）；
    - 算完写缓存，下一个脉冲就能读到。
    """
    from kagent.live.rotation import get_rotation_analyst

    analyst = get_rotation_analyst()
    if not analyst.enabled():
        return {"ok": False, "items": [], "reason": "offline",
                "note": "未配置 LLM，矛盾发现不可用（判断卡不受影响）"}

    key = _narrative_key(snap)
    hit = _obs_cache.get(key)
    if hit:
        return {**hit[1], "cached": True}

    with _obs_lock:
        if key not in _obs_inflight:
            _obs_inflight.add(key)

            def run() -> None:
                try:
                    res = analyst.analyze(snap, cards)
                    payload = {
                        "ok": bool(res.get("ok")),
                        "items": res.get("observations") or [],
                        "reason": res.get("meta", {}).get("reason", ""),
                        "provider": res.get("meta", {}).get("provider", ""),
                        "model": res.get("meta", {}).get("model", ""),
                        "cached": False,
                    }
                except Exception as exc:  # noqa: BLE001 - 观察层失败不影响主流程
                    payload = {"ok": False, "items": [],
                               "reason": f"error: {type(exc).__name__}"}
                with _obs_lock:
                    _obs_cache[key] = (time.time(), payload)
                    # 只保留最近 40 条（每个行情指纹一条，防止无限增长）
                    if len(_obs_cache) > 40:
                        oldest = sorted(_obs_cache.items(), key=lambda kv: kv[1][0])
                        for k, _v in oldest[: len(_obs_cache) - 40]:
                            _obs_cache.pop(k, None)
                    _obs_inflight.discard(key)
                _cache.pop("bootstrap", None)   # 让下一次轮询带上结果

            threading.Thread(target=run, name="observations", daemon=True).start()

    return {"ok": False, "items": [], "reason": "pending",
            "note": "矛盾发现正在后台生成，稍后自动刷新"}


def _narrative_key(snap: dict) -> str:
    """叙述缓存键：交易日 + **关键行情的指纹（分桶量化）**。

    只把真正会改变叙述内容、且**变化足够显著**的数值进指纹：
    涨停/跌停家数按 10 家一档、量能按 0.1 一档、指数涨跌按 0.5pct 一档。

    为什么必须分桶（实测教训）：涨停家数盘中每分钟都在 +1/-1 抖动，
    若按原值做指纹，键每秒都在变，而叙述限流是 60s/次 → 新键永远排不上，
    表现为「一直 pending、一直走模板」。分桶后，行情要发生**可见的**
    变化才会触发重算，既跟得上盘面，又不至于空转。
    """
    b = snap.get("breadth") or {}
    liq = snap.get("liquidity") or {}
    idx = {x.get("code"): x for x in (snap.get("indexes") or [])}
    rot = snap.get("rotation") or {}

    def bucket(v, step: float) -> int | None:
        try:
            return int(float(v) // step)
        except (TypeError, ValueError):
            return None

    sig = [
        bucket(b.get("limit_up"), 10),          # 每 10 家一档
        bucket(b.get("limit_down"), 3),         # 每 3 家一档
        bucket(float(b.get("up_ratio") or 0) * 100, 10),   # 每 10pct 一档
        bucket(liq.get("ratio"), 0.1),          # 每 0.1x 一档
        bucket((idx.get("000688") or {}).get("chg"), 0.5),
        bucket((idx.get("399006") or {}).get("chg"), 0.5),
        (rot.get("strong") or [{}])[0].get("name") if rot.get("available") else None,
        (rot.get("weak") or [{}])[0].get("name") if rot.get("available") else None,
        snap.get("structure", {}).get("type"),
    ]
    digest = hashlib.sha1(repr(sig).encode()).hexdigest()[:10]
    return f"{snap.get('as_of')}#{digest}"


def _attach_corrections(cards: list[dict], snap: dict) -> list[dict]:
    """问题1（D7-28）：证伪的卡附上「原 → 因 → 新」三段对比。

    「新」不是简单地把 build_judgements 再跑一遍（那样标题往往不变，
    等于什么都没修正），而是**把证伪事实作为约束**重算：
    已证伪卡的对立面（counterpart）就是数据支持的另一面，用它作为修正方向，
    再配上当前快照下的真实数值，构成"事实变了之后应该怎么看"。
    """
    falsified = [c for c in cards if c.get("status") == "FALSIFIED"]
    if not falsified:
        return cards

    from kagent.live.verify import build_correction

    out = []
    for c in cards:
        if c.get("status") != "FALSIFIED":
            out.append(c)
            continue
        c = dict(c)
        revised = _revise_from_falsification(c, snap)
        c["correction"] = build_correction(
            c, c.get("verify_points") or [], revised,
            c.get("status_since") or datetime.now().isoformat(timespec="seconds"))
        out.append(c)
    return out


def _revise_from_falsification(card: dict, snap: dict) -> dict | None:
    """用「证伪依据 + 当前快照」生成修正后的判断（而非原样重跑）。

    1. 修正方向取该卡的 ``counterpart``（同轴对立面）——它代表"如果原判错，
       数据支持的另一面是什么"；
    2. 证据分直接取 ``1 − 原证据分``（仅作同轴展示互补，不是概率）；
    3. claim 里带入**证伪时点的真实数值**，保证新结论也是可追溯的。
    """
    cp = card.get("counterpart") or {}
    hits = [p for p in (card.get("verify_points") or [])
            if p.get("kind") == "falsify" and p.get("result") == "hit"]
    if not hits:
        return None
    evidence = "；".join(f"{h['text']}（{h['detail']}）" for h in hits[:2])
    b = snap.get("breadth") or {}
    liq = snap.get("liquidity") or {}
    _ev = round(1.0 - float(
        card.get("evidence_strength", card.get("confidence")) or 0.5), 3)
    return {
        "title": cp.get("title") or f"修正：{card.get('title')}",
        "claim": (
            f"结论修正：原判断「{card.get('title')}」被盘中数据证伪——{evidence}。"
            f"当前涨停 {b.get('limit_up', 0)} 家、跌停 {b.get('limit_down', 0)} 家、"
            f"量能 {float(liq.get('ratio') or 0):.2f}x，"
            f"按最新事实改判为「{cp.get('title') or '方向待定'}」。"
        ),
        "stance": cp.get("stance") or "OBSERVE",
        "evidence_strength": _ev,
        # 兼容旧读取：同值是展示互补，不是另一面胜率。
        "confidence": _ev,
        "source": "recomputed_from_falsification",
    }


def _schedule_enrich(snap: dict, cards: list[dict], force: bool = False) -> None:
    """后台生成 LLM 叙述（不阻塞首屏）。

    频率控制（D7-15/D7-16/D7-29）：
    - 缓存键 = 交易日 + 行情指纹（分桶），行情有可见变化才重算；
    - 失败按指数退避（300s→600s→1800s），连续 ``MAX_NARRATIVE_FAILS`` 次后
      当天停止自动重试，只有人工 ``/llm/regenerate`` 或下一交易日再触发；
    - **午休（11:30–13:00）不触发**（D7-30）：休市无新成交，重算只会得到
      与上午重复的文本。``force=True`` 供用户手动 regenerate 时绕过。
    """
    if not force and not llm_allowed():
        return
    narrator = get_narrator()
    if not narrator.enabled():
        return
    key = _narrative_key(snap)
    if key in _narrative or key in _enriching:
        return
    failure = _narrative_fail.get(key)
    if failure:
        attempts = failure[2]
        if attempts >= MAX_NARRATIVE_FAILS:
            return
        if time.time() - failure[0] < _narrative_backoff(attempts):
            return

    _enriching.add(key)

    def run() -> None:
        try:
            res = narrator.enrich(snap, cards)
            meta = res.get("meta", {})
            reason = str(meta.get("reason") or "")
            if res.get("ok"):
                _narrative[key] = (res["cards"], meta)
                _narrative_fail.pop(key, None)
                _cache.pop("bootstrap", None)  # 让下一次轮询拿到 LLM 文本
            elif reason.startswith("rate_limited"):
                # 限流**不是失败**：只是"还没轮到"。若记成失败，会触发指数退避，
                # 而盘中行情每几分钟就换一个 key → 每个新 key 都背着一笔"失败"，
                # 表现为永远 pending、永远走模板（实测 6 条失败里 4 条是限流）。
                # 这里只清掉在途标记，等下一个脉冲自然重试。
                pass
            else:
                prev = _narrative_fail.get(key)
                attempts = (prev[2] if prev else 0) + 1
                _narrative_fail[key] = (time.time(), res.get("meta", {}), attempts)
                _cache.pop("bootstrap", None)  # 让 UI 立刻看到失败原因（fallback 可见）
        except Exception as exc:  # noqa: BLE001 - 叙述失败不影响判断卡
            prev = _narrative_fail.get(key)
            attempts = (prev[2] if prev else 0) + 1
            _narrative_fail[key] = (time.time(), {"reason": f"narrator_error: {exc}"}, attempts)
        finally:
            _enriching.discard(key)

    threading.Thread(target=run, name="narrative", daemon=True).start()


def _attach_theme_lines(cards: list[dict], snap: dict) -> list[dict]:
    """给判断补「关联题材线」：按**全部成员**反查，而不是只看 roles。

    判断的 codes 来自涨跌结构（小盘题材股），题材线是成交额前 200 的共动样本，
    两者常常不交叉 —— 但那不代表没有关系：只要判断里有任何一只票属于某条线，
    就应该能把两边连起来。所以这里用 `members`（全量成分）做反查。
    """
    lines = ((snap.get("theme_lines") or {}).get("lines")) or []
    if not lines:
        for c in cards:
            c.setdefault("line_ids", [])
            c.setdefault("line_names", [])
        return cards

    # 预建 code → [line] 索引（含 members / codes / roles 三种来源）
    index: dict[str, list[tuple[str, str]]] = {}
    for ln in lines:
        lid = str(ln.get("line_id") or "")
        lname = str(ln.get("name") or lid)
        codes: set[str] = set(str(c) for c in (ln.get("codes") or []))
        for m in (ln.get("members") or []):
            if isinstance(m, dict) and m.get("code"):
                codes.add(str(m["code"]))
        for r in (ln.get("roles") or []):
            if isinstance(r, dict) and r.get("code"):
                codes.add(str(r["code"]))
        for code in codes:
            index.setdefault(code, []).append((lid, lname))

    for card in cards:
        hit: dict[str, str] = {}
        for code in (card.get("codes") or []):
            for lid, lname in index.get(str(code), []):
                hit[lid] = lname
        # ② 概念桥：判断的 concepts 若出现在线名里，也算归属
        concept_bridge: list[str] = []
        for concept in (card.get("concepts") or []):
            for ln in lines:
                if concept and concept in str(ln.get("name") or ""):
                    lid = str(ln.get("line_id") or "")
                    if lid and lid not in hit:
                        hit[lid] = str(ln.get("name") or lid)
                        concept_bridge.append(concept)

        card["line_ids"] = sorted(hit.keys())
        card["line_names"] = [hit[k] for k in sorted(hit.keys())]
        # 用了概念桥归属时标注出来，UI 可区分"真共动"与"语义相关"
        card["line_bridge"] = sorted(set(concept_bridge))
    return cards


def _attach_intraday_points(cards: list[dict], snap: dict) -> list[dict]:
    """给判断卡挂上**盘内可验证**的时间点，并按当前时刻实时求值。

    ## 解决的问题

    原来 5 张卡的 ``next_check`` 全是次日（09:15/10:00/10:30/14:00），
    于是"今天上午就能证伪"的判断要等到明天——错过盘中止损/改仓的窗口。

    现在每张卡额外带 ``intraday_points``：

    - 竞价确认 09:26 / 开盘动能 10:00 / 主线换人 13:30 / 尾盘姿态 14:45；
    - 每个点有**明确判据 + 证据字段**，到点即求值；
    - 未到时间的点是 ``skipped``、缺数据是 ``pending``——**都不算证伪**。

    盘内点与次日验证是**并存**关系：盘内抓到问题当场证伪；盘内确认只是
    "当前阶段成立"，最终成立仍看次日。
    """
    from datetime import datetime

    from kagent.live import intraday_check as ic

    b = snap.get("breadth") or {}
    liq = snap.get("liquidity") or {}
    idx = {x.get("code"): x for x in (snap.get("indexes") or [])}
    kc = idx.get("000688") or {}

    facts = {
        "limit_up": b.get("limit_up"),
        "prev_limit_up": snap.get("_prev_limit_up"),
        "up_ratio": b.get("up_ratio"),
        "ratio": liq.get("ratio"),
        "kc_chg": kc.get("chg"),
    }
    # 尾盘对比基准用今日至今的涨停家数（真正的收盘值在结算时才拿到）
    facts.setdefault("limit_up_close", b.get("limit_up"))

    now = datetime.now()
    phase = ic.phase_of(now)
    out = []
    for card in cards:
        c = dict(card)
        pts = [p.to_dict() for p in ic.build_points(phase, facts)]
        evaluated = [ic.evaluate(p, facts, now) for p in pts]
        c["intraday_points"] = evaluated
        c["intraday_phase"] = phase
        c["intraday_phase_label"] = ic.phase_label(phase) if phase else "非交易时段"
        hits = sum(1 for p in evaluated if p.get("result") == ic.HIT)
        misses = sum(1 for p in evaluated if p.get("result") == ic.MISS)
        pend = sum(1 for p in evaluated if p.get("result") == ic.PENDING)
        c["intraday_summary"] = {
            "hit": hits, "miss": misses, "pending": pend,
            "note": (f"盘内已证伪 {misses} 项" if misses else
                     (f"盘内已确认 {hits} 项" if hits else "盘内暂无可判定项")),
        }
        out.append(c)
    return out


def _attach_review_context(cards: list[dict]) -> list[dict]:
    """把**同主题、已到期且冻结验证过的预测结果**挂到卡上。

    旧实现把整日复盘结算冒充成“这张卡的历史准确率”，并丢掉 partly/changed；
    而且没有按 seq 筛选。这里只使用 immutable prediction ledger：
    - 每张卡只看自己 seq 的 confirmed / falsified；
    - 样本不足（<30）不显示“准确率”，只显示原始计数；
    - 不自动改置信度。
    """
    try:
        from kagent.live import judgement_flips as jf
        from kagent.live import prediction_ledger as pl
    except Exception:  # noqa: BLE001
        return cards

    try:
        resolved = pl.resolved()
        flips = jf.history(limit=200)
    except Exception:  # noqa: BLE001
        return cards

    by_theme: dict[int, dict[str, int]] = {}
    for row in resolved:
        seq = int(row.get("seq") or 0)
        slot = by_theme.setdefault(seq, {"confirmed": 0, "falsified": 0})
        slot["confirmed" if row.get("outcome") == "confirmed" else "falsified"] += 1

    # 每张卡按自己的 seq 找"同主题曾经被盘中诱骗过"的记录
    flips_by_title: dict[str, list[dict]] = {}
    for f in flips:
        key = str(f.get("title") or "")
        flips_by_title.setdefault(key, []).append(f)

    recent_flips = [
        {"title": f.get("title"), "cause": f.get("cause_label"),
         "lesson": f.get("lesson"), "at": f.get("falsified_at")}
        for f in flips[-3:]
    ]

    out = []
    for card in cards:
        c = dict(card)
        mine = flips_by_title.get(str(c.get("title") or ""), [])
        s = by_theme.get(int(c.get("seq") or 0), {})
        confirmed = int(s.get("confirmed") or 0)
        falsified = int(s.get("falsified") or 0)
        total = confirmed + falsified
        # 只有样本足够才把它叫准确率；n<30 只展示原始计数。
        prior = round(confirmed / total, 3) if total >= 30 else None
        c["review_context"] = {
            "source": "immutable_predictions",
            "settled_total": total,
            "hit": confirmed, "miss": falsified, "changed": 0,
            "accuracy": prior,
            "prior_note": (
                f"该主题已到期预测 {total} 条：{confirmed} 确认 / {falsified} 证伪，"
                f"命中率 {round(prior * 100)}%"
                if prior is not None else
                f"该主题已到期预测 {total} 条（{confirmed} 确认 / {falsified} 证伪），"
                "样本 <30，不显示准确率"),
            # 该判断**自己**曾经被证实后证伪过多少次（最该警惕的情况）
            "own_flips": len(mine),
            "own_flip_causes": sorted({str(f.get("cause_label") or "") for f in mine}),
            "recent_flips": recent_flips,
        }
        out.append(c)
    return out


@router.get("/bootstrap")
def bootstrap(force: bool = False) -> dict:
    now = time.time()
    ttl = BOOTSTRAP_TTL_TRADING if session_phase()[0] in TRADING_PHASES else BOOTSTRAP_TTL
    if not force:
        hit = _cache.get("bootstrap")
        if hit and now - hit[0] < ttl:
            return hit[1]
    with _bootstrap_build_lock:
        # 等锁期间，前一个构建可能已把缓存写好；重新检查，避免重复构建。
        now = time.time()
        if not force:
            hit = _cache.get("bootstrap")
            if hit and now - hit[0] < ttl:
                return hit[1]
        snap = get_service().market_snapshot(force=force)
        payload = _bootstrap(snap)
        # 时间戳必须取构建完成时：旧实现取入口 now，慢构建一返回就已过期。
        _cache["bootstrap"] = (time.time(), payload)
        _schedule_enrich(snap, payload["judgements"])
        return payload


@router.post("/decision-audit/challenge")
def decision_audit_challenge() -> dict:
    """手动请求一次 LLM 反例（独立于决策与学习，不挂调度器）。"""
    from kagent.live import decision_challenge as dc

    data = bootstrap()
    snap = get_service().market_snapshot()
    rec = dc.generate_and_save(snap, data.get("judgements") or [])
    # 生成后使 bootstrap 缓存失效，下次刷新可以看到新的反例区。
    _cache.pop("bootstrap", None)
    return {
        "ok": bool(rec.get("ok")),
        "run": rec,
        "challenges": rec.get("challenges") or [],
        "latest": dc.latest_for(str(snap.get("as_of") or "")),
        "note": "AI 反例仅作 advisory；无投票权，不改 action/risk/仓位。",
    }


@router.get("/narrative")
def narrative_info() -> dict:
    """叙述器状态：provider / model / 是否已生成 / 失败原因与退避（排查换接口用）。"""
    narrator = get_narrator()
    return {
        "provider": narrator.describe(),
        "enabled": narrator.enabled(),
        # key 形如 "2026-12-02#a1b2c3"：交易日 + 行情指纹（数据变了才重算）
        "cache": {k: {"source": "llm", "model": v[1].get("model"),
                      "trade_date": k.split("#")[0]} for k, v in _narrative.items()},
        "failures": {k: {"meta": v[1], "attempts": v[2], "trade_date": k.split("#")[0],
                         "retry_in_s": max(0, round(v[0] + _narrative_backoff(v[2]) - time.time()))}
                     for k, v in _narrative_fail.items()},
        "rate_limiter": narrator.llm_state(),
        "policy": {
            "per_trade_day": 1,
            "failure_backoff_s": [NARRATIVE_RETRY_S, NARRATIVE_RETRY_S * 2, NARRATIVE_RETRY_MAX_S],
            "max_auto_fails": MAX_NARRATIVE_FAILS,
            "note": "行情脉冲（20~45s）只跑纯规则，不触发 LLM；叙述每交易日一次，失败指数退避",
        },
        "env": {
            "LLM_PROVIDER": os.getenv("LLM_PROVIDER", ""),
            "LLM_BASE_URL": os.getenv("LLM_BASE_URL", ""),
            "LLM_MODEL": os.getenv("LLM_MODEL", ""),
            "LLM_API_KEY_set": bool(os.getenv("LLM_API_KEY")),
        },
    }


@router.post("/llm/diagnose")
def llm_diagnose() -> dict:
    """端到端探测当前 LLM 到底能不能用（D11-28「硬核开关」的配套诊断）。

    「配了 LLM 却总走模板」最难排查的地方是：**失败信息散落在四处**
    （provider 构建 / 网络 / 空 content / 校验未通过），而界面上只看到一句
    「模板」。本接口顺着真实调用链一步步跑，每一步都给出耗时与结论：

    1. **配置**：provider / model / base_url / 是否 strict；
    2. **连通**：GET /models（1.5s 级）；
    3. **最小生成**：max_tokens=32 的极短请求 → 量出真实首包延迟；
    4. **叙述预算实测**：用真实的输出预算再打一次 → 判断「够不够」；
    5. **结论**：给出 `ok` / `too_slow` / `reasoning_model` / `empty_content` /
       `timeout` / `config_error` 之一，附**可直接执行的修法**。

    注意：本接口会**真的调用模型**（会产生 1~2 次计费）。
    """
    import time as _t

    from kagent.llm import settings_store
    from kagent.llm.providers import (
        ProviderError,
        _is_reasoning_model,
        classify_failure,
    )

    out: dict = {"ok": False, "steps": [], "verdict": "", "fix": []}

    def step(name: str, **kw) -> None:
        out["steps"].append({"step": name, **kw})

    cfg = settings_store.effective()
    provider_name = getattr(cfg, "llm_provider", "offline")
    model = getattr(cfg, "llm_model", "")
    base = getattr(cfg, "llm_base_url", "")
    strict = bool(getattr(cfg, "llm_strict", False))
    timeout_s = float(getattr(cfg, "llm_request_timeout_s", 20.0) or 20.0)
    step("config", provider=provider_name, model=model, base_url=base,
         strict=strict, timeout_s=timeout_s,
         reasoning_model=_is_reasoning_model(model))

    if provider_name == "offline" or not base:
        out["verdict"] = "config_error"
        out["fix"] = ["配置 LLM_BASE_URL 与模型名，或把 provider 改成 openai"]
        return out

    narrator = get_narrator()
    prov = getattr(narrator, "provider", None)
    if prov is None or getattr(prov, "name", "offline") == "offline":
        out["verdict"] = "config_error"
        out["fix"] = ["provider 构建后仍是 offline：检查 base_url 是否可解析"]
        return out

    # ① 连通性
    try:
        t0 = _t.time()
        models = prov.list_models()
        step("models", ok=True, count=len(models), ms=int((_t.time() - t0) * 1000),
             sample=[m["id"] for m in models[:5]])
    except ProviderError as exc:
        step("models", ok=False, error=str(exc))
        models = []

    # ② 最小生成（量真实速度）
    tiny_ms = None
    try:
        t0 = _t.time()
        r = prov.complete([{"role": "user", "content": "回复两个字：可用"}],
                          max_tokens=32, temperature=0.0, json_mode=False)
        tiny_ms = int((_t.time() - t0) * 1000)
        code = classify_failure(r)
        step("tiny_call", ok=code is None, ms=tiny_ms, provider=r.provider,
             finish_reason=r.finish_reason, content_chars=len(r.text or ""),
             reasoning_chars=len(r.reasoning_text or ""), failure=code)
        tiny_fail = code
    except ProviderError as exc:
        tiny_fail = "timeout" if "超时" in str(exc) else "provider_error"
        step("tiny_call", ok=False, error=str(exc), failure=tiny_fail)

    # ③ 用真实叙述预算再打一次（这一步才能量出「叙述到底行不行」）
    budget = narrator._output_budget() if hasattr(narrator, "_output_budget") else 3000
    step("narrative_budget", max_tokens=budget)
    if tiny_fail is None:
        try:
            t0 = _t.time()
            r = prov.complete(
                [{"role": "system", "content": narrator.SYSTEM_PROMPT if hasattr(
                    narrator, "SYSTEM_PROMPT") else "只输出 JSON"},
                 {"role": "user", "content": '输出 {"ok": true}'}],
                max_tokens=budget, temperature=0.2, json_mode=True)
            ms = int((_t.time() - t0) * 1000)
            code = classify_failure(r)
            step("narrative_call", ok=code is None, ms=ms, finish_reason=r.finish_reason,
                 content_chars=len(r.text or ""), reasoning_chars=len(r.reasoning_text or ""),
                 completion_tokens=r.completion_tokens, failure=code)
        except ProviderError as exc:
            step("narrative_call", ok=False, error=str(exc))

    # ④ 结论
    tiny = next((s for s in out["steps"] if s["step"] == "tiny_call"), {})
    narr = next((s for s in out["steps"] if s["step"] == "narrative_call"), {})
    if tiny.get("failure") == "REASONING_ONLY" or narr.get("failure") == "REASONING_ONLY":
        out["verdict"] = "reasoning_model"
        out["fix"] = [
            "该模型是推理型：输出预算都花在 reasoning_content 上，content 为空",
            "方案 A（推荐）：换一个非推理模型（如 deepseek-chat / qwen-plus）",
            "方案 B：llm_max_output_tokens 调到 8000+，并把 llm_reasoning_mode=on",
            "方案 C：服务端支持时关掉思考（enable_thinking=false）",
        ]
    elif tiny.get("failure") in ("timeout", "provider_error"):
        out["verdict"] = "timeout" if tiny.get("failure") == "timeout" else "provider_error"
        out["fix"] = [
            f"单次最小请求就超过 {timeout_s:g}s → 这个端点/模型对本机不可用",
            "换更快的模型，或把 llm_request_timeout_s 调到实测可接受的值",
        ]
    elif tiny.get("failure") == "TRUNCATED":
        out["verdict"] = "truncated"
        out["fix"] = ["提高 llm_max_output_tokens"]
    elif tiny_ms is not None and tiny_ms > 15000:
        out["verdict"] = "too_slow"
        out["fix"] = [
            f"最小请求需 {tiny_ms / 1000:.1f}s，叙述要 2000+ token，实际会超时",
            "换更快的模型（本地 gguf 推理模型在这类长输出上通常不可行）",
        ]
    elif narr.get("ok"):
        out["verdict"] = "ok"
        out["fix"] = ["当前模型可用"]
    elif narr.get("failure") == "EMPTY_CONTENT":
        out["verdict"] = "empty_content"
        out["fix"] = ["服务端返回空内容：检查模型是否加载完整 / 是否限流"]
    else:
        out["verdict"] = "unknown"
        out["fix"] = ["查看 steps 里每一步的错误详情"]
    out["ok"] = out["verdict"] == "ok"
    out["strict"] = strict
    return out


@router.get("/judgements")
def judgements() -> dict:
    """轻量轮询：只回判断卡的置信度演化（前端 20s 刷一次，保持「及时跟变」）。"""
    data = bootstrap()
    return {
        "generated_at": data["meta"]["generated_at"],
        "trade_date": data["meta"]["trade_date"],
        "narrative": data["meta"]["narrative"],
        "judgements": [{k: c[k] for k in ("id", "title", "claim", "status", "confidence",
                                          "confidence_delta", "confidence_history",
                                          "next_check", "stance", "when", "why", "how",
                                          "narrative_source", "fallback_used", "llm")}
                       for c in data["judgements"]],
    }


@router.get("/stock/{code}")
def stock(code: str, chip_window: int | None = None) -> dict:
    """个股详情。

    ``chip_window``：筹码分布参与计算的日线根数（1/5/20/60/120/250），
    缺省 120。前端按所选周期传，保证「筹码 = 这个周期看到的成本结构」。
    """
    try:
        return get_service().stock(code, chip_window=chip_window)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503,
                            detail=f"行情不可用（{type(exc).__name__}）：稍后重试") from exc


@router.get("/stock/{code}/kline")
def stock_kline_page(
    code: str,
    before: str | None = Query(default=None, description="只返回该日期之前（不含）的日K；YYYY-MM-DD"),
    limit: int = Query(default=120, ge=20, le=480),
) -> dict:
    """个股日K向前翻页：从本地历史日线读更早的 K 根。

    ``/stock/{code}`` 的实时接口最多给 250 根；继续向左拖动时由这里补齐
    本地 ``data/history/kline/<code>.jsonl`` 里的历史（可能到 700+ 个交易日）。
    返回升序 bars；``next_before`` 是下一次请求应传的 before（当前最早一根）。
    """
    from kagent import paths
    from kagent.live.service import bare_code

    digits = bare_code(code)
    if not (len(digits) == 6 and digits.isdigit()):
        raise HTTPException(status_code=400, detail="code 必须是 6 位股票代码")
    if before is not None and not (
        len(before) == 10 and before[4] == "-" and before[7] == "-"
        and before.replace("-", "").isdigit()
    ):
        raise HTTPException(status_code=400, detail="before 必须是 YYYY-MM-DD")

    path = paths.data_root() / "history" / "kline" / f"{digits}.jsonl"
    # 打包版的可写 data_root 在 %LOCALAPPDATA%/Kagent/data（用于缓存/状态），
    # 只读的 history/kline 随包在 bundle 的 data/ 里；数据根没有时回退到只读包。
    if not path.exists() and paths.is_frozen():
        path = paths.bundle_dir() / "data" / "history" / "kline" / f"{digits}.jsonl"
    rows: list[dict] = []
    try:
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                    d = str(r.get("d") or "")[:10]
                    if not d or (before is not None and d >= before):
                        continue
                    o, h, l, c, v = (float(r.get(k) or 0) for k in ("o", "h", "l", "c", "v"))
                    if min(o, h, l, c) <= 0:
                        continue
                    rows.append({"d": d, "o": o, "h": h, "l": l, "c": c, "v": v})
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
    except OSError:
        rows = []
    rows.sort(key=lambda x: x["d"])
    page = rows[-limit:]
    first = page[0]["d"] if page else None
    return {
        "code": digits,
        "bars": page,
        "n": len(page),
        "has_more": len(rows) > len(page),
        "next_before": first,
        "earliest": rows[0]["d"] if rows else None,
        # 前端据此在到边时显示「已到本地最早」，不静默停在边界。
        "stop_reason": None if len(rows) > len(page) else "no-earlier-data",
    }


class DecisionBody(BaseModel):
    target: str = Field(..., description="判断卡 id / 告警 id / 代码")
    action: str = Field(..., description="accept | doubt | ignore | confirm")
    reason: str = Field(default="", max_length=500)
    code: str = Field(default="")




















@router.post("/decision")
def decision(body: DecisionBody) -> dict:
    if body.action not in ("accept", "doubt", "ignore", "confirm"):
        raise HTTPException(status_code=400, detail="action 必须是 accept/doubt/ignore/confirm")
    rec = {
        "id": f"HD-{int(time.time() * 1000)}",
        "target": body.target,
        "code": body.code,
        "action": body.action,
        "reason": body.reason,
        "at": datetime.now().isoformat(timespec="seconds"),
        "operator": "human",
    }
    with _decisions_lock:
        _decisions.append(rec)
    # D11-09：内存之外还要落盘。旧实现只放进程内 list，重启即丢——
    # 而 /decisions 的语义是「人工复核已留痕」，留痕的前提是它还在。
    decisions_store.append(rec)
    return {"ok": True, "record": rec, "note": "人工复核已留痕；不产生任何交易指令"}


@router.get("/decisions")
def decisions() -> dict:
    """最近 50 条人工决策。内存为空（如刚重启）时从落盘文件补读。"""
    with _decisions_lock:
        items = list(_decisions)
    if not items:
        items = decisions_store.all()
        with _decisions_lock:
            _decisions.extend(items)
    return {"n": len(items), "items": items[-50:],
            "persisted": decisions_store.count()}











# ---- D11-08：从本文件拆出的路由（薄壳转发，保持对外符号不变）----
def llm_get_config(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_llm`。"""
    return _api_llm.llm_get_config(*args, **kwargs)

def llm_set_config(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_llm`。"""
    return _api_llm.llm_set_config(*args, **kwargs)

def llm_models(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_llm`。"""
    return _api_llm.llm_models(*args, **kwargs)

def llm_test(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_llm`。"""
    return _api_llm.llm_test(*args, **kwargs)

def llm_reset(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_llm`。"""
    return _api_llm.llm_reset(*args, **kwargs)

def llm_regenerate(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_llm`。"""
    return _api_llm.llm_regenerate(*args, **kwargs)

from kagent.live.api_llm import LlmConfigBody as LlmConfigBody  # noqa: F401

from kagent.live.api_llm import LlmModelsBody as LlmModelsBody  # noqa: F401

def holdings_get(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_portfolio_input`。"""
    return _api_portfolio_input.holdings_get(*args, **kwargs)

def holdings_add(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_portfolio_input`。"""
    return _api_portfolio_input.holdings_add(*args, **kwargs)

def holdings_del(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_portfolio_input`。"""
    return _api_portfolio_input.holdings_del(*args, **kwargs)

def fills_preview(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_portfolio_input`。"""
    return _api_portfolio_input.fills_preview(*args, **kwargs)

def fills_save(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_portfolio_input`。"""
    return _api_portfolio_input.fills_save(*args, **kwargs)

def fills_list(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_portfolio_input`。"""
    return _api_portfolio_input.fills_list(*args, **kwargs)

def fills_clear(*args, **kwargs):
    """薄壳：实现位于 :mod:`kagent.live.api_portfolio_input`。"""
    return _api_portfolio_input.fills_clear(*args, **kwargs)

from kagent.live.api_portfolio_input import HoldingBody as HoldingBody  # noqa: F401

from kagent.live.api_portfolio_input import FillsBody as FillsBody  # noqa: F401

def _attach_slot_conclusion(payload: dict, bootstrap_data: dict) -> None:
    """把「时段结论」挂到 action payload（只读派生；失败记 faults，不抛）。"""
    try:
        from kagent.live import slot_conclusion

        payload["slot_conclusion"] = slot_conclusion.build(payload, bootstrap_data)
    except Exception as exc:  # noqa: BLE001 - 结论是增强项，失败不拦页面
        from kagent.runtime import faults as _faults

        _faults.record("api.action.slot_conclusion", exc, kind="degraded")
        payload.pop("slot_conclusion", None)


@router.get("/action")
def action() -> dict:
    """今日行动台：时段清单 + 标的级计划 + 持仓卖出侧。交易时段 30s 缓存。

    计划里额外带三块**策略层**结果（``kagent.strategy``）：
    - ``actionability``：这个标的今天到底买不买得到（涨停/一字/开板/追高）；
    - ``kelly``：按凯利公式给的仓位（受单票上限与市场状态预算双重约束）；
    - 顶层 ``playbook``：今天该做什么（状态 → 打法 → 总仓 → 动作）。
    """
    now = time.time()
    ttl = 30 if session_phase()[0] in TRADING_PHASES else 300
    hit = _cache.get("action")
    if hit and now - hit[0] < ttl:
        return hit[1]
    with _action_build_lock:
        # 单飞：并发请求等锁期间，如果 pulse 或前一个请求已构建完，直接复用。
        now = time.time()
        hit = _cache.get("action")
        if hit and now - hit[0] < ttl:
            return hit[1]
        data = bootstrap()
        svc = get_service()
        snap = svc.market_snapshot()
        # fills 传全量历史（不按日过滤）：当日执行状态由 build_action 内部按 as_of 筛，
        # 而 T+1 建仓状态推断（t1.position_state）需要看到历史买入回单
        payload = build_action(snap, data["judgements"], svc.stock,
                               holdings_store.list_holdings(),
                               fills_store.list_fills())
        attach_strategy(payload, snap, data["judgements"], strategy_context(snap, svc))
        try:
            from kagent.live import candidate_radar

            # 只读雷达：把模板命中的当前状态（买点区内/接近/高于/跌破/不可成交）
            # 与剧本门控一起带给 UI；不改变 allocations / 纸面 / 下单。
            payload["candidate_radar"] = candidate_radar.view(payload)
        except Exception as exc:  # noqa: BLE001 - 雷达失败不能影响行动台
            from kagent.runtime import faults as _faults
            _faults.record("api.action.candidate_radar", exc, kind="degraded")
        # 时段结论：把 playbook / 门控 / 结构·情绪·量能 事实写成「现在做什么 / 不做什么」
        # 的一句结论（只读派生）。失败只记 faults，不影响行动台。
        _attach_slot_conclusion(payload, data)
        # 真实 Playbook/风控闸事件单独挂到 action 端点（bootstrap 不调用
        # action，避免递归）；前端审计流会合并这两段。
        try:
            payload["decision_audit_events"] = build_decision_action_events(payload, snap)
        except Exception as exc:  # noqa: BLE001
            faults.record("api.action.decision_audit", exc, kind="degraded")
        # 关键：完成时间，不是入口时间。构建 39.8s > TTL 30s 的旧写法会写即过期，
        # 导致 pulse 每次 action() 都重建、全部线程排队（09:36–09:42 卡死）。
        _cache["action"] = (time.time(), payload)
        return payload


@router.get("/candidate-radar")
def candidate_radar_view() -> dict:
    """入场模板候选雷达（L1，只读；与观察池/自选分开）。"""
    data = action()
    return data.get("candidate_radar") or {}


@router.get("/playbook")
def playbook_card() -> dict:
    """只看今日决策卡（不返回完整行动台，供首屏/移动端快速取用）。"""
    full = action()
    return {
        "playbook": full.get("playbook"),
        "limits": full.get("limits"),
        "as_of": full.get("as_of"),
        "next_trading_day": full.get("next_trading_day"),
    }


@router.get("/auction")
def auction_panel() -> dict:
    """竞价面板：全市场高开家数 + 热概念板块高开 + 龙头竞价明细 + 持仓做 T 偏离。

    竞价时段 15s 缓存（脉冲会主动预热），其余时段 60s。
    """
    now = time.time()
    phase = session_phase()[0]
    hit = _cache.get("auction_panel")
    if hit and now - hit[0] < (15 if phase == "AUCTION" else 60):
        return hit[1]

    svc = get_service()
    snap = svc.market_snapshot()
    b = snap["breadth"]

    boards = []
    for h in (snap.get("hot_concepts") or [])[:2]:
        code = h.get("code")
        if not code:
            continue
        try:
            members = svc.board_members(code)
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.api:1630', exc, kind="degraded")
            continue
        boards.append({"name": h["name"], "code": code,
                       "stats": summarize_board_open(members)})

    from kagent.live import roles as _role_rules

    leaders = []
    _seen_leaders: set[str] = set()
    _targets: list[tuple[dict, str, str]] = []
    for _x in _role_rules.resolve_market_leaders(snap):
        if _x.get("code"):
            _targets.append((_x, "market_emotion", "市场情绪龙头"))
            _seen_leaders.add(str(_x["code"]))
    for _x in (snap.get("active_amount_leaders")
               or snap.get("leaders") or [])[:3]:
        if _x.get("code") and str(_x["code"]) not in _seen_leaders:
            _targets.append((_x, "active_amount", "成交额活跃股"))
            _seen_leaders.add(str(_x["code"]))
    prev_auc = pool_store.prev_auction(snap.get("as_of") or "")
    to_save = []
    for l, _scope, _label in _targets:
        try:
            raw = svc.auction(l["code"])
        except Exception:  # noqa: BLE001
            raw = {"items": [], "pre_close": 0.0}
        pre = raw.get("pre_close") or round(l["close"] / (1 + l["chg"] / 100), 2)
        summ = summarize_auction(raw.get("items") or [], pre)
        prev = prev_auc.get(l["code"])
        vol_ratio = None
        if prev and prev.get("matched") and summ.get("matched_last"):
            vol_ratio = round(summ["matched_last"] / prev["matched"], 2)
        # D7-16：分板溢价被吃线（主板 5% / 创业·科创 8% / 北交 12% / ST 2.5%）
        c_max = chase_open_max(str(l["code"]), str(l.get("name") or ""))
        leaders.append({
            "code": l["code"], "name": l["name"], "chg": l["chg"],
            "pre_close": pre,
            "auction": summ,
            "vol_ratio": vol_ratio,
            "chase_max": c_max,
            "over_ceil": bool(summ.get("ok")) and summ.get("open_pct", 0.0) > c_max,
            "role_scope": _scope,
            "role_label": _label,
            "boards": l.get("boards"),
            "role_reason": l.get("role_reason") or "",
        })
        if summ.get("matched_last"):
            to_save.append({"code": l["code"], "name": l["name"], "pre_close": pre,
                            "matched": summ["matched_last"], "price": summ.get("last_price", 0)})
    try:
        if to_save and snap.get("as_of"):
            pool_store.save_auction(snap["as_of"], to_save)
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:1667', exc, kind="degraded")

    t_list = []
    for h in holdings_store.list_holdings():
        try:
            st = svc.stock(h["code"])
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.api:1676', exc, kind="degraded")
            continue
        # 做 T 提示阈值随板块放宽（告警阈值的 0.6 倍：主板 3%、创业 4.2%）
        hint_th = round(t_dev_pct(str(h["code"]), str(h.get("name") or "")) * 0.6, 1)
        t_list.append({"code": h["code"], "name": h.get("name") or st.get("name"),
                       "dev_th": hint_th,
                       "t": intraday_t(st.get("intraday") or [], st["quote"]["pre_close"],
                                       dev_th=hint_th)})

    _market_auction = [x for x in leaders if x.get("role_scope") == "market_emotion"]
    _active_auction = [x for x in leaders if x.get("role_scope") == "active_amount"]
    lead = _market_auction[0] if _market_auction else {
        "name": "情绪龙头（未确认）", "auction": {"open_pct": 0.0}, "chase_max": 5.0,
        "role_scope": "unknown",
    }
    verdict = auction_verdict(
        (boards[0]["stats"]["ratio"] if boards else 0.0),
        lead["auction"]["open_pct"],
        lead["name"],
        chase_max=lead.get("chase_max", 5.0),
    )
    payload = {
        "as_of": snap.get("as_of"),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "market": {"n": b["n"], "open_n": b.get("open_n", 0),
                   "open_up": b.get("open_up", 0), "open_ratio": b.get("open_ratio", 0)},
        "verdict": verdict,
        "boards": boards,
        "leaders": leaders,  # 兼容合并列表：每项有 role_scope/role_label
        "active_amount_leaders": _active_auction,
        "market_emotion_leaders": _market_auction,
        "premium": snap.get("limit_up_premium"),
        "holdings_t": t_list,
        "gaps": [
            "昨日涨停溢价需要昨日涨停池 + 今日开盘价，当前未落库历史池",
            "竞价明细来自 opentdx stock_auction（部分标的无快照时显示 pending）",
        ],
    }
    from kagent.live.freshness import stamp as _fresh_stamp

    payload["meta"] = _fresh_stamp(
        observed_at=snap.get("collected_at"),
        ttl_s=15 if phase == "AUCTION" else 60,
        finalized=False, stale=bool(snap.get("stale")),
        source="opentdx", quality="ok" if snap.get("quality") == "ok" else "degraded",
    )
    _cache["auction_panel"] = (now, payload)
    return payload


def start_monitor() -> None:
    """启动后台脉冲 + 1s 逐笔层 + 分阶段分析器 + **启动即补算复盘结算**。"""
    global _fast

    # 启动时先补算：如果收盘时系统没运行，断档的复盘结算在这里补上。
    # 这是"过期后也要补上"的落点——不依赖当时有没有人开着软件。
    try:
        from kagent.live import review_source

        review_source.auto_settle()
    except Exception as exc:  # noqa: BLE001 - 补算失败不影响服务启动
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:1724', exc, kind="degraded")

    try:
        if _fast is None:
            _fast = FastTicker(get_service(),
                               interval_s=settings.fast_tick_interval_s,
                               slow_interval_s=settings.fast_tick_slow_s)
        _fast.start()
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:1735', exc, kind="degraded")
    try:
        if get_analyst() is None:
            set_analyst(PhaseAnalyst())
    except Exception:  # noqa: BLE001
        set_analyst(None)
    try:
        _alerts.start(_run_monitor, interval_fn=poll_interval)
    except Exception as exc:  # noqa: BLE001 - 告警线程失败不影响主服务
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:1746', exc, kind="degraded")


def stop_monitor() -> None:
    """停止 1s 快层与告警轮询；在关闭网关会话池之前调用。"""
    global _fast
    try:
        _alerts.stop()
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults

        _faults.record("silent.live.api.stop_monitor.alerts", exc, kind="degraded")
    fast, _fast = _fast, None
    if fast is None:
        return
    try:
        fast.stop()
        thread = getattr(fast, "_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=4.0)
        client = getattr(fast, "_client", None)
        if client is not None and hasattr(client, "close"):
            client.close()
    except Exception as exc:  # noqa: BLE001
        from kagent.runtime import faults as _faults

        _faults.record("silent.live.api.stop_monitor.fast", exc, kind="degraded")


def _prev_limit_up_n(as_of: str) -> int | None:
    try:
        _, rows = pool_store.prev_limit_up(as_of)
        return len(rows) or None
    except Exception:  # noqa: BLE001
        return None


def _maybe_analyze(phase: str, snap: dict) -> dict | None:
    """按阶段 profile 限频执行一次阶段分析；结果进讨论流并推 SSE。

    午休（11:30–13:00）直接跳过：休市期间盘面无变化，阶段分析会产出
    与上午重复的内容，纯属浪费 LLM 预算（D7-30）。
    """
    if not llm_allowed():
        return None
    if get_analyst() is None or not get_analyst().due(phase):
        return None
    extra: dict = {}
    if phase == "AUCTION":
        try:
            panel = auction_panel()
            if panel.get("boards"):
                b = panel["boards"][0]
                extra["board_ratio"] = b["stats"]["ratio"]
                extra["board_name"] = b["name"]
            _ml = panel.get("market_emotion_leaders") or []
            if _ml:
                extra["leader_open"] = _ml[0]["auction"]["open_pct"]
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.api:1780', exc, kind="degraded")
    tick = _fast.latest() if _fast is not None else None
    result = get_analyst().analyze(phase, snap, tick, extra)
    msg = analysis_to_message(result)
    with _msg_lock:
        if all(m["id"] != msg["id"] for m in _messages):
            _messages.append(msg)
            if len(_messages) > MAX_MESSAGES:
                del _messages[: len(_messages) - MAX_MESSAGES]
    with _analysis_lock:
        _analysis_state["seq"] += 1
        _analysis_state["latest"] = result
    return result


def _record_messages(alerts: list[dict]) -> list[dict]:
    """告警 → 讨论流消息（按消息 id 去重，保留最近 80 条）。"""
    if not alerts:
        return []
    fresh: list[dict] = []
    with _msg_lock:
        seen = {m["id"] for m in _messages}
        for a in alerts:
            msg = alert_to_message(a)
            if msg["id"] in seen:
                continue
            seen.add(msg["id"])
            _messages.append(msg)
            fresh.append(msg)
        if len(_messages) > MAX_MESSAGES:
            del _messages[: len(_messages) - MAX_MESSAGES]
    return fresh


@dataclass(frozen=True)
class PulseStage:
    """脉冲里的一个独立阶段（D14-02）。

    ## 为什么要有这个东西

    旧实现 ``_run_monitor`` 是一段直写代码：每接一个能力（纸面执行、记忆落盘、
    信号账本、观察池…）就**往函数体里追加一段 try/except**。接得越多，
    函数越长，而「哪些阶段在跑、哪些吞了异常」只能靠肉眼读代码。

    这里把每个阶段变成一条**登记**，于是：

    - 脉冲跑哪些阶段，可以直接列出来（``pulse_stages()``）；
    - 失败归因由阶段自己声明 ``fault_scope``，改代码时不会漏改字符串；
    - 新增能力只需 ``PULSE_STAGES.append(...)``，不必改动控制流。

    ``fault_scope`` 为 ``None`` 表示「失败就是要抛」——用于判断类阶段，
    它们的异常不该被吞。
    """

    name: str
    fn: Callable[["PulseContext"], None]
    fault_scope: str | None
    fault_kind: str = "failed"
    # 只在市场开盘时才跑（收盘后反复落盘没有意义）
    only_when_open: bool = False


@dataclass
class PulseContext:
    """一次脉冲的上下文：阶段之间通过它传递产物。"""

    phase: str
    snap: dict
    data: dict
    as_of: str
    plans: list[dict]
    alerts: list[dict] = field(default_factory=list)


def _stage_action_prewarm(ctx: PulseContext) -> None:
    """预热行动台（含计划标的与入场模板候选）；竞价时段顺带预热竞价面板。

    D15-30：入场模板命中（``playbook.alternatives.setups``）也要进 monitor 的
    ``entry_gate`` 确认链路，但只在剧本允许开仓（can_open_new 且预算>0）时——
    HOLD_ONLY / 预算 0 当天它们只是观察池，不应为 79 只候选逐只拉 svc.stock。
    取排名最靠前的 ``SETUP_MONITOR_MAX`` 只，控制 30s 脉冲的取数开销。
    """
    data = action()
    ctx.plans = list(data.get("plans") or [])
    pb = data.get("playbook") or {}
    if pb.get("can_open_new") and float(pb.get("max_total") or 0) > 0:
        try:
            seen = {str(p.get("code") or "") for p in ctx.plans}
            for sp in _setup_plans_from_payload(data, limit=SETUP_MONITOR_MAX):
                code = str(sp.get("code") or "")
                if code and code not in seen:
                    ctx.plans.append(sp)
                    seen.add(code)
        except Exception as exc:  # noqa: BLE001 - 模板候选接入失败不影响龙头计划
            from kagent.runtime import faults as _faults
            _faults.record("api.pulse.action_prewarm.setups", exc, kind="degraded")
    if ctx.phase == "AUCTION":
        auction_panel()  # 竞价时段预热竞价面板（15s 缓存）


def _stage_evaluate(ctx: PulseContext) -> None:
    """纯规则告警评估（含计划标的的 T+1 门控）。"""
    _holdings = holdings_store.list_holdings()
    ctx.alerts = evaluate(
        ctx.snap, ctx.data["judgements"], _holdings,
        get_service().stock, plans=ctx.plans,
        fills=fills_store.list_fills(), as_of=ctx.as_of,
        prev_limit_up_n=_prev_limit_up_n(ctx.as_of),
        entry_tracker=_entry_tracker)
    # P2-4：覆盖率对账。**独立复算**「本该报多少」，与 evaluate 结果比对，
    # 把「漏报」变成一个持续累计的数字，而不是等人工读代码去数。
    # 对账失败绝不影响告警本身。
    try:
        from kagent.live import alert_coverage

        # 去重抑制数（预演 AlertHub.push 的窗口，只读）。「规则没产」与
        # 「产了但被去重」是两回事，不能混进漏报。
        try:
            _suppressed = _alerts.count_would_suppress(ctx.alerts)
        except Exception:  # noqa: BLE001 - 计数失败不影响对账
            _suppressed = 0
        _cov = alert_coverage.reconcile(ctx.snap, _holdings, ctx.alerts,
                                        stock_fn=get_service().stock,
                                        suppressed=_suppressed)
        # P2-4 自检：连续 3 轮「本该报 > 0 却一条都没报」→ 升级为 DATA_DEGRADED。
        # 这不是行情判断，而是对「告警链路本身挂了」的告警。
        if int(_cov.get("gap_streak") or 0) >= 3 and not any(
                a.get("kind") == "DATA_DEGRADED" for a in ctx.alerts):
            from kagent.live.monitor import _mk

            ctx.alerts.append(_mk(
                "DATA_DEGRADED", "danger", "", "数据质量",
                "告警覆盖率异常：连续 3 轮「本该报但一条没报」",
                f"should_alert={_cov.get('should_alert')} · "
                f"did_alert={_cov.get('did_alert')}",
                [
                    "覆盖率对账连续 3 轮为 0：可能是规则/数据链路故障，而不是没有风险",
                    "查看 /api/v2/pulse 的 coverage 与 faults 定位",
                ],
                0.9, need_confirm=False,
                dedup_key="DATA_DEGRADED:COVERAGE_GAP",
            ))
    except Exception as exc:  # noqa: BLE001 - 测量层失败不影响告警
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:1881', exc, kind="degraded")


def _stage_candidate_radar(ctx: PulseContext) -> None:
    """入场模板候选雷达（L1）：只读状态 + 新进/进区间 info 提示。

    放在 evaluate 之后：candidate 的 info 告警与规则告警一起进入 AlertHub，
    但不改变任何 allocations / 纸面 / 下单；``need_confirm=False`` 所以不会弹关注窗。
    """
    from kagent.live import candidate_radar

    data = action()
    snap, alerts = candidate_radar.observe(data)
    data["candidate_radar"] = snap
    ctx.alerts.extend(alerts)


def _stage_invalidate_stops(ctx: PulseContext) -> None:
    """D11-29：发出「停止建仓」的标的当日作废，不再因价格回到区间而重新建议。

    这是**撤销必须有代价**的落地：避免「喊了又撤、撤了又喊」。
    """
    for a in ctx.alerts:
        if a.get("kind") in ("PLAN_STOP", "PLAN_CHASE_OFF") and a.get("code"):
            _entry_tracker.invalidate(str(a["code"]), a.get("title") or a["kind"])


def _stage_watch_archive(ctx: PulseContext) -> None:
    """阶段关注档案：把本脉冲看到的「关注标的」记进当日的分时段档案。

    纯记录：只读 action() / bootstrap 的产物，不改任何判定、不产生告警。
    时段切换时上一时段会被**冻结**（之后的新观察不再改写它）。
    """
    from kagent.live import watch_archive

    # 测试模式（KAGENT_API_TEST_MODE=1）：测试夹具的日期（如 2026-11-27）绝不能
    # 写进生产的 data/memory/watch_archive —— 那会伪造一份「当日档案」。
    # 与每日快照 archive.save 同一口径：测试里不落盘。
    if API_TEST_MODE:
        return
    data = action()
    watch_archive.observe_from_payload(data, ctx.data, date=ctx.as_of,
                                        now=datetime.now())


def _stage_slot_conclusion(ctx: PulseContext) -> None:
    """时段结论档案：把本脉冲的「现在做什么 / 不做什么」结论记进当日分时段档案。

    纯记录：只读 action()（含 ``slot_conclusion``）+ bootstrap，不改任何判定、
    不产生告警。时段切换时上一时段被**冻结**（之后的新观察不再改写它）。
    """
    from kagent.live import slot_conclusion

    # 测试模式：与 watch_archive 同口径，夹具日期绝不能写进生产档案。
    if API_TEST_MODE:
        return
    data = action()
    slot_conclusion.observe_from_action(data, ctx.data, date=ctx.as_of,
                                         now=datetime.now())


def _stage_record_messages(ctx: PulseContext) -> None:
    _record_messages(ctx.alerts)


def _stage_review_settle(ctx: PulseContext) -> None:
    """收盘后自动结算复盘（15:05 之后）；内部自带时间判断与幂等。"""
    from kagent.live import review_source

    review_source.auto_settle()


def _stage_memory_mirror(ctx: PulseContext) -> None:
    """D12-04：盘中轨迹落盘，事后再复盘能看到 14:09 到底变了什么。"""
    from kagent.live import memory_mirror

    # 15:05 后写最终 eod（并自动结案）；之前只写 trail，绝不把盘前/盘中当“日终”。
    cards = ctx.data.get("judgements") or []
    if memory_mirror._after_close():
        memory_mirror.record(cards, ctx.as_of)
    else:
        memory_mirror.record(cards, ctx.as_of, force=True)


def _stage_ledger_freeze(ctx: PulseContext) -> None:
    """信号账本：把当日「建仓/停止建仓/等回踩」计数冻结（只记计数，防刷屏）。"""
    from kagent.strategy import ledger as signal_ledger

    signal_ledger.freeze_alerts(as_of=ctx.as_of, alerts=ctx.alerts)


def _stage_paper_run(ctx: PulseContext) -> None:
    """纸面账户自动执行（不下单）。放在脉冲里，没人看页面时样本也在积累。"""
    _paper_run()


def _stage_analyze(ctx: PulseContext) -> None:
    _maybe_analyze(ctx.phase, ctx.snap)


def _stage_observe_watchlist(ctx: PulseContext) -> None:
    """自选持续观察（P_STOCK_01）：高频看、低频想；LLM 复算在独立线程。"""
    _observe_watchlist(ctx.snap, ctx.phase)


#: 一次脉冲要跑的全部阶段，**按顺序执行**。
PULSE_STAGES: list[PulseStage] = [
    PulseStage("action_prewarm", _stage_action_prewarm, "api.pulse.action_prewarm"),
    # 评估本身不吞异常：它是脉冲的核心产物，吞掉等于「今天没告警」的假象
    PulseStage("evaluate", _stage_evaluate, None),
    PulseStage("candidate_radar", _stage_candidate_radar, "api.pulse.candidate_radar",
               fault_kind="degraded"),
    # 阶段关注档案（只读记录）：必须在 candidate_radar 之后——要用本轮雷达快照；
    # 在 invalidate_stops 之前/之后都行，它不读 ctx.alerts。
    PulseStage("watch_archive", _stage_watch_archive, "api.pulse.watch_archive",
               fault_kind="degraded"),
    # 时段结论档案（只读记录）：与时段的「关注标的」档案同一套冻结语义。
    PulseStage("slot_conclusion", _stage_slot_conclusion, "api.pulse.slot_conclusion",
               fault_kind="degraded"),
    PulseStage("invalidate_stops", _stage_invalidate_stops, None),
    PulseStage("record_messages", _stage_record_messages, None),
    PulseStage("review_settle", _stage_review_settle, "api.review.auto_settle",
               fault_kind="degraded"),
    PulseStage("memory_mirror", _stage_memory_mirror, "api.memory_mirror",
               only_when_open=True),
    PulseStage("ledger_freeze", _stage_ledger_freeze, "api.ledger.freeze_alerts",
               fault_kind="persist_failed"),
    PulseStage("paper_run", _stage_paper_run, "api.paper_run"),
    # 注意：analyze / observe_watchlist **不受开盘限制**——旧实现里它们就在
    # `if market_open_now()` 之外，各自靠 llm_allowed() / due(phase) 自行节流。
    # 加 only_when_open 会让盘后阶段分析静默消失，属于语义走样。
    PulseStage("analyze", _stage_analyze, "api.pulse.analyze"),
    PulseStage("observe_watchlist", _stage_observe_watchlist, "api.pulse.watchlist"),
]


def _alert_coverage() -> dict:
    """告警覆盖率快照（P2-4）。失败不影响 /pulse。"""
    try:
        from kagent.live import alert_coverage

        return alert_coverage.snapshot()
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def _phase_marks_today() -> dict:
    """各阶段今天**实际执行**的痕迹（P2-3）。

    与 ``triggers.owners`` 的区别：后者说「谁负责」，这里说「跑没跑」。
    8 个 job 曾经是 ``_noop``，看板上两者看起来一模一样 —— 这正是要补的。
    """
    try:
        from datetime import datetime as _dt

        from kagent.live import phase_marks

        return phase_marks.today(_dt.now().strftime("%Y-%m-%d"))
    except Exception as exc:  # noqa: BLE001 - 观测失败不影响 /pulse
        return {"error": f"{type(exc).__name__}: {exc}"}


def _trigger_selfcheck() -> dict:
    """两套调度的启动期自检摘要（供 ``/pulse`` 的 ``triggers.selfcheck``）。

    为什么要在看板上暴露：``OWNERS`` 的归类只能说明「谁负责」，
    说明不了「到点真的会发生什么」。实测：8 个 job 用的是空操作处理器，
    其中 5 个曾被登记成"已接线"——**看板显示有人管，实际什么都没发生**。

    读不到调度器实例时（例如单测里没起 app）返回 ``checked=False``，
    而不是假装"没问题"。
    """
    try:
        from kagent.runtime import trigger_owners

        # 延迟 import：``api.app`` 会反过来 import 本模块（路由挂载），
        # 在模块顶层引它会形成循环导入。函数体内 import 时两边都已初始化完毕。
        # 注意 ``api.app`` 是工厂模块，没有全局 ``app``；create_app 会把最近
        # 装配的实例存到 ``_app_instance``。旧写法 ``from ... import app``
        # 在线上恒抛 ImportError，自检从未真正跑过。
        from kagent.api import app as _app_module

        _app = getattr(_app_module, "_app_instance", None)
        if _app is None:
            return {"checked": False, "note": "应用实例尚未创建，自检未执行"}

        sched = getattr(_app.state, "trade_scheduler", None)
        if sched is None:
            return {"checked": False, "note": "调度器未启动，自检未执行"}
        return trigger_owners.summary(
            scheduler_jobs=[s.name for s in sched.specs()],
            noop_jobs=sched.noop_jobs())
    except Exception as exc:  # noqa: BLE001 - 自检失败不能拖垮 /pulse
        return {"checked": False, "note": f"自检失败：{type(exc).__name__}: {exc}"}


def pulse_stages(ran: list[str] | None = None, *, is_open: bool | None = None) -> list[dict]:
    """列出脉冲阶段及其**本轮运行状态**（供 /pulse 与自检使用）。

    :param ran: 本轮实际跑过的阶段名；``None`` 表示还没有跑过任何一轮
    :param is_open: 本轮是否处于连续竞价；``None`` 取当前时刻

    只给静态登记表是不够的：用户真正要问的是「这个阶段今天到底跑没跑」。
    这里把 ``ran`` 与开盘条件合成三态 ``ran`` / ``skipped_closed`` / ``failed``
    （``skipped_closed`` 只在 ``only_when_open`` 且非开盘时成立）。
    """
    if is_open is None:
        is_open = market_open_now()
    ran_set = None if ran is None else set(ran)
    out: list[dict] = []
    for s in PULSE_STAGES:
        if ran_set is None:
            state = "unknown"           # 还没跑过一轮
        elif s.name in ran_set:
            state = "ran"
        elif s.only_when_open and not is_open:
            state = "skipped_closed"
        else:
            state = "failed"
        out.append({"name": s.name, "fault_scope": s.fault_scope,
                    "only_when_open": s.only_when_open, "state": state})
    return out


def _run_monitor() -> list[dict]:
    """执行一次脉冲（供后台线程 / 手动 check 调用）。

    一次脉冲 = 刷新行情缓存 → 预热行动台/竞价面板（按时段）→ 纯规则告警评估
    （含计划标的的 T+1 门控）→ 更新 ``_pulse_state`` 让 SSE 通知前端。
    **不调用 LLM**（叙述由 _schedule_enrich 按交易日单独管理）。

    D14-02：阶段表驱动（``PULSE_STAGES``）。旧实现是直写代码，每接一个能力就
    往函数体里追加一段 try/except；现在新增阶段只需登记，不必动控制流。
    """
    t0 = time.time()
    phase = session_phase()[0]
    data = bootstrap()
    snap = get_service().market_snapshot()
    # P2-4：把本次快照的数据源健康写入运行时状态，供 /health 返回。
    # 此前 /health 的 data_source 恒为 {"source":"unknown","quality":"ok"}。
    try:
        from kagent.live import health_state

        health_state.set_data_source(snap)
    except Exception as exc:  # noqa: BLE001 - 观测失败不影响脉冲
        faults.record("live.health_state", exc, kind="degraded")

    as_of = snap.get("as_of") or datetime.now().strftime("%Y-%m-%d")
    # D11-29：建仓确认状态机在**脉冲之间**延续——这就是「连续 N 次站稳」的载体
    # （旧实现每次评估都是新的一次，前一次看到的区间内价格完全不被记住，
    #   所以才会「进来就喊、出去就撤」）。
    _entry_tracker.roll(as_of)

    ctx = PulseContext(phase=phase, snap=snap, data=data, as_of=as_of, plans=[])
    _ran = _run_pulse_stages(ctx, is_open=market_open_now())

    with _pulse_lock:
        _pulse_state["seq"] += 1
        _pulse_state["phase"] = phase
        _pulse_state["collected_at"] = snap.get("collected_at", "")
        _pulse_state["alerts_seq"] = _alerts.latest_seq()
        _pulse_state["last_run"] = datetime.now().isoformat(timespec="seconds")
        _pulse_state["duration_ms"] = int((time.time() - t0) * 1000)
        # 本轮实际跑过的阶段。此前 `_run_pulse_stages` 算了却没人用，
        # `/pulse` 只能给出静态登记表——「谁被开盘条件跳过」在运行期不可见。
        _pulse_state["ran_stages"] = list(_ran)
    return ctx.alerts


def _run_pulse_stages(ctx: PulseContext, *, is_open: bool) -> list[str]:
    """按 ``PULSE_STAGES`` 顺序执行；返回**实际跑过**的阶段名。

    失败处理：``fault_scope`` 为 ``None`` 的阶段异常直接上抛（判断类产物不该被吞），
    其余记进 ``faults`` 后继续——监控本身不能因为某个副产物失败而停摆。
    """
    ran: list[str] = []
    for stage in PULSE_STAGES:
        if stage.only_when_open and not is_open:
            continue
        try:
            stage.fn(ctx)
        except Exception as _exc:  # noqa: BLE001
            if stage.fault_scope is None:
                raise
            faults.record(stage.fault_scope, _exc, kind=stage.fault_kind)
            continue
        ran.append(stage.name)
    return ran


@router.get("/pulse")
def pulse_state() -> dict:
    """数据脉冲状态：当前节奏 / 最近一次刷新时间与耗时（前端「自动更新」角标用）。

    D11-01：附带 ``faults`` 汇总。全仓有近百处 ``except Exception``（为了让
    监控不被拖垮），代价是被吞掉的失败不可见。``faults.status == "amber"`` 时
    前端状态条亮黄灯，并可在悬停里看到「哪个环节反复失败」。
    """
    from kagent.runtime import faults, trigger_owners

    with _pulse_lock:
        st = dict(_pulse_state)
    phase = session_phase()[0]
    _is_open = market_open_now()
    return {**st, "current_phase": phase, "interval_s": poll_interval(phase),
            # 真实连续竞价（午休 false，且此时脉冲已降频到 LUNCH_POLL_S 并停调 LLM）
            "trading": _is_open,
            "lunch_break": is_lunch_break(),
            "llm_allowed": llm_allowed(),
            "faults": faults.snapshot(),
            # D11-10：两套调度的职责边界（scheduler / pulse / request / deferred）
            # 2026-12-15：附上自检摘要 —— 只给 OWNERS 归类时，
            # 看板看不出「有几个 job 其实到点什么都不做」。
            "triggers": {**trigger_owners.describe(),
                         "selfcheck": _trigger_selfcheck(),
                         # P2-3：各阶段**实际执行过没有**（不是"谁负责"）。
                         # 此前 8 个 job 是 _noop，看板上完全看不出来。
                         "phase_marks": _phase_marks_today()},
            # P2-4：告警覆盖率 —— 「本该报 / 实际报 / 漏在哪一类」
            "coverage": _alert_coverage(),
            # D14-02：脉冲实际执行的阶段表（谁在跑、谁被开盘条件跳过、失败归哪个 scope）
            "stages": pulse_stages(st.get("ran_stages"), is_open=_is_open)}


@router.get("/alerts/live")
def alerts_live(since: int = 0) -> dict:
    return {"seq": _alerts.latest_seq(), "items": _alerts.since(since) if since else _alerts.list()}


@router.post("/monitor/check")
def monitor_check() -> dict:
    """手动跑一次评估（盘中每 60s 后台也会跑）。"""
    fresh = _alerts.push(_run_monitor())
    return {"ok": True, "new": fresh, "seq": _alerts.latest_seq(), "alerts": _alerts.list()}


@router.post("/monitor/clear")
def monitor_clear() -> dict:
    _alerts.clear()
    return {"ok": True}


@router.post("/monitor/simulate")
def monitor_simulate(kind: str = "T_OVERHEAT") -> dict:
    """演示用：注入一条合成告警，验证 SSE → 前端弹窗链路。"""
    hs = holdings_store.list_holdings()
    h = hs[0] if hs else {"code": "300308", "name": "中际旭创", "cost": 480.0, "shares": 100}
    base = {"HOLDING_STOP": ("danger", "跌破止损"),
            "T_OVERHEAT": ("warn", "分时偏离 +5.4%，量能 0.78x"),
            "BREADTH_COLLAPSE": ("danger", "上涨占比 28%，宽度转弱")}.get(kind)
    if not base:
        raise HTTPException(status_code=400, detail="kind 必须是 HOLDING_STOP / T_OVERHEAT / BREADTH_COLLAPSE")
    level, title = base
    alert = {
        "id": f"SIM-{kind}-{int(time.time())}",
        "level": level,
        "kind": kind,
        "code": h["code"],
        "name": h["name"],
        "title": f"{h['name']} {title}（模拟）",
        "subtitle": f"模拟告警 · {datetime.now():%H:%M:%S}",
        "why": ["这是 /monitor/simulate 注入的演示事件", "验证 SSE 推送与弹窗链路，不代表真实行情"],
        "judgement_id": None,
        "confidence": 0.8,
        "need_confirm": True,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "actions": ["open_chart", "accept", "ignore"],
    }
    fresh = _alerts.force(alert)
    return {"ok": True, "new": fresh, "seq": _alerts.latest_seq()}


async def stream_events(since: int = 0, topics: str = ""):
    """传输无关的实时事件生成器（SSE 与 bridge 轮询共用）。

    yield ``(event_name, data)``；``event_name`` 为 None 表示默认事件（SSE 的
    无 event 行消息，前端 ``onmessage`` 接收）。bridge 的 stream poll 直接消费
    这个生成器，避免在桥接层重写一套 tick / 告警 / 脉冲逻辑。
    """
    import asyncio

    wanted = {t.strip().lower() for t in str(topics or "").split(",") if t.strip()}
    unknown = wanted - {"tick", "market"}
    if unknown:
        raise ValueError(f"未知 topics：{sorted(unknown)}（支持 tick / market）")
    want_tick = "tick" in wanted
    want_market = "market" in wanted

    def _tick_key(payload: dict) -> tuple:
        return (payload.get("seq"), payload.get("quality"), payload.get("error"))

    def _market_key(payload: dict) -> tuple:
        root = payload.get("market") if isinstance(payload.get("market"), dict) else {}
        structure = root.get("structure") if isinstance(root.get("structure"), dict) else {}
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        return (meta.get("observed_at"), structure.get("type"))

    seq = since or _alerts.latest_seq()
    last_pulse = _pulse_state["seq"]
    last_analysis = 0
    last_ping = 0.0
    last_tick_key = None
    last_market_key = None
    last_market_check = 0.0
    if wanted:
        ready = {"topics": sorted(wanted), "initial_state": "snapshot",
                 "server_time": datetime.now().astimezone().isoformat(timespec="seconds")}
        yield "stream.ready", ready
        if want_tick:
            try:
                tp = _tick_payload()
            except Exception:  # noqa: BLE001 - 逐笔层未就绪不阻塞其它 topic
                tp = None
            if tp is not None:
                last_tick_key = _tick_key(tp)
                yield "tick.snapshot", tp
                last_ping = time.time()
        if want_market:
            try:
                mp = _sse_market_payload()
            except Exception:  # noqa: BLE001 - 快照未就绪不阻塞其它 topic
                mp = None
            if mp is not None:
                last_market_key = _market_key(mp)
                yield "market.snapshot", mp
                last_ping = time.time()
    while True:
        fresh = _alerts.since(seq)
        if fresh:
            seq = fresh[-1]["seq"]
            for a in fresh:
                yield None, {"type": "alert", "alert": a}
                yield None, {"type": "message", "message": alert_to_message(a)}
            last_ping = time.time()
        with _analysis_lock:
            a_seq = _analysis_state["seq"]
            a_latest = _analysis_state["latest"]
        if a_seq != last_analysis and a_latest:
            last_analysis = a_seq
            yield None, {"type": "analysis", "analysis": a_latest}
            yield None, {"type": "message", "message": analysis_to_message(a_latest)}
        if _pulse_state["seq"] != last_pulse:
            last_pulse = _pulse_state["seq"]
            with _pulse_lock:
                payload = {"type": "pulse", **{k: _pulse_state[k] for k in
                           ("seq", "phase", "collected_at", "alerts_seq", "duration_ms")}}
            yield None, payload
            last_ping = time.time()
        now = time.time()
        if want_tick:
            try:
                tp = _tick_payload()
            except Exception:  # noqa: BLE001 - 单 tick 失败保持连接
                tp = None
            if tp is not None:
                key = _tick_key(tp)
                if key != last_tick_key:
                    last_tick_key = key
                    yield "tick.snapshot", tp
                    last_ping = now
        if want_market and now - last_market_check >= 2.0:
            last_market_check = now
            try:
                mp = _sse_market_payload()
            except Exception:  # noqa: BLE001 - 单市场切片失败保持连接
                mp = None
            if mp is not None:
                key = _market_key(mp)
                if key != last_market_key:
                    last_market_key = key
                    yield "market.snapshot", mp
                    last_ping = now
        if not fresh and time.time() - last_ping >= 15:
            yield None, {"type": "ping", "seq": seq}
            last_ping = time.time()
        await asyncio.sleep(1.0 if want_tick else 2.0)


@router.get("/stream")
async def stream(request: Request, since: int = 0, topics: str = "") -> StreamingResponse:
    """SSE 适配器：把 stream_events 编成 text/event-stream（HTTP 开发/兼容路径）。"""
    import json

    from kagent.api.sse import enable_sse_disconnect_listener

    wanted = {t.strip().lower() for t in str(topics or "").split(",") if t.strip()}
    unknown = wanted - {"tick", "market"}
    if unknown:
        raise HTTPException(status_code=400,
                            detail=f"未知 topics：{sorted(unknown)}（支持 tick / market）")
    enable_sse_disconnect_listener(request.scope)

    async def gen():
        yield "retry: 3000\n\n"
        async for name, data in stream_events(since=since, topics=topics):
            payload = json.dumps(data, ensure_ascii=False, default=str)
            if name:
                yield f"event: {name}\ndata: {payload}\n\n"
            else:
                yield f"data: {payload}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _market_block(snap: dict) -> dict:
    """与 bootstrap.market 同构的行情块（从最新快照现算，不吃 bootstrap 30s 缓存）。"""
    phase, phase_note = session_phase()
    segment, segment_note = market_segment()
    from kagent.live.freshness import stamp as _fresh_stamp

    _snap_ttl_s = None
    try:
        _snap_ttl_s = get_service()._snap_ttl()
    except Exception as exc:  # noqa: BLE001 - 仅用于计算 expires_at
        from kagent.runtime import faults as _faults

        _faults.record("silent.live.api.snap_ttl", exc, kind="degraded")
    _quality = "ok" if snap.get("quality") == "ok" else "degraded"
    _fresh_meta = _fresh_stamp(
        observed_at=snap.get("collected_at"), ttl_s=_snap_ttl_s,
        finalized=False, stale=bool(snap.get("stale")),
        source="opentdx", quality=_quality,
    )
    return {
        "meta": {
            **_fresh_meta,
            "source": snap["source"],
            "quality": _quality,
            "collected_at": snap["collected_at"],
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "trade_date": snap["as_of"],
            "next_trading_day": next_trading_day(),
        },
        "phase": {"name": phase, "note": phase_note,
                  "segment": segment, "segment_note": segment_note,
                  "next_check": next_phase_check()},
        "market": {
            "date": snap["as_of"],
            "structure": snap["structure"],
            "legacy_breadth_label": snap.get("legacy_breadth_label") or {},
            "market_read": snap.get("market_read") or {},
            "tone": ("ATTACK" if snap["structure"]["type"] in ("情绪高潮", "普涨", "抱团") else
                     "DEFEND" if snap["structure"]["type"] in
                     ("撤退", "高潮退潮", "高位杀跌") else "OBSERVE"),
            "indexes": snap["indexes"],
            "breadth": snap["breadth"],
            # D14-04：与另一处 bootstrap 保持同构，避免两条路径输出不一致
            "sentiment": snap.get("sentiment") or {"available": False},
            "streak_max": snap.get("streak_max"),
            "liquidity": snap["liquidity"],
            "size_bias": snap["size_bias"],
            "concepts": snap["concepts"],
            "industries": snap["industries"],
            "hot_concepts": snap["hot_concepts"],
            "leaders": snap["leaders"],  # deprecated alias；真名 active_amount_leaders
            "active_amount_leaders": snap.get("active_amount_leaders") or snap["leaders"],
            "market_emotion_leaders": snap.get("market_emotion_leaders") or [],
            "market_emotion_leader": snap.get("market_emotion_leader"),
            "market_emotion_leaders_meta": snap.get("market_emotion_leaders_meta") or {},
            "role_definition_version": snap.get("role_definition_version", "strength-roles-v1"),
            # 题材线（每条线各有各的龙头/先锋/中军）+ 风格切换判定
            "theme_lines": snap.get("theme_lines") or {"available": False, "lines": []},
            "top_list": snap["top_list"],
            "bottom_list": snap["bottom_list"],
            "daily": snap["daily"],
        },
        "watchlist": build_watchlist(snap, [], holdings_store.list_holdings(),
                                     get_service().stock),
        "risk": {
            "tone": ("WARN" if snap["structure"]["type"] in
                     ("情绪高潮", "撤退", "高潮退潮", "高位杀跌") else "OK"),
            "position_cap": 0.6,
            "position_pct": 0.0,
            "blocks": [],
            "notes": [
                f"规则引擎结构：{snap['structure']['type']}",
                "情绪高潮态仓位上限 60%，不允许满仓过夜",
                "无持仓：T 窗口不激活，做 T 建议为空",
            ],
        },
        "pulse": {**_pulse_state, "interval_s": poll_interval(phase),
                  "lunch_break": is_lunch_break(), "llm_allowed": llm_allowed()},
    }


def _public_snap(snap: dict) -> dict:
    """剥离策略层内部字段（``_rows`` 等），保证不影响既有 API 契约。"""
    return {k: v for k, v in (snap or {}).items() if not str(k).startswith("_")}


@router.get("/market")
def market_slice() -> dict:
    """轻量行情切片（前端脉冲刷新用）：指数/宽度/量能/板块/观察池 + 脉冲状态。"""
    phase = session_phase()[0]
    from kagent.live import cache_policy as _TTL

    ttl = _TTL.MARKET_SLICE_LIVE if phase in TRADING_PHASES else _TTL.MARKET_SLICE_OFF
    now = time.time()
    hit = _cache.get("market_slice")
    if hit and now - hit[0] < ttl:
        return hit[1]
    snap = get_service().market_snapshot()
    payload = _market_block(snap)
    _cache["market_slice"] = (now, payload)
    return payload


def _sse_market_payload() -> dict | None:
    """给 SSE 用的行情切片：**不冷启动全 A 构建**（快照不在内存就返回 None）。

    复用 ``market_slice`` 的缓存与 ``_market_block`` 同构输出；数据未变时
    调用方按 ``meta.observed_at`` 去重，不会每隔几秒把同一份大 payload 重发。
    """
    from kagent.live import cache_policy as _TTL

    phase = session_phase()[0]
    ttl = _TTL.MARKET_SLICE_LIVE if phase in TRADING_PHASES else _TTL.MARKET_SLICE_OFF
    now = time.time()
    hit = _cache.get("market_slice")
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        snap = get_service().snapshot_peek()
    except Exception:  # noqa: BLE001 - SSE 不因快照不可用而断开
        snap = None
    if not snap:
        return None
    payload = _market_block(snap)
    _cache["market_slice"] = (now, payload)
    return payload


@router.get("/regime")
def regime_card() -> dict:
    """市场状态卡：结构市 / 无主线轮动 / 震荡 / 防御，含四因子与证据。

    单独暴露的意义：判断卡（``/judgements``）只讲「市场在发生什么」，
    这张卡讲「今天是哪一类市场」——后者才决定用哪种打法。
    """
    snap = get_service().market_snapshot()
    ctx = strategy_context(snap, get_service())
    rg = ctx["regime"]
    out = rg.to_dict()
    out["factors_raw"] = {k: v for k, v in (ctx.get("factors") or {}).items() if k != "available"}
    return out


# ---------------------------------------------------------------- 交易类型研判（空仓时做什么）
# 用户明确要求：「打板接力 / 做 T / 趋势跟随」也要并进同一套剧本。
# 判断顺序是硬性的：先看有没有持仓（做 T 的前提）→ 再看趋势是否成立 → 最后才谈打板。

TRADE_TYPE_LABEL = {
    "T": "做 T（先卖后买，当日了结）",
    "TREND": "趋势跟随（持有为主，回踩买）",
    "LIMIT_UP": "打板接力（首板确认后次日买）",
    "CASH": "不做（空仓等待）",
}

# 打板需要的最小条件（缺一条就不给打板建议）
LIMIT_UP_MIN_LIMIT_UPS = 50     # 全市场涨停至少这么多（赚钱效应）
LIMIT_UP_MIN_STREAK = 0         # 至少要有无连板的涨停（禁绝一字时另判）
LIMIT_UP_MAX_FAIL_RATE = 0.35   # 炸板率上限（超过说明打板环境恶化）


@router.get("/trade-types")
def trade_types() -> dict:
    """空仓/持仓下，三种交易类型今天各自成不成立（附阈值与理由）。

    只给「今天这类交易能不能做」，不给具体下单指令（下单仍走行动台的标的计划）。
    """
    svc = get_service()
    snap = svc.market_snapshot()
    ctx = strategy_context(snap, svc)
    rg = ctx["regime"]
    b = snap.get("breadth") or {}
    holdings = holdings_store.list_holdings()
    fills = fills_store.list_fills()
    try:
        from kagent.strategy import regime_factors
        light = regime_factors.collect_cached(
            snap, snap.get("_rows") or [],
            svc.client() if hasattr(svc, "client") else None, svc, light=True)
    except Exception:  # noqa: BLE001
        light = {}
    out: dict = {"as_of": snap.get("as_of"), "regime": rg.to_dict(), "holdings_n": len(holdings)}
    kinds = {}

    # ---- ① 做 T：必须有可卖的持仓 ----
    sellable = [h for h in holdings if h.get("bought_at") and h.get("bought_at") < str(snap.get("as_of"))]
    t_ok = bool(sellable) and rg.state != regime.REGIME_DEFENSE
    kinds["T"] = {
        "label": TRADE_TYPE_LABEL["T"], "ok": t_ok,
        "reasons": ([f"可卖持仓 {len(sellable)} 笔（T-1 及更早建仓）"] if sellable
                    else ["无 T-1 可卖持仓：当日买入受 T+1 锁定，今天卖不掉"]),
        "params": {"max_portion": 0.33, "rule": "先卖后买、当日了结；放量突破则 T 飞不追"},
        "missing": [] if sellable else ["持仓（含建仓日期）"],
    }

    # ---- ② 趋势跟随：结构市/震荡向上时才做 ----
    streak = light.get("streak_max")
    persist = light.get("persist_ratio")
    trend_ok = (rg.state in (regime.REGIME_STRUCTURE, regime.REGIME_TREND)
                and rg.can_open_new)
    # score 为 None 表示证据不足、分数无意义（D12-14），不要在文案里编一个方向
    _score_txt = f"（分 {rg.score:+.2f}）" if rg.score is not None else "（分数不可用）"
    trend_reasons = [f"市场状态 {rg.label}{_score_txt}"]
    if persist is not None:
        trend_reasons.append(f"板块持续度 {persist:.0%}")
    if not trend_ok:
        trend_reasons.append("状态不允许开新仓或波动过大，趋势跟随的胜率不够")
    kinds["TREND"] = {
        "label": TRADE_TYPE_LABEL["TREND"], "ok": trend_ok, "reasons": trend_reasons,
        "params": {"entry": "回踩买点区间后再买", "hold_rule": "跌破 MA20 减半", "stop": "1.5×ATR"},
        "missing": [],
    }

    # ---- ③ 打板接力：涨停家数 / 连板高度 / 集中度都要够 ----
    lu = int(b.get("limit_up") or 0)
    conc = light.get("concentration")
    lu_ok = (lu >= LIMIT_UP_MIN_LIMIT_UPS
             and (streak is not None and streak >= LIMIT_UP_MIN_STREAK)
             and (conc is None or conc >= 0.3)
             and rg.state != regime.REGIME_DEFENSE)
    lu_reasons = [f"全市场涨停 {lu} 家（门槛 {LIMIT_UP_MIN_LIMIT_UPS}）"]
    if streak is not None:
        if streak <= 0:
            lu_reasons.append("无涨停")
        elif streak == 1:
            lu_reasons.append("最高首板")
        else:
            lu_reasons.append(f"最高 {streak} 连板")
    if conc is not None:
        lu_reasons.append(f"涨停概念集中度 {conc:.0%}")
    if rg.state == regime.REGIME_ROTATION:
        lu_reasons.append("轮动市里首板次日溢价不稳定，打板只做最强首板、且≤1 成仓")
    kinds["LIMIT_UP"] = {
        "label": TRADE_TYPE_LABEL["LIMIT_UP"], "ok": lu_ok, "reasons": lu_reasons,
        "params": {"entry": "次日竞价 0~+3%、量比≥1.2", "stop": "当日跌破均价线离场",
                   "size": "≤10%（轮动市）", "avoid": "一字板、开板回落不接"},
        "missing": [k for k, v in (("streak_max", streak), ("concentration", conc)) if v is None],
    }

    # ---- 空仓结论：都不成立就明确说「不做」 ----
    kinds["CASH"] = {
        "label": TRADE_TYPE_LABEL["CASH"],
        "ok": not any(kinds[k]["ok"] for k in ("T", "TREND", "LIMIT_UP")),
        "reasons": ["三种玩法今天都不成立时，最好的操作是不操作"],
        "params": {"rule": "空仓也是仓位；等状态切换或主线出现再进场"}, "missing": [],
    }
    out["kinds"] = kinds
    out["allowed"] = [k for k in ("T", "TREND", "LIMIT_UP") if kinds[k]["ok"]]
    return out


# ---------------------------------------------------------------- 纸面账户（自动执行 + 教训）
# 硬边界：不下单、不接券商；只按剧本在本地模拟簿记，用来产生「真实样本」给凯利与教训。
# 教训只出**提案**（requires_human_confirm 恒为 True），绝不自动改参数。

def _paper_inputs() -> dict:
    """取纸面执行需要的当日输入：计划（含可直接开空的替代候选）/剧本/现价/日 K。"""
    from kagent.strategy import history_data as hd

    svc = get_service()
    snap = svc.market_snapshot()
    as_of = str(snap.get("as_of") or "")
    data = action()          # 复用行动台（含 playbook / plans / actionability / kelly）
    plans = list(data.get("plans") or [])
    # 替代候选也能进纸面：它们是「龙头买不到时同主线的可买票」，
    # 不带 entry/stop 时用当日收盘 ±3% / 3.5% 兜底（与行动台买点公式同源）。
    for alt in ((data.get("playbook") or {}).get("alternatives") or {}).get("items") or []:
        code = str(alt.get("code") or "")
        if not code or any(str(p.get("code")) == code for p in plans):
            continue
        close = float(alt.get("close") or 0)
        if close <= 0:
            continue
        plans.append({
            "code": code, "name": alt.get("name") or code, "close": close,
            "chg": alt.get("chg") or 0.0,
            "entry": {"zone": [round(close * 0.995, 2), round(close * 1.03, 2)]},
            "stop": {"price": round(close * 0.965, 2)},
            "target": {"t1": round(close * 1.07, 2), "t2": round(close * 1.105, 2)},
            "actionability": {"tradable": True, "entry_unreachable": False, "level": "TRADABLE"},
            "kelly": {"pct": float((data.get("playbook") or {}).get("new_positions", {})
                                   .get("single_pct") or 0.05)},
            "stance": "同主线候选",
        })

    codes = {str(p.get("code")) for p in plans} | set(
        (get_paper_engine().account.positions or {}).keys())
    prices: dict[str, float] = {}
    client = svc.client() if hasattr(svc, "client") else None
    for code in codes:
        try:
            prices[code] = float(svc.stock(code)["quote"]["close"])
        except Exception as exc:  # noqa: BLE001 - 个股取数失败则用计划里的收盘价
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.api:2472', exc, kind="degraded")
            continue
    for p in plans:
        prices.setdefault(str(p.get("code")), float(p.get("close") or 0))

    def bars_fn(code: str) -> list[dict]:
        return hd.bars(code, client)

    return {"as_of": as_of, "plans": plans, "playbook": data.get("playbook") or {},
            "prices": prices, "bars_fn": bars_fn}


def _paper_run() -> dict:
    """执行一次纸面交易日（盘后/收盘日线口径；盘中价格变化时同日可多次买）。"""
    if API_TEST_MODE:
        return {"ok": False, "reason": "test_mode"}
    try:
        ctx = _paper_inputs()
        if not ctx["as_of"]:
            return {"ok": False, "reason": "no_as_of"}
        eng = get_paper_engine()
        res = eng.run_day(
            as_of=ctx["as_of"], prices=ctx["prices"], plans=ctx["plans"],
            playbook=ctx["playbook"], bars_fn=ctx["bars_fn"])
        # 即使当日没成交，last_run/runs/决策解释也已经变化，必须落盘。
        persist_paper_engine(eng)
        return res
    except Exception as exc:  # noqa: BLE001 - 纸面执行失败不影响主链路
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}


@router.get("/paper")
def paper_status() -> dict:
    """纸面账户：权益/持仓/成交/已平仓 + 教训（含归因）。"""
    eng = get_paper_engine()
    review = _paper_review(eng)
    payload = eng.account.to_dict()
    # 「一次性诊断」：即使还没执行过，也要说清此刻会不会买、为什么
    why = dict(eng.last_why or {})
    if not why:
        try:
            ctx = _paper_inputs()
            why = eng.explain_idle(ctx["playbook"], ctx["plans"])
        except Exception:  # noqa: BLE001
            why = {"code": "UNKNOWN", "blocked": True, "text": "无法取得当前盘面"}
    payload.update({
        "last_run": eng.last_run, "last_action": eng.last_action, "runs": eng.runs,
        "why_idle": why,
        "log": eng.log[-30:],
        "review": review,
        "state_warning": paper_state_warning(),
    })
    return payload


@router.post("/paper/run")
def paper_run_now() -> dict:
    """手动执行一次纸面交易日（正常情况下由脉冲自动执行）。"""
    res = _paper_run()
    res["account"] = get_paper_engine().account.stats()
    return res


@router.post("/paper/reset")
def paper_reset(initial_cash: float | None = None) -> dict:
    """重置纸面账户（资金规模可指定）。只清纸面簿记，不动真实数据。"""
    from kagent.strategy import paper as paper_mod

    reset_paper_engine(initial_cash or paper_mod.INITIAL_CASH)
    return {"ok": True, "account": get_paper_engine().account.stats()}


def _paper_review(eng) -> dict:
    """对已平仓交易做归因 + 教训提案（计划引用从信号账本取，行情走缓存日 K）。"""
    from kagent.strategy import history_data as hd
    from kagent.strategy import ledger as signal_ledger

    plan_rows = {r.get("ref_id"): r for r in signal_ledger.read() if r.get("kind") == "plan"}
    svc = get_service()
    client = svc.client() if hasattr(svc, "client") else None

    def bars_fn(code: str) -> list[dict]:
        return hd.bars(code, client)

    def limit_pct_fn(code: str, name: str) -> float:
        from kagent.data.limit_rules import LIMIT_PCT, board_of, is_st

        pct = LIMIT_PCT["ST"] if is_st(name) else LIMIT_PCT.get(board_of(code), LIMIT_PCT["MAIN"])
        return pct * 100

    return eng.review(plans_history=plan_rows, bars_fn=bars_fn,
                      limit_pct_fn=limit_pct_fn)


# ---------------------------------------------------------------- 历史记忆
# 数据源三处合流：每日快照摘要（live/archive）+ 判断历史（memory_mirror）
# + 信号账本（strategy/ledger）。回放兑现用日 K，与凯利胜率同一套口径。

def _overlay_rebuilt_market(snapshots: dict[str, dict]) -> int:
    """把收盘重建的实际宽度/成交额盖到历史快照上（只读补全，不改原文件）。

    历史页旧实现直接读 ``data/memory/daily/<date>.json``，其中 12-03/04/09/10/11/14
    是 08:53/09:28/10:41 的盘中/盘前快照（0 涨停、184 亿成交、n=1140 等），
    与复盘结算使用的 ``review_actuals_rebuilt.json`` 打架。以重建的收盘值为准；
    结构/题材无法从日线重建，保留原快照并标 ``data_source=rebuilt_close``。
    """
    try:
        from kagent.live import actuals_rebuild

        rebuilt = actuals_rebuild.load() or {}
    except Exception:  # noqa: BLE001 - 没有重建文件就保持旧行为
        return 0
    n = 0
    for d, act in rebuilt.items():
        snap = snapshots.get(d)
        if not isinstance(snap, dict) or not isinstance(act, dict):
            continue
        b = dict(snap.get("breadth") or {})
        for k in ("n", "up", "down", "flat", "up_ratio", "limit_up",
                  "limit_down", "median", "mean"):
            if act.get(k) is not None:
                b[k] = act[k]
        snap["breadth"] = b
        liq = dict(snap.get("liquidity") or {})
        new_amt = act.get("amount_yi")
        if new_amt is not None:
            old_amt = liq.get("amount_yi")
            try:
                same = bool(old_amt) and abs(float(old_amt) / float(new_amt) - 1) < 0.02
            except (TypeError, ValueError, ZeroDivisionError):
                same = False
            liq["amount_yi"] = new_amt
            if not same:
                # 旧 ratio/state 是盘中累计口径，不能和新收盘成交额拼在一起。
                liq["ratio"] = None
                liq["state"] = "UNKNOWN"
        snap["liquidity"] = liq
        snap["_rebuilt_actual"] = {"source": act.get("source"),
                                   "built_at": act.get("built_at")}
        n += 1
    return n


def _history_bundle() -> dict:
    """一次读齐历史页需要的原始数据（不在此处解析，交给 ``memory.history``）。"""
    from kagent.memory import history as memory_history
    from kagent.strategy import ledger as signal_ledger

    svc = get_service()
    snapshots = archive.load_all()
    _overlay_rebuilt_market(snapshots)
    cards_by_date: dict[str, list[dict]] = {}
    for d, s in snapshots.items():
        cards_by_date[d] = [
            {**c, "theme": c.get("theme")} for c in (s.get("judgements") or [])
        ]
    return {
        "module": memory_history,
        "client": svc.client() if hasattr(svc, "client") else None,
        "snapshots": snapshots,
        "cards_by_date": cards_by_date,
        "fills": fills_store.list_fills(),
        "ledger_rows": signal_ledger.read(),
        "history": memory_history._read_jsonl(memory_history.JUDGEMENT_PATH),
    }


def _maybe_backfill_archive() -> None:
    """首次打开历史页时，用指数日 K 补建最近若干交易日的市场段（每天最多一次）。"""
    global _archive_backfilled
    if _archive_backfilled or API_TEST_MODE:
        return
    _archive_backfilled = True
    try:
        snap = get_service().market_snapshot()
        as_of = str(snap.get("as_of") or "")
        client = get_service().client() if hasattr(get_service(), "client") else None
        if as_of:
            archive.save(as_of, snap)
        archive.backfill(client, as_of=as_of, days=12)
    except Exception as exc:  # noqa: BLE001 - 补建失败不影响历史页读取
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:2603', exc, kind="degraded")


@router.get("/history")
def history_timeline(limit: int = 60) -> dict:
    """历史记忆：按交易日倒序的时间线（每日一行摘要，供列表页）。"""
    _maybe_backfill_archive()
    b = _history_bundle()
    data = b["module"].timeline(
        client=b["client"], snapshots=b["snapshots"], cards_by_date=b["cards_by_date"],
        fills=b["fills"], ledger_rows=b["ledger_rows"], history=b["history"],
        limit=max(1, min(limit, 120)),
    )
    data["stats"] = b["module"].stats(
        fills=b["fills"], ledger_rows=b["ledger_rows"], client=b["client"],
        cards_by_date=b["cards_by_date"], history=b["history"])
    return data


@router.get("/history/{date}")
def history_day(date: str) -> dict:
    """某一交易日的完整档案：市场 / 策略 / 判断 / 计划 / 兑现 / 交易。"""
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="date 必须是合法的 YYYY-MM-DD") from None
    b = _history_bundle()
    arc = b["module"].build_archive(
        date, client=b["client"], snapshots=b["snapshots"],
        cards_by_date=b["cards_by_date"], fills=b["fills"],
        ledger_rows=b["ledger_rows"], history=b["history"])
    return arc.to_dict()


@router.get("/history-stats")
def history_stats_view() -> dict:
    """历史统计：交易层（成交 FIFO）/ 策略层（计划回放）/ 判断层（主题校准）。"""
    b = _history_bundle()
    return b["module"].stats(
        fills=b["fills"], ledger_rows=b["ledger_rows"], client=b["client"],
        cards_by_date=b["cards_by_date"], history=b["history"])


@router.get("/messages")
def messages(since: int = 0) -> dict:
    """讨论流实时消息（与 SSE type=message 同构，供重连补齐）。"""
    with _msg_lock:
        items = list(_messages)
    return {"items": items, "n": len(items)}


_INDEX_TICK_CACHE: dict = {"at": 0.0, "payload": None}
_INDEX_TICK_SPECS = [
    ("SH", "000001", "上证指数"), ("SZ", "399001", "深证成指"),
    ("SZ", "399006", "创业板指"), ("SH", "000688", "科创50"),
    ("SH", "000852", "中证1000"), ("SH", "000016", "上证50"),
]


@router.get("/index-tick")
def index_tick(refresh: bool = False) -> dict:
    """大盘指数**当日分时**（缩略图用）：6 个指数 × 1 分钟线，30s 缓存。

    为什么单独一个端点：快照里的 ``indexes[].spark`` 是近 20 日**日线**
    （spark 长度 20），不是分时。分时要走 opentdx 的 ``stock_tick_chart``
    （注意 market 必须是 ``MARKET`` 枚举，传字符串会返回空）。
    """
    import time as _time

    now = _time.time()
    cached = _INDEX_TICK_CACHE.get("payload")
    from kagent.live import cache_policy as _TTL

    if not refresh and cached and now - float(_INDEX_TICK_CACHE.get("at") or 0) < _TTL.INDEX_TICK:
        return cached

    from kagent.data.enums import MARKET

    mk_map = {"SH": MARKET.SH, "SZ": MARKET.SZ}
    try:
        client = get_service().client()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"行情源不可用：{exc}") from exc

    items: dict = {}
    for mk, code, name in _INDEX_TICK_SPECS:
        pts: list[dict] = []
        try:
            rows = client.stock_tick_chart(mk_map[mk], code) or []
            for r in rows:
                tt = r.get("time")
                ts = tt.strftime("%H:%M") if hasattr(tt, "strftime") else str(tt)[:5]
                p = float(r.get("price") or 0)
                if p > 0:
                    pts.append({"t": ts, "p": round(p, 3), "avg": round(float(r.get("avg") or 0), 3)})
        except Exception:  # noqa: BLE001 - 单指数失败不影响其余
            pts = []
        items[code] = {"code": code, "name": name, "points": pts}

    from kagent.live.freshness import stamp as _fresh_stamp

    _observed = datetime.now().isoformat(timespec="seconds")
    _any_points = any(bool(v.get("points")) for v in items.values())
    payload = {"ok": True, "as_of": _observed.replace("T", " "),
               "items": items,
               "meta": _fresh_stamp(
                   observed_at=_observed, ttl_s=_TTL.INDEX_TICK, finalized=False, stale=False,
                   source="opentdx", quality="ok" if _any_points else "degraded")}
    _INDEX_TICK_CACHE["at"] = now
    _INDEX_TICK_CACHE["payload"] = payload
    return payload


def _tick_payload() -> dict:
    """逐笔层 payload + 统一 meta（REST ``/tick`` 与 SSE ``tick.snapshot`` 共用）。"""
    if _fast is None:
        raise HTTPException(status_code=503, detail="逐笔层未启动")
    payload = _fast.latest()
    from kagent.live.freshness import stamp as _fresh_stamp

    quality = str(getattr(_fast, "quality", None) or payload.get("quality") or "ok")
    meta = _fresh_stamp(
        observed_at=payload.get("ts"),
        ttl_s=payload.get("effective_s") or payload.get("interval_s"),
        finalized=False, stale=quality != "ok",
        source="opentdx", quality=quality if quality != "init" else "degraded",
    )
    return {**payload, "meta": meta}


@router.get("/tick")
def tick() -> dict:
    """1 秒逐笔层：指数/龙头/持仓报价（竞价窗口含 9:15 序列）。"""
    return _tick_payload()


@router.get("/analysis")
def analysis_state() -> dict:
    """分阶段分析：最新一条 + 各阶段历史 + 频率配置（前端展示/排查用）。"""
    with _analysis_lock:
        st = {"seq": _analysis_state["seq"], "latest": _analysis_state["latest"]}
    profiles = {
        phase: {k: prof[k] for k in ("agent", "role", "min_interval", "focus")}
        for phase, prof in PROFILES.items()
    }
    return {**st, "history": get_analyst().history() if get_analyst() else {}, "profiles": profiles,
            "enabled": get_analyst().enabled() if get_analyst() else False}


@router.post("/analysis/run")
def analysis_run(phase: str | None = None) -> dict:
    """手动触发一次阶段分析（忽略限频，用于验证/演示）。"""
    snap = get_service().market_snapshot()
    p = phase or session_phase()[0]
    if get_analyst() is None:
        raise HTTPException(status_code=503, detail="分析器未启动")
    extra: dict = {}
    if p == "AUCTION":
        try:
            panel = auction_panel()
            if panel.get("boards"):
                b = panel["boards"][0]
                _ml = panel.get("market_emotion_leaders") or []
                extra = {"board_ratio": b["stats"]["ratio"], "board_name": b["name"],
                         "leader_open": _ml[0]["auction"]["open_pct"] if _ml else None}
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.api:2693', exc, kind="degraded")
    result = get_analyst().analyze(p, snap, _fast.latest() if _fast else None, extra)
    msg = analysis_to_message(result)
    with _msg_lock:
        if all(m["id"] != msg["id"] for m in _messages):
            _messages.append(msg)
    with _analysis_lock:
        _analysis_state["seq"] += 1
        _analysis_state["latest"] = result
    return {"ok": True, "analysis": result, "message": msg}

# D11-08：子模块导入放在末尾（子模块反向依赖本模块的 get_service / _bootstrap）。
from kagent.live import api_llm as _api_llm  # noqa: E402
from kagent.live import api_portfolio_input as _api_portfolio_input  # noqa: E402


# ---------------------------------------------------------------- 模块级代理（D11-08）
# 拆分后 ``_analyst`` 的实体在 ``api_state``。为了不破坏
# ``monkeypatch.setattr(live_api, "_analyst", Fake)`` 这类既有注入，把**模块对象的
# 类型**就地换成一个转发子类（注意：不是新建模块对象，否则函数 __globals__ 会失联）。
class _LiveApiModule(types.ModuleType):
    _FORWARD = ("_analyst",)

    def __getattr__(self, name):
        if name in self._FORWARD:
            return getattr(api_state, name)
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    def __setattr__(self, name, value):
        if name in self._FORWARD:
            setattr(api_state, name, value)
            return
        super().__setattr__(name, value)


if not isinstance(sys.modules[__name__], _LiveApiModule):
    sys.modules[__name__].__class__ = _LiveApiModule


# ───────────────────────── 题材线资金流聚合 ─────────────────────────
# 前端「资金流」模式按题材线看钱往哪去。个股的主力净额在服务层快照里是
# `main_net_yi`（已换算成亿），这里只做聚合，不重新取数——保证页面上
# 「题材合计」与点开后的「个股明细」是同一份数字。
def _flow_member(row: dict) -> dict:
    chg = row.get("chg")
    return {
        "code": str(row.get("code") or ""),
        "name": str(row.get("name") or ""),
        "role": str(row.get("role") or ""),
        "chg": round(float(chg), 2) if chg is not None else None,
        "main_net_yi": round(float(row.get("main_net_yi") or 0.0), 3),
        "amount_yi": round(float(row.get("amount_yi") or 0.0), 2),
    }


def _flow_from_concepts(snap: dict) -> list[dict]:
    """题材线不可用时的兜底：用热概念桶 + 每票的资金额拼出"伪题材线"。"""
    hot = snap.get("hot_concepts") or []
    by_code = {str(x.get("code") or ""): x
               for x in (snap.get("active_amount_leaders")
                         or snap.get("leaders") or [])}
    # 快照里没有逐票主力净额时，用「成交额 × 方向」做代理并明确标注
    out: list[dict] = []
    for h in hot[:8]:
        codes = [str(c) for c in (h.get("codes") or [])]
        members: list[dict] = []
        for c in codes[:20]:
            row = by_code.get(c)
            net = float((row or {}).get("main_net_yi") or 0.0)
            members.append({
                "code": c,
                "name": str((row or {}).get("name") or c),
                "role": "成员",
                "chg": round(float((row or {}).get("chg") or 0.0), 2),
                "main_net_yi": round(net, 3),
                "amount_yi": round(float((row or {}).get("amount_yi") or 0.0), 2),
            })
        members.sort(key=lambda m: m["main_net_yi"], reverse=True)
        net = sum(m["main_net_yi"] for m in members)
        inflow = sum(m["main_net_yi"] for m in members if m["main_net_yi"] > 0)
        outflow = sum(m["main_net_yi"] for m in members if m["main_net_yi"] < 0)
        pos = sorted((m["main_net_yi"] for m in members if m["main_net_yi"] > 0), reverse=True)
        out.append({
            "line_id": f"hot:{h.get('name')}",
            "name": h.get("name"),
            "chg": None,
            "limit_up_n": int(h.get("limit_ups") or 0),
            "amount_yi": round(float(h.get("amount_yi") or 0.0), 1),
            "cohesion": None,
            "main_net_yi": round(net, 3),
            "inflow_yi": round(inflow, 3),
            "outflow_yi": round(outflow, 3),
            "leader_net_yi": round(members[0]["main_net_yi"], 3) if members else 0.0,
            "top3_share": round(sum(pos[:3]) / inflow, 3) if inflow > 0 else 0.0,
            "members": members,
            "fallback": "concept",
        })
    return out




def _flow_from_concept_quotes(snap: dict, limit: int = 8) -> list[dict]:
    """兜底 3：按概念代码取成分报价，聚合主力净额。

    盘前 `leaders` 为空（还没有成交），热概念桶里也就没有成员；但概念列表本身还在，
    成分报价接口可以逐概念取一次（服务层有缓存），代价可控。
    """
    concepts = snap.get("concepts") or []
    if not concepts:
        return []
    svc = get_service()
    out: list[dict] = []
    for c in concepts[:limit]:
        code = str(c.get("code") or "")
        if not code:
            continue
        try:
            rows = svc.board_members(code, count=40) or []
        except Exception as exc:  # noqa: BLE001 - 单个概念取数失败不影响整体
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.api:2813', exc, kind="degraded")
            continue
        members: list[dict] = []
        for r in rows:
            net = float(r.get("main_net_yi") or 0.0)
            chg = r.get("chg")
            members.append({
                "code": str(r.get("code") or ""),
                "name": str(r.get("name") or ""),
                "role": "成员",
                "chg": round(float(chg), 2) if chg is not None else None,
                "main_net_yi": round(net, 3),
                "amount_yi": round(float(r.get("amount_yi") or 0.0), 2),
            })
        if not members:
            continue
        members.sort(key=lambda m: m["main_net_yi"], reverse=True)
        net = sum(m["main_net_yi"] for m in members)
        inflow = sum(m["main_net_yi"] for m in members if m["main_net_yi"] > 0)
        outflow = sum(m["main_net_yi"] for m in members if m["main_net_yi"] < 0)
        pos = sorted((m["main_net_yi"] for m in members if m["main_net_yi"] > 0), reverse=True)
        out.append({
            "line_id": f"cq:{code}",
            "name": c.get("name"),
            "chg": round(float(c.get("chg") or 0.0), 2),
            "limit_up_n": 0,
            "amount_yi": round(sum(m["amount_yi"] for m in members), 1),
            "cohesion": None,
            "main_net_yi": round(net, 3),
            "inflow_yi": round(inflow, 3),
            "outflow_yi": round(outflow, 3),
            "leader_net_yi": round(members[0]["main_net_yi"], 3),
            "top3_share": round(sum(pos[:3]) / inflow, 3) if inflow > 0 else 0.0,
            "members": members[:20],
            "fallback": "concept-quote",
        })
    return out


def build_theme_flow(snap: dict) -> dict:
    tl = snap.get("theme_lines") or {}
    lines = tl.get("lines") or []
    if not tl.get("available") or not lines:
        fb = _flow_from_concepts(snap) or _flow_from_concept_quotes(snap)
        if fb:
            fb.sort(key=lambda x: x["main_net_yi"], reverse=True)
            return {
                "available": True,
                "basis": "concept",
                "lines": fb,
                "total_net_yi": round(sum(x["main_net_yi"] for x in fb), 2),
                "note": ("题材线未切出来，暂按概念成分聚合。"
                         + ("开盘前尚无成交，主力净额全为 0 —— 09:25 竞价后才有数"
                            if abs(sum(x["main_net_yi"] for x in fb)) < 1e-9 else "")),
            }
        return {"available": False, "basis": "none", "lines": [], "total_net_yi": 0.0,
                "note": tl.get("reason") or "题材线与热概念都不可用（开盘前快照为空）"}

    out: list[dict] = []
    for ln in lines:
        members = [_flow_member(r) for r in (ln.get("roles") or [])]
        members.sort(key=lambda m: m["main_net_yi"], reverse=True)
        net = sum(m["main_net_yi"] for m in members)
        inflow = sum(m["main_net_yi"] for m in members if m["main_net_yi"] > 0)
        outflow = sum(m["main_net_yi"] for m in members if m["main_net_yi"] < 0)
        pos = sorted((m["main_net_yi"] for m in members if m["main_net_yi"] > 0), reverse=True)
        top3 = sum(pos[:3])
        leader = next((m for m in members if m["role"] == "龙头"), members[0] if members else None)
        out.append({
            "line_id": ln.get("line_id"),
            "name": ln.get("name"),
            "chg": round(float(ln.get("chg") or 0.0), 2),
            "limit_up_n": int(ln.get("limit_up_n") or 0),
            "amount_yi": round(float(ln.get("amount_yi") or 0.0), 1),
            "cohesion": round(float(ln.get("cohesion") or 0.0), 2),
            "main_net_yi": round(net, 3),
            "inflow_yi": round(inflow, 3),
            "outflow_yi": round(outflow, 3),
            "leader_net_yi": round(float(leader["main_net_yi"]), 3) if leader else 0.0,
            "top3_share": round(top3 / inflow, 3) if inflow > 0 else 0.0,
            "members": members,
        })

    out.sort(key=lambda x: x["main_net_yi"], reverse=True)
    total = sum(x["main_net_yi"] for x in out)
    return {
        "available": True,
        "basis": "theme",
        "lines": out,
        "total_net_yi": round(total, 2),
        "note": "口径：题材线内成员的主力净额合计（opentdx 主力口径），不是全市场资金流",
    }


@router.get("/flow/themes")
def flow_themes() -> dict:
    """按题材线聚合的主力资金净流入（资金流模式的数据源）。"""
    snap = get_service().market_snapshot()
    payload = build_theme_flow(snap)
    payload["as_of"] = snap.get("as_of")
    payload["generated_at"] = datetime.now().isoformat(timespec="seconds")
    return payload


# ───────────────────────── 全市场搜索 ─────────────────────────
@lru_cache(maxsize=1)
def _canonical_names() -> dict[str, str]:
    """全称映射（600519 → 贵州茅台）。只读、容错；冻结包把该文件随包带上。"""
    try:
        from kagent.paths import bundle_dir, data_root

        candidates = (
            data_root() / "history" / "names.json",
            bundle_dir() / "data" / "history" / "names.json",
        )
        for p in candidates:
            if p.is_file():
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return {str(k): str(v) for k, v in raw.items() if v}
    except Exception as exc:    # noqa: BLE001 - 简称别名只是搜索增强，坏了不能影响搜索
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.api:3607', exc, kind="degraded")
        pass
    return {}


@router.get("/search")
def search_symbols(q: str = Query(default="", max_length=24),
                   limit: int = Query(default=20, ge=1, le=60)) -> dict:
    """按代码或名称搜索全 A（数据来自当日快照，不额外取数）。

    排序按相关性：代码全等 > 代码前缀 > 名称前缀 > 名称包含 > 代码包含。
    同一档内按成交额降序，让"今天活跃的那只"排在前面。
    """
    kw = (q or "").strip()
    if not kw:
        return {"q": "", "items": [], "total": 0}

    snap = get_service().market_snapshot()
    rows = snap.get("_rows") or []
    # ETF 是单独的行情列表，不能并进全 A 的 _rows（会污染宽度 / 涨停统计）。
    # ETF 取数失败只降级为「本次只搜 A 股」，不影响原来的搜索。
    etfs: list[dict] = []
    try:
        etfs = get_service().etf_rows() or []
    except Exception as exc:  # noqa: BLE001 - 增强项失败不影响 A 股搜索
        from kagent.runtime import faults as _faults
        _faults.record("live.search.etf", exc, kind="degraded")
    if not rows and not etfs:
        return {"q": kw, "items": [], "total": 0, "note": "快照尚未就绪"}

    low = kw.lower()

    def name_aliases(name: str) -> list[str]:
        """行情简称的匹配别名。

        除权除息日交易所会把简称改成 ``XD贵州茅`` / ``XR…`` / ``DR…``。
        这个前缀不仅改变开头，还占用了行情源的简称长度，导致「贵州茅台」
        这种官方全名搜不到（2026-12-19 实测 q=贵州茅台 → 0）。匹配时
        去掉前缀，并容忍简称被截短 1–2 个字。
        """
        s = name.strip().lower()
        out = [s]
        for prefix in ("xd", "xr", "dr"):
            if s.startswith(prefix) and len(s) > len(prefix):
                out.append(s[len(prefix):])
        return out

    def name_rank(code: str, name: str, low_kw: str) -> int | None:
        aliases = name_aliases(name)
        # 行情快照的简称会被除权前缀截短（XD贵州茅）；历史名称表是全称 贵州茅台。
        # 有全称时一起匹配，用户搜全名 / 搜“茅台”都能命中。
        canonical = _canonical_names().get(code)
        if canonical and canonical.lower() != name.lower():
            aliases.extend(name_aliases(canonical))
        if any(a.startswith(low_kw) for a in aliases):
            return 2
        if any(low_kw in a for a in aliases):
            return 3
        # 除权前缀挤掉简称末尾的字：贵州茅台 → XD贵州茅（去掉 XD 后是 贵州茅）
        if any(len(a) >= 3 and low_kw.startswith(a) and len(low_kw) - len(a) <= 2 for a in aliases):
            return 3
        return None

    scored: list[tuple[int, float, dict]] = []
    seen: set[str] = set()
    for r in [*rows, *etfs]:
        code = str(r.get("code") or "")
        name = str(r.get("name") or "")
        if not code or code in seen:
            continue
        seen.add(code)
        if code == kw:
            rank = 0
        elif code.startswith(kw):
            rank = 1
        else:
            # 名称匹配（对含 XD/XR/DR 前缀的简称做归一）
            nr = name_rank(code, name, low)
            if nr is not None:
                rank = nr
            elif kw in code:
                rank = 4
            else:
                continue
        scored.append((rank, float(r.get("amount") or 0), {
            "code": code,
            "name": name,
            "chg": r.get("chg"),
            "close": r.get("close"),
            "amount_yi": r.get("amount_yi"),
            "is_limit_up": bool(r.get("is_limit_up")),
            "sector": r.get("sector") or "",
            "kind": r.get("kind") or "stock",
        }))

    scored.sort(key=lambda x: (x[0], -x[1]))
    items = [x[2] for x in scored[:limit]]
    return {"q": kw, "items": items, "total": len(scored)}
