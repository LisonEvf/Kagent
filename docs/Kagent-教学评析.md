# Kagent 项目教学评析

> 本文**只依据仓库代码**（`kagent/`、`shadow_run/`、`scripts/`、`tests/`、`run_backend.py`、`pyproject.toml`、`docs/` 下的规格与规范）写成。README 与 DECISIONS 中的自述一律**不作为证据**，凡引用必然给出文件与行号；凡是"读代码能直接证伪或至少存疑"的，单列为"存疑/欠缺"。
>
> 校验时间点：全量 `python -m pytest tests -q` → **923 passed in 15.81s**（66 个测试文件、871 个 `def test_`、参数化后 923 例；`addopts` 默认排除 `live` / `integration` 标记）。
>
> 规模：`kagent/` + `shadow_run/` + `scripts/` + `tests/` 共 213 个 py 文件、约 3.4 万行；前端 `frontend/src` 28 个文件。

---

## 0. 先给一张"这项目到底是什么"的名片

一句话：**它不是聊天式 Agent，而是一个"被 Agent 包了一层"的盘后复盘 / 盘中验证工作台**——数据从 opentdx 来，判断由规则算，LLM 只负责写叙述，人在环上按确认键，全程不下单。

| 维度 | 结论 | 证据 |
|---|---|---|
| Agent 编排 | LangGraph `StateGraph`，11 节点 + 条件边 + `interrupt()` 人工挂起 | `kagent/agents/orchestrator.py:513-576` |
| LLM 定位 | **只生成文本**，结构/阈值/风控一律不经过模型 | `kagent/config.py:34-63`、`kagent/llm/validation.py:76-110` |
| 量化核心 | 规则引擎 7 档结构判定 → 4 因子 regime → 门控 → 凯利 → 纸面账户 | `kagent/rules/engine.py`、`kagent/strategy/*.py` |
| 数据源 | `opentdx==0.2.4`（只读行情），无任何券商下单接口 | `pyproject.toml:10`、全文无下单 SDK |
| 交付形态 | FastAPI + SSE + React 工作台 | `kagent/live/api.py`、`kagent/api/sse.py` |
| 质量门 | 923 例离线测试；每处业务决策都有对应回归用例 | `tests/`（66 文件） |

---

# 第一部分 · Agent 开发视角

## 1.1 架构分层：一张代码地图

```
kagent/
├── contracts/      数据契约（pydantic v2，plan §7 的落地）      ← 全系统唯一"话术标准"
├── agents/         9 个业务 Agent + 状态机 + 去重 + 事实裁决
├── rules/          结构规则引擎 / 质量闸门 / 阈值
├── llm/            provider 适配（openai / gateway / offline）+ 六道校验 + 叙述白盒
├── data/           DataAdapter（live→fixture 降级）/ 分板涨跌停 / 归一分发
├── memory/         四层记忆（episodic / working / semantic / procedural）+ 历史归档
├── runtime/        调度器（APScheduler）+ 运行驱动 + 时钟 + 单写者
├── live/           实时层：快照服务 / 判断引擎 / 告警 / 验证引擎 / 脉冲 / API
├── strategy/       策略层：regime / gating / kelly / actionability / playbook / 纸面账户
├── metrics/        置信度校准 / 行动汇总 / 证据渲染
├── rsi/            反思-改进（InsightRule，需人工确认）
└── api/            FastAPI app + 事件总线 + SSE
```

**值得学的一点**：`contracts/` 是一个**先于实现写出来的词汇表**。`kagent/contracts/base.py` 定义 `UnifiedEnvelope`（`inputs` / `reasoning_chain` / `rules_hit` / `conclusion`），所有 Agent 的产出都往里填。这解决了 LLM 系统最常见的病——"每个模块自定义一套 JSON，前端和审计都看不懂"。

```python
# kagent/contracts/base.py（UnifiedEnvelope 的字段骨架，示意）
class UnifiedEnvelope(BaseModel):
    agent_id: str
    inputs: list[InputRecord]           # 每个输入：field / value / source / quality / derived
    reasoning_chain: list[ReasoningChainStep]  # step / input_field / rule / conclusion
    rules_hit: list[RuleHit]            # rule_id / result / detail / evidence
    conclusion: ...
```

`derived` 与 `quality` 两个字段是整个系统的"元数据脊柱"：前者标"这个数是算出来的不是采来的"，后者标"这个数可信不可信"。后面所有的降级逻辑都挂在这两个字段上。

---

## 1.2 状态机：LangGraph 用得对不对？

### 做得好的部分

**(1) 状态键的"白名单守卫"——这是 LangGraph 项目最容易踩的坑，它踩过并修好了。**

LangGraph 对 `TypedDict` 中未声明的键会**静默丢弃**。丢一个键，整条状态机不报错地"空转"。代码里对此有明确的防御：

```python
# kagent/agents/state.py:105-117
UNKNOWN_KEYS_GUARD = set(AgentState.__annotations__)

def _validate_initial(initial: dict) -> dict:
    unknown = set(initial) - UNKNOWN_KEYS_GUARD
    if unknown:
        raise ValueError(f"未知状态键（会被 LangGraph 静默丢弃）：{sorted(unknown)}。")
    return initial
```

并且注释里写清了当初丢的是哪两个键（`sector_anomalies` → Sentinel 早退、`journal_entry` → 收盘无日志）。**失败模式 + 根因 + 守卫，三件一起写进代码**，这是很成熟的做法。

**(2) 累加器语义用对了。**

```python
# kagent/agents/state.py:98-102
signal_events: Annotated[list[SignalEvent], operator.add]
discussion: Annotated[list[dict], operator.add]
verification_records: Annotated[list[dict], operator.add]
conflict_records: Annotated[list[dict], operator.add]
```

四个"只追加"的通道用 `operator.add`，其余状态用默认覆盖语义。这个划分是清晰的：**过程性证据追加，当前态覆盖**。

**(3) 人工中断做成了"配置开关"而非"全局开关"。**

```python
# kagent/agents/orchestrator.py:37-46
def _human_in_the_loop_enabled() -> bool:
    from langgraph.config import get_config
    return bool(get_config().get("configurable", {}).get("human_in_the_loop"))
```

同一份图，全自动闭环（`invoke_orchestrator`）与人工闭环（`run_day_checkpointed`）走不同 config，互不干扰。`kagent/runtime/driver.py:69-115` 用 `while _interrupts(result): ... Command(resume=...)` 循环消费中断，是 LangGraph HITL 的标准写法。

**(4) 状态机有终局，且终局是"降权"而非"崩溃"。**

`OPEN_VERIFY` 证伪且有持仓 → `RISK_HALT`；`INTRADAY` 双维度风格切换 → `RISK_HALT`；`PLAN_READY` 成本超预算 → 直接 `CLOSE`。`RISK_HALT` 节点只允许减仓建议（`orchestrator.py:469-477`）。**风险路径是显式建模的节点，而不是 try/except 里的异常**。

### 做得不好 / 值得改进的部分

**(1) `recursion_limit` 只在 `invoke_orchestrator` 里设，`run_day_checkpointed` 另设一份——同一个"防死循环"参数分散在两处。**

```python
# orchestrator.py:585   invoke_orchestrator
config = {"recursion_limit": RECURSION_LIMIT}
# driver.py:92-95       run_day_checkpointed
config = {"recursion_limit": RECURSION_LIMIT, "configurable": {...}}
```

目前两处一致（都是 50），但这是一个**会漂移的重复常量**。更稳妥的写法是在 `compile_orchestrator` 里把默认 config 收口。

**(2) 节点函数内部大量 `from kagent.agents.xxx import Yyy` 局部导入（88 处函数内导入）。**

这是为了切断循环依赖（`orchestrator` ↔ 各 Agent ↔ `contracts`），但代价是：**导入错误只会在运行时暴露**，且 IDE 的静态分析、`ruff` 的 TID 规则都看不到这些依赖。教学角度更推荐把这些 Agent 用"注册表 + 依赖注入"的方式在 `build_graph()` 里一次性装配：

```python
# 更好的写法（示意）
def build_graph(agents: AgentRegistry | None = None) -> StateGraph:
    reg = agents or default_registry()
    graph.add_node("AFTER_HOURS", partial(node_after_hours, reg=reg))
```

**(3) `interrupt()` 的 resume 值在各节点处语义不统一。** `PLAN_READY` 处读 `{"confirmed": bool}`（`orchestrator.py:104-107`），`AUCTION` 处"resume value 任意，此处仅记录"（`orchestrator.py:171-172`）。**同一种机制两套语义**，调用方必须记住哪个节点要传什么。建议统一成一个 `HumanDecision` 契约（项目里其实已经有 `kagent/contracts/human_decision.py`，但 orchestrator 没用上——这是一个现成的统一点被跳过了）。

---

## 1.3 硬边界：LLM 不能做什么，代码是怎么保证的

这是本项目**最有教学价值**的部分。它把"LLM 只做文本、不做决策"从口号变成了**六道校验 + 一道反向比对**。

```
LLM 输出
  ├─① schema_valid   按 registry 里注册的字段→类型严格校验     validation.py:56-66
  ├─② field_refs     reasoning_chain.input_field 必须在白名单   validation.py:103-109
  ├─③ forbidden_words 买入/卖出/加仓/减仓/满仓/清仓/建议仓位…   validation.py:77-90
  ├─④ format_ok      guess 必须匹配「若…则…否则…」可证伪句式    validation.py:93-100
  ├─⑤ consistency    LLM 给的 structure_type ≠ 规则引擎判定 → 降级 validation.py:69-74
  └─⑥ length_ok      输出长度不得超预算                          validation.py:156-157
     任一失败 → 重试一次 → 再失败 → 规则模板 fallback
```

关键的一行是这个**反向比对**：

```python
# kagent/llm/validation.py:69-74
def structure_conflict(parsed: object, expected: str | None) -> bool:
    """LLM 输出若显式给出 structure_type 且与规则引擎判定不一致 → 判定冲突"""
    if not expected or not isinstance(parsed, dict):
        return False
    st = parsed.get("structure_type")
    return isinstance(st, str) and st != expected
```

它不只校验"格式对不对"，而是校验"**LLM 有没有偷偷越权做判定**"。预期值 `expected_structure` 由 `ReviewAgent` 从规则引擎传入（`kagent/agents/review.py:163`）。

`live/narrator.py` 还要再加一层更细的**数字白名单**：模型生成的文本里每一个数字都必须出现在事实表里，并带语境上限（"涨停 9999 家"这种会因超过 1500 被判定为编造）：

```python
# kagent/live/narrator.py:78-84
_CONTEXT_LIMIT = [
    (re.compile(r"(涨停|跌停|家数?|高开家数|炸板)"), 1500, "涨停/跌停家数"),
    (re.compile(r"(只|只票|家)"), 6000, "个股计数"),
    ...
]
```

