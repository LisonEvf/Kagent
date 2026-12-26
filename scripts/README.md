# `scripts/` 用途索引

> 2026-12-26 清理后：本表登记当前保留的全部脚本。一次性脚本（源码补丁、已完成的分析/数据修复）
> 已删除，历史见 `DECISIONS.md` 的 D16-24；需要时用 `git log --all -- <path>` 找回。

## 门禁 / 验证 / 构建

| 脚本 | 用途 | 用法 |
|---|---|---|
| `test_gate.py` | **测试门禁**：全绿 + 无污染 + 耗时未劣化 + 契约/文档/前端断言 | `python scripts/test_gate.py` |
| `verify_e2e.py` | **端到端验收**：起后端后检查新能力是否贯通到 API | `python scripts/verify_e2e.py` |
| `check_bootstrap.py` | 检查「干净克隆能否一键启动」 | `python scripts/check_bootstrap.py` |
| `build_win.ps1` | Windows 桌面打包（local / cloud，Electron + PyInstaller 后端） | `.\scripts\build_win.ps1 -Edition local -Clean -Zip` |
| `make_icon.py` | 生成应用图标 `assets/kagent.ico` | `python scripts/make_icon.py` |
| `gen_types.py` | pydantic 契约 → TypeScript 类型（`--check` 防漂移） | `python -m scripts.gen_types --check` |

## 运行与数据

| 脚本 | 用途 |
|---|---|
| `minute_review.py` | 分钟复盘：回补 / 生成 / 摘要（`--date YYYY-MM-DD [--backfill] [--force]`） |
| `ingest_canonical.py` | canonical 仓库日常 ingestion |
| `build_history_dataset.py` | 构建全 A 历史数据集（`--source tdxview|tdx`） |
| `build_board_index_history.py` | 拉取官方概念指数日 K，供 persistence 因子与 live 同源 |
| `build_follow_watch.py` | 关注观察板每日归档 |
| `build_shares_snapshot.py` | 由股本快照补回测「股本」维度 |
| `audit_data_capabilities.py` | 只读数据源能力审计：warehouse 实表/质量/缺口，可加 `--live` 探针 |
| `evaluate_forward_baselines.py` | 前向收益标签、基线对照、walk-forward + block bootstrap（写 `var/`） |
| `run_backtest.py` | 用历史数据集跑策略回测（`--plan-source proxy|judgement`） |
| `run_holdout.py` | OOS holdout 机械闸门（`docs/HOLDOUT.md`） |
| `calibrate_iv_rules.py` · `iv_evidence_value.py` | 区间规则方向有效性校准 / 证据价值评估（`live/iv_evidence.py` 的校准来源） |
| `diag_score_ic.py` | H-007：`Setup.score` 横截面排序能力诊断 |
| `diagnose_regime_stability.py` | regime 标签稳定性诊断 |
| `bench_graph_vs_live.py` | LangGraph 状态机 vs 在线判定对照实验 |
| `feedback_health.py` | 反馈回路只读体检（`--json` 可选） |

## 文档 / 知识生成

| 脚本 | 用途 |
|---|---|
| `causal_links.py` | 教训断言校验，生成 `docs/CAUSAL_LINKS.md` |
| `strategy_library.py` | 策略假设账本 CLI（`--write` 生成 `docs/STRATEGY_LIBRARY.md`，`--check`） |
| `plan_refs.py` | `plan §X` 引用索引（`docs/spec/PLAN_REFS.md`） |
| `_check_mermaid.py` | Mermaid 语法自检（离线，无需渲染依赖） |
| `check_mermaid.mjs` / `render_mermaid.mjs` | Mermaid 渲染校验（需 node） |

## 工具 / 迁移辅助

| 脚本 | 用途 |
|---|---|
| `silent_faults.py` | 扫描静默 `except` 是否接入 `faults`（`--fix` 会写源码，仅迁移时使用） |
| `_console.py` | Windows 控制台/管道下输出 UTF-8 编码保护 |
| `tools/scan_iv.py` | 区间扫描产线入口：把真实分时算成区间规则命中并落库 |
| `tools/export_iv_sample.py` | 从产线命中导出小体积样本到 `data/iv_sample/`（离线演示/回归） |

## 判断标准

新增脚本前先问：**它会不会改写 `kagent/` 下的源码？**
会 → 属于一次性生成器，用完即删，不要留在仓库。
不会 → 可以留，但请在本表登记用途；否则三个月后没人知道它是干什么的。
