"""regime 因子的共享纯度量。

W2：同一个因子在 live 与历史数据集必须用同一个候选池、同一个分母。
这里只放不依赖 IO 的算法；调用方各自准备当天的行数据。
"""

from __future__ import annotations

from typing import Callable, Iterable, Sequence


def _num(v: object) -> float:
    try:
        return float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0


def trailing_limit_up_count(closes: Sequence[float],
                            is_limit: Callable[[float, float], bool], *,
                            cap: int | None = None) -> int:
    """从升序收盘价末尾数连续涨停天数（1 基、含最后一天）。

    W2：live 的 ``consecutive_limit_ups`` 与历史 ``streak_max`` 共用此计数循环；
    涨停价判定仍由各自传入的谓词提供（live 用 ``is_limit_up_close``，
    历史用 ``data.limit_rules.is_limit_up``），但「数几天」只有这一份实现。
    """
    if not closes or len(closes) < 2:
        return 0
    n = 0
    for i in range(len(closes) - 1, 0, -1):
        # 契约是 number 序列；传 dict 时必须抛错而不是悄悄当 0。
        prev, cur = float(closes[i - 1]), float(closes[i])
        if prev <= 0 or cur <= 0 or not is_limit(prev, cur):
            break
        n += 1
        if cap is not None and n >= cap:
            break
    return n


def dominance_from_rows(rows: Iterable[dict], *, top_gainers: int = 50,
                        top: int = 3, min_candidates: int = 5) -> float | None:
    """龙头集中度：成交额前 ``top`` 名 /（涨停池 ∪ 涨幅前 ``top_gainers``）。

    这是 live 与历史数据集共用的**唯一定义**（W2）。不再用全 A 成交额作分母：
    该分母下 ``DOMINANCE_STRUCT=0.35`` 的系统性不可达，和回测不可比。

    ``rows`` 的元素需有 ``code``、``chg``、``amount``（元）与 ``is_limit_up``。
    候选不足 ``min_candidates`` → ``None``（缺样本，不猜）。
    """
    dedup: dict[str, dict] = {}
    for r in rows or []:
        code = str(r.get("code") or "")
        if code:
            dedup[code] = r
    if not dedup:
        return None

    all_rows = list(dedup.values())
    # 与历史数据集此前口径一致：涨停池 + 当日涨幅前 N（有重复只算一次）。
    gainers = sorted(all_rows, key=lambda r: _num(r.get("chg")), reverse=True)[:top_gainers]
    candidates: dict[str, dict] = {}
    for r in all_rows:
        if r.get("is_limit_up"):
            candidates[str(r.get("code"))] = r
    for r in gainers:
        candidates.setdefault(str(r.get("code")), r)
    if len(candidates) < min_candidates:
        return None

    amounts = sorted((_num(r.get("amount")) for r in candidates.values()), reverse=True)
    total = sum(amounts)
    if total <= 0:
        return None
    return round(sum(amounts[:top]) / total, 4)


__all__ = ["dominance_from_rows", "trailing_limit_up_count"]
