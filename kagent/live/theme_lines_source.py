"""题材线的取数与编排（把纯算法接到真实行情 / LLM 上）。

分层：
- ``theme_lines.py``：纯函数（聚类 / 角色 / 稳定性），可单测，不碰网络；
- 本模块：取数（成交额前 200 的 90 日收益）、调 LLM 命名、缓存、落快照历史。

## 为什么命名要缓存

簇的代码集合每天都会微调（盘中进出），但对人来说「芯片」「机器人」这组票
不该每小时换个名字。所以按 **簇内 top-N 代表股的名称指纹** 做 key 缓存命名结果，
新增/移除个别成员不会触发重命名，只有题材实质变化时才重算。
"""

from __future__ import annotations

import hashlib
import threading
import time
from typing import Any

from kagent.llm.budget import resolve_output_budget
from kagent.live import theme_lines as tl
from kagent.live.service import PERIOD, market_of

# 候选池上限：相关性矩阵 O(n²)，320 只约 10 万对，仍在秒级
POOL_N_MAX = 320

# 收益序列缓存：概念内聚类会跨概念重复取同一批票
_RET_CACHE: dict[tuple[str, int], tuple[float, list[float]]] = {}
_RET_LOCK = threading.Lock()
RET_TTL_S = 900

_LOCK = threading.RLock()
_CACHE: dict[str, dict] = {}          # as_of -> {lines, at}
_NAME_CACHE: dict[str, dict] = {}     # fingerprint -> {name, by}
_HISTORY: list[list[list[str]]] = []  # 最近几次快照的簇（算稳定性用）
MAX_HISTORY = 8
_BOARDS_BY_DATE: dict[str, dict[str, int]] = {}  # 快照已算的全量连板，概念线复用


def register_board_counts(as_of: str, boards_by_code: dict[str, int]) -> None:
    """快照侧算好全量涨停连板后登记，免得概念线为同一批票重拉 60 根日线。"""
    if as_of and boards_by_code:
        _BOARDS_BY_DATE[as_of] = dict(boards_by_code)
        for old in list(_BOARDS_BY_DATE)[:-4]:
            _BOARDS_BY_DATE.pop(old, None)

# 命名时喂给模型的代表股数量（太多会稀释主题，太少不具代表性）
NAME_SAMPLE = 10


def _fingerprint(names: list[str]) -> str:
    return hashlib.sha1("|".join(sorted(names)).encode()).hexdigest()[:16]


def _fetch_returns(svc, codes: list[str], window: int) -> dict[str, list[float]]:
    """取 window+1 根日线 → 对数收益（去市场均值由调用方做）。"""
    # ① 缓存命中：概念之间成员重叠很严重（同一只票属于多个概念），
    #    没有缓存就会对同一只票反复拉日线。
    now = time.time()
    out: dict[str, list[float]] = {}
    todo: list[str] = []
    with _RET_LOCK:
        for code in codes:
            hit = _RET_CACHE.get((code, window))
            if hit and now - hit[0] < RET_TTL_S:
                out[code] = hit[1]
            else:
                todo.append(code)
    if not todo:
        return out

    # ② 串行取数（**不要改成并发**）：opentdx 客户端共享同一个 socket，
    #    并发调用会互相打断（send error WinError 10038），重试后比串行慢一个数量级，
    #    实测把 bootstrap 从 ~40s 拖到 >300s 超时。
    client = svc.client()
    results: list[tuple[str, list[float] | None]] = []
    for code in todo:
        try:
            kl = client.stock_kline(market_of(code), code, PERIOD.DAILY,
                                    start=0, count=window + 1)
        except Exception:  # noqa: BLE001 - 单只失败不影响整体
            results.append((code, None))
            continue
        arr = [float(k.get("close") or 0) for k in (kl or [])]
        if len(arr) < window + 1 or any(v <= 0 for v in arr):
            results.append((code, None))
            continue
        results.append((code, [(arr[i] / arr[i - 1] - 1) for i in range(1, len(arr))]))

    with _RET_LOCK:
        for code, ret in results:
            if ret is None:
                continue
            out[code] = ret
            _RET_CACHE[(code, window)] = (time.time(), ret)
    return out


def _demean(returns: dict[str, list[float]]) -> dict[str, list[float]]:
    """去市场均值：残差收益才是"抛开大盘的共同节奏"。"""
    if not returns:
        return {}
    codes = list(returns)
    length = min(len(returns[c]) for c in codes)
    mean = [0.0] * length
    for c in codes:
        r = returns[c]
        for i in range(length):
            mean[i] += r[i]
    for i in range(length):
        mean[i] /= len(codes)
    return {c: [returns[c][i] - mean[i] for i in range(length)] for c in codes}


