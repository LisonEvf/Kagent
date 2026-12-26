# 数据源能力调查（2026-12-25）

只读调查，目标是先确认“有什么、缺什么、质量如何”，再决定补什么。
**没有用默认值、推算值或 schema 占位来补数据。**

- 调查脚本：[scripts/audit_data_capabilities.py](../scripts/audit_data_capabilities.py)
- 仓库：`data/warehouse/2026_12_parquet`
- live 探针：当前 `opentdxd` 方法级 RPC（`scripts/audit_data_capabilities.py --live`），样本 `SH600519`，只读
- 所有数字来自实际文件统计或实际接口响应；`_schema/*.parquet` 存在但无数据文件的表，全部算作不可用

复现：

```powershell
python scripts\audit_data_capabilities.py
python scripts\audit_data_capabilities.py --live --json
```

已落地的前向收益标签 / 基线评估见
[FORWARD_EVALUATION.md](FORWARD_EVALUATION.md)。

## 结论

当前**能支撑**：

1. 3 年日线：2023-12-21 至 2026-12-25，4,030,810 行，7,345 个 `instrument_id`；
2. 3 年 1 分钟线：968,002,080 行，7,426 个 `instrument_id`，但历史大部分标记 `PARTIAL`；
3. 历史除权除息/股本变动：188,519 行，`ex_date` 1990-03-01 至 2026-12-25；
4. 一份当期财务快照：5,587 只，每只 1 条，**不是历史时间序列**；
5. live 当前快照、分时、集合竞价、板块归属、板块成员、异动、部分资金流、当前报价字段；
6. live 可按单只股票拉历史成交明细和五档盘口，但当前主链没有使用，且没有全市场历史。

当前**不能支撑**（或不能无警示地支撑）：

- 历史五档盘口、逐笔主动买卖、历史资金流、历史竞价；
- 历史龙虎榜、题材/资讯/公告/研报（`web.*` 只有 schema，无数据）；
- 历史 PIT 财务因子（只有单期快照，且无报告期字段）；
- 用 `ref.instrument.instrument_kind` 分股票/ETF/指数/债券（全部 UNKNOWN）；
- 用 `md.quote_snapshot` 做历史因子（只有 2026-12-18 一天，且五档后四档、PE、行业均空）；
- 把 `md.trade_tick` 当作全市场逐笔（只有 1 只股票、1 天）。

因此，下一阶段最现实的补充方向是：**先用现有日线/分钟线和复权事件做收益标签、样本外验证和成本后收益评估；不使用没有历史的数据做“因子历史回测”。**

> 注：本文是 2026-12-25 的实测记录；当时 Python `opentdx 0.2.4` 客户端仍在仓库，现已删除。
> 当前数据层口径见 [`DATA_LAYER.md`](DATA_LAYER.md)。

## 一、live opentdx 实测

调用方式与返回：

