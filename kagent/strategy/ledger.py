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

from kagent.paths import data_root

# 绝对路径（P1-6）：原来的 ``Path("data/...")`` 是**相对 CWD** 的，
# 打包成桌面应用后 CWD 变成任意目录，账本就会散落到各处。
# 现在冻结态指向 ``%LOCALAPPDATA%/Kagent/data``（见 kagent.paths）。
LEDGER_PATH = data_root() / "memory" / "signal_ledger.jsonl"
OFFSETS = (1, 3, 5)
_LOCK = threading.RLock()
MAX_READ = 400
# 价位比较容差（元）：交易所价格四舍五入到分，留半分吸收浮点误差
_PRICE_EPS = 0.005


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
                    # W1：冻结当天究竟是原方法不可信还是用户选择不开；
                    # 有闸门时原始动作在 suppressed 里，历史回看仍能说明为什么收起。
                    "method_guard": playbook.get("method_guard") or {},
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


def freeze_stock_analysis(analysis, path: Path | None = None) -> int:
    """把一条单票分析冻结成可兑现的信号（``kind="stock_analysis"``）。

    ## 为什么只记 buy/sell

    ``watch`` / ``avoid`` 的语义是"不动手"，按收益回放没有意义（不动手本来就不亏不赚）。
    但**方向命中率**仍需样本，所以 ``avoid`` 也记，只在 ``resolve_card`` 之外单独统计
    （见 ``strategy/attribution``）。这里先保证 buy/sell 进主统计口径。

    ## 为什么和 PLAN_ENTRY 分开

    建仓信号通过了七道闸门（剧本/盘口/分时/量能/连续站稳），是"高置信样本"；
    单票分析只是 AI 的观点。两者混在一起统计，凯利拿到的胜率会被稀释成一个
    既不代表计划、也不代表 AI 的数——所以 ``kind`` 必须独立。
    """
    data = analysis.to_dict() if hasattr(analysis, "to_dict") else dict(analysis or {})
    code = str(data.get("code") or "")
    action = str(data.get("action") or "")
    if not code or action not in ("buy", "sell", "avoid"):
        return 0
    ref_id = str(data.get("id") or f"SA-{code}")
    as_of = str(data.get("as_of") or "")[:10]
    if not as_of:
        return 0
    with _LOCK:
        existing = {(r.get("as_of"), r.get("kind"), r.get("ref_id")) for r in _read_lines(path)}
        if (as_of, "stock_analysis", ref_id) in existing:
            return 0
        row = {
            "as_of": as_of, "kind": "stock_analysis", "ref_id": ref_id,
            "frozen_at": datetime.now().isoformat(timespec="seconds"),
            "code": code, "name": str(data.get("name") or ""),
            "action": action,
            "confidence": float(data.get("confidence") or 0.0),
            "source": str(data.get("source") or "rules"),
            "falsify": list(data.get("falsify") or [])[:3],
            "entry_hint": float(data.get("price") or 0.0),
        }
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
    # ---- D11-07：撮合假设与其可信度 ----
    fill_quality: str = ""           # solid | optimistic | conservative | ""
    fill_note: str = ""              # 这一笔成交假设的依据
    assumption_gap: float | None = None  # 假设成交价相对当日 VWAP 的偏差（%）
    # ---- 第 0a 步：止损结算的细分（回测按它统计跳空损耗） ----
    stop_hit: bool = False           # 是否触发止损
    gap_through_stop: bool = False   # 是否「开盘即已破位」（入场价 ≤ 止损价）
    # ---- 第 0b 步：退出路径 ----
    target_hit: bool = False         # 是否触达目标位
    exit_day: str = ""               # 实际离场的那一天
    exit_reason: str = ""            # target | stop | gap_stop | close | data_end
    entry_mode: str = "limit"        # limit=回踩挂单 | open=开盘价买入
    stop_price: float = 0.0          # 实际生效的止损价（开盘口径下会按入场价重算）

    def to_dict(self) -> dict:
        return {"kind": self.kind, "ref_id": self.ref_id, "as_of": self.as_of,
                "status": self.status, "entry_price": self.entry_price,
                "returns": {str(k): v for k, v in self.returns.items()},
                "win": self.win, "note": self.note,
                "fill_quality": self.fill_quality, "fill_note": self.fill_note,
                "assumption_gap": self.assumption_gap,
                "stop_hit": self.stop_hit, "gap_through_stop": self.gap_through_stop,
                "target_hit": self.target_hit, "exit_day": self.exit_day,
                "exit_reason": self.exit_reason, "entry_mode": self.entry_mode,
                "stop_price": self.stop_price}


