# 决策记录（DECISIONS）

Phase 0 工程基建期间的关键决策与踩坑记录。遵循 `docs/plan.md` 第 0 节执行协议：
本文档未定义项按“最小可行实现”处理并在此留痕，不自行扩大范围。

> 记录规范：每条含 **背景 / 决策 / 理由 / 影响 / 日期**。反向维护（新增决策追加到末尾，带日期）。

---

## D0-01 `opentdx` 锁版本 0.2.4

- **背景**：plan §1.2.3 硬边界要求 `opentdx` 锁版本，控制轮询频率，仅学习用途。
- **决策**：`pyproject.toml` 锁定 `opentdx==0.2.4`，不跟随上游。
- **理由**：`stock_kline` 默认 `count=800` 响应过大；0.2.4 的字段结构（`*_net_amount` 后缀、`pre_close`/`close`、GBK `board_name`）是后续归一化的依据。锁版本避免上游破坏性更新。
- **影响**：所有数据归一化逻辑（`data/adapter.py`）都围绕 0.2.4 的原始字段结构编写。
- **日期**：2026-11-25

## D0-02 数据层：live opentdx + fixture 自动降级

- **背景**：opentdx 实时服务器对源 IP 做窗口限流，`stock_board_members` 常返回空/None，录制易失败。
- **决策**：`DataAdapter` 默认走 live opentdx，`health_check()` 探活失败时自动降级到离线 fixture；`health.py` 只做一次 `server_info()` 探活（避免触发限流）。
- **理由**：离线 fixture 保证 Phase 0 测试与后续开发不依赖实时服务器；live 优先保证生产数据新鲜。
- **影响**：fixture 是降级路径的“第二数据源”，结构必须与 live 响应对齐（见 D0-05）。
- **日期**：2026-11-25

## D0-03 记忆层：四层 + 只追加约束落地为 DDL 约束

- **背景**：plan §0 协议 4 要求情景记忆只追加、徽章只能由验证 Agent 写入。
- **决策**：`memory/ddl.sql` 建 18 表；情景记忆表（`review_cards` 等）DDL 不加 UPDATE/DELETE，靠写入方保证；`human_decisions`、`pending_threshold_changes` 等人工确认表加 `NOT NULL human_id`。
- **理由**：DDL 约束 + 写入方约定双重保证只追加；语义/程序记忆用 `(key, version)` 复合主键实现版本化。
- **影响**：`InMemoryMemoryStore` 不实现任何修改/删除方法，天然保证只追加（代码层约束）。
- **日期**：2026-11-25

## D0-04 CLI：`kagent-record` 以子进程运行录制器

- **背景**：`data/fixtures/_record.py` 通过 `import synth` 引入同目录合成生成器，路径依赖 `sys.path[0]` 含本目录。
- **决策**：`kagent/cli.py` 的 `record_fixtures()` 以 `subprocess.call([python, _RECORD_SCRIPT, ...])` 方式运行录制器，`cwd` 隐式由脚本自身目录决定。
- **理由**：避免 `import synth` 的路径污染主包；`_record.py` 保持独立可跑。
- **影响**：`kagent-record` 返回子进程退出码（0 成功，非 0 失败，如服务器限流整体降级）。
- **日期**：2026-11-25

## D0-05 修复：capital_flow 字段归一化静默丢数据（bug）

- **背景**：`DataAdapter._norm_capital_flow` 用 `CapitalFlow(**raw)` 直接构造，但 opentdx 原始响应用 `main_net_amount` 等后缀字段，契约用 `main_net`（无后缀）。pydantic 默认 ignore 未知字段，`main_net` 被静默丢弃为 `None`。
- **决策**：显式映射 `main_net_amount → main_net`、`super_large_net_amount → super_large_net` 等 5 字段 + `main_net_ratio`。
- **理由**：`main_net` 是规则引擎 R_TIMING 的关键输入，静默 None 会导致资金流交叉验证失效。
- **影响**：`test_adapter.py::test_get_capital_flow` 断言 6 个字段均非 None。
- **日期**：2026-11-25

## D0-06 修复：记忆 store 自动 ID 碰撞丢数据（bug）

- **背景**：`InMemoryMemoryStore` 用 `f"{prefix}-{datetime.now():%Y%m%d%H%M%S-%f}"` 生成情景记忆 ID。本机紧循环中 `datetime.now()` 微秒段分辨率粗，多次调用返回同一值，导致键碰撞、后写覆盖先写。
- **决策**：新增 `InMemoryMemoryStore._uid(prefix)` 助手，ID 格式改为 `"{prefix}-{timestamp}-{uuid4().hex[:8]}"`；`record_journal` 用 `uuid4` 后缀。
- **理由**：情景记忆只追加，ID 碰撞会静默丢失复盘卡/预案/验证记录，违反 plan §0 协议 4。
- **影响**：`test_memory.py::test_append_structure_hypotheses` 断言 3 条假设卡全部落库（之前退化为 1）。
- **日期**：2026-11-25

## D0-07 修复：LLM 客户端缓存命中污染原始记录（bug）

- **背景**：`LLMClient.get_cached()` 命中缓存时直接 `rec.cached = True` 修改缓存中的原始记录对象，导致首次返回的记录也被标记 `cached=True`。
- **决策**：`get_cached()` 返回 `rec.model_copy()` 副本并标记 `cached=True`，缓存中的原始记录 `cached` 恒为 `False`。
- **理由**：`cached` 是 LLM 白盒记录（plan §16.6）的成本预算字段，污染会导致成本统计错误。
- **影响**：`test_llm.py::test_invoke_caches_second_call` 断言首次 `cached=False`、第二次 `cached=True`。
- **日期**：2026-11-25

## D0-08 fixture：SH600519 竞价明细补全（数据质量）

- **背景**：SH600519 的 fixture `auction.items` 为空（录制时 live 限流降级未填充），而 SZ000001/SZ300750 各有 11 条。
- **决策**：用 `synth.gen_auction("SH600519")` 回填 11 条竞价明细（确定性种子随机，可复现）。
- **理由**：竞价验证是三段验证的第一段，空 fixture 会让 `test_adapter.py::test_get_auction` 与 Phase 1 竞价回放失效。
- **影响**：三只个股 fixture 结构一致，均可离线回放。
- **日期**：2026-11-25

## D0-09 测试：pytest-asyncio + `asyncio_mode=auto`

- **背景**：记忆层接口全部为 `async`，原生 pytest 无法直接跑。
- **决策**：安装 `pytest-asyncio`，`pyproject.toml` 配置 `asyncio_mode = "auto"`，`tests/conftest.py` 提供 `fixture_dir` / `adapter` / `empty_cache` 公共 fixture。
- **理由**：`auto` 模式无需每个测试加 `@pytest.mark.asyncio` 装饰；公共 fixture 减少重复。
- **影响**：Phase 0 测试套件 40 例全绿，覆盖健康检查、契约校验、适配器、记忆层、LLM 五大块。
- **日期**：2026-11-25

## D0-10 LLM 校验：禁止词检测需 UTF-8 原文

- **背景**：`validate()` 的 `check_forbidden_words` 在 `raw_response` 中查找中文禁止词；`json.dumps` 默认 `ensure_ascii=True` 会把中文转义为 `\uXXXX`，导致检测漏报。
- **决策**：测试与 fallback 路径统一用 `ensure_ascii=False` 输出原文；生产网关返回 UTF-8 原文（非转义）。
- **理由**：plan §16.1 硬边界要求 LLM 不得输出“买入/卖出/…”等交易指令，漏报会突破硬边界。
- **影响**：`test_llm.py::test_validate_forbidden_triggers_fallback` 与 `test_invoke_fallback_on_forbidden` 断言禁止词触发 fallback。
- **日期**：2026-11-25

## D0-11 修复：契约 schema 生成器路径依赖（bug）

- **背景**：`docs/generate_contract_schemas.py` 直接 `from kagent.contracts import ...`；以 `python docs/generate_contract_schemas.py` 运行时 `sys.path[0]` 为 `docs/` 而非仓库根，`ModuleNotFoundError`。
- **决策**：脚本开头将仓库根目录 `sys.path.insert(0, _REPO_ROOT)`，使 `import kagent` 从任意目录均可解析。
- **理由**：contract JSON Schema 是 Phase 0 交付物（`docs/contracts/`），生成器必须可直接运行。
- **影响**：`python docs/generate_contract_schemas.py` 退出码 0，重写 `index.md` 与 `json/*.json`。
- **日期**：2026-11-25

## D0-12 记忆层连接巡检（goal：PostgreSQL/Redis 连接与巡检）

- **背景**：goal 明确要求 "PostgreSQL/Redis 连接与巡检"；`postgres_store.py` / `redis_store.py` 已有连接逻辑但无健康检查方法，无法在启动时探活。
- **决策**：`MemoryStore` 抽象接口加 `async def health() -> dict[str, Any]`；`InMemoryMemoryStore.health()` 返回 `{"store":"in_memory","ok":True}`；`PostgresMemoryStore.health()` 执行 `SELECT 1`；`RedisMemoryStore.health()` 执行 `PING`（失败抛异常由调用方标 degraded）。
- **理由**：使 PG/Redis 连接巡检可被测试与启动时调用，满足 goal 该子项。
- **影响**：`test_memory.py::test_memory_store_health`（41 例全绿）；`store.py`/`postgres_store.py`/`redis_store.py` 均实现 `health()`。
- **日期**：2026-11-25

---

## Phase 6 决策记录（盘中监控 / 做 T / 收盘日志）

## D6-01 风格变换仅双维度触发（§9 DoD）

- **背景**：plan §9 DoD 要求「风格变换仅双维度触发」，单维度（仅结构或仅资金）不得触发 STYLE_SHIFT。
- **决策**：`IntradaySentinel.run()` 中 `struct_dim`（单板块同时异动 ≥3）与 `flow_dim`（大小盘背离 ≥30 分钟 或 板块级资金背离确认）须**同时命中**才出 STYLE_SHIFT；否则降级为 STRUCTURE_ALERT / FLOW_ALERT 单⚠。
- **理由**：单维度信号不可靠，双维度交叉验证才构成风格切换的充分证据。
- **影响**：`test_phase6.py::test_single_struct_dim_no_style_shift` / `test_single_flow_dim_no_style_shift` 断言单维度不触发 STYLE_SHIFT。

## D6-02 诱多/诱空按代码分组检测持仓（bug 修复）

- **背景**：`node_intraday` 把 `{code: [points]}` 字典展平为 flat list 传给 `sentinel.run()`；原 `_detect_traps` 对 flat list 整体 `intraday[-5:]`，只看到最后一只标的的分时点，600588 的末根点被遗漏，诱多漏报。
- **决策**：`_detect_traps` 先按 `code` 分组，对每个持仓标的取最近 5 个分时点 `pts[-5:]` 判定形态；`node_intraday` 归一化后把 flat list 传给 `sentinel.run(..., intraday=intraday)`。
- **理由**：flat list 多标的混合，逐标的取末根才能正确判定突破/长上影/跌破。
- **影响**：`test_phase6.py::test_bull_trap` / `test_bear_trap` / `test_trap_only_for_holdings` 覆盖。

## D6-03 资金背离证据标签兼容两种契约（bug 修复）

- **背景**：`sentinel.run()` 的 `divergences` 参数 type-hint 为 `DivergenceFlag`（含 `target`），但 STYLE_SHIFT/FLOW_ALERT 的 evidence 读 `d.code`/`d.type`（仅 `FlowDivergence` 有）；若传入带 `target="板块…"` 的 `DivergenceFlag` 会 `AttributeError`。
- **决策**：新增 `IntradaySentinel._divergence_label()` 静态方法，`code` 存在用 `divergence[{code}]:{type}`，否则用 `divergence[{target}]:{observed}`；STYLE_SHIFT 与 FLOW_ALERT 证据统一调用。
- **理由**：资金背离标注在 `FlowDivergence` 与 `DivergenceFlag` 之间语义等价，证据字符串须对两者都鲁棒（§15.7 每条 evidence 引用一个输入字段）。
- **影响**：`test_phase6.py::test_evidence_references_input_fields` 断言 STYLE_SHIFT evidence 含 `sector_anomaly[...]`/`size_bias_minutes=`/`divergence[`。

## D6-04 收盘日志每日必记（§9 DoD 偏差完整率 100%）

- **背景**：`node_close` 原 `if not events: return out`，无 sentinel 告警的交易日（如 Day1 正常行情）跳过 JournalAgent，`deviation_complete_rate` 为 0.0，违反 §9 DoD「偏差记录完整率 100%」。
- **决策**：`node_close` 移除早退，`events` 空时以空列表调 `JournalAgent.run()`，规则模板降级生成 `journal_entry` + `deviation_records`。
- **理由**：偏差记录是每交易日复盘，不依赖当日是否有告警事件。
- **影响**：`test_phase6.py::test_node_close_journal_and_deviation` 与影子运行 `deviation_complete_rate == 1.0`。

## D6-05 做 T 经风控 R4 / R7 否决制（§9 DoD）

- **背景**：plan §9 DoD「做 T 100% 经风控」；`TTradingAgent` 仅对持仓股建议、纯规则判定方向，`to_trade_intent()` 默认 `risk_approved=False`。
- **决策**：`node_t_window` 必经 `RiskAgent().check(..., is_t_trade=True, ...)`，R4（仓位≤1/3 且当日了结）与 R7（加速不做反 T / 退潮不做正 T）通过后才置 `risk_approved=True`；否则 `risk_halt=True`。
- **理由**：风控有否决权（§0 硬边界），做 T 建议不可直接落地。
- **影响**：`test_phase6.py::test_risk_r4_*` / `test_risk_r7_*` 与 `test_node_t_window_risk_approved`。

## D6-06 JournalAgent 不生成阈值建议（铁律 §16.4.6）

- **背景**：铁律要求复盘只追加「待确认」偏差建议，不得生成阈值建议。
- **决策**：`JournalAgent` 纯规则统计偏差记录与假设准确率，LLM 仅生成 `summary`/`deviation_narrative` 叙述文本；规则模板降级文本不含「阈值」表述。
- **理由**：阈值变更需人工确认（`pending_threshold_changes` 表），LLM 不得越权。
- **影响**：`test_phase6.py::test_journal_no_threshold_suggestion` 断言 summary 与 deviation_narrative 不含「阈值」。

## Phase 6 DoD 验收对照

| plan §9 DoD | 对应测试 / 影子运行 | 状态 |
|---|---|---|
| 风格变换仅双维度触发 | `test_phase6.py`（单/双维度）+ 影子运行 `style_shift_days=["2026-11-22"]` | ✅ |
| 做 T 100% 经风控（R4/R7） | `test_risk_r4_*` / `test_risk_r7_*` + `test_node_t_window_risk_approved` | ✅ |
| 5 日无未捕获异常 | 影子运行 `no_uncaught_exceptions: true` | ✅ |
| 偏差记录完整率 100% | 影子运行 `deviation_complete_rate: 1.0` | ✅ |
| 阈值变更待人工确认 | `test_journal_no_threshold_suggestion` | ✅ |

测试套件：`python -m pytest tests/ -q` → **136 passed**（含 `tests/test_phase6.py` 36 例）。

---

## Phase 0 DoD 验收对照

| plan §9 DoD | 对应测试 | 状态 |
|---|---|---|
| 健康检查成功且失败可降级 | `test_health.py`（live/degraded/fixture） | ✅ |
| Schema 校验缺字段失败 | `test_contracts.py`（必填缺失抛错、多余字段 ignore） | ✅ |
| 表创建且情景表只追加 | `test_memory.py`（只追加断言 + DDL 18 表，含 13 核心表） | ✅ |
| fixture 可离线回放 | `test_adapter.py`（3 股 2 板块回放） | ✅ |

记忆层连接巡检（goal 子项）：`MemoryStore.health()` 抽象方法 + `InMemoryMemoryStore` / `PostgresMemoryStore` / `RedisMemoryStore` 三实现 + `test_memory.py::test_memory_store_health`。

测试套件：`python -m pytest tests/ -q` → **41 passed**。

---

## Phase 5 决策记录（UI 工作台 / React）

## D5-01 前端技术栈：Vite 5 + React 18 + TS 5 + Zustand 4 + lightweight-charts 4

- **背景**：plan §8 要求「UI 工作台」，三栏布局 + 状态条 + 时间轴 + 结论卡 + 证据抽屉四 TAB + 核验面板 K 线。
- **决策**：`frontend/` 用 Vite 5（构建/开发服务器）、React 18（函数组件）、TypeScript 5.6（`strict` + `noUnusedLocals/Parameters`）、Zustand 4（单一根 store 广播）、lightweight-charts 4（核验面板图表）。
- **理由**：Zustand 轻量、无 boilerplate，适合状态机 + 讨论流 + 抽屉/面板的单一状态广播；lightweight-charts 是纯 Canvas 金融图表，无额外 DOM 负担。
- **影响**：`frontend/package.json` 依赖锁定；`npm run build`（`tsc -b && vite build`）与 `npm run typecheck` 全绿。

## D5-02 状态机驱动 UI：PhaseState 全 S0–S9 + setPhase 内置折叠规则

- **背景**：plan §8.2 折叠规则要求「进入盘中且无事件→折叠左栏；PASS/WARN 事件→展开右栏；BLOCK/RISK_HALT→开风控面板」。
- **决策**：`useStore.ts` 承载 `phase: PhaseState`（S0–S9 并集）+ `setPhase()` 内联折叠规则（`leftCollapsed` / `rightFeedExpanded` / `riskDeskOpen` / `leftCorner`）。
- **理由**：UI 布局完全由状态机推导，避免组件间手动同步折叠态；`App.tsx` 仅负责数据源与顶层横幅。
- **影响**：`MainStage` 按 `PHASE_CARDS[phase]` 渲染；`StatusBar` 显示阶段标签；`Timeline` 点击节点切换 `setPhase`。

## D5-03 数据源：演示 SSE 兜底 + 真实 `/sse` 直连

