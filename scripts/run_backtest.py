"""用历史数据集跑回测（D11-25）。

## 做什么

    data/history/  →  history_dataset.build_days()  →  backtest.run_backtest()  →  报告

输出三块，对应评析里两条 ⚠️ 遗留：

1. **by_regime**：五个市场状态各自的交易日数、成交笔数、胜率、期望（以 R 计）
   —— 用来回答「结构市真的比轮动市好做吗」，也是校准 `REGIME_MAX_TOTAL` 的依据；
2. **calibration**：四因子权重的跨日敏感性 —— 回答「哪个权重最该回测」；
3. **fill_quality**：撮合可信度分布 —— 回答「这份胜率要不要打折」。

## 用法

    python -m scripts.run_backtest --start 2026-01-01 --end 2026-12-01
    python -m scripts.run_backtest --report data/backtest_report.json

**边界**：这是离线研究工具。标的来自 `history_dataset.proxy_plans()` 的**代理口径**
（当日涨停池，排除一字板），不是原系统的人工复盘选股——报告里会显式标注。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    ap = argparse.ArgumentParser(description="用历史数据集跑规则回测")
    ap.add_argument("--data", default=str(ROOT / "data" / "history"), help="数据集目录")
    ap.add_argument("--start", default="", help="起始交易日 YYYY-MM-DD")
    ap.add_argument("--end", default="", help="结束交易日 YYYY-MM-DD")
    ap.add_argument("--report", default="", help="把完整结果写到这个 JSON 路径")
    ap.add_argument("--top", type=int, default=10, help="打印前 N 天明细")
    ap.add_argument("--hold-days", type=int, default=1,
                    help="持有窗口（交易日，默认 1 = T+1 收盘平仓）")
    ap.add_argument("--entry-mode", default="", choices=["", "limit", "open"],
                    help="强制覆盖 plan 的入场方式（limit=区间挂单 / open=T+1 开盘价）")
    ap.add_argument("--benchmark", action="store_true",
                    help="同时生成对照基准（计划等权 / 涨停池等权 / 全 A 等权 / 超跌反弹参考组等权）")
    ap.add_argument("--plan-source", default="proxy", choices=["proxy", "judgement", "empty"],
                    help="标的来源：proxy=涨停池代理口径（默认，与历史版本一致）；"
                         "judgement=Kagent 自查（逐日重算 regime/门控/入场模板）；"
                         "empty=不选股（拆分择时与选股贡献）。见 DECISIONS D15-01")
    ap.add_argument("--min-boards", type=int, default=1,
                    help="[proxy] 只接力连板 ≥ N 的票")
    ap.add_argument("--require-sealed", action="store_true",
                    help="[proxy] 只接力封死的票（A 方案）")
    ap.add_argument("--entry-style", default="pullback", choices=["pullback", "open"],
                    help="[proxy] 回踩挂单 or 次日开盘买入")
    ap.add_argument("--cost-bps", type=float, default=0.0,
                    help="单边滑点（基点）。0 = 不建模；建议对外结论用 15")
    ap.add_argument("--commission-bps", type=float, default=0.0,
                    help="单边佣金（基点，默认 0 = 不建模；对外结论用 3）")
    ap.add_argument("--stamp-bps", type=float, default=0.0,
                    help="卖出印花税（基点，默认 0 = 不建模；对外结论用 5）")
    args = ap.parse_args()

    from kagent.strategy import backtest, history_dataset, plan_source

    t0 = time.time()
    try:
        ds = history_dataset.load(args.data)
    except FileNotFoundError as exc:
        raise SystemExit(str(exc))

    info = history_dataset.describe(ds)
    print("=" * 72)
    print("数据集")
    print("=" * 72)
    print(f"  股票数     {info['stocks']}")
    print(f"  交易日     {info['trading_days']}  （{info['first']} ~ {info['last']}）")
    print(f"  平均日线   {info['avg_bars']} 根/只")
    print(f"  板块归属   {'有' if info['with_boards'] else '无（concentration 因子将标为取不到）'}")

    if args.plan_source == "proxy":
        source = plan_source.ProxySource(kwargs={
            "min_boards": args.min_boards,
            "require_sealed": bool(args.require_sealed),
            "entry_style": args.entry_style,
        })
    else:
        source = plan_source.make_source(args.plan_source)

    days = history_dataset.build_days(ds, start=args.start, end=args.end,
                                      plan_source=source)
    print(f"\n重建 {len(days)} 个交易日（breadth / 涨停池 / 连板高度全部由日 K 现算）")
    if not days:
        raise SystemExit("没有可用交易日：检查 --start/--end 或数据集覆盖范围")

    res = backtest.run_backtest(
        days, hold_days=args.hold_days,
        entry_mode_override=args.entry_mode,
        cost_bps=args.cost_bps, commission_bps=args.commission_bps,
        stamp_bps=args.stamp_bps,
        plan_source={"kind": source.kind, "label": source.label,
                     "data_gaps": list(getattr(source, "DATA_GAPS", ()))})
    s = res["summary"]

    # 对照基准（第 0c 步）：没有基准，绝对收益无法判断好坏
    bench_report: dict = {}
    if args.benchmark:
        benches = backtest.build_benchmarks(days, ds)
        for name, bmap in benches.items():
            bench_report[name] = backtest.compare_benchmark(
                backtest._to_day_results(res["per_day"]), bmap)
        # D15-14：此前 bench_report 只打印、**没有写进报告** → JSON 里
        # ``vs_benchmark.available`` 永远是 False。现在把「计划标的等权」
        # 写进 summary（对照打印在 stdout，完整数据留在 bench_report）。
        res["summary"]["vs_benchmark"] = bench_report.get(
            "plan_equal", {"available": False, "note": "无 plan_equal 基准"})
        res["benchmarks"] = bench_report

    meta = s.get("plan_source") or {}
    # 口径标签必须打在最前面：读者第一眼要知道「这些数字是谁选的标的」
    print("\n" + "=" * 72)
    print("回测结果")
    print("=" * 72)
    print(f"  标的来源      [{meta.get('kind')}] {meta.get('label')}")
    if plan_source.is_proxy_kind(str(meta.get("kind"))):
        print("  " + "!" * 68)
        print("  ⚠️ PROXY 口径：本报告的标的**不**来自 Kagent 判断，")
        print("     不能用于评价系统有效性，只能用于评价「涨停池接力」这件事本身。")
        print("  " + "!" * 68)
    print(f"  成本口径      {meta.get('cost_model')}")
    if str(meta.get("cost_model")) == "unmodeled":
        print("                （未扣滑点/佣金/印花税；百分比为毛收益，不可外推）")
    for gap in meta.get("data_gaps") or ():
        print(f"  已知数据缺口  {gap}")
    print(f"  交易日        {s['days_total']}（跳过 {s['days_skipped']}）")
    for reason in s["days_skipped_reason"]:
        print(f"    跳过原因：{reason}")
    print(f"  计划笔数      {s.get('n_judged', 0)}（来源给出的计划）")
    print(f"  成交笔数      {s['filled_n']}（未成交 {s.get('unfilled_n', 0)} / 待定 {s['pending_n']}）")
    if s["filled_n"] == 0:
        # 0 笔 = 结论，不是成功。「跑完了、0 成交」与「跑不起来」在报告里必须可区分。
        print("  " + "-" * 68)
        print("  ⚠️ 本口径全程 0 笔成交：这不是「策略很谨慎」，而是「这条链今天给不出标的」。")
        print("     在把 0 当成结论之前，必须先看上面的「已知数据缺口」。")
        if hasattr(source, "probe"):
            pr = source.probe()
            print(f"     诊断：{pr['days']} 天 | 候选 {pr['candidates_seen']} 只 | "
                  f"形态命中 {pr['setup_hit']} | 缺数据淘汰 {pr['data_missing']} | "
                  f"次日买不到 {pr['not_tradable']} | 被 regime/门控挡掉 {pr['regime_blocked']} 天")
            print(f"     命中率 {pr['setup_hit_rate']} | 数据缺失占比 {pr['data_missing_share']}")
        print("  " + "-" * 68)
    print(f"  胜负          {s['wins']} 胜 / {s['losses']} 负")
    print(f"  胜率          {s['win_rate']:.1%}" if s["win_rate"] is not None else "  胜率          —")
    if s["expectancy_r"] is not None:
        extra = ""
        if s.get("net_win_rate") is not None:
            extra = f"  净胜率 {s['net_win_rate']:.1%}"
        print(f"  期望(逐笔 R)  {s['expectancy_r']:+.4f} R{extra}")
    if s.get("expectancy_r_net") is not None and s.get("cost_applied_n"):
        print(f"  期望(逐笔净)  {s['expectancy_r_net']:+.4f} R"
              f"   （{s['cost_applied_n']} 笔已扣费）")
    if s.get("expectancy_weighted_r_net") is not None:
        print(f"  组合贡献(净)  {s['expectancy_weighted_r_net']:+.4f} R"
              f"（weighted_r；与 total_return_pct 同尺度）")
    print(f"  累计(T+1)     {s['total_return_pct']:+.2f}%   最大回撤 {s['max_drawdown']:.2%}")
    print(f"  样本充足      {'是' if s['sufficient'] else '否（< ' + str(s['min_days']) + ' 个交易日）'}")

    print("\n-- 按市场状态分组（回答：哪类市场里这套规则有效）--")
    print(f"  {'regime':<16}{'交易日':>7}{'成交':>7}{'胜':>5}{'负':>5}{'胜率':>9}")
    for name, row in sorted(s["by_regime"].items(), key=lambda kv: -(kv[1]["trades"])):
        wr = f"{row['win_rate']:.1%}" if row["win_rate"] is not None else "—"
        print(f"  {name:<16}{row['days']:>7}{row['trades']:>7}{row['wins']:>5}{row['losses']:>5}{wr:>9}")

    print("\n-- 撮合可信度（回答：这份胜率要不要打折）--")
    for q, n in sorted((s.get("fill_quality") or {}).items(), key=lambda kv: -kv[1]):
        print(f"  {q:<16}{n:>6} 笔")

    if bench_report:
        print("\n-- 对照基准（回答：这份收益是好还是坏）--")
        labels = {"plan_equal": "计划标的等权",
                  "pool_equal": "涨停池等权",
                  "market_equal": "全 A 等权",
                  "oversold_rebound_equal": "超跌反弹参考组等权"}
        for name, vb in bench_report.items():
            label = labels.get(name, name)
            if not vb.get("available"):
                print(f"  {label:<12} {vb.get('note', '不可用')}")
                continue
            print(f"  {label:<12} 策略 {vb['strategy_pct']:+.3f}% | 基准 {vb['benchmark_pct']:+.3f}% "
                  f"| 超额 {vb['excess_pct']:+.3f}pct | 胜率 {vb['strategy_win_rate']:.1%} vs "
                  f"{vb['benchmark_win_rate']:.1%} | {vb['days']} 天")

    cal = res.get("calibration") or {}
    print("\n-- 权重敏感性（回答：哪个权重最该回测）--")
    print(f"  {cal.get('verdict', '—')}")
    for name, row in (cal.get("fragile_factors") or {}).items():
        print(f"    {name:<16} {row['days']:>4} 天翻转（{row['share']:.0%}）")

    print("\n-- 结论口径 --")
    for c in s["caveats"]:
        print(f"  · {c}")
    print(f"  · 标的来源：{meta.get('label')}")
    print(f"\n耗时 {time.time() - t0:.1f}s")

    # D15-14：诊断计数（probe）此前只在「0 笔成交」时打印，正常跑完反而看不到
    # 「候选多少 / 多少可评估 / 多少命中」—— 没有它，§7 里那些数字无法当场核对。
    if hasattr(source, "probe"):
        try:
            pr = source.probe()
            print("\n-- 决策来源诊断（probe）--")
            print(f"  天数 {pr.get('days')} | 候选 {pr.get('candidates_seen')} | "
                  f"可评估 {pr.get('evaluable')}（{pr.get('evaluable_share')}）")
            print(f"  形态命中 {pr.get('setup_hit')}（中军 {pr.get('zb_hit')} / "
                  f"回踩 {pr.get('pb_hit')}） | 缺数据淘汰 {pr.get('data_missing')} | "
                  f"未过滤市值 {pr.get('mv_unfiltered', 0)}")
            print(f"  次日买不到 {pr.get('not_tradable')} | 被 regime/门控挡掉 "
                  f"{pr.get('regime_blocked')} 天")
        except Exception as exc:  # noqa: BLE001 - 诊断打印失败不影响主结果
            print(f"  （probe 不可用：{type(exc).__name__}: {exc}）")

    if args.top:
        print("\n" + "=" * 72)
        print(f"前 {args.top} 天明细")
        print("=" * 72)
        for d in res["per_day"][: args.top]:
            print(f"  {d['date']}  {d['regime']:<12} score={d['regime_score']:+.2f} "
                  f"gate={d['gate']:<13} action={d['action']:<12} max={d['max_total']:.0%}")
            for sig in d["signals"]:
                r = (sig.get("returns") or {}).get("1")
                rtxt = f"{float(r):+.2f}%" if r is not None else "—"
                print(f"      {sig['code']:<8}{sig['status']:<12}{sig['fill_quality'] or '-':<13}"
                      f"w={sig['weight']:.2%}  T+1={rtxt}")

    if args.report:
        out = Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({**res, "dataset": info}, ensure_ascii=False, indent=2,
                                  default=str), encoding="utf-8")
        print(f"\n完整结果已写入 {out}")


if __name__ == "__main__":
    try:
        from scripts._console import force_utf8
    except ImportError:  # 直接 python scripts/x.py 运行时
        from _console import force_utf8

    force_utf8()
    main()
