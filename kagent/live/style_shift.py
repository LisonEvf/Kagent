"""风格切换（StyleShift）：及时发现主线换人和新机会。

## 为什么需要它

用户反馈「对盘中风格发生切换仍然很迟钝」。旧实现的 `rotation` 只看
**概念涨幅排名**，于是：

- 只能告诉你"现在谁涨得多"，不能说"**换人了**"；
- 没有判据，全靠人盯，等发现时往往已经错过开盘后的黄金 30 分钟；
- 没有时间节点，不知道"什么时候该确认"。

## 判据（三条同时成立才算切换）

```
① 旧主线退位：原主线连续 2 个脉冲跌出前 5
② 新线接棒：新题材连续 2 个脉冲进入前 3
③ 新线够硬：稳定性 ≥ 0.6（不是靠一天凑巧同涨的噪声线）
```

**为什么要"连续 2 个脉冲"而不是一次**：盘中排名抖动非常频繁，
单次跨越几乎天天发生；连续两次才够格叫"切换"，否则会被噪声牵着走。

## 时间节点

切换确认后给出**下一确认窗口**，而不是含糊的"持续关注"：

| 时段 | 下一确认点 |
|---|---|
| 开盘 30 分钟内 | 当前时刻 + 10 分钟（切换最频繁、也最有价值） |
| 盘中其他时段 | 当前时刻 + 20 分钟 |
| 接近收盘 | 次日 09:25 竞价（今天已无操作空间） |
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

# 判据阈值（三条同时成立）
OUT_OF_TOP = 5        # 旧主线"跌出前 5"算退位
INTO_TOP = 3          # 新线"进入前 3"算接棒
NEED_STREAK = 2       # 需要连续 2 个脉冲
MIN_STABILITY = 0.60  # 新线稳定性门槛

# 历史排名留存（用于判断"连续 N 个脉冲"）
MAX_SNAPSHOTS = 12


@dataclass
class ShiftResult:
    """一次切换判定结果。"""

    shifted: bool
    from_lines: list[str] = field(default_factory=list)   # 退位的旧主线名
    to_lines: list[str] = field(default_factory=list)     # 接棒的新线名
    reasons: list[str] = field(default_factory=list)      # 逐条判据的命中情况
    next_check: str = ""                                  # 下一确认时间
    severity: str = ""                                    # high / medium / low
    suggestion: str = ""                                  # 该做什么

    def to_dict(self) -> dict[str, Any]:
        return {
            "shifted": self.shifted,
            "from": self.from_lines,
            "to": self.to_lines,
            "reasons": self.reasons,
            "next_check": self.next_check,
            "severity": self.severity,
            "suggestion": self.suggestion,
        }


def _rank_of(history: list[list[str]], name: str) -> list[int]:
    """某个题材名在历史快照里的排名（1-based，没出现记 999）。"""
    out: list[int] = []
    for snap in history:
        try:
            out.append(snap.index(name) + 1)
        except ValueError:
            out.append(999)
    return out


def detect_shift(
    history: list[list[str]],
    line_stability: dict[str, float],
    *,
    now: datetime | None = None,
) -> ShiftResult:
    """检测风格切换。``history`` 是**按时间升序**的题材线排名快照。

    :param history: 每次快照是一个题材名列表（按强度降序）
    :param line_stability: 题材名 → 稳定性分（来自 theme_lines.compute_stability）
    """
    now = now or datetime.now()
    if len(history) < NEED_STREAK + 1:
        return ShiftResult(shifted=False,
                           reasons=[f"快照不足（需 ≥{NEED_STREAK + 1} 次，当前 {len(history)} 次）"])

    cur = history[-1]
    prev = history[-2]

    # 新线：当前进前 3，且上一次也进前 3（连续 2 个脉冲）
    # ⚠️ 必须**先**判 `n in prev` 再 `.index(n)`。原先把 `n in prev` 写在
    # `.index()` 之后当第二个过滤条件，Python 不会短路掉前一个表达式的求值：
    # 只要 cur 新增一条线（prev 的前 3 里有、当前已掉出），它前面两项都满足
    # `prev.index(n)+1 <= INTO_TOP`，就会轮到这条新线求值 → ValueError
    # "'X · A·B' is not in list"，整个 theme_lines 块降级为 available=False。
    # 实测 2026-12-14 盘中连续 82 次构建全部栽在这里。
    new_lines = [n for n in cur[:INTO_TOP]
                 if n in prev and prev.index(n) + 1 <= INTO_TOP] if cur else []
    # 旧主线：曾经进入过前 3（历史任意时刻），但**最近 2 次**都跌出前 5
    #
    # ⚠️ 曾经写成 `history[:-2]` —— 那会在"切换刚好发生在最近两次"时取不到
    # 旧主线的头部记录（它恰恰是在更早的快照里当过前 3），于是永远判不出切换。
    # 正确口径是：在**全部历史**里找曾经领先过的题材，再看它最近 2 次的位置。
    old_lines: list[str] = []
    ever_top = dict.fromkeys(n for snap in history for n in snap[:INTO_TOP])
    for name in ever_top:
        ranks = _rank_of(history[-NEED_STREAK:], name)
        if ranks and all(r > OUT_OF_TOP for r in ranks):
            # 注意：**不能**用 `name in new_lines` 排除。旧主线跌出前 5 之后，
            # 它当然不在新的前 3 里；而 new_lines 收录的是"当前前 3"，
            # 两者天然不相交。早先在这里多写了一个排除，导致永远判不出切换。
            old_lines.append(name)

    reasons: list[str] = []
    if old_lines:
        reasons.append(f"旧主线退位：{'、'.join(old_lines)} 连续 {NEED_STREAK} 个脉冲跌出前 {OUT_OF_TOP}")
    if new_lines:
        reasons.append(f"新线接棒：{'、'.join(new_lines)} 连续 {NEED_STREAK} 个脉冲进入前 {INTO_TOP}")

    # 稳定性过滤：只留够硬的线
    hard = [n for n in new_lines if line_stability.get(n, 0.0) >= MIN_STABILITY]
    soft = [n for n in new_lines if n not in hard]
    if soft:
        reasons.append(f"剔除不稳定新线：{'、'.join(soft)}（稳定性 < {MIN_STABILITY}）")

    shifted = bool(old_lines and hard)
    if not shifted:
        reasons.append("未构成切换（需同时满足：旧主线退位 + 新线接棒 + 新线稳定）")

    # 严重度：旧主线完全消失 → high；只是排名下滑 → medium
    severity = ""
    if shifted:
        gone = all(_rank_of([cur], n)[0] > OUT_OF_TOP for n in old_lines)
        severity = "high" if gone else "medium"

    return ShiftResult(
        shifted=shifted,
        from_lines=old_lines,
        to_lines=hard,
        reasons=reasons,
        next_check=next_check_time(now),
        severity=severity,
        suggestion=(f"关注 {'、'.join(hard)} 的龙头；旧线（{'、'.join(old_lines)}）"
                    "只做持仓处理，不加新仓" if shifted else ""),
    )


def next_check_time(now: datetime) -> str:
    """切换后的**下一个确认时间点**（明确到分钟，不给含糊的"持续关注"）。"""
    t = now.time()
    h, m = t.hour, t.minute
    # 收盘前 40 分钟内：今天已无操作空间，指向次日竞价
    if (h == 14 and m >= 20) or h >= 15:
        return "次日 09:25 竞价"
    # 开盘 30 分钟内切换最频繁、也最有价值 → 10 分钟后确认
    if (h == 9 and m >= 30) or (h == 10 and m < 0):
        nxt = now + timedelta(minutes=10)
        return f"{nxt:%H:%M}（开盘窗口，10 分钟后再看）"
    nxt = now + timedelta(minutes=20)
    if (nxt.hour == 11 and nxt.minute > 30) or (nxt.hour == 12):
        return "13:05（午后开盘确认）"
    return f"{nxt:%H:%M}"


def rank_history(history: list[list[str]]) -> list[list[str]]:
    """把"题材线列表"压成"题材名排名"（去掉 id，便于跨快照比较）。"""
    return [[str(x) for x in snap] for snap in history[-MAX_SNAPSHOTS:]]


__all__ = [
    "MAX_SNAPSHOTS",
    "MIN_STABILITY",
    "NEED_STREAK",
    "ShiftResult",
    "detect_shift",
    "next_check_time",
    "rank_history",
]