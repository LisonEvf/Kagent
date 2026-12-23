# Kagent 优化规划：从“有记忆”到“可验证的自我提升”

**制定日期**：2026-12-23
**依据**：`REPORT.md`、`ROUND1`–`ROUND4_IMPROVEMENTS.md`、`SELF_IMPROVEMENT_REVIEW.md`
**总原则**：先让结果标签可信，再让反馈改变参数，最后才谈准确率/自我提升。没有干净样本，就绝不调参。

---

## 0. 当前基线（起点，不是成绩）

截至 2026-12-23 14:08：

- 判断历史：18 个交易日、1,323 行、85 张唯一日终卡；
- 有效唯一结案：**12 张（8C/4F=66.7%）**，但 10/12 的 `verified_at` 在 09:xx；12-14 之后无有效结案；
- eod 时点：**104 条 eod 行中 0 条写在 15:05 后**；
- 历史镜：代码当前显示 70%（10 已决），但仍含 3 张已 invalid 的 12-21 CONFIRMED；剔除后 **4C/3F=57.1%（n=7）**；
- 复盘：原始 15 天 hit2/partly3/miss5/changed5，严格 20%；**严格 usable 0/17 天**；
- 校准：`n=12`、ECE 0.3934、`sufficient=false`（需≥30），且只用于展示，不进当前 gate；
- 调权：samples=9<20、`can_apply=false`；当前权重=基线；5 条 history 全是 12-08 的人工测试/回滚；
- 人工决策：185 条（183 accept / 2 ignore），只写审计，无学习消费者；
- 新代码状态：后端 14:07 已在运行同时点量能比（`ratio_basis=same_time_intraday`，0.8941@14:07）；
  **今天 15:05 才会产生第一批按新规则写入的最终 eod**。

**基线冻结**：把上述数字和文件 hash 存入 `var/audit-20261223/BASELINE_20261223.json`。
**干净评估窗口**：从 **2026-12-24（T+1）** 开始计入；12-23 15:05 的 eod 只用于验收“管道是否写对”，
不进入准确率评估。此前所有历史数据只作审计/探索，不作训练集。

---

## 1. 总目标与成功标准

### 1.1 一句话目标

> 在规则冻结、样本干净、评估预注册的前提下，经过一个完整观察窗口，
> Kagent 的**判断质量**相对固定基线有可重复的改善，且每次变化可追溯、可回滚、不靠事后改口径。

### 1.2 30 个交易日内的成功标准（DoD）

| 维度 | 成功标准 |
|---|---|
| 数据事实 | 每个交易日都有 **15:05 后的最终 eod**；无效/盘前样本不再进入任何准确率；`invalid` 在全部读侧统一排除 |
| 单一事实表 | 只保留一个“有效结果”定义，所有页面/上下文读同一套 `outcome_metrics`；同一指标不再出现 57.1% / 70% / 66.7% / 20% 并存 |
| 反馈闭环 | 至少一个反馈机制真正改变决策，并完成样本外对照：优先 **调权**；其次 **校准**；否则如实写“仅展示” |
| 证据强度 | 评估只用 T+1 之后、预注册窗口内的 **≥30 张独立有效卡**；报告命中率 + Wilson 95% CI + Brier/ECE + n；不达门槛不宣称提升 |
| 安全 | 仍不自动下单；方法总闸保持不变；调权/校准只能人工确认或有界自动；每次变更可回滚 |
| 体验/性能 | `/action` 冷构建 p95 显著下降（目标 <5s）；加载/错误/过期状态不再误导；无“空仓先减仓 / NO_TRADE 建仓观察 / 09:15 已到点”类矛盾 |

### 1.3 明确不做

- 不新增 Agent/卡片/面板来“显得更智能”；
- 不在样本不足时把阈值/权重调好看；
- 不把叙述性文字变化当作准确率提升；
- 不自动交易；不把参考策略（超跌基准等）放进 action/allocations/paper；
- 不删除 append-only 记录；修正只用 invalid/amend/新版本。

---

## 2. 优先级总表

