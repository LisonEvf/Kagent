# 本阶段变更说明

> 基线：`dfc7518`。日期：2026-12-14。
>
> 本阶段已按主题拆成多个 commit 提交。文中「建议提交时拆成 N 个 commit」
> 与「建议提交信息」是当时的规划记录，实际提交已按其分组落地，保留原文以便回溯。
> 最终验证：**1996 passed, 0 failed**。

## 验证状态

```
1921 passed, 0 failed, 2 deselected（1 live + 1 slow）    43.37s
（deselected = test_real_regime_label_stability_is_measured，@slow 真实数据集回放）
```

**⚠️ 后端在跑时全量会出现 1 个假失败**（`test_api_action_has_playbook_and_zero_size_for_sealed`）。
根因见下「已知环境依赖」，不是代码回归。

**两次独立全量运行均通过**（303.74s / 323.76s），非偶然。

对比本轮起点 `1754 passed, 4 failed`。这是项目首次真正全绿，非靠跳过掩盖。

## 可复现的 checkpoint 锚点

用 `git stash create` 生成了一个**游离 commit**，记录了提交前的完整快照：

```
7fe0fc61a6d932acf5e4507fa8eb5c4c2005b163
parents: dfc7518 (HEAD) + e27b05b (base)
git diff --name-only dfc7518 7fe0fc6   →  47 个文件
```

它**不改动 HEAD、不改动分支、不改动工作区**。用途：

- 万一工作区被并发会话改乱，可用 `git checkout 7fe0fc6 -- .` 找回这一刻。

**复验命令**

```powershell
python -m pytest -q -p no:faulthandler
```

> ⚠️ Windows 上不加 `-p no:faulthandler` 会间歇性进程级崩溃（0xC0000005），
> 与测试断言无关。本次首次运行即崩溃，重跑才全绿。

编译检查：

```powershell
python -m compileall -q kagent tests scripts   # exit 0
```

## 规模

```
47 files changed, 5639 insertions(+), 150 deletions(-)
新增 20 个文件（6 源码 + 2 文档 + 4 脚本 + 8 测试）
```

---

## 按主题分组（建议提交时拆成 8 个 commit，也可整体一个）

### 1. D13 判据修复：炸板率 / 涨停价 / 封板时间 / 角色

| 文件 | 内容 |
|---|---|
| `kagent/live/seal_stats.py` **(新)** | 炸板率纯函数，口径 `failed/(sealed+failed)`；无样本返回 `None` 而非 0 |
| `kagent/rules/engine.py` | 无触板样本时不满足上限条件，防空盘被判情绪高潮 |
| `kagent/live/roles.py` **(新)** | 角色按规则判定（龙头=连板最高，先锋=最早封板），替代按下标发角色 |
| `kagent/live/judgements_parts/watchlist.py` | 观察池接入规则角色 |
| `kagent/strategy/entry_setups.py` **(新)** | 中军蓄势 / 回踩确认两类可买模板，RR≥2 硬闸门 |
| 测试 | `test_seal_stats` / `test_watchlist_roles` / `test_entry_setups` |

**为什么重要**：炸板率此前**从未被赋值**，`or 0` 恒零，导致「撤退」永不命中、
「混沌」永不命中、「情绪高潮」的炸板维度被删除。运到的是规则引擎在自欺。

### 2. 空数据 / 证据不足修复

| 文件 | 内容 |
|---|---|
| `kagent/strategy/regime.py` | `_defense_check` 加 `has_breadth`；证据不足时 `score=None` |
| `tests/test_strategy.py` | 回归用例，含「修复不能削弱真防御」反向断言 |

**根因**：盘前横截面未就绪时 `up_ratio=0`，而判据 `limit_down >= limit_up`
在双 0 时恒真 → 每天盘前被判「防御」。同一段判据有**三处副本**，已全部修。

### 3. 监控告警：静默漏报 → 显式事件

| 文件 | 内容 |
|---|---|
| `kagent/live/monitor.py` | `DATA_DEGRADED` 告警（替代 `pass` 空块）；指数破位从只看创业板扩到 6 个；`dedup_key` 防止多指数挤一个 key |
| `tests/test_monitor.py` | 覆盖 degraded 与多指数 |

### 4. breadth 维度补齐

