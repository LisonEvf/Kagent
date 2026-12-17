# 聚焦观察（Focus Watch）

> 2026-12-17 新增。**只读派生，不是买入建议**；不改变剧本 / 7 闸 / 凯利 / 告警。
> 代码：`kagent/live/focus_watch.py`；bootstrap 字段 `focus`；前端在时段报告的「聚焦关注」块。

## 为什么

用户反馈：**「目前对封死涨停板的标的关注过多，应当聚焦观察名单中的加速上涨
或者对其题材线表现出引领作用的标的」**。

封死涨停 = 买不到、接力结果已定。它可以作为主线强度的**证据**，但不应再占据
「现在盯谁」的位置。所以：

- 观察池 / 关注档案 / 候选雷达**照旧记录**封死涨停（完整账本不变）；
- 新增「聚焦关注」层：**封死涨停直接不进聚焦**，只留两类**还在动**的标的。

## 观察名单（扫描范围）

| 来源 | 说明 |
|---|---|
| `bootstrap.watchlist.L2` | 观察池 L2 角色（龙头/先锋/中军/跟风/观察） |
| `snap.market_emotion_leaders` | 全市场涨停池最高连板的市场情绪龙头（W3） |
| `snap.active_amount_leaders`（`leaders` 兼容别名） | 成交额活跃股（**不是**龙头） |
| `theme_lines.lines[].roles`（龙头/先锋/中军） | 各题材线里被规则认定的引领角色 |

W3 重建的 12-17 快照实测：`n_scanned=43`，其中封死涨停 28 只。

## 两个信号

### ① 加速上涨 `accel`

| 条件 | 阈值 | 字段 |
|---|---|---|
| 当日涨幅 | ≥ 3.0% | `_rows[].chg` |
| 量比 | ≥ 1.3 | `_rows[].vol_ratio` |
| 现价 / 日内最高价 | ≥ 0.97 | `close / high` |
| 今日涨幅 − 近 5 日日均涨幅 | ≥ 1.5 个百分点 | `chg − chg_5d / 5` |
| 相对全 A 中位涨幅 | ≥ 1.5 个百分点 | `chg − breadth.median` |
| 相对所属线涨幅（有所属线时） | ≥ 1.5 个百分点 | `chg − max(该票所属线的 chg)` |

即：**涨得猛、在放量、贴近日内高点（没被回落打下来）、且比前几天更猛**。
`chg_5d` 缺失 → 不判 accel（不是 0，facts 里是 `null`）；缺市场 median → 不判 accel；
只在全量 `_rows` 上补算 median，不拿局部观察名单冒充全市场。

### ② 题材线引领 `lead`

- 该股在其所属题材线的 `roles` 中，是 **龙头 / 先锋 / 中军**（`role in LEAD_ROLES`）；
- **所属线够强**：线涨幅 ≥ 3.0%，或 `heat_trend == "up"`（热度上行）；
- **低凝聚线不算**：`low_confidence=True` 或 `cohesion < MIN_COHESION(.45)` 的线只可低置信观察；
- 跟风 / 普通成员不算引领。

理由会写明哪条线、什么角色、线涨幅/热度。例如：
「引领：机器人概念 · 东山精密·科翔股份 ·子群4 · 线内中军（所属线 +7.57%）」。

### 排除

- `is_limit_up == True` → **不进聚焦**，`summary.n_sealed_excluded` 计数。
- 同时命中两个信号 → `signals = ["accel","lead"]`，优先级最高（score 更高）。

## 输出

`bootstrap.focus`：

```jsonc
{
  "as_of": "2026-12-17",
  "items": [
    {
      "code": "300903", "name": "科翔股份", "chg": 11.38, "close": 24.2,
      "signals": ["accel", "lead"],
      "signal_labels": ["加速上涨", "题材线引领"],
      "why": ["加速：今日 +11.38% · 量比 1.85 · 距日内高点 0.9% · 5日日均 +3.06%（今日高 +8.3 个点）",
               "引领：机器人概念 · ... · 线内中军（所属线 +7.87%）"],
      "score": 101.0,
      "lines": [{"line_id": "CV-08", "line_name": "...", "role": "中军", "line_chg": 7.87}],
      "facts": {"chg": 11.38, "vol_ratio": 1.85, "high_prox": 0.991, "chg_5d": 15.3, "amount_yi": 19.5, ...}
    }
  ],
  "summary": {"n": 4, "n_accel": 3, "n_lead": 1, "n_both": 0,
               "n_scanned": 43, "n_sealed_excluded": 28,
               "n_accel_missing_chg5": 0, "market_median": 0.0},
  "note": "聚焦观察：剔除封死涨停（买不到）后，只看加速上涨或题材线引领的标的。..."
}
```

- 排序：`score = 50×accel + 40×lead + min(chg, 20)`，取前 `FOCUS_MAX=12` 只。
- 全部数值都是**当时快照**里读出来的（`facts` 可复核），不调 LLM。

## 与关注档案

- `watch_archive.build_watch_items(payload, bootstrap)` 会把 `bootstrap.focus.items`
  里命中的 code 标到条目上：`focus: true`、`focus_signals`、`focus_why`、`focus_score`；
  `state` 签名里也含 `focus/watch` → 同一只票「进了/出了聚焦」会留 change 事件。
- 档案 `slots[*].summary.n_focus` 给出该时段聚焦只数。
- 前端：
  - 时段报告（实时）新增「聚焦关注」块（在「现在盯这些标的」之前）：只数、剔除了
    多少封死涨停、逐只信号标签 + 理由；
  - 关注档案：条目带「聚焦 · 加速/引领」标签，**聚焦条目排前**，并有「只看聚焦」开关；
  - 时间轴回看的冻结名单同样按聚焦在前排序并展示标签。
- 注意：`focus` 的扫描范围（含题材线 roles）大于档案的 watch 条目集合，所以
  `bootstrap.focus.n` 可能大于档案该时段里的 `n_focus`（只统计落在关注条目里的）。

## 边界

- 这是**观察优先级**，不是买入信号：买不买仍由剧本/风控闸门/凯利决定；
- 阈值是透明常量（见 `focus_watch.py` 顶部），未做回测参数寻优；
- `chg_5d` 缺失时 `facts.chg_5d=null` 且不判 accel；相对市场/线的超额缺基准也不判 accel。
  `_rows` 缺失时只退回 active/情绪龙头列表（字段少，`vol_ratio` 缺失 → 加速不成立）。
- 封死涨停仍完整留在观察池 / 关注档案里 —— 「不聚焦」不等于「不记录」。

## 测试

`tests/test_focus_watch.py`（19 例）+ `tests/test_strength_roles_v1.py` 的 focus 用例：封死涨停排除、加速条件逐项失败、边界值、
题材线角色（龙头/先锋/中军 vs 跟风）、弱线不算、热度上行算、双信号排序、
观察名单范围、上限、空快照、watch_archive 的 focus 标记与默认值；W3 新增缺失 `chg_5d`、
相对市场/所属线超额、低凝聚线过滤。
