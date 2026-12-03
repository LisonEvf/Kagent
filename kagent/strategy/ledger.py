"""信号账本（ledger）：把「系统说过的每一句话」变成可回放的对象，并统一事后兑现。

## 为什么需要它

系统里现在有三类「说过的话」，分别躺在三个地方、三种格式里：

| 说法 | 落盘位置 | 能否事后兑现 |
|---|---|---|
| 判断卡（J1~J5） | `data/memory/judgement_history.jsonl` | 只有盘中徽章，**没有 T+N 收益** |
| 交易计划（买点/止损/目标） | 只存在于 `/action` 的内存缓存 | 缓存一过就没了，**无法统计策略胜率** |
| 建仓信号（PLAN_ENTRY） | 只通过 SSE 推送 | 推完即失，**事后无法回查** |

于是凯利只能拿先验胜率（0.35）硬算，RSI 也没有「策略层面」的样本——
这正是「3 个需要」里第 1 个（真实胜率）卡住的根因。

## 做法

1. **快照当日起点**：每天第一次生成快照时，把当天真正给出的判断卡与交易计划
   **冻结**成一条 ``SignalDay``（只追加、同日幂等），路径
   ``data/memory/signal_ledger.jsonl``；
2. **事后回放**：按 T+1 / T+3 / T+5 交易日拉日 K，算出每一项的实际兑现
   （计划按「买点成交假设」算，判断卡按其 ``codes`` 的等权收益算）；
3. **统计**：计划层 → 胜率/盈亏比（喂给凯利）；判断层 → 方向命中率、主题校准。

## 口径（必须写清楚，否则统计会骗人）

- **计划成交假设**：``entry_zone`` 内的价格在 T+0 收盘后挂单，T+1 若
  ``最低价 ≤ 买点上沿`` 视为成交，成交价 = ``min(开盘价, 买点上沿)``；
  否则视为**未成交**（不按收盘价假装买到了——这是我们一直在强调的「可执行性」）；
- **收益**：成交价 → T+1 / T+3 / T+5 收盘；
- **胜负**：T+1 收益 > 0 记「赢」，否则记「输」（与 FIFO 成交统计同口径）；
- 数据不足（停牌/上市不足 N 日）→ 该项 ``status=pending`` 或 ``skipped``，**不猜**。
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

LEDGER_PATH = Path("data/memory/signal_ledger.jsonl")
OFFSETS = (1, 3, 5)
_LOCK = threading.RLock()
MAX_READ = 400


# ---------------------------------------------------------------- 冻结当日信号

def _read_lines(path: Path | None = None) -> list[dict]:
    path = path or LEDGER_PATH
    if not path.exists():
        return []
    rows: list[dict] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return rows


def _append_rows(rows: list[dict], path: Path | None = None) -> None:
    path = path or LEDGER_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def freeze(
    *,
    as_of: str,
    cards: list[dict],
    plans: list[dict],
    playbook: dict | None = None,
    regime: dict | None = None,
    path: Path | None = None,
) -> int:
    """把当日判断卡 + 交易计划冻结成账本行（同日幂等，只追加）。返回新增条数。"""
    with _LOCK:
        existing = {(r.get("as_of"), r.get("kind"), r.get("ref_id")) for r in _read_lines(path)}
        stamp = datetime.now().isoformat(timespec="seconds")
        rows: list[dict] = []
        for c in cards or []:
            ref = c.get("id")
            if not ref or (as_of, "card", ref) in existing:
                continue
            rows.append({
                "as_of": as_of, "kind": "card", "ref_id": ref, "frozen_at": stamp,
                "title": c.get("title"), "stance": c.get("stance"),
                "confidence": c.get("confidence"), "theme": c.get("theme"),
                "codes": [str(x) for x in (c.get("codes") or [])][:5],
                "status": c.get("status"),
            })
        for p in plans or []:
            code = str(p.get("code") or "")
            if not code or (as_of, "plan", f"{code}:{as_of}") in existing:
                continue
            ex = p.get("actionability") or {}
            k = p.get("kelly") or {}
            try:
                zone = [float(x) for x in (p.get("entry") or {}).get("zone") or []][:2]
            except (TypeError, ValueError):
                zone = []
            rows.append({
                "as_of": as_of, "kind": "plan", "ref_id": f"{code}:{as_of}", "frozen_at": stamp,
                "code": code, "name": p.get("name"),
                "stance": p.get("stance"),
                "zone": zone if len(zone) == 2 else None,
                "stop": (p.get("stop") or {}).get("price"),
                "target1": (p.get("target") or {}).get("t1"),
                "tradable": bool(ex.get("tradable")) and not bool(ex.get("entry_unreachable")),
                "exec_level": ex.get("level"),
                "kelly_pct": k.get("pct"),
            })
        if playbook:
            ref = f"pb:{as_of}"
            # 幂等：同一交易日的 playbook 行只保留第一次（之前这里没查重，
            # 每次轮询都会追加一行，实测一天能堆出 30 行，污染台账与历史页）
            if (as_of, "playbook", ref) not in existing:
                rows.append({
                    "as_of": as_of, "kind": "playbook", "ref_id": ref, "frozen_at": stamp,
                    "action": playbook.get("action"),
                    "max_total": playbook.get("max_total"),
                    "regime": (regime or {}).get("state") or (playbook.get("regime") or {}).get("state"),
                    "gate": (playbook.get("gate") or {}).get("verdict"),
                    "blocked_n": len(playbook.get("blocked") or []),
                })
        if rows:
            _append_rows(rows, path)
        return len(rows)


def read(path: Path | None = None) -> list[dict]:
    return _read_lines(path)[-MAX_READ:]


def _signal_counts(alerts: list[dict]) -> dict:
    counts: dict[str, dict] = {}
    for a in alerts or []:
        kind = str(a.get("kind") or "")
        if not kind.startswith("PLAN_"):
            continue
        slot = counts.setdefault(kind, {"n": 0, "names": []})
        slot["n"] += 1
        name = str(a.get("name") or a.get("code") or "")
        if name and name not in slot["names"]:
            slot["names"].append(name)
    return {k: {"n": v["n"], "names": v["names"][:5]} for k, v in counts.items()}


def freeze_alerts(*, as_of: str, alerts: list[dict], path: Path | None = None) -> int:
    """把当日「建仓/停止建仓/等回踩」信号计数冻结成一行（同日只写一次）。

    这些信号只在 SSE 里闪过，不留痕就再也查不到——而它们恰恰是「系统建议我
    今天动手了吗」的直接证据。只记**计数与标的**，不记逐条明细（防刷屏）。
    """
    counts = _signal_counts(alerts)
    if not counts:
        return 0
    with _LOCK:
        existing = {(r.get("as_of"), r.get("kind"), r.get("ref_id")) for r in _read_lines(path)}
        ref = f"alerts:{as_of}"
        if (as_of, "alerts", ref) in existing:
            return 0
        row = {"as_of": as_of, "kind": "alerts", "ref_id": ref,
               "frozen_at": datetime.now().isoformat(timespec="seconds"),
               "counts": counts}
        _append_rows([row], path)
        return 1


# ---------------------------------------------------------------- 回放兑现

@dataclass
class Outcome:
    """一条信号的兑现结果。"""

    kind: str
    ref_id: str
    as_of: str
    status: str = "pending"          # pending | filled | not_filled | skipped | done
    entry_price: float | None = None
    returns: dict = field(default_factory=dict)   # {1: -1.2, 3: 3.4, 5: 5.1}
    win: bool | None = None          # 以 T+1 收益判定
    note: str = ""

    def to_dict(self) -> dict:
        return {"kind": self.kind, "ref_id": self.ref_id, "as_of": self.as_of,
                "status": self.status, "entry_price": self.entry_price,
                "returns": {str(k): v for k, v in self.returns.items()},
                "win": self.win, "note": self.note}


def resolve_plan(row: dict, bars_list: list[dict]) -> Outcome:
    """回放一条交易计划：T+1 是否按买点成交 → T+1/3/5 收益。"""
    from kagent.strategy import history_data as hd

    as_of = row.get("as_of") or ""
    out = Outcome(kind="plan", ref_id=row.get("ref_id") or "", as_of=as_of)
    zone = row.get("zone")
    if not row.get("tradable"):
        out.status = "skipped"
        out.note = f"当日不可执行（{row.get('exec_level') or '买不到'}），不计入统计"
        return out
    if not zone or len(zone) != 2:
        out.status = "skipped"
        out.note = "缺买点区间"
        return out
    if not hd.has_horizon(as_of, bars_list, 1):
        out.status = "pending"
        out.note = "还没有 T+1 日线，无法判定是否成交"
        return out
    days = hd.trading_days(bars_list)
    i0 = days.index(as_of)
    try:
        bar1 = bars_list[i0 + 1]
    except IndexError:
        out.status = "pending"
        out.note = "缺 T+1 日线"
        return out
    hi = float(zone[1])
    if bar1["l"] > hi:
        out.status = "not_filled"
        out.note = f"T+1 最低 {bar1['l']:.2f} 高于买点上沿 {hi:.2f}，未成交"
        return out
    entry = min(bar1["o"], hi) if bar1["o"] > 0 else hi
    out.status = "filled"
    out.entry_price = round(entry, 3)
    for n in OFFSETS:
        if i0 + n >= len(days):
            continue
        r = _ret_from_entry(bars_list, entry, days[i0 + n])
        if r is not None:
            out.returns[n] = r
    r1 = out.returns.get(1)
    if r1 is not None:
        out.win = r1 > 0
    return out


def days_close(bars_list: list[dict], date: str) -> float | None:
    for b in bars_list:
        if b["d"] == date:
            return b["c"]
    return None


def _ret_from_entry(bars_list: list[dict], entry: float, date: str) -> float | None:
    close = days_close(bars_list, date)
    if not close or not entry:
        return None
    return round((close / entry - 1) * 100, 3)


def resolve_card(row: dict, bars_map: dict[str, list[dict]]) -> Outcome:
    """回放一条判断卡：其 ``codes`` 的等权收益（无 codes 则跳过）。"""
    from kagent.strategy import history_data as hd

    as_of = row.get("as_of") or ""
    out = Outcome(kind="card", ref_id=row.get("ref_id") or "", as_of=as_of)
    codes = [c for c in (row.get("codes") or []) if c in bars_map]
    if not codes:
        out.status = "skipped"
        out.note = "卡片未绑定标的（宏观判断），不计入方向命中统计"
        return out
    for n in OFFSETS:
        vals = []
        for code in codes:
            bl = bars_map[code]
            days = hd.trading_days(bl)
            if as_of not in days:
                continue
            i0 = days.index(as_of)
            if i0 + n >= len(days):
                continue
            r = hd.return_between(bl, days[i0], days[i0 + n])
            if r is not None:
                vals.append(r)
        if vals:
            out.returns[n] = round(sum(vals) / len(vals), 3)
    if not out.returns:
        out.status = "pending"
        out.note = "行情不足"
        return out
    out.status = "done"
    r1 = out.returns.get(1)
    side = str(row.get("stance") or "").upper()
    if r1 is not None:
        if side == "ATTACK":
            out.win = r1 > 0
        elif side == "DEFEND":
            out.win = r1 < 0
        else:
            out.win = None     # OBSERVE 不预测方向，不判输赢
    return out