**教学要点**：约束 LLM 不要靠 prompt 求它别乱说，要靠 **prompt 说 + 输出侧校验 + 失败降级** 三条腿。这个项目三条腿都有，而且第 5 道（一致性）是反向的——它防的是"模型答对了格式但答错了立场"。

### 但这套边界也有缺口

**(1) 兜底捕获写得多（96 处 `except Exception`）。** 其中 `live/api.py` 的脉冲链路里连续多层 `except Exception: pass`：

```python
# kagent/live/api.py:1229-1232
try:
    _paper_run()                       # 纸面账户自动成交
except Exception:  # noqa: BLE001 - 纸面执行失败绝不影响监控
    pass
```

从"监控不被拖垮"的角度是对的；从"可观测性"的角度是错的——**纸面账户静默失败，用户只会看到"今天没交易"，而分不清"剧本说别买"和"代码崩了"**。至少应把异常计数进 `_pulse_state` 并在 UI 上亮黄灯。

**(2) `fallback` 之后把校验结果改写成"全绿"**：

```python
# kagent/llm/client.py:154-159
validation = LLMValidation(
    schema_valid=True, field_refs=True, forbidden_words=True,
    format_ok=True, consistency=consistency_ok, length_ok=True,
    errors=[...] + ["降级为规则模板"],
)
```

`errors` 保留了原因，但六个布尔量全变成 `True`。**下游若只看布尔量，会把"降级"读成"通过"**。更清楚的写法是加一个显式的 `degraded=True` 字段。

**(3) `LLMClient` 的缓存 key 不含 prompt 正文。**

```python
# kagent/llm/client.py:53-55
blob = f"{prompt_id}@{prompt_version}:{model}:{temperature}"
```

只用了 `prompt_id + version`。只要有人改了 prompt 模板但忘了 bump `version`，**就会命中旧缓存返回旧结果**——这正是"改了 prompt 没生效"这类疑难杂症的最常见根因。key 里应当包含 `hash(context)`。

---

## 1.4 Agent 间的"共识机制"：三处值得单独讲的实现

这个项目没有用多 Agent 互相辩论的套路，而是用了三种"便宜且可验证"的协作：

### (a) 风控否决权：`passed=False` 即不可越过

```python
# kagent/agents/risk.py:70-75, 141-143
pool = plan.watchlist.get("L1_market", []) or []
is_buy = intent.direction == "buy"
is_new_buy = is_buy and not is_t_trade
...
passed = len(blocks) == 0
return RiskVerdict(passed=passed, blocks=blocks, reasons=reasons)
```

R1–R10 全部是纯布尔判定，**没有一处调用 LLM**。且签名是"从上下文取参"（`plan` / `market` / `data_quality` 强制入参），**故意不提供默认值**——注释里写明这是为了"杜绝 fail-open"（`risk.py:7-15`）。这是整个项目里最像"工程纪律"的一段代码：**风控的默认值必须是"拦"，不能是"放"**。

### (b) 事实冲突裁决：同节点双源交叉校验

```python
# kagent/agents/orchestrator.py:210-237
if state.get("holdings"):
    authoritative = recheck_open30_result(...)      # 用原始输入重算
    conflict = resolve_fact_conflict(...)           # 与缓存结论比对
```

`conflict.py` 的语义是"谁与权威数据源一致、是否升级风险"，**不修改 verdict 本身**。这是一个很克制的设计：交叉校验只留痕，不篡改下游结论，避免"校验器本身成为新的不透明决策源"。

**但这里有个实现瑕疵**：`side_a=verdict.result, side_b=verdict.result`（`orchestrator.py:225-226`），两侧传的是同一个值，注释说"同节点双源：开盘重算 vs 缓存结论"——**实际上并没有第二个源**。这样 `resolve_fact_conflict` 永远会判"一致"。这段目前是"看似在交叉验证，其实在自证"。要么真去读一份缓存结论，要么删掉这段以免误导。

### (c) 事件去重：从"内存缺陷"到"SET NX EX"

```python
# kagent/agents/event_dedup.py:79-83
def acquire(self, key: str, ttl_ms: int, now_ms: float | None = None) -> bool:
    ex = max(1, ttl_ms // 1000)
    val = self._r.set(f"{self._prefix}{key}", 1, nx=True, ex=ex)
    return bool(val)
```

配合 `get_dedup()` 长生命周期单例（`event_dedup.py:167-176`），修掉了"每次重建实例 → 去重永远失效"的经典 bug。并且保留了 `now_ms` 注入点，使去重逻辑可以**脱离真实时间做单测**——这是可测性的好习惯。

---

## 1.5 数据降级的"三级台阶"

这个项目对"数据拿不到怎么办"想得比大多数 LLM 项目清楚：

| 级别 | 机制 | 位置 |
|---|---|---|
| L1 内存 | TTL 内直接返回（分时段 30/45/120/300s） | `live/service.py:280-293` |
| L2 磁盘 | 陈旧快照 stale-while-revalidate，后台线程刷新 | `live/service.py:310-324, 333-349` |
| L3 质量闸门 | `data_quality != "ok"` → 验证强制 `pending`、风险 R10 拦截买盘 | `rules/quality_gate.py`、`risk.py:137-139` |

特别是 **R10**：

```python
# kagent/agents/risk.py:137-139
if is_buy and data_quality != "ok":
    _block("R10", f"数据质量 {data_quality}：拦截买盘（硬门禁）")
```

"数据不可信就别买"这条规则被写成了风控里的**独立规则编号**，而不是散落到各个调用点的 if。这是把"数据质量"提升为一等公民的正确做法。

**问题**：`quality` 是 `LiveMarketService` 上的一个**实例级可变字段**（`service.py:198-199`），每次 `cached()` 失败就置 `degraded`，成功一次就置回 `ok`（`service.py:263-269`）。**它描述的是"最近一次取数的成败"，而不是"当前这份快照的质量"**。高并发/多 key 共用时，A key 成功会把 B key 的 degraded 冲掉。应当把 quality 挂在快照对象本身上（它其实已经有 `meta.quality`，两套并存）。

---

## 1.6 测试策略：这是本项目最强的一块

**923 例、15.8 秒、完全离线**。拆开看几个设计：

1. **`conftest.py` 强制离线**：`LLM_GATEWAY_URL=""`、`KAGENT_API_TEST_MODE=1`（禁止在测试中写 `data/`）（`tests/conftest.py:11-16`）。**测试与生产环境不共享副作用**，这是"测试能跑一万次"的前提。
2. **区分标记**：`pyproject.toml:58-63` 定义 `live` / `integration` / `slow`，`addopts` 默认排除前两类。但实际 **0 处使用这些标记**——意味着"需要真实行情的测试"目前根本不存在（见第二部分）。
3. **回归用例都指向具体 bug**：`test_d5_dedup_single_writer.py`、`test_orchestrator_interrupt.py`、`test_scheduler_catchup.py`、`test_monitor.py` ……文件名即问题名。

**教学要点**：LLM 应用的测试难点在"输出不确定"。这个项目的解法是——**把不确定性全部挤到最外层（文本层），中间所有层都做成确定性纯函数**（`evaluate()` / `classify_regime()` / `kelly.compute()` / `evaluate_check()` 都是纯函数），于是中间层可以百分之百单测。

---

## 1.7 Agent 视角 · 优秀清单

| # | 优秀点 | 代表代码 | 为什么值得学 |
|---|---|---|---|
| A1 | 状态键白名单守卫 | `agents/state.py:105-117` | 把 LangGraph 最隐蔽的静默丢键变成显式报错 |
| A2 | 硬边界用校验而非 prompt 求 | `llm/validation.py` 六道 | 输出侧兜底 + 反向一致性比对 |
| A3 | 风控无默认值、无 LLM | `agents/risk.py:44-143` | 否决制 + 拒绝 fail-open |
| A4 | 人工中断用 config 开关 | `orchestrator.py:37-46` | 自闭环与 HITL 共用一张图 |
| A5 | 降级三级台阶 | `live/service.py` L1/L2 + `quality_gate` L3 | 数据不可信 → 结论变 pending 而非编造 |
| A6 | 纯函数化便于测试 | `monitor.evaluate` / `verify.evaluate_check` | 923 例离线测试的基础 |
| A7 | 去重后端可插拔 | `event_dedup.py` ABC + Redis/内存 | 单测可注入时钟，生产可跨进程 |
| A8 | 数字白名单防编造 | `live/narrator.py:78-84,93-104` | 比"禁止词"更强的幻觉防线 |

## 1.8 Agent 视角 · 欠缺清单

| # | 欠缺 | 证据 | 风险 | 建议 |
|---|---|---|---|---|
| B1 | 96 处 `except Exception`，脉动链路连续 `pass` | `live/api.py:1118-1232` | 静默失败不可观测 | 异常计数器 + 状态条黄灯 |
| B2 | fallback 后校验布尔全置 True | `llm/client.py:154-159` | "降级"被读成"通过" | 增 `degraded` 字段 |
| B3 | LLM 缓存 key 不含 prompt 正文 | `llm/client.py:53-55` | 改了模板不 bump 版本 → 命中旧缓存 | key 加 `hash(context)` |
| B4 | 冲突裁决两侧传同一个值 | `orchestrator.py:225-226` | "交叉校验"实为自证 | 真取第二源或删除 |
| B5 | `interrupt` resume 语义两套 | `orchestrator.py:104` vs `:171-172` | 调用方需记分支 | 统一用 `HumanDecision` 契约 |
| B6 | 88 处函数内导入 | 全仓 | 导入错误延迟到运行时 | 依赖注入 + 注册表 |
| B7 | `quality` 挂在 service 实例而非快照 | `live/service.py:198-199` | 并发下质量标记互相覆盖 | 只信快照自带的 `meta.quality` |
| B8 | 三处超 600 行的巨型模块 | `live/api.py` 1613、`live/judgements.py` 1226、`live/service.py` 992 | 认知负担、难以 review | 按职责切 router / 数据源 |
| B9 | 全局可变状态遍布 api 层 | `_cache/_narrative/_messages/_pulse_state` 等 10+ 个模块级 dict（`live/api.py:56-102`） | 进程重启即丢、多 worker 不一致 | 已有 `postgres_store`/`redis_store` 却未接线 |
| B10 | 两套调度并存 | `runtime/scheduler.py`（APScheduler，9 job）+ `live/pulse.py`（后台线程） | 谁负责触发说不清 | 明确"离线闭环走 scheduler，在线看板走 pulse" |

---

# 第二部分 · 量化分析视角

## 2.1 策略链条总览

```
盘面快照 ──► ①结构判定(7档)  ──► ②市场状态(4因子 regime)  ──► ③判断门控(5卡投票)
                                      │
                                      ▼
       ④可执行性(TRADED/SEALED/…) ──► ⑤凯利仓位 ──► ⑥今日决策卡 playbook
                                      │
                                      ▼
                  ⑦纸面账户成交 ──► ⑧T+1/3/5 兑现 ──► ⑨盈亏归因 ──► ⑩教训提案(人工确认)
                                      ▲                                    │
                                      └──────── 胜率/盈亏比 回流 ◄──────────┘
```

