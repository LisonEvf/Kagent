# Kagent 修复实施手册（可执行顺序版）

> 配套文档：[`AUDIT-2026-11-26.md`](AUDIT-2026-11-26.md)。审计给"哪里不对"，本手册给"按什么顺序、改哪个文件、怎么验"。
> 目标读者：实际动手的实施者。**每个任务卡都满足：单一提交、可独立回滚、有可执行验收命令。**

---

## 0. 使用说明

### 0.1 十条执行原则（违反任意一条都会让返工变多）

1. **先红后绿**：每个任务卡先加会失败的测试（或断言），再实现。
2. **加法式迁移**：契约/DDL/状态字段一律"先加新字段（带默认值）→ 改生产方 → 切严格开关 → 删旧字段"，四个提交内完成，保证每步 `pytest -q` 全绿。
3. **一次一包**：同一提交不改两个阶段；契约提交不碰前端，前端提交不碰后端。
4. **feature flag 兜底**：`KAGENT_STRICT_CONTRACTS`、`KAGENT_QUALITY_GATE`、`KAGENT_FULL_A_SNAPSHOT`、`KAGENT_SSE`、`KAGENT_SCHEDULER` 五个开关，默认关，验收时逐个打开。
5. **真实数据优先**：凡是"数据可信"类任务，验收必须对当日 live 抽样，不能只用合成 fixture。
6. **每步可回滚**：DDL 迁移必须有 `down`；store/契约改动走新增列/新增字段。
7. **不做无关重构**：审计清单外的代码不动，避免 diff 失焦。
8. **提交即证据**：提交说明里写"对应审计 ID + 验收命令 + 实际输出片段"。
9. **时间可注入**：所有涉及"次日 8:30 / 9:15 / 15:00 / 30 分钟窗口"的逻辑必须走 `Clock` 抽象，测试用冻结时钟。
10. **DoD 证据即命令**：DoD 表里每一条后面必须是可复制执行的命令，禁止"人工观察"。

### 0.2 全局门禁（`scripts/verify.ps1`，每个提交跑）

```powershell
# scripts/verify.ps1 —— 本仓库的唯一"绿"标准
$ErrorActionPreference = "Stop"
python -m pytest tests/ -q                               # 单元（默认排除 live/integration）
python -m pytest tests/ -q -m "not live and not integration"  # CI 版
python docs/generate_contract_schemas.py
git diff --exit-code docs/contracts                      # 契约导出零漂移
if (Test-Path frontend/node_modules) {
  Push-Location frontend
  npm run typecheck
  npm run build
  Pop-Location
}
Write-Host "VERIFY OK"
```

`pyproject.toml` 增加：

```toml
[tool.pytest.ini_options]
markers = [
  "live: 需要实时 opentdx 或本地网关（CI 默认跳过）",
  "integration: 需要 PostgreSQL/Redis（docker compose）",
  "slow: 分钟级性能/影子运行",
]
addopts = "-m 'not live and not integration'"
```

### 0.3 全局依赖 DAG

```mermaid
graph TD
  T0["T0 准备：基线/依赖/真实 fixture/PG容器/时钟与ID"] --> A["A 数据可信"]
  T0 --> B1["B1 契约 golden fixtures"]
  B1 --> B2["B2 契约基础设施"]
  A --> B3["B3 契约逐条改造"]
  B2 --> B3
  B3 --> B4["B4 DDL 迁移"]
  B4 --> B5["B5 InMemory 语义"]
  B5 --> B6["B6 Postgres store"]
  B5 --> B7["B7 阈值闭环"]
  B6 --> B8["B8 Redis 工作记忆"]
  A --> C1["C1 AgentState+节点冒烟"]
  B3 --> C2["C2 RuleEngine v2"]
  C1 --> C13["C13 节点接线"]
  C2 --> C3["C3-C12 Agent 逐个改造"]
  C13 --> D1["D1/D2 API+SSE"]
  C13 --> D3["D3 调度器"]
  B6 --> D4["D4 Checkpoint"]
  D1 --> E["E 前端 12 步"]
  D2 --> E
  C3 --> F["F 证据与验收"]
  E --> F
```

**关键顺序理由**：数据层先做（否则所有规则判定都在错误输入上跑）、契约在其后但必须先于 Agent/前端（否则三处返工）、Agent 接线在契约后、API/SSE 在 Agent 后、前端最后接真数据。唯一可提前并行的是 **E 前端的零成本项（E1–E5）** 和 **B1 golden fixtures**。

### 0.4 分支 / 提交 / 回滚约定

| 约定 | 内容 |
|---|---|
| 分支 | `fix/p0-a-data`、`fix/p0-b-contracts`… 每阶段一个分支，合并前 rebase |
| 提交前缀 | `data:` / `contract:` / `store:` / `agent:` / `api:` / `ui:` / `test:` / `docs:` |
| 单提交上限 | 后端 ≤ 400 行 diff，前端 ≤ 300 行；超了就拆 |
| 回滚 | 契约/DDL 任务卡都带 `rollback` 字段；DDL 回滚用 `migrations/down/NNN_*.sql` |
| 合并门槛 | `scripts/verify.ps1` 全绿 + 本任务卡验收命令输出贴进 PR |

---

## 1. 阶段 T0：准备（0.5–1 天，必须先做）

| ID | 任务 | 具体步骤 | 产出 | 验收 |
|---|---|---|---|---|
| T0-1 | 冻结基线 | ① `git tag audit-baseline-20261126`；② 把本次审计的 8 个探针脚本整理进 `tests/probes/`（`probe_orchestrator.py` 等，作为回归用例的输入）；③ 记录 `pytest -q`=136 绿 | tag + probes | `python tests/probes/probe_orchestrator.py` 复现"输出只有 3 键" |
| T0-2 | 测试基础设施 | ① `pyproject` 加 markers（§0.2）；② dev 依赖加 `respx`、`vcrpy`、`freezegun`、`ruff`；③ 建 `tests/fixtures/live/`（vcr cassettes）与 `tests/fixtures/contracts/` | 配置 | `pytest -m live` 在无网络时 skip 而非 fail |
| T0-3 | **真实 fixture 重录**（关键前置） | ① 先小改造 `data/fixtures/_record.py`：新增 `--out <dir>`（默认 `data/fixtures`，写到 `tests/fixtures/live` 时不覆盖现有 fixture）与 `--no-synth`（禁止合成降级，缺字段就留空并记 `error`）；② 运行 `python data/fixtures/_record.py SH600519 SZ000001 SZ300750 --recorded-on 2026-11-26 --interval 15 --out tests/fixtures/live --no-synth`（**注意**：`--recorded-on` 只是元数据标签，录的是**当前**行情；历史行情要用 `stock_kline(start,count)` / `stock_tick_chart(query_date)` 另取）；③ 覆盖 3 只个股 × kline/intraday/auction/capital_flow/symbol_info + 2 板块 members + 全 A 快照样本（`stock_board_members(CATEGORY.A)` 存一份原始 JSON）；④ 每个文件写 `provenance{source:"live",collected_at,data_time}`；⑤ `synth.py` 产物一律标 `source:"synthetic"` 且不再置 `source:"live"` | 真实录制集 | 校验脚本断言：kline `amount/(vol*close)` 不恒等于 0.9；文件含 provenance；`--no-synth` 下缺字段有 `error` 记录 |
| T0-3b | 历史涨停池回算（可选，供 Phase 1 DoD 证据） | 对观察池 3 个板块的成分股，用近 5 个交易日 `stock_kline` + `limit_rules` 回算每日涨停/连板，生成 `tests/fixtures/live/limit_up_hist/*.json`（标注 `reconstructed:true`、`sample_scope:"3 boards"`）。**真正的"连续 5 日落库"仍必须由 D3 调度逐日累积**，回算结果只能作为测试样本 | 5 日回算样本 | 与现有手工 `data/fixtures/market/limit_up_*.json` 对拍；差异处标注 |
| T0-4 | PG/Redis 本地栈 | `docker-compose.dev.yml`（postgres:16 + redis:7，端口 5432/6379，初始化执行 `kagent/memory/ddl.sql`）；`scripts/init_db.py`（执行 DDL + 6 表 smoke insert） | compose + init 脚本 | `pytest -q -m integration` 至少 1 条 `SELECT 1` 通过 |
| T0-5 | 时钟与 ID | `kagent/runtime/clock.py`：`Clock.now()`、`Clock.today()`、`freeze()`；`kagent/runtime/ids.py`：`next_event_id(date, phase)`、`next_hypothesis_id(date, seq)`（Redis INCR → 当日序号，零填充 2 位） | 两模块 + 单测 | 同秒生成 100 个 ID 全唯一；冻结 14:00 得到正确 TTL |
| T0-6 | CI/本地验证 | `scripts/verify.ps1`（§0.2）+ `.github/workflows/ci.yml`（pytest、contract-diff、frontend build、integration job 用 service container） | 脚本 + workflow | 故意改坏一个断言 → CI 红 |