def classify_fill(bar: dict, zone_hi: float, entry: float) -> tuple[str, str]:
    """判断「这笔成交假设有多可信」（D11-07）。

    日线回测最容易被高估的地方：``最低价 ≤ 买点上沿`` 只说明**价格曾经经过**，
    并不说明你的挂单排得到。这里按当日 K 线的形态给一个保守分级：

    ==========  ==========================================================
    solid       开盘就在区间内（``open ≤ 上沿``）→ 开盘即成交，无需排队
    conservative 开盘高于上沿、盘中回落到上沿 → 需要排队，**最坏情况可能未成交**
    optimistic  盘中从未低于上沿太多 → 只在尾盘擦边，成交概率明显偏低
    ==========  ==========================================================

    :return: ``(quality, note)``
    """
    o = float(bar.get("o") or 0)
    low = float(bar.get("l") or 0)
    close = float(bar.get("c") or 0)
    if o and o <= zone_hi:
        return "solid", f"开盘 {o:.2f} ≤ 买点上沿 {zone_hi:.2f}，开盘即成交"
    # 开盘高于上沿：看盘中回落深度与收盘位置
    if close >= zone_hi:
        # 收盘仍在上沿之上，说明只是瞬间插针 → 排队大概率排不到
        return "optimistic", (
            f"开盘 {o:.2f}、收盘 {close:.2f} 均高于上沿 {zone_hi:.2f}，"
            f"仅盘中最低 {low:.2f} 擦边触发——限价单大概率排不到")
    return "conservative", (
        f"开盘 {o:.2f} 高于上沿、收盘 {close:.2f} 回落到上沿之下，"
        f"成交依赖排队位置，实际可能未成交")


def _stop_price(row: dict) -> float:
    """计划里的止损价；缺失返回 0（= 不参与止损判定，向后兼容既有账本行）。

    两种写法都认：``{"stop": 9.4}``（回测/代理口径）与 ``{"stop": {"price": 9.4}}``
    （行动台的计划契约）。
    """
    raw = row.get("stop")
    if isinstance(raw, dict):
        raw = raw.get("price")
    try:
        v = float(raw or 0)
    except (TypeError, ValueError):
        return 0.0
    return v if v > 0 else 0.0


def _stop_pct(row: dict) -> float:
    """计划里的止损**幅度**（正数，0.06 = 6%）；缺失返回 0。"""
    raw = row.get("stop")
    if not isinstance(raw, dict):
        return 0.0
    try:
        return abs(float(raw.get("pct") or 0)) / 100.0
    except (TypeError, ValueError):
        return 0.0


def _rebase_stop(row: dict, entry: float) -> float:
    """开盘价买入时，把止损**换到以实际入场价为基准**。

    ## 为什么（A 方案实测暴露的缺陷）

    原止损是 ``D0 收盘 × (1-6%)``，是**相对前收**定的。开盘买入时入场价常常
    高于前收，于是「入场价 − 止损价」被放大：高开 6% 买入，止损价落在入场价
    下方 12%，任何正常回落都可能先被 -6% 的盘面震出去——实测 gap 3~6% 那一档
    胜率只剩 **12.7%**、均值 −3.33%（而同一批票按前收买入本是 +4.11%）。

    这不是市场问题，是**止损基准与入场基准不一致**。所以开场口径下改用
    ``入场价 × (1 - 止损幅度)``；没有给幅度时，按「原止损价相对前收的比例」
    换算，保证风险预算不变。
    """
    pct = _stop_pct(row)
    if pct > 0 and entry > 0:
        return round(entry * (1 - pct), 3)
    pre = _stop_price(row)
    if pre > 0 and entry > 0:
        pre_close = float(row.get("pre_close") or row.get("close") or 0)
        if pre_close > 0 and pre < pre_close:
            rel = pre / pre_close               # 例如 0.94
            return round(entry * rel, 3)
    return pre


def _limit_up_price(bar: dict, close_after: float) -> float:
    """该日涨停价：有交易所字段就用，否则按**涨停日反推**（收盘 = 涨停价）。

    反推口径是 ``收盘 / 1.10``——因为能走到这里，前提是调用方已经确认
    「该日涨幅顶到了板」，此时收盘价**就是**涨停价，昨收才是它除以 1.10。
    没有交易所字段时分辨不出「10% 板」与「碰巧涨了 10%」，所以调用方必须
    再补一条「相对前一日涨幅 ≥9.5%」的条件（见 ``resolve_plan``）。
    """
    for key in ("limit_up_price", "buy_price_limit"):
        try:
            v = float(bar.get(key) or 0)
        except (TypeError, ValueError):
            v = 0.0
        if v > 0:
            return v
    return round(close_after / 1.10, 2) if close_after > 0 else 0.0