**先说结论**：这条链的**工程完整度远高于统计严谨度**。它能跑通、能自洽、能解释，但在"统计有效性"上还停留在**手工阈值 + 单日截面**的水平，没有回测、没有显著性检验、没有样本外验证。

---

## 2.2 ① 结构判定：一个诚实的 OR-rule 规则树

```python
# kagent/rules/engine.py:110-178（判定优先级，命中即返回）
1. reversal          fail > 0.25  or  advance < 1500  or  limit_down >= 10
2. euphoria          limit_up >= 80 and max_boards >= 5 and fail < 0.20
3. trend_continuation advance >= 3500 and limit_up >= 60 and limit_down <= 5 and |size_diff| < 1
4. grouping          top_sector_limit_up >= 8
5. speculation       max_boards >= 3 and limit_up < 40
6. chaos             limit_up <= 40 and fail >= 0.20
7. range_bound       （默认）
```

### 好的地方

**(1) 阈值是"命名 + 可覆盖"的，不是散落的魔数。** `RuleEngine.__init__` 把所有阈值收进 `self.t` 字典（`engine.py:46-62`），并通过 `thresholds` 参数覆盖——为"人工确认后改阈值"留了接口。

**(2) 置信度由"命中强度归一"给出，缺数据会扣分。**

```python
# kagent/rules/engine.py:86-87
base = self._base_confidence(st, snapshot, max_boards, top_sector_limit_up)
confidence = max(0.0, min(1.0, base - 0.15 * len(missing)))
```

缺一个输入扣 0.15，是可解释的、单调的。

**(3) 所有判定都留 `rule_hits` + `reasoning_chain`。** 每一条命中都带 `detail` 字符串，把当次实际的数值写进去（`f"撤退：炸板率{fail:.2f}>0.25 或 上涨{advance}<1500"`）。这不是给日志看的，是**给 UI 的证据抽屉看的**——用户能直接看到"为什么判成撤退"。

**(4) 代码自己承认了口径缺陷。** `_base_confidence` 里对 `reversal` 的注释：

```python
# engine.py:211-219
# OR 结构：取触发信号的最大强度
if st == "reversal":
    margins.append(...)
    ...
    return self._mean(margins) if margins else 0.5
```

注释写"取最大强度"，代码实际取的是 `_mean`。**注释与实现已经不一致**——这是"快速迭代 + 缺少类型/断言约束"留下的隐患。

### 欠缺的地方（量化角度更关键）

**(1) 规则树是"互斥 + 优先级"，但真实市场是"多标签"。** 一个 `reversal` 日完全可能同时满足 `chaos` 的条件，代码直接短路返回前者。**这意味着 7 档标签的统计口径不是均匀的**：`reversal` 覆盖了最宽的条件（OR 三个），会吸收掉大量本应归入 `chaos` 的样本。做标签统计（比如"reversal 日次日的胜率"）时，这一档的样本会被严重污染。

**(2) 阈值是绝对家数，跨市场环境不可比。** `advance >= 3500`、`limit_up >= 60` —— A 股上市公司数从 4000 到 5500 变化时，同样"上涨 3500 家"的含义完全不同。**应当归一化为占比**（`advance / n >= 0.8`），项目里 `breadth` 其实已经有 `up_ratio` 字段可用。

**(3) 没有阈值的历史校准。** 项目里有 `CalibrationStore`（`kagent/metrics/calibration.py`），但结构判定只用它做**置信度校准**（`review.py:74-76`），**阈值本身没有用历史数据反推过**。所有 0.25 / 0.20 / 80 / 60 都是先验值，没有一处在代码里能看到"这几个数是怎么定的"。

**(4) 没有单元测试覆盖"标签稳定性"。** `tests/test_rule_engine.py` 测的是单点行为（满足条件 A 出 reversal），但**没有"连续 250 个交易日，标签切换频率是否合理"**这类序列层面的测试——而这恰恰是规则树最容易出问题的地方（阈值卡在真实分布的双峰之间，会导致标签每两天翻一次）。

---

## 2.3 ② 市场状态 regime：全项目最有想法的一段

`kagent/strategy/regime.py` 的模块文档直接写出了设计动机：**旧的四档结构判定把"结构市"和"无主线轮动"吞进同一个"混沌"**，而这两类市场该做的事完全相反。于是引入四个因子：

| 因子 | 含义 | 权重 |
|---|---|---|
| `persistence` | 今日前 8 强概念在过去 5 日的持续度 | 0.40 |
| `concentration` | 涨停落在同一批概念并集内的比例 | 0.30 |
| `streak_max` | 最高连板高度 | 0.20 |
| `dominance` | 前 3 名成交额占候选池比例 | 0.10 |

### 好的地方

**(1) 缺因子不参与加权，而不是当 0 分。**

```python
# kagent/strategy/regime.py:273-280
pairs = [(W_PERSIST, factor_persistence(...), ok["persistence"]), ...]
active_w = sum(w for w, _, use in pairs if use)
score = round(_clamp(sum(w * f for w, f, use in pairs if use) / active_w), 3) if active_w else 0.0
```

这是**处理缺失值的正确姿势**。绝大多数人会写 `sum(w * f)`（缺失因子当 0 分），结果"数据取不到"被解释成"中性"，系统的置信度虚高。这里用**重新归一化分母**，并同时压低置信度、写 `warnings`、置 `fallback=True`。

**(2) 可用因子 < 2 直接判 `DATA_MISSING` 且禁止开仓。**

```python
# kagent/strategy/regime.py:90, 327-333
_MIN_FACTORS = 2
if n_avail < _MIN_FACTORS:
    return make(REGIME_DATA_MISSING, can_open=False, max_total=0.15, fb=True, ...)
```

**"证据不足就不下注"被写成了硬规则**，而不是打个警告继续跑。这是量化系统里最稀缺的品质。

**(3) 置信度公式显式区分"覆盖率"与"信号强度"。**

```python
# regime.py:300-302
coverage = n_avail / 4.0
signal = min(1.0, abs(score) / 0.5)
confidence = round(min(0.9, 0.15 + 0.75 * coverage * (0.5 + 0.5 * signal)), 3)
```

"我数据齐不齐"和"这个信号强不强"是两件事，乘起来才对。上限 0.9 也留了余量——**不宣称 100% 确定**，是好的统计态度。

**(4) 防御判据优先于结构判据。** `_defense_check` 先跑（`regime.py:204-216`），命中就直接 `DEFENSE` + `max_total=0`，不再谈结构。风险优先于收益，顺序对了。

### 欠缺的地方

**(1) 四因子的权重（0.40/0.30/0.20/0.10）没有任何依据。** 代码里没有注释说明这些权重的来源（对比下方 `kelly.py` 至少还写了公式出处），也没有任何"权重敏感性"分析。**权重是这类合成指标里最需要回测的东西**：换一组权重，`state` 的判定会明显改变，而下游的仓位上限是 `REGIME_MAX_TOTAL[state]`——权重直接等于仓位。

**(2) `_tri()` 是线性三段映射，因子与状态之间是硬编码的线性假设。**

```python
# regime.py:140-146
def _tri(value: float, hi: float, lo: float) -> float:
    mid = (hi + lo) / 2.0
    half = (hi - lo) / 2.0
    return _clamp((value - mid) / half)
```

`persistence=0.55 → +1`，`0.25 → -1`，中间线性。真实关系大概率不是线性（持续度 0.55 和 0.9 的区分度远小于 0.2 和 0.4）。**这里适合用分位映射**（按历史分位数映射到 [-1,1]），项目里没有。

**(3) 状态与仓位上限的映射是 6 个手写常数。**

```python
# regime.py:93-99
REGIME_MAX_TOTAL = {
    REGIME_STRUCTURE: 0.60, REGIME_ROTATION: 0.20, REGIME_TREND: 0.25,
    REGIME_DEFENSE: 0.0, REGIME_DATA_MISSING: 0.15,
}
```

从 60% 到 20% 是"拍"出来的。一个基准（"结构市"的期望收益与波动）从来没有被测量过。

---

## 2.4 ③ 判断门控：把"听谁的"变成四档

`kagent/strategy/gating.py` 解决了一个真实痛点：5 张判断卡各自发言，需要有人回答"今天听谁的"。

```python
# 判定顺序（gating.py:118-183）
① 否决：最强 DEFEND 卡 conf ≥ 0.60 且 ≥ 最高 ATTACK conf → HOLD_ONLY
② 分歧：存在 ATTACK ≥0.60 与 DEFEND ≥0.60 → CONFLICT（仓位 ×0.5）
③ 单边看空 → HOLD_ONLY
④ 观望占比 ≥60% → CONFIRM_ONLY（仓位 ×0.35）
⑤ 有明确 ATTACK → OPEN
⑥ 全是弱信号 → CONFIRM_ONLY
```

### 好的地方

**(1) 判定顺序被认真讨论过，并修正过死代码。**

```python
# gating.py:44-48
# 「看空」与「否决」是两回事：
# - DEFEND 卡置信度 ≥ VETO_CONF 且很高（≥ 看多卡）→ 直接否决…
# - …旧实现把 CONFLICT 判定放在否决之后，导致「否决」永远先命中、CONFLICT 成了死代码。
```

这是**分支顺序 bug 的教科书案例**：两个条件有包含关系时，宽的那个必须先排除窄的，否则窄的分支永远不可达。而且它有对应的测试（`tests/test_strategy.py`）。

**(2) 每条结论都带 `cited`（引用了哪几张卡）与 `reason`。** 门控不是黑箱，是"有出处的投票"。

### 欠缺的地方

**(1) 投票规则是"硬阈值 + 硬规则"，没有任何加权平滑。** 0.59 和 0.61 的 DEFEND 卡得到完全不同的结论。实务上应该做**软加权**（如各卡 conf 的加权平均 + 一致性惩罚），或者在边界处给出"不确定"档。

**(2) 「多数观望 = 不行动」在数学上站不住。** 60% 观望就否决一张 0.90 的 ATTACK 卡——这相当于把"5 张卡等权"，而 5 张卡之间**高度相关**（都基于同一份快照、同一批指数）。**等权投票在相关信号下等价于放大噪音**。理想做法是先做因子正交化（项目里 `hist_concept_query` 之类的工具其实提供了相关聚类的思路，但 gating 没用）。

**(3) `CONFLICT` 与 `HOLD_ONLY` 都乘 0 或 0.5，但两者的"后续"没有区分。** CONFLICT 时理论上应该"等待信息到来后重评"，代码里没有"重评触发条件"。

---

## 2.5 ④ 可执行性 actionability：全项目最"务实"的一个模块