| ID | 优先级 | 问题（证据） | 目标 / 验收 |
|---|---|---|---|
| P0-1 | **P0** | eod 不是日终：0/104 写在 15:05 后；12-14 后无有效 seal | 15:05 后写最终 eod；连续 5 个交易日 eod 覆盖率 100%；盘前/盘中 eod=0 |
| P0-2 | **P0** | 多套 accuracy：57.1%（干净镜像）/70%（含 invalid）/66.7%（账本）/20%（复盘 raw）；`memory_mirror.accuracy` 仍含 3 张 invalid | 建立唯一 `outcome_metrics`；invalid 在 mirror/history/self_context 全部排除；所有页面同一口径并显示 n/CI/basis |
| P0-3 | **P0** | `self_context.experience.review` 注入 raw 15 天（2 hit/3 partly/5 miss/5 changed），未过滤 usable | 只注入 usable 结果；或明确标 `raw_audit` 且不参与经验结论；单测锁死 |
| P0-4 | **P0** | 4 条 falsified 中 3 条 cause 为空；自动 `infer_cause` 永不产出 `wrong_judgement`；调权只有 1 个下调信号 | falsified cause 完整率 100%；人工“判错因”入口上线；自动永不伪造 wrong_judgement；调权样本≥20 前保持 can_apply=false |
| P0-5 | **P0** | 结果标签与叙述仍可能被误读为“已提升” | 所有准确率/校准展示带 n、baseline、usable；n<30 不显示“提升/有效”；删除“已学会”类文案 |
| P1-1 | P1 | 校准 n=12<30，且 calibrated 不进主 gating（只展示/旧 ReviewAgent） | 先补样本；预注册 train/holdout 对照；只有 Brier/ECE 改善且不伤命中才考虑接入 gating；否则明确“仅展示” |
| P1-2 | P1 | factor_weights 虽被 regime 读取，但没有自动/人工有效变更 | 完成错因→建议→影子运行→人工确认→可回滚的第一次真实闭环；记录 before/after 样本外指标 |
| P1-3 | P1 | 人工决策 185 条只审计；183 accept / 2 ignore 无学习用途 | 把 accept/ignore/override 与结果关联为反馈信号（至少统计+提示）；不直接改权重，先影子 |
| P1-4 | P1 | 复盘 17 天 0 usable（结构缺失/不一致、drift>0.25）；`history` 与 rebuilt 打架已部分修 | 让 usable 成为唯一入口； `history` 覆盖重建收盘值（已做，继续验收）；结构/题材 provenance 明示；usable 提及率进周报 |
| P1-5 | P2 | `/action` 仍扫热概念 `build_candidates`；bootstrap/pulse 无超时预算 | 先测冷构建分解；NO_TRADE 时跳过或限时；p95 <5s；错误可降级 |
| P1-6 | P1 | 前端加载/错误/旧 action 状态；矛盾文案 | actionLoading 状态；未知默认不可开仓（已做）；加载中不显示“暂无关键读数”；旧 action 有 stale 标记 |
| P2-1 | P2 | 告警语义（BREADTH_COLLAPSE 重弹、英文枚举）、题材线四套来源 | 告警去重/中文 CTA/状态机；题材线统一来源与解释；不改变已有策略结论 |
| P2-2 | P2 | 超跌基准 F1/F2/F3：未读 threshold_config、未排新股、T+1 gap、成本/窗口不对称 | 按 tests report §4 修；预注册后再跑；只进 reference_only，不进 action |
| P2-3 | P2 | 叙述层级过载（40 个读数/5 卡/团队讨论） | 首屏只保留“一句结论 + 3 个依据 + 2 个证伪条件”；细节折叠；保持“规则情景推演”标注 |

---

## 3. 分阶段路线（按交易日 T+n；T+1=2026-12-24）

### 阶段 0：验收管道与冻结基线（T0 = 12-23 15:05，当日完成）

**目标**：证明新 eod 机制真的在收盘后写出了干净结果，而不是又一批“看起来像”的数据。

- [ ] 15:05 后检查 `judgement_history`：今天的 eod 行 `at >= 15:05`、5 张卡唯一、状态非空；
- [ ] 检查 `verdict_log`：只有日终 eod 才触发 seal；同一卡只 seal 一次；`verdict_invalid` 不再增加；
- [ ] 保存 `BASELINE_20261223.json`（上述基线数字 + 文件 hash）；
- [ ] 确认 8000 进程运行新代码（`/api/v2/market` 的 `ratio_basis`、`15:05` 行为）。

**验收 G0**：今天 15:05 后的 eod 是 104 条历史 eod 中**第一条** ≥15:05 的行；若没有，立即修管道，不进入下一阶段。

### 阶段 1：把反馈做成“可信数据”（T+1 至 T+3，约 1 个工作周）

**P0-2 / P0-3 / P0-4 / P0-5**，只动读侧与标签，不动策略。

1. 新增 `kagent/live/outcome_metrics.py`（唯一入口）：
   - 样本定义：`after-close eod` + `not invalid` + 唯一 `(as_of, card_id)` + 有最终 status；
   - 输出：`n_decided`、`confirmed`、`falsified`、`hit_rate`、`wilson_ci`、`brier`、`ece`、`excluded{invalid,preclose,unsealed,unusable}`；
   - `memory_mirror.accuracy()`、`verdict_ledger.stats()`、`context/brief`、`history-stats` 全部改读该模块；
   - 单测：同一份 fixture 经四个入口必须返回同一组 n 与 hit_rate。