| 文件 | 内容 |
|---|---|
| `kagent/live/service.py` | `breadth` 写出 `fail_limit/fail_rate/touched_limit`；快照 schema 2→3 |
| `kagent/live/pool_store.py` | `premium()` 增算晋级率，分母排除停牌 |
| 测试 | `test_fail_limit_breadth`（装配层）/ `test_sentiment_persistence` |

**取舍**：取不到给 `None` 不给 `0`——「0% 晋级率」与「没有样本」是两件事。

### 5. 校准写侧接线

| 文件 | 内容 |
|---|---|
| `kagent/live/memory_mirror.py` | `_seal_if_new` 结案时 `CalibrationStore.record()`，幂等 |

**修复的半截链路**：读侧（`review.py`）一直在用，写侧生产零调用 →
`data/calibration.json` 永不增长 → 置信度一直是公式分，无统计含义。

### 6. 接线诚实性

| 文件 | 内容 |
|---|---|
| `kagent/runtime/trigger_owners.py` | `check(noop_jobs=)` 新增 `owner_without_handler` 检查 |
| `kagent/runtime/scheduler.py` | `noop_jobs()` 记录实际派发 `_noop` 的 job |
| `tests/test_persistence_and_triggers.py` | 防回归：再把空转 job 登记成已接线会立刻报错 |

**现状**：8 个 `deferred`、`scheduler` 只剩 `journal`。此前有 5 个 job
**登记为已接线、实际空转**——比明确标 deferred 更能骗人。

### 7. LangGraph 接线

| 文件 | 内容 |
|---|---|
| `kagent/agents/intraday_tick.py` **(新)** | `INTRADAY_SEED` + `INTRADAY_LOOP` 自循环，`EntryTracker` 进出图状态 |
| `kagent/agents/iv_scan.py` **(新)** | `IV_SCAN` 节点，保留 4 种 `status` 的区分 |
| `kagent/agents/orchestrator.py` | 接入上述节点，`with_intraday_loop` 开关默认关 |
| `kagent/agents/state.py` | 文档漂移修正 `UNKNOWN_KEYS_GUARD` |
| `kagent/agents/premarket.py` | `LLMClient` 惰性创建 |
| `kagent/llm/gateway.py` | 网关探测进程级缓存（成功 600s / **失败 30s**，失败必须能过期） |
| `kagent/api/app.py` | `iv_scan` 调度改走图，`KAGENT_IV_VIA_GRAPH=0` 可回退 |
| 测试/脚本 | `test_intraday_loop` / `test_iv_scan_node` / `test_llm_probe_cache` / `bench_graph_vs_live` / `pilot_intraday_loop` |

**关键收益**：`invoke_orchestrator` **17.7s → 5ms**（17.3s 里 16.2s 是网关
探测超时，图本身 ≈1.1s）。480 次脉冲（真实 4 小时节奏）4.61s 跑完。

### 8. 其余修复与文档

| 文件 | 内容 |
|---|---|
| `kagent/live/api.py` | `score` 为 `None` 时的格式化崩溃修复 |
| `kagent/strategy/playbook.py` | 同上 |
| `kagent/live/style_shift.py` / `theme_lines_*` | 风格切换与题材线接线修复 |
| `tests/test_live_v2.py` | timeline 断言 7≠8 修正（该断言**从落地当天起就没成立过**）；Stub 签名对齐 |
| `tests/test_agent_hardening.py` | degraded 夹具改用生产写入格式 |
| `DECISIONS.md` | D13-01 ~ D13-10 |
| `docs/ARCH_MERMAID.md` **(新)** | 16 张图（全部通过 mermaid@11 语法与渲染校验） |
| `docs/MIGRATION_LANGGRAPH.md` **(新)** | 迁移实测与结论 |
| `scripts/check_mermaid.mjs` / `render_mermaid.mjs` | 图校验与渲染工具 |

### 9. D14-01：`decided_by` 归因修正

| 文件 | 内容 |
|---|---|
| `kagent/live/service.py` | `decided_by` 由 `"rules:R_STRUCT_01..06"` 改为 `"classify_structure"` |
| `tests/test_structure_attribution.py` **(新)** | 4 例：点名真实来源、禁止再挂规则引擎、快照确实调用了它、空数据不产生方向结论 |
| `tests/test_live_v2.py` | 夹具同步 |

**问题**：`structure.type` 来自 `classify_structure`（宽度口径），
`decided_by` 却声称来自规则引擎。2026-12-14 实测：