- **背景**：后端 `/sse` 未上线时，UI 需可独立运行演示。
- **决策**：`sseClient.ts` 用 `EventSource('/sse')` 直连（Vite 代理到 `127.0.0.1:8000`）；`App.tsx` 无后端时设 `window.__kagentDemo = true` 并跑 `demoSse.ts`（按时间轴播发 `discussion`/`phase`/`status` 消息）。
- **理由**：演示流覆盖 S0–S9 全状态机，保证无后端也可验收 UI；真实后端上线后仅切换 `sseClient`，消息形态对齐 `SignalEvent.to_envelope()`。
- **影响**：`demoData.ts` 提供 `DISCUSSION` / `PHASE_CARDS` / `EVIDENCE` / `EMPTY_PHASES` 演示数据；`global.d.ts` 声明 `__kagentDemo`。

## D5-04 lightweight-charts v4 类型对齐（ColorType enum / timeScale / ISeriesApi）

- **背景**：v4 类型与 v3 差异大，旧写法（`type: 'solid'`、`time` 选项、`CandlestickSeriesApi`）报类型错误。
- **决策**：`ColorType` 用 enum（`ColorType.Solid`）；图表 `timeScale` 选项（非 `time`）；系列类型 `ISeriesApi<'Candlestick', Time>`；图表宽高从容器 `clientWidth/clientHeight` 取（`IChartApi` 无 `width/height` 属性）。
- **理由**：对齐 `node_modules/lightweight-charts/dist/typings.d.ts` 实际导出，避免 TS6133/TS2353 等报错。
- **影响**：`VerificationPanel.tsx` 类型检查通过；Canvas 标注层按容器尺寸画关键位水平虚线 + 验证点竖线。

## D5-05 核验面板：Canvas 标注层不改图表库渲染

- **背景**：plan §8.5 要求「关键位水平虚线 + 验证点竖线/区间框」，DoD「点击标的 500ms 内打开图表」。
- **决策**：`VerificationPanel.tsx` 用 lightweight-charts 渲染 K 线，另起一个 `position:absolute` 的 `<canvas>` 叠加标注；`drawHLine`（关键位水平虚线）用 `seriesApi.priceToCoordinate(price)`，`drawVLine`（验证点竖线）用 `chart.timeScale().timeToCoordinate(time)`，结果 `number | null` 需判空；`fmtTime` 对 intraday/D5 分钟-小时级输出 Unix 秒时间戳（`Time`），DAILY/WEEKLY 用 `yyyy-mm-dd`。
- **理由**：v4 无 `chart.priceToPixel`/`chart.timeToPixel`（调用抛 `... is not a function`）；HorzScale 只接受 Unix 秒或 `yyyy-mm-dd`，`"HH:MM"` 字符串会触发库内日期解析失败抛出 `Invalid date string=00:00`，两者都会使整棵 React 树渲染崩溃。`createChart` 同步完成，满足 500ms DoD。
- **影响**：`EvidenceDrawer` 验证记录点击 `onJump` → `openVerify` 打开核验面板并跳转；smoke-test/verify-test 实测 0 页错误、图表 0ms 打开。

## D5-06 证据抽屉四 TAB + 采信徽章 5 态

- **背景**：plan §8.3 要求证据链四 TAB（自动输入 / LLM 推理 / 规则命中 / 验证记录）+ 原始 JSON；§8.6 采信徽章 5 态。
- **决策**：`EvidenceDrawer.tsx` 四 TAB（`input`/`llm`/`rules`/`verification`），底部原始 JSON；`AcceptanceBadge.tsx` 5 态（`confirmed/accepted/pending/falsified/recompute`），状态变更时脉冲动画一次。
- **理由**：四 TAB 分别对应 Agent 白盒证据链的不同来源；徽章状态变更脉冲避免持续性动画（§8.7）。
- **影响**：`ConclusionCard` 点「证据」→ `openEvidence` 打开抽屉；点「核验」→ `openVerify` 打开核验面板。

---

## Phase 5 DoD 验收对照

| plan §8/§9 DoD | 对应实现 | 状态 |
|---|---|---|
| 状态机 S0–S9 + 折叠规则 | `useStore.ts` `setPhase` + `styles.css` `.main.left-collapsed` / `.main.right-collapsed` | ✅ |
| 证据链四 TAB + 原始 JSON | `EvidenceDrawer.tsx` | ✅ |
| 采信徽章 5 态 | `AcceptanceBadge.tsx` | ✅ |
| 核验面板 K 线 + Canvas 标注 | `VerificationPanel.tsx` | ✅ |
| 演示 SSE 兜底（无后端可运行） | `demoSse.ts` + `App.tsx` `__kagentDemo` | ✅ |
| 构建/类型检查全绿 | `npm run build` / `npm run typecheck` | ✅ |
| dev server 正常运行 | `npm run dev`（http://localhost:5173，HTTP 200） | ✅ |

测试套件：构建与类型检查（`tsc -b && vite build`）通过；Playwright smoke-test（`frontend/smoke-test.mjs`）实测全状态机渲染、0 页错误（仅 `/sse` 无后端 500 为预期）、图表 0ms 打开满足 500ms DoD。

---

# Phase 7（UI v2）：判断挂起台与真实数据接入

## D7-01 UI v2 重排：判断挂起台升为视觉中心

- **背景**：plan §8 的九态布局把注意力平均分配，结论卡与证据卡同层，用户第一眼看到的不是「判断 + 确定性 + 何时可能错」。
- **决策**：主舞台首屏固定为「判断挂起台」（2×2 判断卡），市场脉冲与验证清单下移；左栏保留 L1/L2/L3 观察池，右栏为团队讨论 + 风控裁决。规范见 `docs/ui-v2-spec.md`。
- **理由**：需求是「像量化新人一样看专业团队讨论」——先给判断、再给证据、最后给图，符合新人从结论追到依据的阅读路径；同时保留 plan §8 的三栏/状态条/时间轴骨架。
- **影响**：`frontend/src/App.tsx` 重写；删除 S0–S9 专用 Stage 组件与演示数据（`demoData.ts` / `demoSse.ts` / `contract.ts`），改为真实 `/api/v2` 数据驱动。

## D7-02 判断结论强制「挂起」+ 置信度可复算

- **背景**：LLM 可以给出「抱团科技 / 偏热回调 / 流动性扩张」等判断，但 plan §0 要求 LLM 不决定结构、不做阈值比较；结论必须可证伪。
- **决策**：判断卡状态固定从 `SUSPENDED` 起步，`confidence = Σ(权重 × 归一分)`，clamp `[0.30, 0.90]`；同公式在最近 6 个交易日重算得到历史曲线；结构类型仍由 `classify_structure` 规则判定，两者在 UI 上分开呈现（规则条 vs 判断卡）。
- **理由**：置信度必须有算式、能随证据变化；上限 0.90 表达「未验证不采信」；历史点用同一公式避免「拍脑袋画曲线」。
- **影响**：`kagent/live/judgements.py`（`_card_confidence` / `_history` / `breakdown`）；UI 显示 `delta`、上一日数值与「打分分解」。

## D7-03 WHEN / WHY / HOW 三联证据

- **背景**：需求要求判断「给出 when why how 证据」，而不只是结论。
- **决策**：每张判断卡固定三列：`when`（触发时点 + 触发条件 + 细节）、`why`（带数字的推理与字段引用）、`how`（验证方法 + 阈值来源 + 口径说明）；完整字段级证据进抽屉「自动输入」TAB。
- **理由**：三列分别回答「什么时候发现的 / 凭什么判断 / 怎么证明我错了」，与 plan §7.1 `input_refs + reasoning_chain + rules_hit` 对齐。
- **影响**：`Judgement.when/why/how` 契约；抽屉四 TAB 复用同一数据。

## D7-04 关注弹窗：自动弹出 + 二次确认留痕

- **背景**：需求要求「需要关注的标的出现时弹窗，允许点击去看 K 线和分时，用户可结合 Agent 判断与图表二次确认」。
- **决策**：首屏 1.4s 自动弹出最高优先级 `need_confirm` 告警（每会话一次，`Esc`/关闭可退出）；弹窗左列判断 + 理由 + 二次确认输入，右列 K 线/分时/筹码概览；按钮直达核验面板对应 TAB；采纳/存疑/忽略写 `POST /api/v2/decision`。
- **理由**：发现路径从「用户自己找」变成「系统推到眼前但仍需人工确认」；留痕满足 plan §4 人工决策记录要求；不产生交易指令。
- **影响**：`AttentionModal.tsx`、`useStore.decide`、`kagent/live/api.py` `/decision`。

## D7-05 筹码分布：派生算法与白盒标注

- **背景**：plan §3.2 未定义筹码分布；需求明确要求「筹码分布」。
- **决策**：`kagent/live/chips.py` 用「换手衰减 + 三角核」：每日新增筹码 = 当日换手率，价格上以均价为峰做三角分布，历史筹码按 `(1-换手)` 衰减；输出价格分箱、平均成本、获利盘比例、90% 成本区间、筹码峰，并标 `derived=true` + `method` 文案。价格轴用对数刻度。
- **理由**：券商筹码分布为私有算法，自建只能近似；必须标明派生口径，避免被当成原始数据（plan §3.3 对炸板率的同款处理）。
- **影响**：`/api/v2/stock/{code}` 返回 `chip`；核验面板「筹码分布」TAB 与关注弹窗筹码概览共用。

## D7-06 数据源：opentdx 直连 + 磁盘缓存降级

- **背景**：MCP local server 与本地 opentdx 同源；实测首次连接首个请求可能返回 `None`（窗口限流/握手未完成）。
- **决策**：`LiveMarketService` 建连后先做一次廉价握手调用；所有关键取数走 `_retry(validate=...)`；全 A 成员 <1000 行视为失败；失败读 `data/cache/live/*.json` 并标 `degraded`；TTL 45s。
- **理由**：首屏不能因一次抖动变空；降级必须可见且不得触发交易（plan §3.4）。
- **影响**：`kagent/live/service.py`；前端状态条显示 `opentdx / 降级缓存` 与取数时间。

## D7-07 删除演示数据，全部真实数据驱动

- **背景**：v1 前端在无后端时跑 `demoSse` 演示流，验收容易「看着对但数据是假的」。
- **决策**：删除 `demoData.ts` / `demoSse.ts` / `sseClient.ts` / `contract.ts` 与 S0–S9 演示 Stage；前端只认 `/api/v2/bootstrap`，失败显示明确错误与「重试」，不注入假数据。
- **理由**：本轮要求「使用 MCP 真实测试」；保留演示流会让真实性问题被掩盖。
- **影响**：`tests/test_live_v2.py` 用真实盘面数值构造 stub，锁住契约；UI 截图全部来自 2026-11-27 实盘。

## D7-08 图表工程细节（分时时间轴 / 成交量副图 / 归因 logo）

- **背景**：lightweight-charts 的时间轴按 **UTC** 渲染；成交量用 overlay priceScale 会把自己的刻度画到价格轴上（出现 `0.00` / `20000.00` 干扰标签）；默认的 TradingView 归因 logo 在深色 2x 截图里会渲染成乱码文字块。
- **决策**：
  1. 分时时间戳用 `Date.UTC(y, m-1, d, hh, mm)` 构造「墙上时间」，不再对 `Date` 调 `setMinutes(570+i)`（绝对值会被当成分钟数滚进小时，09:30 变 18:30）；
  2. 价格与成交量拆成**两个堆叠 chart**（288px + 62px），通过 `subscribeVisibleLogicalRangeChange` 双向同步逻辑区间，成交量轴单独显示并格式化为 `1.2万`；
  3. `layout.attributionLogo = false`（本地学习用途），并去掉 overlay scale。
- **理由**：一张干净的图比「能画出来」重要；UTC/分钟滚动的坑会把整条时间轴画错，必须在代码里留注释。
- **影响**：`VerificationPanel.tsx` `ChartBox`；截图 `docs/ui-shots/04-verify-intraday.png`、`05-verify-daily.png`。

## D7-09 LLM 接口可插拔（换模型只改环境变量）