2. `memory_mirror.accuracy()` 排除 `verdict_invalid`（当前 70%→干净 4C/3F=57.1%）；
   `history-stats` 同理；给 `accuracy` 返回 `basis` 与 `excluded_invalid`。
3. `self_context.experience_block()["review"]`：只用 usable 结算；raw 单独放 `review_raw_audit` 且明确“不进经验”。
4. 3 条空 cause 的 falsified 卡：先人工/脚本补 cause（不删原记录，走 amend）；UI 加“判错因”入口；
   明确自动 `infer_cause` 不产生 `wrong_judgement`。
5. 所有 UI 数值旁显示 `n=… / 可用口径`；`n<30` 不显示“准确率提升/已校准”。

**验收 G1**：抽 3 个页面 + 1 个 LLM context，`accuracy` 的 n / 分子 / 分母 / 口径完全一致；
`grep` 找不到直接把 raw review 计数注入 experience 的路径；新增回归全绿。

### 阶段 2：干净样本积累 + 影子评估（T+2 至 T+15，约 3 周）

**不调参、不应用权重/校准**，只积累与观察。

- 每日 15:10 跑一次 `outcome_metrics`，记录 `n_valid`、已决数、daily_hit、Brier、ECE、覆盖率；
- 冻结规则版本/代码 hash；记录每天样本量；不因中途命中率高低改阈值；
- 影子运行：用 **T+1 起的前半段**做校准/调权拟合，后半段做 holdout（预注册切分，不反复看 holdout）；
- 目标：到 T+15 时 ≥30 张独立有效已决卡（若不足，继续等到满足，不降低门槛）。

**验收 G2**：预注册文件（阈值、指标、样本切分、停止条件）先写入 `EXPERIMENT_PLAN.md`，再跑；
输出带 n/CI 的报告；任何“看起来变好”先标注“样本不足/不可归因”。

### 阶段 3：第一次真实闭环决策（T+15 至 T+25）

按预注册结果做 **保留/接入/放弃**：

1. **调权**（优先）：
   - 仅当有效 `wrong_judgement` + confirmed 样本 ≥20，且 holdout 指标不劣于基线；
   - 先只生成建议（`can_apply` 门槛），经人工确认后 apply；
   - 记录 before/after 的滚动命中率、Brier、ECE、最大回撤，至少观察 5 个交易日。
2. **校准**：
   - 仅当 n≥30 且 holdout Brier/ECE 改善、命中率不显著变差；
   - 若决定接入：把校准后的 evidence_strength 用于 gating 的某个有界部分（先影子/小权重），保留 raw 值；
   - 若不接入：UI 永久标“仅展示”，不再称“校准生效”。
3. **人工决策反馈**：
   - 把 183 accept/2 ignore/override 与后续结果关联，形成“人工否决后的判断是否更准”的观察；
   - 只统计+提示，不自动改权重。
4. **叙述**：对 memory 注入做小样本 A/B/盲评（文字质量/数字幻觉），不宣称准确率。

**验收 G3**：第一次有“数据→参数/规则变化→可量化结果”的闭环证据，或明确结论“本窗口无提升，不应用”。
两种结果都算通过（拒绝噪声也是成果）。

### 阶段 4：扩大战果（T+25 至 T+40+）

- 按 G3 结果决定：通过 → 进入下一窗口继续；不通过 → 回滚/保持冻结，复盘失败原因；
- 完成 P1-5（`/action` 性能）、P1-6（前端状态）、P2-1（告警/题材线）；
- P2-2（超跌基准）先修口径 + 预注册，再作为 reference 输出；
- P2-3：首屏信息架构收敛。

---

## 4. 指标与证据规范

### 4.1 唯一“有效结果”定义

> 一张卡 = 唯一 `(as_of, card_id)`；只有 **在 15:05 后写出的最终 eod** 才算结果；
> 再剔除 `verdict_invalid`、剔除未结案；复盘阶段另需 `audit_day.usable=true`。

任何页面/报告必须同时给出：`n`、分子/分母、`basis`（after_close_eod / valid_seal / usable_review）、
`excluded` 数量、时间窗、代码/规则版本。

### 4.2 指标清单

| 层次 | 指标 | 目标/门槛 |
|---|---|---|
| 数据 | 日终 eod 覆盖率（at≥15:05） | 100% 交易日；连续 5 日验收 |
| 数据 | invalid / preclose / unusable 比例 | 逐日披露；不静默剔除 |
| 判断 | 严格命中率（hit/(hit+partly+miss)）+ Wilson 95% CI | n≥30 才报告趋势；每主题 n<5 只显示“样本不足” |
| 校准 | Brier、ECE、平均置信度 vs 实际命中率 | 样本≥30；有 holdout；校准前后并列 |
| 学习 | wrong_judgement 数、调权 samples、can_apply、应用次数 | samples≥20 前 can_apply=false；每次 apply 留 before/after |
| 人工反馈 | accept/ignore/override、cause 完整率 | cause 完整率 100%（falsified）；反馈进统计 |
| 动作 | 决策变更率、false veto 次数、NO_TRADE 正确率 | 可复核到 card/rule/ratio_basis |
| 性能 | `/action` 冷构建 p50/p95、pulse 时长、超时/降级数 | p95 目标 <5s；降级可恢复 |
| 体验 | 矛盾文案计数、加载/错误/过期状态覆盖 | 审计清单逐项清零 |