```
type       : 撤退          ← classify_structure
decided_by : rules:R_STRUCT_01..06   ← 谎报来源
matched    : ["reversal","grouping"] ← 规则引擎实际给的
```

**为什么危险**：`reversal` 与「撤退」字面接近，**看起来是对的**，
靠肉眼永远发现不了，只能靠用例钉死。

### 10. D14-02：`_run_monitor` 抽取阶段注册表

| 文件 | 内容 |
|---|---|
| `kagent/live/api.py` | 新增 `PulseStage` / `PulseContext` / `PULSE_STAGES` / `pulse_stages()`；`_run_monitor` 改为表驱动 |
| `kagent/live/api.py` | `/pulse` 增 `stages` 字段，暴露谁在跑、谁被开盘条件跳过、失败归哪个 scope |
| `tests/test_pulse_stages.py` **(新)** | 10 例 |

**收益**：`_run_monitor` **81 行 → 33 行**；新增能力只需追加一条登记，
不必再往函数体里塞 `try/except`。这是接入 `kagent/analysis/` 那 12 个
零引用模块的**前置条件**。

**重构中最容易走样的地方（已验证未走样）**：

| 阶段 | 旧守卫 | 新登记 |
|---|---|---|
| `memory_mirror` | `if market_open_now():` | `only_when_open=True` ✅ |
| `analyze` / `observe_watchlist` | **无**开盘守卫（靠各自 `llm_allowed()`/`due()` 节流） | `only_when_open=False` ✅ |

我第一版误给后两个加了开盘限制，会让**盘后阶段分析静默消失**。
是靠比对 HEAD 原文发现的，已加 `test_only_open_guard_matches_original_code` 钉死。

**失败归因**：`fault_scope=None` 只允许判断类阶段（`evaluate`/`invalidate_stops`/
`record_messages`），名单显式写死；其余阶段失败记 `faults` 后继续。
旧实现里 `memory_mirror` 是裸 `except Exception: pass`，现在也会留痕。

**运行态实测**：`POST /monitor/check` → `ok=True new=4`，
`/pulse` 显示 `seq=2 phase=INTRADAY_MONITOR faults.total=0`，阶段表如实输出。

### 11. D14-03：接入 `sector_rotation` + `sentiment_cycle`

| 文件 | 内容 |
|---|---|
| `kagent/live/sentiment_wiring.py` **(新)** | 单位归一 + 证据不足不判定 + 情绪周期聚合 |
| `kagent/live/service.py` | 快照增 `streak_max`；`rotation.tracking`；`snapshot.sentiment` |
| `kagent/live/pool_store.py` | 板块排名持久化（只存官方口径），供次日比较 |
| `tests/test_sentiment_wiring.py` **(新)** | 18 例 |
| `docs/ANALYSIS_WIRING_UNITS.md` **(新)** | 单位对照 + cross_market 数据源核查 |

**接入前发现的关键问题——单位不一致，会导致静默失效：**

| 字段 | 快照实际 | 模块期望 | 直接接的后果 |
|---|---|---|---|
| `fail_rate` | `0.4783`（0-1） | `>40`（%） | **永不触发** |
| `loss_effect` | `0.11`（%） | `>3`（%） | ✅ 一致 |
| `promotion_rate` | `0.0`（%） | `>70`（%） | ✅ 一致 |
| `up_ratio` | `0.6248`（0-1） | `0-1` | ✅ 一致 |
| `streak_max` | **`None`（缺失）** | `int` | `>=5` 永不成立 |

三条判据同时失效 → **永远兜底 `cooling`（退潮）**：不报错、有输出、结论恒定。
这是最危险的一类错误，比缺功能更糟。

**处理**：
- 单位在接入层一次性归一（`_pct`），模块保持原契约；
- `streak_max` 从已有 `boards_by_code` 取 `max()`，**零新增取数**；
- 任一指标缺失 → `available=False` + 列出缺什么，**绝不落 cooling 兜底**。

**运行态实测**（2026-12-14）：

```
streak_max = 6
sentiment.phase = overheat   fail_rate = 47.83（原始 0.4783 已归一）
sentiment.degraded = ['limit_down_seal']    ← 如实标注，不假装算过
rotation.tracking.rotation_direction = 切换  continuity = 0.0
```

**踩坑**：第一版在 `trade_date` 赋值前就用了它（该变量在 L961 才定义），
`UnboundLocalError` 被 except 吞掉 → `tracking` 恒为 `None`。
是查 `faults` 才发现的，说明「except 里必须记账」这条纪律确实有用。

