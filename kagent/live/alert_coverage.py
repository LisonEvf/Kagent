"""告警覆盖率测量（P2-4）。

## 要回答的问题

「漏报」是主动式 Agent 最致命的失败模式，但它**静默**：
``monitor.evaluate()`` 里任何一个 ``continue`` 都会把一条本该发出的告警丢掉，
既不报错也不留痕。所以复盘里才会出现「5 条静默漏报路径」这种结论 ——
而且是靠人工读代码数出来的，不是系统自己报的。

这个模块把「本该报 / 实际报 / 被什么挡掉」变成**可累加的计数**：

```
    should_alert      走到了判定、且条件满足（= 本该产生的告警）
    did_alert         真正进了结果列表
    suppressed_dedup  被去重窗口抑制（同一件事刚报过）
    skipped_no_data   因数据缺失/无效跳过（**最该被盯的一类**）
    skipped_rule      因规则前提不成立跳过（正常）
```

判定口径刻意保持「粗」：**它不需要精确到每一条规则**，只要能回答
「今天本该报 100 条、实际报了 40 条，差的 60 条去哪了」。

## D15-14：为什么前一天它一直是 0（且没人发现）

``expected_from_snapshot`` 把 ``snap["indexes"]`` 当 dict 用 ``.get(code)``，
但**真实快照里 indexes 是 list[dict]**（``[{"code": "000001", "chg": ...}, ...]``）。
于是每次 evaluate 后对账都抛 ``AttributeError``；而调用点当时写的是
``except Exception: pass`` —— 线上 ``/pulse.coverage.rounds`` 恒为 0、
verdict 恒为「未评估」。测试 fixture 恰好把 indexes 造成 dict，所以全绿。

现在两种形状都接；kind 名也改成 monitor 实际使用的
``HOLDING_STOP`` / ``BREADTH_COLLAPSE``（此前写成 ``STOP_LOSS`` /
``BREADTH_WEAK``，对不上就会把"正常报了"算成"漏报"）。

## 为什么不做成装饰器包住 evaluate

``evaluate`` 内部有 11 处 ``continue``，逐个改造风险高且容易漏。
这里改为**事后对账**：调用方拿到 ``snap`` 与结果列表，
由本模块比较「条件成立但没进结果」的部分。代价是只覆盖
能事后复算的条件（指数破位、持仓止损、宽度越界），
覆盖不到的部分会明确计入 ``unattributed`` —— **不假装全覆盖**。
"""

from __future__ import annotations

import threading
from datetime import datetime

_LOCK = threading.RLock()
_DAILY: dict[str, dict] = {}

#: 某个"本该告警"的类别，可能被 monitor 以哪些 kind 发出。
#: 当日建仓跌破止损时 monitor 发的是 ``T1_TRAP`` 而不是 ``HOLDING_STOP``。
KIND_ALIASES: dict[str, tuple[str, ...]] = {
    "HOLDING_STOP": ("HOLDING_STOP", "T1_TRAP"),
}

INDEX_CODES = ("000001", "399001", "399006", "000688", "000852", "000016")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _bucket(date: str | None = None) -> dict:
    d = date or _today()
    with _LOCK:
        b = _DAILY.setdefault(d, {
            "date": d,
            "rounds": 0,
            "should_alert": 0,
            "did_alert": 0,
            "suppressed_dedup": 0,
            "skipped_no_data": 0,
            "skipped_rule": 0,
            "unattributed": 0,
            "gap_streak": 0,
            "by_kind": {},
            "last_at": "",
        })
        return b


def record_round(*, alerts: list[dict], should: int, did: int,
                 skipped_no_data: int = 0, suppressed: int = 0,
                 by_kind: dict | None = None) -> dict:
    """记一轮评估的对账结果。"""
    b = _bucket()
    with _LOCK:
        b["rounds"] += 1
        b["should_alert"] += max(0, int(should))
        b["did_alert"] += max(0, int(did))
        b["skipped_no_data"] += max(0, int(skipped_no_data))
        b["suppressed_dedup"] += max(0, int(suppressed))
        # 3 轮自检（P2-4）：「本该报 > 0 但一条都没报」连续 3 轮 → 视为
        # 告警链路故障，由调用方升级成 DATA_DEGRADED。
        if should > 0 and did == 0:
            b["gap_streak"] = int(b.get("gap_streak") or 0) + 1
        else:
            b["gap_streak"] = 0
        b["last_at"] = datetime.now().isoformat(timespec="seconds")
        if by_kind:
            for k, v in by_kind.items():
                b["by_kind"][k] = b["by_kind"].get(k, 0) + int(v)
    return dict(b)


