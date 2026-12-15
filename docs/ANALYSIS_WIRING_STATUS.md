# `kagent/analysis/` 接线状态（D15-14 重写）

> 上一版（12-14）留下 **9 个「待决定」** + 1 个「决定不接」。按
> `REMEDIATION_PLAN` P1-5 的约定：**每个零引用模块必须二选一 —— 接线 或 删除，
> 不允许「待决定」**。本轮（12-15）执行了决定：保留 2 个已接线的，**删除 10 个**。

## 已接线（2 个，保留）

| 模块 | 接入点 | 产出 |
|---|---|---|
| `sector_rotation.py` | `service.py:_build_rotation` → `rotation.tracking` | 今日 vs 昨日板块排名变化 |
| `sentiment_cycle.py` | `sentiment_wiring.build_sentiment` → `snapshot.sentiment` | 五阶段情绪周期 |

两者的单位归一与「证据不足不判定」见 `ANALYSIS_WIRING_UNITS.md`。

## 已删除（10 个，D15-14）

按「要么接线、要么删除」：这 10 个模块在生产代码里 **0 引用**（只有各自的
单元测试），接线成本高于收益，且部分与现有实现重叠 → **删除模块与对应测试**。
`git` 历史可找回（删除前在 `7382d6c`）。

| 模块 | 不接的真实原因 | 处置 |
|---|---|---|
| `cross_market.py` | 数据源实测不可用：期指/港股/美股全部返回空，三个输入恒 `None` → 永远「risk_level=normal」的空壳 | 删除（结论留档，见 `ANALYSIS_WIRING_UNITS.md`） |
| `coupling.py` | 依赖板块间相关系数，成本高；`theme_lines` 已做板块内共动聚类 | 删除 |
| `similar_days.py` | 需要长历史回放；`history_dataset` 已用于回测，不在盘中使用 | 删除 |
| `large_order.py` | 主链路拿不到逐笔委托（`OPENTDX_CAPABILITY.md`），无输入源 | 删除 |
| `order_book.py` | 实现恒 `return None`（Level2 未接入） | 删除（纯桩） |
| `auction_trend.py` | `auction_panel()` 已有竞价数据，口径重复 | 删除 |
| `echelon.py` | 与 `live/roles.py::assign_roles`（66dfb76 起真实存在）功能重叠 | 删除 |
| `premium_grouped.py` | `pool_store.premium()` 已产出溢价；分组是展示层问题 | 删除 |
| `position_sizing.py` | 与 `strategy/kelly` 严重重叠且口径不同；不能两套仓位算法并行 | 删除（并入凯利的口径待定，见 DECISIONS） |
| `trailing_stop.py` | `monitor.py` 已有止损逻辑（含分板阈值），两套止损会打架 | 删除 |

## 对上一版文档的两处更正

上一轮 review 说本文件引用了两个“不存在的对象”。**核查后：两个都真实存在** ——

- `breadth.main_net_yi`：`service.py` 构造的 `breadth` 里确有该键（12-14 `200bc47` 起）；
- `kagent/live/roles.py`：12-14 `66dfb76` 起就在（`assign_roles`）。

所以「`echelon` 与 `roles.py` 重叠」「`large_order` 与 `breadth.main_net_yi` 重叠」
这两条理由**成立**。上一轮 review 的判断是误报（可能是 glob 没递归）；此处如实订正。

## 关键判断（保留）

`position_sizing` 与 `echelon` 如果贸然接入，会造成**两套仓位算法 / 两套梯队定义并行** ——
这正是 `DECISIONS.md` D13-01 记录过的「三套并行的龙头定义」那类问题。接入顺序必须是
**先合并口径，再接功能**，而不是反过来；本轮的选择是删除重复实现。

## 如何自查

```powershell
python -c "import pathlib; print(sorted(p.name for p in pathlib.Path('kagent/analysis').glob('*.py')))"
# ['__init__.py', 'sector_rotation.py', 'sentiment_cycle.py']
```