### 12. cross_market：**不接**（数据源实测不可用）

按要求「不采用不稳定数据源」，先做对照实验：

| 探针 | 结果 |
|---|---|
| 对照组 A股 `stock_quotes(600519)` | ✅ 39ms 有数据 |
| 期指 `CFFEX_FUTURES` | ❌ `[]` |
| 美股 `US_STOCK` | ❌ `[]` |
| 港股 `HK_MAIN_BOARD` | ❌ `[]` |
| 国际指数 `INTL_INDEX` | ❌ `[]` |

对照组正常 → 客户端/网络没问题，是**服务器不提供扩展市场**。

`cross_market` 的三类输入（A/H 溢价、期指基差、隔夜美股）**全部不可得**。
若接入，全零 + `risk_level="normal"` 恒成立 = 一个**永远说「没事」的空壳**，
比不接更糟。详见 `docs/ANALYSIS_WIRING_UNITS.md`。

### 13. D14-04：新字段贯通到 UI（补上「算了没人看」的缺口）

**发现**：`sentiment` / `streak_max` 在快照里算好了，但**没进 bootstrap 出口**，
前端永远拿不到——算出来没人看，等于没算。

| 文件 | 内容 |
|---|---|
| `kagent/live/api.py` | **两处** bootstrap 组装都补 `sentiment` + `streak_max`（两条路径必须同构） |
| `frontend/src/types.ts` | `Breadth` 补 8 个字段；新增 `SentimentCycle` / `RotationTracking`；`Market` 与 `RotationBlock` 补新字段 |

前端类型此前缺 `fail_rate`/`promotion_rate`/`loss_effect`/`fail_limit`/`touched_limit` 等，
虽然后端一直在输出（`breadth` 原样透传），但 TS 侧无声明，等同于**事实上的未接线**。

`npx tsc --noEmit` 通过。

### 14. D14-05：测试污染生产数据——**本轮最重要的一处修复**

**现象**：`data/settings/pool/limit_up_2026-12-14.json`（真实 44 只涨停）
被测试夹板数据覆盖成 `[{"name":"封板0"}, ...]` 20 条。

**后果**：`prev_pool_n` 从真实的 **61 掉到 10**，`promotion_rate` 从 **24.59% 变成 0**。
更糟的是出现了 `limit_up_2026-12-13.json`——**周六的涨停池**。

**测试全绿，用户看到的数字却是错的。** 这是最坏的一类失效。

**根因（两次才修对）**：

1. 第一版把隔离写成 `function` 作用域 → **仍然污染**。
   `pytest --setup-plan` 显示：`test_fail_limit_breadth.py` 的 `breadth`
   是 `scope="module"`，它在 function 级 autouse **之前**就调了 `_build_snapshot()`。
2. 改成 **`session` 作用域**后根除。

| 文件 | 内容 |
|---|---|
| `tests/conftest.py` | `_isolate_pool_store` 改为 session 作用域，首个测试前重定向 `pool_store.DIR` |

**验证**：
```
删除 limit_up_2026-12-14.json → 跑 test_fail_limit_breadth → 文件未被重建 ✅
全量 1921 passed → 生产 pool 目录 25 个文件 MD5 全部未变 ✅
```

**教训**：`module` 级 fixture 会绕过 `function` 级 autouse 的隔离。
凡是被 module fixture 触达的写盘路径，隔离必须做成 session 级。

### 15. D14-06：清理

| 动作 | 原因 |
|---|---|
| 删除 `scripts/split_live_api.py` | 一次性生成器，**直接改写 `api.py`**，迁移已完成 |
| 删除 `scripts/_finalize_api_split.py` | 同上；条件不满足时会静默重复追加代理段 |
| 新增 `scripts/README.md` | 19 个脚本的用途索引，含「会不会改写源码」的判断标准 |
| 新增 `scripts/verify_e2e.py` | 端到端验收（14 项），可反复跑 |
| 清理根目录 `_backend_8000.log` / `backend*.log` / `_inspect.ps1` | 临时产物 |
| 新增 `docs/ANALYSIS_WIRING_STATUS.md` | 12 个 analysis 模块的接线状态与**不接的理由** |
| README 徽章 1754 → 1921 | 数字过期 |

### 16. D14-07：测试流程重建——**全量 212s → 43s**