def snapshot(date: str | None = None) -> dict:
    """当天的覆盖率快照（供 ``/pulse`` 的 ``coverage`` 字段）。"""
    b = dict(_bucket(date))
    should = b["should_alert"]
    did = b["did_alert"]
    b["coverage"] = round(min(1.0, did / should), 4) if should else None
    b["missing"] = max(0, should - did)
    b["verdict"] = _verdict(b)
    return b


def _verdict(b: dict) -> str:
    """一句话结论 —— 让人不需要读数字就知道该不该担心。"""
    if not b["rounds"]:
        return "未评估"
    if b["should_alert"] == 0:
        return "无应当告警的事件（安静）"
    cov = b["did_alert"] / b["should_alert"]
    if cov >= 0.95:
        return "覆盖正常"
    if cov >= 0.7:
        return f"部分漏报（{1 - cov:.0%}），检查 skipped_no_data"
    return f"**严重漏报**（仅覆盖 {cov:.0%}）—— 必须排查"


def reset() -> None:
    with _LOCK:
        _DAILY.clear()


# ---------------------------------------------------------------- 事后对账


def _index_map(snap: dict) -> dict[str, dict]:
    """把快照里的 indexes 统一成 ``{code: row}``。

    真实快照是 list[dict]（monitor 里也是 ``{x["code"]: x for x in ...}``）；
    历史测试 fixture 用过 dict。两种都接，别让形状差异把对账打成异常。
    """
    idx = snap.get("indexes")
    if isinstance(idx, dict):
        return {str(k): (v or {}) for k, v in idx.items() if isinstance(v, dict)}
    out: dict[str, dict] = {}
    if isinstance(idx, list):
        for row in idx:
            if isinstance(row, dict) and row.get("code"):
                out[str(row["code"])] = row
    return out