def _seal_times(svc, codes: list[str]) -> dict[str, str]:
    """首次封板时间 ``{code: "HH:MM"}``。取不到就返回空 dict（角色判定会退化，不会编造）。

    ## 为什么重写

    旧实现对**每只票**都请求一次 ``stock_unusual(market)``——那是「全市场当日异动
    流水」（单次 8000+ 条），为了拿一只票的封板时间去重建全表，O(n) 次全表请求，
    实测 20 只票就超时。而且它取的是 ``time`` 字段的**事件时间**，混着
    「封涨停板 / 打开涨停 / 封涨大减」等多种类型，取到的第一条不一定是首封。

    现在走**分时**：``stock_tick_chart(mk, code)`` 返回该股当日分钟价，找**首次
    触及涨停价**的那一分钟（``seal_stats.seal_time_from_minutes``）。这是首封的
    正确定义，且与 ``classify_seal`` 共用同一个涨停价口径。

    代价仍是每票一次请求，所以调用方**只对今日涨停股**按需调用，并缓存当日结果
    （见 :func:`refresh_seal_times`）。
    """
    from kagent.live import seal_stats

    out: dict[str, str] = {}
    client = svc.client()
    for code in codes:
        try:
            lu = float(_SEAL_LU_PRICE.get(code) or 0)
            if lu <= 0:
                continue
            pts = client.stock_tick_chart(market_of(code), code)
        except Exception as exc:  # noqa: BLE001 - 单只失败不影响其它
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.theme_lines_source:133', exc, kind="degraded")
            continue
        t = seal_stats.seal_time_from_minutes(pts or [], lu)
        if t:
            out[code] = t
    return out


# 封板时间用的涨停价表：由快照侧写入（``register_seal_prices``），
# 避免本模块重新推导涨停幅（口径分叉是这类统计最容易出事的地方）。
_SEAL_LU_PRICE: dict[str, float] = {}
_SEAL_TIMES: dict[str, tuple[float, dict[str, str]]] = {}   # date -> (at, times)
SEAL_TIMES_TTL_S = 600.0


def register_seal_prices(rows: list[dict]) -> None:
    """把快照里算好的涨停价登记下来，供封板时间使用。"""
    for r in rows:
        lu = float(r.get("limit_up_price") or 0)
        if lu > 0:
            _SEAL_LU_PRICE[str(r.get("code"))] = lu


def refresh_seal_times(svc, codes: list[str], *, date: str = "") -> dict[str, str]:
    """取当日封板时间（带缓存）。**只传今日涨停股**，不要传全市场。

    ## 缓存必须按 code 累积，不能整块替换

    早先的实现是「按日期整块缓存」：第一次调用缓存下来的那批 codes
    （题材线只传了池内涨停股），之后任何调用——包括 leaders 传进更大集合的
    那次——都直接命中旧缓存返回，**新 code 永远查不到**，首封列大面积为空，
    而角色判定会静默退化成成交额序。looks fine, is wrong。

    现在按 ``date`` 维护一个**累积**结果：只补查缓存里没有的 code，
    查到就并进去。TTL 仍在，但过期后重新查也只补缺失项。
    """
    now = time.time()
    key = date or "today"
    want = [c for c in dict.fromkeys(codes) if c]
    with _LOCK:
        hit = _SEAL_TIMES.get(key)
        cached = dict(hit[1]) if hit else {}
        fresh = hit is not None and now - hit[0] < SEAL_TIMES_TTL_S

    if not fresh:
        # 缓存不存在或已过期：整批重查（盘中的封板时间会变，过期就是要刷新）
        todo = want
    else:
        # 缓存新鲜：只补查里面没有的 code
        todo = [c for c in want if c not in cached]

    if todo:
        got = _seal_times(svc, todo)
        with _LOCK:
            base = {} if not fresh else dict(cached)
            _SEAL_TIMES[key] = (now, {**base, **got})
            cached = dict(_SEAL_TIMES[key][1])
    return {c: cached[c] for c in want if c in cached}


