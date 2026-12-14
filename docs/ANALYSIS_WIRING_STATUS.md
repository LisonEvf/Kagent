# `kagent/analysis/` 接线状态（D14-05）

> 2026-12-14 核查。历史上这 12 个模块**全部零引用**，写得完整但从未接进生产。
> 本文记录每一项的**当前状态与决定**，避免后人误以为「已经有人接了」。

## 已接线（2 个）

| 模块 | 接入点 | 产出 |
|---|---|---|
| `sector_rotation.py` | `service.py:_build_rotation` → `rotation.tracking` | 今日 vs 昨日板块排名变化 |
| `sentiment_cycle.py` | `sentiment_wiring.build_sentiment` → `snapshot.sentiment` | 五阶段情绪周期 |

两者的单位归一与「证据不足不判定」见 `ANALYSIS_WIRING_UNITS.md`。

## 决定**不接**（1 个）

| 模块 | 原因 |
|---|---|
| `cross_market.py` | **数据源实测不可用**：期指 / 港股 / 美股全部返回空，只有 A股可用。若接入，三个输入恒 `None` → 永远 `risk_level="normal"`，等于一个**永远说「没事」的空壳**，比不接更糟。详见 `ANALYSIS_WIRING_UNITS.md` 的对照实验。 |

## 未接线，原因分类（9 个）

| 模块 | 不接的原因 | 重新评估的前提 |
|---|---|---|
| `echelon.py`（梯队） | 与现有 `roles.py` / `_boards_for_limit_ups` **功能重叠**；后者已在生产使用 | 若需要「首封→连板→封单」更细的梯队，应先合并口径而非并行 |
| `auction_trend.py`（竞价趋势） | `auction_panel()` 已有竞价数据；需先确认是否重复 | 对比两者口径，任选其一 |
| `coupling.py`（耦合） | 依赖板块间相关系数，计算成本高，且 `theme_lines` 已做共动聚类 | 明确「耦合」要回答什么问题后再接 |
| `similar_days.py`（相似日） | 需要长历史回放，`history_dataset` 已提供但未在盘中使用 | 先做离线回测验证有效性 |
| `large_order.py`（大单） | 与 `breadth.main_net_yi` / 板块 `main_net` 重叠 | 确认单票大单是否违反「板块级聚合」原则（plan §1.2-2） |
| `order_book.py`（盘口） | `OPENTDX_CAPABILITY.md` 已确认**拿不到逐笔委托**；五档可得但未验证稳定性 | 先验证五档在盘中的连续性 |
| `premium_grouped.py`（溢价分组） | `pool_store.premium()` 已产出溢价；分组是展示层问题 | 更适合放前端而非后端计算 |
| `position_sizing.py`（仓位） | **与 `strategy/kelly` 严重重叠且口径不同** | 并入现有凯利，不要两套仓位算法 |
| `trailing_stop.py`（移动止损） | `monitor.py` 已有止损逻辑（含分板阈值） | 对比后择一 |

## 关键判断

**这 9 个不是「待办」，而是「待决定」。** 其中 `position_sizing` 与 `echelon`
如果贸然接入，会造成**两套仓位算法 / 两套梯队定义并行**——这正是
`DECISIONS.md` D13-01 记录过的「三套并行的龙头定义」那类问题的翻版。

接入顺序应该是：**先合并口径，再接功能**，而不是反过来。

## 如何自查

```powershell
# 列出 kagent/analysis 下每个模块在 analysis 之外被引用的次数
foreach ($m in (Get-ChildItem kagent\analysis -Filter "*.py" | Where-Object { $_.Name -ne "__init__.py" })) {
    $base = $m.BaseName
    $hits = Select-String -Path kagent\*.py,kagent\**\*.py -Pattern "\b$base\b" |
            Where-Object { $_.Path -notmatch "\\analysis\\" }
    if ($hits) { "$base ✅" } else { "$base ❌ 零引用" }
}
```