```python
# kagent/strategy/actionability.py 五档
SEALED          收盘封在涨停价（现实买不到）
ONE_WORD        一字板（开=高=低=收=涨停价）
LIMIT_UP_OPEN   触板未封
EXTENDED        未涨停但涨幅 ≥ 分板涨停幅 × 0.7
TRADABLE        其余
```

### 好的地方

**(1) 它回答的是量化落地时最容易被忽略的问题：信号能不能变成成交。**

`seal_strength = 买一金额 / 成交额`（`actionability.py:93-104`），`≥0.10` 判"封单强 → 明日大概率一字"。最关键的一句：

```python
# actionability.py:181-185
why = [f"收盘封在涨停价 {lu_price:.2f}（{chg:+.2f}%）"]
if ratio is None:
    why.append("封单强度取不到（缺买一量/成交额），保守按「封死」处理")
    strong = True
```

**"缺数据时往保守方向猜"**——这是所有交易系统的正确默认值方向。

**(2) 无执行能力的标的，仓位强制归零。**

```python
# kagent/live/api.py:284-288
if not ex.tradable or ex.entry_unreachable:
    p["kelly"]["pct"] = 0.0
    p["kelly"]["binding"] = "untradable"
    p["kelly"]["reasons"].append("该标的今天买不到 → 建议仓位归零")
```

而不是"标注一下不可买入，仓位照给"。**信号与仓位的一致性被强制保证**。

**(3) 分板阈值表统一了 10cm / 20cm / 30cm / ST。**

```python
# kagent/data/limit_rules.py:31
LIMIT_PCT = {"MAIN": 0.098, "ST": 0.048, "GEM": 0.198, "STAR": 0.198, "BJ": 0.298}
```

以及配套的**一致性护栏**：

```python
# limit_rules.py:36-39 注释
# 价格口径说涨停、但涨幅比涨停阈值低超过 1 个百分点 → 判为 pre_close 与 close 不同源
# （跨日/合成数据），以涨幅为准。
```

这条护栏处理的是**回放数据里 `pre_close` 属于前一交易日**的经典陷阱。能想到这一层，说明作者是真的跑过真实数据、踩过坑。

### 欠缺的地方

**(1) 五档判定是"确定性分类"，没有给出"可成交概率"。** `SEALED` 在尾盘封板和 9:31 封板，次日开板概率差别很大；`LIMIT_UP_OPEN` 在 10:00 开板和 14:50 开板也完全不同。**代码没有用"封板时刻 / 封板持续时长 / 炸板次数"这些可得信息**，而这些恰恰是打板策略的核心特征。（`limit_up_pool` 里可能有时刻字段，`actionability` 没用。）

**(2) `EXTEND_RATIO = 0.7` 是统一常数。** 对主板 10% 就是 7%，对 20cm 就是 14%。但**主板涨 7% 和创业板涨 14% 在"次日回调概率"上并不等价**——20cm 票的波动率天然更高。应当按板块分别校准（项目里 `CHASE_OPEN_MAX_PCT` 已经分板了，`EXTEND_RATIO` 却没有）。

---

## 2.6 ⑤ 凯利仓位：公式写得对，但输入口径有问题

```python
# kagent/strategy/kelly.py:84-88, 160-171
def kelly_fraction(p_win, b):  return (b * p_win - (1.0 - p_win)) / b      # f* = (bp-q)/b
def edge_in_r(p_win, b):       return p_win * b - (1.0 - p_win)            # E = pb - q
...
if kf <= 1e-9:  → pct = 0.0  # 负期望不下注
eff_fraction = max(MIN_FRACTION, fraction * confidence)
pct = kf / rr * eff_fraction                                               # 仓位 = f*/RR
```

### 好的地方

**(1) 公式与"仓位"的换算关系写清楚了。** `f = RR × 仓位` ⇒ `仓位 = f*/RR`。很多人直接拿 `f*` 当仓位用，那就把"止损距离"整个丢掉了。这里没有丢。

**(2) 三条硬约束都实现了，且都有自己的理由注释：**

| 约束 | 代码 | 注释里的理由 |
|---|---|---|
| 分数凯利 | `DEFAULT_FRACTION = 0.5` | 参数有估计误差，全凯利会过冲 |
| 负期望归零 | `if kf <= 1e-9: pct = 0.0` | "这是凯利最重要的输出" |
| 上限不可突破 | `MAX_SINGLE_ABS = 0.20` → cap → regime_budget | "凯利在 RR 很小时会被放大成天文数字" |

第三条尤其好——它是**实测踩过的坑**（注释举例 `RR=2.5% + 止损 0.5% → 300%`）。

**(3) 样本不足时向先验收缩，且收缩是单调的。**

```python
# kelly.py:138-149
shrink = (samples / MIN_SAMPLES) ** 0.5
p = prior + (float(p_win) - prior) * shrink
```

用 `sqrt` 而不是线性，是更保守的选择（1 笔样本时只给 22% 权重，而不是 5%）。`PRIOR_WIN_RATE = 0.35` 也选得有道理——低于任何正经策略的盈亏平衡点（b=2 时需 33%）。

**(4) `KellyResult.binding` 告诉用户"是哪个约束在起作用"。** `kelly | cap | none | untradable`，UI 上能直接说"被上限截断"。可解释性做得比大多数仓位模块好。

### 欠缺的地方（这部分很关键）

**(1) `estimate_win_rate` 的配对口径是错的。**

```python
# kelly.py:202-237
"""从成交回单粗估胜率：按「买入笔数」分母，「卖出且卖出价 > 对应买入均价」为赢。
   这是**保守代理口径**（缺少完整交割与持仓期）..."""
buys.setdefault(code, []).append(price)
elif side == "sell" and buys.get(code):
    avg = sum(buys[code]) / len(buys[code])      # ← 全部历史买入价的平均
    wins += 1 if price > avg else 0
```

问题在于：**它把该股票的"所有历史买入"求平均，然后与每一次卖出比较**。若某票先买 10 元再买 20 元，卖出 15 元——按 FIFO 或按移动加权成本，这笔卖出可能是赚的也可能是亏的，但代码算出的 `avg = 15`，恰好判成"不赚不亏"记作 loss。**同一笔卖出还会与不同时期的买入均价反复比较**，样本计数会失真。

注：项目在 `kagent/strategy/history_stats.py` 里**另有一份 FIFO 配对**（README 说的"FIFO 逐笔配对"），`kelly.compute` 的推荐路径是走那边。但 `estimate_win_rate` 仍然存在于公开 API 中（`kelly.py` 模块级函数），**两条口径并存且都自称是胜率来源，是统计口径混乱的隐患**。

**(2) 凯利的 `b`（盈亏比）直接取计划目标倍数，而不是实际分布。** `b=2.0` 意味着"目标 T1 是止损的 2 倍"，但**实际成交的盈亏比由滑点、跳空、提前止损决定**。`paper.stats()` 其实算出了 `payoff_b`（`paper.py:356-357`），却没有回流给 `kelly.compute`。

**(3) 凯利没有"组合层面"的约束。** 单票 ≤20%、总仓 ≤ `max_total`，但**标的之间的相关性**没有考虑。3 只同板块的票各开 20%，实际风险暴露远大于 60%（它们同涨同跌）。`paper_engine._buy_pass` 是按顺序买的（`paper_engine.py:234-264`），没有做相关性惩罚。

**(4) 一个实现细节：`p_win` 被截断在 [0.01, 0.99]（`kelly.py:150`）。** 对真实样本这没问题，但它掩盖了"样本 0 胜"或"样本全胜"的异常——这两种情况应该报警而不是截断。

---

## 2.7 ⑥ 决策卡 playbook：可复算的合成公式

```python
# kagent/strategy/playbook.py:197-228
max_total = round(max(0.0, regime_obj.max_total * gate_obj.factor), 3)
can_open = bool(regime_obj.can_open_new and gate_obj.factor > 0 and tradable)
single_pct = round(min(0.10, max_total / max(max_new, 1)) if max_total > 0 else 0.0, 3)
```

### 好的地方

**(1) 所有数字都可复算，且写在模块文档的表格里。** `max_total = 状态预算 × 门控系数`、`single_pct = min(10%, 总仓/可开只数)`——用户能自己验算。

**(2) 时段语义被显式处理。** `trading=False` 时，动作描述的是"下一次开仓"而非"此刻能下单"，所有文案加"【下一交易日 计划】"前缀（`playbook.py:242-243`）。注释说这是"实测踩过的坑：23:00 看到今天最多开 1 只，被误读成现在还能买"。**这类"人因"bug 往往比逻辑 bug 更伤产品**，能识别并修复很不容易。

**(3) `blocked` 逐条列出"为什么不做"。** 每个被拦的标的带 `level / label / reason / next_day_note`。**沉默的拒绝是坏产品，有声明的拒绝是好产品。**

### 欠缺的地方

**(1) `single_pct = max_total / max_new` 是等权分仓，不是凯利分仓。** 上面刚算完凯利（`p["kelly"]["pct"]`），这里又用等权分；两者不一致时注释说"按预算执行"，**等于凯利只起个参考作用**。真正的凯利组合应该做**归一化**：`w_i = f_i / Σf_j × max_total`。

**(2) 动作分档 BAND 是三个常数（0.30 / 0.10 / 0.03）。** 0.30 与 0.10 之间从"开仓"跌到"小仓试错"，跳变过大；`max_total` 从 0.299 到 0.300 会改变整个动作档位。**量化系统里，档位边界应该用滞回（hysteresis）**，否则每天在边界附近来回摇。

---

## 2.8 ⑦⑧ 纸面账户 + 兑现回放：闭环设计很完整，撮合假设未验证

### 成本模型

```python
# kagent/strategy/paper.py:38-56
COMMISSION_RATE = 0.00025; COMMISSION_MIN = 5.0; STAMP_DUTY_RATE = 0.0005
TRANSFER_FEE_RATE = 0.00001; SLIPPAGE_BPS = 2.0; LOT = 100
```

佣金万 2.5、印花税卖出 0.05%、过户费、滑点 0.02%，**逐项与 A 股现状基本吻合**。

### 一个写得很好的 bug 修复

```python
# paper.py:59-67
def lots_of(shares_affordable: float) -> int:
    """⚠️ 不能用 ``n // LOT * LOT``：``9995/100.02`` 的商是 99.93，``99.93 // 100``
    直接是 0——只要现金买不满 100 手就会被误判成「一手都买不了」。"""
    n = int(max(0.0, shares_affordable))
    return n // LOT * LOT
```

**整数除法的优先级错误**，会让系统"永远买不进"，而且不报错、不留痕——只在资金不足以买满 100 手时静默发生。这类 bug 是量化系统最危险的类别（**静默改变行为**）。修复后被抽成独立函数并加了回归测试。

### 兑现回放的撮合假设

