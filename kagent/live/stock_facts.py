"""个股事实表（P_STOCK_01 的"事实层"）。

**本模块是单票分析的唯一事实来源**：LLM 只能引用这里产出的数字，
任何白名单之外的数字都判为编造并触发降级（复用 ``live/narrator.check_numbers``）。

## 为什么单独一个事实表，而不是把 ``service.stock()`` 直接丢给模型

1. **上下文水位**：``stock()`` 返回 120 根日 K + 2000 点分时，直接塞进去上万 token，
   既贵又会让模型在噪声里找不着重点（规范 §5.2）。这里压缩到 ~35 行人话；
2. **防编造**：数字必须先**落地成白名单**才能校验输出，事实表就是那个"落地点"；
3. **可回溯**：每个数字都带 ``field/value/source``，用户在证据抽屉里能追到具体字段。

## 三类输入

- ``stock``：``LiveMarketService.stock(code)`` 的返回（行情/日K/筹码/关键位/板块/资金）
- ``snap``：``market_snapshot()`` 的返回（结构类型、宽度、量能、龙头）——
  **结构类型与情绪阶段由规则给出，事实表现成"给定"，LLM 不得改写**
- ``holding``：``holdings_store`` 里的该票持仓（可选），用于成本/浮盈/T+1 状态

## 一个必须说明的口径偏离

``context_for_llm`` 里会把**市场情绪**写成"给定事实"。这看起来像"让 LLM 看情绪"，
但它只用于**转述**（``sentiment`` 字段），不参与 ``action`` 的判定依据校验——
因为 Kagent 的情绪/结构类型一律由规则引擎判定（plan §0 硬边界）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from kagent.contracts.stock_analysis import FactRef
from kagent.live.holdings_ctx import build_holding_context

# 事实表的条目上限（防单个字段把上下文吃满）
# 默认 30 根：允许更长上下文后，让模型能看到完整的整理/反转形态。
# 30 根日 K ≈ 30 行 × ~45 字 ≈ 1350 字符，相对 4000 token 的输出预算与
# 现代模型的上下文窗口都很轻；再往上（如 120 根全部展开）收益递减且挤占
# 结构判断的注意力，所以默认封顶。可用阈值键 stock_analysis.kline_lines 调整。
MAX_KLINE_LINES = 30


def _kline_limit() -> int:
    """K 线展开行数（阈值可配，带安全上限 120）。"""
    try:
        from kagent.rules.thresholds import threshold_config

        n = threshold_config("stock_analysis.kline_lines", MAX_KLINE_LINES)
        return max(5, min(120, int(n or MAX_KLINE_LINES)))
    except Exception:  # noqa: BLE001 - 配置读不到就用默认
        return MAX_KLINE_LINES

SOURCE_STOCK = "opentdx:stock"
SOURCE_SNAP = "opentdx:market_snapshot"
SOURCE_FLOW = "opentdx:capital_flow"
SOURCE_HOLDING = "local:holdings"
SOURCE_DERIVED = "derived"


def _f(v: Any, default: float = 0.0) -> float:
    try:
        if v is None:
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _yi(v: float) -> str:
    """元 → 亿元文本（保留 2 位）。"""
    return f"{v / 1e8:+.2f} 亿" if v else "0.00 亿"


def _pct(v: float) -> str:
    return f"{v:+.2f}%"


class FactSheet:
    """事实表：人话行（喂 LLM）+ 结构化引用（可回溯）。"""

    def __init__(self, as_of: str = "", collected_at: str = "") -> None:
        self.as_of = as_of
        self.collected_at = collected_at
        self.lines: list[str] = []
        self.refs: list[FactRef] = []
        # 持仓上下文（``holdings_ctx.build_holding_context`` 的输出）。
        # 由 ``build_stock_facts`` 填；分析器据此做 action × 持仓 的一致性校验。
        self.holding_ctx: dict[str, Any] = {}

    def add(self, line: str, field: str, value: str, source: str,
            derived: bool = False, quality: str = "ok") -> None:
        self.lines.append(line)
        self.refs.append(FactRef(
            field=field, value=value, source=source,
            collected_at=self.collected_at, quality=quality, derived=derived,
        ))

    def section(self, title: str) -> None:
        """分组标题行（不参与数字白名单以外的语义，仅是人类可读的结构）。"""
        self.lines.append(f"【{title}】")

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @property
    def allowed(self) -> set[str]:
        """数字白名单：事实表里出现过（及常见格式化变体）的全部数字。"""
        from kagent.live.narrator import build_allowed_numbers

        return build_allowed_numbers(self.lines)


# ---------------------------------------------------------------- 各段构造


def _add_quote(sheet: FactSheet, stock: dict[str, Any], quality: str) -> None:
    q = stock.get("quote") or {}
    close = _f(q.get("close"))
    pre = _f(q.get("pre_close"))
    chg = _f(q.get("chg"))
    sheet.section("行情")
    sheet.add(f"现价 {close:.2f}，涨跌幅 {_pct(chg)}，昨收 {pre:.2f}",
              "close", f"{close:.2f}", SOURCE_STOCK, quality=quality)
    sheet.add(
        f"今开 {_f(q.get('open')):.2f}，最高 {_f(q.get('high')):.2f}，最低 {_f(q.get('low')):.2f}",
        "open", f"{_f(q.get('open')):.2f}", SOURCE_STOCK, quality=quality)
    sheet.add(
        f"成交额 {_f(q.get('amount_yi')):.2f} 亿，换手 {_f(q.get('turnover')):.2f}%，"
        f"量比 {_f(q.get('vol_ratio')):.2f}",
        "amount_yi", f"{_f(q.get('amount_yi')):.2f}", SOURCE_STOCK, quality=quality)
    # 主力资金：以 flow.main_net_yi 为准（与 UI 同口径），缺省回落到 quote
    flow = stock.get("flow") or {}
    main_net_yi = _f(flow.get("main_net_yi"), _f(q.get("main_net_yi")))
    main_net_5d = _f(q.get("main_net_5d_yi"))
    sheet.add(
        f"主力净流入（当日）{_yi(main_net_yi * 1e8)}，5 日主力 {_yi(main_net_5d * 1e8)}",
        "main_net_yi", f"{main_net_yi:+.2f} 亿", SOURCE_FLOW,
        derived=True, quality=quality)


def _ma(values: list[float], n: int) -> float | None:
    if len(values) < n:
        return None
    tail = values[-n:]
    return sum(tail) / n


def _add_kline(sheet: FactSheet, stock: dict[str, Any], quality: str) -> None:
    bars = stock.get("kline") or []
    if not bars:
        sheet.section("K线")
        sheet.add("无日 K 数据（数据源未返回）", "kline", "无", SOURCE_STOCK,
                  quality="degraded")
        return

    closes = [_f(b.get("c")) for b in bars]
    last = bars[-1]
    sheet.section("K线（日）")
    sheet.add(
        f"区间 {bars[0].get('d')} ~ {last.get('d')}，共 {len(bars)} 根日 K",
        "kline_n", str(len(bars)), SOURCE_STOCK, quality=quality)

    # 均线与偏离（派生）
    ma_parts: list[str] = []
    for n in (5, 10, 20):
        ma = _ma(closes, n)
        if ma is None:
            continue
        dev = (closes[-1] / ma - 1) * 100 if ma else 0.0
        ma_parts.append(f"MA{n} {ma:.2f}（偏离 {_pct(dev)}）")
        sheet.add(f"MA{n} = {ma:.2f}，现价偏离 {_pct(dev)}",
                  f"ma{n}", f"{ma:.2f}", SOURCE_DERIVED, derived=True, quality=quality)
    if ma_parts:
        sheet.lines.append("均线：" + "；".join(ma_parts))

    # 近 N 根 K 的紧凑形态（开/收/高/低/量）
    limit = _kline_limit()
    recent = bars[-limit:]
    rows = []
    for b in recent:
        vol = _f(b.get("v"))
        rows.append(
            f"{str(b.get('d'))[-5:]} 开{_f(b.get('o')):.2f} 收{_f(b.get('c')):.2f} "
            f"高{_f(b.get('h')):.2f} 低{_f(b.get('l')):.2f} 量{vol / 1e4:.0f}万")
    sheet.lines.append(f"近 {len(recent)} 根（旧→新）：")
    sheet.lines.extend(rows)

    # 区间位置（派生，用于"高位/低位"判断，不预测点位）
    hi = max(_f(b.get("h")) for b in bars)
    lo = min(_f(b.get("l")) for b in bars)
    pos = (closes[-1] - lo) / (hi - lo) * 100 if hi > lo else 0.0
    sheet.add(
        f"区间最高 {hi:.2f}、最低 {lo:.2f}，现价位于区间 {pos:.0f}% 分位",
        "range_pos_pct", f"{pos:.0f}%", SOURCE_DERIVED, derived=True, quality=quality)

    # 量能对比（派生）：整理/突破的判定离不开"今天比平时放量还是缩量"。
    # 这是纯规则计算，不引入外部数据，也不预测方向。
    vols = [_f(b.get("v")) for b in bars]
    if len(vols) >= 6 and vols[-6] > 0:
        avg5 = sum(vols[-6:-1]) / 5
        # 10:19 的“今日成交量”只是半日累计，直接除以前 5 日的**全天**均量
        # 会把 1.96x 的同期量比说成 0.40x“缩量”。盘中单根 K 未收盘时
        # 禁止拿它比全天均量，只保留同时间口径的官方量比。
        partial = False
        if str(last.get("d")) == str(sheet.as_of):
            try:
                ts = datetime.fromisoformat(str(sheet.collected_at))
                partial = ts.hour * 60 + ts.minute < 15 * 60
            except (TypeError, ValueError):
                partial = True
        if partial:
            q = stock.get("quote") or {}
            vr = _f(q.get("vol_ratio"))
            if vr > 0:
                sheet.add(
                    f"盘中量比（同时间口径）{vr:.2f}；当日累计量是半日/盘中量，"
                    "不能直接除以前 5 日全天均量，不作缩量/放量结论",
                    "vol_ratio", f"{vr:.2f}", SOURCE_STOCK,
                    derived=False, quality=quality)
            else:
                sheet.add(
                    "盘中量能未做同时点归一：当日累计量不能直接除以前 5 日全天均量，"
                    "不作缩量/放量结论",
                    "vol_ratio", "未取得", SOURCE_STOCK, quality="degraded")
        else:
            ratio = vols[-1] / avg5 if avg5 else 0.0
            sheet.add(f"最新一根量能是前五日均量的 {ratio:.2f} 倍",
                      "vol_vs_ma5", f"{ratio:.2f}", SOURCE_DERIVED, derived=True, quality=quality)


def _add_chip(sheet: FactSheet, stock: dict[str, Any], quality: str) -> None:
    chip = stock.get("chip") or {}
    if not chip:
        return
    profit = _f(chip.get("profit_ratio")) * 100
    rng = chip.get("range90") or [0, 0]
    sheet.section("筹码（派生口径）")
    sheet.add(
        f"获利盘 {profit:.0f}%，平均成本 {_f(chip.get('avg_cost')):.2f}，"
        f"90% 成本区间 {_f(rng[0]):.2f}–{_f(rng[1]):.2f}，"
        f"筹码峰 {_f(chip.get('peak')):.2f}，使用 {int(_f(chip.get('bars_used')))} 根日线",
        "profit_ratio_pct", f"{profit:.0f}%", SOURCE_DERIVED, derived=True, quality=quality)


def _add_sector(sheet: FactSheet, stock: dict[str, Any], snap: dict[str, Any],
                quality: str) -> None:
    sec = stock.get("sector") or {}
    industry = [str(x) for x in (sec.get("industry") or [])][:3]
    concepts = [str(x) for x in (sec.get("concepts") or [])][:8]
    limit_ups = int(_f(sec.get("sector_limit_ups")))

    sheet.section("板块归属")
    if industry:
        sheet.add("所属行业：" + "、".join(industry), "industry", industry[0], SOURCE_STOCK,
                  quality=quality)
    if concepts:
        sheet.add("所属概念：" + "、".join(concepts), "concepts", concepts[0], SOURCE_STOCK,
                  quality=quality)
    if limit_ups:
        sheet.add(f"所属板块涨停 {limit_ups} 家", "sector_limit_ups", str(limit_ups),
                  SOURCE_STOCK, quality=quality)

    # 板块涨跌：从全市场板块列表里反查（stock() 只给名字不给涨跌）
    names = set(industry) | set(concepts)
    for key, label in (("industries", "行业"), ("concepts", "概念")):
        for b in (snap or {}).get(key) or []:
            nm = str(b.get("name") or "")
            if nm in names and b.get("chg") is not None:
                sheet.add(f"{label}「{nm}」板块涨跌 {_pct(_f(b.get('chg')))}",
                          f"board_chg.{nm}", _pct(_f(b.get("chg"))), SOURCE_SNAP,
                          quality=quality)
                break


def _add_market(sheet: FactSheet, snap: dict[str, Any]) -> None:
    """市场层：结构类型与情绪阶段由规则给定（LLM 只能转述，不得改写）。"""
    if not snap:
        sheet.section("市场")
        sheet.add("市场快照不可用，情绪/结构未知", "market", "不可用", SOURCE_SNAP,
                  quality="degraded")
        return
    b = snap.get("breadth") or {}
    liq = snap.get("liquidity") or {}
    st = (snap.get("structure") or {}).get("type") or "未知"
    sheet.section("市场（规则判定，不得改写）")
    sheet.add(f"结构类型（规则引擎判定）：{st}", "structure", st, SOURCE_SNAP)
    sheet.add(
        f"涨停 {b.get('limit_up', 0)} 家，跌停 {b.get('limit_down', 0)} 家，"
        f"上涨占比 {_f(b.get('up_ratio')) * 100:.0f}%",
        "limit_up", str(b.get("limit_up", 0)), SOURCE_SNAP)
    sheet.add(
        f"两市成交 {_f(liq.get('amount_yi')):,.0f} 亿元，为五日均值的 {_f(liq.get('ratio')):.2f} 倍",
        "liquidity_ratio", f"{_f(liq.get('ratio')):.2f}", SOURCE_SNAP)
    hot = (snap.get("hot_concepts") or [])
    if hot:
        top = hot[0]
        sheet.add(
            f"最热概念「{top.get('name')}」涨停 {top.get('limit_ups', 0)} 家",
            "hot_concept_limit_ups", str(top.get("limit_ups", 0)), SOURCE_SNAP)


def _add_holding(sheet: FactSheet, holding: dict[str, Any] | None,
                 stock: dict[str, Any], ctx: dict[str, Any] | None = None) -> None:
    """持仓段（P_STOCK_04）：成本/浮盈/**规则止损位**/T+1/仓位占比。

    只给一行"持有 N 股，浮盈 X%"是不够的——模型没法据此回答"这笔该怎么处理"。
    现在把规则止损位（与盘中告警同一口径）、距止损距离、T+1 能否卖出、
    仓位占账户比例一起给出，模型才能给出**调仓**结论而不是笼统的"观望"。
    """
    if not holding:
        sheet.section("持仓")
        sheet.add("非持仓标的：按「买不买 / 等什么」给结论，不涉及减仓",
                  "holding", "无", SOURCE_HOLDING)
        return

    ctx = ctx or {}
    sheet.section("持仓（规则口径，与你账户实际持仓一致）")
    if ctx and ctx.get("held"):
        from kagent.live.holdings_ctx import to_lines

        # 首行是成本/股数/浮盈（事实），必须带 ``cost`` 引用——UI 与校验都靠它回溯
        sheet.add(
            f"持有 {ctx['shares']} 股，成本 {ctx['cost']:.3f}，现价 {ctx['close']:.2f}，"
            f"浮盈 {ctx['pnl_pct']:+.2f}%（约 {ctx['pnl_amt']:+.0f} 元）",
            "cost", f"{ctx['cost']:.3f}", SOURCE_HOLDING, quality="ok")
        sheet.add(f"持仓浮盈 {ctx['pnl_pct']:+.2f}%", "pnl_pct", f"{ctx['pnl_pct']:+.2f}%",
                  SOURCE_DERIVED, derived=True)
        for line in to_lines(ctx)[1:]:
            sheet.add(line, "holding", line[:80], SOURCE_DERIVED, derived=True)
        return

    # 退化路径（未传 ctx）：保持原始最小事实，保证旧调用方仍可用
    cost = _f(holding.get("cost"))
    shares = int(_f(holding.get("shares")))
    close = _f((stock.get("quote") or {}).get("close"))
    pnl = (close / cost - 1) * 100 if cost else 0.0
    bought = str(holding.get("bought_at") or "未记录")
    sheet.add(
        f"持有 {shares} 股，成本 {cost:.3f}，浮盈 {_pct(pnl)}，建仓日 {bought}",
        "cost", f"{cost:.3f}", SOURCE_HOLDING)
    sheet.add(f"持仓浮盈 {_pct(pnl)}", "pnl_pct", _pct(pnl), SOURCE_DERIVED, derived=True)


# ---------------------------------------------------------------- v2：派生分析段
#
# 这些段落把 .hermes 的方法论**算成事实**，交给模型解释与权衡。
# 每段都标明 derived=True 并在标题里写"派生"——模型可以推翻，但要知道来源。


def _add_chan(sheet: FactSheet, stock: dict[str, Any], quality: str) -> None:
    """缠论要素：趋势/分型/笔/中枢/背驰/买卖点。"""
    from kagent.live.stock_chan import POINT_LABEL, analyze_chan

    bars = stock.get("kline") or []
    if len(bars) < 20:
        return
    r = analyze_chan(bars)
    sheet.section("缠论要素（派生·简化日线口径）")
    sheet.add(f"走势类型：{r.trend}", "chan_trend", r.trend, SOURCE_DERIVED,
              derived=True, quality=quality)
    if r.pivots:
        p = r.pivots[-1]
        sheet.add(
            f"最近中枢区间 {p.low:.2f}–{p.high:.2f}（宽度 {p.width_pct:.1f}%），"
            f"共识别 {len(r.pivots)} 个中枢",
            "pivot", f"{p.low:.2f}-{p.high:.2f}", SOURCE_DERIVED, derived=True, quality=quality)
    if r.strokes:
        s = r.strokes[-1]
        sheet.add(
            f"当前笔：{s.direction}，{s.start_price:.2f} → {s.end_price:.2f}（{s.amplitude_pct:+.2f}%），"
            f"共 {len(r.strokes)} 笔",
            "last_stroke", f"{s.amplitude_pct:+.2f}%", SOURCE_DERIVED, derived=True, quality=quality)
    sheet.add(f"背驰：{r.divergence.kind}（{r.divergence.note}）",
              "divergence", r.divergence.kind, SOURCE_DERIVED, derived=True, quality=quality)
    sheet.add(f"买卖点定位（几何近似）：{POINT_LABEL.get(r.point, r.point)}",
              "chan_point", r.point, SOURCE_DERIVED, derived=True, quality=quality)
    sheet.lines.append(
        "说明：分型/笔/中枢为程序计算，级别递归与线段划分未做——"
        "若与你的结构判断冲突，以你的判断为准并在 judgement 中说明理由。")


def _add_ma(sheet: FactSheet, stock: dict[str, Any], quality: str) -> None:
    """格兰三位一体的 55/233 均线与 ABCD 突破。"""
    from kagent.live.stock_ma import analyze_ma

    bars = stock.get("kline") or []
    if not bars:
        return
    r = analyze_ma(bars)
    sheet.section("均线与突破（派生·格兰三位一体）")
    for m in r.ma:
        sheet.add(f"MA{m.period} = {m.value:.2f}，现价{'在' if m.side == 'above' else '在'}均线"
                  f"{'上方' if m.side == 'above' else '下方'}，偏离 {_pct(m.dev_pct)}",
                  f"fib_ma{m.period}", f"{m.value:.2f}", SOURCE_DERIVED,
                  derived=True, quality=quality)
    for period, reason in r.missing.items():
        sheet.add(f"MA{period} 不可用：{reason}", f"fib_ma{period}", "不可用",
                  SOURCE_DERIVED, derived=True, quality="degraded")
    sheet.add(f"均线排列：{r.arrangement}", "ma_arrangement", r.arrangement,
              SOURCE_DERIVED, derived=True, quality=quality)
    if r.breakout:
        b = r.breakout
        stars = "★" * b.stars
        sheet.add(f"突破类型：{b.label} {stars} — {b.note}", "breakout",
                  f"{b.kind}", SOURCE_DERIVED, derived=True, quality=quality)
    if r.breakout_233:
        b = r.breakout_233
        sheet.add(f"233 线突破：{b.label} {'★' * b.stars} — {b.note}", "breakout_233",
                  f"{b.kind}", SOURCE_DERIVED, derived=True, quality=quality)


def _add_flow_position(sheet: FactSheet, stock: dict[str, Any], quality: str,
                       with_layers: bool = True) -> None:
    """资金意图模式 + 涨幅位置（EVF 四层漏斗 + deep-order 三层翻译）。"""
    from kagent.live.stock_flow import analyze_flow

    r = analyze_flow(stock, with_layers=with_layers)
    f, p = r.flow, r.position
    sheet.section("资金意图与位置（派生·EVF + 三层翻译）")
    sheet.add(f"资金模式：{f.label}", "flow_mode", f.mode, SOURCE_DERIVED,
              derived=True, quality=quality)
    sheet.add(f"当日主力 {_yi(f.main_net_yi * 1e8)}，5 日主力 {_yi(f.main_net_5d_yi * 1e8)}，"
              f"方向{'一致' if f.consistent else '不一致'}",
              "flow_consistent", str(f.consistent), SOURCE_DERIVED, derived=True, quality=quality)

    # ---- 三层资金数据（openkph 补齐）----
    layers = f.layers
    if layers is not None and getattr(layers, "available", False):
        net_yi = float(getattr(layers, "net_now", 0.0)) / 1e8
        sheet.add(f"分时大单净额（累计）{_yi(net_yi * 1e8)}",
                  "dadan_net", f"{net_yi:+.2f} 亿", "openkph:dadan_trend",
                  derived=False, quality=quality)
        sheet.add(f"大单净额区间：峰值 {_yi(float(getattr(layers, 'net_peak', 0)) / 1e8 * 1e8)}、"
                  f"谷值 {_yi(float(getattr(layers, 'net_trough', 0)) / 1e8 * 1e8)}",
                  "dadan_range", f"{float(getattr(layers, 'net_trough', 0)) / 1e8:+.2f}",
                  "openkph:dadan_trend", derived=False, quality=quality)
        bs_ratio = float(getattr(layers, "buy_sell_ratio", 0.0))
        if bs_ratio:
            sheet.add(f"分时总买/总卖 = {bs_ratio:.2f}（<1 说明主动卖出多于主动买入）",
                      "bs_ratio", f"{bs_ratio:.2f}", "openkph:bsvolume",
                      derived=False, quality=quality)
        big_buy = int(getattr(layers, "big_buy", 0))
        big_sell = int(getattr(layers, "big_sell", 0))
        if big_buy or big_sell:
            sheet.add(f"大单委托明细：买入 {big_buy} 笔 / 卖出 {big_sell} 笔",
                      "big_orders", f"{big_buy}/{big_sell}", "openkph:weituo_detail",
                      derived=False, quality=quality)
        duidao_yi = float(getattr(layers, "duidao_total", 0.0)) / 1e8
        if duidao_yi:
            sheet.add(f"对倒金额 {duidao_yi:.2f} 亿（主力自买自卖的痕迹）",
                      "duidao_yi", f"{duidao_yi:.2f}", "openkph:duidao",
                      derived=False, quality=quality)
        if net_yi < 0:
            sheet.lines.append("⚠ 铁律命中：分时大单净额累计为负——按交易纪律不应给出做多结论。")

    if f.volume_price:
        sheet.add(f"量价：{f.volume_price}", "volume_price",
                  f.volume_price.rstrip("）").split("（")[-1],
                  SOURCE_DERIVED, derived=True, quality=quality)
    sheet.add(f"涨幅位置：{p.advice}", "position_window", p.window, SOURCE_DERIVED,
              derived=True, quality=quality)
    if f.iron_rule_hit:
        sheet.lines.append("⚠ 铁律命中：主力净额转负——按交易纪律不应给出做多结论。")
    if f.data_gap:
        sheet.lines.append("资金层数据缺口：" + "；".join(f.data_gap))
        sheet.lines.append("→ 资金层面的判断置信度应相应降低，不要过度解读单点净额。")


def _add_signals(sheet: FactSheet, stock: dict[str, Any], quality: str) -> None:
    """十全十美信号 + 五种不能碰的手板。"""
    from kagent.live.stock_signals import analyze_signals

    r = analyze_signals(stock)
    if not r.signals and not r.bad_boards:
        return
    sheet.section("技术信号（派生·十全十美）")
    for s in r.signals:
        line = f"{s.name}：{s.detail}"
        if s.caveat:
            line += f"（注意：{s.caveat}）"
        sheet.add(line, f"signal.{s.key}", s.name, SOURCE_DERIVED, derived=True, quality=quality)
    sheet.add(f"共命中 {len(r.signals)} 项信号", "signal_count", str(len(r.signals)),
              SOURCE_DERIVED, derived=True, quality=quality)
    if r.bad_boards:
        sheet.section("手板风险（派生·燕赤霞五手板）")
        for w in r.bad_boards:
            sheet.add(f"{w.name}：{w.reason}", f"bad_board.{w.key}", w.name,
                      SOURCE_DERIVED, derived=True, quality=quality)


# ---------------------------------------------------------------- 主入口


def build_stock_facts(
    stock: dict[str, Any],
    snap: dict[str, Any] | None = None,
    holding: dict[str, Any] | None = None,
    *,
    as_of: str = "",
    collected_at: str = "",
    history: list[str] | None = None,
    with_layers: bool = True,
    hermes_history: list[str] | None = None,
    holdings: list[dict[str, Any]] | None = None,
    fills: list[dict[str, Any]] | None = None,
    account_value: float = 0.0,
) -> FactSheet:
    """把 ``service.stock()`` + 市场快照 + 持仓 压成事实表。

    :param history: 该票的「近期结论」行（由 ``live/stock_memory.py`` 提供），
        放在末尾且**不进数字白名单之外的语义**——它同样会被 ``build_allowed_numbers``
        扫描，因此历史上出现过的数字也会被"合法化"。这是有意的：
        让模型能引用"上次说过什么"，同时不放开任意数字。
    :param holdings: 全部持仓（T+1 判定用；缺省退化为本票单条）。
    :param fills: 成交回单（``bought_at`` 缺失时的 T+1 兜底依据）。
    :param account_value: 账户总资产（>0 时给出仓位占比）。
    """
    quality = str(((stock or {}).get("data_quality") or {}).get("quality") or "ok")
    sheet = FactSheet(as_of=as_of, collected_at=collected_at)

    code = str((stock or {}).get("code") or "")
    name = str((stock or {}).get("name") or "")
    market = str((stock or {}).get("market") or "")
    sheet.section("标的")
    sheet.add(f"{code} {name}（{market}）", "code", code, SOURCE_STOCK)

    _add_quote(sheet, stock, quality)
    _add_kline(sheet, stock, quality)
    _add_chan(sheet, stock, quality)
    _add_ma(sheet, stock, quality)
    _add_flow_position(sheet, stock, quality, with_layers=with_layers)
    _add_signals(sheet, stock, quality)
    _add_chip(sheet, stock, quality)
    _add_sector(sheet, stock, snap or {}, quality)
    _add_market(sheet, snap or {})

    # 持仓上下文（P_STOCK_04）：成本/浮盈/规则止损/T+1/仓位占比，一次算清
    ctx = build_holding_context(
        code, name, (stock or {}).get("quote") or {}, (stock or {}).get("kline") or [],
        holding, as_of=as_of, holdings=holdings, fills=fills,
        account_value=account_value,
    )
    _add_holding(sheet, holding, stock, ctx)
    sheet.holding_ctx = ctx

    if history:
        sheet.section("近期结论（本系统对该票此前的判断）")
        sheet.lines.extend(history[-5:])

    # ---- 历史判定（来自 .hermes 会话存档，v3 新增）----
    # 让模型能说"上次 6/17 判断是出货，之后确实跌了"——这是 skill 文档里没有的实战样本。
    # 但要标明来源与性质：它是**过去说过的话**，不是当前盘面数据。
    if hermes_history:
        sheet.section("历史判定（你在过去会话里对该票的判断，仅供对照）")
        sheet.lines.extend(f"- {h}" for h in hermes_history)
        sheet.lines.append("→ 请对照：上次判断是什么？后来发生了什么？这次为什么相同或不同？")

    return sheet


__all__ = ["FactSheet", "build_stock_facts"]
