# Kagent 修改计划（2026-12-15 起）

> 上游：[`docs/RETROSPECTIVE.md`](RETROSPECTIVE.md)（复盘结论与证据）。
> 本文件是**可执行**的方案：每项含 问题 → 做法 → 落点 → 验收命令 → 回滚。
>
> **统一的做事纪律**（来自复盘的教训，违反即视为未完成）：
>
> | # | 纪律 | 出处 |
> |---|---|---|
> | D1 | 一次只做一项；做完跑全量 `pytest`、**单独** commit、记 DECISIONS | 「130 文件一个提交」「四天压缩成 12 个提交」 |
> | D2 | 没有可复现数字的结论**一律降级**为「待验证」，不许写进 README 的能力章节 | 「22,869」「P95 2.9s」无法复现 |
> | D3 | 关键修复必须配**变异测试**（改错了必须变红） | 「测过 ≠ 测对」 |
> | D4 | 取不到给 `None`，不给 `0`；解码失败报 `decode_failed`，不报「取数为 0」 | `ANALYSIS_WIRING_UNITS.md` |
> | D5 | 每个 P0 项都必须产出**一个可测量的数字**，否则不算完成 | 「决策链从未被测量」 |
>
> **总日程**：P0 两周（决定项目是否值得继续投入）→ P1 一周（可信度修复）→ P2 三周（主动性兑现）→ P3 一个月（自我改进）→ 随时可做的收尾。

---

## 进度总表

| 项 | 主题 | 优先级 | 预估 | 依赖 | 产出（可测数字） |
|---|---|---|---|---|---|
| P0-1 | 回测走真实决策链 | 🔴 最高 | 5 天 | — | `n_judged` 笔、**扣费后**期望 R、vs 基准 |
| P0-2 | 入场模板真正生效 | 🔴 最高 | 2 天 | — | 候选命中率 %、RR 分布 |
| P0-3 | 让系统自己记账 | 🔴 高 | 3 天 | P0-1 | 已结案判断条数 → 目标 ≥30 |
| P1-1 | 校准样本自动积累 | 🟠 高 | 2 天 | P0-3 | 样本 n（目标 30）、ECE before/after |
| P1-2 | README 数字治理 | 🟠 高 | 1 天 | — | 数字全部可复现 |
| P1-3 | 契约同源（生成 types.ts） | 🟠 中高 | 2 天 | — | 漂移模块 0/12 |
| P1-4 | 测试隔离与门禁真实生效 | 🟠 中高 | 1 天 | — | 跑完全量 `git status` 干净 |
| P1-5 | 空转/死代码收敛 | 🟠 中 | 2 天 | — | `noop_jobs` ≤2、悬空引用 0 |
| P1-6 | 分支收尾 | 🟠 中 | 1 天 | — | 侧枝的未合并收获数 → 0 |
| P2-1 | 区间命中进入决策 | 🟡 高 | 3 天 | P0-1 | `entered_kagent=true` 占比 |
| P2-2 | 事件推导（告别纯预设） | 🟡 中高 | 5 天 | — | 推导触发次数/日 |
| P2-3 | 阶段 job 真接线 | 🟡 中高 | 5 天 | — | `noop_jobs`=0、阶段验证覆盖 |
| P2-4 | 触发率测量层 | 🟡 中 | 2 天 | — | 应报/实报覆盖率 |
| P2-5 | 前端最小测试 | 🟡 中 | 2 天 | P1-3 | CI 里前端也有断言 |
| P3-1 | 校准闭环闭合 | 🟢 中 | 3 天 | P1-1 | 已校准置信度 vs 公式分 |
| P3-2 | 被断言的因果 | 🟢 中 | 4 天 | P0-1, P3-1 | 因果链断点计数 = 0 |
| P3-3 | 策略库与择优 | 🟢 中低 | 3 周 | P0-1 | 3 个策略的负结果记录 |
| P4 | 卫生债（可随时做） | ⚪ 低 | 4 天 | — | 见 §5 |

---

# P0 · 让系统第一次被测量（两项，两周）

> 这四项不完成，后面所有功能都是往一个未被测量的系统上加功能。
> **P0 做完前不接新功能。**

---

## P0-1 · 回测走真实决策链（`strategy/`）

### 问题
`history_dataset.build_days()` 第 565 行 `plans = proxy_plans(pool, ds, date)`——
408 笔回测的标的是「涨停池次日」代理口径，**与 Kagent 自己的判断无关**。
所以「回测跑通」不能推出「系统有效」（`RETROSPECTIVE.md` §4.1）。

### 做法：加一条「决策来源」轴，两套口径并存，绝不混用

**新增 `kagent/strategy/plan_source.py`**

```python
"""计划来源适配器：把「怎么选出候选」与「怎么结算」解耦。

为什么需要这一层：此前 build_days() 里 plans 由 proxy_plans() 直接产出，
于是回测数据里没有任何一处记录「这 408 笔是不是 Kagent 的判断」。
口径一旦混用，回测数字就无法归因。
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable, Protocol

class PlanSource(Protocol):
    #: 写进 DayResult 的机器可读口径名
    kind: str
    #: 人读说明（必须出现在报告首页）
    label: str
    def __call__(self, ds: "Dataset", date: str, *,
                 limit_up_pool: list[dict]) -> list[dict]: ...

@dataclass(frozen=True)
class ProxySource:
    kind: str = "proxy"
    label: str = "代理口径：涨停池连板≥N 且封死，次日开盘买入（与 Kagent 判断无关）"
    kwargs: dict = None
    def __call__(self, ds, date, *, limit_up_pool):
        from kagent.strategy.history_dataset import proxy_plans
        return proxy_plans(limit_up_pool, ds, date, **(self.kwargs or {}))

@dataclass(frozen=True)
class JudgementSource:
    """用 Kagent 自己的判断产出计划。

    ⚠️ 只读 D0 及以前的数据：regime/结构/情绪所需的横截面一律取自
    ``ds`` 中 <= date 的日线，**不得**调用 live 层（那里拿的是今天实时盘面）。
    """
    kind: str = "judgement"
    label: str = "决策口径：Kagent 自查（regime→playbook→entry_setups→风控闸门）"
    def __call__(self, ds, date, *, limit_up_pool):
        ...
```

**关键约束（否则又是自欺）**