```python
# kagent/strategy/ledger.py:231-238
hi = float(zone[1])
if bar1["l"] > hi:
    out.status = "not_filled"                       # T+1 最低价高于买点上沿 → 未成交
    return out
entry = min(bar1["o"], hi) if bar1["o"] > 0 else hi # 成交价 = min(开盘价, 上沿)
```

**这是"日线回测"里最经典的乐观偏差**：`bar1["l"] <= hi` 只说明"当天最低价曾低于上沿"，**不说明你的挂单会被成交**——如果开盘跳空高于上沿、随后一路下杀，你的限价单确实会成交（价格穿过）；但如果开盘就在下沿附近，你的挂单价可能全天排在队尾没轮到。更严重的是，`min(open, hi)` 这个成交价假设**假设了"如果开盘价低于上沿，你就在开盘价成交"**——但你的挂单是限价 `hi`，开盘 9.00 < hi=10.00 时，交易所按更优价撮合确实给你 9.00，这个是对的；**真正的偏差在于"全天成交量不足时你的单排在什么位置"**，日线无法判断。

代码在模块文档里**如实标注了这是假设**（`ledger.py:27-29`），并没有假装精确——这一点值得肯定。但**没有任何地方统计"假设 vs 实盘"的偏差**。

### 好的地方

**(1) 每个成交都带"归因引用"。**

```python
# paper.py:108-115（Fill 的字段）
plan_ref / playbook_action / regime / signal_kind / kelly_pct / equity_before
```

**没有引用的成交一律标 `unattributed` 单独统计**（`paper.py:22-23`）。这是"样本可追溯性"的正确实现——大多数回测系统只记价格和数量，事后根本不知道"这笔是根据哪条规则买的"。

**(2) 同日幂等 + 跨日重置。**

```python
# paper_engine.py:138-139
if self._day.get("as_of") != as_of:
    self._day = {"as_of": as_of, "buys": 0, "sells": 0}
```

并且明确区分了"当天跑多次"与"每天最多买 N 只"（`paper_engine.py:67-70`）——**幂等的对象是"预算"，不是"执行次数"**。这个区分很精准。

**(3) `explain_idle` 回答"为什么今天一笔没买"。** 它按买入判定的**同一优先级**给出首要原因（`paper_engine.py:72-124`），而不是让用户从规则里反推。**"空仓也是一种决策"，能解释的空仓比能解释的买入更重要。**

### 欠缺的地方

**(1) 卖出优先级是 `stop > T2 > T1 > MA5`，但"清仓 vs 减半"的规则互相覆盖。** 例如同时触及 T2 与跌破 MA5，走 T2 清仓；同时触及 T1 与跌破止损，走止损。这在逻辑上没问题，但**代码里没有一处测试"多条件同时触发时的确定性"**（`tests/test_paper.py` 只测单条件）。

**(2) `MAX_READ` / 只保留最近 200 笔成交、100 笔平仓（`paper.py:382-384`）。** 样本上限会**卡死凯利的样本积累**——超过 200 笔后旧样本被截掉，胜率永远只是在最近 200 笔的窗口里滚动。应该区分"展示截断"与"统计全量"。

---

## 2.9 ⑨ 归因：本项目最有洞察力的一段文档

```python
# kagent/strategy/attribution.py:15-23（模块文档的四类归因）
| 归因 | 判定 | 该不该改规则 |
| EXECUTION_SLIP 执行偏差 | 仓位超剧本 / 不可执行仍买入 / 破止损没走 | 不该改策略，该管执行 |
| DECEPTION      被欺骗   | 诱多特征：开板/封单弱/高位延伸/量价背离/冲高回落 | 该收紧入场 |
| PATTERN_LOSS   模式内亏损 | 按剧本买、按规则止损 | 不该改，是成本项 |
| LUCK           运气     | 无法归因 | 样本剔除 |
```

**这是全项目最有量化素养的一句话**：*"只看盈亏，会把正确的方法用错误的样本惩罚掉。"* 一个 -6% 的止损是不是"方法错了"，取决于它是模式内还是被欺骗——**这两种亏损对应完全相反的行动**。

### 好的地方

**(1) 诱多特征全部来自日 K，不靠 LLM。**

```python
# attribution.py:107-125
OPENED_BOARD     h 接近涨停且 (h-c)/h ≥ 2%
EXTENDED         chg ≥ 涨停幅 × 0.55
WEAK_SEAL        封单/成交额 < 0.05 且接近涨停
LONG_UPPER_SHADOW 上影 ≥ max(实体×2, h×3%)
HIGH_TURNOVER_REVERSAL c<o 且振幅 ≥5%
```

五个特征全部可复算、可解释、可用一行数据验证。

**(2) 缺数据给 LUCK 而不是给 PATTERN_LOSS。**

```python
# attribution.py:197-201
if entry_bar is None:
    return TradeVerdict(..., category=LUCK, ..., flags=["INSUFFICIENT_DATA"],
                        note="样本单独剔除，不参与调参")
```

**"不知道"和"正常"必须区分开**——把缺数据归进 PATTERN_LOSS 会让"模式内亏损"的胜率被污染。这个选择是对的。

**(3) `lessons.py` 的 `auto_applied` 恒为 False。**

```python
# lessons.py:186
"auto_applied": False,   # 永远为 False：教训不会自动改成规则
```

并且带样本门槛（`MIN_SAMPLES=5`）+ 特征集中度门槛（`FLAG_SHARE=0.60`）。**"一笔亏钱就改规则"是最常见的过度拟合，这里用两道门槛挡住了。**

### 欠缺的地方

**(1) 归因的判定顺序决定了结果，但没有统计验证。** `EXECUTION_SLIP` 优先于 `DECEPTION`，`DECEPTION` 优先于 `PATTERN_LOSS`。如果一笔交易"既超仓又被欺骗"，只会记成 EXECUTION_SLIP。**这会让 DECEPTION 的样本量系统性偏低**，进而让"是否收紧入场"的提案更难达标。多标签归因（一笔成交带多个 flag，各组独立统计）可能更合适。

**(2) `SLIP` 的判定只看 `playbook_action`，不看实际仓位。**

```python
# attribution.py:160-165
kelly_pct = float(trade.get("kelly_pct") or 0)
# 用「买入时的实际仓位」无法回填时，退化为「是否有凯利建议」这一弱判据
if kelly_pct > 0 and trade.get("playbook_action") in ("CONFIRM_ONLY", "HOLD_ONLY", "NO_TRADE"):
    slip.append(...)
```

`SIZE_TOLERANCE = 1.5` 定义了"实际仓位 > 单票预算 ×1.5 → 执行偏差"，但**这个常数在 `judge()` 里根本没被用到**（全文只有定义处 `attribution.py:53`）。这是一个"声明了但没实现"的规则。

**(3) 没有把归因结果反馈到 prompt 或阈值——这是设计上的克制，但也是闭环的断点。** `lessons` 只输出提案，`rsi/contracts.py` 是人类确认的入口。**从"归因"到"参数更新"之间，目前是完全靠人**。

---

## 2.10 量化视角 · 优秀清单

| # | 优秀点 | 代码 | 为什么重要 |
|---|---|---|---|
| Q1 | 缺因子不拖分，重新归一化分母 | `regime.py:273-280` | 避免"取不到 = 中性"的虚高置信度 |
| Q2 | 证据不足禁止开仓 | `regime.py:327-333` | "不知道"必须与"正常"区分 |
| Q3 | 可执行性独立成层，且不可执行→仓位归零 | `actionability.py`、`api.py:284-288` | 信号 ≠ 可成交 |
| Q4 | 凯利三条硬约束 + `binding` 可解释 | `kelly.py:24-29,159-193` | 负期望不做、上限优先、截断留痕 |
| Q5 | 成本模型逐项真实 + 整数手 bug 修复 | `paper.py:38-67` | 静默 bug 的教科书修复 |
| Q6 | 每笔成交带归因引用 | `paper.py:108-115` | 样本可追溯 |
| Q7 | 四类归因区分"成本项"与"可改进项" | `attribution.py:15-23` | 防止被错误样本惩罚 |
| Q8 | 教训不自动生效，双门槛 | `lessons.py:34-35,186` | 抗过拟合 |
| Q9 | 分板阈值 + 价格/涨幅一致性护栏 | `limit_rules.py:31-39` | 回放数据陷阱的现实处理 |
| Q10 | 缺数据往保守方向猜 | `actionability.py:182-184` | 交易系统的正确默认值 |

## 2.11 量化视角 · 欠缺清单

| # | 欠缺 | 证据 | 影响 | 建议 |
|---|---|---|---|---|
| C1 | **没有回测引擎**：全仓 `grep` 无"backtest/回测"实现，`shadow_run/` 是 5 日场景脚本不是回测 | `shadow_run/runner.py` | 所有阈值/权重从未在历史数据上验证 | 用 `ledger.resolve_plan` 的同一口径做 N 年向量化回放 |
| C2 | `estimate_win_rate` 的"全历史均价"配对失真 | `kelly.py:212-233` | 胜率输入不可靠 | 统一走 `history_stats` FIFO，删掉重复实现 |
| C3 | 未实现 `SIZE_TOLERANCE` | `attribution.py:53` 定义、`judge()` 未用 | "执行偏差"漏判 | 在 `judge()` 里用实际仓位/预算比 |
| C4 | 结构判定阈值为绝对家数 | `engine.py:46-62` | 市场扩容后口径漂移 | 改占比（`up_ratio`、`limit_up/n`） |
| C5 | regime 四因子权重无依据 | `regime.py:85` | 权重即仓位，却未校准 | 分位映射 + 权重敏感性分析 |
| C6 | 规则树互斥短路，标签口径不均 | `engine.py:110-178` | 按档统计的样本被污染 | 改多标签 + 各档独立统计 |
| C7 | 兑现回放撮合是乐观假设，且无偏差统计 | `ledger.py:231-238` | 胜率系统性虚高 | 用分钟级数据、统计"假设成交 vs 高峰时段成交"偏差 |
| C8 | 组合层无相关性约束 | `paper_engine.py:234-264` | 同板块 3 只 = 实际 60% 暴露 | 板块暴露上限 + 相关性惩罚 |
| C9 | 仓位分配用等权而非凯利归一 | `playbook.py:228` | 凯利退化为参考值 | `w_i = f_i/Σf × max_total` |
| C10 | 动作档位无滞回 | `playbook.py:65-67` | 边界日动作抖变 | 加 hysteresis band |
| C11 | 样本窗口截断 200/100 笔 | `paper.py:382-384` | 凯利样本永远只有近 200 笔 | 展示截断与统计全量分离 |
| C12 | `EXTEND_RATIO` 不分板 | `actionability.py:69` | 20cm 票沿用 10cm 比例 | 按板块校准 |
| C13 | 交易日历只跳周末 | `live/service.py:1047-1052`、`runtime/scheduler.py:212-220` | 节假日/调休会算错 T+1/T+3/T+5 | 引入交易日历表 |

