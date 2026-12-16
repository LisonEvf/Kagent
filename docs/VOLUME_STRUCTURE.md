# 5 分钟量能结构 v0（盘后复盘参考层）

> 2026-12-16 · `volstruct-v0-unfitted`
>
> **这是行为假设，不是真实资金意图。** 1 分钟线只有总成交量，没有主动买/卖方向；
> 本层不产生买卖指令，也不接入风控 / 预案。

## 它比较什么

对一只票的一个交易日：

1. 把 1 分钟线按**时间**对齐成 48 个 5 分钟桶（不按行号硬切）；
2. 价格用 `scanner_core.bars` 的**差分 VWAP**（不是分钟末价）；
3. 桶方向 = 本桶末差分 VWAP / 上一桶末差分 VWAP − 1；连续同向桶合成一条 **leg**；
4. 比较「上涨桶的每分钟量」与「下跌桶的每分钟量」；
5. 叠加**位置**（盘前 pos120/pos250、日内收盘位置）与**时点**
   （该股此前 20 个交易日**同一 5 分钟桶**的量能基线）。

### 口径要点

| 口径 | 做法 |
|---|---|
| 竞价桶 | 剔除 **09:30**（含集合竞价撮合量）和 **14:55**（含收盘集合竞价）两个桶的**成交量**；价格仍用于下一桶方向参考 |
| 量速比 | `上涨桶量/分钟 ÷ 下跌桶量/分钟`（只比速率，不比不同时长的总量） |
| 上行量占比 | `上涨桶总量 ÷ (上涨桶总量 + 下跌桶总量)`；平盘桶不计 |
| 同时点 z | `(实际量 − 同桶历史均值) ÷ 同桶历史标准差`；多桶合并用 `sqrt(Σσ²)`（DEC-16 同口径） |
| 量能倍数 | 实际量 ÷ 同桶历史均值 |
| 位置 | 截至分析日**前一交易日**的 pos120/pos250（与 scanner 盘前语境同源） |
| 效率 | `|段涨跌%| × 100 ÷ 同时点量能倍数`；基线缺失留空，不造数 |
| 数据不足 | n_valid < 5 → `z = null`；位置未知 / 一侧量为 0 → 「待定」 |

阈值 `1.25 / 0.80 / 收盘位置 0.50` 是 **v0 未校准启发式**，只用于把材料摊开看效果，
不是统计结论。

## API

`GET /api/v2/iv/vol-structure/{code}?day=YYYY-MM-DD&window=5`

- 只读本地已落盘的 1 分钟线（盘后）。`day` 缺省 = 最近一个有本地分钟数据的交易日。
- v0 只支持 `window=5`；其它值返回 400。
- 返回主字段：`available / quality / summary / legs / bars / baseline / position /
  hypothesis / caveats / disclaimer / rule_version`。
- `hypothesis` 仍带 `evidence`、`falsify`、`note`；**展示时不得只截 label**。
- 无数据时 `available=false` + `reason`，不猜。

## 前端入口

- **个股页** → 页签「量能结构」（在「5分」旁边）→ 直接看该股最新有本地数据的交易日；
  回看某天时跟随 `reviewDay`。
- **分时分析**（Ctrl+K）→ 输入代码 → 图下方「5 分钟量能结构」面板。

面板会同时显示免责声明、依据、证伪条件和「口径与限制」折叠区。

相关代码：

- `kagent/live/volume_structure.py` — 纯计算 + 本地基线/位置读取
- `kagent/live/api_iv_chart.py` — 路由（与分时分析同一个 router）
- `frontend/src/components/VolumeStructurePanel.tsx` — 面板
- `tests/test_volume_structure.py` — 口径 / 路由契约

## 已知限制 & 下一步验证

- **不是「真实资金意图」**：只有总成交量；没有主动买卖方向、逐笔大单、委托簿。
  更接近「意图」的增强需要 `bs_flag` 逐笔（本地 MCP `transaction` 有，但未落进 Kagent 全市场链路）
  或 openkph 的 `bsvolume / dadan_trend / weituo_detail`（当前环境不可用）。
- **段没有事前拐点**：本层用同向桶的事后描述，实时信号必须另行因果化。
- **基线只有 22 个交易日样本（同时点回看 20 日）**：先当描述层看，不当已验证 Alpha。
  现有区间量价规则的实测 ρ 只有 0.01–0.09，必须按日期切样本外、按日聚类，
  再看 `up_down_volume_ratio × position × close_pos` 是否比基线有增量。
- 当前阈值是 v0 占位；看到效果后应先**固定阈值再回测**，避免对着 22 天调参过拟合。

## 崩溃修复（2026-12-16）

**现象**：分时输入框敲部分代码（如 `6` / `sh`）时整页崩溃，DevTools 报
`Uncaught RangeError: Maximum call stack size exceeded`（`IvIntradayChart.tsx` 的
`Math.min(...prices, ...avgLine)`）。

**根因**：`IvChartPage` 的 `code` state 每敲一个键就发请求 → 后端 `_load_history`
在精确匹配为空时做 `endswith(_bare(code))`: `sh` 的 `_bare` 是 `''` →
`endswith('')` 匹配全市场 **1,339,440** 行 → 前端拿到百万级 bars →
参数展开栈溢出。

**修复**：

- 后端只接受 6 位数字代码（`_valid_code6`），后缀回退必须**唯一匹配一只票**；
  `/iv/chart/{code}` 对无效代码直接返回空 bars，进实时/历史取数前就拦住；
- 前端 `isStockCode` 在 `IvChartPage` / `VolumeStructurePanel` 里挡住输入中间态；
- `IvIntradayChart` 不再用 `Math.min/max(...array)`，改成循环/reduce；
- `vite.config.ts` 加 `server.host: true`，修 Windows 上 `localhost` 偶发落到
  IPv4 而 Vite 只监听 `::1` 的 `ERR_CONNECTION_REFUSED`。

回归：`tests/test_volume_structure.py` 覆盖（非法代码 → 0 行；chart 无效代码 → 空 bars
且不取数）；前端 `format.test.mjs` 覆盖 `isStockCode`；Playwright 实测
「分时分析」输入 `6` / `sh` 不再报错。