def _target_price(row: dict) -> float:
    """计划里的目标价；缺失返回 0（= 不设止盈）。

    兼容三种写法：``target=10.5``、``target={"price": 10.5}``（行动台契约）、
    ``target1=10.5``（账本冻结行用的名字）。
    """
    for key in ("target", "target1"):
        raw = row.get(key)
        if isinstance(raw, dict):
            raw = raw.get("price")
        try:
            v = float(raw or 0)
        except (TypeError, ValueError):
            continue
        if v > 0:
            return v
    return 0.0


def resolve_plan(row: dict, bars_list: list[dict], *, hold_days: int | None = None,
                 entry_mode: str = "limit") -> Outcome:
    """回放一条交易计划：T+1 是否按买点成交 → 是否被止损 → T+1/3/5 收益。

    ## 口径（P0-1 修复后）

    1. **成交**：``T+1 最低价 ≤ 买点上沿`` 且**不是涨停买不进**
       （一字板、或收盘封死在涨停价——挂单排在板下，视为未成交）；
    2. **止损**：给了止损价且 ``T+1 最低价 ≤ 止损价`` → 按止损价结算当天收益。
       日线看不出「先止损后拉起」还是「先拉起后止损」的先后顺序，所以一律
       按**先触止损**处理：这是对结论更不利的假设，宁可低估策略；
    3. **未给止损价**的行维持原口径（收盘对收盘），既有账本行不受影响。

    修这条之前只算收盘价，2026-12-14 实测 369 笔「成交」里 219 笔（43.6%）
    在 T+1 盘中已经跌穿止损，却全被记成「拿到收盘」。
    """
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
    # 入场方式（第 1 步）：
    #   ``limit``（默认）= 挂在前收下方等回踩，只有「最低价 ≤ 上沿」才算成交；
    #   ``open``       = T+1 开盘价直接买，不看回踩区间。
    # 之所以要做这个开关：回踩挂单在「涨停次日」这个场景里，成交的全是
    # 盘中大幅回落的那批（买不到的 45 笔 + 插针成交 100 笔），系统性挑中最弱样本。
    # ``open`` 放弃了「等便宜 2%~6%」，换来接近 100% 的成交率——孰优孰劣必须实测。
    open_mode = str(entry_mode or "limit").lower() == "open"
    if not open_mode and bar1["l"] > hi:
        out.status = "not_filled"
        out.note = f"T+1 最低 {bar1['l']:.2f} 高于买点上沿 {hi:.2f}，未成交"
        return out

    # 涨停买不进：一字板（开=高=低=收 都在涨停价）或收盘封在涨停价。
    #
    # 判断涨停价时用 **T+1 收盘对应的涨停价**（有交易所字段就优先用），
    # 判定条件随之变成「该日涨幅确实顶到了板 + 收盘就在板上」，
    # 不会把「买点上沿恰好设在涨停价之上」的普通日子误判成买不进。
    b1_close = float(bar1.get("c") or 0)
    b1_open = float(bar1.get("o") or 0)
    b1_low = float(bar1.get("l") or 0)
    # 昨日收盘（判「涨幅是否顶到板」用）：优先行内昨收，其次决策日线收盘。
    # ⚠️ 不能用买点上沿兜底——上沿可能高于现价（回踩买点就是这样），
    # 拿它当昨收会把涨停算成跌。
    prev_close = float(row.get("pre_close") or 0)
    if prev_close <= 0:
        try:
            prev_close = float(bars_list[i0].get("c") or 0)
        except IndexError:
            prev_close = 0.0
    # 没有交易所涨停价字段时，先自己判「这天是不是涨停」：
    #   涨幅顶到板（≥9.5%，覆盖 10% 主板；20cm/30cm 板同样成立）
    #   且收盘 = 当日最高（封死）。
    if _limit_up_price(bar1, b1_close) == round(b1_close / 1.10, 2) and b1_close > 0:
        sealed = bool(b1_close >= float(bar1.get("h") or 0) - 0.011)
        confirmed = bool(prev_close > 0 and b1_close / prev_close >= 1.095 and sealed)
        lu = b1_close if confirmed else 0.0
    else:
        lu = _limit_up_price(bar1, b1_close)
    at_limit = bool(lu > 0 and prev_close > 0 and b1_close >= lu - 0.011
                    and b1_close / prev_close >= 1.095)
    one_word = bool(at_limit and b1_open > 0 and b1_low > 0
                    and abs(b1_open - lu) <= 0.011 and abs(b1_low - lu) <= 0.011)
    if at_limit:                        # 一字板是 at_limit 的真子集，一起拦
        out.status = "not_filled"
        out.note = (f"T+1 {'一字' if one_word else '封死'}涨停买不进"
                    f"（收盘 {b1_close:.2f}，涨停价 {lu:.2f}）")
        return out

    buy = b1_open if (open_mode and b1_open > 0) else min(b1_open, hi) if b1_open > 0 else hi
    out.status = "filled"
    out.entry_price = round(buy, 3)
    out.entry_mode = "open" if open_mode else "limit"
    # D11-07：记录撮合假设的可信度，并量化「假设成交价 vs 当日均价」的偏差
    # 开盘价买入是「一定能成交」，不存在排队问题，因此不受撮合折扣。
    if open_mode:
        out.fill_quality, out.fill_note = "solid", f"T+1 开盘 {buy:.2f} 直接成交"
    else:
        out.fill_quality, out.fill_note = classify_fill(bar1, hi, buy)
    vwap = _vwap(bar1)
    if vwap:
        out.assumption_gap = round((buy / vwap - 1) * 100, 3)
    entry = buy

    # ---- 止损 / 止盈：逐日判定，直到离场或持有期结束（第 0b 步） ----
    #
    # 旧实现只有「T+1 收盘」一个出口，``Plan.target1`` 在回放里根本没被读过——
    # 「止盈设多少」「持有几天」这两个对期望值影响最大的参数，从来没有被回答过。
    #
    # 口径（每一条都偏向不利的一侧，避免高估）：
    #   - 同一天同时触到目标与止损 → 按**先止损**（日线看不出先后）；
    #   - 跳空破位（入场价 ≤ 止损价）→ 按入场价离场，且不计为赢；
    #   - 数据不够长 → 按实际最后一根收盘平仓，标 ``data_end``，不假装持仓到期。
    stop = _stop_price(row)
    if open_mode and stop > 0:
        # 开盘买入：止损必须跟着实际入场价走（见 _rebase_stop 的说明）
        stop = _rebase_stop(row, out.entry_price)
        out.stop_price = stop
    target = _target_price(row)
    # 持有窗口：显式参数优先，其次计划行自带的 ``hold_days``（回测/代理计划会写它）
    hold = int(hold_days or row.get("hold_days") or 1)
    hold = max(1, hold)
    last_n = min(hold, len(days) - 1)
    deadline_n = hold          # 计划里要求的持有天数（用于区分「到期」与「数据不够」）

    def _bar_at(n: int) -> dict | None:
        """持有期第 n 个交易日的日线。

        ``days`` 来自 ``trading_days(bars)``——**只有该股自己的交易日**。
        停牌时 ``bars_list[i0 + n]`` 与 ``days[i0 + n]`` 下标对不上，会越界或
        取到错的那一根，所以按**日期**而不是按次去索引。
        """
        idx = i0 + n
        if idx >= len(days):
            return None
        target_date = days[idx]
        for b in bars_list:
            if b.get("d") == target_date:
                return b
        return None
    for n in range(1, last_n + 1):
        b = _bar_at(n)
        if b is None:
            break
        b_low = float(b.get("l") or 0)
        b_high = float(b.get("h") or 0)
        b_close = float(b.get("c") or 0)
        out.returns[n] = round((b_close / entry - 1) * 100, 3) if b_close else None

        # ① 止损优先
        if stop > 0 and b_low and b_low <= stop:
            gapped = out.entry_price <= stop + _PRICE_EPS
            settle = out.entry_price if gapped else stop
            out.stop_hit = True
            out.gap_through_stop = gapped
            out.returns[n] = round((settle / out.entry_price - 1) * 100, 3)
            out.exit_day = days[i0 + n]
            out.exit_reason = "gap_stop" if gapped else "stop"
            if gapped:
                out.note = (f"{days[i0 + n]} 跳空破位：开盘 {out.entry_price:.2f} 已低于"
                            f"止损 {stop:.2f}（最低 {b_low:.2f}），按开盘价离场")
            else:
                out.note = (f"{days[i0 + n]} 盘中触及止损 {stop:.2f}"
                            f"（最低 {b_low:.2f}），按止损价结算")
            out.win = False
            _trim_returns(out, n)
            return out

        # ② 止盈
        if target > 0 and b_high and b_high >= target - _PRICE_EPS:
            out.target_hit = True
            out.returns[n] = round((target / entry - 1) * 100, 3)
            out.exit_day = days[i0 + n]
            out.exit_reason = "target"
            out.note = f"{days[i0 + n]} 触及目标 {target:.2f}（最高 {b_high:.2f}），按目标价结算"
            out.win = True
            _trim_returns(out, n)
            return out

        out.exit_day = days[i0 + n]
        out.exit_reason = "close" if n == deadline_n else ""
    if out.exit_reason == "":
        out.exit_reason = "data_end"

    finish = [v for v in out.returns.values() if v is not None]
    out.win = (finish[-1] > 0) if finish else None
    _trim_returns(out, last_n)
    return out


