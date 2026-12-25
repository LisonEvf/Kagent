"""不可变的日终预测账本（可验证、可学习的唯一预测口径）。

## 为什么另起一本账

旧 ``verdict_log`` 的输入是**同一 card_id 每 30 秒重新生成、又可被当天结案的判断卡**：
上午的结论会被收盘时的重算覆盖，验证状态还会跨内容继承。它回答不了
“昨天 15:05 说的那句话，第二天到底对不对”。

这里改为两阶段、只追加：

1. ``freeze_eod``：收盘后把**当天最后一份卡**连同检查表达式、阈值、到期日
   原样冻结为一条 prediction；同日同序号的后续重建不再覆盖它。
2. ``evaluate_due``：下一交易日（或卡上 next_check 指定的日期）用新快照
   对**冻结时的原始 checks** 求值，结果写 outcome；同一 prediction 只落一次。

这样：
- 预测对象稳定（不再随 card_id 复用漂移）；
- 检查阈值不随后续行情改写；
- 到期前不会因为“今天走势符合今天的叙述”而提前算对；
- 预测与结果分离，可以计算真实 hit rate / Brier / ECE；
- ``review_weights`` 只从这本账里取已决样本，且 confirmed 与 falsified
  对称进入命中/错误统计，不再靠“只有 wrong_judgement 才计数”。

它不是自动调权器：只提供可审计的、样本受限的预测结果。
"""

from __future__ import annotations

import copy
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from kagent.live.verify import evaluate_check, verdict_of

_LOCK = threading.RLock()
_DEFAULT_PATH = Path("data") / "memory" / "predictions.jsonl"

#: 检查时点快照的捕获宽限：到点后第一次 bootstrap 就存；如果软件 10 分钟后
#: 才第一次启动，说明 10:00 的盘面已经过去，不能拿 10:10 的快照补考。
CHECK_SNAPSHOT_GRACE_S = 600

#: 这些顶层字段覆盖当前全部机器检查表达式（indexes/breadth/liquidity/
#: size_bias/rotation）。capture 时还会按 checks 实际引用的根字段补充，
#: 避免以后新增一个字段后只存了旧白名单。
_BASE_CHECK_SNAPSHOT_KEYS = (
    "indexes", "breadth", "liquidity", "size_bias", "rotation",
    "structure", "sentiment", "limit_up_premium", "market_read",
)
_EXPR_REF_KEYS = ("path", "a", "b")

#: 预测账本的最小调权样本。旧的 20 张卡门槛会被同日相关卡轻易凑满，
#: 这里把预测账本的独立预测数提高到至少 60（约 12–15 个交易日）才开始提议。
MIN_WEIGHT_SAMPLES = 60
#: 自评的最低已决预测数（沿用 outcome_metrics 的 30 张卡门槛）。
MIN_EVAL_N = 30


def _path() -> Path:
    env = os.environ.get("KAGENT_PREDICTIONS_PATH")
    if env:
        return Path(env)
    # 测试/打包环境同样可以通过 DEFAULT_PATH 覆盖。
    try:
        from kagent.paths import data_root

        return data_root() / "memory" / "predictions.jsonl"
    except Exception:  # noqa: BLE001
        return _DEFAULT_PATH


def available() -> bool:
    """账本已有任何 prediction（包括尚未到期的）。"""
    return _path().exists()


def _read_all() -> list[dict]:
    p = _path()
    if not p.exists():
        return []
    out: list[dict] = []
    try:
        with _LOCK, p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
    except OSError:
        return []
    return out


