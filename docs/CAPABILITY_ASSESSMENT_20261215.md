# 能力实测评估（第三方视角，2026-12-15 盘后）

> 做法：`stop.ps1` → `start.ps1 -NoBrowser` 重启服务；用 MCP 工具（`stock_*` 与
> `mcp__local__*`）、HTTP API、浏览器走查；最后与 README / STOP_RESCOPE /
> SELF_CONTEXT / STRATEGY_LIBRARY 等设计文档对照。
> 结论先行：**这是一个跑得通的「复盘 + 纪律 + 风控」流水线，不是 alpha 工具。**

## 0. 重启与服务状态

| 项 | 实测 |
|---|---|
| 重启路径 | `stop.ps1` 停 8000/5173 → `start.ps1 -NoBrowser` |
| 首次失败 | `opentdx` 导入报 `ModuleNotFoundError: opentdx_protocol` —— 它的 editable finder 是旧包清单（只映射 `opentdx`）。`pip install -e ../opentdx --no-deps` 重装后 OK |
| 最终进程 | 后端 8000 PID 10888 · 前端 5173 PID 22420（`start.ps1` 报就绪） |
| `/api/v2/pulse` | `current_phase=CLOSE_JOURNAL` seq=1 · `faults.total=0` · coverage「无应当告警的事件（安静）」 |
| 行情快照 | 全 A **5585 行** · asOf 2026-12-15 16:34:50 · quality **ok** |

## 1. 第三方视角：实际能调到什么

### 1.1 决策链 MCP（`stock_*`，项目的决策接口）

| 工具 | 实测输出 | 判断 |
|---|---|---|
| `stock_status` | 盘后复盘（15:00–次日 09:00）；假设卡「尚未生成」；全 A 5585 行 ok | ✅ 阶段状态机正常工作 |
| `stock_review` | 结构 **reversal** · 置信度 **85%** · 可证伪陈述 + 3 条证伪条件；证据：涨停 42 / 跌停 42 / 炸板 30（41.7%）/ 上涨 2146 / 下跌 3261 / 大小盘差 0.89 / 成交 1.36 万亿 | ✅ 有数、可反查 |
| `stock_plan` | 三档预案（超预期 REDUCE / 符合 WAIT / 低于 WAIT）；**观察池 L1/L2/L3 全空** → 明示「任何开新仓都会被 R1/R2 拦」 | ✅ 产出 + 自曝缺口 |
| `stock_risk` | 假设买入 300666 20% → **拦截 ❌**：R1 预案观察池为空、R2 L2 主线核心为空；R3/R5/R6/R8/R10 通过 | ✅ 否决权真的生效 |
| `stock_verify` (auction) | **pending**，0 命中 / 0 未命中 / 3 未定（数据缺失） | ✅ 无数据不硬判 |
| `stock_quote` | 300666 244.11（+4.82%）· 量比 0.90 · 换手 5.48% · 28.9 亿 | ✅ |
| `stock_kline` | 10 根日 K（2026-12-02 → 12-15），含开收高低 | ✅ |
| `stock_tick` | 240 点抽样 150 点（09:30–14:59） | ✅ |
| `stock_evidence` | 故意给 3 条：1 条 ref 不存在（`up`）、1 条值不符（999 vs 42）→ **不通过**，并列出可用字段 | ✅ 审计能抓错 |
| `stock_journal` | 本日无交易 → `plan_miss` 不成立；`auto_applied=false` | ✅ |
| `stock_badge` | 假设卡 H-20261215 → **pending**；auction=pending(0/0/3) | ✅ 徽章只来自验证记录 |
| `stock_unusual` | 返回全天异动（数百条，输出很大；无 count 参数） | ✅ 可用，但输出量需注意 |

### 1.2 行情 MCP（`mcp__local__*`，与 opentdx 同源）

- ✅ 可用：`server_info`（today=2026-12-15，server_time 16:36:27）、`quote`、
  `kline`、`capital_flow`（主力净流入 1.12 亿 / 5 日 4.5 亿）、`symbol_info`、
  `auction`（60 笔竞价，09:15–09:24:57）、`transaction`（盘后固定价格交易
  15:18–15:27，244.11）、`market_monitor`、`board_members`、`unusual`。
- ⚠️ **`hist_concept_*` 是旧数据**：`hist_concept_status.snapshot_ready=false`、
  `kline_cached=0`；`hist_concept_classes` / `query` 返回 **as_of=2026-09-14**
  （约 3 个月前；n_classes 9）。→ **「自挖概念/共动类」今天不能用**。

### 1.3 自持上下文 / LLM 接入

- `GET /api/v2/context/brief?code=300666`：`sentiment` 过热 75 · 结构撤退；
  `strength` 强 +4.82%；`game` 中位整理 neutral；`experience` 25 已决 /
  hit_rate 0.6538；**`missing:["probability"]`**（当日无区间证据）。
