"""市场状态因子取数（live 层）：把行情加工成 ``regime`` 需要的四个因子。

快照本身已经包含「集中度」与「龙头集中度」所需的原料；另外两个因子需要额外取数：

| 因子 | 取数 | 封顶 |
|---|---|---|
| ``persist_ratio`` | 概念板块日 K（今日涨幅前 40 个概念） | 40 次日 K |
| ``concentration`` | 热概念**真实成分股**（`board_members`）的涨停占比 | 3 个板块 × 1 次 |
| ``streak_max`` | 涨停股日 K 抽样（按成交额取前 24 只） | 24 次日 K |
| ``dominance`` | 无需取数（快照里的 leaders / breadth） | — |

## 三条取数原则

1. **封顶**：见上表，避免盘中窗口限流拖慢快照；
2. **失败给 ``None``**：任何一项取不到就标「不可用」，由 ``regime`` 降档，
   **绝不猜**；
3. **同交易日缓存**：板块日 K 与成分股当天不变，``collect_cached`` 按交易日
   只算一次（15 分钟兜底），盘中脉冲直接命中。

## 集中度口径（D8-06 修正）

初版用热概念 ``codes`` 做代理，分母又是 ``leaders``，等于恒得 100%（给结构市永久加分）。
现在改为：**分子的 codes 用热概念真实成分股**（``board_members`` 拿全，按当日涨停价判定），
**分母是全市场涨停股**。这样「今天涨停的票是不是挤在同一批概念里」才是一个真命题。
"""

from __future__ import annotations

import threading
import time

from kagent.live.service import MARKET, PERIOD, bare_code, market_of
from kagent.strategy.actionability import is_limit_up_close
from kagent.strategy.regime import PERSIST_DAYS, PERSIST_TOP_N, PERSIST_TOP_PCT

STREAK_SAMPLE = 24      # 连板高度抽样数（按成交额取前 N 只涨停股）
PERSIST_SAMPLE = 40     # 持续度抽样数（今日涨幅前 N 个概念取日 K）
CONCEPT_SAMPLE = 3      # 计算集中度时取前 N 个热概念的真实成分
PERSIST_LOCK_S = 900.0  # 同交易日重算间隔（兜底）

_LOCK = threading.RLock()
_CACHE: dict[str, dict] = {}
_PERSIST_LAST: dict[str, float] = {}


def _reset_for_tests() -> None:
    with _LOCK:
        _CACHE.clear()
        _PERSIST_LAST.clear()


# ---------------------------------------------------------------- 连板高度

def consecutive_limit_ups(bars: list[dict], code: str, name: str) -> int:
    """从日 K 数「连续涨停天数」（含今天）。``bars`` 升序（旧 → 新）。"""
    if len(bars) < 2:
        return 0
    streak = 0
    for i in range(len(bars) - 1, 0, -1):
        prev = float(bars[i - 1].get("c") or 0)
        cur = float(bars[i].get("c") or 0)
        if prev <= 0 or cur <= 0:
            break
        if is_limit_up_close(code, name, prev, cur):
            streak += 1
        else:
            break
    return streak


def max_streak(rows: list[dict], client, sample: int = STREAK_SAMPLE) -> int | None:
    """涨停池最高「连板口径」：0 = 无连板（全是首板），k = k+1 连板。

    只抽样成交额最大的 ``sample`` 只（梯队高度由前排决定，全量查询浪费配额）。
    """
    pool = sorted([r for r in rows if r.get("is_limit_up")],
                  key=lambda r: r.get("amount") or 0, reverse=True)[:sample]
    if not pool:
        return None
    best = 0
    got = 0
    for r in pool:
        code = bare_code(str(r["code"]))
        try:
            kl = client.stock_kline(market_of(code), code, PERIOD.DAILY, start=0, count=12)
        except Exception:  # noqa: BLE001 - 单只失败不影响整体
            continue
        got += 1
        bars = [{"c": float(k.get("close") or 0)} for k in reversed(list(kl or []))]
        best = max(best, consecutive_limit_ups(bars, code, str(r.get("name") or "")) - 1)
    return best if got else None


# ---------------------------------------------------------------- 持续度

def concept_persistence(snap: dict, client, top_n: int = PERSIST_TOP_N,
                        days: int = PERSIST_DAYS, sample: int = PERSIST_SAMPLE) -> float | None:
    """概念持续度：今日涨幅前 ``top_n`` 的板块，在过去 ``days+1`` 个交易日里
    进入当日前 ``PERSIST_TOP_PCT`` 的比例。

    口径：每个交易日把抽样的 ``sample`` 个概念按当日涨幅排序，前 20% 记「强」；
    统计今日前 ``top_n`` 概念被判强的次数 ÷ 总次数。
    """
    boards = []
    for c in (snap.get("concepts") or []):
        code = str(c.get("code") or "")
        if code:
            boards.append((code, str(c.get("name") or ""), float(c.get("chg") or 0.0)))
    if len(boards) < 10:
        return None
    boards.sort(key=lambda t: -t[2])
    sample_boards = boards[:sample]
    today_top = {b[0] for b in sample_boards[:top_n]}

    chg: dict[str, list[float]] = {}
    for code, _name, _chg in sample_boards:
        try:
            kl = client.stock_kline(MARKET.SH, code, PERIOD.DAILY, start=0,
                                    count=max(days + 2, 7))
        except Exception:  # noqa: BLE001
            continue
        ks = list(reversed(list(kl or [])))
        if len(ks) < days + 1:
            continue
        series = []
        for i in range(1, len(ks)):
            p0 = float(ks[i - 1].get("close") or 0)
            p1 = float(ks[i].get("close") or 0)
            series.append((p1 / p0 - 1) * 100 if p0 else 0.0)
        chg[code] = series
    if len(chg) < 10:
        return None

    ndays = min(len(v) for v in chg.values())
    hits = total = 0
    for d in range(max(0, ndays - days - 1), ndays):
        ranked = sorted(chg.items(), key=lambda kv: -kv[1][d])
        cut = max(1, int(len(ranked) * PERSIST_TOP_PCT))
        strong = {code for code, _ in ranked[:cut]}
        for code in today_top:
            if code not in chg:
                continue
            total += 1
            if code in strong:
                hits += 1
    if total == 0:
        return None
    return round(hits / total, 3)


