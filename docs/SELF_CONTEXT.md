# 自持上下文（D15-20）

> D15-19 之后：**停止找 alpha**。项目回到「研究 / 复盘 / 纪律工具」。
> 「自持」= 用自己的能力、自己的历史，把**此刻的牌面**说清楚 —— 不预测、不买卖。

## 它是什么

`kagent/live/self_context.py` 把项目已有的四块能力 + 经验聚合成一张**状态卡**：

| 块 | 用什么（全部已有） | 回答 |
|---|---|---|
| `sentiment` | `snapshot.sentiment`（`analysis/sentiment_cycle` + `sentiment_wiring`）+ `breadth` + `structure` | 情绪在什么阶段？（冰点/预热/高潮/过热/退潮）+ 市场结构 |
| `probability` | `live.iv_evidence.evidence_for_codes` ← `scanner_core` 规则汇总 | 规则给的方向分是多少？**未校准** |
| `strength` | `service.stock(code)["intraday"]` 的 p/avg/v | 日内走强还是走弱？（现价 vs 均价、涨跌、区间位置） |
| `game` | `ivchannel.infer.infer`（多日规则迁移 + 位置 → 博弈点） | 多日结构在博弈什么价位？ |
| `experience` | `memory_mirror` / `verdict_ledger` / `judgement_flips` / `stock_memory` | 以前这么判对不对？有什么教训？ |

入口：`build_market_context(snap=None)`（情绪 + 经验）、
`build_stock_context(code, snap=None, stock=None, hday="", days=10)`（五块全）。
API：`GET /api/v2/context/brief` / `GET /api/v2/context/brief?code=300666`（只读）。

## 硬边界

1. **不预测、不给买卖**：这是状态聚合；每块带 `source`，可追溯。
2. **没数据就 `available=False`**：缺的进 `missing`，**不用 0 伪装**。
3. **未校准必须标出来**：`probability.p_bull = 0.5+0.5*tanh(rule_score)` 只是
   把规则方向分压到 0..1，**不是胜率**。H-004/H-005 已证这些规则的方向语义
   没被样本外验证过 → `calibrated: false`。
4. **经验不改阈值**：`experience` 只做上下文；`decided<30` 的统计只是轶事。

## 2026-12-15 的实测（300666，14:23）

```
sentiment  overheat（过热）/ score 75 / structure 撤退 / 涨停 41 / up_ratio 0.41
strength   强：p 243.4, avg 237.5, +4.52%, above_avg_ratio 0.936, range_pos 0.914
game       中位缩量整理 / neutral / 位置 mid·up；battle 有 pivot/stop
probability  no_data（当日区间扫描全 no_data → 见下）
experience   判断卡按 card 去重：confirmed 21 / falsified 5 / 55 张卡
```

## 这轮顺手修的两个真 bug

### 1) `ivchannel.scan._universe()` → 全天「标的清单为空」

`market_snapshot()` 的全量行键是 **`_rows`**（5578 条）；`_universe()` 只找
`stocks` / `items` → 空 → 每个区间 `no_data`「标的清单为空」→ 今天所有扫描 0 行。
已加 `_rows` 作为第三候选（`tests/test_scan_universe.py`，3 条）。
**这一条直接卡住「日内分时定强弱」「scanner_core 规则定概率」两条链。**

### 2) `memory_mirror.accuracy()` 把同一张卡算 N 次 + 只读最近 400 行

- 同一张卡盘中被 trail 记多次（D12-04 故意）→ 按行计数把 765 行算成
  **195 confirmed / 13 falsified**；按 `card_id` 取最新一条是 **21 / 5**（55 张卡）。
- 又因为 `_read_all()` 默认 `MAX_READ=400`，只读最近 400 行 → 只剩 ~25 张卡。
  已改 `accuracy()`：**按 card_id 去重（最新状态） + 读全量**。
  「历史镜」prompt（`mirror_prompt_text`）用的就是这个 accuracy —— 修前它给的
  准确率是虚高的。

## 已接入（D15-21）

### 1) LLM 分析事实表

- `self_context.to_fact_lines(ctx)`：把 `build_stock_context` 的输出压成 FactSheet 的
  几行中文（`【自持上下文（项目已有能力聚合 · 不是新信号 · 不构成买卖建议）】`）。
- `stock_analyst.StockAnalyst._build_facts` 末尾 append 到 `FactSheet.lines` ——
  每次个股 LLM 分析的 `facts.text` / `facts_text` 里都能看到。
- 自持上下文取数失败时 `try/except` 静默跳过，**不影响分析**。
- 数字白名单（`build_allowed_numbers(sheet.lines)`）自动覆盖这几行；模型可以引用
  这里的数字，但每行都写明「未校准」「不是买卖信号」。
- 实测 300666（15:00）：facts.text 共 98 行，含自持上下文段
  （情绪过热 75 / 结构撤退 / 分时强 +4.82% / 多日中位整理 / 经验 20 确认 5 证伪）。

### 2) 前端「分析」页

- `frontend/src/components/SelfContextPanel.tsx` + `api.selfContext(code)`
  + `AnalysisPane` 新增「自持上下文」section（在「多日推演」下面）。
- 复用 `iv-infer*` 样式；`npx tsc -b --noEmit` 通过。
- 浏览器实测 300666：面板显示 情绪 过热（75）/ 结构 撤退 / 规则概率（未校准）no_data /
  分时强弱 强 +4.81% / 多日博弈 中位整理 neutral / 经验 20 确认·5 证伪。
- `frontend/dist` 不入库；UI 走 5173 vite dev（src 热更新）。

## 还没做 / 已知缺口

- `probability` 的校准：H-004/H-005 没过；这里只标未校准，不再声称概率。
- **scanner 还差一步（2026-12-15 14:30 实测）**：`_universe` 修好后，手动跑 A2：
  `requested 5578 / ok 2718 / failed 185 / partial`（120s budget 截断）→ 计算层
  **`no_baseline`**（「分时已取到 2718 只，但计算层未产出任何标的」）。
  根因：**`data/intraday` 是空的**，同时点基线需要 20 个交易日历史分时
  （`history_days=20, min_valid=5`）；`var/iv_snapshot/` 有 12-09、12-11..14 的
  基线快照、**没有 12-15 的**（最近一份 source_hdays 到 12-11，stale 2 天）。
  → 下一步：回补 20 日历史分时（`ivchannel.backfill`，约 11 万次请求），
  或（退一步）允许用最近 ≤hday 的快照并标 stale。**这一条没修，别假装修了。**
