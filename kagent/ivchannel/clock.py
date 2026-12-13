"""区间时钟（融合方案 A1）：把 `HH:MM` 映射到评估区间与边界。

为什么不复用 ``session_phase``：Kagent 的阶段是**粗粒度枚举**
（AUCTION / OPEN_VERIFY / INTRADAY_MONITOR / T_WINDOW / CLOSE_JOURNAL），
一个 ``INTRADAY_MONITOR`` 横跨 M1/M2/A1/A2/A3 **五个**评估区间，是 1:5 关系。
两者同名不同义，**禁止互相赋值**（融合方案 C2）。

本模块的区间表**唯一来源**是 scanner 的 ``config/scanner.yaml``：
``scanner_core.config.load_interval_table()``。这里只做时间索引，不重抄表。

约定（与 scanner docs/01 §3.2 一致）：

- 区间 i 的分钟集合 = ``[start, end)``，左闭右开；
- 区间代码 -> 下标由 scanner 配置决定（PRE=0 … A3=8，POST=9）；
- ``POST`` 是**逻辑段**（``produces_bars: false``），它不产生任何 Bar，
  也不产生**区间边界事件**，只提供「收盘终裁」的时间点；
- ``PRE``（集合竞价 09:15–09:30）有边界，但它的量能规则默认排除撮合量。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime, time
from pathlib import Path

# ── scanner 区间表来源 ────────────────────────────────────────────
# 候选顺序：环境变量 → 同级目录 ../opentdx/scanner → ~/opentdx/scanner。
# 与 kagent/live/openkph_source.py 的「路径加载」做法保持一致：
# 不把某个人的绝对路径写死，换机器只改 SCANNER_SRC。
def _ensure_scanner_importable() -> None:
    if "scanner_core" in sys.modules:
        return
    import os

    env = os.environ.get("SCANNER_SRC")
    root = Path(__file__).resolve().parents[2]  # …/Kagent
    candidates = [
        Path(env) if env else None,
        root.parent / "opentdx" / "scanner",
        Path.home() / "opentdx" / "scanner",
    ]
    for cand in candidates:
        if cand and (cand / "scanner_core" / "config.py").exists():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            return
    raise ImportError(
        "找不到 scanner 区间表（scanner_core）。设 SCANNER_SRC=「…/opentdx/scanner」后重试。"
    )


_ensure_scanner_importable()

from scanner_core.config import (  # noqa: E402
    SubSegment,
    load_interval_table,
    load_sub_segments,
)

# 不产生**区间向量**的段，因此不出扫描边界。
#
# - ``POST``：``produces_bars: false``，收盘终裁用，不产生 Bar；
# - ``PRE``（09:15–09:30 集合竞价）：虽然 scanner 配置**没有**给它
#   ``produces_bars: false``，但分钟网格只有 ``09:30–11:30 + 13:00–15:00``
#   （见 ``scanner_core.bars.TOTAL_MINUTES``），竞价时段**不在网格里**，
#   ``interval_slices()`` 也明确「只含行情段（跳过 PRE/POST）」。
#
# 所以对 PRE 调扫描只会在 ``features_for_interval`` 里得到 ``KeyError: 'PRE'``
# ——2026-12-13 跑产线时实测到这条失败，每天首个边界都报 error。
# 竞价的信息走的是竞价面板（``/api/v2/auction``）与 ``chip_intraday``，
# 不需要在这里再算一次区间向量。
NO_VECTOR_CODES = frozenset({"PRE", "POST"})

# 兼容旧名：此前只排除了 POST
LOGIC_ONLY_CODES = NO_VECTOR_CODES


@dataclass(frozen=True)
class Iv:
    """一个评估区间（不可变，与 scanner 配置一一对应）。"""

    idx: int
    code: str
    start: time
    end: time

    @property
    def minutes(self) -> int:
        return _min_of(self.end) - _min_of(self.start)

    @property
    def is_logic_only(self) -> bool:
        """True = 不产生区间向量（PRE / POST），不出扫描边界。"""
        return self.code in NO_VECTOR_CODES


def _min_of(t: time) -> int:
    return t.hour * 60 + t.minute


class IvClock:
    """区间时钟。构造时从 scanner 配置加载区间表与子段表（只读）。"""

    def __init__(
        self,
        intervals: list[Iv] | None = None,
        subs: list[SubSegment] | None = None,
    ) -> None:
        if intervals is None:
            intervals = [
                Iv(r.idx, r.code, r.start, r.end) for r in load_interval_table()
            ]
        self.intervals: list[Iv] = list(intervals)
        self._by_code = {iv.code: iv for iv in self.intervals}
        self._subs: list[SubSegment] = list(subs if subs is not None else load_sub_segments())
        self._validate()

    # ── 校验 ──────────────────────────────────────────────
    def _validate(self) -> None:
        idxs = [iv.idx for iv in self.intervals]
        if idxs != list(range(len(self.intervals))):
            raise ValueError(f"区间 idx 必须从 0 连续：{idxs}")
        for iv in self.intervals:
            if _min_of(iv.end) <= _min_of(iv.start):
                raise ValueError(f"区间 {iv.code} 的 end 必须晚于 start")
        for sub in self._subs:
            iv = self._by_code.get(sub.interval)
            if iv is None:
                raise ValueError(f"子段 {sub.code} 引用了不存在的区间 {sub.interval}")
            if not (_min_of(iv.start) <= _min_of(sub.start) < _min_of(sub.end) <= _min_of(iv.end)):
                raise ValueError(f"子段 {sub.code} 必须完整落在区间 {iv.code} 内")

    # ── 查询 ──────────────────────────────────────────────
    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(iv.code for iv in self.intervals)

    def by_code(self, code: str) -> Iv:
        iv = self._by_code.get(code)
        if iv is None:
            raise KeyError(f"不存在的区间代码：{code}（合法值 {self.codes}）")
        return iv

    def by_idx(self, idx: int) -> Iv:
        for iv in self.intervals:
            if iv.idx == idx:
                return iv
        raise KeyError(f"不存在的区间下标：{idx}")

    def interval_at(self, minute_label: str) -> Iv | None:
        """`HH:MM` 落在哪个区间；返回 None 表示落在午休/盘后等无区间时段。"""
        m = _min_of(_parse_hhmm(minute_label))
        for iv in self.intervals:
            if _min_of(iv.start) <= m < _min_of(iv.end):
                return iv
        return None

    def sub_at(self, minute_label: str) -> SubSegment | None:
        """`HH:MM` 是否落在机制突变子段内（如收盘集合竞价 14:57–15:00）。"""
        m = _min_of(_parse_hhmm(minute_label))
        for sub in self._subs:
            if _min_of(sub.start) <= m < _min_of(sub.end):
                return sub
        return None

    def is_boundary(self, dt: datetime) -> tuple[str, bool] | None:
        """时刻 ``dt`` 是否恰好落在某个区间的右端（边界）。

        返回 ``(区间代码, 是否逻辑段)``；不是边界则返回 None。
        秒数必须为 0 —— 边界只认精确的整分时刻，避免抖动误判。
        """
        if dt.second != 0 or dt.microsecond != 0:
            return None
        m = dt.hour * 60 + dt.minute
        for iv in self.intervals:
            if _min_of(iv.end) == m:
                return iv.code, iv.is_logic_only
        return None

    def boundary_jobs(self) -> list[tuple[int, int, str]]:
        """当天需要触发的边界列表：``[(hour, minute, code), ...]``。

        用于 ``scheduler.JobSpec.intraday_boundaries``。**排除逻辑段 POST**：
        它不产生 Bar，跑扫描没有意义。
        """
        out: list[tuple[int, int, str]] = []
        for iv in self.intervals:
            if iv.is_logic_only:
                continue
            out.append((iv.end.hour, iv.end.minute, iv.code))
        return out

    def intervals_between(self, a: str, b: str) -> list[Iv]:
        """``(a, b]`` 之间的区间（按 idx 顺序）。用于「上次跑到哪、这次要补哪些」。"""
        lo = _min_of(_parse_hhmm(a))
        hi = _min_of(_parse_hhmm(b))
        return [iv for iv in self.intervals if lo < _min_of(iv.end) <= hi and not iv.is_logic_only]


def _parse_hhmm(s: str) -> time:
    h, m = s.split(":")[:2]
    return time(int(h), int(m))


_DEFAULT: IvClock | None = None


def default_clock() -> IvClock:
    """进程级单例（区间表只在启动时读一次）。"""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = IvClock()
    return _DEFAULT