- `stock_analysis.jsonl` 302 条、今日 23 条；其中 **7 条**（15:09 之后）
  `facts_text` 末尾含【自持上下文】段 —— 16:36:31 的 300475 LLM 分析（104 行
  事实表）确实带上了自持上下文。**接入在生产链路里生效了。**

## 2. 与设计文档对照

| 设计文档怎么说 | 实测 | 差在哪 |
|---|---|---|
| README：时间驱动 8 阶段，到点自己干活 | pulse 处于 CLOSE_JOURNAL，盘后复盘/预案已产出；`faults=0` | 阶段 handler 只做事实采集（README 已注明） |
| 「可证伪假设 → 次日三段验证 → 徽章」 | review 有 3 条证伪条件；verify=auction pending；badge pending | 今天尚未过次日，pending 合理 |
| 「风控有否决权」 | `stock_risk` R1/R2 拦截 | ✅ 一致 |
| 自持四维（D15-20/21）：情绪/规则概率/分时强弱/多日博弈+经验 | 情绪 ✅、分时强弱 ✅、多日博弈 ✅、经验 ✅、**规则概率 ❌ no_data** | 区间扫描覆盖 0/20；`data/intraday` 空 → 无同时点基线 |
| README「已知限制」自承：回测净期望为负、有结论样本少、置信度不是概率 | 回测 505 笔净 R −0.1024；判断卡去重 55 张（20 确认 / 5 证伪 / 30 SUSPENDED）；校准 n=5 | ✅ 文档诚实，实测印证 |
| STOP_RESCOPE：停火，定位研究/复盘/纪律工具 | 9 条假设 8 条负、1 待验证；K=14 全灭 | ✅ 一致 |

### 这轮实测发现的 3 个缺口

1. **`opentdx_protocol` 导入失败** → `start.ps1` 依赖检查失败、服务起不来。
   已修：重装 opentdx editable（finder 旧清单）。**环境问题，非代码**。
2. **回补假完成**：`BackfillWorker._symbols()` 只从 `data/intraday`（空）或
   `dim_symbol.parquet`（不存在）取标的清单 → 返回 [] → 20 个 hday 全被标
   `done_hdays` 但 `done_symbols=0`、`total_symbols=0`。**已修（D15-22）**：
   回退读 `data/cache/live/market_snapshot.json` 的 `_rows`（5581 个 code），
   并在 symbols 为空时拒绝标 done。修后重启 → 回补真在跑（`backfilling`，
   5581 只，约 6–8 只/秒 → 20 天估计 3–5 小时）。
3. **HIST 自挖概念引擎数据停在 2026-09-14**（`snapshot_ready=false`）——
   **未修**；今天不能拿它当「市场自己认的板块」。

## 3. 它到底能辅助交易到什么程度

### 能（这次实测跑通的）

- **盘后复盘**：自动判结构（今天 reversal / 85%）、给可证伪陈述、3 条证伪条件
  —— 可以直接当「明天开盘前的检查表」。
- **次日三段验证 + 徽章**：auction/open30/intraday；无数据 pending，不硬判。
- **风控否决 + 仓位**：`stock_risk` 真的会拦（观察池空 → R1/R2）；仓位上限 60%。
- **数据/事实层**：行情、日 K、分时、资金流、竞价、逐笔、异动都拿得到，而且
  证据审计能揪出「字段写错 / 数字不符」。
- **自持上下文**：情绪 / 分时强弱 / 多日博弈 / 经验 → 进入 LLM 事实表与分析页。
- **纪律**：`stock_journal` 的 `auto_applied=false`、徽章只来自验证记录 —— 不吹牛。

### 不能（有数字支撑）

- **不能选股/择时赚钱**：决策口径回测 505 笔，毛 R +0.0248、**净 R −0.1024**
  （日聚类 CI [−0.1791, −0.0225]）；9 条假设 8 条负期望；K=14 全灭 →
  没有可复现的 edge。
- **不能当概率**：置信度是公式分（校准 n=5 < 30）；自持 `p_bull` 未校准；
  今天「情绪过热 75」与「结构撤退」并存 —— 两个指标口径不同，别当预测读。
- **现在没有「规则概率」**：区间扫描覆盖 0/20、今日 `no_data`；等回补 + 基线
  出来之前，scanner_core 规则链是断的。
- **没有自动下单、没有离线推送**：只有页面/工具内告警。
- **样本太小**：判断卡 55 张、25 已决（20/5，0.8）—— 是今天的小样本，不是胜率。

### 一句话

> **它能帮你「看清楚、记下来、拦住手」；不能帮你「选出会涨的票」。**
> 当复盘/纪律/风控工具用：**能用、且今天端到端跑通了**。
> 当信号源/选股器用：**没有证据，按自己的回测还是负期望**。