- **背景**：v2 的判断卡叙述当时写死为规则模板（`narrative_source="template"`），`LLMClient` 只支持 pi-ai 网关；用户要「换接口」时无处可改。
- **决策**：
  1. 新增 `kagent/llm/providers.py`：`OpenAICompatibleProvider`（任何 `/chat/completions`）、`GatewayProvider`（沿用 SSE）、`OfflineProvider`（明确失败，不伪造输出），工厂 `build_provider()` 按 `LLM_PROVIDER=openai|gateway|offline|auto` 选择；
  2. 新增 `kagent/live/narrator.py`：事实表 + 模板卡 → 一次调用改写 5 个文本字段 → JSON 结构/id/长度/禁止词/**数字白名单**五道校验 → 失败保留模板并把 `reason` 写进卡片；
  3. 叙述与行情解耦：`/bootstrap` 先返回模板（首屏不等待模型），后台线程生成后替换缓存；每个 `as_of` 只算一次，失败冷却 5 分钟；
  4. 新增 `GET /api/v2/narrative`（provider/model/缓存/失败原因/env 开关），UI 状态条显示「叙述 模板 / 模型名」，判断卡加 `LLM`/`模板` 徽章，证据抽屉显示 provider、prompt 版本、耗时与降级原因。
- **理由**：换模型是运维动作，不该改代码；但「LLM 只改措辞」的边界必须用**数字白名单**兜住——否则换一个爱编数字的模型就会污染判断卡。
- **影响**：`kagent/config.py`（`llm_provider/llm_base_url/llm_api_key/llm_model/...`）、`kagent/live/api.py`、`judgements.apply_narrative_fields`、前端 `JudgementCard`/`EvidenceDrawer`/`StatusBar`/`useStore`；测试 `tests/test_llm_switch.py` 16 例；文档 `docs/llm-switch.md`；自带 `scripts/mock_llm_server.py` 可在无 key 情况下验证整条链路。

## D7-10 UI 模型接入（热切换，像 DSH 的设置页）

- **背景**：上一轮换模型只能改环境变量 + 重启；用户要求在 UI 里换。
- **决策**：
  1. 新增 `kagent/llm/settings_store.py`：运行时覆盖层（`data/settings/llm.json`），优先级 **UI 配置 > 环境变量 > 默认**；读接口只回掩码 key，空 key 提交表示「保持不变」，`clear_api_key` 显式清空；
  2. 新增 `/api/v2/llm/config|test|reset|regenerate`：保存后 `reset_narrator()` + 清空叙述/ bootstrap 缓存 → 热切换；`test` 用表单（未保存）发 16 token 请求；
  3. 前端 `LlmSettings.tsx`：服务商预设（11 个）/ base_url / key（掩码占位）/ 模型 datalist / 高级参数（温度、超时、输出上限）/ 测试连接回显 / 恢复默认 / 保存并应用；`Ctrl+,` 打开；
  4. 状态条「叙述 …⚙」一键进入；保存后 1.2s 重新拉 bootstrap，25s 轮询拿到新叙述。
- **理由**：换模型是配置动作，应该像 DSH 一样「选服务商 → 填 key → 测试 → 保存」，而不是改 env 重启；但 key 不能明文回显、不能写进仓库（`data/settings/` 已 gitignore）。
- **影响**：`tests/test_llm_settings.py` 13 例（合并校验/掩码/清空/重置/API 400/测试成功与失败）；文档 `docs/llm-switch.md` §1.5 与截图 `ui-shots/13~15`；全量 369 passed。

## D7-11 行动台：从「看什么」到「买什么/什么价/买多少/何时卖」

- **背景**：判断挂起台只回答市场结构，用户真正的问题是「这个时段该看什么、买哪只、什么价、买多少、什么时候卖」。没有持仓就没有卖出侧，等于只看了一半。
- **决策**：
  1. `kagent/live/action.py`：5 个时段（竞价/开盘/盘中/尾盘/收盘）的「看什么（带阈值）/做什么（if-then）/不做什么/缺什么」；标的计划用**可复算**公式——买点=次日竞价 0~+3%、止损=`max(买点−1.5ATR, 买点×0.92)`（风险封顶 8%）、目标=T1 2R / T2 3R、仓位=`min(20%, 1%÷止损幅度)`、盈亏比=RR；持仓给出止损位、减半/清仓动作；
  2. `kagent/live/holdings_store.py` + `/api/v2/holdings`：本地手工录入持仓（`data/settings/holdings.json`，gitignore），只算卖出侧，不同步券商；
  3. `/api/v2/action` 聚合上述内容（30s 缓存），前端 `ActionDesk` 放在主舞台最上方；
  4. 所有「缺数据」显式列出（竞价 tick、炸板率、异动计数、账户资金、成交回单），不假装实时。
- **理由**：判断可以挂起，但计划必须可执行、可证伪、可复算；宁可标「缺实时」，也不能给一个看起来精确的假价位。
- **影响**：`tests/test_action.py` 15 例（止损/目标/仓位边界、涨停/过热/背离三种立场、持仓三种动作、时段结构、存储校验、API）；全量 384 passed；截图 `ui-shots/16~17`；文档 `docs/ui-v2-spec.md` §5.5。

## D7-12 竞价面板：用本地模型 ornith 生成核心模块，人做复核与集成

- **背景**：行动台的「竞价」时段此前只有文字 if-then，没有实时读数。opentdx 有 `stock_auction`（9:15–9:25 序列）与 `stock_board_members`（open/pre_close），足以算出「板块高开家数」「龙头竞价量价」「做 T 偏离」。
- **做法**：
  1. 用 `scripts/ornith_ask.py` 指挥本地 llama.cpp 模型 **ornith**（Q4_K_M, 35B, 127.0.0.1:11232）生成 `kagent/live/auction.py`：给出函数签名、返回字段、容错要求；模型 96s 首轮空输出（把 token 全用在 `reasoning_content`），加 `chat_template_kwargs.enable_thinking=false` 后 60s 产出 280 行；
  2. 人工复核：逻辑正确（趋势/高开比/量能比/40 点抽样），补 `auction_verdict` 四档结论；
  3. 集成：`service.auction()` / `board_members()` / `breadth.open_*` + `/api/v2/auction` + 前端 `AuctionPanel`；
  4. 用 10 个「正常/空/脏数据」用例把模型生成代码钉住（`tests/test_auction.py`）。
- **理由**：本地模型适合「输入输出明确、无外部依赖的纯函数」；涉及交易语义的结论（四档 verdict）由人写，模型只做计算。生成代码必须过测试才能进主干。
- **影响**：竞价时段读数从「待采集」变为真实值（板块 81.2%、龙头 +1.11%、全市场 61.5%）；结论「板块达标但龙头溢价不足 → 半仓试错」；做 T 偏离 +9.37%/0.80x → 反 T。全量 394 passed。

## D7-13 盘中实时告警：纯函数评估 + SSE 推送

- **背景**：计划里写了「跌破止损就走」，但没人盯盘时这句话等于没有；需要让阈值自己触发。
- **决策**：
  1. `kagent/live/monitor.py`：`evaluate()` 纯函数（持仓破止损/破 MA20、做 T 偏离、宽度崩塌、指数回撤），`AlertHub` 做 30 分钟去重 + 60 条环形缓冲；
  2. `/api/v2/stream` SSE（2s 轮询 / 15s 心跳），`/api/v2/alerts/live?since=` 支持增量拉取；`/monitor/check` 手动跑一次，`/monitor/simulate` 绕过去重做链路演示；
  3. 前端 EventSource：`danger` 自动弹关注弹窗（含 K 线/分时/筹码），`warn` 顶部 toast + 🔔 计数；状态条「检查告警」按钮；
  4. 只提示、不自动下单；采纳/忽略仍走 `/api/v2/decision` 留痕。
- **理由**：告警必须可解释（每条 why 引用止损位/偏离/量能）且不轰炸（30 分钟去重）；交易时段才评估，收盘后可手动。
- **影响**：`tests/test_monitor.py` 11 例（6 条规则、去重、环形缓冲、API）；全量 405 passed；截图 `ui-shots/21-live-alert.png`。当前数据触发的真实告警是「中际旭创 分时偏离 +9.37%、量能 0.80x → 反 T」。

## D7-14 涨停池落库 / 成交回单 / T+1-T+2 演进

- **背景**：竞价面板还缺「昨日涨停溢价」「竞价量比」；计划执行后没有偏差核对；计划只到 T+1。
- **决策**：
  1. `kagent/live/pool_store.py`：每交易日落 `limit_up_<date>.json` / `auction_<date>.json`（幂等、gitignore），
     `premium()` 用昨日池 × 今日 open/pre_close 算开盘溢价；竞价量比 = 今日 9:25 matched ÷ 昨日 matched。
     首个交易日无历史 → 返回 None，UI 显示「待下一交易日」，不造假；
  2. `kagent/live/fills.py`（**本地模型 ornith 生成 + 人工复核**）+ `fills_store.py` + `deviation.py`：
     CSV 解析（中英文表头/无表头/BOM/全角/千分位）、去重落库、逐笔偏差（预案外/追高/买在止损下/无持仓卖出/计划未执行）；
  3. `action.build_action` 接收 fills，给每张计划加 `execution{status,fills_n,avg_price}` 与 `t1/t2` 演进文本；
     持仓同样带 T+1/T+2；
  4. UI：行动台新增「成交回单」区块（粘贴→预览→导入→偏差表）与计划卡上的已执行徽章 + T+1/T+2 两行。
- **理由**：偏差必须引用计划里已公示的价位，不能事后编标准；T+2 是条件文本而非预测，执行/未执行走不同分支。
- **影响**：`tests/test_pool_store.py` 4 例、`tests/test_fills.py` 13 例、`test_action` +1 例；全量 **423 passed**；截图 `ui-shots/22-fills.png`。

## D7-15 数据脉冲：分时段自动刷新，LLM 频率与行情频率解耦

- **背景**：用户要求「数据自动更新、实时监控，但注意 LLM 调用频率」。此前刷新是**请求驱动**的：前端 25s 轮询 `/judgements`，行动台/竞价面板只在页面加载时拉一次，后台 AlertHub 固定 60s——没人打开页面时数据不更新，行动台盘中也不会自己变新；LLM 侧失败后固定 5 分钟无限重试（坏 key 会整天每 5 分钟打一次接口）。
- **决策**（三层频率，从高到低）：
  1. **行情脉冲**（`kagent/live/pulse.py`）：后台线程按分时段节奏驱动——竞价 20s、开盘验证 30s、盘中/做T 45s、收盘日志 120s、盘后 600s；每次脉冲 = 刷新快照/个股/竞价缓存（`service.py` TTL 同步分时段：快照 30/45s、个股 45s、竞价 15s、板块成分 60s）→ 预热行动台/竞价面板 → 纯规则告警评估。**脉冲永远不调 LLM**；
  2. **SSE 通知**：脉冲完成后 `/api/v2/stream` 推 `type=pulse` 轻量事件（seq/phase/collected_at），前端收到后节流（≥10s）拉取 REST 缓存，替代多定时器重复取数；前端 25s 轮询降为兜底（盘后自动放缓到 120s）；状态条交易时段显示「自动刷新」呼吸灯；
  3. **LLM 叙述限频**：每交易日一次（`as_of` 缓存，已有）+ 失败**指数退避**（300s→600s→1800s，连续 3 次失败当天停止自动重试，人工 `/llm/regenerate` 或次日重置）+ 调用侧**限流器**（`narrator.py`：任意两次调用最小间隔 60s、日预算 40 次，被限流不触网直接降级模板）。`GET /api/v2/narrative` 暴露退避状态、限流器计数与策略（白盒）。
- **理由**：实时监控的成本应该落在 opentdx 取数与纯规则计算上；LLM 只做叙述，其频率必须与行情刷新完全解耦且有硬性预算，否则「实时」会变成「实时烧钱/实时触发限流」。opentdx 有窗口限流，脉冲节奏不能快于数据源承受能力（全 A 快照构建 2–3s、约 30 次调用，45s 节奏占空比 ~7%）。
- **影响**：`kagent/live/pulse.py`（新）、`service.py`（分时段 TTL）、`api.py`（`_run_monitor`→脉冲、`/pulse` 端点、SSE pulse 事件、叙述退避）、`narrator.py`（限流器）、`config.py`（`llm_narrator_min_interval_s` / `llm_narrator_daily_budget`）；前端 `App.tsx`（SSE pulse + 分时段轮询）、`StatusBar.tsx`；`tests/test_t1_pulse.py`（脉冲节奏 + 限流器 4 例）。

## D7-16 分板交易阈值：溢价被吃线 / 止损 / 做 T 偏离不再一刀切

- **背景**：用户复核发现「无论创业板还是主板，都用竞价高开 5% 认定溢价被吃」。5% 对 10cm 主板是半程线，对 20cm 创业板/科创板只是 1/4 行程——一刀切会把创业板的正常溢价误判为「被吃」，同时主板的涨停判定（旧 `_stance` 写死 `chg≥19`）也会漏判 10% 涨停。
- **决策**：`kagent/data/limit_rules.py` 新增分板阈值表（单位 %，ST 优先于代码分板，与涨跌停判定同一优先级），全部为**默认值**，可被语义记忆覆盖（阈值变更仍需人工确认，plan §0 硬边界 5）：

  | 表 | 主板 | ST | 创业板 | 科创板 | 北交所 | 用途 |
  |---|---|---|---|---|---|---|
  | `CHASE_OPEN_MAX_PCT` | 5 | 2.5 | 8 | 8 | 12 | 竞价高开超过 → 溢价被吃，不追/停止建仓 |
  | `COST_STOP_PCT` | 6 | 4 | 9 | 9 | 12 | 持仓止损地板（成本 −x%） |
  | `MAX_STOP_PCT` | 8 | 6 | 12 | 12 | 15 | 计划止损幅度封顶（定仓用） |
  | `T_DEV_PCT` | 5 | 3 | 7 | 7 | 8 | 做 T 分时偏离告警阈值 |
  | `TRAIL_PROFIT_PCT` | 15 | 10 | 20 | 20 | 25 | 浮盈达标后止损上移成本 |

  锚定逻辑：主板沿用既有经验值；20cm/30cm 板按涨停幅 ~40% 放宽（高开 8%/12%），止损/做 T 同比例放宽，仓位公式（风险 1% ÷ 止损幅度）会自动随更宽的止损缩小仓位，风险预算不变。
- **落点**：`action.py`（计划 `chase_max`/`board` 字段、买点触发与证伪文案、止损封顶、持仓止损地板、浮盈上移线、时段清单文案、`_stance` 改用 `is_limit_up` 分板判涨停）；`monitor.py`（持仓止损与做 T 偏离告警分板）；`auction.py`（`auction_verdict` 新增 `chase_max` 参数与「高开超限 → no（停止追高/停止建仓）」档，`intraday_t` 新增 `dev_th` 参数）；`api.py`（竞价面板逐龙头给 `chase_max`/`over_ceil`，持仓做 T 提示阈值 = 告警阈值 ×0.6：主板 3%、创业板 4.2%）。
- **理由**：同一笔「高开 6%」，在主板该放弃（溢价吃掉 60% 行程），在创业板仍是正常接力区间（30% 行程）；阈值必须跟着涨跌幅制度走，而不是跟着习惯走。
- **影响**：`tests/test_limit_rules.py`（分板阈值表 4 例）、`test_action.py`（创业板 8%/主板 5% 文案、主板 +9.9% 判涨停、止损边界）、`test_auction.py`（超限 → no 档）、`test_monitor.py`（同 +6.2% 偏离创业板不触发/主板触发、−9% 止损地板）。

## D7-17 T+1 门控：卖出信号先回答「到底建没建仓、哪天建的」

- **背景**：用户核验 T+1 规则是否被注意：给出买入建议后出现卖出信号时，系统此前只有「有当日回单/无当日回单」两分支，不区分**当日建仓（T+1 锁定，今日根本卖不掉）**与 **T-1 建仓（今日可卖）**，也不会在未建仓时明确喊停。
- **决策**：新增 `kagent/live/t1.py`（纯函数）：
  1. `position_state(code, as_of, holdings, fills)` 四态判定：`none`（未建仓）/ `today`（当日建仓，T+1 锁定）/ `earlier`（T-1 及更早，今日可卖）/ `unknown`（有持仓但无日期线索）。来源优先级：`holdings.bought_at` > 当日买入回单 > 历史买入回单；日期非法/录在未来 → 保守按当日建仓；
  2. `sell_gate(kind, pos)` 把卖出信号门控成结论 + 行动清单：**未建仓 → 「停止建仓」**（计划作废、撤单、不接飞刀）；**当日建仓 → 「被骗」danger**（今日卖不掉、不补仓不做 T、规划次日开盘出场、记执行偏差）；**T-1 建仓 → 今日可卖**（止损直接离场；未到止损且偏离达标可反 T，当日了结、≤1/3 仓）；**unknown → 按可卖处理但提示补录**；
  3. 接线：持仓录入增加 `bought_at`（`holdings_store` 校验 YYYY-MM-DD，改成本/股数不传日期时**保留旧日期**，避免 T+1 依据被静默清掉）；`monitor.evaluate` 新增 `plans/fills/as_of` 入参——持仓告警全部带 `t1` 门控块，**当日建仓破止损改发 `T1_TRAP`（被骗）而非普通 `HOLDING_STOP`**，做 T 建议对当日建仓降级为 info（没有可卖底仓）；计划标的（未持仓）盘中出现卖出信号（高开超分板溢价被吃线 / 跌破计划止损）时按建仓状态分流：未建仓 → `PLAN_CHASE_OFF`/`PLAN_STOP`（停止建仓），当日建仓 → `T1_TRAP`；
  4. `action.py` 的 `t1/t2` 演进文本从两分支改为**四分支**（none/today/earlier/unknown），计划与持仓卡带 `position` 状态；UI：计划卡/持仓卡显示建仓状态徽章，关注弹窗显示「T+1 校验」块（今日可卖/不可卖 + 行动清单），持仓表单增加「建仓日」输入。
- **理由**：T+1 是 A 股硬规则——同一条「跌破止损」，对未建仓者是「别买」，对当日建仓者是「你被骗了且今天跑不掉」，对 T-1 建仓者才是「卖出/做 T」。不区分状态的卖出提示会给出**无法执行**的建议。
- **影响**：`kagent/live/t1.py`（新）、`holdings_store.py`、`monitor.py`、`action.py`、`api.py`（HoldingBody.bought_at）、前端 `types.ts`/`ActionDesk.tsx`/`AttentionModal.tsx`/`api.ts`/`useStore.ts`；`tests/test_t1_pulse.py`（position_state 5 例 + sell_gate 4 例）、`test_monitor.py`（T1_TRAP/PLAN_CHASE_OFF/PLAN_STOP/去重 6 例）、`test_action.py`（四分支 + bought_at 持久化 2 例）。

## D7-18 盘中「数据不更新 / Agent 不主动」的根因与修复

- **现象**（11-30 盘中）：指数/宽度/量能停在打开页面那一刻；行动台/竞价面板不自己变；讨论流永远是 15:02–15:40 那 8 条；只有手动「重新取数」才动。
- **根因**（5 条，按影响排序）：
  1. **后台跑的仍是旧进程**：`/api/v2/pulse` 直接 404。前一晚 21:46 启动的进程早于脉冲/消息代码，SSE 收不到 `pulse`，前端只剩 25s 的判断卡轮询；
  2. **前端脉冲只刷了判断卡/行动台/竞价**，没有刷 `market`（指数/宽度/量能/观察池）——这是「数据不更新」的直接原因；
  3. 兜底轮询也只调 `/judgements`，全量 bootstrap 只在首屏取一次；
  4. **Agent 只在「有持仓」或「宽度极端」时说话**：计划买点到达、赚钱效应扩散/退潮都没有规则；告警只弹窗，不进入讨论流，看起来像没人值班；
  5. 午休（11:30–13:00）仍按盘中 45s 刷新；快照 TTL 45s 对盯盘偏慢。
- **修复**：
  1. 新增 `GET /api/v2/market` 轻量行情切片（交易时段 8s 缓存），前端 `refreshMarket()` 合并 `market/watchlist/phase/risk/pulse`；**pulse 事件到达即刷新**（节流 8s），并有 15s（盘中）/60s（盘后）兜底轮询 + `visibilitychange` 补帧；
  2. 快照/脉冲节奏对齐「至少 30s 一次」：竞价 20s、开盘 30s、盘中/做T 30s、午休 180s；`market_open_now()` 区分午休；状态条显示「数据 Xs 前」+ 脉冲间隔/seq，超时变黄；
  3. `monitor.evaluate` 新增 `BREADTH_SURGE` / `BREADTH_DECAY`（今日涨停 ÷ 昨日涨停池 ≥1.3 / ≤0.6）与 `PLAN_ENTRY`（价格进入买点区间）；告警按 kind 映射到 Review/Plan/Risk/TTrading/Sentinel 五个 Agent，生成讨论流消息，SSE 推 `type=message`，`GET /api/v2/messages` 供重连补齐；
  4. 讨论流时间改为 phase-aware：盘中从当前时间回推（11:16–11:58），收盘后 15:05–15:40，不再出现「盘中显示未来时间」。
- **验证**：`tests/test_freshness.py` 10 例（午休节奏、`/market`、告警→消息、扩散/退潮、买点触发）；全量 **460 passed**；实测 11:57 状态条「数据 26s 前」、phase「午间休市」、模拟告警后讨论流 8→9 条（TTradingAgent）；截图 `ui-shots/24-live-refresh.png`。
- **注意**：改完后必须**重启后端进程**，否则页面仍会连到旧代码（本次即由此踩坑）。

## D7-19 每阶段 LLM 分析 + 1 秒逐笔层（快慢双层）

- **需求**：LLM 每日一次不够，至少要覆盖每个阶段且按职责分频；竞价/盘中数据提高到每秒。
- **为什么不是「全 A 每秒」**：一次全 A 快照 ≈1.3s、约 30 次 opentdx 调用，1s 节奏会把数据源打满；宽度/涨停统计本身不需要 1s 粒度。因此拆成**快慢双层**：
  1. **慢层**（`service.market_snapshot`，竞价 20s / 开盘·盘中·做T 30s / 午休 180s）：全 A 宽度、涨停、板块、龙头榜；
  2. **快层**（`kagent/live/fast.py`，交易时段 1s，午休/盘后 5s）：6 个指数 + 龙头 + 持仓报价，竞价窗口每 2s 拉 9:15 序列。快层用**独立 TdxClient**，且只读 `snapshot_peek()`（不触发全 A 构建），避免 1s 请求被 1.3s 的慢层阻塞。
- **分阶段分析**（`kagent/live/analyst.py`）：

  | 阶段 | Agent | 最小间隔 | 说明 |
  |---|---|---|---|
  | 竞价 | AuctionAgent | 45s | 高开家数、龙头溢价、量比 |
  | 开盘 | Open30Agent | 90s | 量能、封板、涨停梯队 |
  | 盘中 | IntradaySentinel | 180s | 宽度、量能、主线、大小盘价差 |
  | 尾盘 | TTradingAgent | 180s | 持仓浮盈/偏离、留不留 |
  | 收盘 | JournalAgent | 600s | 结构、涨停跌停、明日预案 |
  | 盘后 | ReviewAgent | 3600s | 复盘结论 |

  每次输出 `headline/view/confidence/evidence/falsify`；LLM 可用则调用（JSON + 数字白名单 + 禁止词校验，失败回退模板），日预算 120 次（`ANALYST_DAILY_BUDGET`）；结果写入讨论流（`PA-*` 消息）并经 SSE `type=analysis` 推送。
- **UI**：状态条新增「逐笔 1s/5s + Xs 前」；右栏顶部新增「阶段分析卡」（阶段/Agent/时间/来源 LLM·模板/置信度/证据/证伪 + 手动刷新 ↻）；逐笔报价合并进指数卡与龙头列表（1s 跳动），宽度仍按慢层 30s。
- **验证**：`tests/test_fast_analysis.py` 11 例（快层构建/循环、6 阶段模板、限频、LLM 接受与两类拒绝、API）；全量 **471 passed**；实测 12:10 午休 tick `interval_s=1.0 / effective_s=5.0`、seq 2→4/6s、阶段分析 12:10:18 生成；截图 `ui-shots/25-tick-analysis.png`。
- **重启**：换代码后必须重启后端（`python run_backend.py 8000`），否则 `/tick`、`/analysis` 仍是旧进程的 404。

## D7-20 分时固定 4 小时横轴（不按数据顶格）

- **现象**：上午 11:30 打开分时，120 个点被 `fitContent` 拉满整幅宽度，视觉上像是全天走完；弹窗里的迷你分时同样被拉伸。
- **决策**：横轴固定 **240 分钟**（09:30–11:30 + 13:00–15:00，午休折叠），数据只画到当前时刻，右侧留白表示「还没走的时间」。
  1. 大图（`VerificationPanel.ChartBox`）：合成时间轴 `09:30 + 交易分钟序号`，用 **whitespace 数据**把轴补到 240 格再 `fitContent`；`tickMarkFormatter` 映射回墙上时间（11:30/13:00 双标，右端 15:00）；分时禁用缩放/拖动；
  2. 弹窗迷你图（`MiniIntraday`）：按 `slot / 240 × 宽度` 定位，并画 10:00 / 13:00 / 14:00 三条参考线；
  3. 标题旁标注 `09:30–15:00（240 分钟）`，让人知道这是固定窗口而不是数据长度。
- **踩坑**：
  - 一开始用 `setVisibleLogicalRange(0..240)`，价格图总被量图的联动回调覆盖回自动范围（量图接受了、价格图没接受）→ 改为**分时不联动**（缩放已禁用，本来不需要），并用 whitespace 补格；
  - Windows 下 Vite fs watcher 会静默失效（改了代码页面不更新，但 `hmr update` 日志正常）→ `server.watch.usePolling: true, interval: 400`。
- **验证**：截图 `ui-shots/26-intraday-fixed.png`（120 点只占左半，轴到 15:00）、`27-intraday-mini.png`；471 tests、构建与冒烟均通过。
p='docs/llm-switch.md'
s=open(p,encoding='utf-8').read()
s += '''

---

## 7. 获取可用模型（UI 一键拉取）

- **UI**：模型接入 → 「模型」输入框右侧 **获取可用模型** 按钮，调用 `POST /api/v2/llm/models`，
  按当前表单里的 `provider / base_url / api_key` 请求 `GET {base_url}/models`；
  返回结果以 chip 展示（`共 N 个可用模型，点击填入`），点一下即写入模型名。
- **API**：
  ```http
  POST /api/v2/llm/models
  {"provider":"openai","base_url":"http://127.0.0.1:11232/v1","api_key":""}
  → {"ok":true,"models":[{"id":"ornith","owned_by":"llamacpp"}],"count":1,"latency_ms":246,
     "endpoint":"http://127.0.0.1:11232/v1/models"}
  ```
  失败时 `{"ok":false,"models":[],"error":"..."}`（HTTP 仍为 200，前端原地显示错误）。
- **兼容性**：同时支持 OpenAI 的 `data[].id` 与 llama.cpp 的 `models[].name`；`gateway` 不提供该接口，
  返回「暂不支持，请手动填写」；`offline` 返回未配置提示。
- **细节**：`api_key` 留空时复用已保存的 key；拉列表**不要求先填 model**（`merge_payload(require_model=False)`）。
- **实测**：本地 llama.cpp（`http://127.0.0.1:11232/v1`）返回 `ornith`，耗时 246ms。
'''
open(p,'w',encoding='utf-8').write(s)

@'
## D7-21 模型接入支持「获取可用模型」

- **需求**：接模型时不想手输模型名，要能从服务端拉取可选列表。
- **实现**：
  1. `providers.OpenAICompatibleProvider.list_models()`：`GET {base_url}/models`，兼容 OpenAI `data[].id` 与
     llama.cpp `models[].name`，统一成 `[{id, owned_by}]` 并排序；HTTP/网络/JSON 错误统一抛 `ProviderError`；
     `GatewayProvider` 明确「不支持」，`OfflineProvider` 返回空；
  2. `POST /api/v2/llm/models`：按表单（未保存的 provider/base_url/api_key）构建临时 provider，
     `merge_payload(require_model=False)` 允许尚未选模型；返回 `models/count/latency_ms/endpoint`，失败返回 `ok:false+error`；
  3. UI：`LlmSettings` 模型行加「获取可用模型」按钮，结果以 chip 列表展示，点击填入；错误原地显示。
- **验证**：`tests/test_llm_models.py` 8 例（两种返回格式、排序、401、非 JSON、require_model、API 成功/失败/offline）；
  全量 **479 passed**；实测本地 llama.cpp 返回 `ornith`；截图 `ui-shots/28-llm-models.png`。

## D3-01 置信度校准（Area 3）：影子运行事后记录样本 + ECE before/after

- **背景**：GOVERNANCE_PLAN.md §3 要求「结构判定、诱多/诱空两类 ECE 有量化输出（before/after）」，
  样本不足时 UI 标「校准不足」而非显示高精度。`kagent/metrics/calibration.py` 的 `CalibrationStore`
  此前**从未被喂样本**（无 `.record()` 调用）→ `sufficient` 恒 False → `calibrate()` 恒返回原始值 →
  校准器是死代码；且无任何处量化 ECE before/after。
- **决策**：
  1. `CalibrationStore.calibration_ece(name)`：从已记录样本算校准前后 ECE——样本 < 2 返回 `None`；
     样本不足（< MIN_SAMPLES=30）时校准器不生效，`after == before`（**保守，不伪造改善**）；
     样本充足时 PAVA 拟合后重算，`after <= before`。
  2. **记录循环**：影子运行 `run_live`（真实数据模式）新建**内存态**校准库（`CalibrationStore()`，
     不污染持久化 `data/calibration.json`），`run_live_day` 在事后打标签后调用
     `_record_calibration_samples(res, store)`：结构判定记 `(raw_structure_confidence, label=="match")`，
     诱多/诱空记 `(0.7, label=="real")`（仅 match/mismatch 与 real/false 产生样本，unknown 无监督不记）。
  3. **原始置信度（pre-calibration）捕获**：新增 `StructureHypothesis.raw_structure_confidence` 字段，
     `review.py` 以 `result.confidence`（规则引擎输出，校准前）填充；`live_runner._extract` 抽取并写入
     `LiveDayResult.raw_structure_confidence`。诱多/诱空原始置信度提炼为
     `IntradaySentinel.TRAP_RAW_CONFIDENCE = 0.7`（原三处硬编码 0.7 改用之），影子运行据此记原始样本。
  4. **报告暴露**：`LiveReport` / `ShadowReport` 加 `calibration_ece_summary`（`structure`/`intraday`
     的 before/after + `status` 角标）并写入 `to_dict().summary.calibration`；`status()` 样本不足标
     「校准不足(需≥30样本)」。
- **理由**：铁律——LLM 不决定校准，治理指标由规则统计生成。影子运行是「只记录不执行」的样本来源，
  用**事后、不穿越**的 ground-truth 标签喂校准器，满足 plan §1.3.2 无穿越约束；内存态库保证测试隔离。
- **影响**：`StructureHypothesis` 契约新增一个可选字段（默认 0.0，fixture 不受影响）；
  `run_live` 签名新增 `calibrators` 可选参数（默认内存态库，行为向后兼容）；
  全量 **586 passed**（+8 新测：ECE before/after 量化、记录循环、校准不足角标）；
  唯一失败 `tests/test_freshness.py::test_trading_phases_and_market_ttl` 为既有、与本次无关（盘后 `_snap_ttl` 返回 300）。
- **日期**：2026-11-30


## D7-22 提交前修复：涨停误判护栏 + PLAN_ENTRY 语义收敛

- **背景**：`fix/p0-a-data` 分支未提交的 Fix #1/#2/#3/#4/#5 引入 3 例回归
  （`tests/test_monitor.py` 在 HEAD 上 20 passed，在工作区 17 passed / 3 failed）。
  打 tag 前必须让基线回绿，否则 tag 会把已知缺陷一起固化。
- **两个真实代码缺陷（非测试问题）**：
  1. **涨停误判（跨日 pre_close）**：`is_limit_up/is_limit_down` 只要拿到
     `pre_close`+`close` 就纯按价格判涨停。当两者不同源（回放/合成/跨日缓存，
     典型是 pre_close 停留在更早的低价）时，「昨日涨停、今日回落」会被算成今日涨停，
     进而让 `Fix #2` 的「已涨停→告警降级静默」把正常的 MA20/做 T 告警吞掉。
     - **修复**：加一致性护栏 `_PCT_GUARD = 1.0`——价格口径说涨停、但涨幅比涨停阈值
       **低超过 1 个百分点**时判未涨停（以涨幅为准）。取 1 个百分点是为不误伤
       「涨幅 9.7% 但成交价正好落在涨停价 10.98」这类正常四舍五入差，该场景仍以价格为真值。
  2. **PLAN_ENTRY 误报**：`Fix #3` 把建仓提示放宽成「未建仓 + 未触发卖出信号 + 价格在止损之上」，
       导致「已过买点、价格贴着止损」也推建仓提示，与计划执行口径不符。
     - **修复（按用户 2026-12-01 决策）**：收敛为**只在价格落入 `entry.zone` 内**才发；
       计划未给区间时无「到买点」依据，一律不发。
- **测试夹具修正**：`tests/test_action.py::make_stock` 的 `chg` 默认 19.98 且不随 `close` 变化，
  任何 `close` 都会被夹具算成创业板涨停，掩盖了上述真实缺陷。改为 `chg` 由
  `close/pre_close` 反推自洽，并允许显式传 `pre_close`；需要「非涨停」形态的用例
  显式传 `chg=1.5`。
- **新增回归测试（+4）**：`test_stale_pre_close_not_limit_up` / `test_stale_pre_close_not_limit_down`
  / `test_small_pct_gap_still_trusts_price` / `test_plan_entry_only_inside_zone`。
- **影响**：全量 **763 passed**（0 failed，修复前 756 passed + 3 failed）；前端 `tsc -b && vite build` 全绿。
- **日期**：2026-12-01

## D7-23 判断引擎方向敏感（A1）+ 结构判定补退潮档（A2）

- **背景**：用 2026-12-01 13:23 实测数据代入 `judgements.py` 的公式，发现引擎对
  「科技暴跌日」的判断与盘面完全相反——J1 输出 `stance=ATTACK`、标题「主线抱团」、
  置信度 0.30；而当天科创50 −4.17%、创业板 −3.16%、光模块三巨头主力净流出近 50 亿。
  根因不在 LLM，而在**打分函数与文案结构本身**：
  1. `_n(x, lo, hi)` 是单向归一，输入 ≤0 一律截断到 0 → **「暴跌」与「不动」得分相同**，
     引擎没有「方向」概念；
  2. `_card_confidence` 下限钉死 0.30 → 暴跌日与温和日都拿 0.30，卡片间无区分度；
  3. J1 的 `stance="ATTACK"`、title/claim 硬编码「抱团加速」，与置信度**不联动**；
  4. `classify_structure` 四档全是宽度口径，无「高潮次日退潮」档，今天落进「混沌」兜底桶；
  5. `narrator` 被禁止改结论 + 数字白名单 → LLM 只能在这一句错话上润色。
- **A1 实现**：
  1. 新增 `_signed(x, zero_at, span)`：有符号归一，输出 −1~+1（`_n` 保留但标注为单向口径）；
  2. 新增 `_blend`（方向分合成）与 `_stance_of(direction, conf)`：**立场由方向分推导**，
     ≤−0.15→DEFEND、≥+0.15 且置信度够→ATTACK、其余 OBSERVE；
  3. `_card_confidence` 改为**置信度衡量确定性**——取 `|加权分|` 映射到 [0.30, 0.90]，
     使「暴跌」同样能得到高置信度（方向由 stance 表达），无方向的日子自然落到 0.30；
  4. J1/J2 的 title/claim/verify/falsify/confirm 全部按方向分三向分支
     （抱团·转弱·方向不明；过热·退潮·中性），J3 立场改由量能方向推导，
     J4 标题按大小盘价差三向分支（旧版把「小盘占优」写死）。
- **A2 实现**：`classify_structure` 新增两个可选参数 `tech_chg` / `prev_limit_up`，
  并加两档（均排在「撤退」之前）：
  - `高潮退潮`：昨日涨停 ≥150 + 今日跌停 ≥10 + 科技强度 ≤−2%；
  - `高位杀跌`：科技强度 ≤−3% + 跌停 ≥20。
  `build_snapshot` 传入 `0.6×科创50+0.4×创业板` 与 `pool_store.prev_limit_up` 的家数；
  取数失败时两者为 `None`，自动退回旧口径（完全向后兼容）。
- **效果（2026-12-01 实测数据）**：

  | 卡 | 改造前 | 改造后 |
  |---|---|---|
  | J1 | 主线抱团 · ATTACK · 0.30 | 主线转弱：高标分化 · DEFEND · 0.54 |
  | J2 | 情绪高潮 · DEFEND · 0.30 | 情绪退潮中，反弹易夭折 · DEFEND · 0.63 |
  | J3 | 0.30（与前两张无法区分） | 流动性收缩 · DEFEND · 0.59 |
  | J4 | 小盘弹性 > 权重（写死） | 权重抗跌 > 小盘 · OBSERVE · 0.53 |
  | 结构 | 混沌 | **高潮退潮** |

- **测试**：新增 8 例（`_signed` 方向保留、`_stance_of` 三态、置信度=确定性、杀跌方向集成、
  退潮/高位杀跌两档、退潮反例、情绪高潮优先级不变）。全量 **771 passed**；前端构建全绿。
- **边界**：仍未动 plan §1.2-2「资金流不进入触发条件」；板块轮动维度（A3）、
  反向卡（A5）、RotationAnalyst（B）留待后续。
- **日期**：2026-12-01

## D7-24 ~ D7-26 板块轮动（A3）/ 资金分板块放开（A4）/ 反向卡（A5）/ 矛盾发现（B）

一次落地 A1/A2 之后剩余的四项。共同目标：让引擎能看见「资金在板块间怎么流动」，
并在规则未覆盖时仍能给出**可追溯、可证伪**的观察，同时不破坏 plan §0 的硬边界。

### D7-24 A3 板块轮动

- **问题**：`hot_concepts` 只是龙头股概念共现计数排序，**从不比较板块涨跌幅**，
  因此「地产涨 +2%、科技跌 −4%」这种结构性切换对系统完全隐形。
- **实现**：`service._build_rotation()` 按板块聚合——
  - 复用 `belong_board` 自带的 `涨停数`/`跌停数`（取大）；
  - 探针成分股（涨停/准涨停/大成交，最多 24 只）累加涨跌停计数与 `main_net`；
  - 输出 `rotation = {available, strong[], weak[], spread, switching, note}`，
    并新增**轮动卡 J-05**（`build_rotation_card`）。
- **口径白盒**：板块均涨幅是**探针成分股均涨幅**（`chg_basis="probe_mean"`），
  **不是官方板块指数**；方向上与板块指数一致，绝对幅度会偏大，已在证据行写清。
- **强弱两极不重叠**：板块 ≥6 个时取头尾各 3 个互斥板块（早期版本 `strong`/`weak`
  可能重叠，被自测抓出）。
- **降级**：板块取数失败 → `available=False`，**不生成轮动卡**，绝不猜。

### D7-25 A4 资金流「分板块聚合」放开

- **背景**：plan §1.2-2 规定「资金流只做交叉验证，不进入任何触发条件」。
  这条边界把今天最直接的机构行为证据也挡在系统外了（中际旭创 −24.5 亿 / 新易盛 −22.3 亿）。
- **决策（分级放开）**：

  | 用途 | 现状 |
  |---|---|
  | 单票主力净流入触发信号 | ❌ 继续禁止 |
  | 单票资金流进 SignalEvent | ❌ 继续禁止 |
  | **板块级**主力净流入合计作为轮动证据 | ✅ 放开 |
  | 板块级资金差作为轮动卡的方向分（权重 0.45） | ✅ 放开 |

- **理由**：单票资金流噪音大（可做假），但**一个板块内多只成分股求和**后正负相抵，
  噪音显著下降，是真实的机构行为痕迹。规则 `R_ROT_02` 写明该口径，测试
  `test_build_rotation_aggregates_sector_limits_and_flow` 锁定「只出板块和，不外泄单票」。

### D7-25 A5 反向卡

- **问题**：一张卡钉死一个结论——J1 永远叫「抱团」、永远 ATTACK，
  暴跌日只能把置信度压到下限，**却说不出相反的结论**。
- **实现**：每张卡加 `counterpart = {stance, title, confidence, rule}`，
  `confidence = 1 − 主卡置信度`（同轴互补）。
- **关键取舍**：**不额外插入卡片**。早期版本把反向卡作为独立卡片塞进列表，
  立即打挂 9 个既有用例（API 契约 / LLM 叙述骨架 / 卡数断言），
  代价远大于收益，改为「主卡 + 并列反方面」的轻量结构。
- **对立面语义不是机械取反**：J2（情绪位置）过热与退潮是同一根轴的两端，
  **两端都是 DEFEND**，所以「情绪退潮」的对立面是「情绪高潮」而非「进攻」。

### D7-26 B RotationAnalyst 矛盾发现

- **定位分工**：`judgements` 出结论（规则）→ `narrator` 只润色（禁改结论）→
  **`RotationAnalyst` 只出「观察」**，不产出结论。规则覆盖不到的新形态，
  让 LLM 有资格**指出矛盾**，但必须可追溯、可证伪。
- **三道防线**：
  1. `pattern` 只能是枚举 `ROTATION/STYLE_SHIFT/DIVERGENCE/CONTRADICTION/NONE`
     ——不允许自由文本结论，仍可在代码里穷举与回测；
  2. `evidence_refs` 必须命中事实表的**字段路径集合**（前缀匹配，可追溯）；
  3. 文本数字必须来自事实表（白名单），并过禁止词检测（防编造、防指令性用语）。
- **顺带修的校验 bug**：原数字白名单把卡片 id `J-20261127-01` 里的 `20261127`
  误判成编造数字（只剔除 `YYYY-MM-DD` 格式）。现同时剔除 8 位连写日期与卡片编号。
- **隔离性**：观察层异常/超时/限流，`bootstrap` 仍正常返回，判断卡完全不受影响
  （`test_api_observations_isolated_from_judgements` 用抛异常的桩锁定）。
- **API**：`bootstrap` 新增 `observations = {ok, items[], reason, provider, model, cached}`。

### 同时修复

- `test_freshness::test_trading_phases_and_market_ttl` 原来直接用 `datetime.now()`
  判时段，**盘后跑 CI 必然失败**（返回 300s 而断言 ≤120）。改为显式钉住时刻，
  覆盖四档（竞价 30 / 盘中 30 / 收盘 120 / 盘后 300），与运行时刻解耦。
- `api.market.tone` / `risk.tone` 未识别 A2 新增的两档，补「高潮退潮」「高位杀跌」
  → DEFEND / WARN；`analyst` 的结构置信度表补两档（0.72 / 0.74）。

### 验证（2026-12-01 实测数据端到端）

| 卡 | 输出 |
|---|---|
| J1 | 主线转弱：CPO概念、数据中心 高标分化 · DEFEND 0.54 |
| J2 | 情绪退潮中，反弹易夭折 · DEFEND 0.63 |
| J3 | 流动性收缩，降低进攻预期 · DEFEND 0.59 |
| J4 | 权重抗跌 > 小盘 · OBSERVE 0.53 |
| **J5（A3 新增）** | **板块轮动：房地产开发 ← 资金，CPO概念 → 失血 · ATTACK 0.87** |

- 全量 **795 passed**（A1/A2 后为 771，+24）；离线/在线两种 LLM 配置均全绿；
  前端 `tsc -b && vite build` 全绿（`counterpart` 已接入卡片与样式）。
- 新增测试：`tests/test_rotation.py` 17 例（三道防线 + 缓存 + 隔离），
  `test_live_v2.py` +7 例（轮动卡 / 聚合口径 / 反向卡 / 情绪轴两端防守）。
- **日期**：2026-12-01

## D7-27 ~ D7-29 盘中实时验证 / LLM 总是走模板 / 历史记忆

对应三个用户问题，均在 2026-12-02 盘中实测修复并验证。

### D7-27 盘中实时验证（原：只能次日开盘验证）

- **问题**：每张卡的 ``falsify``/``confirm`` 只是静态文本（「待采集」「2026-12-03 看三点」），
  ``build_verification`` 永远返回 ``next_trading_day``——一次验证闭环要等 ~18 小时，
  而盘中明明有全部数据。
- **实现**：新增 ``kagent/live/verify.py``
  - 证伪/确认点变成**可计算表达式**（JSON 算子树），``evaluate_check`` 在真实快照上求值；
  - 算子树支持 ``lt/lte/gt/gte/abs_gte/range/all/any/diff_gte/abs_diff_lt``；
  - 路径支持 ``a.b[0].c`` 与 ``indexes[000688].chg``（按 code 定位，不依赖数组顺序）；
  - ``VerificationEngine`` 每轮脉冲求值，命中即写徽章（CONFIRMED / FALSIFIED）；
  - 取不到值 → ``unknown``（**不误判**，绝不凭空证伪）。
- **保守判定**（避免单点噪声翻案）：
  - 证伪需**过半**证伪点命中（只有 1 条时命中 1 条即可）；
  - 确认需**全部**确认点命中；
  - **基线规则**：某张卡第一次求值只建立基线、一律保持 SUSPENDED。
    因为卡片可能是 09:31 提出、10:52 才第一次求值，若当场判死就失去"变化"的意义。
- **实测修正的三个陷阱**：
  1. ``indexes`` 是**数组**不是字典 → 加按 code 定位；
  2. ``[0]`` 被 ``"0".isdigit()`` 误判为代码 → 单独放行单个 ``0``；
  3. J4 用 ``diff_gte`` 表达"价差收敛"，语义写反（+1.40 被判成收敛）→ 新增 ``abs_diff_lt``。

### D7-28 证伪后的「原 → 因 → 新」对比

- 证伪的卡附 ``correction``：``before``（原结论）/ ``why_falsified``（每条带**实际值**）/
  ``after``（修正后结论与 Δ 置信度）。
- 「新」不是把 ``build_judgements`` 再跑一遍（标题往往不变，等于没修正），
  而是以**证伪事实为约束**重算：修正方向取该卡的 ``counterpart``，
  置信度取 ``1 − 原置信度``，claim 里带入证伪时点的真实数值。
- 实测输出：`板块轮动：数据中心 ← 资金，被动元件 → 失血 [OBSERVE 0.36]`
  → 证伪依据「数据中心主力转为净流出 −12.45 亿、被动元件跌停归零」
  → `轮动证伪：仅一日高低切换 [OBSERVE 0.64, Δ+0.280]`。

### D7-29 历史记忆参与分析

- 新增 ``kagent/live/memory_mirror.py``：``data/memory/judgement_history.jsonl``
  **只追加**记录每日判断，按主题统计采信率 / 平均置信度 / 校准偏差（样本 <5 不做结论）。
- 历史镜注入两处 prompt（叙述器 + 矛盾发现），并作为 ``/bootstrap`` 的 ``memory`` 字段暴露。
- 与 ``memory/`` 下既有的四层记忆不同：这里只服务"当前分析参考历史"，不改规则判定。

### 「配了 LLM 却总走模板」的**四个**真实根因（依次挖出）

| # | 根因 | 表现 | 修复 |
|---|---|---|---|
| 1 | 数字白名单过严 | 模型写出派生值 `17.07`（真值 17.13）被判编造 | 允许**派生值**（差/和/整数倍）放行，加**量级护栏**与**语境上限**（「涨停 9999 家」拦截） |
| 2 | 叙述缓存按 ``as_of``（交易日） | 一天只算一次，盘中数据变了也不更新 | 改为 ``as_of + 行情指纹``，并对指纹**分桶量化**（涨停每 10 家一档） |
| 3 | **``max_tokens`` 只有 900**（UI 保存的运行时配置覆盖了代码默认值） | 5 张卡的 JSON 被截断 → "输出不是 JSON" | ``MIN_OUTPUT_TOKENS=3000`` 下限 + 运行时配置改 4000；代码区分 ``provider_truncated`` |
| 4 | **``llm_request_timeout_s`` 只有 20s**，而实测生成需 15~16.4s | 贴着上限必然偶发超时 | 读超时下限 90s（连接超时仍 10s） |

- 另外修：限流从"直接拒绝"改为**等待式**（不足间隔则等待后真正调用），
  因为盘中每几分钟换一个新 key，直接拒绝会让新 key 永远排不上；
  日预算仍是硬上限。空返回（deepseek-flash 偶发）加重试 2 次并给出 ``provider_empty`` 原因。

### 验证（2026-12-02 盘中实测）

- 全量 **827 passed**（+29：``test_verify_memory.py`` 27 例 + 2 例限流语义）；
- LLM 叙述 **5/5 张卡** ``narrative_source=llm``，latency 16.4s；
- 盘中验证：J3 采信、J4 采信、J5 证伪并给出修正结论；
- 历史记忆累计 10 条，含采信与证伪记录。

- **日期**：2026-12-02

## D7-30 午间休市（11:30–13:00）降频 + 暂停 LLM

- **需求**：午休没有新成交，却仍在按盘中节奏轮询并调用 LLM，白烧预算。
- **现状（改造前）**：脉冲 180s；`session_phase()` 把午休也归为 `INTRADAY_MONITOR`，
  于是 `_maybe_analyze` 仍每 180s 跑一次阶段分析（LLM），
  `_schedule_enrich` 也会因行情指纹变化重算叙述——午休 90 分钟可白烧数次调用。
- **实现**：
  1. `service.is_lunch_break()`：统一午休判定（11:30–13:00，周末不算），所有
     "该不该刷新/调模型"的判断都走它，避免各处时点写错；
  2. `pulse.LUNCH_POLL_S = 300`：午休脉冲降到 300s（盘中 30s，慢 10 倍）；
     `poll_interval()` 中**休市判定优先于 phase**；
  3. `pulse.llm_allowed()`：午休返回 False；
  4. `api._schedule_enrich()` / `_maybe_analyze()` 入口统一受 `llm_allowed()` 保护；
     `/llm/regenerate` 传 `force=True` 绕过（用户显式要求，不该被时段挡住）；
  5. `/pulse` 与 `/market` 暴露 `lunch_break` / `llm_allowed`；状态条显示「午休 300s」
     并置灰（不再用"实时"的绿色）。
- **效果（实测 12:14–12:19）**：

  | 项 | 改造前 | 改造后 |
  |---|---|---|
  | 脉冲间隔 | 180s | **300s** |
  | 午休 LLM 调用 | 每 180s 可能一次 | **0 次** |
  | 11:30–13:00 预估 | ~6 次 | **0 次** |

  120 秒采样内 `llm_calls=0`、`pulse_seq` 保持不变，确认已停调。
- **边界**：只影响午休。竞价/开盘/盘中/收盘/盘后节奏不变；13:00 自动恢复。
- **测试**：+3 例（午休边界与周末、叙述调度被抑制、阶段分析被抑制），
  并修正 2 例依赖"当前时刻"的旧断言（现改成显式传时刻）。
  全量 **830 passed**；前端构建全绿。
- **日期**：2026-12-02

## D7-31 建仓信号与「停止建仓」对称 + 矛盾发现异步化

### 问题：只有停止建仓，看不到建仓

2026-12-02 午间实测：3 个计划标的全部落在买点区间内，但用户只感知到
「拓维信息 停止建仓」（`PLAN_CHASE_OFF`，warn 级），建仓信号几乎不可见。
排查出**三个叠加原因**：

1. **级别不对等**：`PLAN_ENTRY` 是 `info` 级（前端只弹 danger、其他仅 toast 一闪而过），
   而 `PLAN_CHASE_OFF` 是 `warn` 级——负面信号天然更显眼；
2. **高开一条否决全盘**：只要开盘 `gap > chase_max` 就 `not triggers` 直接跳过建仓判断。
   拓维信息开盘 +5.70% 超 5% 线被判「溢价被吃」，但现价 30.70 早已**回落到区间内**
   （30.55–31.62）——旧逻辑把「回踩到买点」也一并禁掉了；
3. **区间上方完全沉默**：价格高于上沿时既不发建仓也不发任何提示，用户不知道在等什么。

### 修复

- `PLAN_ENTRY` 升为 **warn** 级，标题改为「**可建仓**：{名称} 进入买点区间」，
  副标题给**首笔仓位 + 止损价**，why 里补充区间内相对位置
  （「靠近下沿，性价比较好」/「靠近上沿，注意回落风险」）；
- **高开不再一票否决**：只有当「高开超限 **且** 价格仍高于区间上沿」才走 `PLAN_CHASE_OFF`；
  若已回落到区间内，视为溢价被消化，正常给建仓信号并注明「溢价已消化」；
- 新增 `PLAN_WAIT_PULLBACK`（info）：价格高于上沿且未触发追高拦截时，
  明确提示「高于买点区间上沿，等回踩」，不再沉默；
- 顺序：追高拦截优先于「等回踩」提示（两条信息不能互相打架）；
- 去重窗口：`PLAN_ENTRY` 10 分钟、`PLAN_WAIT_PULLBACK` 30 分钟。

### 附带的严重修复：矛盾发现阻塞主流程

排查过程中发现一个**生产级缺陷**：`_observations()`（B 矛盾发现）是
**同步 LLM 调用**，却挂在 `/bootstrap` 路径上。LLM 超时 90s 时，
**整个首屏与 `/monitor/check` 一起挂起 90 秒**（实测一个测试跑了 362 秒）。

- 改为**异步**：命中缓存直接返回；未命中则起后台线程计算，本次立即返回
  `pending`，算完写缓存（保留最近 40 条），下一个脉冲自然带上；
- 效果：`tests/test_monitor.py` 从 **362s → 1.3s**，全量从 **362s → 10s**。

### 实测（2026-12-02 午间真实盘面）

```
[warn] 可建仓：拓维信息 进入买点区间 30.55–31.62
   现价 30.70 · 建议首笔 6% 仓 · 止损 28.60
   · 价格落在区间内（靠近下沿，性价比较好）
   · 开盘曾高开 +5.70% 被吃线，现已回落到买点区间（溢价已消化）
[warn] 可建仓：兴森科技 进入买点区间 33.41–34.59   现价 33.58 · 6% · 止损 31.28
[warn] 可建仓：润和软件 进入买点区间 44.75–46.32   现价 44.97 · 6% · 止损 41.78
```

三个标的全部给出可执行建仓信号（此前只有 1 条"停止建仓"）。

- **测试**：+4（建仓级别/回落可建仓/高于上沿仍拦截/等回踩提示），
  全量 **834 passed**；前端构建全绿。
- **日期**：2026-12-02

---

# Phase 8：交易策略层（从「消息全」到「知道做什么」）

## D8-01 冻结问题：12-02 那天系统给的是「买不了的买点」

### 用户原话

- 「消息足够全了，但是不能有逻辑地组合起来，无法判断我应该做什么」
- 「都是涨停票，无法买入」
- 「应该给我基于凯利公式的更科学的仓位」
- 「混沌结构到底是结构市场还是无主线的轮动，要分具体情况」

### 代码侧实测（2026-12-02 18:00 快照，`data/cache/live/market_snapshot.json`）

旧链路跑出来的结果：

```
判断卡：J1 OBSERVE 0.37 / J2 OBSERVE 0.38 / J3 OBSERVE 0.36 / J4 OBSERVE 0.43 / J5 ATTACK 0.90
行动台：summary.stance = "按计划执行"，给出 3 个买入计划
        华胜天成 买点 26.05–26.97（收盘 26.18 = 涨停价）
        拓维信息 买点 30.55–31.62（收盘 30.70 = 涨停价）
        润和软件 买点 43.74–45.28（20cm，收 43.96，盘中最高 46.65）
```

四个结构性缺陷（不是数据不够，是**没有把数据组织成决策**）：

| # | 缺陷 | 后果 |
|---|---|---|
| 1 | 结构判定只有宽度口径，落进「混沌」等于什么都不说 | 「有主线的分歧」与「一天一换题材」拿到同一套计划 |
| 2 | 买点公式 `收盘 × (1−0.5%~+3%)` 不判涨停 | 买点落在涨停价上，用户根本买不到 |
| 3 | 五张卡各自发言，没有「谁说了算」 | 4 张观望 + 1 张 0.90 看多 → 系统照样满额给计划 |
| 4 | 仓位 `min(20%, 1%÷止损)` 与信号质量无关 | 高确定性与拍脑袋拿同样仓位 |

## D8-02 新增 `kagent/strategy/`：五块纯规则，一个入口

```
kagent/strategy/
├── regime.py         市场状态：结构市 / 无主线轮动 / 震荡 / 防御 / 证据不足
├── actionability.py  可执行性：涨停 / 一字 / 开板 / 延伸段 / 区间不可达
├── kelly.py          凯利仓位：分数凯利 + 硬顶 + 证据不足降级 + 历史胜率
├── gating.py         判断门控：否决权 / 多数观望 / 分歧折价 / 可开仓
├── selection.py      替代选股：同主线未涨停、量价健康的可购买候选
└── playbook.py       剧本：状态 × 门控 × 可执行 → 今日决策卡
```

**为什么是纯规则**：沿用 plan §0 硬边界——LLM 只写文字，不参与阈值比较与仓位。
这一层的全部输入输出都是纯数据，可回放、可单测（`tests/test_strategy.py` 37 例）。

### regime：区分「结构市」与「无主线轮动」

四个因子，全部用 opentdx 已有数据，不需要新数据源：

| 因子 | 口径 | 数据来源 | 2026-12-02 实测 |
|---|---|---|---|
| `persist_ratio` | 今日前 8 强概念在过去 5 日进入当日前 20% 的天数占比 | 概念日 K（269 个概念） | **2.1%** |
| `concentration` | 涨停股落在前 3 大热概念 codes 并集内的比例 | 全 A 涨停池 | **7.5%** |
| `streak_max` | 涨停池最高连板口径（0=全首板） | 涨停股日 K 抽样 24 只 | **1（最高 2 连板，且是两个 ST）** |
| `dominance` | 前 3 名龙头成交额 ÷ 全 A 成交额 | 快照 | **1.3%** |

加权合成 `structure_score ∈ [−1,+1]`，实测 **−0.88、置信度 0.90** → 判定
**「无主线轮动」**（总仓上限 20%、只做确认后的低吸），而不是含糊的「混沌」。

**两个必须记住的口径陷阱（都踩过并已修）**：

1. **分母陷阱**：集中度的分母若用 `leaders`，会恒得 100%（leaders 本来就取自热概念），
   等于给「结构市」永久加分。必须用**全市场涨停股**做分母（第一版实测得到假的 1.0）。
2. **热概念 `codes` 是龙头候选、不是成分股**：所以集中度只能作为下界，`basis` 字段
   明示口径，不写成「概念成分统计」。

**缺数据时的行为**：取不到的因子**不参与加权**（不拖分也不提分），置信度按覆盖率压低；
可用因子 < 2 → `DATA_MISSING`，**不许开新仓**、总仓压到 15%。回落判据同样标 `fallback=true`。
取数按交易日缓存 15 分钟（`regime_factors.collect_cached`），避免盘中脉冲反复查 40 个板块日 K。

### actionability：先回答「买不买得到」

| 档位 | 判定 | 交易含义 |
|---|---|---|
| `SEALED` | 收盘价 = 涨停价，买一量 > 0 | 不追（延伸段买入），仓位归零 |
| `ONE_WORD` | 开=高=低=收=涨停价 | 全天无成交机会 |
| `LIMIT_UP_OPEN` | 盘中触及涨停但未封住 | 可做，但只等回踩，不追竞价高开 |
| `EXTENDED` | 当日涨幅 ≥ 分板涨停幅 × 70%（主板 7%、创业/科创 14%） | 剩余空间小于止损空间 |
| `TRADABLE` | 其余 | 按计划区间挂单 |

另外单独判 `entry_unreachable`：买点上沿高于涨停价 → 该价位不存在。
封单强度 = 买一金额 ÷ 成交额（用真实盘口的 `bid_volume × bid_price`，`service.py` 为此补了
`amount / bid_price / bid_volume / ask_price / bid_ask_ratio` 原始字段）；
主力净流出 + 封板 → 在 `next_day_note` 明确写「价涨钱走、次日冲高回落概率大，不追」
（2026-12-02 华胜天成主力净流出 −2.04 亿仍涨停，正是典型诱多）。

### kelly：把信号质量翻译成仓位

```
f*       = (b·p − q) / b                全凯利风险预算
仓位      = f* / RR × 折扣                RR = 止损幅度（分板封顶）
E        = p·b − q                       单笔期望（以 R 计），≤0 就不做
p        = 历史胜率（成交回单统计）→ 样本 <20 笔时向先验 0.35 收缩
折扣      = 半凯利 0.5 × 置信度，下限 0.25
```

三条硬约束：**负期望仓位为 0**、**硬顶 20%**（RR 很小时凯利会放大成 300%，实测踩到过
「RR=2.5% + 止损 0.5% → 全凯利 303%」）、**状态预算与单票上限优先于凯利**。
回单里没有平仓样本时 `sample=prior`，并在输出里写明。

### gating：今天听哪张卡

| 情况 | 结论 | 系数 |
|---|---|---|
| DEFEND 卡 ≥0.60 且不弱于任何看多卡 | `HOLD_ONLY` 只处理持仓 | 0 |
| 看多与看空都 ≥0.60（看空未压倒） | `CONFLICT` 分歧 | 0.5 |
| 只有看空 ≥0.60 | `HOLD_ONLY` | 0 |
| 观望卡占比 ≥60% | `CONFIRM_ONLY` 只做确认 | 0.35 |
| 看多 ≥0.60 且无否决无分歧 | `OPEN` | 1.0 |

2026-12-02 实测命中第 4 行：**「观望卡 4/5（80%）→ 只做确认；J5 虽 ATTACK 0.90，
但另 4/5 张卡在观望，单独一张看多不构成开仓理由」**。

> gating 第一版把 CONFLICT 判定放在否决之后，导致否决永远先命中、CONFLICT 成了死代码
> （单测 `test_gate_conflict_discounts` 直接暴露）。修法：否决要求「看空卡置信度
> 同时不弱于最强看多卡」，否则走 CONFLICT 折价。

### selection：龙头封死时的替代

从热概念**真实成分股**（`board_members`）里筛「没涨停、量比 ≥1、成交额 ≥2 亿、
近 5 日涨幅 <20%、非 ST/北交所、未进入延伸段」的票，按
资金（主力净流入占比 45%）+ 量能（30%）+ 位置（近 20 日涨幅，25%）打分，
并输出**淘汰理由**——「为什么不是它」和「为什么是它」同样重要。

### playbook：合成今日决策卡

```
max_total    = regime.max_total × gate.factor       （门控只能往下打，永远不放大）
can_open_new = regime.can_open_new ∧ gate.factor>0 ∧ 有可执行标的
action       = f(max_total)：≥30% 开仓 / ≥10% 小仓试错 / ≥3% 只做确认 / 否则不开新仓
```

输出 `action / mode / max_total / new_positions / headline / why / next_day_plan /
checklist / blocked / alternatives / regime / gate / gaps`。

## D8-03 14 小时后的「行为变化」对照

| 问题 | 改之前 | 改之后 |
|---|---|---|
| 今天做什么 | 「按计划执行」 | 「只做确认」（门控 0.35 折） |
| 开多大 | 单票 12.5% × 3 只 = 37.5% | 总仓 5%（状态 15% × 门控 0.35），单票 ≤5% |
| 买不买得到 | 三个买点都给，买入无差别 | 两只标注「已封死涨停·不挂单」，凯利仓位归零 |
| 为什么不能做 | 无 | 逐条列出：4/5 卡观望、状态预算、计划标的封板 |
| 市场是什么 | 「混沌」 | 「无主线轮动（−0.88，置信 0.90）」+ 四因子证据 |
| 仓位怎么定 | 固定风险 1% | 凯利：全凯利 / 折扣 / 谁截断 / 胜率来源，全部写明 |

## D8-04 接口与 UI

- `GET /api/v2/action`：`plans[].actionability` + `plans[].kelly` + 顶层 `playbook`；
  `_rows` / `_stock` 等内部字段在响应前剥离，不影响既有契约。
- `GET /api/v2/regime`：只回市场状态卡（含四因子与证据）。
- `GET /api/v2/playbook`：只回今日决策卡（首屏/移动端）。
- 前端 `PlaybookCard.tsx` 放在主舞台最上方（讨论摘要之下、行动台之上）：
  结论条 → 为什么（状态 chip + 门控 chip）→ 明天做什么 → 买不到的标的 →
  同主线候选 → 开盘前自检。计划卡内另显示「今天能不能买」与「凯利仓位」及依据。

## D8-05 验证

- 新增 `tests/test_strategy.py` **37 例**（状态四档 + 缺数据降级 + 防御优先 +
  可执行性五档 + 凯利公式可复算/负期望/硬顶/样本收缩 + 门控五分支 + 选股过滤与打分 +
  剧本合成 + API 端到端）；**全量 871 passed**。
- 前端 `tsc -b && vite build` 全绿；`ruff check kagent/strategy tests/test_strategy.py` 全绿。
- 真实数据端到端（2026-12-02）：状态 = 无主线轮动（−0.88 / 0.90），
  3 个计划标的中 2 个判「已封死涨停」、凯利仓位 0。

## D8-06 已知边界（不假装已经解决）

1. **热概念 codes 不是成分股**：集中度是下界，真正的成分比要拉 `board_members`（更长耗时）；
2. **封单强度用收盘后盘口**：盘后买一量已撤单，只有盘中才有意义；
3. **胜率样本几乎为零**：凯利目前基本走在先验 0.35 上，需要积累成交回单与计划-成交对照，
   拿满 20 笔后才会切到历史胜率；
4. **策略只覆盖「做多 + 低吸」**：打板接力、做 T、趋势跟随尚未纳入同一套剧本；
5. **阈值是默认值**：`regime.py` / `kelly.py` 顶部的常量集中管理，按 plan §0-5 变更需人工确认。

---

# Phase 9：胜率闭环 + 交易类型并入剧本 + 历史记忆页

> 承接 D8-06 的「已知边界」三条（①没胜率样本 ②热概念不是成分股 ③策略只覆盖做多低吸），
> 外加用户新需求：**历史记忆页**（回顾历史市场与判断，既作 RSI 资料也便于查询）。

## D9-01 信号账本：把「说过的每一句话」冻结成可回放的记录

### 问题

凯利一直在先验 0.35 上跑，因为**系统没有自己的样本**：判断卡只有盘中徽章、没有 T+N 收益；
交易计划只活在 `/action` 的内存缓存里，缓存一过就没了；PLAN_ENTRY 只闪现在 SSE 里。
三处记录格式不同、口径不同，RSI 也拿不到「策略层面」的数据。

### 做法：`kagent/strategy/ledger.py`

| 行类型 | 内容 | 何时写 |
|---|---|---|
| `card` | 判断卡标题/立场/置信度/绑定标的 | 每次生成行动台（同日幂等） |
| `plan` | 买点区间/止损/目标/**可执行性**/凯利仓位 | 同上 |
| `playbook` | 市场状态 / 门控 / 动作 / 总仓 / 被拦数量 | 同上 |
| `alerts` | 当日 PLAN_* 信号**计数**与标的（不逐条） | 每次脉冲（同日只写一次） |