---

## 2. 阶段 A：数据可信（3–4 天，对应 WP1 / B2、B6）

> 顺序：A1 通路 → A2 涨停规则 → A3 快照 → A4 provenance/健康/限频 → A5 派生 → A6 质量闸门 → A7 其余方法 → A8 涨停池 → A9 验收套件。
> 依赖关系：A3 需要 A1/A2；A4 是 A6 的前提；A6 必须在 C 阶段之前完成（否则 Agent 接线时又要改）。

### A1 live 通路修复（0.5 天，审计 B6）

**文件**：新增 `kagent/data/normalize.py`；改 `kagent/data/adapter.py:113-193`。

1. `bare(code)`：`SH600519 → 600519`；`market_of(code)`：前缀判市场。**所有 live 调用一律传裸码**。
2. `to_str(v)`：`datetime/date/time/str` → 标准字符串（kline `datetime` 用 `"%Y-%m-%d %H:%M:%S"`，分时/竞价 `"%H:%M:%S"`）。
3. `norm_kline / norm_tick / norm_auction / norm_belong_board`：逐字段显式映射，缺必填字段抛 `SchemaMismatchError`（不再静默 0 兜底）。
4. `norm_capital_flow_live(raw)`：以 `tests/fixtures/live/capital_flow_600519.json` 为**契约样本**做键映射（中文键 → `main_net/super_large_net/...`）；键缺失 → 该字段 `None` 且 `quality=degraded`，不抛。
5. `norm_symbol_info(raw)`：由 `close/pre_close` 派生 `change_pct`（`get_flow_divergence` 依赖它）。
6. 保留 `_norm_capital_flow` 作为 fixture 路径的适配器，改名 `norm_capital_flow_fixture`。

**测试**（`tests/test_normalize.py`）：三种数据形态（live/fixture/synthetic）各一组样本，断言契约对象可构造且关键字段非空；给 `"SH600519"` 断言自动去前缀（mock client 记录实参）。

**验收**：
```powershell
python -m pytest tests/test_normalize.py -q
python -m pytest tests/test_adapter.py -q -m live   # 3 股 × 5 方法非空
```
**回滚**：整文件删除 + adapter 恢复；无 DB 变更。

### A2 涨停/ST/分板规则（0.5 天，审计 O-15/M-02）

**新增** `kagent/data/limit_rules.py`：

```python
LIMIT_PCT = {"MAIN": 0.098, "ST": 0.048, "GEM": 0.198, "STAR": 0.198, "BJ": 0.298}

def board_of(code: str) -> str:          # 60/00→MAIN, 30→GEM, 68→STAR, 8/4/92→BJ
def is_st(name: str) -> bool             # "ST" in name.upper()
def is_limit_up(code, name, change_pct, pre_close=None, close=None) -> bool
def is_limit_down(...)
```

判定优先级：① 有 `pre_close/close` 时用**涨停价**判定（`round(pre_close*(1+pct),2)`，容差 0.005）；② 否则用涨跌幅阈值；③ ST 优先取 `is_st(name)`，同名冲突以名称优先（后续可接 `stock_board_members` 行内的标签字段）。

**改**：`adapter._norm_sector_member`（`:195-214`）改调 `limit_rules`；`adapter.get_limit_up_stocks`（`:359-374`）设 `is_st`、`boards` 交由池计算（A8）。

**测试矩阵**（`tests/test_limit_rules.py`）：主板 9.79/9.80/9.81、ST 4.79/4.80、创业 19.79/19.80、科创 19.80、北交 29.80、名称含 `*ST`；**必须包含"9.5% 不再判涨停"的反向断言**。

**验收**：用当日 live 全 A 快照跑混淆矩阵，与分板基线对拍（预期 FP=0/FN=0）；`test_adapter.py` 的 9.5 断言改为 9.8 参数化（顺手修 M-02 的测试合法化）。

### A3 全 A 快照（1 天，审计 B2/M-01）

**契约先行（加法式）**：`contracts/market.py` 新增

```python
class SectorStats(BaseModel):
    board_symbol: str; board_name: str; member_count: int
    limit_up_count: int = 0; max_boards: int = 0
    change_pct: float = 0.0; inflow: float | None = None
    leader_code: str | None = None; vanguard_code: str | None = None; mid_cap_code: str | None = None
    provenance: Provenance | None = None

class MarketSnapshot(...):
    ...                              # 现有字段全部保留
    sector_stats: list[SectorStats] = Field(default_factory=list)   # 新
    limit_up_st: int = 0; limit_up_ex_st: int = 0                   # 新
    golden_sample: bool = False                                     # 测试标记，可删
```

**改** `adapter.build_snapshot`（`:217-245`）：

1. `rows = client.stock_board_members(board_symbol=CATEGORY.A, count=6000)`（实测 5584 行 / 1.3s；**plan 写的 `stock_quotes_list` 在 0.2.4 不存在，记 DECISIONS C-06**）。
2. 用 `limit_rules` 统计 `advance/decline/limit_up/limit_up_st/limit_down`。
3. `sector_stats`：对 `SECTOR_NAMES` 逐板块调 `get_sector_limit_stats`（A2 后），写 `limit_up_count/max_boards/leader/...`；**`top_sectors` 暂保留旧语义（个股）并标 `deprecated=True` 注释**，B3 阶段删除。
4. `sector_inflow` 改按**板块名**聚合（`Σ member.main_net`），旧字典先并存到 `stock_inflow`。
5. 大/小盘：`stock_quotes_fields([(MARKET.SH,"000300"),(MARKET.SH,"000852")])` → `large_cap_change/small_cap_change/large_small_diff`。
6. 全 A 快照加 30s TTL 缓存（键 `snap:{date}:{HHMM//1}`），避免每节点重拉。

**改** `review.py:216-232`：`_max_boards` 改从 `LimitUpStore` 取（A8 提供 `max_boards(date)`），`_top_sector_limit_up` 读 `snapshot.sector_stats`；删除 `getattr(...,0)` 兜底。

**测试**（`tests/test_snapshot_full_a.py`）：注入 5584 行 golden 样本 → 断言计数精确值；构造"单板块 9 家涨停"→ `sector_stats[0].limit_up_count==9`、`max_boards>=4`；构造大小盘一涨一跌 → `large_small_diff` 符号正确。

**验收**：`pytest tests/test_snapshot_full_a.py -q`；`pytest -m live` 全 A 对拍（up/down/limit_up 与基线差 ≤2 只，允许行情时点差）。

### A4 provenance / 健康 / 限频 / 预热（1 天，审计 B6/O-01）

**新增** `contracts/provenance.py`：

```python
class Provenance(BaseModel):
    source: Literal["live","fixture","cache","synthetic"]
    quality: Literal["ok","degraded"]
    collected_at: datetime
    data_time: str | None = None     # 行情时间
    derived: bool = False
    method: str = ""
    formula: str | None = None
```

**贯穿**：§3.2 的 9 个返回模型统一加 `provenance: Provenance`（默认工厂按 adapter 当前状态填）；`get_*` 每次按**实际取数路径**填 `source/quality`。`_envelope()` 删除（被 provenance 取代）。

**健康检查**（`health.py` 重写）：

```python
def health_check(client, fixture_dir=None) -> DataSourceHealth   # probes: dict[str, ProbeResult]
# quote=stock_quotes_fields([(SH,"600519")])
# index=stock_quotes_fields([(SH,"000300"),(SH,"000852")])
# board=stock_board_members("881319", count=1)
# auction=stock_auction(SH,"600519")  # 非竞价时段允许 items==0
# tick_chart=stock_tick_chart(SH,"600519")
# 任一关键类失败 → quality="degraded"；全部 ok → "ok"
```

`DataSourceHealth.live_healthy` 默认改 **`False`**；`DataAdapter.__init__` 首次取数前惰性探活（`ensure_health()`），结果缓存 60s。

**限频**（新增 `kagent/data/throttle.py`）：单调时钟令牌桶，最小间隔 `settings.opentdx_poll_interval_seconds`（默认 30）；所有 live 调用前 `await limiter.acquire()`；测试注入 fake clock。

**预热**：`warm_up()` 调 quote/index/board/auction/tick 各一次，供 D3 的 8:30/9:00 job 使用。

**测试**：`test_provenance.py`（9 方法四字段都在、fixture 模式 degraded、live 失败返回 degraded 不抛）；`test_health.py` 改造为五类探活（monkeypatch 单个方法失败断言 `probes["auction"].ok is False`）；`test_throttle.py`（两次调用间隔 ≥30s，用 fake clock）。