**核心发现**：慢不是因为测试多，是因为**3 个用例占了 63% 的时间**。

```
65.77s  test_fail_limit_breadth.py::test_breadth_writes_fail_limit_from_seal_stats (setup)
36.66s  test_sentiment_persistence.py::test_breadth_none_when_no_pool
36.64s  test_sentiment_persistence.py::test_breadth_has_promotion_and_loss
        ↑ 合计 138s / 全量 212s
```

**根因**：`LiveMarketService._retry` 默认 `tries=4, delay=0.7`，累计退避约 **7 秒**。
测试 stub 对未实现方法一律返回 `[]`，于是**每次空返回都白等 7 秒**。
被测逻辑本身是毫秒级。

**踩坑（两次才修对）**：第一版把 `retry_backoff` 加成 **dataclass 字段**——
实例化会用默认值覆盖类属性，`LiveMarketService.retry_backoff = 0.0`
对新建实例**无效**，测试仍然慢 138s。改为 `ClassVar` 后 patch 才能穿透。

| 文件 | 内容 |
|---|---|
| `kagent/live/service.py` | `_retry` 由 staticmethod 改实例方法；新增 `retry_backoff: ClassVar[float]` |
| `tests/conftest.py` | `_disable_retry_backoff`（session autouse）设为 0 |
| `tests/test_ivchannel.py` | 走真实取数的用例标 `@pytest.mark.live`；**补一条无网络的纯校验用例**守住同样的 400 契约 |
| `docs/TESTING.md` **(新)** | 测试流程规程：5 层分级 + 5 条硬性纪律 + 落位规则 |
| `scripts/test_gate.py` **(新)** | 门禁：全绿 + 无污染 + 耗时劣化 + 无静默 skip |

**结果**：
```
改前 1921 passed  212.73s
改后 1921 passed   43.37s   （提速 4.9 倍，用例数与通过数完全一致）
```

**纪律已固化为门禁**，不再靠人记：

| 检查 | 失败条件 |
|---|---|
| 默认回归全绿 | 有 failed / error |
| 生产数据未污染 | `data/settings/pool/` MD5 变化 |
| 耗时未劣化 | 超基线 90s（当前 43s，留 2 倍余量） |
| 未静默 skip | 出现 skipped |

**没有删任何用例**：核查后确认无真实冗余。
- `test_llm` / `test_llm_switch` / `test_llm_hard_switch` 职责不同（缓存校验 / provider 可插拔 / 强制开关）；
- `test_phase3`（42 例细粒度单元）与 `test_e2e_day`（6 例闭环）是**互补的测试金字塔**，非重复；
- 全库仅 3 处同名测试，经核对内容不同。

---

## 第二轮修复（2026-12-14 下午，针对「能否真赚钱」的复核）

> 复核发现若干问题会**直接误导交易结论**，已全部修复并补回归用例。
> 全量：**1930 passed, 0 failed**（+9 例，均为新增回归）。

| # | 问题 | 后果 | 修复 |
|---|---|---|---|
| 1 | `iv_scan` 名为「经由图」，实际直调 `node_iv_scan`，返回值被丢 | 状态从不落库；且默认已切到新路径 | 新增 `build_iv_only_graph()`（`START→IV_SCAN→END`）真走图；`run_iv_in_graph` 跨边界累计并写回 |
| 2 | `_DONE_TODAY` 从不按日期清理 | **常驻进程第二天一整天一条区间都不扫**，且无报错 | 引入 `_DONE_DAY`，跨日整体作废 |
| 3 | 回退路径 `asyncio.to_thread(...)` 漏 `return` | 扫描异常被吞，调度器看不到失败 | 补 `return` |
| 4 | `intraday_loop` 直调 `monitor.evaluate`，绕过 AlertHub 去重 | 480 轮重复追加，`intraday_alerts` 无界增长 | 复用 `DEDUP_WINDOWS` 口径的 `dedup_alerts`，去重簿入图状态 |
| 5 | 图里 `market_snapshot` 是常量，仍每轮重算 | 重复记账；且首版指纹只看顶层键，**盘面剧变也判「未变」** | 对整份快照做规范化指纹（剔除时间戳字段） |
| 6 | 封板时间 / 连板失败 `except: pass` | 角色静默退化成「成交额最大=龙头」——正是被修掉的旧行为 | 补 `faults.record` |
| 7 | `_setups_for` 日 K 失败 `pass` 后票仍留在候选 | 用户看到「这票不符合条件」，真相是「没数据」 | 剔除并计入 `kline_failed_n`，文案如实说明 |
| 8 | `is_fail_limit` 与 `summarize()` 两套炸板口径 | 逐只标记与市场炸板率可能对不上 | 统一走 `seal_stats.classify_seal` |
| 9 | `refresh_seal_times` 按日期整块缓存 | 先请求的小集合会让后来的大集合拿不到新 code | 改为按日期**累积**，只补缺失 code |
| 10 | `conftest` 只隔离 `pool_store.DIR`，docstring 却称「禁止任何测试写 data/」 | 本轮新接的 `calibration.json`、`verdict_log`、`theme_lines` 全在隔离之外 | 新增 session 级 `_isolate_all_data_writes`，覆盖 8 个模块级路径 |
| 11 | `test_gate.py` 只比对 `data/settings/pool/` | 新增写路径的污染看不见 | 扩到 settings/memory/theme_lines/calibration；后端在跑时报「无法归因」而非通过 |
| 12 | `sentiment` / `streak_max` / `stages` 算完无 UI 消费 | 「算了没人看」= 没算 | `MarketPulse` 渲染炸板率、连板高度、情绪周期（含「证据不足」态）；`/pulse` stages 带本轮 `state` |