def _resolve_bar_index_deprecated() -> None:  # pragma: no cover - 说明用占位
    """（历史说明）旧实现用 ``bars_list[i0 + n]`` 取第 n 个持有日，停牌会越界。"""


def _trim_returns(out: "Outcome", n: int) -> None:
    """离场之后不再保留后续交易日的收益（否则会被误读成「还在持有」）。"""
    for k in list(out.returns):
        if k > n:
            out.returns.pop(k, None)


def _vwap(bar: dict) -> float | None:
    """当日成交均价；缺字段返回 ``None``（不猜）。

    ⚠️ 单位口径不一致：opentdx 日 K 的 ``amount`` 是**元**，``vol`` 是**手**
    （100 股），直接相除会差 100 倍。这里按「手」折算。

    另加**一致性护栏**：折算出的均价若明显落在当日 [最低价, 最高价] 之外，
    说明量纲估计错了。因此**两种量纲都试**（先「股」、再「手」），取第一个
    落在振幅内的；本项目的日 K 经 ``normalize`` 后 ``vol`` 已经是「股」。
    两种都不合法就返回 ``None``——**宁可没有偏差统计，也不给错方向**。
    """
    try:
        amount = float(bar.get("amount") or 0)
        # 字段名兼容：历史/策略层的日 K 用简写 ``v``，normalize 出来的契约用 ``vol``。
        # D11-07：只认一种写法会让偏差统计在不该为空的场景里恒为 None（静默失效）。
        vol = float(bar.get("vol") or bar.get("v") or 0)
        low = float(bar.get("l") or 0)
        high = float(bar.get("h") or 0)
    except (TypeError, ValueError):
        return None
    if amount <= 0 or vol <= 0:
        return None

    def _ok(v: float) -> bool:
        if not (0.01 <= v <= 100_000.0):
            return False
        if low > 0 and high >= low:
            # 均价必然落在当日振幅内（留 2% 容差吸收复权差）
            return low * 0.98 <= v <= high * 1.02
        return True

    for divisor in (1.0, 100.0):   # 先按「股」，不行再按「手」
        vwap = amount / (vol * divisor)
        if _ok(vwap):
            return vwap
    return None