### 4.3 防自欺规则

1. 先写预注册（样本窗、切分、指标、门槛、停止条件），再看结果；
2. 同一 holdout 不反复调参；失败要记录；
3. 不把 narrative 变好当准确率提升；
4. 不使用 `invalid`、盘前/盘中 eod、`usable=false` 复盘来证明提升；
5. 每次权重/阈值变化必须可回滚，保留 raw 与版本；
6. 样本不足时，最正确的输出是“没有证据”，不是“继续调参直到显著”。

---

## 5. 角色与节奏

| 角色 | 职责 |
|---|---|
| 数据/评测负责人 | `outcome_metrics`、样本口径、预注册、周报、停止条件 |
| 策略/规则负责人 | 调权/校准接入、影子运行、回滚；不提前改阈值 |
| 前端/产品 | n/basis 展示、加载/错误/过期状态、文案去矛盾 |
| 人工复核（你） | 只对“判错因/调权 apply”做确认；不批量 accept 代替判断 |

**节奏**
- **每日 15:10**：跑 `outcome_metrics` + 写入当日快照；发现 eod 未写立即告警。
- **每周一**：G 门槛检查 + 周报（n、CI、Brier、ECE、样本覆盖、异常）；不通过不进入下一步。
- **每 10 个交易日**：一次 go/no-go；周末不用于调参。

---

## 6. 立即执行清单（现在 → 15:10）

- [ ] **15:05 后**核对今天 eod：`at>=15:05`、5 张卡唯一；记录为 G0 证据；
- [ ] 生成 `BASELINE_20261223.json`（冻结当前 57.1%/66.7%/20%、n=12、ECE 0.3934、weights 9<20）；
- [ ] 实现/测试 `outcome_metrics` 单一入口（先做 P0-2）；
- [ ] 修 `memory_mirror.accuracy()` 排除 invalid（预期 70%→57.1%）；
- [ ] 修 `self_context.review` 注入口径（P0-3）；
- [ ] 给 3 条 falsified 补 cause / 加 UI 入口（P0-4）；
- [ ] 更新页面标签：所有准确率显示 n/basis；删除/隐藏“提升/已学会”类表述（P0-5）；
- [ ] 写 `EXPERIMENT_PLAN.md`（预注册 T+1 窗口、指标、切分、门槛）。

> 注：本规划是**分析与治理计划**；不修改策略/权重，不改变方法总闸，不自动下单。

---

## 7. 实施进度（2026-12-23 14:xx 首轮内部化）

已落在项目内（不是审计目录一次性脚本）：

- `kagent/live/outcome_metrics.py`：唯一自评口径（15:05 后最终 eod、唯一 `(as_of,card_id)`、
  排除 invalid、n<30 只输出“证据不足”；旧盘前 eod 仅 `diagnostics.legacy_preclose_eod` 审计）。
- `GET /api/v2/context/outcome`：只读自评接口（`api_context.py`）。
- `frontend/src/components/SelfImprovementPanel.tsx`：复盘页「系统自评 · 自我提升」面板，
  直接展示有效日终 n、校准/调权闸门、可用复盘日与人工决策状态。
- `memory_mirror.accuracy()` 与 `memory::history.stats()` 读侧统一排除 `verdict_invalid`
  （历史镜 70%→干净 **4C/3F=57.1%，n=7**）；新增单测 + conftest 隔离 `INVALID_PATH`。
- `self_context.experience_block()` 的 `review` 只注入 `audit_day.usable` 的日子；
  不可用日的原始计数留在 `review_raw_audit`，注明仅审计。
- 规划与预注册迁入项目文档：`docs/OPTIMIZATION_PLAN.md`、`docs/EXPERIMENT_PLAN.md`，
  并加入 `docs/INDEX.md`。

尚未完成（继续按阶段推进）：

- 尚未让 `verdict_ledger.stats()` / `history-stats` **全部**改读 `outcome_metrics` 单一入口
  （当前各自排除 invalid 后仍保留自己的 basis；下一步统一）；
- 3 条 falsified 的空 cause 仍待人工/入口补全；
- 需重启后端，`/api/v2/context/outcome` 与自评面板才在 8000 生效；
- 15:05 后的第一批最终 eod、校准/调权 holdout 仍需按 `EXPERIMENT_PLAN.md` 积累。