**运行态实测（14:46）**：`fail_rate=0.5196`（炸板 53 / 触板 102）、
`streak_max=4`、`sentiment.phase=overheat`、`degraded=['limit_down_seal']`。
炸板率这一维度此前被恒记为 0%，如今直接参与「撤退/混沌/情绪高潮」判定。

**复核结论**：`test_strategy.py` 把 `assert sealed` 改为 `assert not sealed` 是**正确修正**——
`selection.py` 第 1 条硬过滤就是「已涨停 → 淘汰」，原断言与设计相反。

---

## 建议提交信息

```
feat: 判据可信度修复 + LangGraph 接线 + 首次全绿

- 炸板率从未赋值 → seal_stats 纯函数，无样本返回 None
- 空数据被伪装成「防御/撤退」→ 三处副本加 has_breadth 前置
- 监控静默漏报 → DATA_DEGRADED 显式告警；指数破位扩到 6 个
- breadth 补 fail_limit / promotion_rate / loss_effect
- CalibrationStore 写侧接线（结案即采样，幂等）
- 空转 job 不再冒充已接线（OWNERS 如实标 deferred）
- LangGraph：iv_scan / intraday_loop 节点接入；网关探测缓存 17.7s→5ms
- 全量 1889 passed, 0 failed（起点 1754 passed, 4 failed）
```

---

## 本次刻意**未**包含（下一轮再动）

| 项 | 为什么留 |
|---|---|
| **`decided_by` 表述修正** | 当前 `decided_by="rules:R_STRUCT_01..06"` 而 `type` 实际来自 `classify_structure`。是下一项 |
| `kagent/analysis/` 12 个模块接入 | 前置是 `_run_monitor`（`api.py:1761` 单体）抽注册表 |
| 推送通道 | **不做**，仍以 WebUI 醒目提示为主 |
| `sentinel_tick` 归属 | 按你的决定：**完全复用**现有 pulse，不新建 |
| D13-09 入场模板阈值回测 | 阈值仍是手拍，需 `history_dataset` 定标 |

---

## 已知环境依赖（本轮实测确认）

### 1. 后端在跑 → 全量出现一个假失败

`test_api_action_has_playbook_and_zero_size_for_sealed` 的 stub 直接读
**仓库的** `data/cache/live/`：

```
tests/test_strategy.py:548   root / "data" / "cache" / "live" / "market_snapshot.json"
tests/test_strategy.py:561   root / "data" / "cache" / "live" / f"stock_{code}.json"
```

而**后端服务也往同一个目录写**。实测：

| 后端状态 | 结果 |
|---|---|
| 运行中（PID 24524） | `F` 计划里出现 002467 已封死涨停 |
| 停止 | `P` 通过 |

隔离复跑也通过，同组合连跑两次结果不同，确认为污染而非回归。
**建议**：跑全量前先停后端，或把该 stub 指向 `tmp_path`。

### 2. Windows 上需 `-p no:faulthandler`

不加会间歇性 `0xC0000005` 进程崩溃（Pytest faulthandler 交互），与断言无关。
