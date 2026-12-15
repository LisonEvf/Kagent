"""策略假设库（P3-3）。

## 为什么负结果必须入库，而且要比正结果显眼

计划原文：

> 负结果与正结果**同等入库**——「任何 T+1 开盘买入涨停股次日行情的策略都只拿得到左尾」
> 是本项目最有价值的资产之一，它必须比任何正结果更显眼。

这不是修辞。这个项目失败过一次，原因正是**没有人记得已经证伪过什么**：
同一类「追涨停」的思路被反复重提，每次都要花几天重新发现它是负期望。

所以本模块的排序规则是写死的：

1. ``conclusion == "negative"`` **永远排在前面**；
2. 同一结论下按``samples`` 降序（样本多的更可信）；
3. ``status == "provisional"``（样本不足/单批数据）单独标出，不能当结论用。

## 一个策略条目长什么样

::

    Hypothesis(
        id="H-001",
        title="T+1 开盘买入涨停股",
        claim="昨日涨停的票，次日开盘买入，持有 T+1 收盘，能有正期望",
        falsify=["净期望 R < 0", "可买样本胜率 < 50%"],
        market="A股全市场",
        window="2025-08 ~ 2026-12（257 个交易日）",
        conclusion="negative",
        samples=421,
        metrics={"win_rate": 0.3444, "expectancy_r": -0.0124,
                 "expectancy_r_net": -0.0155, "max_drawdown": 0.3928},
        cost={"slippage_bps": 0, "commission_bps": 3, "stamp_bps": 5},
        source="DECISIONS D15-02 / scripts.run_backtest --plan-source proxy",
        status="rejected",
    )

## 什么能入库、什么不能

- **必须**有可复现的数字（哪个脚本、什么参数、多少样本）；
- **必须**有证伪条件（不然它不是一个假设，只是一句感想）；
- 没有数字的想法 → ``status="idea"``，**不进结论区**。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

# ---------------------------------------------------------------- 结论与状态

NEGATIVE = "negative"
POSITIVE = "positive"
MIXED = "mixed"

#: ``rejected`` = 已被数据证伪；``supported`` = 有数据支持；
#: ``provisional`` = 样本不足或单批数据，**不能当结论**；``idea`` = 还没测
STATUS_LABEL = {
    "rejected": "已证伪",
    "supported": "有支持",
    "provisional": "待验证",
    "idea": "未测",
}

#: 结论正负的显示顺序（负的在前 —— 见模块开头的理由）
_CONCLUSION_ORDER = {NEGATIVE: 0, MIXED: 1, POSITIVE: 2}


@dataclass
class Hypothesis:
    id: str
    title: str
    claim: str
    falsify: list[str] = field(default_factory=list)
    market: str = "A股"
    window: str = ""
    conclusion: str = MIXED
    samples: int = 0
    metrics: dict = field(default_factory=dict)
    cost: dict = field(default_factory=dict)
    source: str = ""
    status: str = "idea"
    notes: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status_label"] = STATUS_LABEL.get(self.status, self.status)
        d["conclusion_label"] = {NEGATIVE: "负期望", POSITIVE: "正期望",
                                 MIXED: "混合"}.get(self.conclusion, self.conclusion)
        return d

    def check(self) -> list[str]:
        """条目自检：返回问题列表（空 = 合规）。

        「一个没有证伪条件的假设不是假设」—— 这条在这里强制。
        """
        problems: list[str] = []
        if not self.claim.strip():
            problems.append("缺 claim")
        if not self.falsify:
            problems.append("缺证伪条件（没有它就不是假设）")
        if self.status in ("rejected", "supported"):
            if not self.source:
                problems.append(f"status={self.status} 但没有可复现来源")
            if self.samples <= 0:
                problems.append(f"status={self.status} 但样本量为 0")
        if self.status == "rejected" and self.conclusion != NEGATIVE:
            problems.append("status=rejected 但 conclusion 不是负期望")
        if self.status == "supported" and self.conclusion != POSITIVE:
            problems.append("status=supported 但 conclusion 不是正期望")
        return problems


# ---------------------------------------------------------------- 内置条目
#
# ⚠️ 这里的每个数字都来自实际跑过的脚本，`source` 字段写明怎么复现。
# 改数字必须同时改 source —— 不允许"记得好像是"。

def _builtin() -> list[Hypothesis]:
    return [
        Hypothesis(
            id="H-001",
            title="T+1 开盘买入涨停股",
            claim="昨日涨停的票，次日开盘买入、持有到 T+1 收盘，能有正期望",
            falsify=["净期望 R < 0", "扣除成本后仍为正"],
            window="2025-08-12 ~ 2026-12-15（256 个可评估交易日；逐笔 R）",
            conclusion=NEGATIVE,
            samples=421,
            metrics={"win_rate": 0.3444, "expectancy_r": -0.2149,
                     "expectancy_r_net": -0.2687, "net_win_rate": 0.323,
                     "max_drawdown": 0.3928},
            cost={"slippage_bps": 15, "commission_bps": 3, "stamp_bps": 5},
            source=("python -m scripts.run_backtest --plan-source proxy "
                    "--entry-style open --cost-bps 15 --commission-bps 3 --stamp-bps 5 --benchmark"),
            status="rejected",
            notes=("**本库最重要的条目。** 2026-12-15 重跑（D15-14）：计划 762 / 成交 421 / "
                   "未成交 157；逐笔 R 毛 −0.2149、净 −0.2687（加权净 −0.0155，回撤 39.28%）。"
                   "追涨停方向的任何变体在拿到新证据前都应先读这一条。它用 proxy 口径"
                   "（与 Kagent 判断无关）→ 证明的是「这个形态本身不赚钱」，与选股能力无关。"),
        ),
        Hypothesis(
            id="H-002",
            title="中军蓄势：主线内大市值强势股次日买入",
            claim="主线板块内市值 ≥30 亿、当日未涨停、放量承接待承接的票，次日有正期望",
            falsify=["净期望 R < 0", "胜率 < 50%"],
            window="2025-08-12 ~ 2026-12-15（256 个可评估交易日；逐笔 R）",
            conclusion=NEGATIVE,
            samples=68,
            metrics={"win_rate": 0.4265, "expectancy_r": -0.0132,
                     "expectancy_r_net": -0.0806, "net_win_rate": 0.3971},
            cost={"slippage_bps": 15, "commission_bps": 3, "stamp_bps": 5},
            source=("python -m scripts.run_backtest --plan-source judgement "
                    "--cost-bps 15 --commission-bps 3 --stamp-bps 5 --benchmark"),
            status="rejected",
            notes=("2026-12-15 重跑（D15-14，逐笔 R 口径）：中军蓄势 68 笔，毛 R −0.0132、"
                   "净 −0.0806。上一版写的 486 笔 / 毛 +0.0034 是「仅中军一档」的旧配置，"
                   "与现在含回踩的混合配置不可比，已作废。见 DECISIONS D15-14。"),
        ),
        Hypothesis(
            id="H-003",
            title="回踩确认：缩量回踩 20 日高点附近",
            claim="距 20 日高点回撤约 6%、当日缩量的票，次日有正期望",
            falsify=["净期望 R < 0", "胜率 < 50%"],
            window="2025-08-12 ~ 2026-12-15（256 个可评估交易日；逐笔 R）",
            conclusion=NEGATIVE,
            samples=437,
            metrics={"win_rate": 0.4371, "expectancy_r": 0.0307,
                     "expectancy_r_net": -0.1058, "net_win_rate": 0.3661},
            cost={"slippage_bps": 15, "commission_bps": 3, "stamp_bps": 5},
            source=("python -m scripts.run_backtest --plan-source judgement "
                    "--cost-bps 15 --commission-bps 3 --stamp-bps 5 --benchmark"),
            status="rejected",
            notes=("2026-12-15 重跑（D15-14，逐笔 R）：回踩确认 437 笔，毛 R +0.0307、"
                   "净 −0.1058（净胜率 36.6%）。毛期望为正、扣 0.41% 来回成本后为负；"
                   "整体 505 笔净 −0.1024R。见 DECISIONS D15-14。"),
        ),
        Hypothesis(
            id="H-004",
            title="区间证据对次日收益有正向区分度",
            claim="区间扫描里方向分为正的票（bullish 组），次日开→收收益显著高于无证据组",
            falsify=["bullish − no_iv ≤ 0", "任一日方向相反"],
            window="2026-12-09 ~ 2026-12-11（3 个交易日，IV 落盘全部覆盖）",
            conclusion=POSITIVE,
            samples=165,
            metrics={"bullish_mean_pct": 2.54, "no_iv_mean_pct": 0.65,
                     "bullish_win_rate": 0.812, "no_iv_win_rate": 0.645,
                     "diff_trimmed_pct": 1.82},
            cost={},
            source=("python -m scripts.iv_evidence_value --limit-days 4  "
                    "（方向表由 scripts.calibrate_iv_rules 校准）"),
            status="provisional",
            notes=("**这条不能当结论用。** 表面数字很强（三天全正、胜率 81% vs 64%），"
                   "但：①样本只有 165 只 / 3 天；②校准方向表与检验用的是同一批数据"
                   "（过拟合风险）；③bearish 组校准后为空。"
                   "D15-14：结论字段改为 positive（此前写 negative，与自己的指标自相矛盾），"
                   "但状态**保持 provisional** —— 必须先做**样本外**检验才能升级为 supported。"
                   "见 DECISIONS D15-10。"),
        ),
        Hypothesis(
            id="H-005",
            title="区间规则的方向语义可靠",
            claim="按字面语义给区间规则定向（缩量下跌=正面、放量不涨=负面）即可用于打分",
            falsify=["多数规则的方向与实测超额相反"],
            window="2026-12-09 ~ 2026-12-11，逐日超额（已排除日度行情）",
            conclusion=NEGATIVE,
            samples=10,
            metrics={"rules_checked": 10, "rules_contradicted": 6,
                     "rules_all_days_contradicted": 4},
            cost={},
            source="python -m scripts.calibrate_iv_rules --limit-days 4",
            status="rejected",
            notes=("6/10 条规则方向与实测相反，其中 4 条三天全一致（1★ / 19 / 26 / 16）。"
                   "**教训：语义直觉不能代替数据定标。** 见 DECISIONS D15-10。"),
        ),
        # ---------------------------------------------------------------- D15-16
        # 预注册（计划里定的）：H-007/H-008/H-009 status=idea，尚未在数据上跑。
        # 判据先写死，跑完只许落 supported/rejected，不许改 claim。
        Hypothesis(
            id="H-006",
            title="只在 TREND 状态开仓能把期望翻正",
            claim="把开仓日限定为 regime=TREND 后，逐笔净 R 期望为正",
            falsify=["TREND 日净期望 R ≤ 0", "样本外净期望 ≤ 0"],
            window="DEV ≤2026-06-30 / OOS >2026-06-30（各看一次）",
            conclusion=NEGATIVE,
            samples=215,
            metrics={"dev_n": 100, "dev_net_r": 0.0093,
                     "oos_n": 115, "oos_net_r": -0.1040},
            cost={"slippage_bps": 15, "commission_bps": 3, "stamp_bps": 5},
            source=("python -m scripts.run_backtest --plan-source judgement "
                    "--start 2025-08-12 --end 2026-06-30 （DEV） / --start 2026-07-01 "
                    "--end 2026-12-15 （OOS）+ 分 regime 汇总；D15-16"),
            status="rejected",
            notes=("D15-16：DEV 100 笔净 +0.0093（刚过零）→ 换到 OOS 立刻 −0.1040（115 笔）。"
                   "典型「样本内微正不可信」；已 rejected，不再调。"
                   "注意：这次切分是在同一轮里紧接着看的，已不算是 virgin holdout。"),
        ),
        Hypothesis(
            id="H-007",
            title="Setup.score 的排序能力",
            claim="同一天命中的候选里，Setup.score 越高的票，次日净 R 越高（秩相关 > 0）",
            falsify=["DEV 上 score 与 r_multiple_net 的 Spearman IC ≤ 0",
                     "top 分位净 R 与其余之差 CI 含 0"],
            window="DEV ≤2026-06-30（90 个 ≥3 笔成交日 / 280 笔）",
            conclusion=NEGATIVE,
            samples=280,
            metrics={"n_days": 90, "mean_ic": -0.2322, "t_ic": -3.08,
                     "p_perm_positive": 0.9995, "top_vs_rest_r": -0.1835,
                     "top_vs_rest_ci": [-0.3728, 0.0123]},
            cost={},
            source=("python -m scripts.diag_score_ic --report var/backtest_judgement.json "
                    "--end 2026-06-30（D15-16 / D15-17）"),
            status="rejected",
            notes=("D15-17：DEV 90 天/280 笔，**IC 为负**（mean −0.2322，t −3.08）——"
                   "score 越高净 R 反而越低；top1 vs 其余 −0.1835R，CI [−0.3728, 0.0123] 含 0。"
                   "未通过预注册判据 → rejected。**不能事后翻成「反向用」**："
                   "那是另一个假设，得重新预注册（且 top CI 含 0）。"),
        ),
        Hypothesis(
            id="H-008",
            title="持有期 T+3 / T+5 比 T+1 好",
            claim="把持有期从 T+1 延长到 T+3 或 T+5，逐笔净收益 % 的均值高于 T+1 基线",
            falsify=["DEV 上 per_trade_raw_pct_net 不高于 T+1 基线", "日聚类 CI 下界 ≤ 0"],
            window="DEV ≤2026-06-30（143 个交易日 / 280 笔，hold_days=3）",
            conclusion=NEGATIVE,
            samples=280,
            metrics={"per_trade_raw_pct_net": -0.0161, "baseline_pct_net": -0.132,
                     "ci_net_pct": [-0.6297, 0.6212], "expectancy_r_net": -0.0486,
                     "t_net": -0.62},
            cost={"slippage_bps": 15, "commission_bps": 3, "stamp_bps": 5},
            source=("python -m scripts.run_backtest --plan-source judgement "
                    "--start 2025-08-12 --end 2026-06-30 --hold-days 3 --cost-bps 15 "
                    "--commission-bps 3 --stamp-bps 5 --benchmark "
                    "--report var/dev_h008_hold3.json"),
            status="rejected",
            notes=("D15-18：净 % 从 −0.132% 改善到 −0.0161%（方向对了），但日聚类 95% CI "
                   "[−0.6297, +0.6212] 仍跨 0；逐笔净 R −0.0486（vs −0.0491，几乎没动）。"
                   "未过预注册判据 → rejected。中军 23 笔 net +0.445R 但 n=23，不足为凭。"),
        ),
        Hypothesis(
            id="H-009",
            title="入场方式：T+1 开盘价买入（open）优于 limit 挂单",
            claim="把 T+1 入场从 limit（区间挂单等回踩）改成 open（T+1 开盘价直接买）后，逐笔净 % 高于 limit 基线",
            falsify=["DEV 上 per_trade_raw_pct_net 不高于 limit 基线（−0.132%）", "日聚类 CI 下界 ≤ 0"],
            window="DEV ≤2026-06-30（143 日 / 284 笔成交）",
            conclusion=NEGATIVE,
            samples=284,
            metrics={"per_trade_raw_pct_net": -0.0632, "baseline_pct_net": -0.132,
                     "ci_net_pct": [-0.4789, 0.3735], "expectancy_r_net": -0.0346,
                     "t_net": -0.63, "win_rate": 0.4824, "net_win_rate": 0.4049},
            cost={"slippage_bps": 15, "commission_bps": 3, "stamp_bps": 5},
            source=("python -m scripts.run_backtest --plan-source judgement "
                    "--start 2025-08-12 --end 2026-06-30 --entry-mode open --cost-bps 15 "
                    "--commission-bps 3 --stamp-bps 5 --benchmark "
                    "--report var/dev_h009_open.json"),
            status="rejected",
            notes=("D15-19：open 入场（T+1 开盘直接买）净% −0.0632（基线 −0.132，改善），"
                   "胜率 48.2%、净胜率 40.5%、逐笔净 R −0.0346；但净% 日聚类 CI "
                   "[−0.4789, 0.3735] 跨 0 → 未过判据 → rejected。"
                   "注：run 前修订过 claim（原表述把 limit/open 写反）。"),
        ),
    ]


# ---------------------------------------------------------------- 查询


def load(path: Path | str | None = None) -> list[Hypothesis]:
    """读策略库。``path`` 为空时用内置条目。"""
    if path is None:
        return _builtin()
    p = Path(path)
    doc = json.loads(p.read_text(encoding="utf-8"))
    return [Hypothesis(**{k: v for k, v in item.items()
                          if k in Hypothesis.__dataclass_fields__})
            for item in doc.get("hypotheses", [])]


def ranked(items: list[Hypothesis]) -> list[Hypothesis]:
    """排序：**负结论永远在前**（见模块开头的理由）。"""
    return sorted(items, key=lambda h: (
        _CONCLUSION_ORDER.get(h.conclusion, 9),
        # 已证伪的排在"待验证的负结论"前面
        0 if h.status == "rejected" else 1,
        -h.samples,
    ))


def summary(items: list[Hypothesis] | None = None) -> dict:
    """库概览：给 UI/CLI 的一句话总结。"""
    items = items if items is not None else load()
    neg = [h for h in items if h.conclusion == NEGATIVE]
    pos = [h for h in items if h.conclusion == POSITIVE]
    prov = [h for h in items if h.status == "provisional"]
    problems = [(h.id, p) for h in items for p in h.check()]
    return {
        "n": len(items),
        "n_negative": len(neg),
        "n_positive": len(pos),
        "n_provisional": len(prov),
        "headline": (f"{len(items)} 条假设：{len(neg)} 条负期望"
                     f"（已证伪 {sum(1 for h in neg if h.status == 'rejected')}）、"
                     f"{len(pos)} 条正期望、{len(prov)} 条待验证"),
        "problems": [{"id": i, "problem": p} for i, p in problems],
        "auto_applied": False,   # 永远 False：策略库不改任何规则/阈值
    }


def render_markdown(items: list[Hypothesis] | None = None) -> str:
    """生成 ``docs/STRATEGY_LIBRARY.md``（负结果在前）。"""
    items = ranked(items if items is not None else load())
    out = ["# 策略假设库", "",
           "> 由 `python -m scripts.strategy_library --write` 生成，请勿手改。", "",
           "## 为什么负结果排在前面", "",
           "这个项目失败过一次，原因是**没人记得已经证伪过什么**——同一类「追涨停」",
           "思路被反复重提，每次都要花几天重新发现它是负期望。所以本库的排序是写死的：",
           "**负结论永远在前**。", "",
           f"## 概览", "", f"{summary(items)['headline']}", ""]
    for h in items:
        d = h.to_dict()
        out.append(f"### {h.id} · {h.title}")
        out.append("")
        out.append(f"- **结论**：{d['conclusion_label']}（{d['status_label']}）")
        out.append(f"- **假设**：{h.claim}")
        out.append(f"- **证伪条件**：{'；'.join(h.falsify) or '（无）'}")
        out.append(f"- **窗口**：{h.window or '—'}　**样本**：{h.samples}")
        if h.metrics:
            metrics = "　".join(f"{k}={v}" for k, v in h.metrics.items())
            out.append(f"- **指标**：{metrics}")
        if h.cost:
            out.append(f"- **成本口径**：{h.cost}")
        out.append(f"- **复现**：`{h.source or '—'}`")
        if h.notes:
            out.append(f"- **备注**：{h.notes}")
        out.append("")
    return "\n".join(out)


__all__ = ["Hypothesis", "NEGATIVE", "POSITIVE", "MIXED", "STATUS_LABEL",
           "load", "ranked", "summary", "render_markdown"]
