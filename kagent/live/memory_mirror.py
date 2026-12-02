"""历史记忆层：把过去几天的判断与验证结果变成**当前分析可用的参考**（D7-29）。

用户问题 3：盘中记录的都是孤立快照，「前后总是缺少逻辑性」，昨天的结论今天不参考。
本模块提供三件事：

1. **落盘 archive**：每个交易日收盘/每次状态变更，把判断卡摘要写入
   ``data/memory/judgement_history.jsonl``（只追加，符合 plan §0 硬边界 5）；
2. **统计 accuracy**：按主题（seq）统计历史命中情况——
   证伪率、采信率、平均置信度与实际命中率的偏差（校准）；
3. **注入 context**：产出「历史镜」文本，喂给 LLM prompt 与前端展示，
   让模型知道「上次类似形态后来怎么走的」「我们这个主题的判定准不准」。

设计约束：
- 只读历史，**不改变**当前规则引擎的任何判定；
- 统计样本不足时明确标注「样本不足」，不编造准确率；
- 全部纯 Python，不依赖外部服务。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

HISTORY_PATH = Path("data/memory/judgement_history.jsonl")
MAX_READ = 400          # 最多回看多少条记录
MIN_SAMPLES = 5         # 统计准确率所需的最少样本

# 主题名（用于历史镜的可读标签）
THEME_LABEL = {
    1: "主线方向",
    2: "情绪位置",
    3: "流动性",
    4: "大小盘风格",
    5: "板块轮动",
}


def _ensure_dir() -> None:
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)


def record(cards: list[dict], as_of: str, at: str | None = None) -> int:
    """把当前这批卡的状态追加写入历史（**只追加**，同一天同卡只记最终态）。

    :return: 实际写入的条数
    """
    _ensure_dir()
    stamp = at or datetime.now().isoformat(timespec="seconds")
    existing = set()
    for row in _read_all():
        existing.add((row.get("as_of"), row.get("card_id")))

    written = 0
    with HISTORY_PATH.open("a", encoding="utf-8") as fh:
        for c in cards:
            cid = c.get("id")
            if not cid:
                continue
            key = (as_of, cid)
            if key in existing:
                continue     # 同日同卡不重复记（只追加语义 + 幂等）
            row = {
                "as_of": as_of,
                "at": stamp,
                "card_id": cid,
                "seq": c.get("seq"),
                "theme": THEME_LABEL.get(int(c.get("seq") or 0), "其他"),
                "title": c.get("title"),
                "stance": c.get("stance"),
                "confidence": c.get("confidence"),
                "status": c.get("status"),
                "structure": (c.get("_structure") or None),
                "main_line": (c.get("concepts") or [])[:2],
            }
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            written += 1
    return written


def _read_all() -> list[dict]:
    if not HISTORY_PATH.exists():
        return []
    rows: list[dict] = []
    try:
        with HISTORY_PATH.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return rows[-MAX_READ:]


def accuracy() -> dict:
    """按主题统计历史判定准确率。

    - ``decided``：已出结论（CONFIRMED / FALSIFIED）的样本数；
    - ``confirmed_rate``：采信率；
    - ``calibration``：平均置信度 vs 实际采信率的偏差（负数=过度自信）。
    """
    rows = _read_all()
    by_seq: dict[int, dict] = {}
    for r in rows:
        try:
            seq = int(r.get("seq") or 0)
        except (TypeError, ValueError):
            continue
        if seq <= 0:
            continue
        slot = by_seq.setdefault(seq, {
            "seq": seq, "theme": THEME_LABEL.get(seq, f"J{seq}"),
            "total": 0, "confirmed": 0, "falsified": 0,
            "conf_sum": 0.0, "conf_n": 0,
        })
        slot["total"] += 1
        st = r.get("status")
        if st == "CONFIRMED":
            slot["confirmed"] += 1
        elif st == "FALSIFIED":
            slot["falsified"] += 1
        try:
            slot["conf_sum"] += float(r.get("confidence") or 0)
            slot["conf_n"] += 1
        except (TypeError, ValueError):
            pass

    out: dict[int, dict] = {}
    for seq, s in by_seq.items():
        decided = s["confirmed"] + s["falsified"]
        avg_conf = round(s["conf_sum"] / s["conf_n"], 3) if s["conf_n"] else None
        confirmed_rate = round(s["confirmed"] / decided, 3) if decided else None
        out[seq] = {
            "seq": seq,
            "theme": s["theme"],
            "total": s["total"],
            "decided": decided,
            "confirmed": s["confirmed"],
            "falsified": s["falsified"],
            "confirmed_rate": confirmed_rate,
            "avg_confidence": avg_conf,
            # 校准偏差：正=偏保守，负=过度自信
            "calibration": (round(confirmed_rate - avg_conf, 3)
                            if confirmed_rate is not None and avg_conf is not None else None),
            "sufficient": decided >= MIN_SAMPLES,
        }
    return out


def recent_lines(days: int = 3, limit: int = 8) -> list[dict]:
    """取最近若干天的**已出结论**记录（供「上次怎么走的」参考）。"""
    rows = [r for r in _read_all() if r.get("status") in ("CONFIRMED", "FALSIFIED")]
    if not rows:
        return []
    dates = sorted({r.get("as_of") for r in rows}, reverse=True)[:days]
    keep = [r for r in rows if r.get("as_of") in dates]
    return keep[-limit:]


def build_mirror(seq: int | None = None) -> dict:
    """生成「历史镜」：当前主题的历史表现 + 最近结论。

    :param seq: 当前卡的主题序号；给出时把该主题放在最前面
    :return: ``{accuracy, recent, notes, calibrated}``
    """
    acc = accuracy()
    recent = recent_lines()
    notes: list[str] = []

    focus = acc.get(seq) if seq else None
    if focus and focus["sufficient"]:
        notes.append(
            f"{focus['theme']}历史 {focus['decided']} 次判定中采信 {focus['confirmed']} 次"
            f"（{focus['confirmed_rate']:.0%}），平均置信度 {focus['avg_confidence']:.2f}，"
            + (f"偏{'保守' if (focus['calibration'] or 0) > 0.05 else '过度自信' if (focus['calibration'] or 0) < -0.05 else '校准良好'}"
               if focus["calibration"] is not None else "")
        )
    elif focus:
        notes.append(f"{focus['theme']}历史样本 {focus['total']} 条，不足 {MIN_SAMPLES} 条，暂不做准确率结论")

    for r in recent[-3:]:
        icon = "✅" if r.get("status") == "CONFIRMED" else "❌"
        notes.append(f"{icon} {r.get('as_of')} {r.get('theme')}：{r.get('title')}")

    return {
        "accuracy": acc,
        "recent": recent,
        "notes": notes,
        "calibrated": bool(focus and focus["sufficient"]),
        "samples": len(_read_all()),
    }


def mirror_prompt_text(seq: int | None = None) -> str:
    """把历史镜压成一段文本，供 LLM prompt 引用（事实表中标明不可改写）。"""
    m = build_mirror(seq)
    if not m["notes"]:
        return "（暂无历史记录，本次为首次判断）"
    return "\n".join(f"- {n}" for n in m["notes"])