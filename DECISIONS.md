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
