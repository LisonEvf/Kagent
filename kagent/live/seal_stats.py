"""封板统计（seal_stats）：炸板率与首次封板时间的**纯函数**计算。

## 为什么需要这个模块

``rules/engine.py`` 的结构判定里有三条规则依赖「炸板率」：

- ``R_STRUCT_01 撤退``：``fail > 25%``
- ``R_STRUCT_02 情绪高潮``：``fail < 20%``
- ``R_STRUCT_06 混沌``：``fail >= 20%``

但 ``live/service.py`` 的 ``_snapshot_for_rules`` 读的是 ``breadth["fail_limit"]``，
而 ``breadth`` 里**从来没有算过这个键**——于是 ``fail_limit`` 恒为 0、炸板率恒为 0：

- 撤退永不命中；
- 情绪高潮的「炸板率 < 20%」恒真（等于这一维被删掉）；
- 混沌永不命中。

2026-12-11 实测：收盘涨停 61 家、触及涨停 92 家、炸板 31 家 → 真实炸板率 33.7%，
已越过 25% 撤退线，而系统内部读到的是 0。本模块把这段补上。

## 口径（必须在文档里写死，否则每个调用方算出来的都不一样）

个股层面（``classify_seal``）：

| 状态 | 条件 |
|---|---|
| ``SEALED`` | 最高价触及涨停价 **且** 收盘价 = 涨停价 |
| ``FAILED`` | 最高价触及涨停价 **但** 收盘价 < 涨停价（即「炸板」，含回封失败） |
| ``TOUCHED`` | 最高价触及、收盘是否封住无法判定（缺收盘价） |
| ``NONE`` | 全天没摸到涨停价 |

市场层面（``fail_rate``）：``FAILED / (SEALED + FAILED)``。

⚠️ 分母**只含触板样本**（SEALED + FAILED），不是「全部个股」，也不是
「涨停 + 大盘」这类混口径。这个比例回答的是「摸到板的票有多少没封住」，
与通达信/同花顺的「炸板率」同义。

## 为什么不用 ``stock_unusual`` 的「打开涨停」事件

``stock_unusual`` 确实有 ``封涨停板`` / ``打开涨停`` 类型，但它是**当日异动流水**：
一次 ``stock_unusual(market, count=0)`` 返回全市场 8000+ 条事件，按 code 过滤
要重建一次全表；而且收盘后它是当日快照，跨日回放拿不到历史。而「最高价是否
触及涨停价」在**日线快照里本来就精确可得**（``high`` vs ``涨停价``），
单次 O(n) 扫一遍，无需额外请求。所以这里走日线口径。

封板时间（``seal_time_from_minutes``）走分时：给定当日分钟收盘价序列，
返回**首次触及涨停价**的时间。它比「打开涨停」事件更稳（事件流会漏、会重），
代价是每只票一次 ``stock_tick_chart`` 请求——所以只对涨停股按需调用，
不做全市场扫描（见 ``theme_lines_source.refresh_seal_times``）。
"""

from __future__ import annotations

from typing import Iterable

# 个股封板状态
SEALED = "SEALED"
FAILED = "FAILED"
TOUCHED = "TOUCHED"
NONE = "NONE"

# 价格容差（元）：与 ``service._LIMIT_TOL`` 同口径（半分钱，吸收浮点误差）
_TOL = 0.005


def classify_seal(*, limit_up_price: float, high: float | None,
                  close: float | None) -> str:
    """单只票的封板状态。缺 ``high`` 时返回 ``NONE``（不猜）。

    :param limit_up_price: 该股当日涨停价（``service._limit_up_price`` 口径）。
    :param high: 当日最高价。
    :param close: 当日收盘价；缺失时返回 ``TOUCHED``（触板但封没封住未知）。
    """
    if not limit_up_price or limit_up_price <= 0:
        return NONE
    if high is None or high <= 0:
        return NONE
    if high < limit_up_price - _TOL:
        return NONE
    if close is None or close <= 0:
        return TOUCHED
    return SEALED if close >= limit_up_price - _TOL else FAILED


def summarize(rows: Iterable[dict]) -> dict:
    """统计一批个股的封板结果。

    :param rows: 每项需含 ``limit_up_price`` / ``high`` / ``close``。
    :return: ``{sealed, failed, touched_unknown, fail_limit, fail_rate, basis}``

    ``fail_limit`` 就是 ``FAILED`` 的家数——它正是 ``breadth["fail_limit"]``
    要填的值。
    """
    sealed = failed = unknown = 0
    for r in rows:
        st = classify_seal(
            limit_up_price=float(r.get("limit_up_price") or 0),
            high=r.get("high"),
            close=r.get("close"),
        )
        if st == SEALED:
            sealed += 1
        elif st == FAILED:
            failed += 1
        elif st == TOUCHED:
            unknown += 1
    denom = sealed + failed
    return {
        "sealed": sealed,
        "failed": failed,
        "touched_unknown": unknown,
        "fail_limit": failed,
        # 无触板样本时给 None 而不是 0：0% 炸板率是「极强」的证据，
        # 不能拿「没有样本」冒充它（缺数据与真零命中必须区分）。
        "fail_rate": round(failed / denom, 4) if denom > 0 else None,
        "basis": "touch_denom" if denom > 0 else "no_sample",
    }


def fail_rate(sealed: int, failed: int) -> float | None:
    """``failed / (sealed + failed)``；无样本返回 ``None``。"""
    denom = int(sealed) + int(failed)
    return round(int(failed) / denom, 4) if denom > 0 else None


# ---------------------------------------------------------------- 封板时间


def seal_time_from_minutes(points: list[dict], limit_up_price: float,
                           *, price_key: str = "price") -> str:
    """从当日分时里找**首次触及涨停价**的时刻，返回 ``HH:MM``；找不到返回 ``""``。

    :param points: ``stock_tick_chart`` 的返回（每项含 ``time`` 与 ``price``），
        必须**按时序升序**。分时价是当前价；只要某分钟价 = 涨停价，就说明那时封板。
    :param limit_up_price: 该股当日涨停价。
    :param price_key: 价格字段名（分时默认 ``price``；若传日线用 ``close``）。

    注意：这里取的是**首次触及**，不是「首次封住并持续到尾盘」。实战里
    「9:31 摸板后打开、11:00 再封」的票，首封时间应记 9:31（它定义了这只票
    在板块里被资金先选中的顺序），是否稳封由 ``classify_seal`` 的
    ``SEALED``/``FAILED`` 另行表达。两者是不同维度，不要混为一谈。
    """
    if not limit_up_price or limit_up_price <= 0:
        return ""
    for p in points or []:
        try:
            px = float(p.get(price_key) or 0)
        except (TypeError, ValueError):
            continue
        if px <= 0:
            continue
        if px >= limit_up_price - _TOL:
            t = str(p.get("time") or "")
            # 兼容 "09:31:00" 与 "09:31" 两种形态，只取 HH:MM
            return t[:5] if len(t) >= 5 else t
    return ""


__all__ = [
    "SEALED", "FAILED", "TOUCHED", "NONE",
    "classify_seal", "summarize", "fail_rate", "seal_time_from_minutes",
]