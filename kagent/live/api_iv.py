"""区间扫描查询接口（融合方案 B4 / C3）。

**只读**：本模块不产生任何判断、不写 Kagent 决策链（硬约束 C1）。

| 接口 | 用途 |
|---|---|
| ``GET /api/v2/iv/status``     | 覆盖自检 + 回补进度（G1） |
| ``GET /api/v2/iv/day/{date}`` | 某日全部规则命中（G3：不过滤） |
| ``GET /api/v2/iv/stock/{code}`` | 个股跨日命中历史（G2：可回顾） |
| ``GET /api/v2/iv/rules/{rule_id}`` | 单规则下单日命中 |
| ``GET /api/v2/iv/backfill/start`` | 运维手动触发一次回补（POST） |

数据来源：``var/iv/{hday}.parquet``（由 ``ivchannel.store`` 写入）。
本卡不可用时一律返回空列表 + ``status`` 说明，**不抛 500**——
区间通道挂了不能连累 Kagent 主界面。
"""

from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, Query

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/iv", tags=["iv-channel"])


def _store():
    from kagent.ivchannel import store

    return store


@router.get("/status")
def iv_status() -> dict:
    """覆盖自检 + 回补状态。

    这是 G1 的唯一可观测出口：前端状态条与运维都用它。
    """
    try:
        from kagent.ivchannel import backfill, coverage

        st = backfill.worker().status()
        rep = coverage.check_coverage(
            backfill_running=st.running, in_progress=st.current
        )
        return {
            "coverage": rep.model_dump(),
            "backfill": st.model_dump(),
            "intraday_dir": str(coverage.intraday_dir()),
        }
    except Exception as exc:  # noqa: BLE001
        log.warning("[iv] status 不可用：%s", exc)
        return {"coverage": None, "backfill": None, "error": str(exc)}


@router.get("/day/{hday}")
def iv_day(
    hday: str,
    iv_code: str | None = Query(default=None, description="只看某个区间，如 M1"),
    rule_id: str | None = Query(default=None, description="只看某条规则"),
) -> dict:
    """某日**全部**规则命中。

    G3 的核心：**不过滤**。哪怕 Kagent 完全不用这条规则，也必须返回。
    前端据此判断「scanner 今天说了什么」。
    """
    try:
        rows = _store().read_day(hday)
    except Exception as exc:  # noqa: BLE001
        log.warning("[iv] day %s 读取失败：%s", hday, exc)
        return {"hday": hday, "available": False, "hits": [], "error": str(exc)}
    if iv_code:
        rows = [r for r in rows if r.get("iv_code") == iv_code.upper()]
    if rule_id:
        rows = [r for r in rows if str(r.get("rule_id")) == rule_id]
    # P2-1（D15-14）：区间命中到底有多少进了决策链 —— 以前只能看到
    # 197,253 条命中、entered_kagent 100% False，却没有任何聚合。
    entered_n = sum(1 for r in rows if r.get("entered_kagent"))
    kagent_usage = {
        "total": len(rows),
        "entered": entered_n,
        "ratio": round(entered_n / len(rows), 4) if rows else None,
    }
    return {
        "hday": hday,
        "available": True,
        "n_hits": len(rows),
        "hits": rows,
        "kagent_usage": kagent_usage,
        "entered_n": entered_n,
        "entered_ratio": kagent_usage["ratio"],
        # 明确告诉前端「这里没有做任何筛选」
        "filtered": bool(iv_code or rule_id),
    }


@router.get("/stock/{code}")
def iv_stock(
    code: str,
    days: int = Query(default=20, ge=1, le=120, description="回看交易日数"),
    end: str | None = Query(default=None, description="截止日 YYYY-MM-DD，缺省今天"),
) -> dict:
    """个股跨日命中历史（G2 可回顾）。"""
    try:
        rows = _store().read_stock(code, days=days, end=end)
    except Exception as exc:  # noqa: BLE001
        log.warning("[iv] stock %s 读取失败：%s", code, exc)
        return {"code": code, "available": False, "hits": [], "error": str(exc)}
    return {"code": code, "available": True, "n_hits": len(rows), "hits": rows}


@router.get("/rules/{rule_id}")
def iv_rule(rule_id: str, hday: str | None = Query(default=None)) -> dict:
    """单规则在某日的全部触发（按强度降序）。"""
    hday = hday or date.today().strftime("%Y-%m-%d")
    try:
        rows = [r for r in _store().read_day(hday) if str(r.get("rule_id")) == rule_id]
    except Exception as exc:  # noqa: BLE001
        return {"rule_id": rule_id, "hday": hday, "available": False, "hits": [], "error": str(exc)}
    rows.sort(key=lambda r: float(r.get("strength") or 0.0), reverse=True)
    return {"rule_id": rule_id, "hday": hday, "available": True, "n_hits": len(rows), "hits": rows}


@router.post("/backfill/start")
def iv_backfill_start(force: bool = Query(default=False)) -> dict:
    """运维手动触发回补（静默线程，立刻返回）。"""
    try:
        from kagent.ivchannel import backfill, coverage

        rep = coverage.check_coverage(backfill_running=backfill.worker().running)
        started = backfill.worker().start_if_needed(rep, force=force)
        return {"started": started, "coverage": rep.model_dump()}
    except Exception as exc:  # noqa: BLE001
        return {"started": False, "error": str(exc)}


