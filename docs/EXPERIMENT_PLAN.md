# 自我提升实验预注册（2026-12-23）

> 配套：[OPTIMIZATION_PLAN.md](OPTIMIZATION_PLAN.md)。
> 这份文件在 T+1 窗口开始前写定；**中途看结果不调门槛**。

## 1. 目的

当前没有干净样本证明 Kagent 在变好。先建立一个**可复现、可证伪**的观察窗口，
回答两个问题：

1. 修复 eod 时点后，系统的有效结果到底是多少（n / 命中率 / Brier / ECE）？
2. 校准、调权、人工反馈中，是否有任何一条闭环在样本外真的改善，而不是拟合噪声？

## 2. 数据与口径

- **窗口起点**：2026-12-24（T+1）起，至 T+20 或达到至少 30 张有效已决卡（以较晚者为准）。
- **唯一有效结果**：`/api/v2/context/outcome` → `canonical`：
  - 15:05 后的最终 `eod`；
  - 唯一 `(as_of, card_id)`；
  - 不是 `verdict_invalid`；
  - `CONFIRMED` / `FALSIFIED` 才算已决，`SUSPENDED` 不计。
- **不使用**：preclose eod（仅 `diagnostics.legacy_preclose_eod` 审计）、trail、usable=false 复盘。
- **冻结**：本窗口内不改 confidence 公式、不改 gate/阈值、不 apply 调权。

## 3. 观察指标（主指标/护栏）

| 指标 | 定义 | 用途 |
|---|---|---|
| 有效日终覆盖率 | 有 15:05 后 eod 的交易日 / 全部交易日 | 管道验收；目标 100% |
| `n_decided` | 唯一有效已决卡数 | 是否达到评估门槛（30） |
| 严格命中率 | confirmed / (confirmed + falsified) + Wilson 95% CI | 主指标（描述） |
| Brier / ECE | 基于同批 `(confidence, outcome)` | 校准质量 |
| 每主题已决数 | 按 seq | n<5 显示“样本不足”，不做主题结论 |
| 校准 n / 调权 samples | `/api/v2/context/outcome` gates | 反馈是否达到可评估门槛 |
| 无效/盘前排除数 | diagnostics | 防止静默清洗 |

基线（2026-12-23 冻结，非成绩）：canonical n=0；旧 preclose 干净样本 4C/3F=57.1%（n=7，仅审计）；
校准 n=12/ECE 0.3934；调权 samples=9<20；复盘 usable 0/17。

## 4. 两个阶段

### 阶段 A：描述性观察（T+1 至 T+15/20）

- 不提出“提升了”的结论；只记录 `outcome_metrics` 每日快照；
- 到 T+15 前不查看分组差异/不调参；每日仅核对覆盖率与 n。
- 如果在 T+20 仍 n<30：继续积累，**不降低 30 门槛**。

### 阶段 B：可证伪检验（样本≥30 后）

- 预注册切分：按时间前 60% 拟合、后 40% holdout（或滚动前向验证）；holdout 只用一次。
- 校准候选：仅当 holdout Brier/ECE 比未校准改善且 hit_rate 不显著变差，才进入接入评审；
  当前 calibrated 不进 gating；若接入，先影子运行 5 个交易日。
- 调权候选：仅当有效 `wrong_judgement` + confirmed 样本 ≥20，且 holdout 指标不劣于基线；
  先给建议，经人工确认后才 apply，保留 before/after 与回滚。
- 任何结果报告：n、分子/分母、Wilson 95% CI、Brier、ECE、窗口、排除数、代码/规则版本。

## 5. 停止/失败条件

- 若 eod 15:05 覆盖率连续 2 个交易日 <100%：暂停评估，先修管道；
- 若 n 仍 <30：只报告“证据不足”；
- 若 holdout 无改善或变差：结论写“本窗口无提升”，不 apply、不再次调同一 holdout；
- 任何“提升”宣称若不满足上述门槛，视为无效结论。

## 6. 人工确认点

1. 每日 15:10：确认 eod 覆盖率与 n（只核对，不调参）；
2. T+20：确认是否达到 n≥30，再决定进入阶段 B；
3. 调权 apply / 校准接入：必须人工确认。
