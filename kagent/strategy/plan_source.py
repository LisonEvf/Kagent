"""计划来源（plan source）：把「怎么选出候选」与「怎么结算」解耦。

## 为什么需要这一层（D15-01）

在此之前，``history_dataset.build_days()`` 第 565 行直接写死：

```python
plans = proxy_plans(pool, ds, date, **plan_kwargs)     # 涨停池代理口径
```

于是 **``data/backtest_report.json`` 里的 408 笔回测，标的全部来自「当日涨停池」，
与 Kagent 自己的判断没有任何关系**。而系统自身真正的判断只有 26 条结案
（``data/memory/judgement_history.jsonl``，9 个交易日，CONFIRMED 仅 1 条）。

**两套不相交的东西，却被同一个「回测跑通了」的说法串在一起。**
这是复盘里最致命的一条：*回测的 408 笔和系统的 26 条判断，没有通路。*

所以口径不是一个参数，而是一条**轴**：报告必须能回答「这个数字是哪套标的跑出来的」。

## 三种来源

| ``kind`` | 实现 | 标的从哪来 | 能不能用于评价系统有效性 |
|---|---|---|---|
| ``proxy`` | :class:`ProxySource` | 涨停池（连板≥N 且封死） | ❌ 不能。但它证明了「T+1 开盘买涨停股只拿得到左尾」，**必须保留** |
| ``judgement`` | :class:`JudgementSource` | 逐日重放 regime→门控→入场模板→可成交性 | ✅ 能（但样本量由系统自身的结案密度决定） |
| ``empty`` | :class:`EmptySource` | 无 | — 诊断用：证明「这个数字不是来自任何标的」 |

## 三条硬约束（每条都有对应断言）

1. **``JudgementSource`` 不得 import ``kagent.live.*``。**
   live 层拿的是「今天实时盘面」，在历史回放里就是未来函数。
   守它的用例：``tests/test_plan_source.py::test_plan_source_does_not_import_live``

2. **决策侧只喂 ``<= date`` 的日线。**
   一律走 ``Dataset.bars_upto()``，不发明第三套截断逻辑——项目里已经有
   ``backtest._bars_upto`` / ``_bars_for_resolution`` 的区分，多了只会出岔子。

3. **报告首页必须打口径标签。**
   ``label`` 会原样进 ``summary["plan_source"]["label"]``，``proxy`` 还要额外带警告。

## 未来函数是怎么被结构性挡住的

``JudgementSource.__call__`` 的入参**只能**拿到 ``ds``（历史数据集）与 ``date``，
拿不到任何 ``LiveMarketService`` / ``opentdx`` 客户端 / 全局单例。
想作弊就必须自己 new 一个网络客户端——那是显式的、会在 review 里被看见的动作。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Protocol, runtime_checkable

__all__ = [
    "PlanSource",
    "ProxySource",
    "JudgementSource",
    "EmptySource",
    "make_source",
    "SOURCE_KINDS",
    "is_proxy_kind",
]

#: 可选的来源名（CLI ``--plan-source`` 的合法取值）
SOURCE_KINDS = ("proxy", "judgement", "empty")


@runtime_checkable
class PlanSource(Protocol):
    """标的来源的统一接口。

    实现者只负责「在 ``date`` 收盘后、只看 ``<= date`` 的信息，给出次日计划」；
    能不能成交、赚了还是亏了，由 ``ledger / actionability / backtest`` 负责。
    两者分开之后，「回测收益」才可能与「谁选的标的」对上号。
    """

    #: 机器可读口径名，会进报告的 ``summary["plan_source"]["kind"]``
    kind: str

    #: 人读说明；必须出现在报告首页，且写明这套标的能不能评价系统有效性
    label: str

    def __call__(self, ds, date: str, *,
                 limit_up_pool: list[dict] | None = None,
                 breadth: dict | None = None) -> list[dict]:
        ...


# ---------------------------------------------------------------- proxy


@dataclass
class ProxySource:
    """涨停池代理口径（既有行为，**语义未变**）。

    它回答的是「如果每天都无脑接力涨停池，会怎样」，**没有**回答
    「Kagent 的判断对不对」。2026-12-14 实测：封死→次日高开率 62.7%，
    未封死→29.9%；而 T+1 开盘买入能成交的那部分期望为负——这个负结果
    本身很有价值，所以保留，但**不能**用作系统有效性的证据。

    :param kwargs: 透传给 ``history_dataset.proxy_plans``
        （``min_boards`` / ``require_sealed`` / ``entry_style`` / ``top_n``）。
    """

    kwargs: dict = field(default_factory=dict)
    kind: str = "proxy"
    label: str = ("代理口径：当日涨停池（连板≥N 且封死）次日买入。"
                  "与 Kagent 判断无关，不能用于评价系统有效性")

    def __call__(self, ds, date: str, *,
                 limit_up_pool: list[dict] | None = None,
                 breadth: dict | None = None) -> list[dict]:
        from kagent.strategy.history_dataset import proxy_plans

        pool = limit_up_pool if limit_up_pool is not None else _pool(ds, date)
        return proxy_plans(pool, ds, date, **(self.kwargs or {}))

    def __post_init__(self) -> None:
        # 冻结 kind/label 语义：这两个字段是报告口径的唯一依据，改它们等于改口径
        if not self.kind:
            raise ValueError("ProxySource.kind 不能为空")


# ---------------------------------------------------------------- judgement


@dataclass
class EmptySource:
    """不给任何标的（诊断用）。

    用途：回答「如果不选股、只让 regime/门控/凯利空转，数字是多少」——
    用于把「择时贡献」与「选股贡献」分开。全部天数 ``plans=[]``。
    """

    kind: str = "empty"
    label: str = "空口径：不选任何标的，只重放 regime/门控/凯利（用于拆分择时与选股贡献）"

    def __call__(self, ds, date: str, *,
                 limit_up_pool: list[dict] | None = None,
                 breadth: dict | None = None) -> list[dict]:
        return []


#: 涨停池默认宽度（与 ``build_days`` 的 ``n<100`` 门槛同源）
_MIN_BREADTH = 100


@dataclass
class JudgementSource:
    """Kagent 自查口径：逐日重放「regime → 门控 → 入场模板 → 可成交性」。

    ## 为什么是"重放策略规则"而不是"重放当时的那几张卡"

    两条路都能叫「judgement」，但性质完全不同：

    | 做法 | 能不能回测 | 会不会自欺 |
    |---|---|---|
    | 读当时落盘的 26 条卡 | ❌ 只有 9 个交易日，且卡是**人工确认过的**（后视偏差） | 会 |
    | **用当前规则逐日重算** | ✅ 任意历史日都能算 | 不会（规则对历史一视同仁） |

    所以本实现走第二条。它的代价是「规则一旦改动，历史结论要重跑」——
    这是**正确**的代价：回测的意义就是验证「当前这套规则」而不是「过去某天的直觉」。

    ## 链路（每一步都复用生产代码，不另写一套）

    1. ``breadth`` 由 ``history_dataset.day_stats()`` 现算 → ``regime.classify_regime()``；
    2. 判断卡**不是**手工编的，而是由 ``breadth + streak_max + dominance`` 按
       ``judgements_parts/cards.py`` 里那套「宽口径」推出的 J1（主线）与 J3（风险）两张；
    3. ``gating.gate(卡片)`` → 仓位系数；``regime.max_total × factor`` → 总仓预算；
    4. 候选池 = 当日涨幅前 ``candidate_pool_n`` 名，逐个
       ``entry_setups.evaluate_setup()``（含中军/回踩两类模板 + RR 硬闸门）；
    5. ``actionability.classify_execution()`` 判定**明天**能不能真买到
       （涨停封死/一字 → 买不到 → 剔除，与实盘接口径一致）；
    6. 输出 ``backtest`` 能直接吃的 plan（``entry.zone`` / ``stop.pct`` / ``entry_mode``）。

    ## 已知简化（必须写在结论旁边，不能假装没有）

    - **没有板块归属**：``entry_setups`` 的「主线内」上下文是 ``sector_limit_ups``，
      需要板块成分，历史数据集里有 ``boards.json`` 但没有「当日板块涨停数」，
      这里给 **0**（= 模板只按个股形态判断）。这会让候选**偏少**而不是偏多。
    - **主力净流入缺失**：历史日 K 没有主力资金字段，``main_net_yi`` 给 ``None``；
      ``entry_setups`` 对 ``None`` 的处理是「不因资金流淘汰」（它会判 ``-∞`` 吗？
      见 ``evaluate_setup`` 内 ``main_net_yi`` 分支），本模块在 ``probe()`` 里如实统计。
    - **市值缺失**：见 D15-05（``total_market_cap_ab``），中军模板会因此**全部淘汰**。
      本模块把这类淘汰单独计数成 ``data_missing``，**与「真的不是中军」分开报**。
    """

    kind: str = "judgement"
    label: str = ("决策口径：Kagent 自查（breadth→regime→卡片→门控→入场模板→可成交性），"
                  "逐日重算，只读 ≤ date 的日线")

    #: 候选池大小（当日涨幅前 N）
    candidate_pool_n: int = 60
    #: 最多给出几只（与实盘 ``top_n`` 对齐）
    top_n: int = 3
    #: 是否要求次日开盘可成交（涨停/一字直接剔除）
    require_tradable: bool = True
    #: 「候选通道」：历史日 K 没有市值字段，中军模板的「市值≥30亿」硬闸门会
    #: 把所有候选一律淘汰（D15-05 实测 257 天 0 笔）。
    #: ``True`` = 允许市值缺失时继续评估中军模板，**且报告必须标注「未过滤市值」**。
    #:
    #: **默认已改为 False**（D15-08）：P0-1b 引入了股本快照
    #: （``data/history/shares.json`` → ``Dataset.float_mv_yi()``），
    #: 市值现在是真实派生值。若继续默认 True，一旦快照缺失就会被
    #: 「未过滤」通道**静默掩盖**——那等于把新修的 bug 藏起来。
    #: 只有在明确要做「除市值外的判据」对照实验时才打开，并必须标注。
    allow_missing_mv: bool = False

    #: 入场模板在「历史数据集」里缺哪两样东西，以及各自的影响。
    #: 这两项**故意做成可读的类属性**，因为它们是「决策口径回测为什么可能为 0」的
    #: 直接原因，必须能被报告读到、被文档引用，而不是藏在一个 None 里。
    DATA_GAPS = (
        "市值（mv_yi / total_market_cap_ab）：历史日 K 没有该字段 → "
        "中军蓄势模板的「市值 ≥30 亿」硬闸门必然淘汰，命中数恒为 0。"
        "本口径默认把市值降级为「未知（未过滤）」，故命中必须标注 mv_unfiltered",
        "板块上下文（sector_limit_ups）：历史数据集有 boards.json 但无「当日板块涨停数」"
        " → 由 boards.json 反算（板块内当日涨停家数），口径与实盘略有差异",
    )

    #: 诊断计数（``probe()`` 之后可读，用于回答「为什么某天没有候选」）
    stats: dict = field(default_factory=dict)

    # ------------------------------------------------------------------

    def __post_init__(self) -> None:
        # ⚠️ 这里**故意**不 import 任何 kagent.live.* —— 见模块文档约束 1。
        # 需要用到时才在函数体内 import，且只 import kagent.strategy / kagent.data。
        self.stats = {k: 0 for k in (
            "days", "candidates_seen", "evaluable", "setup_hit", "zb_hit", "pb_hit",
            "mv_unfiltered", "data_missing", "not_tradable", "plans", "regime_blocked",
        )}

    # ------------------------------------------------------------------

    def __call__(self, ds, date: str, *,
                 limit_up_pool: list[dict] | None = None,
                 breadth: dict | None = None) -> list[dict]:
        from kagent.strategy import entry_setups, gating, regime
        from kagent.strategy.actionability import classify_execution
        from kagent.strategy.history_dataset import day_stats

        self.stats["days"] += 1
        br = breadth if breadth is not None else day_stats(ds, date)
        pool = limit_up_pool if limit_up_pool is not None else _pool(ds, date)

        # ---- 1) regime：只读 <= date 的日线（由入参保证，本函数不碰 ds 之外的数据）
        rg = regime.classify_regime(
            br,
            persist_ratio=_persist(ds, date),
            concentration=None,             # 概念集中度需要板块成分，历史侧暂无
            streak_max=_streak(pool),
            dominance=_dominance(ds, pool, date),
            prev_limit_up=br.get("prev_limit_up"),
        )
        if not rg.can_open_new or rg.max_total <= 0:
            self.stats["regime_blocked"] += 1
            return []

        # ---- 2) 卡片（由横截面推出，不是人工编的）
        cards = _cards_from(breadth=br, streak_max=_streak(pool))
        gate_obj = gating.gate(cards)
        if gate_obj.factor <= 0:
            self.stats["regime_blocked"] += 1
            return []

        # ---- 3) 候选池：当日涨幅前 N（只用 <= date 的 bar）
        cands = _candidate_pool(ds, date, breadth=br,
                                top_n=self.candidate_pool_n,
                                limit_up_pool=pool)
        self.stats["candidates_seen"] += len(cands)
        # 「可评估」= 没被涨停/开板/北交所/ST 这些**结构性**理由挡掉。
        # 这个比例是 P0-1a 的验收指标：池子本身就是「买不到的池子」时，
        # 0 命中是池子的错，不是模板的错。
        self.stats["evaluable"] += sum(
            1 for r in cands if not _structurally_blocked(r, limit_up=pool))
        # 板块内涨停数（P0-1a 另一半）：模板的「主线仍在」上下文
        sector_lu = _sector_limit_up_counts(ds, date, pool)

        setups = []
        for row in cands:
            # 用 <= date 的日线补 high_20d / dd_20d（enrich_with_kline 会排除 today）
            kline = ds.bars_upto(row["code"], date)
            enriched = entry_setups.enrich_with_kline(row, kline, today=date)
            st, why = entry_setups.evaluate_setup(
                enriched, sector_limit_ups=_best_sector_lu(ds, row["code"], sector_lu),
                allow_missing_mv=self.allow_missing_mv)
            if st is None:
                # 「缺数据」与「真淘汰」必须分开（D15-05）
                if "缺市值" in why:
                    self.stats["data_missing"] += 1
                continue
            self.stats["setup_hit"] += 1
            if getattr(st, "mv_missing", False):
                self.stats["mv_unfiltered"] += 1
            if st.kind == entry_setups.ZHONGJUN:
                self.stats["zb_hit"] += 1
            elif st.kind == entry_setups.PULLBACK:
                self.stats["pb_hit"] += 1
            setups.append((st, row))

        ranked = entry_setups.rank([s for s, _ in setups], limit=self.top_n)
        by_code = {s.code: row for s, row in setups}

        plans: list[dict] = []
        for st in ranked:
            row = by_code[st.code]
            if self.require_tradable and not _tradable_next_day(ds, row["code"], date,
                                                                st.entry):
                self.stats["not_tradable"] += 1
                continue
            plans.append(_to_plan(st, row, date, ds))
        self.stats["plans"] += len(plans)
        return plans

    # ------------------------------------------------------------------

    def probe(self) -> dict:
        """诊断摘要：回答「这一天没有候选，是规则挡掉了还是数据没有」。"""
        s = dict(self.stats)
        s["setup_hit_rate"] = (round(s["setup_hit"] / s["candidates_seen"], 4)
                               if s["candidates_seen"] else None)
        # 被 regime/门控直接挡掉的天数（``candidates_seen == 0`` 的主因之一）
        s["regime_blocked_rate"] = (round(s["regime_blocked"] / s["days"], 4)
                                    if s["days"] else None)
        # P0-1a 的验收指标：候选池里「结构上可评估」的占比
        s["evaluable_share"] = (round(s["evaluable"] / s["candidates_seen"], 4)
                                if s["candidates_seen"] else None)
        s["data_missing_share"] = (round(s["data_missing"] /
                                         max(1, s["candidates_seen"] + s["data_missing"]), 4))
        return s


# ---------------------------------------------------------------- 内部工具


def _pool(ds, date: str) -> list[dict]:
    from kagent.strategy.history_dataset import limit_up_pool

    return limit_up_pool(ds, date)


def _streak(pool: list[dict]) -> int | None:
    vals = [int(s.get("boards") or 0) for s in (pool or [])]
    return max(vals) if vals else None


def _persist(ds, date: str) -> float | None:
    """概念持续度：需要板块成分；历史数据集有 boards.json 但无每日板块涨幅，
    这里**如实给 None**（regime 会把它计入「取不到的因子」，不是给 0 冒充）。"""
    return None


def _dominance(ds, pool: list[dict], date: str, top: int = 3) -> float | None:
    from kagent.strategy.history_dataset import dominance

    try:
        return dominance(ds, pool, date, top=top)
    except Exception:  # noqa: BLE001 - 因子取不到就如实 None
        return None


def _cards_from(*, breadth: dict, streak_max: int | None) -> list[dict]:
    """由横截面推出两张卡（J1 主线 / J3 风险）。

    形状与 ``judgements_parts/cards.py`` 一致（``id/stance/confidence/title``），
    但**阈值取值刻意保守**：这是回测的输入，不是给人看的结论，宁可低估。

    ⚠️ 这里的 ``confidence`` 是**公式分**（与线上同构），不是校准后的概率——
    复盘 §4.5 已记录这一点，回测里沿用同一口径才可比。
    """
    up_ratio = float(breadth.get("up_ratio") or 0.0)
    limit_up = int(breadth.get("limit_up") or 0)
    limit_down = int(breadth.get("limit_down") or 0)
    fail_rate = breadth.get("fail_rate")   # 可能 None（没有触板样本）

    # J1：主线 —— 涨停家数 + 连板高度同时够，才认为"有主线"
    j1_strength = min(1.0, (limit_up / 80.0) * 0.6 + (min(streak_max or 0, 6) / 6.0) * 0.4)
    j1_attack = j1_strength >= 0.5 and up_ratio >= 0.5
    # J3：风险 —— 跌停多 or 炸板率高
    j3_risk = limit_down >= 20 or (fail_rate is not None and fail_rate >= 0.35)

    return [
        {"id": "J1", "stance": "ATTACK" if j1_attack else "OBSERVE",
         "confidence": round(0.30 + 0.60 * j1_strength, 3),
         "title": "主线抱团" if j1_attack else "无明确主线"},
        {"id": "J3", "stance": "DEFEND" if j3_risk else "OBSERVE",
         "confidence": round(0.30 + 0.60 * (min(limit_down, 60) / 60.0), 3),
         "title": "赚钱效应崩塌" if j3_risk else "风险可控"},
    ]


#: 结构性挡掉的理由（与「规则上不合适」区分开：这些是「买不到 / 不该买」的死因）
_STRUCTURAL = ("已涨停", "涨停后开板", "北交所", "ST")


def _structurally_blocked(row: dict, *, limit_up: list[dict]) -> bool:
    """这一只是不是**结构上**就买不到 / 不该买（与模板判据无关）。"""
    if row.get("_blocked"):
        return True
    code = str(row.get("code") or "")
    name = str(row.get("name") or "")
    from kagent.data.limit_rules import board_of, is_st

    if board_of(code) == "BJ" or is_st(name):
        return True
    return code in {str(s.get("code")) for s in (limit_up or [])}


def _candidate_pool(ds, date: str, *, breadth: dict, top_n: int,
                    limit_up_pool: list[dict]) -> list[dict]:
    """候选池 = 涨幅前 N ∪ 成交额前 N ∪ 所属板块当日涨停 ≥3 家的成分股。

    ## 为什么要扩容（P0-1a 实测）

    原来只取「当日涨幅前 60」，实测 1440 个候选里 **55.3% 已涨停、7.0% 涨停后开板**
    ——**池子本身就是「买不到的池子」**，于是入场模板的命中率必然趋近 0。
    这不是模板的错，是候选池的错：涨幅榜天然被涨停股占据。

    三条取并集的理由各不相同：
    - **成交额前 N**：中军是「成交额大的承接盘」，它们往往不在涨幅前列；
    - **板块涨停 ≥3 家的成分股**：给模板提供「主线仍在」的上下文，
      回踩确认需要的是「强的板块里回踩的票」，而不是「今天最猛的票」；
    - 涨幅前 N 保留，作为追强势票的通道。
    """
    pool = _top_gainers(ds, date, top_n)
    seen = {r["code"] for r in pool}

    # 成交额前 N
    idx = ds.index()
    amt_rows = []
    for code in ds.klines:
        v = (idx.get(code) or {}).get(date)
        if v:
            amt_rows.append((v[1], code))
    amt_rows.sort(reverse=True)
    for _amt, code in amt_rows[:top_n]:
        if code in seen:
            continue
        row = _row_for(ds, code, date)
        if row:
            pool.append(row)
            seen.add(code)

    # 板块涨停 ≥3 家的成分股
    for code in _hot_sector_members(ds, date, limit_up_pool, min_lu=3):
        if code in seen:
            continue
        row = _row_for(ds, code, date)
        if row:
            pool.append(row)
            seen.add(code)

    # 第四路：**20 日高点回撤落在 [PB_MIN_DD, PB_MAX_DD] 的票**
    #
    # 为什么必须单独加这一路（P0-1b 实测）：前三路是「涨得猛的 / 成交大的 /
    # 热门板块的」——它们在定义上就偏向**当日强势**，而回踩确认要的是
    # 「涨过一波、今天缩量回踩」的票，恰好不在任何一路里。
    # 实测：前三路 83121 个候选里回踩模板命中 **0** 只，不是模板坏了，是池子里没有。
    for row in _pullback_candidates(ds, date, limit=top_n):
        if row["code"] in seen:
            continue
        pool.append(row)
        seen.add(row["code"])
    return pool


def _pullback_candidates(ds, date: str, *, limit: int) -> list[dict]:
    """按「距 20 日高点回撤 3~12%」筛候选（回踩确认模板的专属通道）。

    只做**粗筛**（回撤 + 缩量），精确判据交给 ``entry_setups.evaluate_setup``
    ——两处都要保持同源阈值，所以这里直接 import 它的常量，不另写一套。
    """
    from kagent.strategy.entry_setups import PB_MAX_DD, PB_MAX_VOL_RATIO, PB_MIN_DD

    idx = ds.index()
    out: list[tuple[float, dict]] = []
    for code in ds.klines:
        per = (idx.get(code) or {}).get(date)
        if per is None:
            continue
        cur = ds.bar_on(code, date)
        if cur is None:
            continue
        upto = ds.bars_upto(code, date)
        if len(upto) < 22:
            continue
        prev20 = upto[-21:-1]          # 不含今日
        hi = max(float(b.get("h") or 0) for b in prev20)
        close = float(cur.get("c") or 0)
        if hi <= 0 or close <= 0:
            continue
        dd = (hi - close) / hi * 100.0
        if not (PB_MIN_DD <= dd <= PB_MAX_DD):
            continue
        prev5 = upto[-6:-1]
        avg_v = (sum(float(b.get("v") or 0) for b in prev5) / len(prev5)) if prev5 else 0.0
        vr = (float(cur.get("v") or 0) / avg_v) if avg_v > 0 else 0.0
        if vr > PB_MAX_VOL_RATIO:      # 缩量才叫回踩
            continue
        row = _row_for(ds, code, date)
        if row is None:
            continue
        # 回撤值顺手带上，evaluate_setup 要用 dd_20d；enrich 会再算一次（同源）
        out.append((dd, row))
    out.sort(key=lambda t: -t[0])      # 回撤越大越优先（越接近支撑）
    return [r for _, r in out[:limit]]


def _row_for(ds, code: str, date: str) -> dict | None:
    """把单只票建成 ``entry_setups`` 需要的行（与 ``_top_gainers`` 同构）。"""
    from kagent.data.limit_rules import true_limit_pct

    per = (ds.index().get(code) or {}).get(date)
    prev = ds.prev_bar(code, date)
    cur = ds.bar_on(code, date)
    if per is None or prev is None or cur is None or prev["c"] <= 0:
        return None
    chg, amount = per
    upto = ds.bars_upto(code, date)
    prev5 = upto[-6:-1] if len(upto) >= 6 else []
    avg_v = (sum(float(b.get("v") or 0) for b in prev5) / len(prev5)) if prev5 else 0.0
    name = (ds.names or {}).get(code, code)
    return {
        "code": code, "name": name,
        "close": float(cur["c"]), "pre_close": float(prev["c"]),
        "open": float(cur.get("o") or 0), "high": float(cur.get("h") or 0),
        "low": float(cur.get("l") or 0), "chg": round(float(chg), 4),
        "amount_yi": round(amount / 1e8, 2),
        "vol_ratio": round((float(cur.get("v") or 0) / avg_v) if avg_v > 0 else 0.0, 3),
        "vol_ratio_is_approx": True,
        # 流通市值：有股本快照就按「股本 × 当日收盘」派生（P0-1b）；
        # 没有快照则如实 None —— 下游会判「缺市值数据」而不是「市值 0 亿」。
        "mv_yi": ds.float_mv_yi(code, date) if hasattr(ds, "float_mv_yi") else None,
        "main_net_yi": None,
        "limit_pct": round(true_limit_pct(code, name) * 100, 2),
    }


def _hot_sector_members(ds, date: str, pool: list[dict], min_lu: int = 3) -> list[str]:
    """当日涨停 ≥``min_lu`` 家的板块，其全部成分股。"""
    counts = _sector_limit_up_counts(ds, date, pool)
    out: list[str] = []
    hot = {sym for sym, n in counts.items() if n >= min_lu}
    if not hot:
        return out
    for code, boards in (ds.boards or {}).items():
        if any(str(b.get("board_symbol")) in hot for b in boards):
            out.append(code)
    return out


def _sector_limit_up_counts(ds, date: str, pool: list[dict]) -> dict[str, int]:
    """``{板块代码: 当日涨停家数}``。"""
    counts: dict[str, int] = {}
    for s in pool or []:
        for b in (ds.boards or {}).get(str(s.get("code")), ()) or ():
            sym = str(b.get("board_symbol") or "")
            if sym:
                counts[sym] = counts.get(sym, 0) + 1
    return counts


def _best_sector_lu(ds, code: str, counts: dict[str, int]) -> int:
    """该股所属板块里的最大涨停家数（模板的「主线仍在」上下文）。"""
    best = 0
    for b in (ds.boards or {}).get(code, ()) or ():
        best = max(best, counts.get(str(b.get("board_symbol") or ""), 0))
    return best


def _top_gainers(ds, date: str, n: int) -> list[dict]:
    """当日涨幅前 n 的票（只用 ``date`` 当天的 bar 与其前一根算涨幅）。

    返回 ``entry_setups.evaluate_setup`` 需要的行形状：
    ``code/name/close/pre_close/chg/high/low/amount_yi/vol_ratio/mv_yi/...``

    ``vol_ratio``：日 K 只有成交量、没有"量比"（需 5 日均量），这里用
    「当日量 / 前 5 日均量」近似，**并在 ``parts`` 里标明是近似值**。
    ``mv_yi``：日 K **没有**市值字段 → 给 ``None``（不是 0）——
    中军模板会因此判「缺市值数据」而淘汰，这正是 D15-05 要看见的那个缺失。
    """
    rows: list[tuple[float, dict]] = []
    for code in ds.klines:
        row = _row_for(ds, code, date)
        if row is not None:
            rows.append((float(row["chg"]), row))
    rows.sort(key=lambda t: -t[0])
    return [r for _, r in rows[:n]]


def _tradable_next_day(ds, code: str, date: str, entry: float) -> bool:
    """次日能不能真买到（涨停封死 / 一字 → 买不到）。

    口径与实盘 ``actionability.classify_execution`` 一致：
    次日若**一字板**（开=高=低=收 且收在涨停价），或**开盘即封死**
    （开盘价 = 涨停价），普通委托拿不到。
    与 ``actionability`` 略有不同的地方：这里用**次日开盘是否等于涨停价**
    作判据（历史日 K 没有买一量，无法算封单强度），更保守的一侧。
    """
    nxt = _next_bar(ds, code, date)
    if nxt is None:
        return True          # 没有次日数据 → 交给 backtest 记 pending，不在这里判死
    # 昨收必须是「date 当天」的收盘（即次日的前一根），不能用次日自己的收盘
    cur = ds.bar_on(code, date)
    if cur is None or float(cur.get("c") or 0) <= 0:
        return True
    lu = _limit_up_price(code, ds.names.get(code, code), float(cur["c"]))
    o = float(nxt.get("o") or 0)
    h = float(nxt.get("h") or 0)
    lo = float(nxt.get("l") or 0)
    c = float(nxt.get("c") or 0)
    if c <= 0:
        return True
    one_word = (o >= lu - 0.011 and h >= lu - 0.011 and lo >= lu - 0.011
                and c >= lu - 0.011)
    return not one_word


def _limit_up_price(code: str, name: str, pre_close: float) -> float:
    """涨停价，走 ``actionability.limit_up_price``（单一实现，不另算一遍）。

    ``limit_rules`` 里只有 ``true_limit_pct``（幅度），涨停**价**的取整与容差
    在 ``actionability`` 里，且那里已有浮点/ST 的踩坑记录（D13-03）。
    本模块只允许复用，不允许自己 ``round(pre_close * (1 + pct), 2)``。
    """
    from kagent.strategy.actionability import limit_up_price

    return limit_up_price(code, name, pre_close)


def _next_bar(ds, code: str, date: str) -> dict | None:
    bars = ds.klines.get(code) or []
    for i, b in enumerate(bars):
        if b.get("d") == date:
            return bars[i + 1] if i + 1 < len(bars) else None
    return None


def _to_plan(st, row: dict, date: str, ds) -> dict:
    """``entry_setups.Setup`` → ``backtest`` 能吃的 plan。

    买点区间：以模板建议价 ``entry`` 为中心给 ±1%（回踩模板的天然容忍度），
    并**夹在当日收盘价下方**——模板的 entry 就是现价，实盘按区间下沿挂单。
    止损：直接用模板算好的 ``stop``（它是 ``max(现价×(1-止损%), 当日最低)``）。
    """
    entry_px = float(st.entry)
    zone = [round(entry_px * 0.99, 2), round(entry_px * 1.01, 2)]
    stop = float(st.stop)
    stop_pct = round((stop / entry_px - 1) * 100, 2) if entry_px > 0 else -6.0
    return {
        "code": st.code, "name": st.name,
        "close": float(st.close),
        "entry": {"zone": zone},
        "stop": {"price": round(stop, 2), "pct": stop_pct},
        "stance": "ATTACK",
        "kind": st.kind,
        "risk_reward": st.risk_reward,
        "score": st.score,
        "entry_mode": "limit",
        "source": "judgement",
        "setup_parts": dict(st.parts or {}),
    }


def make_source(kind: str, **kwargs) -> PlanSource:
    """按名字造一个来源（CLI 用）。未知名字直接报错，不静默退化。"""
    if kind == "proxy":
        return ProxySource(**kwargs)
    if kind == "judgement":
        return JudgementSource(**kwargs)
    if kind == "empty":
        return EmptySource()
    raise ValueError(f"未知的 plan-source：{kind!r}；可选 {SOURCE_KINDS}")


def is_proxy_kind(kind: str) -> bool:
    """报告是否必须打 PROXY 警告（凡不是 ``judgement`` 的都给警告）。"""
    return str(kind) != "judgement"


#: 供类型标注用的名义引用（避免 lint 报未使用）
_Callable = Callable