| 能力 | 实测结果 | 当前是否用于 live 主链 | 限制 |
|---|---|---|---|
| `server_info` / 连通性 | 成功，延迟 55–123ms | 健康检查 | 只证明连通，不代表批量吞吐 |
| `stock_symbol_info` | 24 个字段：开高低收、昨收、量额、内外盘、成交笔数、换手、均价、`nav` 等 | 是，用于个股快照 | 不返回五档盘口 |
| `stock_quotes_fields` | 37 个字段：PE 动态/TTM/静态、总/流通股本、EPS、每股净资产、量比、换手、主力净额、市值等 | 不直接用于主链 | 是“当前值”，未看到历史序列；单位/语义需再核验 |
| 五档盘口 | `stock_quotes_fields(..., fields=PresetField.HANDICAP)` 可返回买卖 1–5 价和量 | 否 | 量的 2–5 档字段名发生别名碰撞（`limit_up_count` / `limit_down_count` / `up_count` / `down_count`）；解析前必须做字段位映射，不能直接按名称消费 |
| `stock_kline` | 5 条日 K 样本成功；`datetime/open/high/low/close/vol/amount/float_shares/turnover` | 是 | 支持复权参数，主链同时有 QFQ/不复权调用；记录口径必须带 `adjust` |
| `stock_tick_chart` | 240 个当前日分时点：`time/price/avg/vol/momentum` | 是，用于个股分时 | 单只股票按需；不是全市场长期历史 |
| `stock_tick_charts` | 多日分时返回结构正常（样本 `charts`） | 未在主链发现调用 | 不以“可拉”等于“已入库” |
| `stock_auction` | 35 个集合竞价点，返回 `time/price/matched/unmatched` | 是，用于竞价面板 | 本次样本 35 点中 16 点 `unmatched` 为负；在解释为“未匹配量”前必须查清语义，不能直接当排队深度 |
| `stock_capital_flow` | 13 个字段：今日主力/散户流入流出、5 日主买/主卖、5 日超大/大/中/小单净额、今日主力/散户净流入、5 日主力净流入 | 是，但归一化后只填了 `main_net` | 现有 normalizer 只找到“今日主力净流入”；超大/大/中/小单和 `main_net_ratio` 实测为 None，不能展示成完整资金流分解 |
| `stock_belong_board` | 样本返回 20 个板块 | 是 | 当前值；不是历史板块归属 |
| `stock_unusual` / `stock_market_monitor` | 返回异动/主力监控记录，含 `time/desc/value/unusual_type` 等 | 当前主链未直接使用这些调用 | 非历史完整库 |
| `stock_board_list` / `stock_board_members` | 可用；主链用 `CATEGORY.A` 和 `ETF` 拉全市场/ETF | 是 | 当前板块成员；历史成分不在现有仓库 |
| `stock_transaction` | 样本返回 `time/price/vol/trade_count/bs_flag`，可按日期和数量拉取 | 否 | 当前只有 per-stock 拉取；仓库只存了 1 只 1 天的样本 |
| 财务/公告/新闻/宏观 | 本次没有发现 live 通路提供完整历史财务、公告、新闻、宏观接口 | — | 当前报价里的 PE/EPS 等只是当前快照字段 |

### 一个重要的“存在但不等于可用”

- SDK 支持五档盘口；但 live 主链没有请求五档，仓库历史五档也只有 2026-12-18 一天，而且只有一档有效。
- SDK 支持逐笔成交；但仓库只有 4,283 笔/1 只股票/1 天的样本。
- 这些只能作为“以后可接”的候选，不能写成已有历史研究能力。

## 二、本地 warehouse 实际库存

路径：`data/warehouse/2026_12_parquet`

**57 个 schema 文件，但只有 16 个数据集有实际 Parquet 文件，41 个是 schema-only。**
`_schema` 里有定义不等于有数据。

### 有实际数据的表

