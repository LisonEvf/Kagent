"""概念线跨日摘要：落盘 / 读取 / 对比。"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from kagent.paths import data_root

log = logging.getLogger(__name__)

_DIR = data_root() / "history" / "theme_lines"

# 保留最近 N 个交易日的摘要，更早的滚动删除（无需定时任务，写入时顺手清理）
KEEP_DAYS = 120


def _prune() -> None:
    """保留最近 KEEP_DAYS 个交易日，其余删除。"""
    try:
        keep = dates()[:KEEP_DAYS]
        for d in dates()[KEEP_DAYS:]:
            (_DIR / f"{d}.json").unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001 - 清理失败不影响主流程
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.theme_lines_history:23', exc, kind="degraded")


def _path(date: str) -> Path:
    return _DIR / f"{date}.json"


def save(date: str, lines: list[dict]) -> bool:
    """把当日概念线摘要落盘（同日只写一次）。"""
    if not date or not lines:
        return False
    p = _path(date)
    if p.exists():
        return False
    try:
        rows = []
        for ln in lines:
            if ln.get("kind") != "concept":
                continue
            rows.append({
                "line_id": ln.get("line_id"),
                "name": ln.get("name"),
                "concept": (ln.get("concept") or {}).get("name"),
                "chg": ln.get("chg"),
                "heat": ln.get("heat"),
                "limit_up_n": ln.get("limit_up_n"),
                "up_ratio": ln.get("up_ratio"),
                "primary": ln.get("primary"),
                "leader": (ln.get("leader") or {}).get("name"),
                "codes": [c for c in (ln.get("codes") or [])][:80],
                "n": len(ln.get("members") or []),
            })
        if not rows:
            return False
        _DIR.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"date": date, "lines": rows}, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(p)
        _prune()
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("[theme-lines-history] 落盘失败 %s: %s", date, exc)
        return False


def load(date: str) -> dict | None:
    p = _path(date)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def dates() -> list[str]:
    if not _DIR.exists():
        return []
    return sorted((p.stem for p in _DIR.glob("*.json")), reverse=True)


def previous_date(date: str) -> str | None:
    """严格早于 date 的最近一个有摘要的日期。"""
    for d in dates():
        if d < date:
            return d
    return None


def compare(date: str, prev: str | None = None) -> dict:
    """对比两个交易日的概念线：成员增减、涨幅与热度变化。"""
    cur = load(date)
    if not cur:
        return {"available": False, "date": date, "reason": "该日没有概念线摘要"}
    prev_date = prev or previous_date(date)
    old = load(prev_date) if prev_date else None

    cur_map = {row["concept"]: row for row in cur.get("lines") or []
               if row.get("concept") and row.get("primary")}
    old_map = {row["concept"]: row for row in (old or {}).get("lines") or []
               if row.get("concept") and row.get("primary")}

    out = []
    for name, row in cur_map.items():
        before = old_map.get(name)
        codes_now = set(row.get("codes") or [])
        codes_then = set(before.get("codes") or []) if before else set()
        # 成员变动比例：概念线突然换了一批票时，UI 应该能提醒。
        # **没有昨日基线时不计算**——分母为 0 会算出 18 这种假数（1800%）。
        if before and codes_then:
            turnover = len((codes_now - codes_then) | (codes_then - codes_now)) / len(codes_then)
            level = "major" if turnover >= 0.4 else ("minor" if turnover >= 0.15 else "stable")
        else:
            # **没有基线就是没有基线，不能填 0**。
            # 填 0 与「成员一个没换」在数值上无法区分：UI 靠 change_level==new
            # 还能分辨，但任何只看 turnover_rate 的消费者会把「今天没有可比基线」
            # 读成「完全稳定」——这正是「缺数据被伪装成正常」的典型。
            # 用 None 让"缺失"在接口上显式化（与项目 DATA_MISSING 铁律一致）。
            turnover = None
            level = "new"
        heat_d = (round((row.get("heat") or 0) - (before.get("heat") or 0), 2)
                  if before else None)
        jump = bool(heat_d is not None and abs(heat_d) >= 8.0)
        out.append({
            "concept": name,
            "turnover_rate": round(turnover, 3) if turnover is not None else None,
            "change_level": level,
            "heat_jump": jump,
            "name": row.get("name"),
            "chg": row.get("chg"),
            "heat": row.get("heat"),
            "chg_prev": (before or {}).get("chg"),
            "heat_prev": (before or {}).get("heat"),
            "heat_delta": (round((row.get("heat") or 0) - (before.get("heat") or 0), 2)
                           if before else None),
            "added": sorted(codes_now - codes_then),
            "removed": sorted(codes_then - codes_now),
            "n_now": row.get("n"),
            "n_prev": (before or {}).get("n"),
            "status": "new" if not before else (
                "grew" if len(codes_now) > len(codes_then)
                else "shrank" if len(codes_now) < len(codes_then) else "same"
            ),
        })
    out.sort(key=lambda x: -float(x.get("heat") or 0))
    gone = [n for n in old_map if n not in cur_map]
    return {
        "available": True,
        "date": date,
        "prev_date": prev_date,
        "lines": out,
        "disappeared": gone,
    }
