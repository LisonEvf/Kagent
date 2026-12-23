# 方法状态登记表（W0）

> 末次更新：2026-12-23 · Round 2–4：账本去重/坏盘前样本清理/严格命中率/同时点量能比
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
| 超跌反弹参考（`market_read.reference_only.oversold_rebound`） | `oversold-rebound-reference-v1` | 20日涨跌幅≤-20%为超跌；当日收阳且收盘位置≥0.6为收阳收回；参考池排除ST/北交/新股；缺数据=unknown | **未校准启发式**；仅 reference_only，未做预注册 OOS | 否（不进评分/仓位/模板/纸面） |
| 跟风观察 Follow-Watch（C-0001 落成） | `follow-watch-v1` | 强封板（身位/一字/封板质量）→ 次日高开基准；六类「出货不顺利」价量代理 → 次日高开（研究：低于基线）；昨日名单→今日兑现对账。只读观察 | 描述性历史频率 + 单日对账，**非预测/非因果**；未过预注册 OOS，仅本回放窗口 | 否（不写观察池 / allocations / paper / 告警） |
| 情绪周期 `sentiment_cycle` | W4 | 三态 conditions；缺 seal=unavailable；无命中=unknown；`stage_level` 是标签序码不是概率 | 规则分类，未校准；不进仓位 | 否 |
| 持仓止损/风险提醒 | 保留 | 由 holdings 与规则评估直接产生，不依赖上述新仓模型 | 规则提醒不等于收益承诺 | 仅提示；本轮未改 |
| 自动因子权重 / LLM 自学习 | 冻结 | 去重+剔除坏数据后 `review_weights` 当前 samples=9 < min=20，`can_apply=False`；主题映射仍有问题 | 不可用 | 否 |

## 本次安全边界

### 当前可信口径（2026-12-23 Round 2 清理后）

- **证伪档案**：原始 38 条 seal；剔除 18 条 invalid（14 条旧测试/坏数据 + 4 条 12-21/12-23 盘前坏快照）并按 `(as_of, card_id)` 去重后，**12 张：8 confirmed / 4 falsified = 66.7%**（n=12，样本不足，不能外推）。
- **自动调权**：只用有效唯一 seal 的 `wrong_judgement` → samples=9 < min=20，`can_apply=False`。
- **置信度校准**：`data/calibration.json` 从被重复撑大的 n=24（20/24=83.3%，ECE 0.4615）重建为 **n=12（8/12=66.7%，ECE 0.3934）**；仍 <30，不生效。旧文件完整备份在 `var/audit-20261223/backup_round2/`。
- **历史复盘**：按 `audit_day` 严格复核（结构缺失/不一致、卡数不足、日内置信度漂移>0.25 任一命中即 unusable），17 天中 **0 天通过**；因此 `comparable_days=[]`，原 15 天的 hit/partly/miss/changed 仅作为 `raw_verdict_counts` 审计保留，不进可比基线/准确率。
- **日终结案**：只有 15:05 后写出的 eod 才进入历史准确率/自动结案；盘前和盘中的 bootstrap/pulse 只写 trail。此前 12-21 08:53、12-23 09:15 的“eod confirmed”均由这个时钟 bug 产生，已标记 invalid 并从校准/账本统计排除。
- **历史镜**：只认唯一 eod 卡（排除 trail 与未收盘的今日）→ 当前 10 张已决：7 confirmed / 3 falsified = 70%；单主题样本均 <5，不显示准确率结论。旧口径“最后一条 trail”的 88.4% 已停用。
- **复盘严格命中率**：`hit / (hit + partly + miss)`；`changed` 单列不计入。旧 `hit/(hit+miss)` 会漏 partly（2/10 被做成 2/7=28.6%）。
- **盘中量能比（Round 4）**：`liquidity.ratio` 在交易时段优先采用**同时点口径** = 当前累计成交额 / 前5个交易日 `data/intraday` 同一 HH:MM 的累计成交额均值；旧「累计/前5日全天均」保留在 `ratio_full_day` 与 `ratio_basis=full_day_static`。同时点不可用（文件不足/启动前）时 J3 与阶段分析明确“待归一、不作方向”，不再拿 0.17x 当缩量。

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