**C13 值得单独说**：`next_trading_day()` 只有 `while d.weekday() >= 5: d += 1day`。**国庆、春节的连续休市会让"下一交易日"落到实际休市日**，进而让"T+1 兑现"和"次日竞价验证"整体错位。项目里 `ledger.OFFSETS = (1, 3, 5)` 是按**交易日数**读日线的（`history_data.trading_days`），所以兑现本身是对的；但 `next_trading_day()` 给 UI 的文案和 `_defense_check` 的 `prev_limit_up` 会错。这是一个"局部对、全局错"的典型。

---

# 第三部分 · 交叉视角：两个视角互相印证的三件事

## 3.1 "纯函数 + 契约"是两套需求的公共解

Agent 开发者要的是"可测试、可编排"；量化分析者要的是"可复算、可归因"。**这两个需求指向同一个实践：把业务逻辑写成输入→输出的纯函数，把状态和 I/O 推到边缘。**

```python
# 纯函数（可直接单测）
monitor.evaluate(snap, cards, holdings, stock_fn, ...) -> list[dict]   # 无全局写
verify.evaluate_check(expr, snap) -> {"result": "hit"|"miss"|"unknown"}
regime.classify_regime(breadth, persist_ratio=..., ...) -> Regime
kelly.compute(stop_pct=..., b=..., p_win=...) -> KellyResult
attribution.judge(trade, plan=..., entry_bar=...) -> TradeVerdict
```

这 5 个函数是不带任何 `self`/全局状态的——**它们可以被喂 5 年前的任意一天数据，得到同一结果**。这就是"可回测"的前提。

## 3.2 两边共同的软肋：全局可变状态

- Agent 侧：`live/api.py` 有 10+ 个模块级可变 dict（`_cache` / `_narrative` / `_messages` / `_pulse_state` / `_decisions` …），**进程重启即丢**；
- 量化侧：`paper_engine._engine` 是进程级单例（`paper_engine.py:291-307`），**权益曲线、持仓、成交全在内存**，重启即归零，凯利的样本积累被反复打断。

项目其实**写了** `memory/postgres_store.py` 与 `memory/redis_store.py`，但 `runtime/driver.py:11-13` 的注释直接写着"仅用可导入的 `InMemoryMemoryStore`（psycopg2 未安装，postgres_store 经 audit 标记为 broken）"。**这是"分层设计到位、持久化没接线"的典型**——架构图上有，运行时没有。

## 3.3 两边共同的优点：把"失败"设计成一等公民

| 失败类型 | Agent 侧处理 | 量化侧处理 |
|---|---|---|
| LLM 挂了 | 六道校验失败 → 规则模板 | 数值不进 LLM，本来就没影响 |
| 行情取不到 | L1/L2 缓存降级 | `DATA_MISSING` → 禁止开仓 |
| 数据不可信 | R10 拦截买盘 | 验证强制 `pending` |
| 买不到 | —— | `SEALED` → 仓位归零 |
| 样本不足 | —— | 凯利收缩到先验 |
| 无法归因 | —— | 标 `LUCK` 剔除 |

**这个项目最值得学的，不是它某一段算法，而是它对"不知道"的处理方式：明确地说"我不知道"，并且不让"不知道"变成"默认通过"。**

---

# 第四部分 · 项目运行全流程（Mermaid）

## 4.1 全景分层图（数据从哪来、到哪去）

```mermaid
flowchart TB
    subgraph EXT["外部数据源（只读）"]
        TDX["opentdx 0.2.4<br/>全A快照 / 板块 / 分时 / 资金 / 筹码"]
        FIX["data/fixtures/*.json<br/>离线录制 · 降级用"]
        LLMEXT["LLM Provider<br/>openai 兼容 / gateway / offline"]
    end

    subgraph DATA["数据层 kagent/data + kagent/live/service"]
        HC["health_check()<br/>一次 server_info 探活"]
        SVC["LiveMarketService<br/>TTL缓存 · 磁盘降级 · 单飞"]
        ARETRY["_retry(4次, 0.7s退避)"]
        NORM["normalize<br/>原始字段 → 契约字段"]
        LIMITR["limit_rules<br/>分板涨跌停 + 价格/涨幅一致性护栏"]
    end

    subgraph BOTTOM["底层计算（全部纯规则，无 LLM）"]
        ENGINE["RuleEngine<br/>7档结构判定"]
        INDIC["analysis/*<br/>竞价趋势/梯队/止损/仓位/板块轮动…"]
        VERIFY["VerificationEngine<br/>算子树求值 hit/miss/unknown"]
        MONITOR["monitor.evaluate<br/>告警纯函数"]
    end

    subgraph AGENT["Agent 层 kagent/agents（LangGraph）"]
        ORCH["Orchestrator<br/>11节点状态机"]
        A_REVIEW["ReviewAgent"]
        A_PLAN["PlanAgent"]
        A_PRE["PreMarketAgent"]
        A_AUC["AuctionAgent"]
        A_O30["Open30Agent"]
        A_SENT["IntradaySentinel"]
        A_TT["TTradingAgent"]
        A_RISK["RiskAgent R1-R10<br/>否决权"]
        A_JOUR["JournalAgent"]
        A_BADGE["BadgeProjection"]
        DEDUP["EventDedup<br/>Redis SET NX EX"]
    end

    subgraph LLM["LLM 层 kagent/llm"]
        PROV["providers<br/>build_provider()"]
        NARR["narrator<br/>数字白名单 + 事实表"]
        VAL["validation<br/>六道校验"]
        LCLIENT["LLMClient<br/>缓存 · 重试 · fallback"]
    end

    subgraph STRAT["策略层 kagent/strategy"]
        REG["regime<br/>4因子 → 5状态"]
        GATE["gating<br/>5卡 → 4档门控"]
        ACT["actionability<br/>SEALED/ONE_WORD/…"]
        KEL["kelly<br/>分数凯利 + 3约束"]
        PB["playbook<br/>今日决策卡"]
        PAPER["paper + paper_engine<br/>纸面成交（T+1 · 真实成本）"]
        ATTR["attribution + lessons<br/>四类归因 → 提案"]
        LEDG["ledger<br/>冻结 → T+1/3/5 兑现"]
    end

    subgraph MEM["记忆 / 运行时"]
        MEM4["四层记忆<br/>episodic/working/semantic/procedural"]
        SCHED["TradeScheduler<br/>APScheduler 9 job"]
        DRIVER["run_day / run_day_checkpointed"]
        PULSE["pulse<br/>分时段 20/30/120/600s"]
    end

    subgraph OUT["出口"]
        API["FastAPI /api/v2/*"]
        SSE["SSE /stream<br/>pulse · alert · message"]
        UI["React 工作台<br/>判断挂起台 / 行动台 / 历史页 / 纸面账户"]
    end

    TDX --> HC
    FIX --> HC
    HC -->|健康| SVC
    HC -->|不健康| FIX --> SVC
    SVC --> ARETRY --> NORM --> LIMITR
    LIMITR --> ENGINE & VERIFY & MONITOR & INDIC
    ENGINE --> A_REVIEW
    A_REVIEW --> A_PLAN --> A_PRE --> A_AUC --> A_O30 --> A_SENT --> A_TT --> A_JOUR --> A_BADGE
    A_TT --> A_RISK
    A_SENT --> DEDUP
    DEDUP --> A_JOUR
    A_REVIEW --> PROV
    A_PLAN --> PROV
    PROV --> LCLIENT --> VAL
    VAL -->|失败| FALLBACK["规则模板 fallback"]
    LIMITR --> REG --> GATE
    LIMITR --> ACT
    REG --> KEL
    A_RISK --> KEL
    GATE --> PB
    ACT --> PB
    KEL --> PB
    PB --> PAPER --> ATTR
    PB --> LEDG
    PAPER --> LEDG
    ATTR -->|人工确认后才改| REG
    LEDG -->|胜率/盈亏比| KEL
    ORCH --> DRIVER --> MEM4
    SCHED --> DRIVER
    PULSE --> MONITOR
    MEM4 --> API
    PB --> API
    MONITOR --> API
    API --> SSE --> UI
    NARR --> API
    UI -->|/decision 人工留痕| MEM4
```

## 4.2 一个交易日的时间线（调度视角）

```mermaid
sequenceDiagram
    autonumber
    participant SCH as TradeScheduler<br/>(APScheduler)
    participant BUS as EventBus
    participant DRV as run_day
    participant ORCH as Orchestrator
    participant SVC as LiveMarketService
    participant PULSE as pulse后台线程
    participant MON as monitor.evaluate
    participant PE as paper_engine
    participant API as /api/v2
    participant UI as React工作台

    Note over SCH: 15:05 close_pipeline
    SCH->>DRV: run_day(store, bus, {trade_date})
    DRV->>ORCH: invoke(AFTER_HOURS → …)
    Note right of ORCH: 复盘→预案→盘前→竞价→<br/>开盘→盘中→做T→收盘
    ORCH-->>DRV: 最终 state
    DRV->>DRV: _write_outputs() 落记忆层
    DRV->>BUS: publish(discussion)

    Note over SCH: 次日 08:30 premarket
    SCH->>SVC: 取盘前快照
    Note over SCH: 09:15 auction → 10:00 open30 → 14:00 t_window

    loop 交易时段，每 20–120s
        PULSE->>SVC: market_snapshot(force?)
        PULSE->>MON: evaluate(snap, cards, holdings, plans)
        MON-->>PULSE: alerts[]
        PULSE->>PE: run_day(纸面成交)
        PULSE-->>API: _pulse_state.seq++
    end
    API->>UI: SSE {"type":"pulse"}
    UI->>API: GET /bootstrap /action /judgements
    API-->>UI: 判断卡 + 行动台 + playbook

    MON->>UI: SSE alert（弹窗/铃铛）
    UI->>API: POST /decision（人工确认留痕）
    API->>BUS: 记录人工决策
```

## 4.3 盘后复盘 → 三档预案（Agent 内部流程）