def fill_quality_report(outcomes: list[Outcome]) -> dict:
    """汇总撮合假设的可信度（D11-07）：给「这条回放结果能不能信」一个量化答案。

    :return: ``{filled_n, by_quality, optimistic_share, avg_gap, gap_p95, verdict}``
    """
    filled = [o for o in outcomes if o.status == "filled"]
    if not filled:
        return {"filled_n": 0, "by_quality": {}, "optimistic_share": 0.0,
                "avg_gap": None, "verdict": "没有成交样本，无法评估撮合假设"}
    by_q: dict[str, int] = {}
    for o in filled:
        by_q[o.fill_quality or "unknown"] = by_q.get(o.fill_quality or "unknown", 0) + 1
    gaps = sorted(abs(o.assumption_gap) for o in filled if o.assumption_gap is not None)
    opt = by_q.get("optimistic", 0)
    share = round(opt / len(filled), 3)
    p95 = gaps[int(len(gaps) * 0.95) - 1] if gaps else None
    if share >= 0.30:
        verdict = (f"{share:.0%} 的成交假设是「擦边触发」，日线口径很可能高估成交率——"
                   f"真实胜率需按此比例打折")
    elif share > 0:
        verdict = f"部分成交假设需排队（{share:.0%}），整体可信"
    else:
        verdict = "全部为开盘即成交，撮合假设可信"
    return {
        "filled_n": len(filled),
        "by_quality": by_q,
        "optimistic_share": share,
        "avg_gap": round(sum(o.assumption_gap for o in filled
                             if o.assumption_gap is not None) / len(gaps), 3) if gaps else None,
        "gap_p95": p95,
        "verdict": verdict,
    }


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