**验收**：
```powershell
python -m pytest tests/test_provenance.py tests/test_health.py tests/test_throttle.py -q
python -c "from kagent.data.adapter import DataAdapter; da=DataAdapter(fixture_dir='data/fixtures'); print(da.build_snapshot().provenance)"
```
**回滚**：provenance 字段带默认值，旧调用方不受影响；健康检查整模块可回退。

### A5 派生指标（0.5 天，审计 O-25/M-03）

**新增** `kagent/data/derived.py`：

```python
class DerivedMetric(BaseModel):
    value: float | None
    derived: bool = True
    formula: str
    inputs: list[Provenance]      # 每个输入来源
    note: str = ""

def fail_limit_ratio(snapshot, yesterday_pool, today_pool) -> DerivedMetric
    # MVP：0.5*(1 - today_limit_up/max(y_limit_up,1)) + 0.5*(高位失败数/max(昨日连板>=3家数,1))
    # 权重进 threshold_config("fail_rate.mvp_weights")，不得硬编码
def sector_flow(board_symbol, members) -> DerivedMetric
def size_bias_minutes(history) -> DerivedMetric
```

**改**：`MarketSnapshot.fail_limit_ratio: DerivedMetric | None`（新字段，旧 `fail_limit:int` 保留但标注 deprecated）；`RuleEngine`（C2）与 `Open30Agent`（C6）改读派生值；`jobs/limit_up_pool.derive_fail_limit_ratio` 改为调用 `derived.fail_limit_ratio` 并返回 `DerivedMetric`（旧返回值删除）。

**测试**：5 日 fixture 序列计算环比 + 高位失败；断言 `derived=True` 且 `formula` 非空；**无昨日池时返回 `value=None`（不是 0.0）**。

### A6 质量闸门（0.5 天，审计 B6 的硬边界 / O-01）

**新增** `kagent/rules/quality_gate.py`：

```python
class QualityVerdict(BaseModel):
    ok: bool
    allow_new_position: bool
    allow_confirm: bool
    alerts: list[str]          # 例："board 探活失败，快照降级"

def guard(*, data_quality: str, probes: dict | None = None) -> QualityVerdict
# quality != "ok" → allow_new_position=False, allow_confirm=False
```

**改**：
- `RiskAgent.check(..., data_quality: str)` 新增 **R10_DATA_DEGRADED**：`quality!="ok"` 且有 `is_buy` → BLOCK；`RiskVerdict.blocks` 带 `R10`。
- `orchestrator` 各节点入口：`qv = guard(data_quality=state["data_quality"])`，`allow_confirm=False` 时 `VerificationVerdict.result` 强制 `pending` 并写 `SignalEvent(kind="degraded_alert")`。
- `TradeIntent` 落库前 `assert guard(...).allow_new_position`。

**测试**：注入 `degraded` → 全链路无 TradeIntent、无 confirmed、恰好 1 条 degraded 告警；R10 单测（buy 拦截、sell 不拦）。

**验收**：`pytest tests/test_quality_gate.py tests/test_phase3.py -q`。

### A7 其余 §3.2 方法（1 天，审计 O-11..O-17）

按此顺序做（每个都是独立小提交）：

| 顺序 | 方法 | 关键实现 | 测试 |
|---|---|---|---|
| A7.1 | `get_chart_data` | 加 `transaction=stock_transaction(...)`、`amount_today=kline[-1].amount`、`amount_by_minute`；`period` 参数 | `amount_today == kline[-1].amount`；transaction 非空 |
| A7.2 | `get_intraday_snapshot(code=None, days=1)` | 无 code → 观察池 dict；`days>1` → `stock_tick_charts` | 无参不抛；`days=5` 返回 5 个日期键 |
| A7.3 | `get_yesterday_limit_premium(date)` | 从来涨停池取昨日 codes，用今日 `stock_quotes_fields` 取开盘/现价算溢价；无池 → `None` + degraded | 5 日池 + live 报价；无池断言 None |
| A7.4 | `get_sector_flow(board_symbol)` | 复用 A3 的 members 求和，返回 `DerivedMetric` | 求和 == Σ 成员 |
| A7.5 | `get_key_levels(code, date)` | 昨高（`kline[-2].high`）、今开（`intraday[0].price`）、分时均线（最后一根 `avg`）；返回 `dict` | 三个键都存在；数值与 kline/intraday 一致 |
| A7.6 | `get_sector_ranking()` | `stock_board_list(BOARD_TYPE.HY)` + 涨跌排序 | 返回非空且有序 |
| A7.7 | `get_flow_divergence(code)` | 用 A1 的 `norm_symbol_info` 派生 `change_pct`；`confirmed=False` 恒定 | live 下 type 非恒 neutral |

### A8 涨停池任务（0.5 天，审计 O-14/O-15）

**存储接口** `kagent/data/limit_up_pool.py`：

```python
class LimitUpStore(Protocol):
    def record_day(self, date: str, stocks: list[LimitUpStock]) -> int     # 幂等 + 写后回读
    def load_day(self, date: str) -> list[LimitUpStock]
    def history(self) -> list[str]
    def boards(self, code: str, date: str) -> int
    def max_boards(self, date: str) -> int
    def count_by_st(self, date: str) -> tuple[int, int]                    # (st, 非st)
```

**改**：`record_day` 同日期重复写 → 先删后写（事务内）或 `ON CONFLICT (trade_date,code) DO UPDATE`，并在写后 `load_day` 比对数量/内容 hash，不一致抛 `StoreWriteError`；`boards` 保留现算法但 ST 单独计数；`jobs/limit_up_pool.run(date, adapter, store)` 返回 `{date, count, st_count, fail_rate: DerivedMetric}`；`PostgresLimitUpStore` SQL 对齐 `ddl.sql`（列表见 B4/003）。

**测试**：5 日连续写入 + `max_boards` 精确值；重复运行同日结果一致且不重复行；mock store 丢写 → job 抛异常。

### A9 数据层验收套件（0.5 天）

新建 `tests/test_data_acceptance.py`（`@pytest.mark.live`）：

1. 9 方法 × 3 标的 live 全跑通，全部带 provenance；
2. live 失败注入（mock client 抛 `ConnectionError`）→ 返回 degraded 对象、不抛；
3. 全 A 快照与 golden 基线对拍（容差）；
4. 限频生效（fake clock）；
5. 涨停混淆矩阵 FP=FN=0。

**阶段 A 完成标志**：`pytest -q` 全绿；`pytest -m live` 全绿；`build_snapshot()` 输出真实量级且带 provenance；degraded 闸门可触发。

---

## 3. 阶段 B：契约与存储（4–5 天，对应 WP2/WP6 / B3、B9）

### B1 契约 golden fixtures（0.5 天，先写失败测试）

把 plan §7.1–§7.11 的 11 段 JSON + §16.6 的 `llm_calls` 示例落成 `tests/fixtures/contracts/*.json`，`tests/test_contracts_plan_examples.py` 逐条 `model_validate`。**当前应 6 红 5 绿**，后续 B3 逐步转绿。

### B2 契约基础设施（0.5 天）

`contracts/base.py` 重写要点：

```python
class WriteMeta(BaseModel):
    agent_id: AGENT_ID
    rule_version: str = "v1.0"
    timestamp: datetime = Field(default_factory=Clock.now)
    session_id: str = ""            # 交易日/场次

class BadgeUpdate(BaseModel):
    target: str; from_: STATUS_BADGE = Field(alias="from"); to: STATUS_BADGE

class Conclusion(BaseModel):
    judgement: VERDICT_TYPE; confidence: float = 0.0
    new_structure_hint: STRUCTURE_TYPE | None = None

class UILinks(BaseModel):
    chart_marks: list[ChartMark] = []
    evidence_ref: str | None = None

STRUCTURE_LABELS = {                         # 单点中英映射，前后端都从这里生成
  "trend_continuation":"普涨","grouping":"抱团","euphoria":"情绪高潮",
  "reversal":"撤退","speculation":"妖股炒作","chaos":"混沌","range_bound":"震荡",
}
```

`UnifiedEnvelope` 按 §7.1 补齐：`event_id / rule_version / input_refs(list[str] 兼容 InputRecord) / inputs[] / reasoning_chain / llm_raw / rules_hit / conclusion / verification_of / badge_update / ui_links`。

**三要素门禁**（`KAGENT_STRICT_CONTRACTS=1` 时启用）：

```python
@model_validator(mode="after")
def _require_evidence(self):
    if settings.strict_contracts and (not self.input_refs or not self.reasoning_chain or not self.rules_hit):
        raise ValueError("证据链三要素缺失：input_refs/reasoning_chain/rules_hit")
    return self
```