| 数据集 | 文件数 | 行数 | instrument 数 | 日期范围（实际） | 备注 |
|---|---:|---:|---:|---|---|
| `md.bar` | 64 | 4,030,810 | 7,345 | 2023-12-21..2026-12-25 | `freq=1d`、`adjust_type=none`、`quality=OK`、`is_complete=true`；包含 ETF/指数等，不全是 A 股 |
| `md.intraday_minute` | 730 | 968,002,080 | 7,426 | 2023-12-21..2026-12-25 | 1 分钟；`volume_unit=LOT`、`volume_multiplier=100`；所有行 `time_inferred=true` |
| `md.intraday_minute_meta` | 730 | 4,033,342 | 7,426 | 2023-12-21..2026-12-25 | 分钟元数据，来源 `quotation.HistoryOrders` |
| `md.quote_snapshot` | 1 | 5,587 | 5,587 | 2026-12-18 | 仅一天；只有买一/卖一价量非空，买二至买五、卖二至卖五为空；`pe_*`、`float_shares`、`industry_code` 全空 |
| `md.quote_metric` | 1 | 44,696 | 5,587 | 2026-12-18 | 仅一天；8 个指标：`ACTIVITY/AMOUNT_2M/OPEN_AMOUNT/ENTRUST_RATIO/OPENING_RUSH/RISE_SPEED/SHORT_TURNOVER/VOL_RISE_SPEED` |
| `md.trade_tick` | 1 | 4,283 | 1 | 2026-12-21 | 仅 `CN.SH.600000`；`BUY=1909 / SELL=2317 / NEUTRAL=52 / AFTER_HOURS=5`；来源 `mac.SymbolTransaction` |
| `fund.company_finance` | 1 | 5,587 | 5,587 | `updated_date` 2026-10-13..2026-12-17 | 每只 1 条、47 列、关键财务字段非空；**无报告期/周期列，不能作为历史 PIT 财务序列** |
| `fund.corporate_action` | 37 | 188,519 | 5,583 | `ex_date` 1990-03-01..2026-12-25 | 15 类事件：股本变化 112,528、除权除息 59,146、转配股上市 7,499 等 |
| `ref.instrument` | 3 | 53,531 | 53,531 | — | `instrument_kind/kind_source/kind_confidence` 全部 `UNKNOWN/UNKNOWN/LOW` |
| `ref.market` | 1 | 3 | — | — | 三个市场 |
| `ref.trading_day` | 1 | 2,190 | — | 2023-12-21..2026-12-25 | 三个市场分别 730 天 |
| `ref.trading_session` | 1 | 4,350 | — | — | 交易日会话，主交易时段 9:30–11:30 / 13:00–15:00 |
| `ops.*` | 20 | — | — | — | 运行元数据/manifest/raw payload；不是研究数据 |

### 分钟的完整性

| quality | 交易日数 | 日期范围 | 行数 |
|---|---:|---|---:|
| `OK` | 60 | 2026-09-24..2026-12-25 | 105,104,400 |
| `PARTIAL` | 670 | 2023-12-21..2026-10-08 | 862,897,680 |

- `OK` 和 `PARTIAL` 的日期不重叠；
- `time_inferred=true` 对全部 968,002,080 行成立，即分钟时间是由模板/索引重建的，不应把它说成交易所原始时间戳；
- 分钟数据最早有 2023-12，但 **只有最近 60 个交易日是 OK 档**，做跨段统计必须显式按 quality 分层。

### 单位与复权

- `md.bar.volume` 是**股**：600519 在 2026-12-25 的 `md.bar.volume=2,068,055`，同日 live 日线 `vol=20,680`（手），换算一致；`amount` 为元。
- `md.intraday_minute.volume` 是**手**（`volume_unit=LOT`, `volume_multiplier=100`）；直接与日线 volume 同日相加会把单位混掉。
- `md.bar.adjust_type=none`，底层存不复权；DataService 文档称可计算 qfq/hfq，但**任何使用复权数据的结论必须写明 adjust 口径**。历史除权除息数据可以支持复权核验。
- `md.bar` 无空 `close`；有 142 行 `volume=0`（不能一律当停牌或零成交解释）。

### 只能算“当前快照”的表

- `md.quote_snapshot` / `md.quote_metric`：只有 2026-12-18 一天。只能做“那一天/当前截面”的描述，不能做历史因子。
- `md.trade_tick`：一只股票一天，不能做全市场主动买卖或资金流因子。
- `fund.company_finance`：只有最新快照；没有报告期，历史年份无法回填，不能用它做“过去三年的 ROE 因子”之类回测。

### schema-only（没有实际数据）

**41 个表只有 schema：**