@router.get("/infer/{code}")
def iv_infer(
    code: str,
    days: int = Query(default=10, ge=3, le=60, description="推演窗口（交易日）"),
    end: str | None = Query(default=None, description="截止日 YYYY-MM-DD，缺省今天"),
) -> dict:
    """多日推演：连续多日的规则变化 + 位置 → 资金意图与博弈点。

    **只读、不预测**：返回 ``bullish/bearish/neutral/unclear``，
    绝不返回买入/卖出。每条结论都带 ``evidence`` 与 ``falsify``。
    """
    try:
        from kagent.ivchannel import infer as _infer
        from kagent.ivchannel import store as _st

        hits = _st.read_stock(code, days=days + 10, end=end)
        kline, ctx = _load_kline_ctx(code)
        res = _infer.infer(hits, kline=kline, ctx=ctx, days=days)
        res["code"] = code
        return res
    except Exception as exc:  # noqa: BLE001
        log.warning("[iv] infer %s 失败：%s", code, exc)
        return {"code": code, "status": "error", "error": str(exc), "sequence": []}


def _load_kline_ctx(code: str) -> tuple[list[dict], dict | None]:
    """取日线（升序）与日线语境。

    顺序：**本地日线数仓优先**（稳定、不依赖行情连接、可回放历史），
    取不到再退回实时服务。语境用 scanner 的 ``compute_context`` 与区间扫描同源；
    都拿不到就返回 ``None``，推演层会如实输出「位置未知」而不是猜。
    """
    kline: list[dict] = []
    kline = _kline_from_warehouse(code)
    if not kline:
        try:
            from kagent.live.api import get_service

            st = get_service().stock(code)
            kline = [
                {"d": str(k.get("d"))[:10], "o": k.get("o"), "h": k.get("h"),
                 "l": k.get("l"), "c": k.get("c"), "v": k.get("v")}
                for k in (st.get("kline") or [])
                if k.get("c") is not None
            ]
            kline.sort(key=lambda x: x["d"])
        except Exception as exc:  # noqa: BLE001
            log.info("[iv] infer 取日线失败（%s）：%s", code, exc)

    ctx = None
    try:
        import numpy as np

        from kagent.scanner_core.features import compute_context

        if len(kline) >= 20:
            past = kline[:-1] if len(kline) > 20 else kline
            c = compute_context(
                np.array([k["h"] for k in past], dtype=float),
                np.array([k["l"] for k in past], dtype=float),
                np.array([k["c"] for k in past], dtype=float),
            )
            ctx = {
                "position": getattr(c, "position", None),
                "trend": getattr(c, "trend", None),
                "phase": getattr(c, "phase", None),
                "pos120": getattr(c, "pos120", None),
                "pos250": getattr(c, "pos250", None),
            }
    except Exception as exc:  # noqa: BLE001
        log.info("[iv] infer 语境计算不可用：%s", exc)
    return kline, ctx


def _kline_from_warehouse(code: str) -> list[dict]:
    """从本地日线数仓读一只票的日线（按 symbol_key 精确匹配）。

    数仓路径与扫描计算层同源（:func:`kagent.paths.kline_dir`）。

    ⚠️ 文件名前缀与市场前缀**不是同一套编码**（``SH.600555`` 对应文件
    ``1_600555.parquet`` 还是 ``0_600555`` 并不固定），所以先按文件名末 6 位
    找候选，再读 ``symbol_key`` 列精确校验——**不能拿文件名当键**。
    """
    try:
        import pyarrow.parquet as pq

        from kagent import paths
        from kagent.ivchannel.datasource import _warehouse_key

        code6 = "".join(ch for ch in str(code) if ch.isdigit())[-6:]
        key = _warehouse_key(code)
        root = paths.kline_dir()
        if not root.exists():
            return []
        cands = [p for p in root.glob(f"*_{code6}.parquet")]
        for p in cands:
            try:
                t = pq.read_table(
                    p, columns=["dt", "open", "high", "low", "close", "vol", "symbol_key"]
                ).to_pandas()
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults
                _faults.record('silent.live.api_iv:229', exc, kind="degraded")
                continue
            if "symbol_key" in t.columns:
                t = t[t["symbol_key"].astype(str) == key]
            if t.empty:
                continue
            t = t.sort_values("dt")
            return [
                {"d": str(r["dt"])[:10], "o": float(r["open"]), "h": float(r["high"]),
                 "l": float(r["low"]), "c": float(r["close"]), "v": float(r.get("vol") or 0)}
                for _, r in t.iterrows()
            ]
    except Exception as exc:  # noqa: BLE001
        log.info("[iv] infer 读本地日线失败（%s）：%s", code, exc)
    return []


@router.get("/scan/{hday}")
def iv_scan_meta(hday: str) -> dict:
    """某日扫描元信息：各区间是否跑过、命中数、数据质量。"""
    try:
        return _store().read_scan_meta(hday)
    except Exception as exc:  # noqa: BLE001
        return {"hday": hday, "available": False, "error": str(exc)}