> 注意：`InputRecord.summary` 不再必填（plan 的 input_refs 是字符串数组）；保留 `InputRecord` 但让 `input_refs` 接受 `str`。

### B3 契约逐条改造（2 天，严格按此顺序）

> 每条契约的固定流程：① 加字段（带默认）→ ② 测试转绿 → ③ 改生产方构造点 → ④ 加校验 → ⑤ 删除旧字段/别名。每步跑 `verify.ps1`。

| 顺序 | 契约 | 必改字段（plan §） | 生产方改动点 | 测试 |
|---|---|---|---|---|
| B3.1 | `base`（信封） | §7.1 全部 | `ReviewAgent.to_envelope`、`VerificationVerdict.to_envelope`、`ScenarioPlan.to_envelope`（删除后两个空信封实现） | plan_7_1 validate |
| B3.2 | `review` | §7.2 `date/structure_confidence/evidence/size_bias/sector_flow/verify_points(三段)`；§7.6 `market/main_sectors/flow_divergence/self_review` | `agents/review.py` 全量组装；`flow.py` 输出改为 `DivergenceFlag` | plan_7_2/7_6 validate；四维字段非空 |
| B3.3 | `verification` | §7.3 `new_structure_hint: STRUCTURE_TYPE`、新增 `hint_text: str`、`event_id`、`chart_marks` | `auction.py`、`open30.py`、`orchestrator` | `new_structure_hint` 恒在枚举内 |
| B3.4 | `signal` | §7.4 全字段（`type/target/confidence/scenario_judgement/evidence{...}/suggested_action/falsify_condition/need_human_confirm`） | `sentinel.py` → `IntradayAlert` → `SignalEvent` 映射显式传 confidence | plan_7_4 validate；`signal.confidence==alert.confidence` |
| B3.5 | `plan` | §7.7 `date/base_position_cap/watchlist{L1_market,L2_sector_core,L3_holdings[{code,logic,falsify}]}` | `plan.py` 组装；`review_gate.py` 透传 | L3 每项 falsify 非空；R1/R2/R3 用 plan 可拦 |
| B3.6 | `risk` | §7.9 `event_id/type{OPEN,T_BUY,T_SELL}/target{code,name}/size_ratio/must_close_today/falsify/risk_precheck` | `t_trading.to_trade_intent`；`risk.py` 改读 intent 自身字段 | plan_7_9 validate；R4/R5 只给 intent 即可拦 |
| B3.7 | `divergence` | §7.10 `level/type/evidence/note/derived`；拆出 `ThresholdDeviation` | `flow.py` 重写；`sentinel` 删兼容补丁；`store.pending_threshold_change` 换 `ThresholdProposal` | plan_7_10 validate；FlowAgent 断言 `"仅交叉验证，不触发交易" in note` |
| B3.8 | `journal` | §7.11 `date/expected_scenario/plan_vs_execution/hypothesis_accuracy{structure_correct,verify_point_hit_rate}/threshold_suggestion` | `journal.py` 组装 | plan_7_11 validate；`actual=None` 时不再记"符合预期" |
| B3.9 | 新增 `chart` | §7.5 全部 | `adapter.get_chart_data` 改返回 `ChartData` | plan_7_5 validate |
| B3.10 | 新增 `premarket` | §7.8 全部 | `agents/premarket.py`（C12 实现） | plan_7_8 validate |
| B3.11 | `llm` | §16.6 `agent_id` 必填、`prompt_hash`、`cost_estimated`、`fallback_reason` | `llm/client.py`（WP5） | 记录可 round-trip |

**收尾**：删 `FlowDivergence`（`contracts/market.py:106-113`）、删 `SectorMember` 上的旧 `top_sectors` 用法、开启 `KAGENT_STRICT_CONTRACTS=1` 跑全量测试。

### B4 DDL 迁移（1 天）

新建 `kagent/memory/migrations/`，按编号执行（`init_db.py` 顺序执行 `up/`，回滚执行 `down/`）：

| 迁移 | 内容 | 关键 SQL |
|---|---|---|
| 001_write_meta | 情景表加写入元数据 | `ALTER TABLE review_cards ADD COLUMN agent_id TEXT, ADD COLUMN rule_version TEXT; UPDATE ... SET agent_id='legacy',rule_version='v0'; ALTER ... SET NOT NULL`（8 张表同样处理） |
| 002_verification | 裁决可回溯 | `ALTER TABLE verification_verdicts ADD COLUMN hypothesis_id TEXT, stage TEXT, event_id TEXT, new_structure_hint TEXT, hint_text TEXT, written_by TEXT CHECK (written_by IN ('AuctionAgent','Open30Agent','IntradaySentinel'))` + 索引 `(hypothesis_id, stage)` |
| 003_limit_up_pool | 与 store 对齐 | `ADD COLUMN boards INT DEFAULT 1, is_st BOOL DEFAULT FALSE, amount NUMERIC`；`UNIQUE (trade_date, code)` 已存在则去重后重建 |
| 004_prompts | 版本生效 | `agent_prompts ADD effective_from TIMESTAMPTZ, approved_by TEXT, status TEXT CHECK (status IN ('draft','active','retired'))` |
| 005_threshold | 审批闭环 | `pending_threshold_changes ADD key TEXT, old_value JSONB, new_value JSONB, reason TEXT, status TEXT DEFAULT 'pending', proposed_by TEXT, decided_by TEXT, decided_at TIMESTAMPTZ, human_reason TEXT`；`threshold_config ADD approved_by TEXT NOT NULL DEFAULT 'legacy'` |
| 006_journal | 偏差字段 | `deviation_records ADD date DATE, expected_scenario TEXT, plan_vs_execution TEXT, hypothesis_accuracy JSONB, threshold_suggestion JSONB` |
| 007_append_only | 只追加强制 | 每张情景表建触发器：`BEFORE UPDATE OR DELETE ... RAISE EXCEPTION 'append-only'`；`signal_events` 主键改 `(id)` 且 `event_id UNIQUE` |
| 008_indexes | 查询性能 | `(trade_date, code)`、`(session_id, as_of)`、`(hypothesis_id, stage)` |

**验收**：`pytest -m integration tests/test_store_pg.py -q`；`information_schema` 断言列齐；`UPDATE review_cards` 抛异常。

### B5 InMemory 语义修正（0.5 天）

1. `append_event` / `insert_*` 同 ID 二写 → `raise DuplicateRecordError`；
2. `_episodic` 对外只读视图（`MappingProxyType`）；
3. `list_structure_hypotheses(as_of)` 按 `hyp.date <= as_of` 过滤（修 `store.py:193-198` 的 `raw.get("as_of")` bug）；
4. 补 6 表读接口 + `get_day_replay(date) -> DayReplay`（review_card/hypothesis/plan/verdicts/events/deviation）；
5. ID 全部走 `runtime/ids.py`（`contracts/review.py:32` 删除默认工厂）。

**测试**：`test_memory.py` 改造——同 ID 二写抛错、早于当日的查询返回 0 条、回放结构完整。

### B6 Postgres store 重写（1 天）

按"方法 → SQL 列"表逐方法实现（当前 7/9 方法取 `card.id/session_id/as_of` 必崩）：

| 方法 | 取值来源 |
|---|---|
| `insert_review_card` | `card.date/session_id/agent_id/rule_version` + `card.market.model_dump()` 等 JSONB |
| `insert_structure_hypothesis` | `hyp.date/input_id/guess/structure_type/verify_points(JSONB)/falsify_conditions` |
| `insert_scenario_plan` | `plan.date/month?/scenarios JSONB/watchlist JSONB/threshold_refs` |
| `insert_verification` | `v.hypothesis_id/stage/result/event_id/written_by` + 写者白名单校验 |
| `insert_risk_verdict` | `verdict.passed/blocks JSONB/reasons` |
| `append_event` | `event.event_id` 冲突 → `ON CONFLICT DO NOTHING` + 回读确认 |
| `insert_deviation` | §7.11 全字段 |
| `record_llm_call` | §16.6 全字段（已基本可用，补 `agent_id/prompt_hash`） |

统一写入模板：

```python
async def _write(self, sql, params, verify_sql, verify_params) -> None:
    async with self._tx() as cur:
        cur.execute(sql, params)
        cur.execute(verify_sql, verify_params)
        if cur.fetchone() is None:
            raise StoreWriteError("write-back verification failed")
```

`scripts/init_db.py`：执行 DDL + 008 迁移 + 6 表 smoke。**验收**：`pytest -m integration tests/test_store_pg.py`（9 方法 round-trip、只追加、同事件不重复、回放）。

### B7 阈值闭环 + 人工决策（1 天）

**接口**（`MemoryStore` 新增）：