1. `JudgementSource` **不得 import `kagent.live.*`**——加一条测试：
   ```python
   def test_judgement_source_does_not_import_live():
       import ast, pathlib
       src = pathlib.Path("kagent/strategy/plan_source.py").read_text("utf-8")
       tree = ast.parse(src)
       imported = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module]
       assert not any(m.startswith("kagent.live") for m in imported)
   ```
2. 决策侧只喂 `<= date` 的 bar：复用已修好的 `backtest._bars_upto()`（`backtest.py:81`）。
3. 报告**首页**必须打印 `label` 与 `kind`；`kind=proxy` 的报告顶部加：

   ```
   ⚠️ PROXY 口径：本报告的标的不来自 Kagent 判断，不能用于评价系统有效性。
   ```

**改动落点**

| 文件 | 改什么 |
|---|---|
| `kagent/strategy/plan_source.py` **(新)** | `PlanSource` 协议 + `ProxySource` + `JudgementSource` |
| `kagent/strategy/history_dataset.py:542-585` | `build_days(..., plan_source: PlanSource \| None = None)`；`out.append({..., "source": plan_source.kind, "source_label": plan_source.label})` |
| `kagent/strategy/backtest.py:245-260` | `DayResult.source` 透传；`to_dict()` 带上 |
| `kagent/strategy/backtest.py` `run_backtest(...)` | 新增 `cost_bps: int = 0`（默认 0 = 保持旧口径，但报告里标「未计成本」） |
| `scripts/run_backtest.py` | 新增 `--plan-source proxy\|judgement`、`--cost-bps 15`；两者都跑，输出对照表 |

**扣费口径（必须实现，否则百分比没意义）**

- 买：次日 **开盘价 × (1 + 滑点)**，滑点用 `--cost-bps` 的一半；
- 卖：**收盘价 × (1 − 滑点)**；
- 手续费：佣金双边 `3bps`（可配）+ 卖出印花税 `5bps`（可配 `--stamp-bps 5`）；
- 涨停封死买不进的样本按现行 `actionability` 口径 **不计入收益，计入 `unfilled_n` 并单列**。

### 验收

```powershell
# 1) 两套口径并存
python scripts/run_backtest.py --plan-source proxy      --out data/backtest_proxy.json
python scripts/run_backtest.py --plan-source judgement  --out data/backtest_judgement.json

# 2) 报告首页必须有口径标签
Select-String -Path data/backtest_judgement.json -Pattern '"source": "judgement"'

# 3) 未计成本的旧结论必须失效（防止误引用）
python -c "import json;r=json.load(open('data/backtest_proxy.json'));print(r['cost_model'])"
#   → 期望 "unmodeled" 除非显式带了 --cost-bps

# 4) 全量回归
python -m pytest -q -p no:faulthandler
```

**完成的定义**：`data/backtest_judgement.json` 里出现 **`n_judged`**（Kagent 自己给出的计划笔数）与
**扣除 `--cost-bps 15` 后**的期望 R。
**若 `n_judged` 极少（大概率 <10，因为系统目前只结案 26 条判断），这本身就是一个可交付的结论**——
它精确地说明「系统今天还不具备被评价的样本量」，而不是继续拿 proxy 数字说话。

---

### P0-1 的实测结果（2026-12-14，已落地）

`python -m scripts.run_backtest --plan-source judgement`（257 个交易日 / 295.7s）：

```
标的来源  [judgement] 决策口径：Kagent 自查，逐日重算，只读 <= date 的日线
成交笔数  0
```

**n_judged = 0。** 解释见 `DECISIONS.md` D15-05——24 天窗口 1440 个候选的淘汰理由：

| 原因 | 占比 | 性质 |
|---|---|---|
| 已涨停 / 涨停后开板（买不到） | 62.3% | 规则正确 |
| 当日涨幅 ≥ 延伸线（追高） | 15.7% | 规则正确 |
| 北交所 / ST / 成交额 / 量比 | 16.3% | 规则正确 |
| **缺市值数据** | 5.7% | **数据缺口** |

约 94% 是策略设计使然：入场模板本就是「RR≥2 且能买」的稀缺组合，
而「当日涨幅前 60」这个候选池天然偏向已涨停的票。

**所以 P0-1 的结论不是「系统无效」，而是「用这个候选池 + 这两条模板，
系统在 257 天里一次都没给出可执行计划」——这是一个可操作的可测量事实。**

### P0-1a 完成记录（2026-12-15，已落地）

三步全部做完，`n_judged` 从 **0 → 489**：

| 步骤 | 做了什么 | 结果 |
|---|---|---|
| 候选池扩容 | 涨幅前 N ∪ 成交额前 N ∪ 热点板块成分股；`sector_limit_ups` 由 0 改为真实计算 | `evaluable_share` **0% → 88.1%**（83121 个候选） |
| 市值问题定性 | 实测证明**股本/市值无法从历史 kline 推导**（`amount ≡ v × 均价`，三字段线性相关；按"手"解释 `v` 会得换手率 454%/日） | 改为显式「候选通道」：`allow_missing_mv`，**打 `mv_missing` 标记**，实盘永远禁用 |
| 模板归因 | `by_setup_kind` 透传 | 489 笔全部来自**中军蓄势**，回踩确认 0 笔 |

**决策口径实测（257 交易日 / 440–631s）：**

```
成交笔数  489          胜率 46.4%（227 胜 / 262 负）
期望(毛)  +0.0024 R    期望(扣费 0.41%/来回)  -0.0017 R
累计      -4.96%       最大回撤 6.28%
按 regime STRUCTURE 302 笔 46.0% / TREND 187 笔 47.1% / DEFENSE 0 笔
撮合      solid 442 / conservative 30 / optimistic 17
```

**结论：毛期望为正、扣费后为负 —— 这不是可交易的优势。**
边际利润（0.0024R）小于一个来回成本（0.41%），胜率 46.4% < 50%。
这是本项目第一次**用系统自己的判断**算出来的数字（此前 408 笔是涨停池 proxy）。
它确实优于 proxy（−0.0055R / 35.8%），但**仍然不够好**。

### P0-1b · 把"未过滤市值"变成真实市值（P0-1a 遗留，**阻塞 P0-2 的定标**）

`mv_unfiltered` 意味着那 489 笔是在"市值未知"的前提下产生的，
**不能**用来回答"中军模板有效吗"。两条路，**必须选 2**：