def _append(row: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _snapshots_path() -> Path:
    """检查时点快照文件。

    测试通过 ``KAGENT_PREDICTIONS_PATH`` 隔离账本时，快照默认写在同一 tmp
    目录，不需要每个测试重新记得设置另一个环境变量；生产路径仍是
    ``data/memory/prediction_snapshots.jsonl``。
    """
    env = os.environ.get("KAGENT_PREDICTION_SNAPSHOTS_PATH")
    if env:
        return Path(env)
    pred_env = os.environ.get("KAGENT_PREDICTIONS_PATH")
    if pred_env:
        return Path(pred_env).with_name("prediction_snapshots.jsonl")
    try:
        from kagent.paths import data_root

        return data_root() / "memory" / "prediction_snapshots.jsonl"
    except Exception:  # noqa: BLE001
        return _DEFAULT_PATH.with_name("prediction_snapshots.jsonl")


def _append_snapshot(row: dict) -> None:
    p = _snapshots_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _read_snapshots() -> list[dict]:
    p = _snapshots_path()
    if not p.exists():
        return []
    out: list[dict] = []
    try:
        with _LOCK, p.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and row.get("kind") == "check_snapshot":
                    out.append(row)
    except OSError:
        return []
    return out


def _check_snapshot_index() -> dict[tuple[str, str], dict]:
    """``(as_of, slot_iso_minute) -> 检查时点快照记录``；首次捕获不可覆盖。"""
    out: dict[tuple[str, str], dict] = {}
    for row in _read_snapshots():
        key = (str(row.get("as_of") or ""), str(row.get("slot") or ""))
        if key[0] and key[1] and key not in out:
            out[key] = row
    return out


def _slot_at(pred: dict) -> datetime | None:
    """预测的检查时点（next_check 的日期+时间）。"""
    raw = str(pred.get("next_check") or "").strip()
    if not raw:
        d = _date_part(pred.get("due_date") or "")
        return datetime.fromisoformat(f"{d}T15:00:00") if d else None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        d = _date_part(raw)
        return datetime.fromisoformat(f"{d}T15:00:00") if d else None


def _expr_ref_roots(expr: Any, roots: set[str]) -> None:
    """收集表达式引用到的顶层快照字段（``a.b[0].c`` → ``a``）。"""
    if isinstance(expr, dict):
        for key in _EXPR_REF_KEYS:
            val = expr.get(key)
            if isinstance(val, str) and val:
                root = val.split("[", 1)[0].split(".", 1)[0]
                if root:
                    roots.add(root)
        for v in expr.values():
            if isinstance(v, (dict, list)):
                _expr_ref_roots(v, roots)
    elif isinstance(expr, list):
        for v in expr:
            _expr_ref_roots(v, roots)


def _compact_check_snapshot(snap: dict, checks: list[dict]) -> dict:
    """只保留检查需要的小字段，绝不把 ``_rows`` 全市场明细写进快照。"""
    roots = set(_BASE_CHECK_SNAPSHOT_KEYS)
    for chk in checks or []:
        _expr_ref_roots(chk.get("expr") or {}, roots)
    out: dict[str, Any] = {
        "as_of": str(snap.get("as_of") or "")[:10],
        "collected_at": str(snap.get("collected_at") or ""),
        "quality": snap.get("quality"),
        "source": snap.get("source"),
    }
    for key in sorted(roots):
        if key in snap:
            out[key] = copy.deepcopy(snap[key])
    return out


def _capture_check_snapshots(snap: dict, now: datetime) -> list[dict]:
    """在检查时点后首次 bootstrap 时，冻结当时用于求值的快照。

    关键语义：
    - 只在 ``snap.as_of == 检查日期`` 且 ``0 <= now - slot <= 宽限`` 时捕获；
    - 同一 ``(as_of, slot)`` 只写第一条，后续 10:01/10:30 的行情不能改写
      10:00 检查的输入；
    - 不依赖用户恰好 10:00:00 在线：只要 10:00–10:10 内有一次 bootstrap 就够。
    """
    snap_day = _date_part(snap.get("as_of"))
    if not snap_day:
        return []
    preds, outs = _state()
    due_by_slot: dict[str, list[dict]] = {}
    for pid, pred in preds.items():
        if pid in outs:
            continue
        slot = _slot_at(pred)
        if slot is None or slot.date().isoformat() != snap_day:
            continue
        if now < slot:
            continue
        if (now - slot).total_seconds() > CHECK_SNAPSHOT_GRACE_S:
            continue
        key = slot.isoformat(timespec="minutes")
        due_by_slot.setdefault(key, []).append(pred)
    if not due_by_slot:
        return []
    existing = _check_snapshot_index()
    captured: list[dict] = []
    for slot_key, group in due_by_slot.items():
        if (snap_day, slot_key) in existing:
            continue
        checks = [c for pred in group for c in (pred.get("checks") or [])]
        slot = datetime.fromisoformat(slot_key)
        rec = {
            "kind": "check_snapshot",
            "snapshot_id": f"S-{snap_day.replace('-', '')}-{slot_key[11:16].replace(':', '')}",
            "as_of": snap_day,
            "slot": slot_key,
            "captured_at": now.isoformat(timespec="seconds"),
            "lag_seconds": max(0, int((now - slot).total_seconds())),
            "checks_n": len(checks),
            "snapshot": _compact_check_snapshot(snap, checks),
        }
        _append_snapshot(rec)
        existing[(snap_day, slot_key)] = rec
        captured.append(rec)
    return captured


def _date_part(value: Any) -> str:
    s = str(value or "").strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    return ""


def _next_day_date(value: str, fallback: str) -> str:
    d = _date_part(value)
    if d:
        return d
    return fallback


def _state() -> tuple[dict[str, dict], dict[str, dict]]:
    """返回 (最新预测, 最新结果)。只追加文件，内存里按 id 取最后状态。"""
    preds: dict[str, dict] = {}
    outs: dict[str, dict] = {}
    for r in _read_all():
        pid = str(r.get("prediction_id") or "")
        if not pid:
            continue
        if r.get("kind") == "prediction":
            preds[pid] = r
        elif r.get("kind") == "outcome":
            outs[pid] = r
    return preds, outs


def freeze_eod(cards: list[dict], as_of: str, *, at: str | None = None) -> int:
    """冻结一个交易日的最终预测。

    只冻结带 ``checks`` 的 J1–J5 卡；同一交易日同主题只冻结一次，后续调用
    幂等。**不读取卡片当前的 ``status``**——那个状态属于盘中 nowcast，不能
    冒充“次日预测已确认”。

    当前卡是收盘时由全量快照生成的最新版本；将它此刻的 claim/检查/阈值
    原样落盘，下一次开盘后不再改写。
    """
    as_of = _date_part(as_of)
    if not as_of:
        return 0
    stamp = at or datetime.now().isoformat(timespec="seconds")
    preds, _ = _state()
    used_seqs = {int(r.get("seq") or 0) for r in preds.values()
                 if r.get("as_of") == as_of}
    written = 0
    for c in cards or []:
        try:
            seq = int(c.get("seq") or 0)
        except (TypeError, ValueError):
            continue
        checks = c.get("checks") or []
        if not (1 <= seq <= 5) or not checks:
            continue
        if seq in used_seqs:
            continue
        pid = f"P-{as_of.replace('-', '')}-{seq:02d}"
        next_check = str(c.get("next_check") or "")
        rec = {
            "kind": "prediction",
            "prediction_id": pid,
            "as_of": as_of,
            "issued_at": stamp,
            "seq": seq,
            "title": str(c.get("title") or ""),
            "claim": str(c.get("claim") or ""),
            "stance": str(c.get("stance") or ""),
            "confidence": float(c.get("confidence") or 0.0),
            "falsify": copy.deepcopy(list(c.get("falsify") or [])),
            "confirm": copy.deepcopy(list(c.get("confirm") or [])),
            "next_check": next_check,
            "due_date": _next_day_date(next_check, as_of),
            # 关键：把**此刻的检查表达式**抄下来。之后行情/阈值再怎么变，
            # 验证都必须用这一份，不能“拿今天的标准验昨天的预测”。
            "checks": copy.deepcopy(list(checks)),
        }
        _append(rec)
        written += 1
        used_seqs.add(seq)
    return written


def _outcome_points(prediction: dict, snap: dict, now: datetime) -> list[dict]:
    points: list[dict] = []
    for chk in prediction.get("checks") or []:
        res = evaluate_check(chk.get("expr") or {}, snap,
                             now=now, text=str(chk.get("text") or ""))
        points.append({
            "key": chk.get("key"),
            "kind": chk.get("kind"),
            "text": chk.get("text"),
            "result": res["result"],
            "actual": res["actual"],
            "detail": res["detail"],
            "at": now.isoformat(timespec="seconds"),
        })
    return points


def evaluate_due(snap: dict, now: datetime | None = None) -> list[dict]:
    """对已到期、仍未结案的 prediction 用**检查时点冻结快照**求值。

    旧实现直接拿“现在”的 snap 求值：10:00 的检查 11:00 才算，就会用 11:00
    的盘面冒充 10:00；到期日没开软件，次日则直接 expired。现在分两步：

    1. ``_capture_check_snapshots`` 在检查时点后首次调用时，把当时快照冻结到
       ``prediction_snapshots.jsonl``（同一时点只记第一条，迟到超过宽限则不记）；
    2. 求值只读这份冻结快照，并用 **检查时点本身** 作为 ``evaluate_check`` 的
       ``now``，因此晚些时候打开软件、甚至次日再算，都不会改变当时的答案。

    返回本次新增的 outcome 列表。幂等：同一 prediction 只写第一条结果。
    """
    now = now or datetime.now()
    # 先捕获再求值：第一次到点时就地冻结，后续任何行情都不能改写它。
    _capture_check_snapshots(snap, now)
    preds, outs = _state()
    snapshots = _check_snapshot_index()
    added: list[dict] = []
    for pid, pred in preds.items():
        if pid in outs:
            continue
        slot = _slot_at(pred)
        due = (slot.date().isoformat() if slot is not None
               else _date_part(pred.get("due_date") or ""))
        if not due:
            continue
        deadline = datetime.fromisoformat(f"{due}T15:05:00")
        slot_key = slot.isoformat(timespec="minutes") if slot is not None else ""
        snap_rec = snapshots.get((due, slot_key)) if slot is not None else None
        if snap_rec is None:
            # 没在检查时点（含宽限）捕获到快照：不拿晚到的行情补考，到截止才明确过期。
            if now < deadline:
                continue
            rec = {
                "kind": "outcome", "prediction_id": pid,
                "as_of": pred.get("as_of", ""), "seq": pred.get("seq"),
                "outcome": "expired",
                "check_slot": slot.isoformat(timespec="seconds") if slot else "",
                "verified_at": now.isoformat(timespec="seconds"),
                "points": [], "expired": True,
                "note": (f"到期日 {due} 未在检查时点捕获快照"
                         f"（允许到点后 {CHECK_SNAPSHOT_GRACE_S}s），已过期"),
            }
            _append(rec)
            outs[pid] = rec
            added.append(rec)
            continue

        when = slot or datetime.fromisoformat(f"{due}T15:00:00")
        points = _outcome_points(pred, snap_rec.get("snapshot") or {}, when)
        status = verdict_of(points)
        expired = False
        # 到期日 15:05 之后仍无法判定 → 明确记 expired，不把 unknown 藏成 pending。
        if status not in ("CONFIRMED", "FALSIFIED"):
            if now < deadline:
                continue
            status = "EXPIRED"
            expired = True
        rec = {
            "kind": "outcome",
            "prediction_id": pid,
            "as_of": pred.get("as_of", ""),
            "seq": pred.get("seq"),
            "outcome": status.lower(),
            "check_slot": when.isoformat(timespec="seconds"),
            "snapshot_id": snap_rec.get("snapshot_id"),
            "captured_at": snap_rec.get("captured_at"),
            "verified_at": now.isoformat(timespec="seconds"),
            "points": points,
            "expired": expired,
        }
        if expired:
            rec["note"] = ("检查时点快照已捕获，但条件至 15:05 仍未判定，已过期")
        _append(rec)
        outs[pid] = rec
        added.append(rec)
    return added


def resolved() -> list[dict]:
    """已决预测（confirmed / falsified），按原始预测时间排序。"""
    preds, outs = _state()
    out: list[dict] = []
    for pid, pred in preds.items():
        o = outs.get(pid)
        if not o:
            continue
        outcome = str(o.get("outcome") or "").lower()
        if outcome not in ("confirmed", "falsified"):
            continue
        row = dict(pred)
        row["outcome"] = outcome
        row["verified_at"] = o.get("verified_at", "")
        row["points"] = o.get("points") or []
        out.append(row)
    out.sort(key=lambda r: (str(r.get("as_of") or ""), int(r.get("seq") or 0)))
    return out


def pending() -> list[dict]:
    preds, outs = _state()
    return [dict(p) for pid, p in preds.items() if pid not in outs]


def stats() -> dict[str, Any]:
    rows = resolved()
    n = len(rows)
    confirmed = sum(1 for r in rows if r.get("outcome") == "confirmed")
    falsified = n - confirmed
    preds, outs = _state()
    expired = sum(
        1 for pid in preds
        if str((outs.get(pid) or {}).get("outcome") or "").lower() == "expired"
    )
    confs = [float(r.get("confidence") or 0.0) for r in rows if 0 <= float(r.get("confidence") or 0.0) <= 1]
    y = [1 if r.get("outcome") == "confirmed" else 0 for r in rows if 0 <= float(r.get("confidence") or 0.0) <= 1]
    brier = None
    ece = None
    if confs:
        brier = round(sum((c - yy) ** 2 for c, yy in zip(confs, y)) / len(confs), 4)
        try:
            from kagent.metrics.calibration import compute_ece
            ece = round(compute_ece(confs, [bool(v) for v in y]), 4)
        except Exception:  # noqa: BLE001
            ece = None
    return {
        "n": n, "confirmed": confirmed, "falsified": falsified,
        "expired": expired,
        "hit_rate": round(confirmed / n, 4) if n else None,
        "brier": brier, "ece": ece,
        "sufficient": n >= MIN_EVAL_N,
        "min_required": MIN_EVAL_N,
        "pending": len(pending()),
        "total": len(_state()[0]),
        "rows": rows,
    }


def recent_prompt_text(limit: int = 3) -> str:
    """给 LLM 的历史镜：只允许用**已按到期日验证**的预测。"""
    rs = resolved()[-limit:]
    if not rs:
        return "（尚无到期验证样本，不引用历史命中率）"
    lines = []
    for r in rs:
        icon = "✅" if r.get("outcome") == "confirmed" else "❌"
        lines.append(f"{icon} {r.get('as_of')} {r.get('title') or ''}")
    return "\n".join(lines)


__all__ = [
    "CHECK_SNAPSHOT_GRACE_S", "MIN_EVAL_N", "MIN_WEIGHT_SAMPLES",
    "available", "evaluate_due", "freeze_eod", "pending",
    "recent_prompt_text", "resolved", "stats",
]