```python
propose_threshold_change(prop: ThresholdProposal) -> str      # status=pending
list_pending_threshold_changes() -> list[dict]
approve_threshold_change(id: str, *, human_id: str, reason: str) -> None
reject_threshold_change(id: str, *, human_id: str, reason: str) -> None
```

`approve` 事务内：`pending.status='approved'` + `INSERT human_decisions` + `INSERT threshold_config(value, approved_by, effective_from=now())`。`upsert_threshold` 加 `approved_by` 必填。

**测试**（`test_threshold_flow.py`）：propose → pending 1 条 → 未 approve 时 `get_effective_threshold` 仍是旧值 → approve 后生效 → `human_decisions` 有留痕 → reject 不生效。

### B8 Redis 工作记忆（0.5 天）

1. 状态用 `HSET work:{date}:state`，事件用 `XADD work:{date}:events * ...`；
2. TTL 用 `ttl_until_next_0830(tz="Asia/Shanghai")` 计算（`runtime/clock.py`）；
3. `work_stream_range` 改 `XRANGE`（修字符串比较 bug）；
4. `archive_working(day)`：`XRANGE` 全量 → 写 `journal_entries`/归档键 → 删工作键；由 8:30 job 调用；
5. InMemory 同步语义（事件 id 用同一格式）。

**测试**：写 12 条后 `range(1,9)` 恰好 9 条；冻结 09:30/14:00/20:00 断言过期时刻均为次日 08:30。

---

## 4. 阶段 C：Agent 与规则（4–5 天，对应 WP3 / B1、B4）

> 顺序严格：**C1 修状态通道 → C2 规则引擎 → C3..C12 各 Agent → C13 节点接线 → 端到端**。
> 每个 Agent 任务卡都要求"正/反/边界"三组测试。

### C1 AgentState + 节点冒烟（0.5 天，审计 B1）

`kagent/agents/state.py` 重写为组合 TypedDict：

```python
class MarketInputs(TypedDict, total=False):
    trade_date: str; market_snapshot: dict; limit_up_pool: list
    yesterday_limit_premium: dict; sector_anomalies: list; divergences: list
    size_bias_minutes: int; intraday: dict; key_levels: dict; holdings: list
    market_trend: str; data_quality: str; announcements: list; sector_stats: list

class PlanContext(TypedDict, total=False):
    review_card: dict; structure_hypothesis: dict; scenario_plan: dict; watchlist: dict

class RuntimeCtl(TypedDict, total=False):
    phase: str; risk_halt: bool; cost_used: float; budget_tokens: int
    human_confirm: bool; cash_position: float
    plan_scenario: str; actual_scenario: str | None; execution_note: str
    verify_hit_num: int; verify_total: int; degraded_alerts: list

class AgentState(MarketInputs, PlanContext, RuntimeCtl, total=False):
    signal_events: Annotated[list[SignalEvent], operator.add]
    discussion: Annotated[list[dict], operator.add]
    verification_records: Annotated[list[dict], operator.add]
    journal_entry: dict; deviation_records: list; trade_intent: dict; risk_verdict: dict
```

`invoke_orchestrator` 入口：

```python
unknown = set(initial) - set(AgentState.__annotations__)
if unknown: raise ValueError(f"未知状态键（会被 LangGraph 丢弃）：{unknown}")
```

**测试**：原来"输入被吞"的探针转成断言（断言 `signal_events/trade_intent/journal_entry` 非空）；未知键抛错。

### C2 RuleEngine v2（0.5 天，审计 O-22/A-02）

1. 构造函数改 `RuleEngine(thresholds: ThresholdProvider)`，启动从语义记忆读（`get_effective_threshold`），无则用默认值并标 `source="default"`；
2. 每个规则输出**多步 reasoning_chain**（一个 hit = 一步，含 `input_field/rule/conclusion`）；
3. 复合条件修正：
   - 普涨：`advance>=t.advance and limit_up>=t.limit_up and limit_down<=t.limit_down and large_cap_change>0 and small_cap_change>0 and abs(diff)<=t.diff_max`（**不再用 `size_diff<1.0` 代替"同涨"**）；
   - 抱团：`max(sector.limit_up_count)>=8 and 1<=活跃板块数<=2 and max_boards>=2 and mid_cap_stable`；
   - 情绪高潮：`limit_up>=80 and max_boards>=5 and fail_rate<0.20`（`fail_rate` 用 A5 派生值）；
   - 撤退：`fail_rate>0.25 or advance<1500 or (limit_down>=t.limit_down and 高位股批量跌停)`；
   - 混沌：`无>=5 家板块 and fail_rate>=0.20 and 轮动快`（轮动快先用"涨停分散度"近似，记 DECISIONS）；
   - 妖股：`max_boards>=3 and limit_up<40 and 单板块<8`（换手率暂缺，标 `missing_data`）；
4. `RuleResult` 增加 `confidence`（命中强度归一）与 `missing_inputs`（缺数据时降低置信度）。

**测试**：用 5 日真实 fixture + 构造边界样本各跑一次；**每种结构至少 1 正 1 反用例**；断言 `confidence` 落在 [0,1] 且缺输入时下降。

### C3 ReviewAgent 组装（1 天，审计 O-08/O-09/M-01）

1. 入参加 `limit_up_store`（供 `max_boards`）、`flow_flags`、`sector_stats`、`self_review`；
2. 输出 `ReviewCard`：
   - `market`：指数 `sh/cyb`（来自 `stock_quotes_fields`）、`volume_vs_prev`（今日/昨日成交额）、`advance_decline{up,down}`、`limit_up/limit_down/fried_board_rate(+derived)`；
   - `main_sectors`：取 `sector_stats` 前 2，填 `leader/vanguard/mid_cap`（由池内连板高度 + 成交额排序）；
   - `flow_divergence`：FlowAgent 输出（不再丢弃）；
   - `self_review`：由 `holdings` + `plan_executed` 入参填。
3. `StructureHypothesis`：`date/confidence/evidence/size_bias/sector_flow/verify_points(三段)`；
4. `verify_points` 用**结构化模型**（见附录 B），文本由规则+LLM 生成，`metric` 必须在白名单；
5. LLM 仍只生成 `guess` + `reasoning_chain`；`allowed_inputs` 与真实字段表对齐；fallback 禁止恒真表述（`_is_falsifiable` 增加"必须含比较符与数值"）。

**测试**：golden 快照 → 卡片四维字段齐全；`main_sectors[0].leader.boards>=2`；`verify_points.auction` 非空且 metric 合法；`KAGENT_STRICT_CONTRACTS=1` 时信封三要素非空。

### C4 PlanAgent（0.5 天，审计 O-07/N-09/N-10）

1. `run(hypothesis, thresholds, holdings, sector_stats)` → `ScenarioPlan{date, base_position_cap, scenarios, watchlist}`；
2. `base_position_cap` 从 `threshold_config("position_cap.{structure}")` 读，不硬编码；
3. `watchlist`：`L1_market`（指标名列表）、`L2_sector_core`（主线龙头/先锋/中军）、`L3_holdings`（每项 `{code, logic, falsify}`，falsify 为空则报错）；
4. LLM 只产出三档 `condition/action/falsify`；`threshold_refs` 传真实键名（修 `plan.py:65` 的 `"阈值字段"` 占位）。

**测试**：`L3` 每项 falsify 非空；三档均含"如果…就…"；LLM 返回非法 → 规则模板降级；`threshold_refs` 都是 `threshold_config` 存在的键。

### C5 AuctionAgent（0.5 天，审计 O-10）

1. 签名改 `run(hypothesis: StructureHypothesis, *, auction: dict, premium: YesterdayLimitPremium, sector_high_open_ratio: float) -> VerificationVerdict`；
2. 遍历 `hypothesis.verify_points.auction`，每点按 `metric` 从 `auction` 取值 → 计算 `matched/failed/pending`；
3. 判定：`falsified>0 → falsified`；`confirmed>=t.confirmed_min and pending<=t.pending_max → confirmed`；否则 `pending`（阈值进 `threshold_config("verify.confirmed_min")`，修 M-11 的伪引用）；
4. `evidence_refs` 用字段名（不是中文句子）；`event_id` 由 `ids.next_event_id` 生成。

**测试**：自定义 `verify_points` → 结果随卡片变化（证明"真的在对照"）；数据缺失 → pending 而非硬判；情景 A/B 复现。

### C6 Open30Agent（0.5 天，审计 M-12/N-11）

1. 阈值按 `structure_type` 从 `threshold_config("open30.sector_limit_up.{structure}")` 读（抱团 6、普涨按比例、妖股不适用）；
2. 验证点含"非主线上涨家数不继续恶化"（新增 metric `advance_non_main`）；
3. `verdict.new_structure_hint = fallback_structure`（枚举，规则写）；`verdict.hint_text = LLM/降级文本`；
4. `chart_marks` 带 `{time, stage:"open30", result, event_id}`（供 E 阶段核验面板）。

