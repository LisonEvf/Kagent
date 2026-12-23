"""历史记忆（memory）：把「每天说过的话」存成可回放的历史，供 UI 查询与 RSI 取数。

## 它解决什么

用户的问题：「消息足够全，但缺历史——不知道系统过去判断得准不准，也没法回查」。
系统原本只有三处零散记录（判断历史 jsonl、成交回单、当日内存缓存），
彼此口径不同、不能互相印证，RSI 也就拿不到「策略层面」的样本。

本模块把每个交易日压成**一行可回放的档案** ``DayArchive``：

| 段 | 内容 | 来源 |
|---|---|---|
| 市场 | 指数/宽度/量能/大小盘/结构/涨跌停/成交额 | 当日快照或**从日 K 反推** |
| 策略 | 市场状态（结构市/轮动）、门控结论、今日动作、总仓上限、被拦标的 | signal_ledger 的 playbook 行 |
| 判断 | J1~J5 标题、立场、置信度、盘中徽章 | judgement_history.jsonl × 当日判断卡 |
| 计划 | 买点/止损/目标/可执行性/凯利仓位 | signal_ledger 的 plan 行 |
| 兑现 | T+1/T+3/T+5 实际收益、是否成交、方向是否正确 | 日 K 回放（``ledger.resolve_*``） |
| 交易 | 当日成交回单笔数与金额 | fills_store |

## 硬约束

- **只读历史，绝不改写历史判定**（plan §0-5）：徽章只来自当时的验证引擎，
  本模块只做「事后兑现」的附加记录；
- **缺数据就留空**：没有快照的日子（例如几天没开机）从日 K 反推市场段，
  标 ``source="bars_derived"``；连行情都没有就整日不做结论，不猜；
- **口径统一**：计划兑现与凯利胜率共用 ``ledger`` 的同一套回放函数，
  避免「历史页显示胜率 60%、凯利却用 35%」这种自相矛盾。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from kagent.strategy import history_data as hd
from kagent.strategy import history_stats, ledger
from kagent.paths import data_root

INDEX_CODES = {
    "sh": "000001", "sz": "399001", "cyb": "399006",
    "kc50": "000688", "zz1000": "000852", "sz50": "000016",
}
INDEX_LABEL = {
    "sh": "上证指数", "sz": "深证成指", "cyb": "创业板指",
    "kc50": "科创50", "zz1000": "中证1000", "sz50": "上证50",
}

# 绝对路径：冻结态走 %LOCALAPPDATA%/Kagent/data，不能依赖启动时的 CWD。
JUDGEMENT_PATH = data_root() / "memory" / "judgement_history.jsonl"
MAX_DAYS = 120


# ---------------------------------------------------------------- 数据读取

def _read_jsonl(path: Path) -> list[dict]:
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


def _pct(a: float, b: float) -> float:
    return round((b / a - 1) * 100, 2) if a else 0.0


def _bars_for(code: str, client) -> list[dict]:
    """取日 K；没有实时连接时退回磁盘缓存（离线/降级也要能回放历史）。

    ``client is None`` 的情况真实存在：数据源断线、或历史页在盘后离线打开。
    此时若直接返回空，历史页会把「有缓存数据」显示成「行情不足」。
    """
    return hd.bars(code, client)


# ---------------------------------------------------------------- 市场段

def market_from_snapshot(snap: dict) -> dict:
    """当日快照 → 市场段（有快照时优先用快照，字段最全）。"""
    b = snap.get("breadth") or {}
    liq = snap.get("liquidity") or {}
    size = snap.get("size_bias") or {}
    idx = {x.get("code"): x for x in (snap.get("indexes") or [])}
    hot = [h.get("name") for h in (snap.get("hot_concepts") or [])[:3]]
    return {
        "source": "snapshot",
        "data_source": ("rebuilt_close" if snap.get("_rebuilt_actual")
                        else "snapshot"),
        "snapshot_saved_at": snap.get("saved_at"),
        "date": snap.get("as_of"),
        "indices": {k: {"name": INDEX_LABEL[k], "chg": (idx.get(v) or {}).get("chg")}
                    for k, v in INDEX_CODES.items()},
        "breadth": {"up": b.get("up"), "down": b.get("down"), "up_ratio": b.get("up_ratio"),
                    "limit_up": b.get("limit_up"), "limit_down": b.get("limit_down")},
        "liquidity": {"amount_yi": liq.get("amount_yi"), "ratio": liq.get("ratio"),
                      "state": liq.get("state")},
        "size_bias": {"spread": size.get("spread"), "state": size.get("state")},
        "structure": (snap.get("structure") or {}).get("type"),
        "hot_concepts": hot,
        "limit_up_premium": snap.get("limit_up_premium"),
    }


def market_from_bars(date: str, index_bars: dict[str, list[dict]]) -> dict | None:
    """没有快照的日子：从指数日 K 反推「指数涨跌 + 是否普涨」，标 ``bars_derived``。"""
    indices: dict[str, dict] = {}
    valid = 0
    for key, bars_list in index_bars.items():
        days = hd.trading_days(bars_list)
        if date not in days:
            continue
        i = days.index(date)
        if i == 0:
            continue
        r = hd.return_between(bars_list, days[i - 1], date)
        if r is None:
            continue
        indices[key] = {"name": INDEX_LABEL.get(key, key), "chg": r}
        valid += 1
    if valid == 0:
        return None
    cyb = (indices.get("cyb") or {}).get("chg")
    sh = (indices.get("sh") or {}).get("chg")
    tech = (indices.get("kc50") or {}).get("chg")
    up_ratio = None
    if cyb is not None and sh is not None:
        # 指数口径的粗代理：创业板强于上证 → 题材/小盘占优（与快照的 breadth 不可混用）
        up_ratio = None
    return {
        "source": "bars_derived",
        "date": date,
        "indices": indices,
        "breadth": {"up": None, "down": None, "up_ratio": up_ratio,
                    "limit_up": None, "limit_down": None},
        "liquidity": {"amount_yi": None, "ratio": None, "state": None},
        "size_bias": {"spread": (round(sh - (tech or 0), 2) if sh is not None and tech is not None else None),
                      "state": None},
        "structure": None,
        "hot_concepts": [],
        "note": "该日无快照，市场段从指数日 K 反推（宽度/量能字段为空）",
    }


# ---------------------------------------------------------------- 档案构建

@dataclass
class DayArchive:
    date: str
    market: dict = field(default_factory=dict)
    strategy: dict = field(default_factory=dict)
    judgements: list = field(default_factory=list)
    plans: list = field(default_factory=list)
    outcomes: list = field(default_factory=list)
    signals: dict = field(default_factory=dict)
    trades: dict = field(default_factory=dict)
    trail: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "date": self.date, "market": self.market, "strategy": self.strategy,
            "judgements": self.judgements, "plans": self.plans,
            "outcomes": self.outcomes, "signals": self.signals,
            "trades": self.trades, "trail": self.trail, "warnings": self.warnings,
        }


def _judgement_rows(date: str, cards_by_date: dict[str, list[dict]],
                    history: list[dict]) -> list[dict]:
    rows: list[dict] = []
    seen: set[str] = set()
    for c in cards_by_date.get(date, []):
        cid = c.get("id")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        rows.append({
            "id": cid, "theme": c.get("theme"), "title": c.get("title"),
            "stance": c.get("stance"), "confidence": c.get("confidence"),
            "status": c.get("status"), "source": "live",
        })
    # 日终快照（mode != trail）优先于盘中轨迹——先收集日终，再补轨迹里独有的卡
    daily = [h for h in history if h.get("as_of") == date
             and str(h.get("mode") or "eod") != "trail"]
    trail = [h for h in history if h.get("as_of") == date
             and str(h.get("mode") or "eod") == "trail"]
    for h in daily + trail:
        if h.get("card_id") in seen:
            continue
        seen.add(h.get("card_id"))
        rows.append({
            "id": h.get("card_id"), "theme": h.get("theme"), "title": h.get("title"),
            "stance": h.get("stance"), "confidence": h.get("confidence"),
            "status": h.get("status"), "source": "history",
        })
    return rows[:8]


def _trail_for(date: str, history: list[dict]) -> list[dict]:
    """当日**盘中轨迹**：每张卡按时间排列的姿态/置信度变化（D12-04）。

    没有轨迹时返回空列表——历史里只会有日终快照，界面不应假装有盘中过程。
    """
    rows = [h for h in history if h.get("as_of") == date
            and str(h.get("mode") or "eod") == "trail"]
    if not rows:
        return []
    # 日终快照作为「起点」参与摆动计算：否则只有 1 个轨迹点时 swing 恒为 None，
    # 而用户最关心的恰恰是「从 10:41 到 14:09 变了多少」。
    baseline = {h.get("card_id"): h for h in history
                if h.get("as_of") == date and str(h.get("mode") or "eod") != "trail"}
    by_card: dict[str, list[dict]] = {}
    for h in rows:
        by_card.setdefault(str(h.get("card_id")), []).append({
            "at": str(h.get("at") or "")[11:16],
            "stance": h.get("stance"),
            "confidence": h.get("confidence"),
            "status": h.get("status"),
            "title": h.get("title"),
        })
    out = []
    for cid, pts in by_card.items():
        pts.sort(key=lambda p: p["at"])
        confs = [p["confidence"] for p in pts if p.get("confidence") is not None]
        base = baseline.get(cid)
        if base is not None and base.get("confidence") is not None:
            confs.append(base["confidence"])
        out.append({
            "card_id": cid,
            "n": len(pts),
            "first": pts[0],
            "last": pts[-1],
            "baseline": ({"at": str(base.get("at") or "")[11:16],
                          "stance": base.get("stance"),
                          "confidence": base.get("confidence"),
                          "status": base.get("status")} if base else None),
            "conf_swing": round(max(confs) - min(confs), 3) if len(confs) >= 2 else None,
            "points": pts,
        })
    out.sort(key=lambda x: -(x["conf_swing"] or 0))
    return out


def build_archive(date: str, *, client, snapshots: dict[str, dict] | None = None,
                  cards_by_date: dict[str, list[dict]] | None = None,
                  fills: list[dict] | None = None,
                  ledger_rows: list[dict] | None = None,
                  history: list[dict] | None = None,
                  index_bars: dict[str, list[dict]] | None = None) -> DayArchive:
    """构建单日档案（纯函数式拼装，取数由调用方注入，便于测试）。"""
    arc = DayArchive(date=date)
    snapshots = snapshots or {}
    cards_by_date = cards_by_date or {}
    ledger_rows = [r for r in (ledger_rows or []) if r.get("as_of") == date]
    history = history if history is not None else _read_jsonl(JUDGEMENT_PATH)

    # 市场
    snap = snapshots.get(date)
    if snap:
        arc.market = market_from_snapshot(snap)
        if str(snap.get("source") or "").startswith("bars_derived"):
            arc.market["source"] = "bars_derived"
            arc.market["note"] = snap.get("note") or "补建日：市场段从指数日 K 反推"
    else:
        idx_bars = index_bars or {}
        derived = market_from_bars(date, idx_bars)
        if derived is None:
            arc.warnings.append("该日既无快照也无指数行情，市场段留空")
            arc.market = {"source": "missing", "date": date}
        else:
            arc.market = derived

    # 策略（playbook 行）
    for row in ledger_rows:
        if row.get("kind") == "playbook":
            arc.strategy = {
                "regime": row.get("regime"), "gate": row.get("gate"),
                "action": row.get("action"), "max_total": row.get("max_total"),
                "blocked_n": row.get("blocked_n"),
            }
        elif row.get("kind") == "alerts":
            arc.signals = row.get("counts") or {}

    # 判断
    arc.judgements = _judgement_rows(date, cards_by_date, history)
    arc.trail = _trail_for(date, history)
    if not arc.judgements:
        arc.warnings.append("该日没有判断卡记录")
    elif arc.strategy:
        # 策略段存在时补上「当时的状态」，方便和历史判断并排看
        arc.strategy.setdefault("structure", (arc.market or {}).get("structure"))

    # 计划 + 兑现
    plan_rows = [r for r in ledger_rows if r.get("kind") == "plan"]
    card_rows = [r for r in ledger_rows if r.get("kind") == "card"]
    if plan_rows:
        codes = sorted({str(r.get("code")) for r in plan_rows if r.get("code")})
        bars_map = {c: _bars_for(c, client) for c in codes}
        for r in plan_rows:
            bl = bars_map.get(str(r.get("code"))) or []
            arc.plans.append(dict(r))
            arc.outcomes.append(ledger.resolve_plan(r, bl).to_dict())
    if card_rows:
        codes = sorted({c for r in card_rows for c in (r.get("codes") or [])})
        bars_map = {c: _bars_for(c, client) for c in codes}
        for r in card_rows:
            arc.outcomes.append(ledger.resolve_card(r, bars_map).to_dict())

    # 交易
    day_fills = [f for f in (fills or []) if str(f.get("date")) == date]
    if day_fills:
        buy = sum(float(f.get("price") or 0) * float(f.get("shares") or 0)
                  for f in day_fills if f.get("side") == "buy")
        sell = sum(float(f.get("price") or 0) * float(f.get("shares") or 0)
                   for f in day_fills if f.get("side") == "sell")
        arc.trades = {
            "n": len(day_fills),
            "buy_n": sum(1 for f in day_fills if f.get("side") == "buy"),
            "sell_n": sum(1 for f in day_fills if f.get("side") == "sell"),
            "buy_amount": round(buy, 2), "sell_amount": round(sell, 2),
        }
    return arc


# ---------------------------------------------------------------- 顶层：时间线 + 统计

def timeline(*, client, snapshots: dict[str, dict], cards_by_date: dict[str, list[dict]],
             fills: list[dict], ledger_rows: list[dict], history: list[dict],
             limit: int = 60) -> dict:
    """历史时间线：按交易日倒序，返回每日**摘要**（不展开明细，供列表页）。"""
    dates: set[str] = set()
    dates.update(d for d in snapshots if d)
    dates.update(c.get("as_of") for c in history if c.get("as_of"))
    dates.update(r.get("as_of") for r in ledger_rows if r.get("as_of"))
    dates.update(str(f.get("date")) for f in fills if f.get("date"))
    ordered = sorted(dates, reverse=True)[:MAX_DAYS]

    items: list[dict] = []
    for d in ordered[:limit]:
        arc = build_archive(d, client=client, snapshots=snapshots, cards_by_date=cards_by_date,
                            fills=fills, ledger_rows=ledger_rows, history=history)
        plans = arc.plans or []
        filled = [o for o in arc.outcomes if o["kind"] == "plan" and o["status"] == "filled"]
        wins = [o for o in filled if o.get("win")]
        items.append({
            "date": d,
            "structure": (arc.market or {}).get("structure"),
            "regime": (arc.strategy or {}).get("regime"),
            "action": (arc.strategy or {}).get("action"),
            "up_ratio": ((arc.market or {}).get("breadth") or {}).get("up_ratio"),
            "limit_up": ((arc.market or {}).get("breadth") or {}).get("limit_up"),
            "amount_yi": ((arc.market or {}).get("liquidity") or {}).get("amount_yi"),
            "judgements_n": len(arc.judgements),
            "confirmed": sum(1 for j in arc.judgements if j.get("status") == "CONFIRMED"),
            "falsified": sum(1 for j in arc.judgements if j.get("status") == "FALSIFIED"),
            "plans_n": len(plans),
            "filled_n": len(filled),
            "wins_n": len(wins),
            "trades_n": (arc.trades or {}).get("n", 0),
            "trail_n": len({t["card_id"] for t in (arc.trail or [])}),
            "market_source": (arc.market or {}).get("source"),
        })
    return {"items": items, "total_days": len(ordered),
            "range": [ordered[-1], ordered[0]] if ordered else None}


def stats(*, fills: list[dict], ledger_rows: list[dict], client,
          cards_by_date: dict[str, list[dict]] | None = None,
          history: list[dict] | None = None) -> dict:
    """统计：交易层（成交回单）+ 策略层（账本回放）+ 判断层（主题校准）。"""
    cards_by_date = cards_by_date or {}
    history = history if history is not None else _read_jsonl(JUDGEMENT_PATH)

    # ---- ① 交易层：FIFO 配对 ----
    trade = history_stats.trade_stats(fills)

    # ---- ② 策略层：账本里的计划按 T+1 兑现 ----
    plan_rows = [r for r in ledger_rows if r.get("kind") == "plan"]
    codes = sorted({str(r.get("code")) for r in plan_rows if r.get("code")})
    bars_map = {c: _bars_for(c, client) for c in codes}
    filled, wins, losses, skipped = 0, 0, 0, 0
    rets: list[float] = []
    for r in plan_rows:
        o = ledger.resolve_plan(r, bars_map.get(str(r.get("code"))) or [])
        if o.status == "filled":
            filled += 1
            r1 = o.returns.get(1)
            if r1 is not None:
                rets.append(r1)
                if r1 > 0:
                    wins += 1
                else:
                    losses += 1
        elif o.status in ("skipped", "not_filled"):
            skipped += 1
    win_rets = [x for x in rets if x > 0]
    loss_rets = [x for x in rets if x <= 0]
    strategy = {
        "plans_frozen": len(plan_rows),
        "filled": filled, "wins": wins, "losses": losses, "skipped": skipped,
        "win_rate": round(wins / filled, 4) if filled else None,
        "avg_win_pct": round(sum(win_rets) / len(win_rets), 3) if win_rets else None,
        "avg_loss_pct": round(sum(loss_rets) / len(loss_rets), 3) if loss_rets else None,
        "payoff_b": (round((sum(win_rets) / len(win_rets)) / abs(sum(loss_rets) / len(loss_rets)), 3)
                     if win_rets and loss_rets and sum(loss_rets) else None),
        "sufficient": filled >= history_stats.MIN_PAIRED,
        "min_paired": history_stats.MIN_PAIRED,
    }

    # ---- ③ 判断层：主题采信率 vs 平均置信度（校准） ----
    # 只用唯一日终卡：judgement_history 里同一张卡被 trail 重记几十次，行级
    # 统计把“同一张卡持续 CONFIRMED”当成几十个独立样本（审计实测 99.7%）。
    by_theme: dict[str, dict] = {}
    final_by_key: dict[tuple[str, str], dict] = {}
    now = datetime.now()
    today = now.date().isoformat()
    try:
        from kagent.live import verdict_ledger

        invalid = set(verdict_ledger.invalid_ids())
    except Exception:  # noqa: BLE001
        invalid = set()
    for idx, h in enumerate(history):
        if h.get("mode") == "trail":
            continue
        cid = str(h.get("card_id") or h.get("id") or "")
        as_of = str(h.get("as_of") or "")
        if as_of == today and now.hour < 15:
            continue
        if cid and cid in invalid:
            continue
        key = (as_of, cid) if cid else ("", f"row-{idx}")
        final_by_key[key] = h
    for h in final_by_key.values():
        theme = h.get("theme") or "其他"
        slot = by_theme.setdefault(theme, {"theme": theme, "total": 0, "confirmed": 0,
                                           "falsified": 0, "conf_sum": 0.0, "conf_n": 0})
        slot["total"] += 1
        st = h.get("status")
        if st == "CONFIRMED":
            slot["confirmed"] += 1
        elif st == "FALSIFIED":
            slot["falsified"] += 1
        try:
            slot["conf_sum"] += float(h.get("confidence") or 0)
            slot["conf_n"] += 1
        except (TypeError, ValueError):
            pass
    themes = []
    for slot in by_theme.values():
        decided = slot["confirmed"] + slot["falsified"]
        avg_conf = round(slot["conf_sum"] / slot["conf_n"], 3) if slot["conf_n"] else None
        rate = round(slot["confirmed"] / decided, 3) if decided else None
        themes.append({
            "theme": slot["theme"], "total": slot["total"], "decided": decided,
            "confirmed": slot["confirmed"], "falsified": slot["falsified"],
            "confirmed_rate": rate, "avg_confidence": avg_conf,
            "calibration": round(rate - avg_conf, 3) if rate is not None and avg_conf is not None else None,
            "sufficient": decided >= 5,
        })
    themes.sort(key=lambda x: -x["total"])

    # ---- ④ 喂给凯利的输入（保证与历史页同口径） ----
    kelly_inputs = {
        "from_fills": history_stats.kelly_inputs(fills),
        "from_ledger": {
            "win_rate": strategy["win_rate"], "samples": filled,
            "b": strategy["payoff_b"] or history_stats.PRIOR_B,
        },
        # 谁说了算：账本样本够就用账本，否则用成交回单，再否则先验
        "chosen": ("ledger" if strategy["sufficient"]
                   else "fills" if trade.suff else "prior"),
    }

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "trade": trade.to_dict(),
        "strategy": strategy,
        "themes": themes,
        "themes_basis": "unique_daily_cards (as_of, card_id; trail excluded; today before close excluded)",
        "kelly_inputs": kelly_inputs,
        "ledger_rows": len(ledger_rows),
    }