路径 `data/memory/signal_ledger.jsonl`，只追加。**回放口径**（必须可复算，否则统计会骗人）：

1. 计划当日 `tradable=False` → `skipped`，**不计入统计**（否则「买不到的票」被算成盈亏）；
2. T+1 **最低价 ≤ 买点上沿** 才算成交，成交价 = `min(T+1 开盘价, 上沿)`；
3. 收益 = 成交价 → T+1/T+3/T+5 收盘；胜负按 T+1（与 FIFO 成交统计同口径）；
4. 行情不足 → `pending`，**不猜**。

> 实现中修掉一个真 bug：`session_dates(as_of, bars, n)` 要的是「从 as_of 起 n 根」，
> 回放 T+5 却传了 `n=6`，导致 T+5 永远 pending。改为按索引 `i0 + n` 取，
> 并新增 `has_horizon()` 专门表达「as_of 之后还有 n 根」。

## D9-02 胜率与盈亏比：FIFO 配对 + 账本回放，两路取数

`kagent/strategy/history_stats.py`：买卖按时间 **FIFO 逐笔配对**（部分成交按数量拆分），
得到胜率、平均盈亏、盈亏比 `b = 平均盈利 / |平均亏损|`。
旧实现「卖出价 vs 买入均价」把不同批次揉在一起，看不出真实分布。

