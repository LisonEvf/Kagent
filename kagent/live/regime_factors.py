"""市场状态因子取数（live 层）：把行情加工成 ``regime`` 需要的四个因子。

快照本身已经包含「集中度」与「龙头集中度」所需的原料；另外两个因子需要额外取数：

| 因子 | 取数 | 封顶 |
|---|---|---|
| ``persist_ratio`` | 概念板块日 K（今日涨幅前 40 个概念） | 40 次日 K |
| ``concentration`` | 热概念**真实成分股**（`board_members`）的涨停占比 | 3 个板块 × 1 次 |
| ``streak_max`` | 涨停股日 K，**全量扫描涨停池**（1 基实际连板数 + 覆盖率） | 涨停池数量 |
| ``dominance`` | 无需取数；从快照 ``_rows`` 的「涨停池 ∪ 涨幅前50」算 | — |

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

# 连板高度：默认全量扫描涨停池（日 K 走 opentdx 缓存）。
# 曾经是"按成交额取前 24 只"——那会系统性低估连板（高连板股往往不是成交额榜前列），
# 实测把「8天5板」算成「全是首板」。如需在弱网/极端行情下降级，可显式传 sample。
STREAK_SAMPLE: int | None = None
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

def consecutive_limit_ups(bars: list[float], code: str, name: str) -> int:
    """从收盘价序列数「连续涨停天数」（含今天）。``bars`` 升序（旧 → 新）。

    ⚠️ ``bars`` 必须是**收盘价列表 ``list[float]``**。

    历史 bug：调用方传的是 ``[{"c": 233.0}, ...]``（dict 列表），函数里
    ``float(bars[i].get("c"))`` 对 dict 调用 ``.get`` 本身就会抛
    ``AttributeError``；而 ``max_streak`` 的 ``except Exception: continue``
    把这个异常静默吞掉 → **连板高度永远返回 0**，也就是「全是首板」。
    后果很大：结构判定少吃「连板高度」这一维（regime 的 ``streak_max`` 因子恒为 0），
    打板接力的执行闸门也永远说"最高无连板（全是首板）"。
    """
    from kagent.strategy.regime_measure import trailing_limit_up_count

    # 与 history_dataset.streak_max / 快照 ``is_limit_up`` 共用 data.limit_rules：
    # actionability.is_limit_up_close 的容差/护栏不同，全历史对照有 38 天连板不一致
    # （尤其 ST、20cm、复权价的 1~3 分钱差）。「是不是涨停」只认这一张表。
    from kagent.data.limit_rules import is_limit_up

    def _is_limit(prev: float, cur: float) -> bool:
        chg = (cur / prev - 1) * 100 if prev else 0.0
        return is_limit_up(code, name, chg, pre_close=prev, close=cur)

    return trailing_limit_up_count(bars, _is_limit)


def max_streak_detail(rows: list[dict], client, sample: int | None = None) -> dict:
    """涨停池最高「实际连板数」及覆盖率（1 基：首板=1、二板=2）。

    W2：这里以前返回「连板数 − 1」（0 基），而 `history_dataset.streak_max`
    与回测因子按 1 基使用，导致同一盘面 live 比回测矮一档。现在统一为
    1 基实际连板数；没有涨停（可观测的 0）与取数全失败（`None`）分开。
    """
    pool = [r for r in rows if r.get("is_limit_up")]
    pool.sort(key=lambda r: r.get("amount") or 0, reverse=True)
    if sample and sample > 0:
        pool = pool[:sample]
    if not pool:
        return {"value": 0, "total": 0, "fetched": 0, "failed": 0, "coverage": 0.0}
    best = 0
    got = 0
    for r in pool:
        code = bare_code(str(r["code"]))
        try:
            # 15 根只够数 14 连板；真实历史里出现过 18 连板，live 会被截在 14
            # （W2 全历史对照 2026-01-20~23 实锤）。必须比 history 的 MAX_BOARDS=20 更宽。
            kl = client.stock_kline(market_of(code), code, PERIOD.DAILY, start=0, count=60)
        except Exception as exc:  # noqa: BLE001 - 单只失败不影响整体
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.regime_factors:111', exc, kind="degraded")
            continue
        # opentdx 的 stock_kline 返回**升序**（旧→新），直接取 close 即可。
        # ⚠️ 曾经写成 reversed(list(kl))，把序列倒成了"新→旧"，
        # consecutive_limit_ups 从末尾往前数就全变成"最近一天 vs 前一段"，
        # 连板恒为 0 —— 与"传 dict 崩溃"是同一处代码的两代 bug。
        closes = [float(k.get("close") or 0) for k in (kl or [])]
        if len(closes) < 2:
            continue
        got += 1
        best = max(best, consecutive_limit_ups(closes, code, str(r.get("name") or "")))
    total = len(pool)
    return {"value": best if got else None, "total": total, "fetched": got,
            "failed": total - got, "coverage": round(got / total, 4) if total else 0.0}


def max_streak(rows: list[dict], client, sample: int | None = None) -> int | None:
    """涨停池最高「实际连板数」：首板=1、二板=2；无涨停=0，取数全失败=None。

    ## 为什么不能再按"成交额前 N"抽样

    旧实现只查成交额最大的 24 只。但**高连板股通常是中小市值**（连板靠的是
    题材接力，不是大盘股），成交额榜前列往往是大市值首板/趋势股。
    实测 2026-12-08：抽查前 24 只全是首板，而当天真实最高是「8天5板」——
    抽样让连板高度被系统性低估，进而让「情绪高潮」判定（要求连板≥5）
    和「妖股炒作」判定全部失准。

    现在默认**全量**（涨停池通常 50~200 只，日 K 走缓存，代价可接受）；
    仍保留 ``sample`` 参数给极端行情或弱网环境手动封顶。
    """
    return max_streak_detail(rows, client, sample=sample)["value"]


# ---------------------------------------------------------------- 持续度

def concept_persistence(snap: dict, client, top_n: int = PERSIST_TOP_N,
                        days: int = PERSIST_DAYS, sample: int = PERSIST_SAMPLE) -> float | None:
    """概念持续度：今日涨幅前 ``top_n`` 的板块，在过去 ``days`` 个交易日里
    进入当日前 ``PERSIST_TOP_PCT`` 的比例（与历史数据集同一口径，不含当日）。

    口径：每个交易日把抽样的 ``sample`` 个概念按当日涨幅排序，前 20% 记「强」；
    统计今日前 ``top_n`` 概念被判强的次数 ÷ 总次数。
    """
    boards = []
    # 不用 UI 截断后的 concepts[:14]（那会让 top8 永远包含于样本，和回测不可比）；
    # 优先用快照里保留的今日涨幅前 40 个概念。
    for c in (snap.get("_concepts_all") or snap.get("concepts") or []):
        code = str(c.get("code") or "")
        if code:
            boards.append((code, str(c.get("name") or ""), float(c.get("chg") or 0.0)))
    if len(boards) < 10:
        return None
    # 同步固定并列名次的次序（否则 live 的浮点噪声 / history 的字典序会让
    # top40 或 top20% 的边界票在不同进程里换人，W2 全历史对照实测 21 天漂移）。
    boards.sort(key=lambda t: (-t[2], t[0]))
    sample_boards = boards[:sample]
    today_top = {b[0] for b in sample_boards[:top_n]}

    # code -> {date: 当日涨幅%}；只保留 as_of 之前（或最后一根之前）的交易日。
    as_of = str(snap.get("as_of") or "")[:10]

    def _kdate(k: dict) -> str:
        for key in ("datetime", "date", "d"):
            v = k.get(key)
            if v:
                return str(v)[:10]
        return ""

    daily: dict[str, dict[str, float]] = {}
    for code, _name, _chg in sample_boards:
        try:
            kl = client.stock_kline(MARKET.SH, code, PERIOD.DAILY, start=0,
                                    count=max(days + 2, 7))
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.regime_factors:153', exc, kind="degraded")
            continue
        # opentdx 返回升序（旧→新）。**绝不能 reversed**：曾把旧→新翻成新→旧，
        # p1/p0 变成反向收益且 days 窗口错位（W2 修复；与回测 persist_ratio 同向）。
        ks = list(kl or [])
        dates = [_kdate(k) for k in ks]
        if all(dates):
            if as_of:
                ks = [k for k, d in zip(ks, dates) if d < as_of]
            else:
                # 有日期但未给 as_of：仍把最后一根当"今日"，不把当日收益算进历史。
                ks = ks[:-1]
        elif as_of:
            # 没有日期就假定最后一根是 as_of 当日（实盘 K 线通常包含当日）。
            ks = ks[:-1]
        else:
            # 无 as_of 也无日期：同样把末根当"今日"，不让当日收益泄进历史。
            ks = ks[:-1]
        if len(ks) < days + 1:
            continue
        rows: dict[str, float] = {}
        for i in range(1, len(ks)):
            p0 = float(ks[i - 1].get("close") or 0)
            p1 = float(ks[i].get("close") or 0)
            day = _kdate(ks[i]) or f"#{i}"
            # 与官方历史 series 同一精度（2 位）；同时去掉 2.7399999999 这类
            # 浮点噪声造成的“伪并列”，并列由 code 决定。
            rows[day] = round((p1 / p0 - 1) * 100, 2) if p0 else 0.0
        daily[code] = rows
    if len(daily) < 10:
        return None

    # 历史口径：所有可用日期里取 as_of 之前最近 days 个；<3 个不出分。
    all_dates = sorted({d for rows in daily.values() for d in rows})
    hist = all_dates[-days:]
    if len(hist) < 3:
        return None
    hits = total = 0
    for d in hist:
        day_vals = [(code, rows[d]) for code, rows in daily.items() if d in rows]
        if not day_vals:
            continue
        ranked = sorted(day_vals, key=lambda kv: (-kv[1], kv[0]))
        cut = max(1, int(len(ranked) * PERSIST_TOP_PCT))
        strong = {code for code, _ in ranked[:cut]}
        for code in today_top:
            if code not in daily or d not in daily[code]:
                continue
            total += 1
            if code in strong:
                hits += 1
    if total == 0:
        return None
    # 与 history_dataset.persist_ratio 同一精度（4 位），便于逐位对照。
    return round(hits / total, 4)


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
        except Exception as exc:  # noqa: BLE001
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.regime_factors:220', exc, kind="degraded")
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
    """龙头集中度：top3 成交额 ÷（涨停池 ∪ 涨幅前 50）成交额。

    W2：以前除以全 A 成交额，和回测的候选池分母不是一把尺（阈值 0.35
    在全 A 分母下几乎不可达）。现在与 ``history_dataset.dominance`` 共用
    ``regime_measure.dominance_from_rows``。
    """
    from kagent.strategy.regime_measure import dominance_from_rows

    use_rows = rows if rows is not None else (snap.get("_rows") or [])
    if not use_rows:
        return None
    return dominance_from_rows(use_rows)


# ---------------------------------------------------------------- 汇总

def collect(snap: dict, rows: list[dict], client, svc=None, *, refresh: bool = False,
            light: bool = False) -> dict:
    """取齐四个因子。

    :param light: 只算「便宜」的因子（集中度的成分股 + 龙头），跳过概念日 K 与
        连板抽样。增量接口（/playbook、/history）用 light=True，避免每次翻页都查日 K。
    """
    as_of = str(snap.get("as_of") or "")
    # 缓存键带口径版本：W2 改正单位/分母后，旧进程里的同日旧缓存必须失效。
    key = f"regime-v2.0|{as_of}|{'light' if light else 'full'}"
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
            detail = max_streak_detail(rows, client)
            out["streak_max"] = detail["value"]
            out["streak_coverage"] = detail
        except Exception:  # noqa: BLE001
            out["streak_max"] = None
            out["streak_coverage"] = {"value": None, "total": 0, "fetched": 0,
                                       "failed": 0, "coverage": 0.0}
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
    key = f"regime-v2.0|{as_of}|{'light' if light else 'full'}"
    now = time.time() if now is None else now
    with _LOCK:
        cached = _CACHE.get(key)
        last = _PERSIST_LAST.get(key, 0.0)
        if cached is not None and now - last < PERSIST_LOCK_S:
            return cached
    return collect(snap, rows, client, svc, refresh=True, light=light)
