# 分钟复盘中间件（盘中过程层）

> 2026-12-16。补「9:42 浙江荣泰首封二板、09:48 新筑炸板、10:21 巨轮回封」
> 这类**按时间、按方向**的过程层。原来只有收盘后的「结果层」。

## 管道

```text
data/intraday/{date}.parquet（240 分钟 × 全市场，~125 万行）
  └─ minute_events.extract_stock_events（纯函数状态机）
        └─ 首封 / 炸板 / 回封 / 跌停 / 翘板 / 翻红 / 冲高回落
  └─ minute_review._theme_series（当日热概念 × 分钟）
        └─ 平均涨幅 / 上涨占比 / 当前封板数 / 新首封 / 炸板 / 回封 / 跌停
  └─ minute_review.build_day
        └─ var/minute_review/{date}/review.json
```

| 文件 | 作用 |
|---|---|
| `kagent/live/minute_events.py` | 单票分钟线 → profile + events（纯函数，不读盘、不联网） |
| `kagent/live/minute_review.py` | 批量抽事件、题材强度时序、质量核对、叙事、落盘 |
| `kagent/live/api_minute_review.py` | `/api/v2/minute-review` 路由 |
| `frontend/src/board/MinuteReview.tsx` | 复盘报告的「盘中时间线」段 |

**状态文件**：`var/minute_review/{date}/state.json`
（code / name / pre_close / limit_pct / limit_up_price / limit_down_price）。
`service._build_snapshot` 会把当日一份留死（`capture_snapshot_state`，每日只写一次，
约 1 MB）。这样次日回补昨天的分钟线时，不会拿今天的 `pre_close` 去当昨天的昨收
——12-15 的 5581 只有分钟线，state 5580 / matched 5580 / unmatched 1
（对不上就是不猜）。

## 事件口径（分钟末成交价）

| type | 含义 |
|---|---|
| `first_limit_up` | 第一次进入涨停态（首封）。带连板数 / 板名 |
| `limit_up_break` | 上一分钟还在涨停、这一分钟跌破涨停价（炸板） |
| `limit_up_reseal` | 炸板后再次进入涨停态（回封） |
| `first_limit_down` | 第一次跌停 |
| `limit_down_open` | 跌停后开板（翘板） |
| `limit_down_reseal` | 再封跌停 |
| `turn_red` | 曾在水下，第一次回到昨收上方（带此前最低 %） |
| `fade_from_high` | 盘中高点后回落 ≥3%（仅未摸涨停的票；摸过涨停用「炸板」表达） |

口径是**分钟最后成交价**，不是逐笔。因此一分钟内炸板又回封、最后一笔仍在
涨停价的那种开合**看不见**（12-15 实测差 6 家，见验收）。`limit_up_sealed_minutes`
也不是交易所封单口径。若要逐笔，应接 `mcp__local__transaction`，别把分钟当逐笔。

### 涨停价 / 昨收从哪来

- 快照 `as_of == date`：直接用快照的 `pre_close` / `limit_up_price`；
- 快照是下一交易日（如 12-16 的快照用于 12-15）：`pre_close` 是 12-15 收盘，
  **不是** 12-15 的前收 → 用 12-14 分钟线末价推前收 + `limit_pct` 推涨跌停价；
- 涨停池 `data/settings/pool/limit_up_{date}.json` 的 close / chg 做校正；
- 12-16 的 ST 名单 ≠ 12-15 的 ST 名单：若分钟价已经超过按 5% 算的涨停价，
  说明 5% 口径过时 → 退回板块标准涨跌幅（主板 10%）。12-15 实测修正 24 只
  （如 ST 信通：按 5% 会在 5.28 误判触板，实际是 10% 口径，5.32 只是普通上涨）。

## 题材强度时序

`review.json.themes[i].series` 是 240 个点的数组：

- `avg_chg` 成员等权平均涨幅 ；`up_ratio` 成员上涨占比
- `sealed` 当前封板家数（每股价格在涨停价上的家数）
- `new_limit_up` 该分钟新首封家数；`break` 炸板；`reseal` 回封
- `limit_down` 当前跌停；`new_limit_down` 该分钟新跌停

题材成员 = 当日 `hot_concepts` + 概念板块成分（优先 2000 档的完整表）。
`membership_source` / `coverage.theme_membership_source` 会注明来源。
> 500 档会漏票：12-15 「芯片」概念有 949 只成分，前 500 漏了 11:22 首封的快克智能。

题材排序用 `peak_sealed`（最高同时封板家数），次用 `close_avg_chg`。**不是**
`peak_avg_chg`：均涨受成员数 / 权重影响更大（12-15 汽车电子成员少，曾排到第二）。

## 叙事怎么选（规则，不调 LLM）

`narrative` 每项：`theme` / `sentence` / `event_ids` / `stats`。`events[i].id` 是
`EVT-YYYYMMDD-code-NN`，时间顺序。规则挑：

1. 每个题材 `first_limit_up` 按 `(板数 desc, 时间 asc)` 取前 5，再补最早 2 只；
2. 这些票的炸板 / 回封 / 翻红 / 回落；
3. 昨日有身位（prev_boards ≥ 2）的跌停、翻红；最多 3+2 条；
4. 每条选择留 `event_ids`，前端 `title` 可看到事件 ID。