**凯利输入优先级**（`attach_strategy` 里落地，两边同口径）：

```
账本回放样本 ≥10 笔 → 用账本（策略层真实胜率 + 回放盈亏比）
否则成交回单已平仓 ≥10 笔 → 用回单
否则 → 先验 0.35，并在 KellyResult.sample 标 prior
```

历史页顶部直接显示「凯利当前口径：账本 12 笔 / 回单 1 笔 / 保守先验」，
用户随时能看到「系统现在到底信不信自己的历史」。

## D9-03 热概念改用真实成分股（D8-06 ①）

`regime_factors.concept_concentration` 的分子改为 **`board_members` 拿全板块成分后按涨停价判定**，
分母仍是全市场涨停股。实测 2026-12-02：**集中度 7.5%**（之前用 codes 代理、分母用 leaders 恒为 100%）。

代价与取舍：每个热概念一次 `board_members`（封顶前 3 个概念），失败即 `None`（不猜）。
「同主线替代候选」也改为**先用快照候选池做零请求前置过滤**，再与真实成分取交集，
避免把 1500 只成分股逐只判涨停。

## D9-04 三种交易类型并入同一套剧本（D8-06 ③）

`GET /api/v2/trade-types`：给出「做 T / 趋势跟随 / 打板接力 / 不做」各自今天成不成立。