# ---------------------------------------------------------------- 集中度（真实成分）

def _member_is_limit_up(row: dict) -> bool:
    code = bare_code(str(row.get("code") or ""))
    name = str(row.get("name") or "")
    pre = float(row.get("pre_close") or 0)
    close = float(row.get("close") or 0)
    if pre <= 0 or close <= 0:
        return False
    return is_limit_up_close(code, name, pre, close)


def concept_concentration(snap: dict, svc, limit_up_codes: list[str],
                          sample: int = CONCEPT_SAMPLE) -> tuple[float | None, str]:
    """涨停概念集中度：全市场涨停股中，落在「前 N 大热概念真实成分」里的比例。

    分子来自 ``svc.board_members``（真实成分），分母是全市场涨停股。
    任何一次取数失败 → 返回 ``None``（不猜、不用代理口径糊弄）。

    :return: ``(比例, 口径说明)``。口径说明会写进 regime 的证据里，
        因为「热概念并集」本身是重叠概念，比例高不代表单一主线。
    """
    if svc is None or not limit_up_codes:
        return None, ""
    hot = (snap.get("hot_concepts") or [])[:sample]
    union: set[str] = set()
    got = 0
    names: list[str] = []
    for h in hot:
        code = h.get("code")
        if not code:
            continue
        try:
            members = svc.board_members(code, count=2000) or []
        except Exception:  # noqa: BLE001
            continue
        if not members:
            continue
        got += 1
        names.append(str(h.get("name") or code))
        union.update(bare_code(str(m.get("code"))) for m in members if _member_is_limit_up(m))
    if got == 0:
        return None, ""
    hits = sum(1 for c in limit_up_codes if c in union)
    basis = ("口径：前 %d 个热概念的成分股并集（概念本身高度重叠，"
             "该比例高≠单一主线；真正的单一性看持续度因子）" % got)
    if names:
        basis = f"口径：{'/'.join(names[:3])} 的成分股并集（概念重叠，比例高≠单一主线）"
    return round(hits / max(1, len(limit_up_codes)), 3), basis


# ---------------------------------------------------------------- 龙头集中度

def dominance(snap: dict, rows: list[dict] | None = None) -> float | None:
    """龙头集中度：前 3 名龙头成交额 ÷ 全 A 成交额。"""
    leaders = sorted((snap.get("leaders") or []), key=lambda r: r.get("amount_yi") or 0,
                     reverse=True)[:3]
    if not leaders:
        return None
    top = sum(float(r.get("amount_yi") or 0) for r in leaders)
    total = float((snap.get("breadth") or {}).get("amount_yi") or 0)
    if total <= 0 and rows:
        total = sum(float(r.get("amount_yi") or 0) for r in rows)
    if total <= 0:
        return None
    return round(top / total, 4)


# ---------------------------------------------------------------- 汇总

def collect(snap: dict, rows: list[dict], client, svc=None, *, refresh: bool = False,
            light: bool = False) -> dict:
    """取齐四个因子。

    :param light: 只算「便宜」的因子（集中度的成分股 + 龙头），跳过概念日 K 与
        连板抽样。增量接口（/playbook、/history）用 light=True，避免每次翻页都查日 K。
    """
    as_of = str(snap.get("as_of") or "")
    key = f"{as_of}|{'light' if light else 'full'}"
    with _LOCK:
        if not refresh and as_of and key in _CACHE:
            return _CACHE[key]

    limit_up_codes = [bare_code(str(r["code"])) for r in (rows or []) if r.get("is_limit_up")]
    out: dict = {"as_of": as_of, "light": light}
    try:
        out["concentration"], out["concentration_basis"] = concept_concentration(
            snap, svc, limit_up_codes)
    except Exception:  # noqa: BLE001
        out["concentration"], out["concentration_basis"] = None, ""
    out["dominance"] = dominance(snap, rows)
    out["persist_ratio"] = None
    out["streak_max"] = None
    if not light:
        try:
            out["persist_ratio"] = concept_persistence(snap, client)
        except Exception:  # noqa: BLE001
            out["persist_ratio"] = None
        try:
            out["streak_max"] = max_streak(rows, client)
        except Exception:  # noqa: BLE001
            out["streak_max"] = None
    out["available"] = [k for k in ("persist_ratio", "concentration", "streak_max", "dominance")
                        if out.get(k) is not None]

    with _LOCK:
        if as_of:
            _CACHE[key] = out
            _PERSIST_LAST[key] = time.time()
    return out


def collect_cached(snap: dict, rows: list[dict], client, svc=None,
                   now: float | None = None, light: bool = False) -> dict:
    """带「同交易日限流」的 ``collect``（概念日 K / 连板抽样每天重算一次）。"""
    as_of = str(snap.get("as_of") or "")
    key = f"{as_of}|{'light' if light else 'full'}"
    now = time.time() if now is None else now
    with _LOCK:
        cached = _CACHE.get(key)
        last = _PERSIST_LAST.get(key, 0.0)
        if cached is not None and now - last < PERSIST_LOCK_S:
            return cached
    return collect(snap, rows, client, svc, refresh=True, light=light)