**测试**：`confirmed` 时 `new_structure_hint` 为空、`hint_text` 空；`falsified` 时 `new_structure_hint in STRUCTURE_LABELS`；不同结构阈值不同。

### C7 RiskAgent v2（0.5 天，审计 A-03/M-13/N-18）

**签名改为"从上下文取参"**（杜绝 fail-open）：

```python
check(intent: TradeIntent, *, plan: ScenarioPlan, market: MarketState,
      data_quality: str, is_t_trade: bool = False, open30_result: str = "pending",
      new_structure: bool = False) -> RiskVerdict
```

| 规则 | 参数来源 |
|---|---|
| R1 | `plan.watchlist.L1_market/L2_sector_core` 合并集合 |
| R2 | `plan.watchlist.L2_sector_core` |
| R3 | `plan.base_position_cap`, `market.current_position`, `intent.size_ratio` |
| R4 | `intent.size_ratio<=1/3`, `intent.must_close_today` |
| R5 | `intent.falsify` 非空 |
| R6 | `market.scenario` |
| R7 | `market.trend` + `intent.type` |
| R8 | `open30_result=="falsified"` |
| R9 | `new_structure and (anomaly_count<3 or not human_confirmed)` |
| R10 | `data_quality != "ok"` |

**测试矩阵**：R1–R10 每条 1 拦截 + 1 放行；**删除所有默认参数后历史测试必须改造**（这是有意的破坏性改动，单独提交）。

### C8 Sentinel v2（1 天，审计 B5/O-26/O-27/N-14/N-15）

1. 输入：`sector_anomalies`（含 `window_min`）、`size_bias_minutes`（rolling 计数）、`key_levels: dict[code, KeyLevels]`、`intraday: dict[code, list]`、`watchlist` + `holdings`、`market_trend_inputs`（封板时间/涨停家数/量能）；
2. **双维度**：`struct_dim = 任意板块 5min 内 ≥3 只异动`；`flow_dim = size_bias_minutes>=30`（**资金背离不再参与**，只写 `flow_crosscheck`）；
3. `detect_trend()`：加速 = `封板早于昨日 + 30min 板块涨停 2-3→≥5 + 30min 量能≥昨日全天 30%`；退潮 = `涨停环比降 + 炸板率升 + 高位股跌停`；
4. 诱多/诱空：按标的 `key_levels` 检测；两个条件都实现（诱多第二条件用 `sector.limit_up_delta<=0 and fail_rate_up`）；范围 = 观察池 L2 + 持仓；
5. `confidence` 按维度强度计算；`evidence` 每条引用字段名。

**测试**：双维度才 STYLE_SHIFT（单维度 no）；**只给资金背离 → no**（修 B5）；加速/退潮各 1 例；诱多/诱空各 1 例；观察池标的也能触发（不只持仓）。

### C9 TTradingAgent v2（0.5 天，审计 O-28/N-12/N-13）

1. 三场景：① 分时均线偏离 3–5% + 量能衰减（现逻辑）；② 龙头封板后中军缩量回踩（接线 `_detect_sector_lag`）；③ 关键位第三次测试（用 `key_levels.tests_count`）；
2. 置信度 = `偏离中值接近度 × 量能衰减度`，取最大者（修 `t_trading.py:74-77`）；
3. `position_pct` 缺失 → 不生成建议（不默认 1/3）；
4. `to_trade_intent` 填全 §7.9 字段（`size_ratio/must_close_today/falsify/type/target`）。

**测试**：三场景各 1 例；只给非持仓 → 不生成；加速市反 T 被铁律剔除；intent 字段齐全。

### C10 JournalAgent v2（0.5 天，审计 N-16/N-17/O-06）

1. `actual_scenario=None` → `DeviationRecord.actual_scenario=None`、`deviation="未定（数据缺失）"`，不得写"符合预期"；
2. `hypothesis_accuracy`：`structure_correct`（用收盘快照重跑 RuleEngine 比对）、`verify_point_hit_rate`（从 `verification_records` 统计）；
3. `threshold_suggestion`：由规则统计生成 `ThresholdProposal`（如炸板率连续 N 日偏离 → 提案），LLM 只写 `reason`；
4. `summary` 与 `deviation_narrative` 分开取；narrative 必须含 ≥1 个 `event_id`（无事件时用"当日无信号事件"）。

**测试**：无事件日 → deviation 明确"未定"；有事件 → narrative 含 EVT；阈值提案进 pending 表但不生效。

### C11 徽章投影（0.5 天，审计 B4/M-15）

1. `verification_verdicts.written_by` 白名单校验（B4/002 的 CHECK + store 层双保险）；
2. `BadgeProjection.of(hypothesis_id)`：按 stage 顺序取最新记录 → 徽章；旧卡 `supersededBy` 时 `confirmed→recompute`；
3. 每次写裁决 → 生成 `badge_update{target,from,to}` 进 `UnifiedEnvelope`；
4. UI/API 只读投影，不允许直接写徽章。

**测试**：ReviewAgent 写裁决 → 抛 `PermissionError`；三段 → 徽章时序正确；旧卡保留且 `recompute`。

### C12 PreMarketAgent（0.5 天，审计 O-02）

1. 输入：`announcements[{title, summary<=500字, sector_tags}]` + `main_sector_logic`；
2. LLM 归类（`P_PREMARKET_01`，§16.4.4），输出 `PreMarketBrief{date, logic_changed, affected_sectors, note, confidence}`；
3. `trusted=False` 的公告只进 LLM 归类，不进规则引擎（§11）；LLM 失败 → `logic_changed=False` + `fallback_used`；
4. `logic_changed=True` → 生成 `SignalEvent(kind="premarket")` + `need_human_confirm=True`。

**测试**：非结构化公告 → 正确归类；LLM 超时 → 降级；`logic_changed=True` 触发人工确认事件。

### C13 Orchestrator 节点接线（1 天，审计 B4/A-04..A-07）

按此顺序实现（每节点一个提交）：

| 节点 | 调用 | 产出/写入 |
|---|---|---|
| `AFTER_HOURS` | ReviewAgent→PlanAgent(草案)→FlowAgent→写 `review_cards/structure_hypotheses` | `review_card/structure_hypothesis/scenario_plan(draft)` |
| `PLAN_READY` | 人工闸门（confirm/reject/amend）→ 写 `human_decisions/scenario_plans` | `scenario_plan(published)`；未确认 → `human_confirm=False` 阻止进入 |
| `PREMARKET` | PreMarketAgent→写 `premarket_briefs` | `announcements→logic_changed` |
| `AUCTION` | AuctionAgent + RiskAgent（仓位上限锁定） | `verification_records(+auction)`、徽章 |
| `OPEN_VERIFY` | Open30Agent + RiskAgent(R8) | `verification_records(+open30)`、`risk_verdict`、必要时 `RISK_HALT` |
| `INTRADAY` | Sentinel（30s 轮询由 D3 驱动，节点本身幂等） | `signal_events`、`discussion` |
| `T_WINDOW` | TTradingAgent + RiskAgent(R4/R7) | `trade_intent`（`risk_approved` 只在通过后 True） |
| `CLOSE` | JournalAgent + Badge 收口 + 归档 | `journal_entries/deviation_records`、`archive_working` |

条件边补：`INTRADAY→RISK_HALT`（重大风险）、`PLAN_READY` 需 `human_confirm` 才可进 `PREMARKET`；`cost_used > budget` 强制 `CLOSE`（A-05）。

**验收**（阶段 C 总验收）：
```powershell
python -m pytest tests/test_e2e_day.py -q     # 情景 A/B/C 端到端
python tests/probes/probe_orchestrator.py     # 输出不再是 3 个键
```
情景 A：竞价 pending→开盘 confirmed→盘中不触发→收盘 ✅；情景 B：竞价 falsified→开盘 falsified→R8 拦截→仓位≤40%→原卡 🔁；情景 C：双维度 STYLE_SHIFT 且资金背离不参与。

---

## 5. 阶段 D：运行时（3–4 天，对应 WP4）

### D1 API（0.5 天）

`kagent/api/app.py`（FastAPI + lifespan 启动 store/gateway/scheduler）：

