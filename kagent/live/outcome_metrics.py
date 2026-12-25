"""系统自评 / 自我提升的唯一结果口径（只读）。

回答一个具体问题：**这段时间积累的数据，是否足以证明 Kagent 在变好？**

口径（预注册）：

- 只认 **15:05 之后的最终 eod**（`judgement_history` 的日终结案），同一
  `(as_of, card_id)` 只留最后一条；
- 剔除 `verdict_invalid`（测试夹具 / 坏盘前数据）；
- 只有 `CONFIRMED` / `FALSIFIED` 算已决；`SUSPENDED` 不计；
- 未达到 ``MIN_EVAL_N`` 张独立已决卡，只输出“证据不足”，不输出“提升/下降”结论。

历史遗留的盘前/盘中 eod（旧代码把早盘当 eod）放进 ``diagnostics.legacy_preclose_eod``，
**仅供审计，不是有效结果**。

这里只读任何文件，不改权重、不改阈值、不改置信度。
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from kagent.paths import data_root

MIN_EVAL_N = 30
FINAL_EOD_AT = "15:05"


def _minute(at: Any) -> str:
    s = str(at or "")
    return s[11:16] if "T" in s and len(s) >= 16 else ""


def is_after_close_eod(row: dict) -> bool:
    """只有 15:05 后写出的非 trail 行才算最终日终结果。"""
    if str(row.get("mode") or "eod") == "trail":
        return False
    return _minute(row.get("at")) >= FINAL_EOD_AT


def _dedupe_eod(rows: list[dict]) -> list[dict]:
    """同一 (as_of, card_id) 只留最后一条 eod；同 id 不同日分开。"""
    out: dict[tuple[str, str], dict] = {}
    for r in rows:
        if str(r.get("mode") or "eod") == "trail":
            continue
        cid = str(r.get("card_id") or r.get("id") or "")
        if not cid:
            continue
        out[(str(r.get("as_of") or ""), cid)] = r
    return list(out.values())


def _wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    if n <= 0:
        return None
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def _summarize(rows: list[dict], *, basis: str) -> dict:
    """对一组已去重 eod 卡做结果统计。rows 必须已经去掉 invalid。"""
    decided = [r for r in rows
               if str(r.get("status") or "") in ("CONFIRMED", "FALSIFIED")]
    conf: list[float] = []
    y: list[int] = []
    for r in decided:
        try:
            c = float(r.get("confidence"))
        except (TypeError, ValueError):
            continue
        if 0.0 <= c <= 1.0:
            conf.append(c)
            y.append(1 if r.get("status") == "CONFIRMED" else 0)
    n = len(y)
    k = sum(y)
    hit = round(k / n, 4) if n else None
    brier = round(sum((c - yy) ** 2 for c, yy in zip(conf, y)) / n, 4) if n else None
    ece = None
    if n:
        try:
            from kagent.metrics.calibration import compute_ece

            ece = round(compute_ece(conf, [bool(x) for x in y]), 4)
        except Exception:  # noqa: BLE001
            ece = None
    avg_conf = round(sum(conf) / n, 4) if n else None
    return {
        "basis": basis,
        "eod_cards": len(rows),
        "n_decided": n,
        "confirmed": k,
        "falsified": n - k,
        "hit_rate": hit,
        "wilson_95": _wilson_ci(k, n) if n else None,
        "brier": brier,
        "ece": ece,
        "avg_confidence": avg_conf,
        "sufficient": n >= MIN_EVAL_N,
        "min_required": MIN_EVAL_N,
    }


def _gates() -> dict:
    """校准 / 调权 / 人工反馈当前的闭环状态。"""
    out: dict[str, Any] = {}
    try:
        from kagent.live import prediction_ledger as pl

        if pl.available():
            st = pl.stats()
            out["calibration"] = {
                "n": st["n"], "min_required": MIN_EVAL_N,
                "sufficient": bool(st["sufficient"]), "ece": st.get("ece"),
                "affects_gating": False,
                "note": ("只展示；预测账本未到门槛时不校准；"
                         "校准目标为“冻结的次日预测是否命中”"),
            }
        else:
            # 旧 CalibrationStore 是同一 ID nowcast 的“校准样本”，不能
            # 在新的不可变预测口径出现前继续冒充当校准。
            out["calibration"] = {
                "n": 0, "min_required": MIN_EVAL_N, "sufficient": False,
                "ece": None, "affects_gating": False,
                "note": "等待冻结的日终预测到期；旧 nowcast 校准样本不用于新口径",
            }
    except Exception as exc:  # noqa: BLE001
        out["calibration"] = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        from kagent.strategy import factor_weights as fw
        from kagent.strategy import review_weights as rw

        r = rw.analyze()
        cur = fw.current()
        base = dict(fw.BASELINE)
        equal = all(abs(float(cur.get(k, 0)) - float(base.get(k, 0))) < 1e-9 for k in base)
        out["weights"] = {
            "samples": r.get("samples"),
            "min_required": r.get("min_samples"),
            "can_apply": bool(r.get("can_apply")),
            "current_equals_baseline": equal,
            "current": cur,
            "reason": r.get("reason") or "",
        }
    except Exception as exc:  # noqa: BLE001
        out["weights"] = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        from kagent.live import decisions_store

        rows = decisions_store.all()
        out["human_decisions"] = {
            "n": len(rows),
            "accept": sum(1 for r in rows if r.get("action") == "accept"),
            "ignore": sum(1 for r in rows if r.get("action") == "ignore"),
            "feeds_learning": False,
            "note": "只进审计；当前没有学习/调权消费者",
        }
    except Exception as exc:  # noqa: BLE001
        out["human_decisions"] = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        from kagent.live import review_digest as rd
        from kagent.live import review_settlement as rs
        from kagent.live import review_source as rsrc

        audits = rd.audit(rsrc._daily_summaries())
        usable = set(audits.get("usable_days") or [])
        st = rs.stats(only_days=usable)
        out["review"] = {
            "usable_days": len(usable),
            "all_days": len(audits.get("days") or []),
            "resolved": st.get("resolved"),
            "hit": st.get("hit"),
            "partly": st.get("partly"),
            "miss": st.get("miss"),
            "changed": st.get("changed"),
            "accuracy": st.get("accuracy"),
            "raw_accuracy": rs.stats().get("accuracy"),
            "raw_days": rs.stats().get("total"),
        }
    except Exception as exc:  # noqa: BLE001
        out["review"] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


def build(*, rows: list[dict] | None = None,
          invalid_ids: set[str] | None = None) -> dict:
    """构建自评快照；``rows`` / ``invalid_ids`` 供测试注入。"""
    injected = rows is not None
    if rows is None:
        from kagent.live import memory_mirror

        rows = memory_mirror._read_all(limit=None)
    if invalid_ids is None:
        try:
            from kagent.live import verdict_ledger

            invalid_ids = set(verdict_ledger.invalid_ids())
        except Exception:  # noqa: BLE001
            invalid_ids = set()
    eod = _dedupe_eod(rows)
    clean = [r for r in eod if str(r.get("card_id") or "") not in invalid_ids]
    final = [r for r in clean if is_after_close_eod(r)]
    legacy = [r for r in clean if not is_after_close_eod(r)]
    canonical = _summarize(final, basis="after_close_eod")
    legacy_canonical = dict(canonical)
    legacy_stats = _summarize(legacy, basis="preclose_eod_legacy_audit_only")

    # 新口径：只认 immutable prediction ledger 里已经到期、按原始 checks
    # 求过值的预测。旧的可变卡 eod 仅作迁移诊断，不再参与“是否变好”。
    prediction_summary: dict[str, Any] | None = None
    if not injected:
        try:
            from kagent.live import prediction_ledger as pl

            if pl.available():
                resolved = pl.resolved()
                built_rows = [{
                    "status": ("CONFIRMED" if r.get("outcome") == "confirmed"
                               else "FALSIFIED"),
                    "confidence": r.get("confidence", 0.0),
                } for r in resolved]
                canonical = _summarize(built_rows, basis="immutable_eod_prediction")
                prediction_summary = {
                    "pending": len(pl.pending()),
                    "total": pl.stats().get("total", 0),
                    "min_required": MIN_EVAL_N,
                }
        except Exception as exc:  # noqa: BLE001
            prediction_summary = {"error": f"{type(exc).__name__}: {exc}"}
    canonical["verdict"] = (
        "证据不足：有效日终已决卡不足，不能判断是否提升"
        if canonical["n_decided"] < MIN_EVAL_N else "达到最低评估样本量（仍需对照）"
    )

    dates = sorted({str(r.get("as_of") or "") for r in eod if r.get("as_of")})
    if prediction_summary is not None:
        basis_note = ("以不可变 prediction ledger 为准：日终冻结、到期后用原 checks 验证；"
                      "旧可变异步 eod 只在 diagnostics.legacy_mutable_eod 中审计")
        diagnostics = {
            "legacy_mutable_eod": {
                "eod": legacy_canonical,
                "preclose": legacy_stats,
                "unique_eod_cards": len(eod),
                "eod_after_close": len(final),
                "eod_preclose": len(legacy),
            },
            # 旧前端/下游仍在读这些字段：保留同名的迁移诊断，不把界面打崩。
            "legacy_preclose_eod": legacy_stats,
            "unique_eod_cards": len(eod),
            "eod_after_close": len(final),
            "eod_preclose": len(legacy),
            "immutable_predictions": prediction_summary,
            "invalid_ids": len(invalid_ids),
            "judgement_rows": len(rows),
            "date_range": [dates[0], dates[-1]] if dates else [],
        }
    else:
        basis_note = ("15:05 后的最终 eod + 唯一 (as_of, card_id) + 非 invalid；"
                      "SUSPENDED 不计；n<30 不判断提升（旧可变形 eod，仅迁移期）")
        diagnostics = {
            "legacy_preclose_eod": legacy_stats,
            "invalid_ids": len(invalid_ids),
            "judgement_rows": len(rows),
            "unique_eod_cards": len(eod),
            "eod_after_close": len(final),
            "eod_preclose": len(legacy),
            "date_range": [dates[0], dates[-1]] if dates else [],
        }
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "as_of": dates[-1] if dates else "",
        "definition": basis_note,
        "canonical": canonical,
        "diagnostics": diagnostics,
        "gates": _gates(),
        "note": ("只读自评：不改阈值/权重/置信度。当前仅证明“样本与回路状态”，"
                 "不把叙述或早盘确认当成绩。"),
    }


__all__ = ["MIN_EVAL_N", "FINAL_EOD_AT", "is_after_close_eod", "build"]