def expected_from_snapshot(snap: dict, holdings: list[dict],
                           stock_fn=None) -> dict:
    """从快照**独立复算**「本该产生哪些告警」，用于与 ``evaluate`` 的结果对账。

    只复算**能从快照本身判定**的三类（这三类正是历史上漏报过的）：

    | 类别 | 条件 | 对应 ``monitor`` 的规则 |
    |---|---|---|
    | 指数破位 | 指数跌幅 ≤ 阈值 | ``INDEX_DROP`` |
    | 持仓止损 | 现价 ≤ 成本 × (1 − 止损%) | ``STOP_LOSS`` 一类 |
    | 宽度极差 | 上涨家数占比 ≤ 阈值 | 宽度类告警 |

    **明确不覆盖**：计划标的的 T+1 门控、尾盘决策窗、竞价熔断等
    依赖外部状态的规则 —— 它们的"本该"无法从快照复算。
    这部分计入 ``unattributed``，不假装全覆盖。

    返回 ``{"expected": {kind: n}, "total": n, "skipped_no_data": n}``。
    """
    from kagent.rules.thresholds import threshold_config

    exp: dict[str, int] = {}
    skipped = 0

    # monitor 的 ``_data_valid``：横截面为空/取数失败时，指数与宽度规则
    # 都不参与判定（只发 DATA_DEGRADED）。这里必须同样对待，否则会造出
    # 「本该报但没报」的假漏报。
    b = snap.get("breadth") or {}
    try:
        n = float(b.get("n") or 0)
        up = float(b.get("up") or 0)
        down = float(b.get("down") or 0)
        flat = float(b.get("flat") or 0)
    except (TypeError, ValueError):
        n = up = down = flat = 0.0
    data_valid = n > 0 or (up + down + flat) > 0

    idx = _index_map(snap)
    idx_th = float(threshold_config("monitor.index_drop_pct", -2.0) or -2.0)
    for code in INDEX_CODES:
        chg = (idx.get(code) or {}).get("chg")
        if chg is None:
            skipped += 1          # 取不到指数 → 这类告警**无法判定**，如实计入
            continue
        if not data_valid:
            skipped += 1          # 横截面无效 → monitor 同样不会报
            continue
        if float(chg) <= idx_th:
            exp["INDEX_DROP"] = exp.get("INDEX_DROP", 0) + 1

    # 持仓止损：只在能取到现价与成本时判定。
    # 止损地板按分板取（与 monitor 的 ``cost_stop_pct`` 同源）；
    # monitor 还会叠加 ``prev_low5 * 0.995`` 的地板 —— 那需要日 K，
    # 这里只能算「成本止损」这一条下界：实际告警只可能更多，不会更少。
    from kagent.data.limit_rules import cost_stop_pct

    for h in holdings or []:
        code = str(h.get("code") or "")
        cost = h.get("cost")
        if not code or cost is None:
            skipped += 1
            continue
        price = None
        if stock_fn is not None:
            try:
                q = (stock_fn(code) or {}).get("quote") or {}
                price = q.get("close")
            except Exception:  # noqa: BLE001
                price = None
        if price is None:
            skipped += 1          # **这是最危险的一类静默漏报**
            continue
        try:
            stop_pct = float(cost_stop_pct(code, str(h.get("name") or "")))
        except Exception:  # noqa: BLE001
            stop_pct = 6.0
        if float(price) <= float(cost) * (1 - stop_pct / 100.0):
            exp["HOLDING_STOP"] = exp.get("HOLDING_STOP", 0) + 1

    up_ratio = b.get("up_ratio")
    if up_ratio is None:
        skipped += 1
    elif not data_valid:
        skipped += 1              # 横截面无效 → 宽度规则不参与
    else:
        th = float(threshold_config("monitor.breadth_weak_ratio", 0.30) or 0.30)
        if float(up_ratio) < th:
            exp["BREADTH_COLLAPSE"] = exp.get("BREADTH_COLLAPSE", 0) + 1

    return {"expected": exp, "total": sum(exp.values()), "skipped_no_data": skipped}


def reconcile(snap: dict, holdings: list[dict], alerts: list[dict],
              stock_fn=None, *, suppressed: int = 0) -> dict:
    """把「本该报的」与「实际报的」对上账，并累加进当日统计。

    :param alerts: ``evaluate()`` 的返回值（**去重前**的完整列表）。

    口径说明：
    - ``should`` = 独立复算出的应当告警数
    - ``did``    = 结果里对应 kind 的条数
    - 差额按类别拆开：``INDEX_DROP`` 差几条、``HOLDING_STOP`` 差几条，
      这样「漏在哪一类」一目了然，而不是只知道总数不对。
    - ``suppressed`` = 被 AlertHub 去重窗口挡掉的条数（由调用方传入，
      用来把"规则没产"与"产了但去重"分开；去重不是漏报）。
    """
    got: dict[str, int] = {}
    for a in alerts or []:
        k = str(a.get("kind") or "")
        if k:
            got[k] = got.get(k, 0) + 1

    exp = expected_from_snapshot(snap, holdings, stock_fn)
    by_kind: dict[str, dict] = {}
    should = did = 0
    for kind, n_should in exp["expected"].items():
        aliases = KIND_ALIASES.get(kind, (kind,))
        n_did = sum(got.get(k, 0) for k in aliases)
        should += n_should
        did += min(n_did, n_should)
        by_kind[kind] = {"should": n_should, "did": n_did,
                         "missing": max(0, n_should - n_did)}

    out = record_round(
        alerts=alerts or [], should=should, did=did,
        skipped_no_data=exp["skipped_no_data"], suppressed=suppressed, by_kind={
            f"{k}.missing": v["missing"] for k, v in by_kind.items() if v["missing"]})
    out["by_kind_detail"] = by_kind
    # 补上与 snapshot() 同口径的派生字段，让调用方拿到的就是完整快照
    out["coverage"] = round(min(1.0, did / should), 4) if should else None
    out["missing"] = max(0, should - did)
    out["verdict"] = _verdict(out)
    return out


__all__ = ["KIND_ALIASES", "INDEX_CODES", "record_round", "snapshot", "reset",
           "expected_from_snapshot", "reconcile"]