| 方法/路径 | 用途 | 说明 |
|---|---|---|
| `GET /health` | 存活 + 数据源健康 | 返回 probes/quality |
| `GET /status` | 当前 phase/仓位/风控/日期 | 供状态条 |
| `GET /sse` | 事件流 | D2 |
| `GET /api/review/{date}`、`/api/plan/{date}`、`/api/verdicts/{hypothesis_id}` | 回放 | 只读 |
| `POST /api/plan/{id}/decision` | 人工确认/驳回/修改 | 唯一允许的键盘输入之一（`HumanDecision`） |
| `POST /api/threshold/{id}/approve|reject` | 阈值审批 | 留痕 |
| `POST /api/annotations` | 图表打点/存疑 | 留痕 |
| `GET /api/chart/{code}?period=` | ChartData | 依赖 B3.9 |

**红线**：不得提供"提交交易/下单"接口；写接口只允许上述 4 类人工动作（§1.2-5）。

### D2 SSE（0.5 天）

```python
# 事件模型（与前端 contract.ts 对齐）
event: phase        data: {"phase": "...", "at": "2026-11-26T09:15:00"}
event: discussion   data: {"agent_id": "...", "kind": "...", "event_id": "...", "text": "...", "refs": [...]}
event: verification data: {"hypothesis_id": "...", "stage": "...", "result": "...", "event_id": "..."}
event: status       data: {"market_tone": "ATTACK", "risk_tone": "WARN", "position": 0.42}
event: heartbeat    data: {"ts": ...}
```

实现：`StreamingResponse` + `Text/event-stream`；事件源 = Redis Stream（`work:{date}:events`）+ Pub/Sub；支持 `Last-Event-ID` 断线续传；15s 心跳；同一事件只推一次（stream id 去重）。

**验收**：`curl -N http://127.0.0.1:8000/sse` 依次收到 phase/heartbeat；断线 5s 重连不丢事件（用 `Last-Event-ID`）。

### D3 调度器（1 天）

`kagent/runtime/scheduler.py`（APScheduler `AsyncIOScheduler(timezone="Asia/Shanghai")`）：

| 时间 | Job | 幂等键 |
|---|---|---|
| 15:05 | `close_pipeline`（涨停池 + sector_daily_stats + review + plan draft） | `close:{date}` |
| 08:30 | `premarket` + `archive_working`（前一日） | `premarket:{date}` |
| 09:15 | `auction` | `auction:{date}` |
| 09:25 | `plan_confirm_lock` + RiskAgent 仓位上限 | `lock:{date}` |
| 09:30–10:00 | `open30`（10:00 单次） | `open30:{date}` |
| 10:00–11:30、13:00–14:00 | `sentinel_tick`（`IntervalTrigger(seconds=30)`） | 不幂等（去重靠 D5） |
| 14:00 | `t_window` | `tw:{date}` |
| 14:57 | `t_window_stop` | — |
| 15:00 | `journal` + 归档 | `journal:{date}` |

要求：`coalesce=True`、`misfire_grace_time=300`、错过只补最新一次；每个 job 有 `--once` 手动入口（`kagent-jobs <name> --date`）；单机重启后从 DB 恢复"已执行"标记（`job_runs` 表或埋点）。

### D4 Checkpoint + 人工中断（0.5 天）

1. `compile_orchestrator(checkpointer=PostgresSaver(...))`；`thread_id = f"{date}"`；
2. `PLAN_READY` 与 `AUCTION` 后 `interrupt()`，`POST /api/plan/{id}/decision` → `Command(resume=decision)`；
3. 恢复后从 checkpoint 继续，不重跑已执行节点（`node_runs` 标记）。

**验收**：invoke 到 PLAN_READY 挂起 → 人工确认 → resume 到 CLOSE；进程重启后仍可 resume。

### D5 单写者 + 去重（0.5 天）

1. `EventDedup` 改 Redis：`SET NX EX 1800`，key `dedup:{event_type}:{target}`（plan §5.1 口径，修 N-02/N-19）；
2. `SignalEvent` 单写者：写事件前获取 `lock:events:{date}`（Redis SET NX PX 5000），拿不到就跳过并计数；
3. `verification` 写者白名单在 store 层强校验。

**验收**：连续两次 invoke 同一事件 → DB 只有 1 条；并发 10 写 → 无重复。

### D6 观测（0.5 天）

`/health`、`/status`；结构化 JSON 日志（`agent_id/event_id/tool_name/args_hash/latency_ms/quality`）；`cost_used` 累计 + 80% 告警/100% 降级；`llm_calls` 落库可查。

---

## 6. 阶段 E：前端（5–6 天，对应 WP7）

> 每一步都是独立提交，先零成本修复，再补状态，再映射，最后接真 SSE。

| 步骤 | 内容 | 文件 | 验收 |
|---|---|---|---|
| E1 | 顶部横幅 grid 修复 | `styles.css:39-45` 改 4 行 + `.statusbar/.main/.timeline` 显式 grid-row | 注入 banner 后 `gridTemplateColumns` 单列、statusbar.left=0 |
| E2 | 测量脚本修复 | `perf-firstscreen.mjs`（FCP 口径）、`perf-test.mjs`（`browser.close`）、`smoke-test.mjs`（截图落 `%TEMP%`）、`package.json` scripts | 3 脚本 exit 0 且 5s 内结束；`git status` 干净 |
| E3 | 徽章对齐 | `types.ts`（`warning/⚠️` 替换 `accepted`）、`AcceptanceBadge`（必传 `eventId/verifiedAt`）、`ConclusionCard`（传 eventId） | 5 glyph 都能渲染；点 ⚠️ 开抽屉验证记录 TAB |
| E4 | 抽屉四小补 | `EvidenceDrawer.tsx`（TAB2 ref 可点、TAB4 event_id、delay>5s 标黄、复制/存疑按钮） | 逐条 DOM 断言 |
| E5 | 折叠/角标/事件抽屉 | `useStore.ts`（结构化 events/unhandledCount）、`SignalFeed`（right-collapsed）、新增 `EventDrawer.tsx`（3s 收起 + 采纳/忽略） | 无事件进入 INTRADAY → 左栏 48px + 角标；事件后展开；3.2s 后抽屉消失 |
| E6 | 演示流补 phase/status | `demoSse.ts` 补 IDLE/PLAN_READY/BLOCK/RISK_HALT + `status` tick | 11 个 phase 全部可达；状态条基调变化 |
| E7 | S1/S2/S4/S5 四个关键 Stage | `ReviewStage.tsx`（四维 TAB）、`PlanReviewStage.tsx`（三档并排+观察池行内编辑+footer）、`AuctionStage.tsx`（三宫格+对照条+provenance）、`OpenVerifyStage.tsx`（原/新卡并排+证据三联+证伪横幅） | 每 Stage 至少 1 条特征 DOM 断言；S2 `input`>0 且无聊天框 |
| E8 | S3/S6b/S7/S8/S9 收尾 | `PremarketStage/EventDrawer 接入/T 卡仅持仓+风控预检/RiskHaltStage/S9 偏差+阈值建议` | 每个 phase 一条 Playwright 断言 |
| E9 | 核验面板重做 | 成交量 histogram、`verification_marks` 标记、canvas 命中点击、打点工具、关键位（昨高/今开/均线）、单一数据源 | 点标记开抽屉验证记录；标注价 == 图数据 high |
| E10 | `contract.ts` 映射层 | `UnifiedEnvelope→EvidenceBundle`、`VerificationVerdict→徽章/记录`、`ReviewCard/ScenarioPlan→卡片` | 用后端 golden fixture 断言映射后无 undefined |
| E11 | 真 SSE 接入 | `App.tsx` 注册 `onmessage`、`onopen` 后取消 demo、400ms 未 open 才降级、phase 映射表、`window.__kagentDemo` 移到 state | `curl -N /sse` 驱动页面；无"演示流结束"提示 |
| E12 | 性能与构建 | `React.lazy` + 图表动态 import + `manualChunks` | 首包 <200KB gzip；FCP<2s；图表<500ms |

**前端总验收**：对 11 个 `PhaseState` 各写一条 Playwright 断言（阶段标签 + 特征元素）；§14 三条 UI 条目逐条断言；`npm run build` 绿。

---

## 7. 阶段 F：证据与验收（2–3 天，对应 WP8）

| ID | 任务 | 做法 | 验收 |
|---|---|---|---|
| F1 | 情景 A/B/C 端到端 | `tests/test_e2e_day.py` 从 `AFTER_HOURS` 跑到 `CLOSE`，断言每段裁决/徽章/R8/双维度 | 3 条测试通过 |
| F2 | 影子运行真实化 | `shadow_run/runner.py` 改用 DB/fixture 驱动，节点输出合并，DoD 全部**计算**（`all_t_trade_through_risk = all(...)`） | 5 日报告各字段可追溯到记录 |
| F3 | 弱断言替换 | 按审计 §8.1 清单逐条改强断言（含 `test_adapter.py:93`、`test_phase1.py:50-94,160-168`） | 每条断言都有精确期望值 |
| F4 | mutation 自检 | 脚本注入 6 种错误（9.5 阈值、涨跌互换、quality 恒 ok、关去重、契约少字段、徽章跳过白名单）→ 测试必须红 | `scripts/mutation_check.ps1` 输出 6/6 killed |
| F5 | 性能报告 | `npm run perf` 产 JSON（FCP/图表/抽屉 × 3 次中位数）；后端 P95（SSE 延迟、节点耗时） | 报告入库 `docs/reports/` |
| F6 | DoD 证据包 | 按 plan §9 每 Phase 建 `docs/dod/phaseN.md`：命令 + 输出 + 截图 + DB 抽样 SQL | 每条 DoD 可复现 |