| 类型 | 硬条件 | 参数 |
|---|---|---|
| 做 T | 有 T-1 及更早可卖持仓，且非防御态 | 单日 ≤1/3 仓、当日了结、放量突破 T 飞不追 |
| 趋势跟随 | 状态 ∈ {结构市, 震荡} 且允许开新仓 | 回踩买点再买、破 MA20 减半、1.5×ATR 止损 |
| 打板接力 | 涨停 ≥50 家且非防御态（连板/集中度参与评分） | 竞价 0~+3%、量比≥1.2、轮动市 ≤10% 仓、不接一字与开板回落 |
| 不做 | 以上都不成立 | 空仓也是仓位 |

2026-12-02 实测：三种全部 `ok=false`，结论是**「不做（空仓等待）」**——
涨停 107 家看着多，但轮动市里首板次日溢价不稳定，这正是用户要的「别让我乱动」。

## D9-05 历史记忆页（新）

### 数据层

| 文件 | 作用 | 写入方 |
|---|---|---|
| `data/memory/daily/<date>.json` | 当日市场快照摘要（宽度/量能/结构/龙头/热概念/判断标题） | 快照构建，**同日幂等** |
| `data/memory/judgement_history.jsonl` | 判断卡 + 盘中徽章 | `live/memory_mirror`（原有） |
| `data/memory/signal_ledger.jsonl` | 计划/判断/信号冻结 + 回放依据 | `strategy/ledger`（本流新增） |
| `data/settings/fills.json` | 成交回单 | 用户导入 |

没有每日快照时，历史页**用指数日 K 补建**最近 12 个交易日的市场段，标 `source="bars_derived"`、
宽度/量能留空并注明「从指数反推」——不冒充完整快照。

### 接口

- `GET /api/v2/history?limit=60` → 时间线（每日一行摘要）+ 统计
- `GET /api/v2/history/{date}` → 单日档案（市场/策略/判断/计划/兑现/信号/成交）
- `GET /api/v2/history-stats` → 交易层 FIFO + 策略层回放 + 判断层主题校准 + 凯利输入

### 前端 `HistoryPage.tsx`

`Ctrl+H` 或主舞台「历史记忆」按钮打开：顶部四格统计（成交胜率 / 平均盈亏与盈亏比 /
计划回放命中 / 凯利口径），左侧日期时间线，右侧当日档案（指数、判断表、计划与 T+1/3/5 兑现、
判断卡方向命中）。样式沿用既有深色工作台变量。

## D9-06 顺手修掉的两处测试污染（真问题，不是「测试太严」）

1. **`test_lunch_break_suppresses_llm_scheduling` 一直是假失败**：
   `_schedule_enrich` 按「交易日+行情指纹」缓存，别的用例把同 key 烤热后，本用例第二次调用
   直接被缓存挡掉。修法：用例开头清 `_narrative/_narrative_fail/_enriching`。
   （证实：把本流的 api/service 改动 stash 后仍失败 → 与业务改动无关。）
