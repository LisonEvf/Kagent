# 方法状态登记表（W0）

> 末次更新：2026-12-17 · D15-44（W0–W4）
> 规则：`证据等级=未验证` 的方法可以展示作研究，**不得自动进 actions/allocations/paper（paper）**。
> 全部开关的权威实现：`kagent/strategy/method_switches.py`。

| 方法 / 来源 | 当前版本 | 口径 | 证据等级 | 自动进新仓/模拟？ |
|---|---|---|---|---|
| live / backtest 市场状态 | `regime-v2.0` | 四因子：persistence / concentration / streak_max / dominance；W2 统一后 `classify_regime` 共用一个入口 | **未过预注册 OOS**；仅做过口径一致性与合成/历史单测 | 否（默认 `KAGENT_REGIME_TRUSTED=0`） |
| `streak_max` | W2·1基 | 涨停池日 K 的全量扫描，**首板=1、二板=2**；无涨停=0；全取数失败=`None`；取60根（原15根会截断18连板）；涨停判定与 history 共用 `data.limit_rules.is_limit_up` | `--all` 256个可用历史日逐日一致（含 2026-01-20~23 的15~18连板） | 否 |
| `dominance` | W2·候选池 | top3 成交额 ÷（**涨停池 ∪ 当日涨幅前50**），双方共用 `regime_measure.dominance_from_rows`；不再除以全 A | `--all` 256/256一致；12-17快照 0.0065→0.1999，因子仍 −1（0.1999略低于0.20） | 否 |
| `persist_ratio` / `concept_persistence` | W2·官方指数 | 时间正序；只回看 as_of 前 5 个交易日；先取今日涨幅前40，前20%记强；统一round2/并列code/短历史门槛 | **已同源闭环**：`board_kline.json` 官方概念指数（269个）与 live `stock_kline` 同一收盘口径；`--all` 256/256一致；另直接核对325/325历史日一致 | 否 |
| `concentration`（涨停概念集中度） | 旧版，未改 | 涨停股落在同一概念并集的比例；本次不改 | **未验证** | 否 |
| `entry_setups` / `Setup.score` | H-007 已拒绝 | 入场模板 + score 排序；旧日志为 DEV 90 天/280 笔，mean IC −0.2322，t −3.08 | **rejected**，仅研究展示 | 否（默认 `KAGENT_SETUP_ALLOC_ENABLED=0`） |
| `iv_evidence` 叠分 | W1 关闭 | 区间规则命中汇总；原方向表存在符号覆盖冲突 | 未过样本外验证；`KAGENT_IV_SCORE_ENABLED=0` 时连读都不读、也不给 score 加分 | 否 |
| LLM 单票分析 | 研究观点 | LLM 的 structure/sentiment/plan 文本，单独账本，不参与规则分/仓位 | 另行评估（W6） | 否 |
| 强势角色 / 题材线 / focus | W3 `strength-roles-v1.2`（D15-45/46） | 市场情绪龙头=全市场涨停池**实际连板≥2**的最高板（可并列）；线内龙头**最多一只**（最高板中首封最早，线内涨停≥3才算有带动）；首板线只留先锋/跟风；中军按成交额≥2亿；focus 只读排序 | 定义/契约单测，无独立 OOS | 否 |
| `market_read`（四维市场读数） | W4 `market-read-v1` | 宽度 / 情绪阶段 / 量能 / 主线+风格并列事实；无综合总分、`is_decision=false`，空数据=unknown | 仅规则描述；不是预测 | 否（唯一动作入口仍是 playbook） |
| 情绪周期 `sentiment_cycle` | W4 | 三态 conditions；缺 seal=unavailable；无命中=unknown；`stage_level` 是标签序码不是概率 | 规则分类，未校准；不进仓位 | 否 |
| 持仓止损/风险提醒 | 保留 | 由 holdings 与规则评估直接产生，不依赖上述新仓模型 | 规则提醒不等于收益承诺 | 仅提示；本轮未改 |
| 自动因子权重 / LLM 自学习 | 冻结 | `review_weights` 当前 samples=9 < min=20，`can_apply=False`；主题映射仍有问题 | 不可用 | 否 |

## 本次安全边界

- `KAGENT_ALLOC_AUTOMATION=0` 与 `KAGENT_REGIME_TRUSTED=0` 是总闸：任一关闭时，`attach_strategy`
  出的 `playbook.action=NO_TRADE`、`can_open_new=false`、`max_total=0`、`allocations=[]`，
  并且 `summary.executable=0`；原始动作留在 `method_guard.suppressed` 供审计。
- **不删 plans / 观察 / 档案 / 历史 / 持仓风险**。计划仍可读，但 `playbook_action=NO_TRADE`，
  模拟买入不会执行；`alternatives.watch_only=true`。
- 独立开关：
  - `KAGENT_SETUP_ALLOC_ENABLED=0`：模板 setup 不进 plans/allocations；
  - `KAGENT_IV_SCORE_ENABLED=0`：区间证据不叠进 setup score；
  - `KAGENT_STRENGTH_SHADOW=1`：只读影子开关（本轮不触发现有动作）。
- 恢复自动分配必须**显式**打开 `KAGENT_ALLOC_AUTOMATION=1` 与 `KAGENT_REGIME_TRUSTED=1`；
  W2 通过本身不等于可自动开仓，W8 的预注册 OOS 或逐笔人工确认仍是门槛。

## 已知边界（所以仍保持安全闸门）

1. **官方数据是本地数据、不是代码**：`data/history/board_kline.json` 被 gitignore；新机器/重建历史
   数据集后要先运行 `python -X utf8 -m scripts.build_board_index_history`。没有该文件时
   `board_series` 回退等权代理，`scripts.check_regime_parity` 会退出1、不冒充 parity。
2. `KAGENT_STRENGTH_SHADOW` 目前只是登记开关，尚未写独立影子日志（原计划把新算法影子
   运行放到 W8；在 W2 只做了同数据对照脚本 `scripts/check_regime_parity.py`）。
3. W5+ 的盘中同时点量能、scanner_z/LLM 账本等不改；W3 已统一强势角色/题材线/focus，
   W4 已统一 market_read/情绪 unknown/证据分与门控文案；其余审计问题仍待后续。
4. 本次只证明三项 regime 因子在历史数据上同源；concentration 的 live 成员口径与历史合成
   权重还没做 parity，仍按未验证留在研究层。