```mermaid
flowchart TD
    A["MarketSnapshot<br/>涨停/跌停/炸板/上涨/大小盘"] --> B{"data_quality == ok ?"}
    B -->|否| B1["空快照降级<br/>结构判 chaos"]
    B -->|是| C

    C["RuleEngine.evaluate_structure()"] --> C1["计算 fail_rate<br/>= 炸板/(涨停+炸板)"]
    C1 --> C2{"① fail>0.25 或 advance<1500<br/>或 limit_down>=10 ?"}
    C2 -->|是| R1["reversal 撤退"]
    C2 -->|否| C3{"② 涨停≥80 且 连板≥5<br/>且 fail<0.20 ?"}
    C3 -->|是| R2["euphoria 情绪高潮"]
    C3 -->|否| C4{"③ 上涨≥3500 且 涨停≥60<br/>且 跌停≤5 且 大小盘同涨 ?"}
    C4 -->|是| R3["trend_continuation 普涨"]
    C4 -->|否| C5{"④ 单板块涨停≥8 ?"}
    C5 -->|是| R4["grouping 抱团"]
    C5 -->|否| C6{"⑤ 连板≥3 且 涨停<40 ?"}
    C6 -->|是| R5["speculation 妖股"]
    C6 -->|否| C7{"⑥ 涨停≤40 且 fail≥0.20 ?"}
    C7 -->|是| R6["chaos 混沌"]
    C7 -->|否| R7["range_bound 震荡"]

    R1 & R2 & R3 & R4 & R5 & R6 & R7 --> CONF["_base_confidence()<br/>命中强度归一"]
    CONF --> CONF2["− 0.15 × 缺输入数"]
    CONF2 --> CAL["CalibrationStore.calibrate('structure', conf)"]
    CAL --> HYP["StructureHypothesis<br/>guess / verify_points / falsify_conditions"]

    HYP --> G1["FlowAgent 资金背离标注"]
    G1 --> G2["LLM 生成 guess（可选）"]
    G2 --> G3{"① 有 '若…则…否则' ?<br/>② 未越权给 structure_type ?"}
    G3 -->|否| G4["规则模板 guess 降级"]
    G3 -->|是| G5["采用 LLM 文本"]
    G4 & G5 --> CARD["ReviewCard"]

    CARD --> PLAN["PlanAgent 三档预案<br/>above / inline / below"]
    PLAN --> P2["每档 ≥1 条 falsify<br/>证伪条件"]
    P2 --> P3["ScenarioPlan<br/>watchlist: L1/L2"]
    P3 --> HITL{"human_in_the_loop ?"}
    HITL -->|是| I1["interrupt() 挂起<br/>等人工 confirmed"]
    I1 --> I2{"confirmed?"}
    I2 -->|否| BLOCK["PLAN_READY_BLOCKED<br/>停留待审"]
    I2 -->|是| BUDGET{"cost_used > budget ?"}
    HITL -->|否| BUDGET
    BUDGET -->|是| CLOSE["→ CLOSE"]
    BUDGET -->|否| NEXT["→ PREMARKET"]
```

## 4.4 盘中主链路：快照 → 策略 → 决策卡

```mermaid
flowchart LR
    S["LiveMarketService<br/>.market_snapshot()"] --> S1["内存TTL命中?"]
    S1 -->|是| OUT
    S1 -->|否| S2["磁盘陈旧快照?<br/>stale-while-revalidate"]
    S2 -->|是| S3["后台线程刷新 + 直接返回旧快照"]
    S2 -->|否| S4["_build_snapshot()<br/>全A取数 + 重试4次"]
    S4 --> S5{"行数 > 1000 ?"}
    S5 -->|否| DEG["quality=degraded<br/>读磁盘兜底"]
    S5 -->|是| S6["聚合 breadth / liquidity<br/>size_bias / hot_concepts / leaders"]
    S3 & S6 & DEG --> OUT["snap"]

    OUT --> J["build_judgements()<br/>5张挂起卡 · 有符号打分"]
    J --> J1["_signed 归一 −1~+1"]
    J1 --> J2["_card_confidence = 0.30 + 0.60·|加权分|"]
    J2 --> J3["_stance_of 由方向推导<br/>DEFEND / OBSERVE / ATTACK"]
    J3 --> J4["Narrator 改写5个文本字段"]
    J4 --> J5{"数字白名单通过?"}
    J5 -->|否| J6["模板文本 · fallback_used=true"]
    J5 -->|是| J7["LLM 文本"]

    OUT --> V["VerificationEngine<br/>按 check 算子树求值"]
    V --> V1{"result"}
    V1 -->|hit| V2["CONFIRMED 徽章"]
    V1 -->|miss| V3["FALSIFIED 徽章"]
    V1 -->|unknown| V4["保持 SUSPENDED"]

    OUT --> RG["regime_factors.collect_cached"]
    RG --> RG1["persistence / concentration<br/>streak_max / dominance"]
    RG1 --> RG2["classify_regime()"]

    J7 & J6 --> GT["gating.gate(5张卡)"]
    RG2 --> GT
    J & RG2 --> FW["_defense_check 优先<br/>赚钱效应消失 → DEFENSE"]

    FW --> ACT["classify_execution<br/>每只计划标的"]
    ACT --> K["kelly.compute<br/>p,b,stop → f* /RR ×折扣"]
    K --> K2{"可执行?"}
    K2 -->|否| K3["pct=0 · binding=untradable"]
    K2 -->|是| K4["装进 plan"]

    GT --> PB["build_playbook"]
    K3 & K4 --> PB
    RG2 --> PB
    PB --> PB1["max_total = 状态预算 × 门控系数"]
    PB1 --> PB2["action 五档<br/>OPEN/SMALL/CONFIRM/HOLD/NONE"]
    PB2 --> PB3["next_day_plan + checklist + blocked + gaps"]
    PB3 --> API2["/api/v2/action · /playbook"]
```

## 4.5 纸面账户闭环（产生样本 → 归因 → 提案）

```mermaid
flowchart TD
    P0["pulse 触发 _paper_run()"] --> P1["组装 plans / playbook / prices"]

    P1 --> SELL["_sell_pass()"]
    SELL --> S1{"opened_at == 今日 ?"}
    S1 -->|是| SKIP1["T+1 锁定，跳过"]
    S1 -->|否| S2{"price ≤ stop ?"}
    S2 -->|是| CLR["清仓 · reason=stop"]
    S2 -->|否| S3{"price ≥ T2 ?"}
    S3 -->|是| CLR2["清仓 · target2"]
    S3 -->|否| S4{"price ≥ T1 ?"}
    S4 -->|是| HALF["减半 · target1"]
    S4 -->|否| S5{"剧本转 HOLD_ONLY ?"}
    S5 -->|是| CLR3["清仓 · 剧本不给新仓"]
    S5 -->|否| S6{"收盘破 MA5 且浮盈 ?"}
    S6 -->|是| HALF2["减半 · ma5"]
    S6 -->|否| HOLD["持有"]

    P1 --> BUY["_buy_pass()"]
    BUY --> B1{"action ∈ HOLD/NO_TRADE ?"}
    B1 -->|是| NB["一笔不买（执行纪律）"]
    B1 -->|否| B2{"预算 max_n 已用完 ?"}
    B2 -->|是| NB2["今日预算用尽"]
    B2 -->|否| B3{"tradable 且 未 entry_unreachable ?"}
    B3 -->|否| NB3["买不到 → 不假装买到"]
    B3 -->|是| B4{"已持有该标的 ?"}
    B4 -->|是| NB4["不重复建仓"]
    B4 -->|否| B5["target_pct = min(kelly_pct, single_pct)"]
    B5 --> B6["cash_budget = min(现金, 权益×target_pct)"]
    B6 --> B7["lots_of(cash_budget/price)<br/>整手向下取整"]
    B7 --> B8["成交价 = 收盘价 × (1+滑点)<br/>费用：佣金≥5 + 过户费"]

    CLR & CLR2 & CLR3 & B8 --> ACC["PaperAccount 逐笔结转<br/>equity_curve 记一点"]

    ACC --> CLOSE{"清仓?"}
    CLOSE -->|是| CT["ClosedTrade<br/>plan_ref / playbook_action / regime / kelly_pct"]
    CLOSE -->|否| WAIT["持仓等下次脉冲"]

    CT --> JDG["attribution.judge()"]
    JDG --> J1{"① 剧本禁止却买了<br/>或 计划不可执行仍成交 ?"}
    J1 -->|是| EX1["EXECUTION_SLIP<br/>→ 改纪律"]
    J1 -->|否| J2{"② 入场诱多特征<br/>OPENED_BOARD/EXTENDED/<br/>WEAK_SEAL/长上影/放量收阴<br/>或 持有期浮盈≥3%最终亏 ?"}
    J2 -->|是| EX2["DECEPTION<br/>→ 收紧入场"]
    J2 -->|否| J3{"③ entry_bar 缺失 ?"}
    J3 -->|是| EX3["LUCK → 剔除样本"]
    J3 -->|否| EX4["PATTERN_LOSS<br/>→ 不改参数"]

    EX1 & EX2 & EX3 & EX4 --> SUM["attribution.summarize()<br/>按类别聚合胜率/盈亏比"]
    SUM --> LES["lessons.build_lessons()"]
    LES --> L1{"样本 ≥ 5 ?"}
    L1 -->|否| L2["KIND_NEED_MORE_DATA<br/>证据不足"]
    L1 -->|是| L3{"某诱多特征占比 ≥60% ?"}
    L3 -->|是| L4["TIGHTEN_ENTRY 提案"]
    L3 -->|否| L5["KEEP_PARAMS 提案"]
    L4 & L5 & L2 --> L6["auto_applied = False<br/>必须人工确认"]
    L6 --> HUMAN["人工 → DECISIONS.md<br/>→ 改阈值"]
    HUMAN --> REG2["regime / kelly / actionability"]
```

## 4.6 判断卡的状态机（挂起 → 验证 → 徽章）

```mermaid
stateDiagram-v2
    [*] --> SUSPENDED: build_judgements()<br/>5 张卡 J-YYYYMMDD-01..05

    SUSPENDED --> CONFIRMED: check 表达式 hit
    SUSPENDED --> FALSIFIED: check 表达式 miss
    SUSPENDED --> SUSPENDED: result = unknown<br/>（数据缺失，宁可不说）

    FALSIFIED --> FALSIFIED: _attach_corrections()<br/>附 correction = 原→因→新
    CONFIRMED --> CONFIRMED: 继续按脉冲求值<br/>已被确认不撤回

    CONFIRMED --> [*]: 收盘 BadgeProjection 收口
    FALSIFIED --> [*]: 收盘 BadgeProjection 收口

    note right of FALSIFIED
        修正结论不是「第 4 种状态」，而是挂在卡上的
        correction 字段（api.py:555-610）：
        方向取 counterpart 对立面，
        置信度取 1 − 原置信度，
        claim 带入证伪时点真实数值。
    end note

    note left of SUSPENDED
        徽章只允许由验证 Agent 写入
        （insert_verification 校验 written_by 白名单）；
        状态变更 100% 来自规则求值，LLM 不参与。
    end note
```

## 4.7 端到端总流程（一图收尾）

