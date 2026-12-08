"""个股单票分析 API（P_STOCK_01）。

## 为什么不直接同步返回分析结果

``api.ts`` 的通用 ``request()`` 超时是 20s，而单条 LLM 分析可能 3–60s。
同步接口会让前端在模型慢时收到一个**看起来像失败**的 AbortError。

所以设计成两段：

1. ``POST /stock/{code}/analysis`` → 后台线程开跑，**立即**返回 ``job_id``；
2. ``GET  /stock/{code}/analysis/latest`` → 前端轮询，拿到结果即止。

轮询而不是 SSE：分析是一次性短任务，轮询实现更简单，
且不会和现有的 ``/stream``（脉冲/告警）争抢同一条连接。
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from kagent.live import holdings_store, stock_memory, trace_memory
from kagent.live.stock_analyst import get_analyst

router = APIRouter(prefix="/api/v2", tags=["stock-analysis"])

# 正在跑的任务：code → job 元信息（同一个 code 同时只跑一个，避免连点）
_jobs: dict[str, dict] = {}
_jobs_lock = threading.RLock()
JOB_TTL_S = 300


class AnalysisBody(BaseModel):
    force: bool = Field(default=False, description="忽略预算闸门（仅用于排查，正常不要开）")


def _holding_of(code: str) -> dict | None:
    try:
        return next((h for h in holdings_store.list_holdings()
                     if str(h.get("code")) == code), None)
    except Exception:  # noqa: BLE001 - 持仓读取失败不影响分析
        return None


def _run_job(code: str, job_id: str, force: bool) -> None:
    """后台任务：分析 → 落盘 → 记状态。任何异常都写进 job，不向外抛。"""
    try:
        analyst = get_analyst()
        rec = analyst.analyze(code, trigger="manual", force=force,
                              holding=_holding_of(code))
        stock_memory.append(rec)
        result: dict[str, Any] = {"ok": True, "analysis": rec.to_dict()}
    except Exception as exc:  # noqa: BLE001 - 后台线程不能死
        from kagent.runtime import faults

        faults.record("api.stock_analysis.job", exc)
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    with _jobs_lock:
        job = _jobs.get(code)
        if job and job.get("id") == job_id:
            _purge_stale()
            job.update({"state": "done", "finished_at": time.time(), **result})


def _purge_stale() -> None:
    now = time.time()
    for k in [k for k, v in _jobs.items()
              if v.get("state") == "done" and now - float(v.get("finished_at") or now) > JOB_TTL_S]:
        _jobs.pop(k, None)


@router.post("/stock/{code}/analysis")
def start_analysis(code: str, body: AnalysisBody | None = None) -> dict:
    """一键分析：立即返回 job，前端轮询 latest 取结果。"""
    code = code.strip()
    if not code:
        raise HTTPException(status_code=400, detail="代码不能为空")
    force = bool(body.force) if body else False

    with _jobs_lock:
        running = _jobs.get(code)
        if running and running.get("state") == "running":
            return {"ok": True, "job_id": running["id"], "running": True,
                    "note": "该标的已有分析在跑，直接轮询 latest"}

        # 同标的再次分析视为「更新」，旧的 done 记录直接覆盖
        _purge_stale()
        job_id = f"SAJ-{datetime.now():%Y%m%d%H%M%S}-{code}"
        _jobs[code] = {"id": job_id, "code": code, "state": "running",
                       "started_at": time.time(), "force": force}

    threading.Thread(target=_run_job, args=(code, job_id, force),
                     name=f"stock-analysis-{code}", daemon=True).start()
    return {"ok": True, "job_id": job_id, "running": False}


@router.get("/stock/{code}/analysis/job")
def job_status(code: str) -> dict:
    """取当前/最近一次任务状态（前端轮询用）。"""
    with _jobs_lock:
        job = dict(_jobs.get(code.strip()) or {})
    if not job:
        return {"ok": False, "state": "none"}
    # SSE/JSON 里不能出现 time.time() 原始浮点以外的怪东西，保持纯净
    return {"ok": job.get("state") == "done" and job.get("ok", False),
            "state": job.get("state"), "job_id": job.get("id"),
            "analysis": job.get("analysis"), "error": job.get("error"),
            # 前端据此决定轮询多久（必须 > 后端 LLM 超时，否则后端没完前端先放弃）
            "wait_budget_s": wait_budget_s()}


def wait_budget_s() -> int:
    """前端应等待的最长时间（秒）。

    口径必须与 ``StockAnalyst.analyze`` 的实际行为一致：
    - **调用失败（超时/网络/鉴权）不重试** → 只吃一个超时周期；
    - **校验失败才重试一次** → 最坏是「一次完整超时 + 一次快速失败」。

    所以最坏耗时 ≈ ``timeout × 2 + 取数余量``。

    **但有上限**：超时调到 300s 后按公式算出 630s，超过 10 分钟——用户会以为卡死。
    实测 deepseek-flash 只需 11~14s，超时值只是"最坏情况护栏"而非预期耗时。
    所以封顶 420s（7 分钟）：既覆盖「一次 300s 超时 + 一次快速失败」的真实最坏路径，
    又不会让用户面对一个十分钟的等待条。
    """
    from kagent.live.stock_analyst import StockAnalyst

    try:
        timeout = StockAnalyst()._effective_timeout()
    except Exception:  # noqa: BLE001
        timeout = 120.0
    return int(min(420, max(60, timeout * 2 + 30)))


@router.get("/stock/{code}/analysis/latest")
def latest_analysis(code: str) -> dict:
    """最近一条落盘的分析（面板打开即显示，不必等重新分析）。"""
    code = code.strip()
    # 正在跑的任务优先回「进行中」，避免前端拿到旧结论误以为是本次结果
    with _jobs_lock:
        job = _jobs.get(code)
        if job and job.get("state") == "running":
            return {"ok": True, "state": "running", "job_id": job["id"], "analysis": None}
    rec = stock_memory.latest(code)
    if rec is None:
        return {"ok": False, "state": "none", "analysis": None}
    return {"ok": True, "state": "done", "analysis": rec}


@router.get("/stock/{code}/analysis")
def analysis_history(code: str, n: int = 10) -> dict:
    """该票的分析历史（旧→新），供面板「分析记录」tab。"""
    items = stock_memory.for_code(code.strip(), n)
    return {"code": code.strip(), "n": len(items), "items": items}


@router.get("/stock-analysis/stats")
def analysis_stats() -> dict:
    """预算与成功率（排查「为什么没分析」用）。"""
    a = get_analyst()
    return {**a.stats(), "records": stock_memory.count()}


# ---------------------------------------------------------------- v3：存档与回顾
#
# 需求"历史分析要存档可回顾"。JSONL 是 append-only 的完整存档，
# 但列表页不能一次返回几 MB 的 facts 正文，所以分两条：
#   - 列表：只回摘要（_summary），约原始的 1/5 体积；
#   - 详情：按 id 取完整记录（含 facts 正文与历史对照）。


@router.get("/stock-analysis/dates")
def analysis_dates() -> dict:
    """有分析记录的交易日期（新→旧）。历史页左侧用。"""
    return {"dates": stock_memory.dates()}


@router.get("/stock-analysis/day/{date}")
def analysis_day(date: str) -> dict:
    """某个交易日的全部分析摘要。"""
    items = stock_memory.by_date(date)
    ok = sum(1 for x in items if x.get("source") == "llm")
    return {"date": date, "n": len(items), "llm": ok,
            "rules": len(items) - ok, "items": items}


@router.get("/stock-analysis/record/{rec_id}")
def analysis_record(rec_id: str) -> dict:
    """按 id 取完整记录（含 facts 正文、历史对照），供 UI 展开。"""
    rec = stock_memory.get_by_id(rec_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="记录不存在")
    return {"ok": True, "record": rec}


@router.get("/stock-analysis/search")
def analysis_search(
    q: str = "",
    code: str = "",
    action: str = "",
    source: str = "",
    date_from: str = "",
    date_to: str = "",
    only_with_action: bool = False,
    limit: int = 200,
) -> dict:
    """跨维度搜索分析存档（找回「分析过但忘了是哪只」的标的）。

    同时返回两个视图：
    - ``codes``：按票聚合、每只票只留最近一次 —— 用来**找票并再分析**；
    - ``items``：按记录匹配 —— 用来**回看当时的具体结论**。

    ``q`` 会匹配 代码/名称/结论/形态/理由/证伪条件；只记得名字也能搜到。
    """
    res = stock_memory.search(
        q=q, code=code, action=action, source=source,
        date_from=date_from, date_to=date_to,
        only_with_action=only_with_action, limit=limit,
    )
    return {"ok": True, "query": {"q": q, "code": code, "action": action,
                                  "source": source, "date_from": date_from,
                                  "date_to": date_to,
                                  "only_with_action": only_with_action},
            **res}


@router.get("/stock-analysis/compare")
def analysis_compare(code: str, n: int = 6) -> dict:
    """同一只票的历次分析对照（新→旧），展示结论演变与证伪情况。"""
    items = stock_memory.summaries_for_code(code, n)
    changes = []
    for prev, cur in zip(items[1:], items):
        if prev.get("action") != cur.get("action"):
            changes.append({"at": cur.get("at"), "from": prev.get("action"),
                            "to": cur.get("action"), "reason": cur.get("verdict")})
    return {"code": code, "n": len(items), "items": items, "action_changes": changes}


# ---------------------------------------------------------------- 分析轨迹
#
# 用户需求：「看到分析的轨迹：发送了什么提示词、调用了什么工具」。
# 轨迹**成功和失败都记**——失败时尤其重要：
# 之前校验失败只留一句 failed_checks，看不到模型到底写了什么，无从排查。


@router.get("/stock-analysis/trace/{trace_id}")
def analysis_trace(trace_id: str) -> dict:
    """按 id 取完整轨迹（提示词 / 模型原文 / 取数调用 / 每次尝试）。"""
    tr = trace_memory.get(trace_id)
    if tr is None:
        return {"ok": False, "error": "轨迹不存在（可能已被清理，或该分析早于轨迹功能上线）"}
    return {"ok": True, "trace": tr}


@router.get("/stock-analysis/trace")
def latest_trace(code: str) -> dict:
    """某只票最近一次分析的轨迹（核验面板打开时自动加载）。"""
    tr = trace_memory.latest_for(code)
    if tr is None:
        return {"ok": False, "error": "暂无轨迹"}
    return {"ok": True, "trace": tr}


@router.get("/stock-analysis/traces")
def list_traces(code: str = "", n: int = 20) -> dict:
    """轨迹列表（不带正文，只摘要）。"""
    rows = trace_memory._tail(max(1, min(n, 200)))
    if code:
        rows = [r for r in rows if str(r.get("code")) == code]
    out = [{
        "id": r.get("id"), "code": r.get("code"), "at": r.get("at"),
        "final_source": r.get("final_source"), "failure_kind": r.get("failure_kind"),
        "parsed_ok": r.get("parsed_ok"), "model": r.get("model"),
        "latency_ms": r.get("latency_ms"),
        "prompt_chars": r.get("prompt_chars"),
        "response_chars": r.get("response_chars"),
    } for r in rows]
    return {"n": len(out), "items": out}