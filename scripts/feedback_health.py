"""反馈回路体检（只读，D15-24）。

回答「项目有没有真的在自我提升」的可见化工具：把「发现 → 归因 → 调权 → 校准」
每一环的**当前状态与阻塞原因**打出来。只读，不写任何文件。

用法::

    python -m scripts.feedback_health
    python -m scripts.feedback_health --json
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from datetime import datetime

# 明显是「测试夹具 / 坏数据」的形态（只用于体检提示，不修改账本）
_TEST_ID = re.compile(r"^J-\d{1,3}$")
_BAD_CLAIM = re.compile(r"(成交(额)?\s*0\s*亿|0\.00\s*倍|0\.01\s*倍|[+\-]?0\.00\s*%|[+\-]?0\.00\s*pct|上涨\s*84\s*%)")


def _read_jsonl(path: str) -> list[dict]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return [json.loads(x) for x in fh if x.strip()]
    except OSError:
        return []


def health() -> dict:
    out: dict = {"at": datetime.now().isoformat(timespec="seconds")}

    # ── 1. 证伪档案质量 ───────────────────────────────────
    try:
        from kagent.live import verdict_ledger as vl

        rows = vl.records(limit=5000)
        seals = [r for r in rows if r.get("kind") == "seal"]
        test_rows = [r for r in seals
                     if _TEST_ID.match(str(r.get("card_id") or ""))
                     or re.match(r"^t\d+$", str(r.get("title") or ""))]
        rest = [r for r in seals if r not in test_rows]
        bad = [r for r in rest if _BAD_CLAIM.search(str(r.get("claim") or ""))]
        inv = vl.invalid_ids()
        valid = [r for r in seals if str(r.get("card_id") or "") not in inv]
        out["verdict"] = {
            "rows": len(rows),
            "seals": len(seals),
            "test_like": len(test_rows),
            "bad_claim": len(bad),
            "invalid_marked": len(inv),
            "valid_like": len(valid),
            "valid_theme0": sum(1 for r in valid if not int(r.get("theme") or 0)),
            "valid_cause_empty": sum(1 for r in valid if not r.get("cause")),
            "theme0": sum(1 for r in rest if not int(r.get("theme") or 0)),
            "cause_empty": sum(1 for r in seals if not r.get("cause")),
            "by_outcome": dict(Counter(r.get("outcome") for r in seals)),
            "valid_by_outcome": dict(Counter(r.get("outcome") for r in valid)),
            "stats": vl.stats(),
        }
    except Exception as exc:  # noqa: BLE001
        out["verdict"] = {"error": f"{type(exc).__name__}: {exc}"}

    # ── 2. 调权闸门 ───────────────────────────────────────
    try:
        from kagent.strategy import factor_weights as fw
        from kagent.strategy import review_weights as rw

        a = rw.analyze()
        out["weights"] = {
            "samples": a.get("samples"), "min_samples": a.get("min_samples"),
            "can_apply": a.get("can_apply"), "reason": a.get("reason"),
            "changed": a.get("changed"),
            "current": a.get("current", fw.current()),
            "baseline": dict(fw.BASELINE),
            "per_factor": {k: {"hits": v.get("hits"), "misses": v.get("misses")}
                           for k, v in (a.get("per_factor") or {}).items()},
            "applied": fw.current() != dict(fw.BASELINE),
        }
    except Exception as exc:  # noqa: BLE001
        out["weights"] = {"error": f"{type(exc).__name__}: {exc}"}

    # ── 3. 复盘结算 ───────────────────────────────────────
    try:
        from kagent.live import archive
        from kagent.live import review_settlement as rs
        from kagent.live import review_source as rsrc

        from kagent.live import actuals_rebuild

        rebuilt = actuals_rebuild.load()
        by_day = rsrc._daily_summaries()
        snaps = archive.load_all()
        done = rs.settled_days()
        reasons: dict[str, list[str]] = {"no_actual": [], "pending": []}
        for d in sorted(by_day):
            if d in done:
                continue
            nxt = rs._next_trading_day(d)
            act = rebuilt.get(nxt) or rsrc._actual_for(nxt, snapshots=snaps)
            if not act:
                reasons["no_actual"].append(f"{d}->{nxt}")
            else:
                reasons["pending"].append(d)
        out["settlement"] = {
            "review_days": len(by_day), "settled": len(done),
            "settled_days": sorted(done),
            "rebuilt_days": len(rebuilt),
            "settleable_pending": reasons["pending"],
            "unsettled_no_actual": reasons["no_actual"],
            "latest_verdicts": {d: s.get("verdict") for d, s in rs.latest_settlements().items()},
        }
    except Exception as exc:  # noqa: BLE001
        out["settlement"] = {"error": f"{type(exc).__name__}: {exc}"}

    # ── 4. 校准 ───────────────────────────────────────────
    try:
        with open("data/calibration.json", "r", encoding="utf-8") as fh:
            cal = json.load(fh)
        samples = cal.get("samples") or {}
        out["calibration"] = {
            "saved_at": cal.get("saved_at"),
            "n": {k: len(v) for k, v in samples.items()},
            "values": {k: sorted({(round(float(a), 3), bool(b)) for a, b in v})
                       for k, v in samples.items()},
        }
    except Exception as exc:  # noqa: BLE001
        out["calibration"] = {"error": f"{type(exc).__name__}: {exc}"}

    # ── 5. 翻转教训 ───────────────────────────────────────
    try:
        from kagent.live import judgement_flips as jf

        out["flips"] = {"total": len(jf.history(limit=500))}
    except Exception as exc:  # noqa: BLE001
        out["flips"] = {"error": f"{type(exc).__name__}: {exc}"}

    # ── 6. 漏判（是否有 T+1 结果跟踪）────────────────────
    out["missed"] = {"tracked": False,
                     "note": "stock_analysis 的 avoid/watch 没有 T+1 结果账；只说过的卡被检验"}

    # ── 结论 ─────────────────────────────────────────────
    blockers: list[str] = []
    w = out.get("weights") or {}
    if w.get("can_apply") is False:
        blockers.append(f"调权闸门：{w.get('reason')}")
    if w.get("applied") is False:
        blockers.append("权重当前=基线（从未真正调过）")
    v = out.get("verdict") or {}
    marked = v.get("invalid_marked", 0)
    if (v.get("test_like") or v.get("bad_claim")) and marked < (v.get("test_like", 0) + v.get("bad_claim", 0)):
        blockers.append(f"账本未清：{v.get('test_like')} 条测试夹具 / {v.get('bad_claim')} 条坏数据 claim，"
                        f"已标 invalid {marked}")
    s = out.get("settlement") or {}
    if s.get("settled", 0) < s.get("review_days", 0):
        blockers.append(f"复盘结算 {s.get('settled', 0)}/{s.get('review_days', 0)} 天"
                        f"（无 actual: {s.get('unsettled_no_actual')}）")
    c = out.get("calibration") or {}
    n_cal = max(c.get("n", {}).values() or [0])
    if n_cal < 30:
        blockers.append(f"校准样本仅 {n_cal}（门槛 30）")
    out["blockers"] = blockers
    out["healthy"] = not blockers
    return out


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    h = health()
    if "--json" in args:
        print(json.dumps(h, ensure_ascii=False, indent=2))
        return 0
    print("## 反馈回路体检（只读）")
    print(f"- 时刻：{h['at']}")
    v = h.get("verdict", {})
    print(f"- 证伪档案：seal {v.get('seals')} 条；已标 invalid {v.get('invalid_marked')}；"
          f"有效 {v.get('valid_like')}（{v.get('valid_by_outcome')}）；"
          f"有效里 theme=0 {v.get('valid_theme0')} / cause 空 {v.get('valid_cause_empty')}")
    w = h.get("weights", {})
    print(f"- 调权：samples {w.get('samples')}/{w.get('min_samples')} · can_apply={w.get('can_apply')} · "
          f"changed={w.get('changed')} · 生效={w.get('applied')}")
    print(f"  reason: {w.get('reason')}")
    for k, x in (w.get("per_factor") or {}).items():
        print(f"    {k}: 对 {x.get('hits')} / 错 {x.get('misses')}")
    s = h.get("settlement", {})
    print(f"- 复盘结算：{s.get('settled')} 天已结算 / {s.get('review_days')} 个复盘日；"
          f"可结算待跑 {len(s.get('settleable_pending') or [])} 天；"
          f"无实际数据 {len(s.get('unsettled_no_actual') or [])} 天；"
          f"重建 actual {s.get('rebuilt_days')} 天")
    print(f"  latest verdicts: {s.get('latest_verdicts')}")
    c = h.get("calibration", {})
    print(f"- 校准：n={c.get('n')} · saved_at={c.get('saved_at')} · 值={c.get('values')}")
    print(f"- 翻转教训：{h.get('flips', {}).get('total')} 条")
    print(f"- 漏判账：{'有' if h.get('missed', {}).get('tracked') else '无（只说过的卡被检验）'}")
    print()
    print("### 阻塞（为什么没有真的自我提升）")
    for i, b in enumerate(h.get("blockers") or [], 1):
        print(f"{i}. {b}")
    if not h.get("blockers"):
        print("回路通畅 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