def name_line(names: list[str], provider=None) -> tuple[str, str]:
    """给一条题材线起名。返回 ``(名字, 来源 llm|fallback)``。

    只喂**代表股名称**（不喂数字）：命名是语言任务，不需要行情。
    模型不可用时退回「代表股缩写」，绝不编造主题词。
    """
    names = [n for n in names if n]
    if not names:
        return "未命名", "fallback"
    key = _fingerprint(names[:NAME_SAMPLE])
    with _LOCK:
        hit = _NAME_CACHE.get(key)
    if hit:
        return hit["name"], hit["by"]

    fallback = "·".join(names[:3]) + ("等" if len(names) > 3 else "")
    if provider is None:
        return fallback, "fallback"

    prompt = (
        "下面是一组 A 股，它们最近的走势高度同步（市场把它们当成同一个方向在交易）。\n"
        f"股票：{'、'.join(names[:NAME_SAMPLE])}\n\n"
        "请给这个方向起一个 A 股市场通行的题材/主线名，要求：\n"
        "1. 2~6 个字，如「芯片」「光模块」「机器人」「固态电池」；\n"
        "2. 用市场习惯的说法，不要自创组合词；\n"
        "3. 只输出名字本身，不要任何解释、不要标点。"
    )
    try:
        budget = resolve_output_budget(
            model=str(getattr(provider, "model", "") or ""), minimum=32)
        res = provider.complete(
            [{"role": "user", "content": prompt}],
            temperature=0.2, max_tokens=budget, json_mode=False,
        )
        raw = str(getattr(res, "text", "") or "").strip()
        name = raw.splitlines()[0].strip().strip("「」\"'。.,，")
        name = "".join(ch for ch in name if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")[:12]
        if 2 <= len(name) <= 12:
            with _LOCK:
                _NAME_CACHE[key] = {"name": name, "by": "llm"}
            return name, "llm"
    except Exception as exc:  # noqa: BLE001 - 命名失败退回缩写，不影响题材线本身
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.theme_lines_source:234', exc, kind="degraded")
    return fallback, "fallback"


def build_lines(
    svc,
    rows: list[dict],
    *,
    provider=None,
    pool_n: int = tl.POOL_N,
    window: int = tl.WINDOW,
    min_corr: float = tl.MIN_CORR,
    min_size: int = tl.MIN_SIZE,
    max_size: int = tl.MAX_SIZE,
    as_of: str = "",
    boards_by_code: dict[str, int] | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """构建当日题材线。返回 ``{as_of, lines, stats}``。

    失败一律降级为「无线材线」而不是抛错——它只是观察池的一个组织维度，
    不能因为它取不到数就让整个快照失败。
    """
    t0 = time.time()
    key = as_of or "now"
    if use_cache:
        with _LOCK:
            hit = _CACHE.get(key)
            if hit and time.time() - hit["at"] < 300:
                return hit["data"]

    rows_by_code = {str(r.get("code")): r for r in rows if r.get("code")}

    # `boards_by_code` 签名上带默认值 None（「不传就不给连板数」），
    # 但下面 324/339 行直接 `.get()`。此前只有 ``service._theme_lines_block``
    # 一个调用方且总会传值，于是这个 None 分支从没被走到；一旦有别的调用方
    # （测试、脚本、将来的预热任务）不传，就会 AttributeError: 'NoneType'。
    # 语义上「没给连板信息」本来就该等价于「全部未知」，用空 dict 表达。
    boards_by_code = boards_by_code or {}

    # ① 成交额前 N（原有行为：大盘共动结构）
    by_amount = sorted(rows_by_code.values(), key=lambda r: -(r.get("amount") or 0))[:pool_n]
    picked: dict[str, dict] = {str(r["code"]): r for r in by_amount}

    # ② 今日涨停（非 ST / 非 BJ）：判断引用的就是这批票，必须进池，
    #    否则题材线的成员永远和判断 codes 零交集。
    limit_up_added = 0
    for r in rows_by_code.values():
        code = str(r["code"])
        if code in picked:
            continue
        if not r.get("is_limit_up") or r.get("is_st") or r.get("is_bj"):
            continue
        picked[code] = r
        limit_up_added += 1

    # ③ 换手率前列（成交额不够但换手极高的小盘活跃股）
    turnover_added = 0
    try:
        actives = sorted(
            (r for r in rows_by_code.values()
             if str(r["code"]) not in picked and not r.get("is_st") and not r.get("is_bj")),
            key=lambda r: -(float(r.get("turnover") or 0)),
        )
        for r in actives[:60]:
            if float(r.get("turnover") or 0) < 8.0:      # 换手 <8% 不算活跃
                break
            picked[str(r["code"])] = r
            turnover_added += 1
    except Exception as exc:  # noqa: BLE001 - 换手字段缺失就跳过这一段
        from kagent.runtime import faults as _faults
        _faults.record('silent.live.theme_lines_source:306', exc, kind="degraded")

    # ④ 上限保护：相关性矩阵 O(n²)，超过就只保留成交额最大的那部分
    pool = sorted(picked.values(), key=lambda r: -(r.get("amount") or 0))[:POOL_N_MAX]
    codes = [str(r["code"]) for r in pool]

    # ⑤ 首次封板时间：只给**池内的今日涨停股**取（每票一次分时请求）。
    #    这是「先锋」判定的唯一真实依据——没有它，先锋永远退化成「涨幅次高」，
    #    与「谁先被资金选中」无关。取不到就空 dict，角色判定如实降级。
    seal_by_code: dict[str, str] = {}
    try:
        ups_in_pool = [c for c in codes
                       if rows_by_code.get(c, {}).get("is_limit_up")]
        if ups_in_pool:
            seal_by_code = refresh_seal_times(svc, ups_in_pool, date=as_of)
    except Exception:  # noqa: BLE001 - 封板时间不可得不影响题材线本身
        seal_by_code = {}

    pool_stats = {
        "amount_n": len(by_amount),
        "limit_up_added": limit_up_added,
        "turnover_added": turnover_added,
        "seal_times_n": len(seal_by_code),
        "final_n": len(codes),
    }

    raw = _fetch_returns(svc, codes, window)
    resid = _demean(raw)
    clusters = tl.cluster_codes(resid, min_corr=min_corr,
                                min_size=min_size, max_size=max_size)

    with _LOCK:
        _HISTORY.append([list(c) for c, _ in clusters])
        del _HISTORY[:-MAX_HISTORY]
        hist = [list(h) for h in _HISTORY]

    lines: list[tl.ThemeLine] = []
    for i, (members, cohesion) in enumerate(clusters):
        roles = tl.assign_roles(members, rows_by_code, boards_by_code, seal_by_code)
        if not roles:
            continue
        ups = [rows_by_code[c] for c in members
               if c in rows_by_code and rows_by_code[c].get("is_limit_up")]
        chg = sum(float(rows_by_code[c].get("chg") or 0)
                  for c in members if c in rows_by_code) / max(1, len(members))
        amt = sum(float(rows_by_code[c].get("amount_yi") or 0)
                  for c in members if c in rows_by_code)
        # 最高连板数（1=首板）；只统计**今日涨停**的成员。
        # 注意一个结构性事实：候选池是成交额前 200，而高连板股多为中小市值
        # 题材股，往往进不了这个池子。所以"线内无涨停"是正常现象，
        # 此时 max_boards=0，UI 应显示"—"而不是"0连板"。
        boards_vals = [int(boards_by_code.get(c, 0) or 0) for c in members
                       if c in rows_by_code and rows_by_code[c].get("is_limit_up")]
        max_boards = max(boards_vals) if boards_vals else 0
        rep = roles[0].code
        stability, note = tl.compute_stability(hist[:-1], rep)

        # 全部成分的行情（含未入选角色的）：给前端成员列表用。
        # 按涨幅降序，取不到行情的跳过；上限 60 防止单线过宽。
        all_members = sorted(
            (tl.Role(
                code=c,
                name=str(rows_by_code[c].get("name") or c),
                role="成员",
                chg=float(rows_by_code[c].get("chg") or 0),
                amount_yi=float(rows_by_code[c].get("amount_yi") or 0),
                boards=int(boards_by_code.get(c, 0) or 0),
                is_limit_up=bool(rows_by_code[c].get("is_limit_up")),
                mv_yi=0.0,
                first_seal="",
                reason="线内成分",
             ) for c in members if c in rows_by_code),
            key=lambda r: r.chg, reverse=True,
        )[:60]

        line = tl.ThemeLine(
            line_id=f"TL-{i + 1:02d}",
            codes=members,
            chg=chg, limit_up_n=len(ups), amount_yi=amt,
            max_boards=max_boards, cohesion=cohesion,
            roles=roles, members=all_members,
            stability=stability, stability_note=note,
            leader_status=("ok" if any(r.role == "龙头" for r in roles) else
                           "no_limit_up" if not ups else
                           "first_board_only" if max_boards == 1 else
                           "insufficient_followthrough"
                           if len(ups) < tl.LINE_LEADER_MIN_LIMIT_UPS else "unknown"),
            low_confidence=bool(cohesion < tl.MIN_COHESION),
        )
        # 命名只给「够格当主线」的线，避免给碎片线也烧一次 LLM
        if line.limit_up_n >= 2 or line.chg >= 2.0:
            rep_names = [r.name for r in
                         sorted(roles, key=lambda x: -x.amount_yi)[:NAME_SAMPLE]]
            line.name, line.named_by = name_line(rep_names, provider)
        else:
            line.name = "·".join(r.name for r in roles[:2]) or "未命名"
            line.named_by = "fallback"
        lines.append(line)

    # 主线排序：涨停家数 → 平均涨幅 → 成交额
    lines.sort(key=lambda x: (-x.limit_up_n, -x.chg, -x.amount_yi))
    for i, ln in enumerate(lines):
        ln.line_id = f"TL-{i + 1:02d}"

    data = {
        "as_of": as_of,
        "lines": [ln.to_dict() for ln in lines],
        "stats": {
            "pool_n": len(pool), "clusters": len(lines),
            "elapsed_ms": int((time.time() - t0) * 1000),
            "window": window, "min_corr": min_corr,
            "size_range": [min_size, max_size],
            # 池子构成：成交额前 N + 涨停追加 + 换手追加
            "pool_stats": pool_stats,
        },
    }
    if use_cache:
        with _LOCK:
            _CACHE[key] = {"data": data, "at": time.time()}
    return data


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()
        _NAME_CACHE.clear()
        _HISTORY.clear()
        # `_RET_CACHE` 存的是**按代码缓存的收益序列**（TTL 900s），
        # 名字同样叫 cache，却一直没被清。后果不只是测试互相污染：
        # 它意味着「行情源已经挂了」时，只要同一批代码在 15 分钟内取过，
        # 这次依然会「正常」返回旧收益——取数失败被旧缓存掩盖，
        # 与「缺数据必须显式化」的约定相反。clear_cache 必须真清干净。
        _RET_CACHE.clear()
        _BOARDS_BY_DATE.clear()


__all__ = ["build_lines", "build_concept_lines", "clear_cache", "name_line",
           "register_board_counts"]


# ───────────────────── 方案 A：概念内聚类 ─────────────────────
CONCEPT_TOP = 8          # 最多处理多少个热点概念
CONCEPT_MAX = 60         # 每个概念最多取多少只成分（相关性矩阵 O(n²)）
CONCEPT_MIN_CORR = 0.35  # 概念内的切边阈值（比全市场小：概念内已共享题材因子）


def _concept_is_limit_up(row: dict) -> bool:
    """概念成分行的真实涨停：优先 ``buy_price_limit``，其次交易所口径。

    board_members 没有 ``is_limit_up`` 字段；旧实现用 close/high≥0.999 猜，
    会把只是收在最高价的非涨停股误算。这里只用价格上限/涨停规则。
    """
    if row.get("is_limit_up") is not None:
        return bool(row.get("is_limit_up"))
    close = float(row.get("close") or 0)
    buy = float(row.get("buy_price_limit") or 0)
    if buy > 0 and close > 0:
        return round(close, 2) >= round(buy, 2) - 0.005
    pre = float(row.get("pre_close") or 0)
    if pre > 0 and close > 0:
        chg = (close / pre - 1) * 100
    else:
        chg = float(row.get("chg") or 0)
    from kagent.data.limit_rules import is_limit_up

    return is_limit_up(str(row.get("code") or ""), str(row.get("name") or ""),
                       chg, pre_close=pre or None, close=close or None)


def _concept_history(as_of: str) -> list[list[list[str]]]:
    """前几个已落盘日的 concept 簇（严格早于 as_of；给性能/稳定性用）。"""
    if not as_of:
        return []
    try:
        from kagent.live import theme_lines_history

        out: list[list[list[str]]] = []
        for d in reversed([x for x in theme_lines_history.dates() if x < as_of][:5]):
            rec = theme_lines_history.load(d) or {}
            cls = [list(x.get("codes") or []) for x in rec.get("lines") or []
                   if x.get("codes")]
            out.append(cls)
        return out
    except Exception:  # noqa: BLE001 - 历史只影响稳定性，不影响建线
        return []


def build_concept_lines(
    svc,
    hot_concepts: list[dict],
    *,
    window: int = None,
    min_corr: float | None = None,
    min_size: int = 3,
    max_size: int = int(20),
    as_of: str = "",
    boards_by_code: dict[str, int] | None = None,
) -> dict:
    """对每个热点概念在**概念内部**做共动聚类，产出与判断天然对齐的题材线。

    `hot_concepts` 形如 ``[{name, code, codes, limit_ups, ...}]``；
    这里用 ``code`` 拉**全部成分**（而不是只拿涨停的那几只），因为主题内的
    中军/跟风股恰恰是资金轮动的载体。

    返回 ``{as_of, lines, stats}``，每条线带 ``kind="concept"`` 与 ``concept``。
    """
    import time

    t0 = time.time()
    window = window or tl.WINDOW
    # 概念内成员本身同属一个题材，残差相关天然弱于"全市场大盘样本"；
    # 实测 0.45 在概念内几乎切不出组，0.35 能切出 3 组且覆盖判断引用的票。
    min_corr = CONCEPT_MIN_CORR if min_corr is None else min_corr

    lines: list[dict] = []
    stats = {"concepts_tried": 0, "concepts_ok": 0, "groups": 0, "codes_total": 0}

    for hc in (hot_concepts or [])[:CONCEPT_TOP]:
        cname = str(hc.get("name") or "").strip()
        ccode = str(hc.get("code") or "").strip()
        if not cname or not ccode:
            continue
        stats["concepts_tried"] += 1
        try:
            rows = svc.board_members(ccode, count=CONCEPT_MAX) or []
        except Exception as exc:  # noqa: BLE001 - 单个概念失败不影响其它
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.theme_lines_source:485', exc, kind="degraded")
            continue
        # 只保留有量的（停牌/无成交剔除），按成交额降序截断
        rows = [r for r in rows if float(r.get("amount") or 0) > 0]
        rows = sorted(rows, key=lambda r: -(float(r.get("amount") or 0)))[:CONCEPT_MAX]
        codes = [str(r.get("code")) for r in rows if r.get("code")]
        if len(codes) < min_size:
            continue
        stats["codes_total"] += len(codes)
        # W3：真实涨停身份（buy_price_limit / 交易所口径），不再拿 close≈high 猜。
        for r in rows:
            r["is_limit_up"] = _concept_is_limit_up(r)
        up_rows = [r for r in rows if r.get("is_limit_up")]
        all_boards = dict(boards_by_code or _BOARDS_BY_DATE.get(as_of) or {})
        for r in up_rows:
            c = str(r.get("code") or "")
            if c not in all_boards and r.get("boards"):
                all_boards[c] = int(r.get("boards") or 0)
        missing_boards = [r for r in up_rows if str(r.get("code") or "") not in all_boards]
        if missing_boards:
            try:
                from kagent.live.service import _boards_for_limit_ups

                all_boards.update(_boards_for_limit_ups(svc.client(), up_rows))
            except Exception as exc:  # noqa: BLE001 - 没连板就不造线内龙头
                from kagent.runtime import faults as _faults

                _faults.record('silent.live.theme_lines_source:concept_boards', exc,
                               kind="degraded")
        seal_map: dict[str, str] = {}
        if up_rows and hasattr(svc, "client"):
            for r in rows:
                if r.get("buy_price_limit") and not r.get("limit_up_price"):
                    r["limit_up_price"] = r.get("buy_price_limit")
            try:
                register_seal_prices(rows)
                seal_map = refresh_seal_times(
                    svc, [str(r.get("code") or "") for r in up_rows],
                    date=as_of or "")
            except Exception as exc:  # noqa: BLE001
                from kagent.runtime import faults as _faults

                _faults.record('silent.live.theme_lines_source:concept_seals', exc,
                               kind="degraded")
        for r in rows:
            c = str(r.get("code") or "")
            if r.get("is_limit_up"):
                r["boards"] = int(all_boards.get(c, r.get("boards") or 0) or 0)
                r["first_seal"] = seal_map.get(c) or str(r.get("first_seal") or "")
            else:
                r["boards"] = 0
        concept_hist = _concept_history(as_of)

        raw = _fetch_returns(svc, codes, window)
        if len(raw) < min_size:
            continue
        resid = _demean(raw)
        groups = tl.cluster_codes(
            resid, min_corr=min_corr,
            min_size=min_size, max_size=max_size,
            # 概念内聚类的簇内相关天然更低，默认 MIN_COHESION 会把它们全丢掉
            min_cohesion=0.1,
        )
        if not groups:
            continue
        stats["concepts_ok"] += 1

        byc = {str(r.get("code")): r for r in rows if r.get("code")}
        for gi, (members, cohesion) in enumerate(groups):
            if len(members) < min_size:
                continue
            stats["groups"] += 1
            ups = [byc[c] for c in members
                   if c in byc and byc[c].get("is_limit_up")]
            chg = sum(float(byc[c].get("close") or 0) / max(1e-9, float(byc[c].get("pre_close") or 1)) - 1
                      for c in members if c in byc) / max(1, len(members)) * 100
            amt = sum(float(byc[c].get("amount") or 0) for c in members if c in byc) / 1e8
            # W3：把全量连板/真实首封和真实涨停代入同一规则；**不再 [:2] 截掉中军**。
            dec = tl.assign_roles(members, byc, all_boards, seal_map)
            roles = list(dec)
            leader_roles = [r for r in roles if r.role == "龙头"]
            max_boards = max((r.boards for r in dec if r.is_limit_up), default=0)
            rep = roles[0].code if roles else str(members[0])
            if cohesion < tl.MIN_COHESION:
                stability = None
                stab_note = (
                    f"簇内凝聚 {cohesion:.2f} < {tl.MIN_COHESION:.2f}："
                    "低置信观察，不称主线"
                )
            else:
                stability, stab_note = tl.compute_stability(concept_hist, rep)
                stab_note += f" · 概念「{cname}」内共动（{len(members)} 只）"
            line_id = f"CV-{ccode}-{gi + 1:02d}"
            role_dicts: list[dict] = []
            for r in roles:
                d = r.to_dict()
                d["line_id"] = line_id
                d["role_scope"] = "line"
                if r.role == "龙头":
                    d["role_label"] = "线内龙头"
                role_dicts.append(d)
            leader_dicts = [d for d in role_dicts if d.get("role") == "龙头"]
            ordered = sorted((byc[c] for c in members if c in byc),
                             key=lambda r: -(float(r.get("amount") or 0)))
            members_all = [tl.Role(
                code=str(r["code"]), name=str(r.get("name") or r["code"]), role="成员",
                chg=round((float(r.get("close") or 0) / max(1e-9, float(r.get("pre_close") or 1)) - 1) * 100, 2),
                amount_yi=round(float(r.get("amount") or 0) / 1e8, 2),
                # 成员行也如实带上事实字段：前端按角色排序时要能一眼看出谁有板
                boards=int(r.get("boards") or 0) if r.get("is_limit_up") else 0,
                is_limit_up=bool(r.get("is_limit_up")),
                mv_yi=round(float(r.get("mv_yi") or 0), 1),
                first_seal=str(r.get("first_seal") or ""),
                reason="概念内成分",
            ) for r in ordered]
            members_all.sort(key=lambda r: r.chg, reverse=True)

            lines.append({
                "line_id": line_id,
                "name": f"{cname} · " + "·".join(r.name for r in roles[:2]) if roles else cname,
                "named_by": "concept",
                "kind": "concept",
                "concept": {"name": cname, "code": ccode},
                "codes": members,
                "chg": round(chg, 2),
                "limit_up_n": len(ups),
                "amount_yi": round(amt, 2),
                "max_boards": max_boards,
                "cohesion": round(cohesion, 3),
                "stability": round(stability, 3) if stability is not None else None,
                "stability_note": stab_note,
                "low_confidence": bool(cohesion < tl.MIN_COHESION),
                "leader_status": ("ok" if leader_roles else
                                  "no_limit_up" if not ups else
                                  "first_board_only" if max_boards == 1 else
                                  "insufficient_followthrough"
                                  if len(ups) < tl.LINE_LEADER_MIN_LIMIT_UPS else "unknown"),
                "roles": role_dicts,
                "members": [m.to_dict() for m in members_all],
                "leader": leader_dicts[0] if leader_dicts else None,
                "leaders": leader_dicts,
                "leader_scope": "line",
            })

    # ── 热度：多维度加权，避免只看涨停数 ──
    #   涨停数×3  ：情绪强度（最直接的"热"）
    #   平均涨幅   ：整体方向
    #   成交额分位 ：资金规模（用分位而不是绝对值，避免被权重股碾压）
    #   上涨占比×2 ：普涨程度（"这条线是不是整体在动"）
    max_amt = max((l["amount_yi"] for l in lines), default=1.0) or 1.0
    for ln in lines:
        up_ratio = 0.0
        mem = ln.get("members") or []
        if mem:
            up_ratio = sum(1 for m in mem if float(m.get("chg") or 0) > 0) / len(mem)
        heat = (
            ln["limit_up_n"] * 3.0
            + float(ln["chg"])
            + (ln["amount_yi"] / max_amt) * 5.0
            + up_ratio * 2.0
        )
        ln["heat"] = round(heat, 2)
        ln["up_ratio"] = round(up_ratio, 3)

    # ── 层级化：同一概念的多组，热度最高的是主组 ──
    by_concept: dict[str, list[dict]] = {}
    for ln in lines:
        cn = (ln.get("concept") or {}).get("name") or ""
        by_concept.setdefault(cn, []).append(ln)
    for cn, group in by_concept.items():
        group.sort(key=lambda l: l["heat"], reverse=True)
        for i, ln in enumerate(group):
            ln["primary"] = i == 0
            if i > 0:
                ln["sibling_of"] = group[0]["line_id"]
                ln["name"] = f"{ln['name']} ·子群{i + 1}"
        # 概念级汇总：一个概念的总热度，供选择器排序
        for ln in group:
            ln["concept_heat"] = group[0]["heat"]
            ln["concept_groups"] = len(group)

    # 排序：主组优先（按概念热度），子群紧跟其后
    lines.sort(key=lambda l: (
        0 if l.get("primary") else 1,
        -float(l.get("concept_heat") or l["heat"]),
    ))
    for i, ln in enumerate(lines):
        ln["line_id"] = f"CV-{i + 1:02d}"
        for r in ln.get("roles") or []:
            r["line_id"] = ln["line_id"]
        for r in ln.get("leaders") or []:
            r["line_id"] = ln["line_id"]
    return {
        "as_of": as_of,
        "lines": lines,
        "stats": {**stats, "elapsed_ms": int((time.time() - t0) * 1000)},
    }


# ───────────────────── 概念线：后台预热 + 只读缓存 ─────────────────────
_CONCEPT_CACHE: dict = {"key": "", "lines": [], "stats": {}, "at": 0.0, "warming": False}

# 概念热度历史：(概念名) -> [heat,...]，最多 40 个采样点（进程内，分钟级趋势）
_HEAT_HISTORY: dict[str, list[float]] = {}
HEAT_MAX_SAMPLES = 40
HEAT_FLAT_EPS = 1.0


def _apply_heat_trend(lines: list[dict]) -> None:
    """给每条概念线补 heat_prev / heat_delta / heat_trend，并记录本次采样。"""
    for ln in lines:
        cname = (ln.get("concept") or {}).get("name") or ""
        if not cname or not ln.get("primary"):
            continue
        hist = _HEAT_HISTORY.setdefault(cname, [])
        cur = float(ln.get("heat") or 0.0)
        if hist:
            prev = hist[-1]
            ln["heat_prev"] = round(prev, 2)
            ln["heat_delta"] = round(cur - prev, 2)
            ln["heat_trend"] = (
                "up" if cur - prev > HEAT_FLAT_EPS
                else "down" if cur - prev < -HEAT_FLAT_EPS
                else "flat"
            )
        else:
            ln["heat_trend"] = "new"
        hist.append(cur)
        del hist[:-HEAT_MAX_SAMPLES]
        # 暴露采样序列给前端画 sparkline（只在主组上）
        ln["heat_hist"] = [round(v, 2) for v in hist]
_CONCEPT_LOCK = threading.Lock()
CONCEPT_REFRESH_S = 300.0       # 5 分钟刷一次


def concept_lines_cached() -> tuple[list[dict], dict]:
    """**只读**缓存：绝不在这里做取数（会被快照构建路径调用）。"""
    with _CONCEPT_LOCK:
        return (
            list(_CONCEPT_CACHE["lines"]),
            {**_CONCEPT_CACHE["stats"], "warming": _CONCEPT_CACHE["warming"],
             "age_s": int(time.time() - _CONCEPT_CACHE["at"]) if _CONCEPT_CACHE["at"] else None},
        )


def refresh_concept_lines(svc, hot_concepts: list[dict], as_of: str = "") -> dict:
    """真正做聚类并写缓存。由后台线程调用，**不在请求路径上**。"""
    with _CONCEPT_LOCK:
        if _CONCEPT_CACHE["warming"]:
            return _CONCEPT_CACHE["stats"]
        _CONCEPT_CACHE["warming"] = True
    try:
        data = build_concept_lines(svc, hot_concepts, as_of=as_of)
        _apply_heat_trend(data.get("lines") or [])
        with _CONCEPT_LOCK:
            _CONCEPT_CACHE.update({
                "lines": data.get("lines") or [],
                "stats": data.get("stats") or {},
                "at": time.time(),
                "warming": False,
            })
        # 快照里还是"没有概念线"的旧版本 → 主动失效，让下次请求重建时带上
        try:
            drop = getattr(svc, "invalidate_snapshot", None)
            if callable(drop):
                drop()
        except Exception as exc:  # noqa: BLE001 - 失效失败不影响概念线本身
            from kagent.runtime import faults as _faults
            _faults.record('silent.live.theme_lines_source:692', exc, kind="degraded")
        return data.get("stats") or {}
    finally:
        with _CONCEPT_LOCK:
            _CONCEPT_CACHE["warming"] = False


def start_concept_warmer(svc, hot_provider) -> None:
    """启动一个守护线程：立刻预热一次，之后每 CONCEPT_REFRESH_S 刷新。"""
    def _loop() -> None:
        while True:
            ok = False
            try:
                hot = hot_provider() or []
                if hot:
                    refresh_concept_lines(svc, hot)
                    ok = True
            except Exception as exc:  # noqa: BLE001 - 预热失败不影响服务
                from kagent.runtime import faults as _faults
                _faults.record('silent.live.theme_lines_source:712', exc, kind="degraded")
            # 拿不到概念池（快照还没建好）时快速重试，别一睡就是 5 分钟
            time.sleep(CONCEPT_REFRESH_S if ok else 15.0)

    th = threading.Thread(target=_loop, name="concept-warmer", daemon=True)
    th.start()
