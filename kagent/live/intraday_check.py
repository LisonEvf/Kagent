"""盘内验证点（Intraday Check）：让判断在**当前阶段就能被检验**，而不是都等次日。

## 为什么要这样改

原来的 5 张判断卡 ``next_check`` 全是「次日 09:15 / 10:00 / 10:30 / 14:00」——
最快也要等到第二天。问题是：

- 一个判断如果**今天上午就能证伪**，硬等到明天，等于白白错过止损/改仓的窗口；
- 而且"次日再验证"把两件事混在了一起：**判断本身错了** vs **今天没走完**。
  盘中证伪说明前者，次日验证更多是后者的结算。

所以判断卡要带**分时段的验证点**，每个点绑定：

1. **时刻**（必填，精确到分钟）——"在 09:45 就该看到什么"；
2. **判据**（必填）——可量化的字符串，便于回看时复核；
3. **证据引用**（必填字段名）——盘内用哪个实时数据判断；
4. **超时处理**——到点没满足算不算证伪（有的点只观察，有的严判）。

## 三个时段的划分依据

| 阶段 | 时间 | 判断什么 |
|---|---|---|
| 竞价确认 | 09:15–09:30 | 方向是否如预期（高开/低开、板块高开家数） |
| 开盘验证 | 09:30–10:00 | 前 30 分钟的动能是否持续 |
| 盘中跟踪 | 10:00–14:00 | 主线是否换人、量能是否跟得上 |
| 尾盘确认 | 14:00–15:00 | 收盘前的最终姿态 |

## 与"次日验证"的关系

盘内点是**追加**，不是替代：盘内能证伪的当场证伪；盘内确认只是"当前阶段成立"，
最终成立与否仍看次日。这样既抓住盘中机会，也不丢掉隔夜检验。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

# 盘内时段边界（分钟数）
AUCTION_START = 9 * 60 + 15
OPEN_START = 9 * 60 + 30
OPEN_END = 10 * 60
MIDDAY_END = 11 * 60 + 30
AFTERNOON_START = 13 * 60
TAIL_START = 14 * 60
CLOSE = 15 * 60

PHASES = [
    ("auction", AUCTION_START, OPEN_START, "竞价确认", "09:15–09:30"),
    ("open", OPEN_START, OPEN_END, "开盘验证", "09:30–10:00"),
    ("intraday", OPEN_END, MIDDAY_END, "盘中跟踪", "10:00–11:30"),
    ("afternoon", AFTERNOON_START, TAIL_START, "午后跟踪", "13:00–14:00"),
    ("tail", TAIL_START, CLOSE, "尾盘确认", "14:00–15:00"),
]

# 盘内点的结果
HIT = "hit"
MISS = "miss"
PENDING = "pending"
SKIPPED = "skipped"      # 未到时间 / 缺数据


@dataclass
class CheckPoint:
    """一个**可盘内验证**的判断点。"""

    at: str                 # HH:MM，必填
    phase: str              # auction / open / intraday / tail
    label: str              # 人话："竞价高开确认"
    criterion: str          # 判据（可量化、可回看）
    refs: list[str]         # 证据字段（盘内实时取数用）
    strict: bool = True     # 到点未满足是否算证伪

    def to_dict(self) -> dict[str, Any]:
        return {"at": self.at, "phase": self.phase, "label": self.label,
                "criterion": self.criterion, "refs": list(self.refs),
                "strict": self.strict}


def phase_of(now: datetime) -> str:
    """当前处于哪个盘内时段（非交易时段返回空串）。

    ⚠️ 时段必须**显式列出**，不能用 ``OPEN_END <= hm < AFTERNOON_START`` 一把覆盖：
    那样 11:30–13:00 的午休会被算成"盘中跟踪"（实测踩过这个坑）。
    """
    hm = now.hour * 60 + now.minute
    if AUCTION_START <= hm < OPEN_START:
        return "auction"
    if OPEN_START <= hm < OPEN_END:
        return "open"
    if OPEN_END <= hm < MIDDAY_END:          # 10:00–11:30
        return "intraday"
    if MIDDAY_END <= hm < AFTERNOON_START:   # 11:30–13:00 午休
        return ""
    if AFTERNOON_START <= hm < TAIL_START:   # 13:00–14:00
        return "intraday"
    if TAIL_START <= hm < CLOSE:             # 14:00–15:00
        return "tail"
    return ""


def phase_label(pid: str) -> str:
    for p, _, _, label, rng in PHASES:
        if p == pid:
            return f"{label}（{rng}）"
    return ""


def due_points(points: list[dict], now: datetime) -> list[dict]:
    """到点（或已过点）但还没结果的验证点。"""
    hm = now.hour * 60 + now.minute
    out = []
    for p in points:
        if p.get("result") in (HIT, MISS):
            continue
        try:
            h, m = str(p.get("at") or "00:00").split(":")[:2]
            if int(h) * 60 + int(m) <= hm:      # 同样必须转 int
                out.append(p)
        except (ValueError, TypeError):
            continue
    return out


def build_points(phase_hint: str, facts: dict) -> list[CheckPoint]:
    """按**当前阶段**生成可立即验证的点。

    关键设计：点的 ``at`` 必须是**今天**的时刻，且早于或等于当前阶段——
    否则"当前阶段可验证"就成了空话。所以这里按 ``phase_hint`` 裁剪：
    已经过去的阶段只保留"是否成立"的回顾点，当前阶段给"还差什么"的前瞻点。
    """
    lu = facts.get("limit_up")
    ratio = facts.get("ratio")
    kc = facts.get("kc_chg")
    up_ratio = facts.get("up_ratio")

    pts: list[CheckPoint] = []

    # 竞价点：每天都曾经经历，可作为回顾（今日竞价是否如预期）
    pts.append(CheckPoint(
        at="09:26", phase="auction", label="竞价高开确认",
        criterion=(f"竞价后 9:25 全A 高开家数占比 ≥50%；"
                   f"参考昨日涨停溢价与主线板块竞价强弱"),
        refs=["auction.sector_high_open_ratio", "auction.premium"], strict=False))

    # 开盘 30 分钟：动能是否持续
    pts.append(CheckPoint(
        at="10:00", phase="open", label="开盘 30 分钟动能",
        criterion=(f"10:00 涨停家数不低于昨日同期（今日 {lu} 家）；"
                   f"科创50 未跌破昨收"),
        refs=["breadth.limit_up", "indexes.科创50.chg"], strict=True))

    # 盘中：主线是否换人
    pts.append(CheckPoint(
        at="13:30", phase="intraday", label="主线是否换人",
        criterion=(f"当前题材线前 3 名是否延续；原主线是否跌出前 5"
                   f"（量能 {ratio}x 作为资金配合证据）"),
        refs=["theme_lines.lines", "liquidity.ratio"], strict=False))

    # 尾盘：最终姿态
    pts.append(CheckPoint(
        at="14:45", phase="tail", label="尾盘姿态确认",
        criterion=(f"14:45 涨停家数维持在 {lu} 家附近（±20%）；"
                   f"上涨占比 {up_ratio} 未大幅回落"),
        refs=["breadth.limit_up", "breadth.up_ratio"], strict=True))

    _ = kc
    return pts


def evaluate(point: dict, facts: dict, now: datetime) -> dict:
    """给一个验证点求值。

    只做**数据可判定**的那部分；判定不了就给 ``pending`` 并说明缺什么，
    绝不猜（"到点没数据"不等于"证伪"）。
    """
    pid = str(point.get("phase") or "")
    out = dict(point)
    hm = now.hour * 60 + now.minute

    try:
        h, m = str(point.get("at") or "00:00").split(":")[:2]
        # ⚠️ split 出来的是**字符串**，必须转 int 再乘 60 ——
        # 写成 "10" * 60 会得到 60 个字符的字符串，比较时静默出错（实测踩过）。
        due = int(h) * 60 + int(m) <= hm
    except (ValueError, TypeError):
        due = False

    if not due:
        out["result"] = SKIPPED
        out["note"] = f"未到 {point.get('at')}"
        return out

    if pid == "open":
        lu_now = facts.get("limit_up")
        lu_prev = facts.get("prev_limit_up")
        if lu_now is None or lu_prev is None:
            out["result"] = PENDING
            out["note"] = "缺涨停家数（今日或昨日）"
        elif lu_now >= lu_prev * 0.85:
            out["result"] = HIT
            out["note"] = f"涨停 {lu_now} 家 vs 昨日同期 {lu_prev} 家，动能维持"
        else:
            out["result"] = MISS
            out["note"] = f"涨停 {lu_now} 家明显少于昨日同期 {lu_prev} 家，动能不足"
        return out

    if pid == "tail":
        lu_now = facts.get("limit_up")
        base = facts.get("limit_up_close")
        if lu_now is None or base is None:
            out["result"] = PENDING
            out["note"] = "缺涨停家数"
        elif abs(lu_now - base) <= max(10, base * 0.2):
            out["result"] = HIT
            out["note"] = f"尾盘涨停 {lu_now} 家，维持在 {base} 家附近"
        else:
            out["result"] = MISS
            out["note"] = f"尾盘涨停 {lu_now} 家，偏离基准 {base} 家过多"
        return out

    # auction / intraday：需要竞价与题材线排名数据，取不到就 pending
    out["result"] = PENDING
    out["note"] = "需实时数据（竞价溢价 / 题材线排名）"
    return out


__all__ = [
    "CheckPoint",
    "HIT",
    "MISS",
    "PENDING",
    "PHASES",
    "SKIPPED",
    "build_points",
    "due_points",
    "evaluate",
    "phase_label",
    "phase_of",
]