---

## 8. 排期与并行

### 8.1 单人（20 个工作日）

| 天 | 内容 | 门禁 |
|---|---|---|
| D1 | T0 全部 | `verify.ps1` 绿 + 真实 fixture |
| D2–D5 | A1–A9 | `pytest -m live` 绿 |
| D6–D10 | B1–B8 | `pytest -m integration` 绿 |
| D11–D15 | C1–C13 | 情景 A/B/C e2e 绿 |
| D16–D18 | D1–D6 | `/sse` curl 通过 |
| D19–D20 | E1–E6（零成本+演示流） | Playwright 全 phase |
| （余） | E7–E12、F1–F6 | §14 逐条 |

> 若只能给 3 天，按 §7.3（审计文档）应急集：A1/A2/A3 + B1/B2/B3.2/B3.4/B3.5/B3.6 + C1/C2/C5/C6/C13 最小 + E1/E2。产出"复盘→竞价→开盘证伪→徽章回写→UI 可见"最小闭环。

### 8.2 双人并行（12 个工作日）

| 天 | Dev1（后端主干） | Dev2（运行时/前端） |
|---|---|---|
| D1 | T0-1..T0-3 | T0-4..T0-6 + E1/E2/E3/E4 |
| D2–D4 | A1–A9 | E5–E9（用 mock 数据先做 UI） |
| D5–D8 | B1–B8 | E10 映射层（等 B1 golden fixtures） |
| D8 末 | **契约接口冻结点（freeze）** | 与 Dev1 对齐 `contract.ts` |
| D9–D11 | C1–C13 | D1/D2（API+SSE 骨架，前端联调） |
| D12 | F1–F6 + 合并验收 | D3–D6 + E11/E12 |

**接口冻结点**：B3 完成当天必须产出 `docs/contracts/json/*` 快照，前端 E10 之后只允许按快照编码。

---

## 9. 风险登记与回滚

| 风险 | 触发信号 | 应对 | 回滚 |
|---|---|---|---|
| 契约改造导致大量测试红 | `KAGENT_STRICT_CONTRACTS=1` 后红 >20 条 | 退回加法式（先加字段不删旧） | 关 flag |
| live 限流/不可用 | `health` degraded 持续 | 用 T0-3 的真实录制做 fixture 回归；限频 30s | 数据层 fixture 模式 |
| PG 环境不可得 | `pytest -m integration` 无法跑 | 用 `docker compose` 或 sqlite 适配层（仅测试）；生产路径仍以 PG 为准 | 先合并 InMemory 语义，PG 稍后 |
| DDL 迁移不可逆 | 执行 007 触发器后无法更新 | 每个 up 配 down；先备份 | 执行 `migrations/down` |
| 前端与后端返工 | E10 之后后端又改契约 | freeze 后新增字段只加不改 | 按版本号契约文件 |
| 时间超支 | 第 8 天仍未到 C 阶段 | 砍 E7/E8 的 S3/S9，保 S1/S2/S4/S5 | — |

---

## 10. 附录

### 10.1 关键代码骨架

**结构化验证点**（新增 `contracts/verification.py`，解决"验证点只是装饰"）：

```python
class VerifyPoint(BaseModel):
    stage: Literal["auction", "open30", "intraday"]
    text: str                      # 展示文案（"龙头高开≥2%且竞价量≥昨同期1.2倍"）
    metric: str                    # 白名单：leader_open_pct / auction_volume_ratio /
                                   # sector_high_open_ratio / sector_limit_up / leader_board_time_ok /
                                   # fail_limit_rate / advance_non_main / size_bias_minutes / sector_anomaly_count
    comparator: Literal["ge", "le", "eq", "bool"]
    threshold_ref: str | None      # threshold_config 键名；None 表示纯 bool/文本
    optional: bool = False
```

**事件 / 徽章投影**：

```python
class BadgeProjection:
    ORDER = ("auction", "open30", "intraday")
    @classmethod
    def of(cls, records: list[VerificationVerdict]) -> STATUS_BADGE: ...
```

**阈值审批 SQL**（B7）：

```sql
BEGIN;
UPDATE pending_threshold_changes SET status='approved', decided_by=%s, decided_at=now(), human_reason=%s
 WHERE id=%s AND status='pending' RETURNING key, new_value;
INSERT INTO threshold_config(key, value, version, approved_by, effective_from)
 VALUES (%s,%s,%s,%s,now());
INSERT INTO human_decisions(id, action, target, reason, approved_by) VALUES (%s,'threshold_approve',%s,%s,%s);
COMMIT;
```

**限频（fake-clock 可测）**：

```python
class RateLimiter:
    def __init__(self, min_interval: float, clock=Clock):
        self._last = -math.inf; self._min = min_interval; self._clock = clock
    def acquire(self):
        now = self._clock.monotonic()
        wait = self._last + self._min - now
        if wait > 0: self._clock.sleep(wait); now = self._clock.monotonic()
        self._last = now
```

### 10.2 验收命令速查

```powershell
# 每提交
python -m pytest tests/ -q
# 阶段 A
python -m pytest -m live tests/test_data_acceptance.py -q
# 阶段 B
python -m pytest -m integration tests/test_store_pg.py tests/test_threshold_flow.py -q
# 阶段 C
python -m pytest tests/test_e2e_day.py -q
python tests/probes/probe_orchestrator.py
# 阶段 D
curl -N http://127.0.0.1:8000/sse
python -c "from kagent.runtime.scheduler import list_jobs; print(list_jobs())"
# 阶段 E
cd frontend; npm run typecheck; npm run build; npm run smoke; npm run perf
# 总验收
python scripts/dod_check.py --date 2026-11-26
```

### 10.3 每阶段交付物清单（对应 plan §0-1 的 DoD 证据要求）

| 阶段 | 交付物 |
|---|---|
| A | `docs/dod/phase1.md`（live 对拍输出、混淆矩阵、degraded 测试日志、快照抽样 10 行） |
| B | `docs/dod/phase0.md`（11 段契约 validate 输出、DDL 迁移前后 `\d` 截图、回放 SQL 结果、审批留痕） |
| C | `docs/dod/phase2-3.md`（情景 A/B/C 日志、徽章回溯链路、R1–R10 测试矩阵、去重验证） |
| D | `docs/dod/phase4.md`（`/sse` 抓包、job 调度日志、interrupt/resume 记录） |
| E | `docs/dod/phase5.md`（11 phase 截图、§14 三条断言、性能 JSON） |
| F | `docs/dod/phase6.md`（5 日影子报告、mutation 6/6、偏差完整率） |

### 10.4 执行陷阱（前人踩过的）

1. **不要先改前端**：前端现在能跑，但接真数据是重写；先做 E1–E5 零成本项，其余等契约冻结。
2. **不要一次打开 `KAGENT_STRICT_CONTRACTS`**：改为"契约字段加完 → 生产方改完 → 再开"，否则一次红 100 条无法定位。
3. **不要用 fixture 优先级覆盖 live**：当前 `_read_fixture_stock` 无条件是"fixture 优先"（`adapter.py:113-147`），A1 必须改成"live 优先、失败才降级"，否则真实数据永远进不来。
4. **不要给 `getattr(..., 0)` 兜底**：B2 的根因就是它；字段缺失应抛 `SchemaMismatchError` 或标 `missing_inputs`。
5. **冻结时钟做 TTL/去重/时间窗测试**，否则 CI 会偶发红。
6. **每次契约变更同步 `docs/contracts`**，CI 的 `git diff --exit-code` 会抓。
7. **写后回读**：所有写方法（store/DB/job）必须回读比对，这是 plan §11「假成功」的防御。
8. **DoD 不允许"人工观察"**：每条都要落成命令/断言。

---

**开始执行时的前三个动作**：
1. `git checkout -b fix/t0-prep`，做 T0-1/T0-2（半天）；
2. 重录真实 fixture（T0-3），这是后面所有"数据可信"验收的基准；
3. 开 `fix/p0-a-data` 分支做 A1（live 通路修复）——完成后 `pytest -m live` 应从"全空"变成"3 股 5 方法全非空"，这是整个修复的第一个可观测拐点。
