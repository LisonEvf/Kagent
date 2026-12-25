# `scripts/` 用途索引

> 这个目录历史上混放过**一次性代码生成器**和**日常工具**，很容易误跑。
> 前者已被删除（见文末「已删除」），保留的都是一次性运行无副作用的工具。

## 日常 / 可反复运行（无破坏性）

| 脚本 | 用途 | 用法 |
|---|---|---|
| `test_gate.py` | **测试门禁**：全绿 + 无污染 + 耗时未劣化，退出码非 0 即失败 | `python scripts/test_gate.py` |
| `verify_e2e.py` | **端到端验收**：起后端后跑，检查新能力是否贯通到 API 输出（14 项） | `python scripts/verify_e2e.py` |
| `_check_mermaid.py` | Mermaid 语法自检（离线，无需渲染依赖） | `python scripts/_check_mermaid.py <file.md>` |
| `check_mermaid.mjs` / `render_mermaid.mjs` | Mermaid 渲染校验（需 node） | `node scripts/render_mermaid.mjs <file>` |
| `minute_review.py` | 分钟复盘中间件：回补 / 生成 / 摘要 | `python -m scripts.minute_review --date YYYY-MM-DD [--backfill] [--force]` |
| `shot_ui.py` | 采集 UI 截图 | 需前端已启动 |

## 离线分析 / 回测（可反复跑，产出写 `var/`）

| 脚本 | 用途 |
|---|---|
| `build_history_dataset.py` | 构建全 A 历史数据集（257 交易日） |
| `run_backtest.py` | 策略回测（`--plan-source proxy\|judgement`） |
| `calibrate_regime.py` | 四因子 regime 阈值标定 |
| `diagnose_regime_stability.py` | regime 标签稳定性诊断（对应 `@slow` 用例） |
| `bench_graph_vs_live.py` | LangGraph 状态机 vs 在线链路性能对照 |
| `audit_data_capabilities.py` | 只读数据源能力审计：warehouse 实表/质量/缺口，可加 `--live` 探针 |
| `evaluate_forward_baselines.py` | 前向 1/3/5 日收益标签、四条基线、walk-forward + block bootstrap；产出 `var/forward_baseline_eval.json` |
| `pilot_intraday_loop.py` | 盘中自循环节点试水（对应 `test_intraday_loop.py`） |
| `backfill_dataset_names.py` | 补齐历史数据集中的股票名称 |
| `a2_invalidate.py` / `g5_cache.py` / `h1_auc.py` / `i1_hist.py` | 早期诊断脚本（A2 失效验证 / 缓存 / AUC / 历史），保留作记录 |

## 调试辅助

| 脚本 | 用途 |
|---|---|
| `mock_llm_server.py` | 本地 LLM 网关替身（离线调试叙述层） |
| `probe_mcp_live.py` / `probe_mcp_live2.py` | MCP 行情源探活 |
| `ornith_ask.py` | 对本地模型的一次性提问工具 |

## 已删除（一次性，误跑有破坏性）

| 脚本 | 为什么删 |
|---|---|
| `_finalize_api_split.py` | D11-08 收尾，**直接改写 `kagent/live/api.py`**。迁移早已完成，但脚本条件判断不满足时会**静默重复追加**代理段。 |
| `split_live_api.py` | D11-08 路由拆分代码生成器，**直接改写 `api.py`**。自述「一次性」，拆分已完成。 |

两者都属于「删了不影响功能、留着会毁代码」的类型。

## 判断标准

新增脚本前先问：**它会不会改写 `kagent/` 下的源码？**
会 → 属于一次性生成器，用完即删，不要留在仓库（或至少放进
`scripts/oneoff/` 并在文件头显式标注「会改写源码」）。

不会 → 可以留，但请在本表登记用途，否则三个月后没人知道它是干什么的。