- ❌ 用当前市值回填历史 → 幸存者偏差（今天市值大的票本来就是涨上来的）。
- ✅ 引入**股本变迁**数据源，按日构造流通市值。已核实候选：
  [eltdx](https://pypi.org/project/eltdx/) 提供 `client.corporate`（股本变迁、除权除息）；
  也可用 [akshare](https://akshare.akfamily.xyz/) 的 `stock_individual_info_em` 等接口。
  **验收**：`probe()["mv_unfiltered"] == 0`，且重跑后 `filled_n` 与结论一起变化。

同时补候选池第四路：**20 日高点回撤 3~12%** 的宽扫描——
这是回踩确认模板目前 0 命中的直接原因（候选池里没有"正在回踩"的票）。

刚测出的 0 意味着：**在拿它评价系统之前，必须先证明候选池能产出标的。**
两件事按顺序做，不许跳步：

1. **候选池扩容并多样化（1 天）**
   现在只取「当日涨幅前 60」，其中 55% 已涨停、7% 开板——**池子本身就是「买不到」的池子**。
   改为「涨幅前 200 ∪ 成交额前 200 ∪ 所属板块当日涨停 ≥3 家的成分股」，取并集。
   验收：`probe()["candidates_seen"]` 中「可评估（未涨停/未开板/非 BJ/非 ST）」占比 ≥ 50%。

2. **历史侧补市值，但用「披露口径」而非「回填口径」（2 天）**
   中军模板的「市值 ≥30 亿」需要 `mv_yi`，历史日 K 没有。两个选择，**必须选 2**：
   - ❌ 用当前市值回填历史 → 幸存者偏差（今天市值大的票，本来就是涨上来的）。
   - ✅ 用 `float_shares × close` 按日算**流通市值**，并把阈值从「总市值 30 亿」
     改成分位（流通市值 P75），理由写在模板 docstring 里：
     模板要的是「承接大资金」，流通市值比总市值更贴近这个意图。
   验收：`probe()["data_missing"]` 占比 < 5%，且 `zb_hit > 0`。

**P0-1a 完成后再回到 P0-2**——两者的根因是同一个（候选池的字段与范围），
所以 P0-2 的 Step 1/2 可以直接合并进这里做。

### 风险与回滚
- 风险：`JudgementSource` 用 live 层 → 未来函数。**已用静态断言钉死**。
- 回滚：`--plan-source` 缺省值保持 `proxy`；删 `plan_source.py` 不破坏既有路径。

---

## P0-2 · 入场模板真正生效（`strategy/entry_setups.py`）

### 问题
候选池 `snap["_candidates"]` 只挑部分键，长期不含 `total_market_cap_ab`，
于是 `mv_yi` 恒读到 0，中军模板每只都判「市值 0 亿 < 30 亿」——**2026-12-14 实测 24/24 全灭，
入场模板从未生效过一次**（`entry_setups.py:206-208`）。

### 做法：三步，**先证明它现在活着**，再谈阈值

**Step 1｜定位字段在哪一步丢的（1 天）**

字段存在，只是没进候选池：`service.py:767` 在构造快照行时算过 `"mv_yi": _round(_f(m.get("total_market_cap_ab")) / 1e8, 1)`。
所以要查的是「构造候选池时把哪些键挑走了」。

```powershell
grep -rn "_candidates" kagent/    # 找到挑键的地方
```

写一个**可复现的诊断脚本** `scripts/diag_entry_setups.py`：

```python
"""统计入场模板的逐条淘汰原因分布——回答「模板到底卡在哪一条」。

此前的结论「24/24 全灭」只说明全部失败，没说明**失败在同一原因**上，
于是把「字段缺失」误当成了「这票不是中军」。
"""
# 输出：{原因文案: 计数}，并对 mv_yi is None 单独计数 labeled "数据缺失（非淘汰）"
```

**Step 2｜把「缺字段」与「真淘汰」在输出上分开（0.5 天）**

`entry_setups.py` 已开始这样做了（`:233-236`）。补齐两处：
- 候选池改为 **白名单透传**：`_CANDIDATE_KEYS` 显式列出 `entry_setups` 读的所有键，
  新增一条测试：**`entry_setups` 里出现的每个 `row.get("X")` 都必须在 `_CANDIDATE_KEYS` 里**（AST 扫描）。
  这条测试能永久防止同类字段被悄悄挑掉。
- `why` 里缺数据的项统一以 `"缺 X 数据（不猜）"` 开头，便于脚本统计。

**Step 3｜阈值定标（1 天）——这一步才允许动数字**

用 `data/history/` 反推，而不是继续拍：

| 阈值 | 现状 | 定标方法 |
|---|---|---|
| `ZJ_MIN_MV_YI=30` | 手拍 | 全市场市值分位数 P50/P75/P90，按「中军」定义取分位 |
| `ZJ_MIN_CHG` / `ZJ_MIN_VOL_RATIO` / `ZJ_MAX_VOL_RATIO` | 手拍 | 历史样本覆盖率曲线，取「命中数 ≥ 每档 ≥30 笔」的区间 |
| `MIN_RR=2.0` | 手拍 | RR 分档 × T+1 收益的单调性检查，选单调性成立的最小 RR |
| `STOP_PCT=6.0` / `PB_MAX_DD=12.0` | 手拍 | 与分板上限 `max_stop_pct()` 对齐的敏感性扫描 |

产出 `docs/ENTRY_SETUP_CALIBRATION.md`：每张表给「候选阈值 → 历史命中数 → 该档 T+1 期望 R」，
并**明写「哪些仍然是猜的」**。

### 验收

```powershell
python scripts/diag_entry_setups.py            # 淘汰原因分布：数据缺失项必须为 0
python -m pytest tests/test_entry_setups.py -q  # 必须出现「模板能产出 ≥1 个 setup」的用例
python -m pytest tests/test_candidate_keys.py -q
```

**完成的定义**：`diag_entry_setups` 中 **`缺市值数据` 计数 = 0**，且中军模板在真实快照上
命中数 **> 0**（不是 24/24 全灭）。

### 风险
- 放开市值条件可能一次放出大量候选 → 用 `n_hit` 上限 + 报告先看分布，不直接改 live 行为。

---

## P0-3 · 让系统自己记账（已被证明是"神经断了"的那一段）

### 问题
- 自己的判断只有 **26 条 / 9 个交易日** 结案，其中 CONFIRMED 仅 1 条；
- 因子权重样本 **18 / 20**，从未调整过；
- 25/26 条 `cause` 为空 —— 「先把因果修好」停在工作区（8 个未提交文件），未入库。

### 做法

**Step 1｜先把工作区那 8 个文件收口（0.5 天）**

```powershell
git diff --stat                       # 现状：8 M + 4 ??
python -m pytest -q -p no:faulthandler
git add -A && git commit -m "feat(ledger): 结案因果与止损/目标口径（回测走真实链的前置）"
```

> 这一步几乎是零成本的收益：**一批已经写好、已经测过、但没入库的因果归因改造**。

**Step 2｜提高结案密度（1.5 天）**

结案数（26 条）是**样本量瓶颈**，不是算法问题。三处密度来源：

| 来源 | 现状 | 改法 |
|---|---|---|
| 只有 EOD 结案 | `judgement_history.jsonl` 绝大多数 `mode=eod` | 加 `mode=intraday`：盘中每段（竞价/开盘30/盘中）一旦某条验证点被结案就落一行 |
| 只有 4~5 张卡 | 主卡固定 J1–J5 | **不改**（扩卡会引入新变量）；改为提高**每张卡的验证点**结案粒度 |
| 判定后不再更新 | `T-截止时间后才结案`（`5003482` 已修） | 保留。**不许为了让数字变多而放宽到期门槛** |

**Step 3｜因果归因必须非空（1 天）**

`verdict_log` 里 25/26 条 `cause` 为空。规则：
> 结案时**必须**给出 `cause ∈ {模式内亏损, 被走势欺骗, 执行偏差, 运气/缺数据}` 之一，
> 或显式 `cause=None + cause_reason="无法归因（缺 X）"`。**禁止静默留空。**

```python
# kagent/live/verdict_ledger.py
def append(rec: dict) -> dict:
    if rec.get("result") in ("confirmed", "falsified") and "cause" not in rec:
        raise ValueError("结案必须带 cause（或显式 cause=None + cause_reason）")
    ...
```

### 验收

```powershell
# 结案条数（目标：两周内 ≥30，且 mode 至少两种）
python -c "import json,collections;rows=[json.loads(l) for l in open('data/memory/judgement_history.jsonl',encoding='utf-8')];print(collections.Counter(r.get('mode') for r in rows), len(rows))"

# cause 空值（目标 0）
python -c "import json;rows=[json.loads(l) for l in open('data/memory/verdict_log.jsonl',encoding='utf-8')];print('empty cause:', sum(1 for r in rows if r.get('result') in ('confirmed','falsified') and r.get('cause') is None and not r.get('cause_reason')))"
```

**完成定义**：**≥30 条已结案判断**、`cause` 静默为空 **= 0**、`mode` 覆盖 `eod` + `intraday`。

---

# P1 · 把"已经会了的东西"兑现（一周）

> 这一档的共同特点：**改动小、风险低、但直接决定别人（和未来的你）能不能相信这个项目。**

## P1-1 · 校准样本自动积累

**问题**：`CalibrationStore.record()` 生产侧仍近乎零调用；`data/calibration.json` 样本 n=5 且 5 条相同；
ECE before = after = 0.60 —— **校准器没有数据可用**。
`memory_mirror._seal_if_new` 已经接了写侧，但结案条数太少，样本自然不涨。

**做法**
1. 依赖 P0-3 提高结案密度（**这是主因，不要绕过**）；
2. `shadow_run/live_runner.py:254` 显式用内存态 store（注释「不污染持久化校准库」）→ 改为**写影子专用文件** `data/calibration_shadow.json`，
   与生产库分开但都持久化；
3. `CalibrationStore.status()` 增加 `n < 30` 时的显式文案：
   `"校准样本不足（n=5/30），当前置信度为公式值，不可当作概率解读"` —— 并让它出现在卡片的 `llm` 元数据里。

**验收**
```powershell
python -c "from kagent.metrics.calibration import CalibrationStore; s=CalibrationStore('data/calibration.json'); print(s.status())"
# 目标：n >= 30，ECE before != after，且 status 里能读到期数
```

---

## P1-2 · README 与文档数字治理（1 天）

**问题**：README 有 7 个互斥的测试数字；「22,869 条命中」「P95 2.9 秒」「9 个区间」不可复现或口径错；
「主动推送」「契约零漂移」「前后端类型同源」不成立（复盘 §4.6）。

**做法**：**不许手写任何数字。** 所有数字由脚本生成。

**新增 `scripts/docs_metrics.py`**

```python
"""从代码与真实产物生成 README 里所有可核验数字，写进 <!--METRICS:START--> ... <!--METRICS:END-->>。

为什么必须生成：README 里的「1,921 项测试」「22,869 条命中」都曾经是手写的，
手写的数字会随代码变化而失真，而失真的数字比没有数字更糟——它让读者相信了错误的事。
"""
def collect() -> dict:
    return {
        "tests_passed": ...      # 解析 pytest 最后一次结果
        "tests_collected": ...,
        "iv_rows_by_day": {...}, # 真实读 var/iv/*.parquet 统计
        "iv_p95_hot_s": ...,     # 热态区间扫描
        "iv_p95_e2e_s": ...,     # 生产落库 elapsed_ms
        "n_judged_eod": ...,     # 已结案判断条数
        "calib_n": ...,          # 校准样本数
        "backtest": {"source": ..., "n": ..., "expectancy_r": ..., "cost_model": ...},
    }
```

**改 README 的四处硬表述**

| 原表述 | 改为 |
|---|---|
| `1,921 项测试通过`（页首徽章 + 工程质感段） | 脚本生成 + **注明日期** |
| 「22,869 条规则命中 / P95 2.9 秒 / 9 个区间」 | 生成值；并分两行写清楚「热态扫描 P95」与「生产端到端 P95」 |
| 「持续扫描、**主动推送**、静默归档」 | 改为「持续扫描、**WebUI 内醒目提示**（无离线推送通道，见 §限制）」 |
| 「契约零漂移 / 前后端类型同源」 | P1-3 做完之前**删掉这句**；做完后改为「由 `scripts/gen_types.py` 生成，CI 校验」 |

**新增一节「已知限制」**（诚实清单，从复盘 §4/§5 直接摘）：
无离线推送；结构判定主链 job 空转（P2-3 修复前）；`analysis/` 10 模块未接线；校准样本不足；回测口径。

**验收**
```powershell
python scripts/docs_metrics.py --check   # 与 README 里的块不一致 → 退出码 1
```

---

## P1-3 · 契约同源（2 天）

**问题**：`frontend/src/types.ts`（1697 行）是**手抄**的；重跑生成器 **5/12 模块已漂移**；
生成器漏 8 个契约模块（`iv.py` 12-12、`stock_analysis.py` 12-10 都改过却没 JSON）；
后端一直发 `memory`，`types.ts` 没有该字段。

**做法**

1. **补齐生成器**：`docs/generate_contract_schemas.py:30` 的模块清单补上
   `iv / stock_analysis / analysis_trace / action / intraday / t_trading / provenance / human_decision`；
2. **新增 `scripts/gen_types.py`**：pydantic 模型 → TypeScript interface（`json-schema-to-typescript` 或自写 ast 映射，
   只要覆盖 `BaseModel/Field/Optional/Literal/list/dict` 即可）；
3. 产出 `frontend/src/types.gen.ts`，`types.ts` 只保留 UI 专属类型并 `export * from './types.gen'`；
4. `frontend/package.json` 加 `"gen:types": "python ../scripts/gen_types.py && prettier --write src/types.gen.ts"`；
5. `scripts/test_gate.py` 增加**契约漂移检查**：重跑生成器到临时目录，与仓库中文件逐字节比较。

**验收**
```powershell
python docs/generate_contract_schemas.py && git diff --exit-code docs/contracts/json   # 必须无 diff
python scripts/gen_types.py --check                                                      # 必须无 diff
npx tsc --noEmit
```

---

## P1-4 · 测试隔离与门禁真正生效（半天～1 天）

**问题**（复盘 §5 🔴 第 5 条，**实测可复现**）：
- `tests/conftest.py:105-107` 把 `service_mod.CACHE_DIR` 重定向到 tmp —— **无效**：
  `service.py:435` 的 `cache_dir: Path = CACHE_DIR` 是 **dataclass 字段默认值，类定义时已固化**；
- `scripts/test_gate.py:35-39` 的 `PROTECTED_DIRS` **不含 `data/cache`**；
- 两者合起来 → **跑一次全量就写 7 个生产文件**，而门禁看不见。

**做法**

1. `LiveMarketService.cache_dir` 改为 `ClassVar` 或 `field(default=None)` + `__post_init__` 读取模块级 `CACHE_DIR`；
   （同理复核 `stock_analyst / theme_lines_source / watchlist` 里所有 `= CONST` 形态的默认值）
2. `test_gate.py` 的 `PROTECTED_DIRS` 增加 `data/cache`；`_BACKEND_WRITE_HINTS` 的「无法归因」规则保持；
3. **新增回归测试 `tests/test_isolation_effective.py`**：

```python
def test_cache_dir_redirect_actually_takes_effect(tmp_path, monkeypatch):
    import kagent.live.service as svc
    monkeypatch.setattr(svc, "CACHE_DIR", tmp_path)
    assert svc.LiveMarketService().cache_dir == tmp_path, (
        "CACHE_DIR 是模块级常量，但 dataclass 默认值在类定义时就固化了——重定向无效"
    )
```

4. 每次跑全量前后各比对一次 `data/cache/live` 的 MD5（门禁已能，但要只比较「测试期间新增」）。

**验收**
```powershell
# 生产目录快照
$ before = (Get-ChildItem data/cache/live -Recurse -File | Get-FileHash | ForEach-Object Hash) -join ''
python -m pytest -q -p no:faulthandler
$ after  = (Get-ChildItem data/cache/live -Recurse -File | Get-FileHash | ForEach-Object Hash) -join ''
if ($before -ne $after) { throw "测试仍写生产缓存" }
python scripts/test_gate.py
```

---

## P1-5 · 空转与死代码收敛（2 天）

| 项 | 做法 |
|---|---|
| `register_defaults()` 不传 handlers（8 个 `_noop`） | 先不动行为（P2-3 才真接线），但**让自检能报出来**：`trigger_owners.check()` 里 `_noop` 的 job 必须计入 `findings`（**不是 deferred 就放过**），并让 `/pulse` 显示 `noop_jobs=8` |
| `analysis/` 10 个零引用模块 | 每个模块**二选一**并落到 `docs/ANALYSIS_WIRING_STATUS.md`：①进 P2 接线清单（带目标日期）②**删除**。**不允许第三种状态「待决定」** |
| `docs/ANALYSIS_WIRING_STATUS.md` 里两条错误理由 | `breadth.main_net_yi`（字段不存在）、`roles.py`（文件不存在）→ 改正 |
| `docs/plan.md` 删除后约 350 处 `plan §X` 注释 | 二选一：①把 `plan.md` 从 git 历史恢复进 `docs/spec/plan_v1.md`（**推荐**，注释立刻重新有指向）②批量改写注释为 DECISIONS 编号 |
| 死代码 | `cli.py` / `prompts/registry.py` / `rsi/store.py` / `rsi/writer.py` / `memory/postgres_store.py`：要么接（rsi 进 P3-2），要么删；`factor_by_percentile` 直接删 |
| `docs/contracts/json` 停更 | 由 P1-3 的生成器 + 门禁解决 |
| `scripts/verify_e2e.py:63` | 改正标题或实现——**二者必须一致** |

**验收**
```powershell
python -c "from kagent.runtime.trigger_owners import check; print(check()['findings'])"   # 必须 == noop 数量
grep -rn "待决定" docs/ANALYSIS_WIRING_STATUS.md                                          # 必须 0
```

---

## P1-6 · 分支收尾（1 天）

**问题**：`feat/win-desktop-package` 有真东西（`kagent/desktop.py` 561 行、`kagent.spec`、
`scripts/build_win.ps1`、`test_desktop_packaging.py`、`docs/DESKTOP.md`），**main 上一个都没有**；
`dist/Kagent.exe` 比源码旧 6 天、99 个 py 模块已改，且 `.spec` 不在 main → **构建配方丢失**。
另外三个指向旧 HEAD 的分支（`fix/p0-a-data`、`fix/analysis-backlog`、`backup/...`）`+0 commits`，是噪声。

**做法**
1. `git diff main...feat/win-desktop-package --stat` → 逐文件判断：进 main / 弃用；
   - **`kagent.spec` 与 `scripts/build_win.ps1` 必须进 main**（构建可复现）；
   - `kagent/desktop.py` 若与 main 的 `paths.py` 冲突，以 main 的路径解析为准改写；
2. 重新构建一次 `dist/`，记录 exe 的 **git sha**，写进 `docs/DESKTOP.md`；
3. `.gitattributes` 增加 `dist/** -text`；`dist/` 仍不入库，但**记录重建命令与校验和**；
4. 删除 `+0 commits` 的三个分支。

**验收**
```powershell
git ls-tree -r --name-only main | Select-String 'kagent.spec|build_win.ps1|desktop.py'
powershell -File scripts/build_win.ps1        # 可重复构建
Test-Path dist/Kagent/Kagent.exe
```

---

# P2 · 把「主动」做完整（三周）

## P2-1 · 区间命中真正进入决策（3 天）

**问题**：四个交易日 **197,253 条命中，`entered_kagent` 100% 为 False，且硬编码**
（`kagent/scanner_core/iv_backend.py:460` `entered_kagent=False`）。

**做法**
1. `_to_contract(f)` 增加 `entered_kagent` 参数，由调用方（`ivchannel/scan.py`）决定；
2. **决策消费点**（至少接一个，否则永远是存档）：
   - `entry_setups`：命中 `1★/6★/19/20` 且方向一致的标的，作为 `setup` 的**加分证据**（不改硬闸门，只加 `evidence` 字段）；
   - `monitor.evaluate`：区间命中若与持仓方向冲突 → 产出 `IV_CONFLICT` 观察告警（**不进交易**，符合 plan §0「资金流/衍生信号只交叉验证」精神）；
3. 落库时真的写回 `entered_kagent=true/false`，并给 `/api/v2/iv/day/{date}` 增加聚合：
   `{"total": N, "entered": M, "ratio": M/N}`。

**验收**
```powershell
python -c "import json,glob; rows=[r for f in glob.glob('var/iv/*.parquet') for r in __import__('pandas').read_parquet(f).to_dict('records')]; print(len(rows), sum(1 for r in rows if r.get('entered_kagent')))"
# 目标：entered > 0，且 ratio 出现在 /api/v2/iv/day 里
```

## P2-2 · 事件推导（5 天）——告别「规则引擎 + 定时器」

**问题**：用户的定性是「**规则引擎 + 定时器 + 文本润色器**」；`D12-05`（分时斜率剧变通道）至今待办；
系统不会因为今天缩量而取消某区间，也不会因 14:09 异常形态临时插入判断窗口。

**做法（最小可用版）**
1. **新股 `kagent/live/reactor.py`**：输入前一分钟/当前分钟的全市场宽度切片，输出 `ReactorEvent`：
   `kind ∈ {VOLUME_COLLAPSE, INDEX_BREAK, BREADTH_SWING, SECTOR_ROTATE}`，`severity ∈ {info, alert, halt}`；
2. **把「预设」改成「推导」**：`pulse.py` 的 `poll_interval(phase)` 改为
   `poll_interval(phase, reactor_state)`——静止时放宽到 120s，`reactor` 报 `alert` 时收紧到 15s；
3. **临时判断窗口**：`reactor` 报 `halt` 时，允许在当前区间之外插入一次 `build_judgements()` 重算，
   并在卡片上标注 `triggered_by: "reactor:INDEX_BREAK"`（**让"谁触发的"可见**）；
4. 所有 reactor 事件写 `signal_ledger`，可回放。

**验收**
```powershell
python -m pytest tests/test_reactor.py -q
# 回放一段历史分时，统计「推导触发」次数，与「预设触发」并列输出
python scripts/replay_reactor.py --day 2026-12-11
```

**完成的定义**：回放历史盘中数据，能产出 **≥1 类**「预设时刻之外」的触发，并能在 UI 上看到 `triggered_by`。

## P2-3 · 阶段 job 真接线（5 天）

**问题**：`premarket / auction / open30 / t_window / close_pipeline` 5 个 job 在 OWNERS 里标「已接线」，
实际是 `_noop`（`app.py:72` 不传 handlers）。这是**比标 deferred 更能骗人**的状态。

**做法**
1. **一次只接一个 job**，顺序按「用户能立刻感知」排：
   `premarket`（盘前观察池 + 昨日结账提示）→ `auction`（竞价三段验证）→ `open30` → `t_window` → `close_pipeline`；
2. 每个 handler 落地后：
   - `trigger_owners.OWNERS[job]` 的 `deferred` 标记**删除**；
   - 加一条**端到端用例**：`catch_up_on_start` 模拟跳过时刻后，能补跑且产出落盘；
3. `/pulse` 的 `triggers` 必须显示每个 job 的 `last_run_at / last_status`。

**验收**
```powershell
python -c "from kagent.runtime.scheduler import build_default_specs; print([j.id for j in ...])"
python -c "from kagent.runtime.trigger_owners import check; print(check()['noop_jobs'])"
# 目标：noop_jobs = 0
```

## P2-4 · 触发率测量层（2 天）

**问题**：告警「漏报」无法被发现——`evaluate` 内部 `continue` 不记账、`_seen` 抑制数不计数、
`data_source_health` 全仓无人写入（`/health` 恒返回 `source=unknown, quality=ok`）。

**做法**
1. `monitor.evaluate` 的每个 `continue` 改为 `skip(kind, reason)` 计数器；
2. `/pulse` 增 `coverage: {should_alert, did_alert, suppressed_by_dedup, skipped_by_data}`；
3. `api/app.py` 的 `health()` 真正写入 `data_source_health`；
4. 加一条**自检**：`should_alert > 0 && did_alert == 0` 持续 3 轮 → `DATA_DEGRADED` 告警。

## P2-5 · 前端最小测试（2 天）

**问题**：前端 81 文件 21,153 行，**零单元测试**；playwright 只存在于手写 smoke 脚本里。

**做法**：接入 `vitest` + `@testing-library/react`，先只覆盖 3 个最容易回归的点：
`BoardApp` 的阶段切换、判断卡证据按钮的 id 映射、`MoreMenu` 里 7 个面板都真的能打开
（12-11 那次「5 个面板点不出来」的直接防回归）。

---

# P3 · 让"自我改进"真正成为因果，而不只是功能（一个月）

> 这一档的原则：**每加一条反馈链路，都必须先设计它的"停止条件"。**
> 没有停止条件的自适应＝「准确地学会一个错误的策略」（复盘 §4.4 作者原话）。

## P3-1 · 校准闭环闭合
样本 ≥30 后，把 `_card_confidence` 从公式分改为**校准后概率**，并在卡片上同时展示两者与差值；
界面上必须显示「校准样本 n=xx」。

## P3-2 · 被断言的因果（4 天）
每条「教训」必须能被一条**可执行断言**复述：
```
教训：拆股后市值字段缺失导致中军模板全灭
断言：test_no_candidate_field_is_dropped（AST 扫描 row.get 键 ⊆ _CANDIDATE_KEYS）
```
产出 `docs/CAUSAL_LINKS.md`：`因果 → 断言 → 文件:行号 → 最近一次通过时间`。断点数 ≥ 10。

## P3-3 · 策略库与择优（3 周）
把「A 方案（T+1 开盘买涨停股）」这类**已被证伪**的结论固化进 `kagent/strategy/hypotheses/`：
- 每个策略 = `{假设, 证伪条件, 回测口径, 结论(负/正), 样本量, 日期}`；
- 只允许在 P0-1 的**决策口径**下比较；
- 负结果与正结果**同等入库**——「任何 T+1 开盘买入涨停股次日行情的策略都只拿得到左尾」
  是本项目最有价值的资产之一，它必须比任何正结果更显眼。

---

# §5 · P4 卫生债（可随时插做，单项 ≤ 半天）

| 项 | 命令/位置 |
|---|---|
| `KAGENT_TMP_MARKER/` 空目录、`tools/*.pyc` ×4 | ✅ 已删（均未入库） |
| `data/calibration.json` 加入 `.gitignore` 或改为入库样本 | `.gitignore` |
| `live/api.py` 2860 行 → 三拆 | ⏸️ **经评估不做**：2956 行但路由数为 0（已拆到 api_*.py），无死代码可删；纯重构风险 > 收益。见 D15-13 |
| 243 处 `except Exception`：S110/S112 加记录 | ✅ **82 处静默全部接上 faults**（控制流不变）。见 D15-13 |
| 7 组循环依赖 | ⏸️ **经评估不做**：无实际故障（`test_import_order_not_fragile` 兜着），跨模块重构风险 > 收益。见 D15-13 |
| `runtime → api` 反向依赖 | `event_bus` 下沉到 `kagent/runtime/` |
| 70 个未使用 import / 23 个未使用变量 | ✅ **132 处已修**（F401）；剩 7 处是公开导出，已加 noqa |
| `docs/ARCH_MERMAID.md` 图数 15≠16 | ✅ 已核实：实为 15 张且文档自洽；「自称 16」是记录有误，已订正 |
| `frontend/scripts/contract_map_check.ts` 未挂 package.json | 挂上，或删 |

---

# §6 · 明确「不做」的清单

> 这些**不是遗漏，是决定**。写下来是为了防止下一轮又去「补」。

| 不做 | 理由 |
|---|---|
| **跨市场联动（A/H 溢价、期指基差、隔夜美股）** | 数据源实测全空（期指/美股/港股/国际指数均 `[]`）。接进去就是「永远说没事的空壳」 |
| **离线推送通道（钉钉/飞书/webhook）** | 用户 12-14 12:50 明确「暂不考虑推送通道，以 WebUI 醒目提示为主」。（但 README 的「主动推送」表述必须改，见 P1-2） |
| **接券商下单** | plan §0 硬边界 |
| **让 LLM 参与决策** | plan §0 硬边界；现有「LLM 只写 5 个字段 + 数字白名单」是资产，不动 |
| **扩大判断卡片数（J1–J5 → 更多）** | 样本量已经是瓶颈（26 条），扩卡只会稀释。先提高结案密度（P0-3） |
| **重新设计 UI** | 12-10 刚整层重写；12-11 的「5 个面板点不出来」是**入口缺失**而非设计问题 |
| **补充更多 `analysis/` 模块** | 先处理已有的 10 个零引用（P1-5） |

---

# §7 · 验收总表（D15-14 复核后重写）

> 2026-12-15 中午。上一版把 **P2-1 / P2-3 / P2-4 勾成 ✅「已交付」**，独立复核发现
> 三者都没有真正生效（生产 0 调用 / payload 全 null / 覆盖率恒 0）。本表按复核事实重写；
> 并补上原表**漏掉的 P2-2（未做）**。
>
> **R 口径**：`r_multiple` = 逐笔 R（离场收益 ÷ 止损幅度），**不再乘 weight**；
> `weighted_r` 是组合贡献（× weight）。上一版的「−0.0067R」是加权口径且被当成逐笔 R
> 与 0.41% 成本比较 —— 已作废。两者相差约 15 倍。

| # | 指标 | 现状（2026-12-15 复核） | 目标 | 验证命令 |
|---|---|---|---|---|
| 1 | 决策口径回测存在 | 🟡 已重跑（325 日数据集 → **256 个可评估交易日**）：**计划 519 / 成交 505 / 未成交 8**，毛胜率 **43.6%**，**逐笔 R 毛 +0.0248 / 净 −0.1024**，净胜率 **37.0%**，组合贡献净 **−0.0057R**，累计 −8.83%，最大回撤 10.30%。基准（171 天）：计划等权 −0.161%（超额 −0.157pct）· 涨停池等权 +1.471%（超额 −1.788pct）· 全 A 等权 −0.077%（超额 −0.241pct）。**仍缺**：样本外验证 | 见 P0-1b | `python -m scripts.run_backtest --plan-source judgement --cost-bps 15 --commission-bps 3 --stamp-bps 5 --benchmark --report var/backtest_judgement.json` |
| 2 | 入场模板生效 | 🟡 部分：真实流通市值 + 候选池四路扩容；probe（256 日）**候选 924,256 / 可评估 825,293（89.29%）/ 形态命中 32,877（中军 6,771 / 回踩 26,106）/ data_missing=0 / mv_unfiltered=0 / 未成交 0**。**仍缺**：`scripts/diag_entry_setups.py`（验收脚本不存在）、`_CANDIDATE_KEYS` AST 测试、P75 定标与 `ENTRY_SETUP_CALIBRATION.md`（阈值仍 30 亿手拍）；市值 = 当前股本 × QFQ close（非时点） | 见 P0-1b | `python -m scripts.run_backtest … --benchmark`（含 probe 打印） |
| 3 | 已结案判断数 | 🟡 56 条（eod 31 + legacy 25）里 **49 条 SUSPENDED / 真正有结论 7 条**；目标「≥30 且有结论」**未达**。验证状态持久化（`9d035a8`）+ 并发锁（D15-14）已修，需真跑数日 | ≥30 有结论 | 见 P0-3 |
| 4 | `cause` 静默为空 | 🟡 旧数据 **25/26 仍空**；新写入自动带 cause。**原验证命令读 `r.get('result')` 而字段叫 `outcome` → 恒 0（假通过）**；改读 `outcome` 为 25 | 0 | `python -c "import json;rows=[json.loads(l) for l in open('data/memory/verdict_log.jsonl',encoding='utf-8')];print(sum(1 for r in rows if r.get('outcome') in ('confirmed','falsified') and not (r.get('cause') or '').strip()))"` |
| 5 | 校准样本 n | 🟡 **n=5**（<30 未达）。展示层已修：`CalibrationStore(settings.calibration_store_path)` → 报 n=5（此前误报 n=0）；前端仍未渲染 `confidence_calibration` | ≥30 | `python -c "from kagent.live.judgements_parts.scoring import _calibrated_confidence as f;print(f(0.62))"` |
| 6 | README 数字可复现 | 🟡 顶部区块由 `docs_metrics` 生成 + 门禁第 4 步（D15-14 重生成）；只保证该区块；「已知限制」已刷新（56/49/7、阶段 handler 现状、P2-2 未做、回测无样本外） | 区块 100% | `python -m scripts.docs_metrics --check` |
| 7 | 契约漂移 | 🟡 生成层成立：20/20 模块 JSON + `types.gen.ts`（D15-14 修 `RuleHit` 同名冲突 → `IvRuleHit`）+ `types.ts` re-export `Contract` + gate 第 5 步 + `tsc --noEmit` 过。**页面尚未全量迁移到 `Contract.*`** | 生成层 0/20 | `scripts/test_gate.py` |
| 8 | 测试污染生产缓存 | 🟡 代码已交付（`b35d233`）+ 回归测试；**本轮复跑时后端在跑，门禁报「未验证」** —— 不能算通过 | 0 | 停后端后 `python scripts/test_gate.py` |
| 9 | `noop_jobs` | 🟡 **8 → 2**（`aaac575`）：6 个阶段 handler 已接；**D15-14 修了其中 4 个调错 API 的**（`svc.snapshot()`×3 / `watchlist.load()` / `holdings_store.load()`）→ 真实 payload 有数。剩 `sentinel_tick` / `plan_confirm_lock` 刻意 deferred；目标 0 未达 | 0 | `trigger_owners.check(noop_jobs=…)` |
| 10 | `entered_kagent=true` 占比 | 🟡 **0 → 39,612 / 197,253 = 20.1%**（D15-14：= 被证据汇总采纳的命中；回填 4 个交易日）；`/api/v2/iv/day` 返回 `kagent_usage {total, entered, ratio}`；`_setups_for` 真把证据传给 `evaluate_setup`。**仍缺**：`IV_CONFLICT`、回测侧证据（plan_source 禁 import live）、12-15 扫描 all `no_data` | >0% 且 UI 可见 | `python -m scripts.iv_evidence_value --limit-days 4` / `/api/v2/iv/day/2026-12-14` |
| 11 | 前端断言 | ✅ **0 → 26**（`5218e10`）：node:test 零依赖；**仅纯函数**（format 17 + desktop 9），组件级（BoardApp/MoreMenu/证据按钮）未测 | ≥10 | `npm test` |
| 12 | 悬空 `plan §X` 引用 | 🟡 521 引用 / 387 可查 / **137 lost**；`plan_v1.md` 已存档；`plan_refs --check` 默认 max-lost 400 放行 → 目标 0 **未达** | 0 | `python -m scripts.plan_refs --check --max-lost 0`（当前会失败） |
| 13 | **P2-2 事件推导** | ❌ **未做**：`reactor.py` / `test_reactor.py` / `replay_reactor.py` 都不存在；`poll_interval` 仍只按 phase；无 `triggered_by`。上一轮 `b10daac`「P2 全部完成」把 P2-2 改名成「区间证据」——错，已补本行 | ≥1 类预设外触发 + UI 可见 | 未开工 |
| 14 | P1-6 桌面版 | 🟡 源码已进 main；D15-14 重建 `dist/Kagent/Kagent.exe` 并记录 git sha/校验（见 `docs/DESKTOP.md`）；旧分支已删除 | 构建配方可复现 | `powershell -File scripts/build_win.ps1` |
| 15 | P4 卫生 | 🟡 82 处静默接 faults、ruff F401、plan 存档；D15-14：10 个零引用 `analysis/` 模块 + `rsi/` 整包 + postgres/redis stores + `cli.py` + `factor_by_percentile` 已删；`faults.record` 自递归已修；`event_bus` 已下沉到 `runtime/`。**137 lost 未清零**；api.py 拆分 / 循环依赖 2 项明确不做 | — | — |

> 结论：18 项计划里，**回测口径与测量已真正成立（P0-1 部分/P0-2 部分）**，
> **P1 可信度与 P3-2/P3-3 大体到位**；**P2 的「主动性」仍差三块**：
> P2-2 完全未做、P2-4 修复后**尚未在线上重跑验证**、`entered_kagent` 只进 live 不进回测。

# §8 · 复用已有成果（不要重造）

| 已有资产 | 用在哪 |
|---|---|
| `backtest._bars_upto()` / `_bars_for_resolution()`（`backtest.py:81,91`） | P0-1 的决策侧/兑现侧分离，**别再发明第三套** |
| `actionability.py`（涨停/一字/可成交） | P0-1 的 `unfilled_n` 口径 |
| `limit_rules.py`（分板涨跌幅 + `max_stop_pct`） | P0-2 阈值定标 |
| `data/history/`（5583 股 × 317 日） | P0-2 定标、P3-3 策略比较 |
| `faults.record` / `DATA_DEGRADED` | P2-4 触发率测量 |
| `scripts/test_gate.py` 的 MD5 污染检测 | P1-4 |
| `docs/ANALYSIS_WIRING_UNITS.md` 的「单位归一 + 证据不足不判定」范式 | P0-2 / P1-1 |
| `docs/TESTING.md` 的 5 层分级 | 所有新增测试的落位 |
