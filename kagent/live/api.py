"""UI v2 API：真实行情 + 挂起判断 + 证据链 + 讨论流。

对外只读为主，唯一写接口是人工对判断/告警的二次确认（留痕，不下单）。
所有响应带 ``meta.source / quality / collected_at``，前端据此显示数据质量角标。
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from datetime import datetime
from types import SimpleNamespace

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from kagent.data.limit_rules import chase_open_max, t_dev_pct
from kagent.llm import settings_store
from kagent.live import fills_store, holdings_store, pool_store
from kagent.live.deviation import analyze as analyze_fills
from kagent.live.fast import FastTicker
from kagent.live.fills import parse_fills
from kagent.live.monitor import AlertHub, alert_to_message, evaluate
from kagent.live.verify import VerificationEngine
from kagent.live.action import build_action
from kagent.live.auction import auction_verdict, intraday_t, summarize_auction, summarize_board_open
from kagent.config import settings
from kagent.live.analyst import PROFILES, PhaseAnalyst, analysis_to_message
from kagent.live.discussion import build_discussion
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
    is_lunch_break,
    market_open_now,
    next_trading_day,
    session_phase,
)

router = APIRouter(prefix="/api/v2", tags=["ui-v2"])

_service: LiveMarketService | None = None
_service_lock = threading.Lock()
_cache: dict[str, tuple[float, dict]] = {}
_decisions: list[dict] = []
_decisions_lock = threading.Lock()
# 叙述缓存：key -> (fields, meta)。
# key = f"{as_of}#{指纹}"，指纹来自**关键行情数值**（见 _narrative_key）。
# 旧实现只用 as_of（交易日）做 key，导致「一天只算一次」：盘中 09:45 生成的
# 叙述会一直沿用到 14:00，即使涨停从 43 家变到 200 家——这是「盘中缺少逻辑性」
# 的直接原因（问题 2 的第二层）。
# 现在行情关键数值一变就重新生成，但同一数值组合只算一次（成本可控）。
_narrative: dict[str, tuple[dict, dict]] = {}
_narrative_fail: dict[str, tuple[float, dict, int]] = {}
_enriching: set[str] = set()
BOOTSTRAP_TTL = 45          # 盘后/默认
BOOTSTRAP_TTL_TRADING = 30  # 交易时段（与快照脉冲对齐）

# 实时告警环（SSE 推送 + 后台轮询，交易时段才跑）
_alerts = AlertHub()

# 盘中实时验证引擎（问题1）：按脉冲对判断卡的证伪/确认点求值，写徽章
_verifier = VerificationEngine()

# 1s 逐笔层 + 分阶段分析器（阶段分析按 profile 限频，LLM 不可用则模板）
_fast: FastTicker | None = None
_analyst: PhaseAnalyst | None = None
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


def _narrative_backoff(attempts: int) -> float:
    """失败冷却：300s 起指数退避，封顶 1800s。"""
    return min(NARRATIVE_RETRY_S * (2 ** max(attempts - 1, 0)), NARRATIVE_RETRY_MAX_S)


def get_service() -> LiveMarketService:
    global _service
    with _service_lock:
        if _service is None:
            _service = LiveMarketService()
        return _service


def warm() -> None:
    """后台预热（应用启动时调用，避免首个请求等 2–3 秒）。"""
    try:
        get_service().warm()
    except Exception:  # noqa: BLE001
        pass


def _timeline(snap: dict) -> list[dict]:
    nxt = next_trading_day()
    phase, _ = session_phase()
    nodes = [
        {"id": "review", "time": "15:00", "label": "收盘复盘", "phase": "AFTER_HOURS_REVIEW"},
        {"id": "plan", "time": "16:30", "label": "三档预案", "phase": "PLAN_READY"},
        {"id": "premarket", "time": "08:30", "label": "盘前归因", "phase": "PREMARKET"},
        {"id": "auction", "time": "09:15", "label": "竞价验证", "phase": "AUCTION"},
        {"id": "open30", "time": "09:30", "label": "开盘 30 分钟", "phase": "OPEN_VERIFY"},
        {"id": "intraday", "time": "10:00", "label": "盘中监控", "phase": "INTRADAY_MONITOR"},
        {"id": "t_window", "time": "14:00", "label": "做 T 窗口", "phase": "T_WINDOW"},
        {"id": "close", "time": "15:00", "label": "收盘日志", "phase": "CLOSE_JOURNAL"},
    ]
    order = ["AFTER_HOURS_REVIEW", "PLAN_READY", "PREMARKET", "AUCTION", "OPEN_VERIFY",
             "INTRADAY_MONITOR", "T_WINDOW", "CLOSE_JOURNAL"]
    if phase in order:
        cur = order.index(phase)
    else:
        cur = len(order) - 1  # IDLE：视为当日闭环完成
    for i, n in enumerate(nodes):
        n["state"] = "done" if i <= cur else ("next" if i == cur + 1 else "todo")
        n["date"] = snap.get("as_of") if i <= cur else nxt
    return nodes


def _bootstrap(snap: dict, cards: list[dict] | None = None) -> dict:
    cards = cards or build_judgements(snap)
    # 问题1（D7-27）：盘中实时验证——按当前快照求值，把徽章与逐条结果写回卡片。
    # 纯规则、不调 LLM、不阻塞；验证不通过也绝不抛异常影响首屏。
    try:
        _verifier.run(snap, cards)
        cards = _verifier.apply(cards)
        cards = _attach_corrections(cards, snap)
    except Exception:  # noqa: BLE001 - 验证层失败绝不影响判断卡
        pass
    # 问题3（D7-29）：历史记忆落盘 + 生成「历史镜」（供分析与 LLM 参考）
    mirror: dict = {}
    try:
        from kagent.live import memory_mirror
        memory_mirror.record(cards, snap.get("as_of", ""))
        mirror = memory_mirror.build_mirror()
    except Exception:  # noqa: BLE001 - 记忆层失败绝不影响判断卡
        mirror = {"accuracy": {}, "recent": [], "notes": [], "calibrated": False, "samples": 0}
    phase, phase_note = session_phase()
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
    return {
        "meta": {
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
        "phase": {"name": phase, "note": phase_note, "next_check": f"{next_trading_day()} 09:15"},
        "market": {
            "date": snap["as_of"],
            "structure": snap["structure"],
            "tone": ("ATTACK" if snap["structure"]["type"] in ("情绪高潮", "普涨", "抱团") else
                     "DEFEND" if snap["structure"]["type"] in
                     ("撤退", "高潮退潮", "高位杀跌") else "OBSERVE"),
            "indexes": snap["indexes"],
            "breadth": snap["breadth"],
            "liquidity": snap["liquidity"],
            "size_bias": snap["size_bias"],
            "concepts": snap["concepts"],
            "industries": snap["industries"],
            "hot_concepts": snap["hot_concepts"],
            "leaders": snap["leaders"],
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
        "discussion": build_discussion(snap, cards),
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
    2. 置信度直接取 ``1 − 原置信度``（同轴互补，与 A5 的定义一致）；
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
    return {
        "title": cp.get("title") or f"修正：{card.get('title')}",
        "claim": (
            f"结论修正：原判断「{card.get('title')}」被盘中数据证伪——{evidence}。"
            f"当前涨停 {b.get('limit_up', 0)} 家、跌停 {b.get('limit_down', 0)} 家、"
            f"量能 {float(liq.get('ratio') or 0):.2f}x，"
            f"按最新事实改判为「{cp.get('title') or '方向待定'}」。"
        ),
        "stance": cp.get("stance") or "OBSERVE",
        "confidence": round(1.0 - float(card.get("confidence") or 0.5), 3),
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


@router.get("/bootstrap")
def bootstrap(force: bool = False) -> dict:
    now = time.time()
    ttl = BOOTSTRAP_TTL_TRADING if session_phase()[0] in TRADING_PHASES else BOOTSTRAP_TTL
    if not force:
        hit = _cache.get("bootstrap")
        if hit and now - hit[0] < ttl:
            return hit[1]
    snap = get_service().market_snapshot(force=force)
    payload = _bootstrap(snap)
    _cache["bootstrap"] = (now, payload)
    _schedule_enrich(snap, payload["judgements"])
    return payload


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
def stock(code: str) -> dict:
    try:
        return get_service().stock(code)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503,
                            detail=f"行情不可用（{type(exc).__name__}）：稍后重试") from exc


class DecisionBody(BaseModel):
    target: str = Field(..., description="判断卡 id / 告警 id / 代码")
    action: str = Field(..., description="accept | doubt | ignore | confirm")
    reason: str = Field(default="", max_length=500)
    code: str = Field(default="")


class LlmConfigBody(BaseModel):
    """UI「模型接入」提交体。api_key 留空 = 保持原值。"""

    provider: str = Field("offline", description="openai | gateway | offline | auto")
    base_url: str = ""
    api_key: str = ""
    clear_api_key: bool = False
    model: str = ""
    gateway_url: str = ""
    gateway_token: str = ""
    temperature: float | None = None
    timeout_s: float | None = None
    max_tokens: int | None = None


def _reset_llm_runtime() -> None:
    """热切换：重建 narrator + PhaseAnalyst provider + 清空叙述缓存与 bootstrap 缓存。"""
    from kagent.live.narrator import reset_narrator

    reset_narrator()
    _narrative.clear()
    _narrative_fail.clear()
    _cache.pop("bootstrap", None)
    # Fix #4: LLM 配置变更后重建 PhaseAnalyst 的 provider，否则仍走模板
    global _analyst
    if _analyst is not None:
        try:
            _analyst.reload_provider()
        except Exception:  # noqa: BLE001
            pass


@router.get("/llm/config")
def llm_get_config() -> dict:
    """当前 LLM 配置（key 已掩码）+ 前端预设。"""
    return {
        "config": settings_store.public_config(),
        "narrator": get_narrator().describe(),
        "presets": settings_store.PRESETS,
    }


@router.put("/llm/config")
def llm_set_config(body: LlmConfigBody) -> dict:
    payload = body.model_dump()
    try:
        merged = settings_store.apply_payload(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _reset_llm_runtime()
    return {
        "ok": True,
        "config": settings_store.public_config(),
        "narrator": get_narrator().describe(),
        "effective": {k: merged[k] for k in ("llm_provider", "llm_base_url", "llm_model")},
    }


class LlmModelsBody(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None


@router.post("/llm/models")
def llm_models(body: LlmModelsBody) -> dict:
    """按当前（或表单里未保存的）配置拉取可用模型列表（OpenAI 兼容 GET /models）。"""
    from kagent.llm.providers import ProviderError, build_provider

    payload = {
        "provider": body.provider or "",
        "base_url": body.base_url or "",
        "api_key": body.api_key or "",
        "model": body.model or "",
    }
    try:
        merged = settings_store.merge_payload(payload, require_model=False)
    except ValueError as exc:
        return {"ok": False, "models": [], "error": str(exc)}

    provider = build_provider(SimpleNamespace(**merged))
    if provider.name == "offline":
        return {"ok": False, "models": [], "error": "当前是 offline，未配置模型", "provider": "offline"}
    t0 = time.time()
    try:
        models = provider.list_models()
    except ProviderError as exc:
        return {"ok": False, "models": [], "provider": provider.name,
                "error": str(exc), "latency_ms": int((time.time() - t0) * 1000)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "models": [], "provider": provider.name,
                "error": f"{type(exc).__name__}: {exc}",
                "latency_ms": int((time.time() - t0) * 1000)}
    return {
        "ok": True,
        "provider": provider.name,
        "models": models,
        "count": len(models),
        "latency_ms": int((time.time() - t0) * 1000),
        "endpoint": getattr(provider, "_models_endpoint", lambda: "")(),
    }


@router.post("/llm/test")
def llm_test(body: LlmConfigBody) -> dict:
    """用当前表单（未保存）试连通：发一条 16 token 的极短请求。"""
    from kagent.llm.providers import ProviderError, build_provider

    try:
        merged = settings_store.merge_payload(body.model_dump())
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    provider = build_provider(SimpleNamespace(**merged))
    if provider.name == "offline":
        return {"ok": False, "error": "当前是 offline，未配置模型"}
    try:
        res = provider.complete(
            [{"role": "user", "content": "只回复两个字：可用"}],
            temperature=0.0, max_tokens=16, json_mode=False,
        )
    except ProviderError as exc:
        return {"ok": False, "provider": provider.name, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "provider": provider.name, "error": f"{type(exc).__name__}: {exc}"}
    return {
        "ok": True,
        "provider": res.provider,
        "model": res.model,
        "latency_ms": res.latency_ms,
        "sample": (res.text or "")[:120],
    }


@router.post("/llm/reset")
def llm_reset() -> dict:
    """恢复环境变量默认（删除运行时覆盖文件）。"""
    settings_store.reset_to_env()
    _reset_llm_runtime()
    return {"ok": True, "config": settings_store.public_config(),
            "narrator": get_narrator().describe()}


@router.post("/llm/regenerate")
def llm_regenerate() -> dict:
    """立即用新配置重算今天的叙述（后台跑，不阻塞）。"""
    # Fix #4: regenerate 时也重建 analyst provider（可能由 saveLlm 触发但未经 _reset_llm_runtime）
    global _analyst
    if _analyst is not None:
        try:
            _analyst.reload_provider()
        except Exception:  # noqa: BLE001
            pass
    snap = get_service().market_snapshot()
    _narrative.clear()
    _narrative_fail.clear()
    _cache.pop("bootstrap", None)
    payload = _bootstrap(snap)
    # 用户显式要求 → 绕过午休降频（force=True）
    _schedule_enrich(snap, payload["judgements"], force=True)
    return {"ok": True, "scheduled": get_narrator().enabled()}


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
    return {"ok": True, "record": rec, "note": "人工复核已留痕；不产生任何交易指令"}


@router.get("/decisions")
def decisions() -> dict:
    with _decisions_lock:
        return {"n": len(_decisions), "items": list(_decisions[-50:])}


class HoldingBody(BaseModel):
    code: str = Field(..., description="6 位代码")
    name: str = ""
    cost: float = Field(..., gt=0)
    shares: int = Field(..., gt=0)
    note: str = ""
    bought_at: str = Field("", description="建仓日期 YYYY-MM-DD（T+1 门控用；留空=未记录）")


@router.get("/holdings")
def holdings_get() -> dict:
    return {"items": holdings_store.list_holdings(), "path": str(holdings_store.PATH)}


@router.post("/holdings")
def holdings_add(body: HoldingBody) -> dict:
    try:
        items = holdings_store.upsert_holding(body.code, body.name, body.cost, body.shares,
                                              body.note, body.bought_at)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _cache.pop("action", None)
    _cache.pop("bootstrap", None)
    return {"ok": True, "items": items}


@router.delete("/holdings/{code}")
def holdings_del(code: str) -> dict:
    items = holdings_store.remove_holding(code)
    _cache.pop("action", None)
    _cache.pop("bootstrap", None)
    return {"ok": True, "items": items}


@router.get("/action")
def action() -> dict:
    """今日行动台：时段清单 + 标的级计划 + 持仓卖出侧。交易时段 30s 缓存。"""
    now = time.time()
    ttl = 30 if session_phase()[0] in TRADING_PHASES else 300
    hit = _cache.get("action")
    if hit and now - hit[0] < ttl:
        return hit[1]
    data = bootstrap()
    snap = get_service().market_snapshot()
    # fills 传全量历史（不按日过滤）：当日执行状态由 build_action 内部按 as_of 筛，
    # 而 T+1 建仓状态推断（t1.position_state）需要看到历史买入回单
    payload = build_action(snap, data["judgements"], get_service().stock,
                           holdings_store.list_holdings(),
                           fills_store.list_fills())
    _cache["action"] = (now, payload)
    return payload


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
        except Exception:  # noqa: BLE001
            continue
        boards.append({"name": h["name"], "code": code,
                       "stats": summarize_board_open(members)})

    leaders = []
    prev_auc = pool_store.prev_auction(snap.get("as_of") or "")
    to_save = []
    for l in (snap.get("leaders") or [])[:3]:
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
        })
        if summ.get("matched_last"):
            to_save.append({"code": l["code"], "name": l["name"], "pre_close": pre,
                            "matched": summ["matched_last"], "price": summ.get("last_price", 0)})
    try:
        if to_save and snap.get("as_of"):
            pool_store.save_auction(snap["as_of"], to_save)
    except Exception:  # noqa: BLE001
        pass

    t_list = []
    for h in holdings_store.list_holdings():
        try:
            st = svc.stock(h["code"])
        except Exception:  # noqa: BLE001
            continue
        # 做 T 提示阈值随板块放宽（告警阈值的 0.6 倍：主板 3%、创业 4.2%）
        hint_th = round(t_dev_pct(str(h["code"]), str(h.get("name") or "")) * 0.6, 1)
        t_list.append({"code": h["code"], "name": h.get("name") or st.get("name"),
                       "dev_th": hint_th,
                       "t": intraday_t(st.get("intraday") or [], st["quote"]["pre_close"],
                                       dev_th=hint_th)})

    lead = leaders[0] if leaders else {"name": "龙头", "auction": {"open_pct": 0.0},
                                       "chase_max": 5.0}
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
        "leaders": leaders,
        "premium": snap.get("limit_up_premium"),
        "holdings_t": t_list,
        "gaps": [
            "昨日涨停溢价需要昨日涨停池 + 今日开盘价，当前未落库历史池",
            "竞价明细来自 opentdx stock_auction（部分标的无快照时显示 pending）",
        ],
    }
    _cache["auction_panel"] = (now, payload)
    return payload


def start_monitor() -> None:
    """启动后台脉冲 + 1s 逐笔层 + 分阶段分析器。"""
    global _fast, _analyst
    try:
        if _fast is None:
            _fast = FastTicker(get_service(),
                               interval_s=settings.fast_tick_interval_s,
                               slow_interval_s=settings.fast_tick_slow_s)
        _fast.start()
    except Exception:  # noqa: BLE001
        pass
    try:
        if _analyst is None:
            _analyst = PhaseAnalyst()
    except Exception:  # noqa: BLE001
        _analyst = None
    try:
        _alerts.start(_run_monitor, interval_fn=poll_interval)
    except Exception:  # noqa: BLE001 - 告警线程失败不影响主服务
        pass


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
    if _analyst is None or not _analyst.due(phase):
        return None
    extra: dict = {}
    if phase == "AUCTION":
        try:
            panel = auction_panel()
            if panel.get("boards"):
                b = panel["boards"][0]
                extra["board_ratio"] = b["stats"]["ratio"]
                extra["board_name"] = b["name"]
            if panel.get("leaders"):
                extra["leader_open"] = panel["leaders"][0]["auction"]["open_pct"]
        except Exception:  # noqa: BLE001
            pass
    tick = _fast.latest() if _fast is not None else None
    result = _analyst.analyze(phase, snap, tick, extra)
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


def _run_monitor() -> list[dict]:
    """执行一次脉冲（供后台线程 / 手动 check 调用）。

    一次脉冲 = 刷新行情缓存 → 预热行动台/竞价面板（按时段）→ 纯规则告警评估
    （含计划标的的 T+1 门控）→ 更新 ``_pulse_state`` 让 SSE 通知前端。
    **不调用 LLM**（叙述由 _schedule_enrich 按交易日单独管理）。
    """
    t0 = time.time()
    phase = session_phase()[0]
    data = bootstrap()
    snap = get_service().market_snapshot()

    plans: list[dict] = []
    try:
        plans = action().get("plans") or []
        if phase == "AUCTION":
            auction_panel()  # 竞价时段预热竞价面板（15s 缓存）
    except Exception:  # noqa: BLE001 - 预热失败不影响告警评估
        plans = []

    as_of = snap.get("as_of") or datetime.now().strftime("%Y-%m-%d")
    alerts = evaluate(snap, data["judgements"], holdings_store.list_holdings(),
                      get_service().stock, plans=plans,
                      fills=fills_store.list_fills(), as_of=as_of,
                      prev_limit_up_n=_prev_limit_up_n(as_of))
    _record_messages(alerts)
    _maybe_analyze(phase, snap)

    with _pulse_lock:
        _pulse_state["seq"] += 1
        _pulse_state["phase"] = phase
        _pulse_state["collected_at"] = snap.get("collected_at", "")
        _pulse_state["alerts_seq"] = _alerts.latest_seq()
        _pulse_state["last_run"] = datetime.now().isoformat(timespec="seconds")
        _pulse_state["duration_ms"] = int((time.time() - t0) * 1000)
    return alerts


@router.get("/pulse")
def pulse_state() -> dict:
    """数据脉冲状态：当前节奏 / 最近一次刷新时间与耗时（前端「自动更新」角标用）。"""
    with _pulse_lock:
        st = dict(_pulse_state)
    phase = session_phase()[0]
    return {**st, "current_phase": phase, "interval_s": poll_interval(phase),
            # 真实连续竞价（午休 false，且此时脉冲已降频到 LUNCH_POLL_S 并停调 LLM）
            "trading": market_open_now(),
            "lunch_break": is_lunch_break(),
            "llm_allowed": llm_allowed()}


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


@router.get("/stream")
async def stream(since: int = 0) -> StreamingResponse:
    """SSE：实时告警流 + 数据脉冲通知（15s 心跳）。

    ``type=alert`` 新告警；``type=pulse`` 后台完成了一次数据刷新（前端收到后
    再拉对应 REST 缓存，替代各自的定时轮询，D7-15）；``type=ping`` 心跳。
    """
    import asyncio
    import json

    async def gen():
        seq = since or _alerts.latest_seq()
        last_pulse = _pulse_state["seq"]
        last_analysis = 0
        yield "retry: 3000\n\n"
        last_ping = 0.0
        while True:
            fresh = _alerts.since(seq)
            if fresh:
                seq = fresh[-1]["seq"]
                for a in fresh:
                    yield f"data: {json.dumps({'type': 'alert', 'alert': a}, ensure_ascii=False)}\n\n"
                    yield (f"data: {json.dumps({'type': 'message', 'message': alert_to_message(a)}, ensure_ascii=False)}\n\n")
                last_ping = time.time()
            with _analysis_lock:
                a_seq = _analysis_state["seq"]
                a_latest = _analysis_state["latest"]
            if a_seq != last_analysis and a_latest:
                last_analysis = a_seq
                yield f"data: {json.dumps({'type': 'analysis', 'analysis': a_latest}, ensure_ascii=False)}\n\n"
                yield (f"data: {json.dumps({'type': 'message', 'message': analysis_to_message(a_latest)}, ensure_ascii=False)}\n\n")
            if _pulse_state["seq"] != last_pulse:
                last_pulse = _pulse_state["seq"]
                with _pulse_lock:
                    payload = {"type": "pulse", **{k: _pulse_state[k] for k in
                               ("seq", "phase", "collected_at", "alerts_seq", "duration_ms")}}
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                last_ping = time.time()
            elif not fresh and time.time() - last_ping >= 15:
                yield f"data: {json.dumps({'type': 'ping', 'seq': seq})}\n\n"
                last_ping = time.time()
            await asyncio.sleep(2)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class FillsBody(BaseModel):
    csv: str = Field(..., description="券商成交回单 CSV 文本")
    save: bool = True


def _fills_analysis(rows: list[dict]) -> dict:
    payload = action()
    return analyze_fills(rows, payload.get("plans", []), payload.get("holdings", []))


@router.post("/fills/preview")
def fills_preview(body: FillsBody) -> dict:
    """只解析 + 算偏差，不落库。"""
    parsed = parse_fills(body.csv)
    return {"ok": parsed["ok"], "parsed": parsed,
            "analysis": _fills_analysis(parsed["rows"]) if parsed["ok"] else None}


@router.post("/fills")
def fills_save(body: FillsBody) -> dict:
    """解析 + 去重落库 + 算偏差。"""
    parsed = parse_fills(body.csv)
    if not parsed["ok"]:
        return {"ok": False, "parsed": parsed, "analysis": None, "added": 0}
    items, added = fills_store.add_fills(parsed["rows"])
    _cache.pop("action", None)
    return {"ok": True, "parsed": parsed, "added": added, "total": len(items),
            "analysis": _fills_analysis(items)}


@router.get("/fills")
def fills_list(date: str | None = None) -> dict:
    items = fills_store.list_fills(date)
    return {"items": items, "analysis": _fills_analysis(items) if items else None}


@router.delete("/fills")
def fills_clear() -> dict:
    fills_store.clear()
    _cache.pop("action", None)
    return {"ok": True}


def _market_block(snap: dict) -> dict:
    """与 bootstrap.market 同构的行情块（从最新快照现算，不吃 bootstrap 30s 缓存）。"""
    phase, phase_note = session_phase()
    return {
        "meta": {
            "source": snap["source"],
            "quality": "ok" if snap.get("quality") == "ok" else "degraded",
            "collected_at": snap["collected_at"],
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "trade_date": snap["as_of"],
            "next_trading_day": next_trading_day(),
        },
        "phase": {"name": phase, "note": phase_note,
                  "next_check": f"{next_trading_day()} 09:15"},
        "market": {
            "date": snap["as_of"],
            "structure": snap["structure"],
            "tone": ("ATTACK" if snap["structure"]["type"] in ("情绪高潮", "普涨", "抱团") else
                     "DEFEND" if snap["structure"]["type"] in
                     ("撤退", "高潮退潮", "高位杀跌") else "OBSERVE"),
            "indexes": snap["indexes"],
            "breadth": snap["breadth"],
            "liquidity": snap["liquidity"],
            "size_bias": snap["size_bias"],
            "concepts": snap["concepts"],
            "industries": snap["industries"],
            "hot_concepts": snap["hot_concepts"],
            "leaders": snap["leaders"],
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


@router.get("/market")
def market_slice() -> dict:
    """轻量行情切片（前端脉冲刷新用）：指数/宽度/量能/板块/观察池 + 脉冲状态。"""
    phase = session_phase()[0]
    ttl = 8 if phase in TRADING_PHASES else 60
    now = time.time()
    hit = _cache.get("market_slice")
    if hit and now - hit[0] < ttl:
        return hit[1]
    snap = get_service().market_snapshot()
    payload = _market_block(snap)
    _cache["market_slice"] = (now, payload)
    return payload


@router.get("/messages")
def messages(since: int = 0) -> dict:
    """讨论流实时消息（与 SSE type=message 同构，供重连补齐）。"""
    with _msg_lock:
        items = list(_messages)
    return {"items": items, "n": len(items)}


@router.get("/tick")
def tick() -> dict:
    """1 秒逐笔层：指数/龙头/持仓报价（竞价窗口含 9:15 序列）。"""
    if _fast is None:
        raise HTTPException(status_code=503, detail="逐笔层未启动")
    return _fast.latest()


@router.get("/analysis")
def analysis_state() -> dict:
    """分阶段分析：最新一条 + 各阶段历史 + 频率配置（前端展示/排查用）。"""
    with _analysis_lock:
        st = {"seq": _analysis_state["seq"], "latest": _analysis_state["latest"]}
    profiles = {
        phase: {k: prof[k] for k in ("agent", "role", "min_interval", "focus")}
        for phase, prof in PROFILES.items()
    }
    return {**st, "history": _analyst.history() if _analyst else {}, "profiles": profiles,
            "enabled": _analyst.enabled() if _analyst else False}


@router.post("/analysis/run")
def analysis_run(phase: str | None = None) -> dict:
    """手动触发一次阶段分析（忽略限频，用于验证/演示）。"""
    snap = get_service().market_snapshot()
    p = phase or session_phase()[0]
    if _analyst is None:
        raise HTTPException(status_code=503, detail="分析器未启动")
    extra: dict = {}
    if p == "AUCTION":
        try:
            panel = auction_panel()
            if panel.get("boards"):
                b = panel["boards"][0]
                extra = {"board_ratio": b["stats"]["ratio"], "board_name": b["name"],
                         "leader_open": panel["leaders"][0]["auction"]["open_pct"] if panel.get("leaders") else None}
        except Exception:  # noqa: BLE001
            pass
    result = _analyst.analyze(p, snap, _fast.latest() if _fast else None, extra)
    msg = analysis_to_message(result)
    with _msg_lock:
        if all(m["id"] != msg["id"] for m in _messages):
            _messages.append(msg)
    with _analysis_lock:
        _analysis_state["seq"] += 1
        _analysis_state["latest"] = result
    return {"ok": True, "analysis": result, "message": msg}