- 行情类：`md.auction_tick`、`md.capital_flow`、`md.history_order_level`、`md.volume_profile`、`md.unusual_event`、`md.board_quote_snapshot`、`md.board_series_point`、`md.index_momentum_point`、`md.rank_item`、`md.chart_sample_*`、`md.series_meta`；
- 研究/事件类：`web.lhb_*`、`web.mrfp_*`、`web.topic_*`、`fund.f10_*`；
- 参考数据类：`ref.board`、`ref.board_member`、`ref.industry`、`ref.instrument_alias`、`ref.instrument_category`、`ref.source_protocol`；
- 运维类：`ops.file_asset`、`ops.ingest_conflict`、`ops.server_observation`。

这些表只是契约定义，**不能因为 `_schema` 或 `warehouse_views.sql` 有名字就当作可用数据**。例如新闻/龙虎榜/题材/公告目前没有表数据。

## 三、这些能力对应之前盲点的判定

| 盲点 | 当前证据 | 现状判定 |
|---|---|---|
| 缺未来收益标签 | `md.bar` 3 年 OHLC、复权事件 | **可以补**：1/3/5 日收益、最大回撤、成本后收益 |
| 缺样本外/聚类验证 | 3 年日线、分钟线 | **可以补**：walk-forward、按日聚类、block bootstrap |
| 缺财务/估值 | `company_finance` 仅 1 期；`quote_snapshot` PE 空；live 有当前 PE/EPS | 只能做**当期**截面，不能做历史 PIT 因子 |
| 缺公告/新闻/政策/行业景气 | `web.*` schema-only；无数据 | **暂时不补**，不要编 |
| 缺逐笔主动买卖/盘口 | live 可单只拉，仓库 tick 只 1 股 1 天，五档仅 1 天且 1 档非空 | **不做全市场历史，先不据此加因子** |
| 缺资金流历史 | warehouse `md.capital_flow` schema-only；live 只当日/5 日且归一化只填 `main_net` | 只能展示当前有限字段，不能回测历史“主力流入”因子 |
| 缺历史集合竞价 | `md.auction_tick` schema-only；live 只有当前单只 | 当前展示可以，历史回测不行 |
| 缺行业/板块历史成员 | `ref.board*` schema-only；live 只有当前成员 | 当前板块归属可以，历史成分回测不行 |
| 缺股票/ETF/指数分类 | `ref.instrument.instrument_kind=UNKNOWN`；`md.bar` 含 7,345 个品种 | 必须先用 live `CATEGORY.A` 得到 5,583 只 A 股 universe；不能拿整个 bar 当全 A |
| 缺估值/财务历史 | 同上 | 不做历史估值因子，不做“财报期”对齐回测 |

## 四、基于这些能力的下一步

第 1–4 项已落地为前向收益标签、四条基线、按日 block bootstrap / walk-forward
和分钟 strict 入口，见 [FORWARD_EVALUATION.md](FORWARD_EVALUATION.md)。

优先级最高且当前数据**真的支持**：

1. **建立收益标签**：使用不复权/复权一致的日线，定义未来 1/3/5 日收益、最大回撤，并记录交易日对齐规则；不要在同一个截面里混用复权与不复权。
2. **先做基线**：随机、等权、简单动量、固定规则；将当前判断卡的“状态正确”与“收益正确”分开统计。
3. **按交易日聚合评估**：避免同日多张相关卡被当作独立样本；同时检查新预测账本的样本量。
4. **分钟线只取 OK 档**：把 `md.intraday_minute` 的 `OK` / `PARTIAL` 显式作为研究分层；`time_inferred=true` 要进入质量说明，不伪装成原始成交时间。
5. **明确单位**：所有分钟分析先乘 100 换算成股，与 `md.bar` 对齐。

暂不做，除非补到数据：

- 历史新闻/公告情绪因子；
- 历史龙虎榜/游资因子；
- 全市场历史五档盘口/逐笔主动买卖因子；
- 历史资金流/竞价/行业成员因子；
- 任何“历史财务因子”。

当前 `fund.company_finance` 只适合做**当日基本面过滤/展示**，不适合被写成历史回测因子；任何涉及它的结论都必须带 `snapshot_at` / `updated_date` 与“非 PIT”的说明。