2. **测试会写仓库 data/**：历史页补建与每日快照落盘在用例里真的往 `data/memory/` 写文件。
   新增 `KAGENT_API_TEST_MODE=1`（conftest 默认开启）禁止这类副作用。
   同时把 `ledger` 的路径参数改成**调用时解析**（原来写在默认参数里，模块加载时就绑死了，
   monkeypatch 改不动——这是能复现的真 bug）。

## D9-07 验证

- 新增 `tests/test_history_memory.py` **20 例**（FIFO 配对/部分成交、胜率与盈亏比、
  账本冻结幂等、计划回放四种状态、判断卡方向判定、档案合并、统计与凯利输入优先级、
  主题校准、快照落盘与补建、API 契约）；**全量 891 passed**。
- 前端 `tsc -b && vite build` 全绿；新增模块 `ruff` 全绿（仅剩与既有代码同类的 S112 警告）。
- 真实数据（2026-12-02）：账本冻结 9 行（5 卡 + 3 计划 + 1 策略），
  3 个计划中 2 个判「封死涨停」不计入统计；历史时间线 13 天（1 天快照 + 12 天指数反推）。

## D9-08 仍未解决（诚实记录）

1. **回放样本要等行情走出来**：今天冻结的计划要到接下来 5 个交易日才有 T+5，
   凯利切到「账本口径」需要约 2 周实盘积累；
2. **打板接力的胜负口径**还没有单独回放（现在只有「能不能做」的准入判断），
   要做需要分时数据与封板时间，成本高，留待下轮；
3. **每日快照只存摘要**：历史页看不到当天的逐笔/板块全量，只能看主要字段与判断；
4. 主题校准（判断层）仍基于 `judgement_history`，与账本回放是两套样本，
   目前并排展示、未合并——等两边样本都够再决定权重。

- **日期**：2026-12-02

---

# Phase 10：纸面账户自动执行 + 亏损归因教训

> 用户需求：*「加一个纸面账户自动执行，通过回顾账户盈亏历史增加教训，是模式内交易的客观问题
> 还是被盘中走势的欺骗，都要作为提升的参考。」*

## D10-01 先定死一件事：**只按盈亏学教训，会把正确的方法用错误的样本惩罚掉**

一笔 -6% 的止损，可能是三种完全不同的东西：

| 情况 | 该不该改规则 |
|---|---|
| 按剧本买入、按规则止损（**模式内亏损**） | **不该**。换个样本大概率仍会这样，这是策略的成本项 |
| 规则给了信号，但当天是诱多/开板/冲高回落（**被欺骗**） | **该**收紧入场或加确认 |
| 剧本说「别开仓」，账户还是买了（**执行偏差**） | **该**管纪律，**不该**动策略参数 |
| 缺行情、无法归因（**运气**） | 两边都不改，样本剔除 |

所以本层的产品定义是：**纸面账户产出的不是「赚亏」，而是「归因 + 提案」**。
教训（`LessonProposal`）永远 `requires_human_confirm=True`、`auto_applied` 恒为 `False`——
**系统不会自己改任何阈值**（plan §0-5）。

## D10-02 纸面账户（`strategy/paper.py`）

- 初始资金默认 100 万，逐笔结转现金/持仓/已实现/未实现/权益，按交易日记权益曲线与最大回撤；
- **成本真实**：佣金万 2.5（最低 5 元）+ 印花税（卖出）+ 过户费 + 滑点万分之一。
  不扣成本，纸面收益会虚高，凯利会把仓位放大——这是必须的开销，不是可选项；
- **T+1 与实盘一致**：当日买入的股份当日不可卖；
- **不透支**：资金不足按整手缩减，缩到一手以下直接拒绝；
- **每笔成交都带归因引用**：`plan_ref / playbook_action / regime / signal_kind / kelly_pct`。
  没有引用就无法区分「模式内」与「被欺骗」，所以这是硬要求。

> 修掉一个会静默放大的计算 bug：`(可买金额/价格) // 100 * 100` 这种写法里
> `9995/100.02 = 99.93`，`99.93 // 100 = 0`——**只要现金买不满 100 手就会被判成「一手都买不了」**。
> 正确做法是先对**股数**取整再按手截断，已抽成 `paper.lots_of()` 并补了回归测试。

## D10-03 执行引擎（`strategy/paper_engine.py`）

买入顺序即优先级：

1. 剧本 `HOLD_ONLY` / `NO_TRADE` → **一笔都不买**（这是纪律，不是建议）；
2. `actionability.tradable == False` 或买点区间不可达 → 不买（不假装买到）；
3. 已持有该标的 → 不重复建仓；
4. 当日买入只数受剧本预算约束（`OPEN` 按 `new_positions.count`，`CONFIRM_ONLY` 最多 1 只）；
5. 单票金额 = `min(凯利仓位, 单票预算) × 权益`，再受现金截断；
6. 成交价用**当日收盘价**（不假装拿到盘中价）。

卖出：跌破计划止损清仓、触及 T1 减半 / T2 清仓、跌破 MA5 且浮盈减半、
剧本转 `HOLD_ONLY` 清仓。每交易日执行一次，同日重复调用按「当天已买几只」累计。

自动执行挂在**数据脉冲**里（盘后 600s 一次），不放请求路径——没人看页面时样本也在积累。
`KAGENT_API_TEST_MODE=1` 时禁止（测试不污染工作区）。

## D10-04 归因（`strategy/attribution.py`）

判定顺序即优先级：执行偏差 → 被欺骗 → 缺数据 → 模式内。

「被欺骗」的可计算特征（全部来自日 K，不靠 LLM 判断）：

| flag | 含义 |
|---|---|
| `OPENED_BOARD` | 盘中冲到涨停附近又收回去（触板未封） |
| `EXTENDED` | 买入当日涨幅 ≥ 涨停幅 × 55%（在延伸段买入） |
| `WEAK_SEAL` | 涨停但封单/成交额 < 5% |
| `LONG_UPPER_SHADOW` | 上影 ≥ max(实体×2, 3%) |
| `HIGH_TURNOVER_REVERSAL` | 放量收阴、振幅 ≥5% |
| `SOLD_AT_LOSS_AFTER_GAIN` | 持有期曾浮盈 ≥3%，最终亏损离场（诱多甩棒） |

实测：涨停后开板 / 高位延伸+长上影 / 创业板 20cm 延伸都能识别，普通阳线**不会**误判。

## D10-05 教训（`strategy/lessons.py`）

| 提案 | 触发条件 |
|---|---|
| 收紧入场确认 | 被欺骗样本 ≥5 笔，且同一诱多特征占比 ≥60% |
| 修执行纪律 | 执行偏差 ≥1 笔（纪律问题不需要统计意义） |
| 保持参数 | 模式内亏损占多数 ≥5 笔 → **明确写「不改参数」** |
| 证据不足 | 总样本 <5 笔 → 不给任何调参结论 |

每条都带 `suggestion`（具体改什么）与 `evidence`（哪个特征几笔），人看一眼就能决定。

## D10-06 接口与 UI

- `GET /api/v2/paper`：权益/持仓/成交/已平仓 + 权益曲线 + 归因 + 教训；
- `POST /api/v2/paper/run`：手动执行一次；`POST /api/v2/paper/reset`：重置（可指定资金）；
- 前端 `PaperAccount.tsx` 挂在历史记忆页顶部（「纸面账户与教训」按钮展开）：
  四格账户统计 → **教训归因（按类别，标注「该改 / 不该改参数」）** → 改进提案（带门槛标记）
  → 成交记录（每笔显示「为什么买」）→ 已平仓。

**空仓也是证据**：没有成交时会明说「剧本让你别动」，而不是显示一个空表格。

## D10-07 验证

- 新增 `tests/test_paper.py` **26 例**：费用与盈亏、资金不足按手缩减、`lots_of` 回归、
  部分卖出不产生样本、盯市与回撤、诱多特征识别、四类归因、教训门槛与「永不自动生效」、
  执行引擎的纪律拦截 / T+1 / 止损 / T1 减半 / 归因引用完整性；**全量 917 passed**。
- 前端 `tsc -b && vite build` 全绿；新增模块 `ruff` 全绿。
- 2026-12-02 实测：剧本 `CONFIRM_ONLY` + 单票 5% → 纸面账户只在「可执行且预算允许」时买入，
  两只封死涨停的标的一笔都不成交。

## D10-08 边界（必须说清）

1. **纸面 ≠ 实盘**：收盘价成交、按日线触发规则，没有盘中滑点与排队；
   它的价值在**归因样本**，不是收益预测；
2. **归因不是万能的**：`OPENED_BOARD` 这类特征只能说明「入场时机差」，
   不能证明「因此才亏」；样本够之前一律标「证据不足」；
3. **样本积累仍需时间**：一个交易日最多 1~2 笔，5 笔门槛约需 1~2 周；
4. **教训不会自动生效**：这是刻意的设计，改阈值必须人工确认（plan §0-5）。

- **日期**：2026-12-02

---

# D11 批次：按《教学评析》补齐 23 项欠缺

> 来源：[`docs/Kagent-教学评析.md`](docs/Kagent-教学评析.md)（仅依据代码写成）。
> 基线：[`baseline/analysis-2026-12-03`]（commit `45a79b5`），改进分支 `fix/analysis-backlog`。
> 原则：**只修评析里指名道姓的那一项**，每项都补回归测试，全量 923 → 1015 passed。

## D11-01 降级与异常可观测（评析 B1）

- **背景**：全仓近百处 `except Exception` 是「监控不被拖垮」的正确选择，但代价是**静默失败**：
  纸面账户崩了、快照降级了，用户只看到「今天没交易」，分不清是**规则说不做**还是**代码坏了**。
- **决策**：新增 `kagent/runtime/faults.py`（`record` / `snapshot` / `reset`）；脉冲链路与
  快照构建里的静默 `except` 改为记账；`/pulse` 返回 `faults`，同一 scope 反复失败 ≥3 次亮黄灯。
- **理由**：不改变「不拖垮主链路」的既有取舍，只补「可观测」这一半。
- **影响**：`faults` 记账骨架自身永不抛异常（排障脚手架不能成为新故障源）。
- **日期**：2026-12-04

## D11-02 LLM 降级不再伪报通过（评析 B2）

- **背景**：`LLMClient` 走 fallback 后把六个校验布尔量全部置 `True`，`errors` 只留在文本里。
  下游若只看布尔量，会把「降级」读成「校验通过」。
- **决策**：`LLMValidation` 增 `degraded` / `failed_checks`，增 `accepted` 属性（= `passed and not degraded`）。
- **理由**：fallback 输出是规则模板、天然合规，置 `True` 本身没错；错在**丢掉了「这是降级」这个事实**。
- **日期**：2026-12-04

## D11-03 LLM 缓存键纳入 context（评析 B3）

- **背景**：缓存键是 `prompt_id@version:model:temp`。改了 prompt 模板却忘了 bump version，就会命中旧缓存。
- **决策**：键里追加 `sha256(context)`。
- **理由**：这是「改了 prompt 没生效」这类疑难杂症最常见的根因，用哈希消除，无额外成本。
- **日期**：2026-12-04

## D11-04 事实冲突裁决不再自证（评析 B4）

- **背景**：`node_open_verify` 把同一个 `verdict.result` 同时传给 `side_a` 与 `side_b`，
  结果恒为 `BOTH_RIGHT / cross_checked=True`——「看似在交叉验证，其实在自证」。
- **决策**：`side_b` 改用 `AuctionAgent` 的竞价朝向结论（真实第二源）；无竞价记录时退化为
  **单源自洽检查**，并显式 `cross_checked=False`。`resolve_fact_conflict` 增 `cross_checked` 参数。
- **理由**：交叉验证的价值全在「两个独立来源」；来源不足时必须诚实标注，否则等于造假证据。
- **影响**：`tests/test_conflict.py` 里一条断言随之改为「有第二源才 cross_checked」。
- **日期**：2026-12-04

## D11-05 人工点语义统一（评析 B5）

- **背景**：`PLAN_READY` 读 `{"confirmed": bool}`，`AUCTION` 「resume 值任意，仅记录」——
  同一种机制两套语义，调用方必须记住哪个节点传什么。项目里明明有 `HumanDecision` 契约却没用。
- **决策**：两处人工点统一走 `_ask_human()` → `normalize_human_decision()` → `HumanDecision`；
  兼容裸 dict；**未识别动作一律 reject**（人工点 fail-closed）；决策全文写入 `human_decisions`（只追加）。
- **理由**：与风控「默认拦截」同向；同时让人工决策变成可审计的样本。
- **日期**：2026-12-04

## D11-06 依赖装配收口 + 修复导入顺序脆性环（评析 B6）

- **背景**：88 处函数内导入是为切断循环依赖，代价是导入错误只在运行到某节点时才暴露。
- **决策**：新增 `kagent/agents/registry.py`，节点经 `AgentRegistry` 取依赖；
  `build_graph()` **装配期 selfcheck**，不可导入立刻报错；支持 `registry=` 覆盖与
  `set_override_factory()` 全局覆盖（灰度/测试替身）。
- **顺带修掉一个预存在的环**：`kagent/live/service.py:next_trading_day` 被 `judgements` 顶层引用，
  而 `kagent.runtime.__init__` 顶层导入 `driver → orchestrator`；一旦有人先 `import kagent.agents`
  就会形成导入环。旧代码用「函数内惰性 import」把它藏了起来。
  现在 `runtime.__init__` 只导出叶子模块，`driver` / `scheduler` 走 PEP 562 惰性导出。
- **日期**：2026-12-04

## D11-07 快照质量标记跟着数据走（评析 B7）

- **背景**：`quality` 是 `LiveMarketService` 实例上的一个共享字段，A key 成功刷新会把 B key 的
  degraded 冲掉；并发下快照与标记根本对不上号。
- **决策**：快照自带 `quality` / `quality_reason`；`cached()` 只读取与复位；磁盘兜底读回的数据
  同样标记 `degraded`；构建器声明降级原因（涨停池落库失败、昨日涨停家数缺失）。
- **日期**：2026-12-04

## D11-08 拆分两个巨型模块（评析 B8）

- **背景**：`live/api.py` 1613 行、40 个端点、8 类职责；`live/judgements.py` 1326 行、6 类职责。
- **决策**：
  - `judgements.py` → 门面 76 行 + `judgements_parts/{scoring,cards,rotation_card,counterparts,watchlist}.py`，
    对外接口（含 `_clamp` 这类内部工具）零变化；
  - `api.py` → 1508 行 + `api_llm.py`（LLM 接入）+ `api_portfolio_input.py`（持仓/回单）+ `api_state.py`，
    共享对象收口到 `api_state`，原模块在原位置保留薄壳。
- **为什么不用独立 APIRouter**：测试与脚本里有大量 `monkeypatch.setattr(live_api, "_service", stub)`
  这类基于**模块全局命名空间**的注入。端点搬走后函数体内的名字解析换到新模块，patch 会**静默失效**
  （看起来通过、其实测的是旧实现）。所以采用「物理拆分、逻辑不拆」。
- **过程中踩到并写进注释的两个陷阱**：
  1. **AST 的 `lineno` 不含装饰器**：按 `FunctionDef.lineno` 切片会搬走「没有路由的函数」，
     表现是端点全部退化成普通函数（GET 也要 body、路由数从 41 掉到 28）；
  2. **不能新建模块对象来「包装」**：函数的 `__globals__` 在 `def` 时就绑定了当时的模块 dict，
     `new_mod.__dict__.update(old)` 之后函数仍解析旧 dict，monkeypatch 会「看起来成功、函数读不到」。
     正确做法是 `sys.modules[name].__class__ = 子类`（`__dict__` 原封不动）。
- **影响**：`scripts/split_live_api.py` 保留为可复现的生成器（含全部踩坑说明）。
- **日期**：2026-12-04

## D11-09 人工决策留痕落盘（评析 B9）

- **背景**：`/decision` 只写进程内 `_decisions` list，重启即丢——而它的语义是「已留痕」。
- **决策**：新增 `kagent/live/decisions_store.py`（JSONL 只追加，`data/memory/human_decisions.jsonl`）；
  坏行跳过、写失败不抛；`/decisions` 内存为空时从文件补读。
- **日期**：2026-12-04

## D11-10 两套调度的职责边界（评析 B10）

- **背景**：`TradeScheduler`（APScheduler，离线按交易日、可补齐）与 `pulse` 后台线程
  （在线按秒、只在有人看板时才有意义）同时启动，没人回答「同一件事由谁触发」。
  实测发现：`TradeScheduler` 的 9 个 job 里有 4 个缺省处理器是 `_noop`，即**看起来在跑、实际空转**。
- **决策**：新增 `kagent/runtime/trigger_owners.py` 作为唯一权威表（`scheduler` / `pulse` /
  `request` / `deferred` 四类归属）；`check()` 在 lifespan 启动时自检「未知 job / deferred 未写原因」；
  `OVERLAPS` 记录三处已存在的语义重叠（journal↔paper_execute、sentinel_tick↔alert_eval、
  phase_analysis↔narrative_regenerate）并写明消解方式。`/pulse` 暴露 `triggers`。
- **为什么不是删掉一套**：两者驱动模型不同（离线可补齐 vs 在线按秒），删任何一套都会丢功能。
  正确做法是划清边界并在启动时把越界暴露出来。
- **日期**：2026-12-04

## D11-11 交易日历（评析 C13）

- **背景**：`next_trading_day()` 只有 `while d.weekday() >= 5`。国庆/春节连休时，「下一交易日」
  会落到实际休市日 → 判断卡的「次日 09:15 看三点」、行动台的「【下一交易日 计划】」、
  盘前归因的 `prev_limit_up` 全部错位一天。**典型的「局部对、全局错」**。
- **决策**：新增 `kagent/data/calendar.py`：内置 2025–2027 法定休市日 + 外部补录文件
  `data/market_calendar.txt`；`service.next_trading_day / market_open_now / session_phase` 与
  `scheduler.prev_trading_day` 全部接入；**未覆盖年份如实标注 `fallback=True`**，不假装知道。
- **日期**：2026-12-04

## D11-12 胜率口径统一为 FIFO（评析 C2）

- **背景**：同一仓库里有两套胜率口径。`kelly.estimate_win_rate` 是「该股票全部历史买入价取平均，
  再与每一次卖出比」——先 10 元买、后 20 元买、15 元卖出会被判成「不赚不亏」，同一笔卖出还会与
  不同时期的均价反复比较。`history_stats` 另有正确的 FIFO 逐笔配对。
- **决策**：`estimate_win_rate` 改为委托 `history_stats.pair_fifo`，只保留一个实现。
- **影响**：`tests/test_strategy.py` 原用例的输入缺 `shares`，按 FIFO 口径补全，并新增
  「全历史均价会判错」的回归用例。
- **日期**：2026-12-04

## D11-13 `SIZE_TOLERANCE` 真正生效（评析 C3）

- **背景**：`attribution.SIZE_TOLERANCE = 1.5` 声明了却从未使用——那条「仓位超剧本」的执行偏差
  规则一直形同虚设。
- **决策**：`paper.Fill` / `ClosedTrade` 增 `position_pct`（成交额/权益），买入时记录；
  `judge()` 增 `budget_pct`，实际仓位 > 预算 × 1.5 判 `EXECUTION_SLIP`；`paper_engine` 成交时
  记下当时剧本预算并在归因时传入。
- **日期**：2026-12-04

## D11-14 结构判定改占比口径 + 多标签（评析 C4 / C6）

- **背景（C4）**：阈值是绝对家数（上涨 ≥3500、涨停 ≥60）。A 股从 4000 只扩到 5500 只后，
  同一个「上涨 3500 家」的含义完全不同——阈值随市场扩容被动变松。
- **背景（C6）**：规则树互斥短路，高优先级的 OR 规则（`reversal`）吸走了本应归入 `chaos` 的样本，
  按标签做统计时口径不均。
- **决策**：
  - `MarketSnapshot` 增 `total_count`；`RuleEngine` 有总数则按占比判定，否则退回绝对家数并标注 `basis`；
  - **普涨三条件必须一起换算**：只把涨停阈值换成 `60/5500≈1.09%` 会让「上涨 3500 家、涨停 62 家」
    判成普涨，等于没改；这里取 `1.4%`（≈77 家/5500），比旧口径**更严**；
  - `RuleResult` 增 `matched`（全部命中标签）与 `basis`；新增 `evaluate_all`；
  - `_pick_structure` 改为复用 `_match`，**杜绝两套判据**（旧实现这里另写了一份绝对家数判断，
    导致「多标签说没命中、主标签却说命中」）。
- **日期**：2026-12-04

## D11-15 regime 分位映射 + 权重敏感性（评析 C5）

- **背景**：四因子权重 `0.40/0.30/0.20/0.10` 没有依据、没有回测；而权重决定 `state`，
  `state` 决定仓位上限——**等于「拍出来的权重直接等于仓位」**。
- **决策**：① 新增 `factor_by_percentile()`（按历史分位映射到 [−1,1]，替代线性三段）；
  ② 新增 `weight_sensitivity()`：逐因子 ±0.10 看结论档位是否翻转，**点名最该被回测的权重**；
  ③ 回测引擎把这套敏感性跨日汇总进 `calibration`。
- **理由**：不改先验值（那需要人工确认），而是**如实量化「这个先验有多不可靠」**。
- **日期**：2026-12-04

## D11-16 兑现回放的撮合可信度（评析 C7）

- **背景**：`low ≤ 买点上沿` 只说明价格曾经过，不说明挂单排得到——日线回测的经典乐观偏差。
- **决策**：`Outcome` 增 `fill_quality`（solid / conservative / optimistic）/ `fill_note` / `assumption_gap`；
  `classify_fill()` 按开盘位置与收盘位置分级；`fill_quality_report()` 汇总乐观成交占比并给出
  「胜率需按此比例打折」的结论。
- **顺带修掉**：`_vwap` 原本只认 `vol` 字段，而日 K 用 `v` —— 偏差统计在不该为空的场景里恒为 `None`（静默失效）。
- **日期**：2026-12-04

## D11-17 组合层板块暴露上限（评析 C8）

- **背景**：单票 ≤20%、总仓 ≤60%，但 3 只同主线票各 20% 等于**一次 60% 的方向性下注**。
- **决策**：新增 `kagent/strategy/portfolio.py`：同一主线权重合计 ≤ `70% × 总仓`，超出按比例裁剪
  **且不重新分配给别人**（组合层面宁可少下注）；playbook 输出 `allocations` / `sector_exposure` / `sector_trims`。
- **日期**：2026-12-04

## D11-18 仓位从等权改为凯利归一化（评析 C9）

- **背景**：刚算完凯利（18% / 4%），`single_pct` 又用等权 `max_total / max_new` 摊平，凯利只起参考作用。
- **决策**：`w_i = kelly_i / Σkelly × min(max_total, Σkelly)`；凯利全 0 时退回等权；
  **总权重永不超过预算**（凯利只能在预算之内分配）。
- **日期**：2026-12-04

## D11-19 动作档位滞回（评析 C10）

- **背景**：纯阈值分档，`max_total` 在 0.30 边界附近抖动会让「今天做什么」一天内翻来覆去。
- **决策**：`action_of()` 增 `previous`；升档需越过 `BAND × 1.12`，降档需跌破 `BAND × 0.88`；
  边界带内保持上一次档位。按交易日隔离（跨日重置）。
- **日期**：2026-12-04

## D11-20 展示截断与统计全量分离（评析 C11）

- **背景**：`to_dict()` 只截断列表不告知，下游拿最近 100 笔去算胜率，会在**统计时**静默丢掉早期样本。
- **决策**：`stats()` 明确基于全部已平仓样本；`to_dict()` 增 `total_closed` / `closed_truncated` /
  `stats_basis="all"`；需要全量时传 `closed_limit=-1`。
- **日期**：2026-12-04

## D11-21 延伸线按板块分档（评析 C12）

- **背景**：`EXTEND_RATIO = 0.7` 全局常数——对主板是 7%，对 20cm 创业板是 14%，
  但「主板涨 7%」与「创业板涨 14%」的次日回调概率并不等价。
- **决策**：`limit_rules.EXTEND_RATIO_BY_BOARD = {MAIN:0.70, ST:0.70, GEM:0.75, STAR:0.75, BJ:0.80}`，
  新增 `extend_ratio()` / `extend_line_pct()`；`actionability` 改用它。
- **日期**：2026-12-04

## D11-22 回测引擎（评析 C1）

- **背景**：所有阈值——结构判定 80/60/3500、regime 四因子权重、凯利先验 0.35、动作分档 30%/10%——
  **从未在任何历史数据上被验证过**。没有回测，「这个参数好不好」就是无法回答的问题。
- **决策**：新增 `kagent/strategy/backtest.py`：
  - 直接复用生产规则（`classify_regime` / `gating.gate` / `kelly.compute` / `action_of`），不另写一套；
  - **决策只用截至当日的日线，兑现判定看之后真实行情**（二者显式区分：
    `_bars_upto` 收窄决策输入，`_bars_for_resolution` 保留未来给兑现）；
  - 凯利**故意用保守先验胜率**而非回测自身结果，避免样本内自欺；
  - 样本 <20 日如实标注 `sufficient=False` 并列出 `caveats`。
- **边界**：离线研究工具，不下单、不写记忆、不影响任何运行时状态。
- **日期**：2026-12-04

## D11-23 本批次的验证与边界

- **测试**：`923 passed`（基线）→ `1015 passed`；新增 3 个测试文件：
  `test_agent_hardening.py`（31）、`test_quant_hardening.py`（45）、`test_persistence_and_triggers.py`（10）。
- **修改了 2 条既有断言**，都因为旧断言验证的是**被判定为缺陷的行为**：
  1. `test_conflict.py`：旧断言要求「单源也 cross_checked=True」——那正是自证；
  2. `test_strategy.py::test_estimate_win_rate_from_fills`：旧输入缺 `shares`，只对旧均价口径成立。
- **仍未做（如实说明）**：
  1. **阈值与权重仍未被历史数据校准**——本批次只补了「能量化不可靠程度」的工具（`weight_sensitivity`
     与回测引擎），真正的校准需要接历史行情跑一轮，属下一阶段工作；
  2. `api.py` 仍有 1508 行，但结构已从「8 类职责混装」变成「快照管道 + 28 个端点 + 共享数据」，
     剩余体量集中在 `attach_strategy`（125 行）/ `_bootstrap`（94 行）这类**确实需要长**的函数；
  3. `postgres_store` / `redis_store` 仍未被生产接线（驱动层仍用 InMemory），
     持久化目前走的是「JSONL 只追加」这条路（`decisions_store` / `ledger` / `holds` / `fills`）。

- **日期**：2026-12-04

---

# D11-24 ~ D11-27：接入历史真实数据（评析 C1 / L1 / L5 收口）

> 来源：`docs/Kagent-教学评析.md` 附录 C 的 L1（阈值从未校准）、L5（缺序列稳定性测试），
> 以及 C1（回测引擎「架子已建、未接数据」）。
> 数据集不入库（约 140 MB），用脚本重建：`docs/history-dataset.md`。

## D11-24 历史行情数据集

- **背景**：回测引擎早就写好，但**仓库里没有任何历史行情**——它能证明"机制通"，不能证明"参数好"。
- **决策**：新增 `scripts/build_history_dataset.py`（抓）+ `kagent/strategy/history_dataset.py`（重建）。
  - 抓：`stock_board_members(CATEGORY.A)` 拿在册 5500+ 只 → 逐只 `stock_kline`（前复权）；
  - **名称单独一步**（`scripts/backfill_dataset_names.py`）：ST 涨停幅是 5%，没名字就判不成涨停；
    抓 K 线 3.5 分钟、拿名字 1.5 秒，拆开才能只补名字不重抓；
  - **只存 OHLCV**，breadth / 涨停数 / 连板高度全部由日 K 现算，且判定走
    `limit_rules.is_limit_up()`（分板涨停价 + 一致性护栏），**不另写一套近似口径**；
  - 交易日历走 `kagent.data.calendar` 二次校验。
- **实测**：5583 只 × 317 个交易日（2025-08-12 ~ 2026-12-03），211 秒，143.7 MB。
- **影响**：`data/history/` 等产物已 gitignore。
- **日期**：2026-12-04

## D11-25 用真实数据跑回测，暴露并修掉三个真问题

接上数据后第一轮跑出来的是「48 笔成交 / 257 天」，逐项排查发现**三个只有真实数据才能暴露的缺陷**：

1. **regime 四因子缺两项**（`persist_ratio` / `dominance` 恒为 None）
   → 加权只剩 streak + concentration 两个强正项，综合分**永不低于 0.44**，
   **`ROTATION` 一次都没出现过**。
   修：`history_dataset.board_series()` 由成分股日线合成板块序列算 `persist_ratio`；
   `dominance()` 用成交额集中度。修后分数区间扩到 [−0.20, 1.00]，首次出现 TREND。
2. **`bars` 裁剪造成假 pending**：早期只放「涨停池前 6 只」的日线，
   563 笔信号因"找不到 T+1 日线"全部 pending。
   修：改为覆盖**每一个计划标的**的完整日线。pending 归零、成交 48 → **408 笔**。
3. **权益曲线把"缺数据"当"0 收益"**：`get("1", 0)` 返回 0 而 `0 is not None` 恒真，
   过滤形同虚设；257 天累乘出 +41.9%，与逐笔 +0.0116R 自相矛盾。
   修：缺 T+1 时**跳过该笔**（权益不变），并新增 `days_with_return`。
   另补 `per_trade_mean_pct`（逐笔口径）作为更保守的参照——`total_return_pct`
   隐含「天天满仓 3 只」，真实交易里空仓与出手交替。

- **结论（样本内）**：胜率 51.96%，逐笔期望 +0.0116R；
  STRUCTURE 53.9%（245 笔）、TREND 49.1%（163 笔）、DEFENSE 0 笔（该状态不开仓）。
- **边界**：标的是 `proxy_plans()` 的**代理口径**（当日涨停池、排除一字板），
  **不是**原系统的人工复盘选股；约 1/3 成交是 `fill_quality=optimistic`。
- **日期**：2026-12-04

## D11-26 用回测结果校准 `REGIME_MAX_TOTAL`（只出建议，不自动改）

- **背景**：`REGIME_MAX_TOTAL` 的 6 个常数是"拍"出来的，而它们直接决定仓位。
- **一次自我纠正**：最初用 `4 × 期望R` 把期望直接映射成仓位，得到
  **STRUCTURE 60% → 4%**——这个 4 倍系数是我拍脑袋定的，量级明显不对。
- **决策**：改用**相对份额**：`share_i = 期望R_i / Σ(正期望的期望R)`，
  映射到 `[MIN_TOTAL, 原值]`，再乘安全折扣 0.8。三条好处：
  ① 不引入新的无依据系数；② 保持「结构市 > 震荡市」的相对顺序；
  ③ **上限锁在原值——只往下调，不凭空加上**。
- **建议值**：`STRUCTURE 0.60 → 0.32`、`TREND 0.25 → 0.13`；
  `ROTATION` / `DEFENSE` / `DATA_MISSING` 成交笔数不足 30，**保留原值并标注样本不足**。
- **未应用**：`auto_applied=False`，`regime.py` 未改——plan §0-5 要求阈值变更人工确认。
  产出：`data/regime_calibration.json`。
- **日期**：2026-12-04

## D11-27 标签稳定性诊断（L5）

- **背景**：v1 指出"缺序列稳定性测试"，但不知道阈值位置是否合理。
- **实测**：257 个交易日上，regime 标签**相邻翻转率 50.4%**、平均连续段长 **1.98 天**；
  分数直方图密集区在 **+0.3 ~ +0.4**，而阈值在 **+0.25**——**阈值切在分布最密集处**。
  也就是说：regime 目前「每天都像换了个市场」，下游仓位上限跟着一起跳。
- **决策**：
  - 新增 `scripts/diagnose_regime_stability.py`（`stability()` 为纯函数，可单测），
    产出 `flip_rate` / `avg_run` / `boundary_share` / 分数直方图；
  - 补 `tests/test_history_dataset.py`：小数据集的稳定性指标单测 + 一条真实数据集用例
    （标 `slow`）；
  - `pyproject.toml` 把 `slow` 加入默认排除——真实数据用例单跑 75 秒，
    混进日常回归会把「12 秒全绿」变成「90 秒」，慢用例应当按需运行（`pytest -m slow`）。
- **未修**：翻转率本身**没有**通过改阈值来解决。动阈值会改变 `state` 分布，
  进而改变仓位建议，属需要人工确认的语义变更。本轮只把**问题量化并纳入监控**。
- **日期**：2026-12-04

---

# D11-28 ~ D11-30：用户实测反馈的两个缺陷（LLM 硬开关 / 建仓严格化）

> 来源：用户运行项目后的反馈。
> ① 「配置了 LLM 但是总是走模板，我需要更硬核的开关」
> ② 「盘中会草率给出建仓建议，不多久后又撤销，或者到涨停才证实已经失去了意义」

## D11-28 LLM「硬核开关」：从「静默降级」到「失败必须可见」

### 实测诊断（本项目真实环境，不是推测）

配置为本地 `ornith`（gguf 推理模型，`http://127.0.0.1:11232/v1`）：

| 探测 | 结果 |
|---|---|
| `GET /models` | **200，314~577ms**（端点完全正常） |
| `POST /chat/completions` `max_tokens=16` | **60.4s**，且 `content` 为空、`finish_reason=length` |
| `POST /chat/completions` `max_tokens=64` | **147.2s**，`content` 仍为空 |

响应体里 `reasoning_content` 占满了整个预算 —— 这是**推理模型**，思考过程吃光输出额度，
`content` 永远是空串。按这个速度，叙述需要的 2000+ token 根本不可能完成。

### 三个叠加的根因

1. **`providers.py` 把读超时无条件抬到 90s**：`read_timeout = max(self.timeout, 90.0)`。
   - 用户配 `llm_request_timeout_s=20` 却实际等 90s —— **配置形同虚设**；
   - 而慢模型**仍然超时**，于是每次调用都失败 → 静默降级模板。
   - **这个"保护"恰恰掩盖了真实的性能问题**：它让失败看起来像"偶发超时"而不是"这模型不可用"。
2. **空 `content` 只报一句 `provider_empty`**：真正的线索（`reasoning_content` 占满预算）
   被丢掉了，用户完全看不出该「换模型 / 提预算 / 关思考」中的哪一个。
3. **`build_provider` 的 `except ProviderError: return OfflineProvider`**：base_url 写错
   也只会安静地走模板，**没有任何地方告诉用户"你的配置没生效"**。

### 决策

| 开关 | 作用 |
|---|---|
| `llm_strict: bool` | **严格模式**：provider 构建失败 / 调用失败 / 校验失败都不降级，明确报错（meta.fatal=True → UI 红字 + 状态条）。配置了模型就必须真的用上 |
| `llm_reasoning_mode: auto/on/off` | 推理模型口径。`on` 时输出预算提到 ≥8000（思考过程要额度）；`auto` 按模型名猜；名字不像推理模型（本项目 `ornith` 就是）也能强制 `on` |
| `llm_request_timeout_s` | **不再被放大到 90s**，配置值就是最终值（下限 5s） |
| `llm_narrative_timeout_s` | 叙述独立超时（默认 120s） |
| `enable_thinking=false` | 对支持的模型自动关闭思考（写叙述不需要推理） |

失败分类 `classify_failure()` 给出机器可读的 `failure_code`：`REASONING_ONLY` /
`TRUNCATED` / `EMPTY_CONTENT`，并在 `meta.reason` 里附**可直接执行的修法**。

### 配套诊断接口 `POST /api/v2/llm/diagnose`

顺着真实调用链一步步跑：配置 → `/models` → 最小生成（量真实首包延迟）→
叙述预算实测 → 结论（`ok` / `too_slow` / `reasoning_model` / `timeout` /
`empty_content` / `config_error`）+ 修法清单。

实测输出（本项目）：

```
VERDICT: timeout
  config         provider=openai model=ornith strict=False timeout_s=90.0
  models         ok, count=1, 314ms
  tiny_call      FAIL 超时（90s）
  FIX  单次最小请求就超过 90s → 这个端点/模型对本机不可用
  FIX  换更快的模型，或把 llm_request_timeout_s 调到实测可接受的值
```

**这条诊断本身就把「为什么总走模板」回答清楚了** —— 而这个答案在此之前
在任何界面、任何日志里都看不到。

### 静默失效防线

`settings_store.FIELDS` 原先没有 `llm_strict` 等新字段，`effective()` 根本读不到 ——
用户配了 `strict=True` 也毫无效果。已补上，并加测试
`test_settings_store_exposes_hard_switch_fields` 守住：**新开关没登记就红灯**。

### 边界（如实说明）

- 本项目的 `ornith` **确实不可用**（推理模型 + 本地慢）。修完后它会**明确告诉你不可用**，
  而不是安静地走模板 —— 但「让它变可用」只能靠换模型，代码层面做不到；
- `llm_strict` 默认 `False`：保持向后兼容，但**排查"总走模板"时必须打开**。

- **日期**：2026-12-04

## D11-29 建仓严格化：把「价格碰了一下区间」升级为「值得动手」

### 三个症状 → 三个设计缺陷

| 用户反馈 | 旧实现 | 根因 |
|---|---|---|
| 草率给出建仓建议 | `close ∈ [lo, hi]` 一条就发 `PLAN_ENTRY` | **单点判定**：一次脉冲的瞬时价格，无确认 |
| 不多久又撤销 | 信号 10 分钟去重，但状态一变立刻反向 | **无冷却**：撤销比建议廉价，来回刷屏 |
| 到涨停才证实已失去意义 | 只在价格**已到**区间才提醒 | **无前瞻**：不判断「还剩多少空间」，等追不上才说 |

### 决策：新增 `kagent/live/entry_gate.py`，7 道独立闸门

```
① 位置   价格在买点区间内，且不高出上沿 >0.5%（防追高）
② 空间   距涨停价至少 2.5%（防「买进去就封死 = 失去意义」）
③ 盘口   买一非空、承接不薄、卖压 ≤2.5x
④ 分时   现价 ≥ 分时均价、自高点回落 ≤3%
⑤ 量能   量比 0.6~4.0
⑥ 持续性 连续 3 次脉冲站稳区间   ← 核心：防单点误触
⑦ 剧本   HOLD_ONLY / NO_TRADE 直接拦
```

### 关键语义：上膛 ≠ 击发

判定结果分四档，而不是「发/不发」：

| 结果 | 含义 | 等级 |
|---|---|---|
| `READY` | **全部通过 + 持续确认** → 发 `PLAN_ENTRY` | warn，`need_confirm=True` |
| `ARMED` | 在区间内但未站稳 → 发 `PLAN_ARMING` | **info**，明确写「未确认」 |
| `WAIT` | 结构性不满足（位置/空间） | 不发 |
| `BLOCKED` | 有硬伤或**在区间内却不满足条件** → 发 `PLAN_BLOCKED` | warn，逐条列出原因 |

**`ARMED` ≠ `READY`** 正是用户要的「更严格谨慎」：旧实现里「进入区间」=「可建仓」；
现在进入区间只是**上膛**，必须持续确认才**击发**。

### 「撤销必须有代价」：`EntryTracker`

- 跨脉冲维护「连续几次站在区间内」，离开区间即归零；
- **一旦发出 `PLAN_STOP` / `PLAN_CHASE_OFF`，该标的当日作废** ——
  价格再回到区间也不再给建仓建议（换交易日自动恢复）；
- 这就是「给了又撤、撤了又给」的终止条件。

### 「到涨停才证实」：空间闸门 + 显式说明

- 现价距涨停 <2.5% → 不建仓（此时买入大概率封死，**买入时机已经失去意义**）；
- 更关键的是**不能静默**：价格已经在区间内却不满足条件时，发 `PLAN_BLOCKED`
  并逐条列出 `failed`。否则用户只看到"区间到了却没信号"，误以为系统漏了。

### 实现中修掉的两个自伤 bug

1. **缺数据被判成硬伤**：任何"只给 K 线不给盘口"的数据源都会被判 `BLOCKED`。
   改为「盘口字段不存在 → 跳过该项」，与"买一量确实为 0"区分开。
2. **两项检查被塞进 if/elif**：一旦「买一承接偏薄」命中，就再也不检查「卖压」——
   两个诊断信息丢一个。改为独立判断。

### 测试

| 文件 | 例数 | 覆盖 |
|---|---|---|
| `tests/test_entry_gate.py` | 32 | 7 道闸门逐条、四档语义、逐条开关、`EntryTracker`、「作废后不再建议」 |
| `tests/test_monitor.py` | +2 | 上膛不是买入信号、距涨停不足不建仓 |
| `tests/test_freshness.py` | +1 | 贴涨停时不给建仓 |

**改了 5 条既有断言**，全部因为旧断言验证的是**被判为缺陷的行为**
（「进入区间即发 PLAN_ENTRY」）。

### 边界（如实说明）

- 闸门阈值为默认值（`entry_gate.DEFAULTS`），改动需人工确认（plan §0-5）；
- 每道闸门都可单独关闭（`enabled={"room": False}`），用于排查"到底卡在哪一条"；
- 无 `entry_tracker` 时退化为 `confirm_ticks=1`（保持旧行为），仅为兼容既有调用方。

- **日期**：2026-12-04

## D11-30 本批次的验证

- 全量 `pytest -q`：**1098 passed**（+56 例）
- 前端 `tsc -b && vite build`：全绿
- 应用可启动：`/api/v2/pulse` 返回 `faults` 与 `triggers`
- `/api/v2/llm/diagnose` 端到端实测：对 `ornith` 正确判为 `timeout`

- **日期**：2026-12-04