`key_events` = 全部首封、炸板、回封、首跌停 + 有身位票的跌停开合 / 翻红 / 回落
（12-15：289 条 / 总事件 4428 条）；全量 `events` 也在 `review.json` 里，可按
`themes` / `type` / `key` 过滤。

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v2/minute-review?limit=20` | 已生成的日期列表 + latest |
| GET | `/api/v2/minute-review/latest` | 最新一份 review |
| GET | `/api/v2/minute-review/{date}` | 完整 review（`available=false` 时带 reason） |
| GET | `/api/v2/minute-review/{date}/events?key_only=true&limit=500` | 只取事件流 |
| POST | `/api/v2/minute-review/{date}/build?force=true` | 读 intraday+state 重建（约 10s） |

CLI：`python -m scripts.minute_review --date 2026-12-15 --force`
（加 `--backfill` 会先逐只回补分钟线，全市场几分钟）。

## 12-15 验收（真实数据）

数据：`data/intraday/2026-12-15.parquet` 1,339,440 行 / 5581 只 / 240 分钟；
`data/intraday` 覆盖回到 20/20（之前 19/20、缺 12-15）。
构建 `elapsed ≈ 11s`，`review.json`，`events 4428`，`key_events 289`。
state 5580 / matched 5580 / unmatched 1。

补记一个坑：全市场回补最初只有 5222 只——`ivchannel.datasource._market_of`
把 920xxx 北交所判成 `SH`（先判 `9` 再判 `92`），359 只北交所票整整缺了
（12-15/12-16 的 `data/intraday` 没有 `BJ.*`）。已改成先判 `92/8/4`，
补回 359 只后 5581 只全到齐；北交所票的事件/序列也随之补上。随后把 22 个
日文件里缺的北交所票也全部重补（现在每日 5573–5581 只，都含 BJ.*）。

| 样例事实 | 我们抽到 |
|---|---|
| 荣泰 09:43 晋级二板 | 浙江荣泰 09:42 首封（二板） |
| 华昌 9:43 走强；10:08 回封 | 华昌达 09:43 首封 → 10:01 炸板 → 10:07 回封 |
| 兆威 9:43 后走强 | 兆威机电 09:44 首封 |
| 9:46 新筑涨停；9:48 炸板回封 | 新筑股份 09:44 首封 → 09:47 炸 → 09:49 回封 |
| 9:46 巨轮涨停；10:21 回封 | 巨轮智能 09:45 首封 → 10:15 炸 → 10:20 回封 |
| 华新 10:48 五板 → 午后反复 → 14:40 回封 | 华新精科 10:47 首封（五板）→ 多次开合 → 14:39 回封 |
| 快克 11:23、中恒 11:20 二板 | 快克智能 11:22、中恒电气 11:19 首封（二板） |
| 贝岭 10:10、中旗 ~10:14、大港 10:28、电科 9:32 | 贝岭 10:09、中旗 10:13、大港 10:27、电科芯片 09:31 |

> 普遍比原文早 1 分钟：原文的「9:43」是分钟结束读数，我们的时间戳是分钟末 K。
> 原文「9:33 左右 5.94%」在分钟线里是 09:32 的 59.58（61.86 涨停价、前收 56.24）。

质量核对（`warnings` 项）：
- 涨停封住：快照 42 / 分钟线 42 ✅；跌停封住：42 / 42 ✅
- 炸板：快照 30 / 分钟线 24 → **差 6**（分钟末价看不到分钟内的开合）
- 触板：快照 72 / 分钟线首封 66 → 同样差 6
→ `quality="warn"` 是**诚实告警**，不是流程失败。

六个当天热题材的峰值（`peak_sealed` 时间 / 收盘封住 / 炸板 / 回封 / 均值涨幅峰值）：

| 题材 | 成员 | 最高封板 | 收盘封住 | 炸板 | 回封 | 均涨峰值 |
|---|---:|---:|---:|---:|---:|---:|
| 机器人概念 | 1245 | 18 @13:16 | 17 | 21 | 16 | +1.15% |
| 新能源车 | 1088 | 16 @13:16 | 15 | 19 | 14 | +1.19% |
| 人形机器人 | 513 | 10 @13:16 | 9 | 15 | 11 | +1.99% |
| 锂电池概念 | 617 | 10 @14:27 | 9 | 6 | 3 | +1.08% |
| 芯片 | 948 | 10 @14:27 | 9 | 9 | 5 | +0.98% |
| 汽车电子 | 414 | 8 @13:16 | 7 | 2 | 1 | +1.25% |

## 已知限制（别把它当结论）

- 只有分钟末价状态机：分钟内的开合不可见（差 6 家已入 warnings）；
- 题材是**概念板块并集**（成员多、互相重叠，「机器人概念」1245 只与「新能源车」
  1088 只大量重合），不是「资金今天只认这条线」的严格聚类；只做相对强度参考；
- 没有语义因果（例如「华为系加入杀跌」）：那需要人工标签 / 新闻，不能从价格硬说；
- 规则叙事不是 LLM 成稿；要 LLM 必须把 `event_ids` 作为引用输入，不许编造。
- 当前是 `POST` 重建 / 15:05 close_pipeline 触发回补（后台线程）后的自动建；
  没跑每天 8 个区间的盘中止损，也不产生任何交易指令。

## 自动路径实测（2026-12-16）

15:05 的 `close_pipeline` 起了 `minute-eod` 后台线程（此前 12-16 还没人补）；
15:06 起 `data/intraday/2026-12-16.parquet` 落盘，15:13:58 自动 `build_day` 成功：
`events 4496 / key_events 264`，六个题材为 芯片 / 机器人概念 / 新能源车 /
5G概念 / 人工智能 / 人形机器人。之后又修了涨停价的分位舍入（7.8499999→7.85；
7.85×0.9=7.065→7.07 而不是 7.06，12-16 因此曾漏 3 只跌停），重建后为
`events 4578 / key_events 276`、quality=ok、涨停 35/35、跌停 37/37 全对上。
这就是「每天收盘后自动有」的路径。
