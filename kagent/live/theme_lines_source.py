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

from kagent.live import theme_lines as tl
from kagent.live.service import MARKET, PERIOD, bare_code, market_of

_LOCK = threading.RLock()
_CACHE: dict[str, dict] = {}          # as_of -> {lines, at}
_NAME_CACHE: dict[str, dict] = {}     # fingerprint -> {name, by}
_HISTORY: list[list[list[str]]] = []  # 最近几次快照的簇（算稳定性用）
MAX_HISTORY = 8

# 命名时喂给模型的代表股数量（太多会稀释主题，太少不具代表性）
NAME_SAMPLE = 10


def _fingerprint(names: list[str]) -> str:
    return hashlib.sha1("|".join(sorted(names)).encode()).hexdigest()[:16]


def _fetch_returns(svc, codes: list[str], window: int) -> dict[str, list[float]]:
    """取 window+1 根日线 → 对数收益（去市场均值由调用方做）。"""
    out: dict[str, list[float]] = {}
    client = svc.client()
    for code in codes:
        try:
            kl = client.stock_kline(market_of(code), code, PERIOD.DAILY,
                                    start=0, count=window + 1)
        except Exception:  # noqa: BLE001 - 单只失败不影响整体
            continue
        arr = [float(k.get("close") or 0) for k in (kl or [])]
        if len(arr) < window + 1 or any(v <= 0 for v in arr):
            continue
        out[code] = [(arr[i] / arr[i - 1] - 1) for i in range(1, len(arr))]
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
    """首次封板时间。取不到就返回空 dict（角色判定会退化，不会编造）。"""
    out: dict[str, str] = {}
    client = svc.client()
    for code in codes:
        try:
            rows = client.stock_unusual(MARKET.SH if code.startswith(("6", "9")) else MARKET.SZ)
        except Exception:  # noqa: BLE001
            return {}
        try:
            for r in (rows or []):
                if bare_code(str(r.get("code") or "")) == code:
                    t = str(r.get("time") or r.get("datetime") or "")
                    if t:
                        out[code] = t[-8:]
                    break
        except Exception:  # noqa: BLE001
            continue
    return out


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
        res = provider.complete(
            [{"role": "user", "content": prompt}],
            temperature=0.2, max_tokens=32, json_mode=False,
        )
        raw = str(getattr(res, "text", "") or "").strip()
        name = raw.splitlines()[0].strip().strip("「」\"'。.,，")
        name = "".join(ch for ch in name if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")[:12]
        if 2 <= len(name) <= 12:
            with _LOCK:
                _NAME_CACHE[key] = {"name": name, "by": "llm"}
            return name, "llm"
    except Exception:  # noqa: BLE001 - 命名失败退回缩写，不影响题材线本身
        pass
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
    pool = sorted(rows_by_code.values(), key=lambda r: -(r.get("amount") or 0))[:pool_n]
    codes = [str(r["code"]) for r in pool]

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
        roles = tl.assign_roles(members, rows_by_code, boards_by_code)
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
        boards_vals = [int(boards_by_code.get(c, 1) or 1) for c in members
                       if c in rows_by_code and rows_by_code[c].get("is_limit_up")]
        max_boards = max(boards_vals) if boards_vals else 0
        rep = roles[0].code
        stability, note = tl.compute_stability(hist[:-1], rep)

        line = tl.ThemeLine(
            line_id=f"TL-{i + 1:02d}",
            codes=members,
            chg=chg, limit_up_n=len(ups), amount_yi=amt,
            max_boards=max_boards, cohesion=cohesion,
            roles=roles, stability=stability, stability_note=note,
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


__all__ = ["build_lines", "clear_cache", "name_line"]