```mermaid
flowchart TB
    START(["启动 python run_backend.py"]) --> BOOT["create_app + seed fixture"]
    BOOT --> WARM["warm() 预热快照<br/>磁盘命中 ~40ms"]
    WARM --> SRV["uvicorn 监听 127.0.0.1:8000"]
    SRV --> MON2["start_monitor()<br/>FastTicker 1s / AlertHub / PhaseAnalyst"]

    MON2 --> LOOP{"每个脉冲周期<br/>20~600s"}
    LOOP --> FETCH["取全A快照<br/>TTL + 磁盘降级"]
    FETCH --> QC{"quality ok ?"}
    QC -->|否| QCB["告警降级 · 验证 pending<br/>R10 拦截买盘"]
    QC -->|是| EVAL["规则评估"]

    EVAL --> JC["判断卡 5 张<br/>SUSPENDED"]
    JC --> VER["VerificationEngine 求值"]
    VER --> BADGE["徽章 CONFIRMED / FALSIFIED"]

    EVAL --> RGM["regime 4 因子"]
    RGM --> GTM["gating 4 档门控"]
    EVAL --> ACM["actionability 5 档"]
    ACM --> KLM["kelly"]
    GTM --> PBM["playbook 今日决策卡"]
    KLM --> PBM

    EVAL --> ALM["monitor 告警<br/>止损/MA20/做T偏离/宽度崩塌/计划侧"]
    ALM --> HUB["AlertHub 去重窗口<br/>1/5/10/15/30 min"]
    HUB --> SSE1["SSE 推送"]
    PBM --> SSE2["SSE pulse 通知"]
    BADGE --> SSE2

    SSE1 --> FE["前端刷新：判断台/行动台/告警弹窗"]
    SSE2 --> FE
    FE --> HUMAN2["人工：accept / ignore / 输入持仓 / 录入回单"]

    EVAL --> PULSE_CHK["pulse 触发<br/>_maybe_analyze / _paper_run"]
    PULSE_CHK --> PAPER2["paper_engine 纸面成交"]
    PAPER2 --> ATTR2["归因 + 教训提案"]
    ATTR2 --> HUMAN3["人工确认（auto_applied=False）"]

    PAPER2 --> LEDG2["信号账本冻结"]
    LEDG2 --> OUT2["T+1/3/5 回放兑现"]
    OUT2 --> STATS["胜率 / 盈亏比"]
    STATS -->|回流| KLM

    HUMAN2 --> MEM2[("记忆层<br/>四层 + 历史归档")]
    EVAL --> MEM2
    MEM2 --> HIST["/history 历史页<br/>单日档案 + 权益曲线 + 归因"]
    HIST --> HUMAN3

    HUMAN3 -->|改阈值| RGM
    LOOP -->|收盘| CLOSEP["CLOSE 节点<br/>JournalAgent + 偏差记录 + 徽章收口"]
    CLOSEP --> MEM2
    CLOSEP -->|次日| LOOP

    classDef ok fill:#d4f7d4,stroke:#2a7a2a
    classDef warn fill:#fff3c4,stroke:#8a6d00
    classDef bad fill:#ffd6d6,stroke:#a33
    class KLM,GTM,ACM,PBM ok
    class QC,QCB warn
    class HUMAN2,HUMAN3 bad
```

---

## 附录 A · 关键文件索引

| 关注点 | 文件 | 行数 |
|---|---|---|
| 状态机 | [kagent/agents/orchestrator.py](../kagent/agents/orchestrator.py) | 590 |
| 状态定义 | [kagent/agents/state.py](../kagent/agents/state.py) | 117 |
| 风控 R1–R10 | [kagent/agents/risk.py](../kagent/agents/risk.py) | 143 |
| 结构规则引擎 | [kagent/rules/engine.py](../kagent/rules/engine.py) | 270 |
| LLM 六道校验 | [kagent/llm/validation.py](../kagent/llm/validation.py) | 167 |
| LLM 客户端 | [kagent/llm/client.py](../kagent/llm/client.py) | 232 |
| 数字白名单 | [kagent/live/narrator.py](../kagent/live/narrator.py) | 572 |
| 市场状态 | [kagent/strategy/regime.py](../kagent/strategy/regime.py) | 356 |
| 判断门控 | [kagent/strategy/gating.py](../kagent/strategy/gating.py) | 183 |
| 可执行性 | [kagent/strategy/actionability.py](../kagent/strategy/actionability.py) | 238 |
| 凯利 | [kagent/strategy/kelly.py](../kagent/strategy/kelly.py) | 237 |
| 决策卡 | [kagent/strategy/playbook.py](../kagent/strategy/playbook.py) | 347 |
| 纸面账户 | [kagent/strategy/paper.py](../kagent/strategy/paper.py) | 388 |
| 归因 | [kagent/strategy/attribution.py](../kagent/strategy/attribution.py) | 264 |
| 账本兑现 | [kagent/strategy/ledger.py](../kagent/strategy/ledger.py) | 305 |
| 分板阈值 | [kagent/data/limit_rules.py](../kagent/data/limit_rules.py) | 162 |
| 验证引擎 | [kagent/live/verify.py](../kagent/live/verify.py) | 358 |
| 调度器 | [kagent/runtime/scheduler.py](../kagent/runtime/scheduler.py) | 275 |
| 运行驱动 | [kagent/runtime/driver.py](../kagent/runtime/driver.py) | 175 |
| API 汇总 | [kagent/live/api.py](../kagent/live/api.py) | 1613 |

## 附录 B · 本文档的取证方式

1. 全仓 `glob` 枚举 215 个 Python 文件 + 28 个前端文件，按行数排序后按"被依赖次数"排序精读；
2. 所有"优秀/欠缺"条目均落到**文件:行号**；
3. 关键事实（测试数、超大文件、`except` 数量、函数内导入数量、marker 使用数）用命令实测，不用 README 自述；
4. 未使用任何网络数据、未调用 LLM、未读取 DECISIONS 作为论据（DECISIONS 仅作为"哪里出过 bug"的旁证，结论仍以代码为准）。
---

# 附录 C · 欠缺项的修复状态（2026-12-04 更新）

> 基线：tag `baseline/analysis-2026-12-03`（commit `45a79b5`）
> 改进：分支 `fix/analysis-backlog`，4 个提交，**23 项全部补齐**
> 测试：`923 passed` → **`1015 passed`**；前端 `tsc -b && vite build` 全绿
> 决策留痕：`DECISIONS.md` 的 **D11-01 ~ D11-23**

## Agent 侧（B1–B10）

| # | 欠缺 | 状态 | 修复要点 | 落点 |
|---|---|---|---|---|
| B1 | 96 处宽 except 静默 | ✅ | `kagent/runtime/faults.py`：计数 + 黄灯；`/pulse` 暴露 | D11-01 |
| B2 | fallback 后校验布尔全置 True | ✅ | `LLMValidation.degraded` / `failed_checks` / `accepted` | D11-02 |
| B3 | 缓存 key 不含 prompt 正文 | ✅ | key 追加 `sha256(context)` | D11-03 |
| B4 | 冲突裁决两侧传同一个值 | ✅ | `side_b` 改用竞价结论；单源显式 `cross_checked=False` | D11-04 |
| B5 | interrupt resume 语义两套 | ✅ | `_ask_human` → `HumanDecision`，未识别动作 fail-closed | D11-05 |
| B6 | 88 处函数内导入 | ✅ | `AgentRegistry` + 装配期 selfcheck；**顺带修掉一个预存在的导入环** | D11-06 |
| B7 | quality 挂 service 实例 | ✅ | 质量标记跟随快照；磁盘兜底同样标 degraded | D11-07 |
| B8 | 三处超 600 行巨型模块 | ✅ | `judgements.py` 1326→76（+5 模块）；`api.py` 1613→1508（+3 模块） | D11-08 |
| B9 | 全局可变状态未持久化 | ✅ | `decisions_store`（JSONL 只追加）；重启后可补读 | D11-09 |
| B10 | 两套调度并存 | ✅ | `trigger_owners` 唯一归属表 + 启动自检 + 重叠登记 | D11-10 |

**B8 补充说明**：拆分后 `api.py` 仍有 1508 行，但结构已从「8 类职责混装」变成
「快照管道 + 28 个端点 + 共享数据」；剩余体量集中在 `attach_strategy`（125 行）/ `_bootstrap`（94 行）
这类**确实需要长**的函数。拆分过程中踩到并修掉的两个陷阱已写进代码注释：
① AST 的 `lineno` 不含装饰器；② 不能新建模块对象来包装（函数 `__globals__` 会失联）。

## 量化侧（C1–C13）

| # | 欠缺 | 状态 | 修复要点 | 落点 |
|---|---|---|---|---|
| C1 | 没有回测引擎 | ✅ | `kagent/strategy/backtest.py`：复用生产规则、决策/兑现分界 | D11-22 |
| C2 | 胜率配对口径失真 | ✅ | `estimate_win_rate` 委托 `history_stats.pair_fifo`，只留一个实现 | D11-12 |
| C3 | `SIZE_TOLERANCE` 未实现 | ✅ | `Fill.position_pct` + `judge(budget_pct=)` | D11-13 |
| C4 | 绝对家数阈值 | ✅ | `total_count` + 占比判定；普涨三条件一并换算 | D11-14 |
| C5 | 四因子权重无依据 | ✅ | 分位映射 + `weight_sensitivity()` 点名最该回测的权重 | D11-15 |
| C6 | 规则树互斥短路 | ✅ | `RuleResult.matched` 多标签；`_pick_structure` 复用 `_match` | D11-14 |
| C7 | 撮合乐观假设 | ✅ | `fill_quality` 三档 + `assumption_gap` + 偏差汇总 | D11-16 |
| C8 | 组合无相关性约束 | ✅ | `strategy/portfolio.py` 板块暴露上限 | D11-17 |
| C9 | 仓位等权非凯利归一 | ✅ | `w_i = kelly_i / Σkelly × min(budget, Σkelly)` | D11-18 |
| C10 | 动作档位无滞回 | ✅ | `action_of(previous=)`，升档 ×1.12 / 降档 ×0.88 | D11-19 |
| C11 | 样本窗口截断 | ✅ | `stats()` 全量；`to_dict()` 标 `closed_truncated` | D11-20 |
| C12 | `EXTEND_RATIO` 不分板 | ✅ | `EXTEND_RATIO_BY_BOARD`（0.70/0.75/0.80） | D11-21 |
| C13 | 交易日历只跳周末 | ✅ | `kagent/data/calendar.py` 2025–2027 休市 + 外部补录 | D11-11 |

## 修正了哪两条既有断言

都因为旧断言验证的是**被本文档判定为缺陷的行为**：

1. `tests/test_conflict.py`：旧断言要求「单源也 `cross_checked=True`」——那正是自证；
2. `tests/test_strategy.py::test_estimate_win_rate_from_fills`：旧输入缺 `shares`，
   只对「全历史均价」口径成立。

## 仍未做（如实说明）

1. **阈值与权重仍未被历史数据校准**。本批次补的是「能量化不可靠程度」的工具
   （`weight_sensitivity` + 回测引擎），真正校准需要接历史行情跑一轮；
2. `postgres_store` / `redis_store` 仍未被生产接线，持久化走的是 JSONL 只追加这条路径；
3. `api.py` 仍 1508 行（理由见 B8 补充说明）。
