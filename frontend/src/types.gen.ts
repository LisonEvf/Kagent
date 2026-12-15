/**
 * ⚠️ 本文件由 `python -m scripts.gen_types` 从 pydantic 契约**自动生成**，请勿手改。
 *
 * 数据源：`docs/contracts/json/*.json`（由 `docs/generate_contract_schemas.py` 导出）
 * 校验：`python -m scripts.gen_types --check`（已挂进 scripts/test_gate.py）
 *
 * ## 为什么用命名空间
 *
 * 契约里有 8 个名字与 `types.ts` 的手写类型**同名不同义**，例如：
 *
 * | 名字 | 契约版（本文件 `Contract.IntradayPoint`） | 手写版（`types.ts` 的 `IntradayPoint`） |
 * |---|---|---|
 * | `IntradayPoint` | 分时点：`time / price / avg` | **验证点**：`at / criterion / refs / result` |
 * | `WatchItem` | 自选集合项：`code / name / added_at` | 观察池行：`chg / value / role / sector` |
 *
 * 直接同名导出会让后者静默覆盖前者 —— 而 TypeScript **不会报错**，
 * 只会在运行时把字段读成 `undefined`。这类错误比编译错误危险得多。
 * 所以统一放进 `Contract` 命名空间：用途明确、永不与 UI 类型撞名。
 *
 * ## 用法
 *
 * ```ts
 * import { Contract } from './types.gen'
 * const p: Contract.IntradayPoint = { time: '09:31', price: 10, avg: 10 }
 * ```
 */

/* eslint-disable */

/* eslint-disable */

/*
 * 生成时记录的退化项（这些位置是 unknown，不是精确类型）：
 *   - iv: 同名不同义 ['RuleHit'] → ['IvRuleHit']（加模块前缀，引用已重写）
 */

export namespace Contract {
  /** 来自 contracts/action.json */
  export interface ActionItem {
    /** DO=执行 / DON'T=禁止 / WATCH=观察等待 [Priority] */
    priority: "DO" | "DON'T" | "WATCH"
    /** 开仓/止损/做T/仓位/观察/风控 [Category] */
    category: string
    /** 标的代码或'全市场' [Target] */
    target?: string
    /** 自然语言指令 [Instruction] */
    instruction: string
    /** 触发条件 [Condition] */
    condition?: string
    /** HIGH/MEDIUM/LOW（来自 confidence_translate） [Confidence Label] */
    confidence_label?: string
    /** 来源 agent（ReviewAgent/Sentinel/RiskAgent/...） [Source] */
    source?: string
  }

  /** 来自 contracts/action.json */
  export interface ActionSummary {
    /** 交易日 YYYY-MM-DD [Date] */
    date: string
    /** AUCTION/OPEN_VERIFY/INTRADAY/T_WINDOW/CLOSE [Phase] */
    phase: string
    /** [Items] */
    items?: Array<ActionItem>
    /** 当前风控状态 [Risk Status] */
    risk_status?: "NORMAL" | "HALT" | "CAUTION"
    /** [Generated At] */
    generated_at?: string
  }

  /** 来自 contracts/stock_analysis.json */
  export interface AnalysisPlan {
    /** 入场条件（什么信号/价位出现才算） [Entry] */
    entry?: string
    /** [Target Price] */
    target_price?: number
    /** [Stop Loss] */
    stop_loss?: number
    /** 盈亏比 = 预期盈利 / 预期亏损 [Rrr] */
    rrr?: number
    /** 半凯利建议仓位（0~1） [Kelly Pct] */
    kelly_pct?: number
    /** [Size Reason] */
    size_reason?: string
  }

  /** 来自 contracts/analysis_trace.json */
  export interface AnalysisTrace {
    /** 与 StockAnalysis.id 一一对应 [Id] */
    id: string
    /** [Code] */
    code: string
    /** [At] */
    at?: string
    /** [System Prompt] */
    system_prompt?: string
    /** [User Prompt] */
    user_prompt?: string
    /** [Facts Text] */
    facts_text?: string
    /** [Prompt Chars] */
    prompt_chars?: number
    /** [Prompt Truncated] */
    prompt_truncated?: boolean
    /** [Raw Response] */
    raw_response?: string
    /** [Response Chars] */
    response_chars?: number
    /** [Response Truncated] */
    response_truncated?: boolean
    /** [Parsed Ok] */
    parsed_ok?: boolean
    /** [Finish Reason] */
    finish_reason?: string
    /** [Prompt Tokens] */
    prompt_tokens?: number
    /** [Completion Tokens] */
    completion_tokens?: number
    /** [Reasoning Chars] */
    reasoning_chars?: number
    /** [Tool Calls] */
    tool_calls?: Array<ToolCallRecord>
    /** 每次尝试的结果（一次失败重试过一次就有两条） [Attempts] */
    attempts?: Array<Record<string, unknown>>
    /** [Final Source] */
    final_source?: "llm" | "rules"
    /** 失败分类：numeric/forbidden/json/... [Failure Kind] */
    failure_kind?: string
    /** [Model] */
    model?: string
    /** [Latency Ms] */
    latency_ms?: number
  }

  /** 来自 contracts/market.json */
  export interface AuctionPoint {
    /** [Time] */
    time: string
    /** [Price] */
    price: number
    /** [Matched] */
    matched: number
    /** [Unmatched] */
    unmatched: number
  }

  /** 来自 contracts/iv.json */
  export interface BackfillStatus {
    /** [Running] */
    running?: boolean
    /** [Started At] */
    started_at?: string | null
    /** [Finished At] */
    finished_at?: string | null
    /** [Target Hdays] */
    target_hdays?: Array<string>
    /** [Done Hdays] */
    done_hdays?: Array<string>
    /** [Current] */
    current?: string | null
    /** [Done Symbols] */
    done_symbols?: number
    /** [Total Symbols] */
    total_symbols?: number
    /** [Failed Symbols] */
    failed_symbols?: number
    /** [Last Error] */
    last_error?: string | null
  }

  /** 来自 contracts/base.json */
  export interface BadgeUpdate {
    /** 被回写的假设卡/目标 id [Target] */
    target: string
    /** 原徽章 emoji [From] */
    from: string
    /** 新徽章 emoji [To] */
    to: string
  }

  /** 来自 contracts/market.json */
  export interface BelongBoard {
    /** [Board Symbol] */
    board_symbol: string
    /** [Board Name] */
    board_name: string
    /** [Change Pct] */
    change_pct?: number | null
  }

  /** 来自 contracts/chart.json */
  export interface Candlestick {
    /** 时间 HH:MM（或 YYYY-MM-DD HH:MM） [T] */
    t: string
    /** 开盘价 [O] */
    o: number
    /** 最高价 [H] */
    h: number
    /** 最低价 [L] */
    l: number
    /** 收盘价 [C] */
    c: number
    /** 成交量 [V] */
    v?: number
    /** 成交额 [Amt] */
    amt?: number
  }

  /** 来自 contracts/market.json */
  export interface CapitalFlow {
    /** [Main Net] */
    main_net?: number | null
    /** [Super Large Net] */
    super_large_net?: number | null
    /** [Large Net] */
    large_net?: number | null
    /** [Medium Net] */
    medium_net?: number | null
    /** [Small Net] */
    small_net?: number | null
    /** [Main Net Ratio] */
    main_net_ratio?: number | null
  }

  /** 来自 contracts/chart.json */
  export interface ChartData {
    /** 图表目标标的 */
    target: ChartTarget
    /** 周期，如 intraday / daily / weekly [Period] */
    period: string
    /** K 线序列（升序） [Bars] */
    bars?: Array<Candlestick>
    /** 关键价位 [Key Levels] */
    key_levels?: Array<KeyLevel>
    /** 三段验证标记（含证伪点） [Verification Marks] */
    verification_marks?: Array<VerificationMark>
    /** 标的在板块中的角色 */
    sector_role: SectorRole
    /** 关联的假设卡 id（H-YYYYMMDD） [Related Conclusions] */
    related_conclusions?: Array<string>
  }

  /** 来自 contracts/base.json */
  export interface ChartMark {
    /** 时间 HH:MM [Time] */
    time: string
    /** 标记类型，如 falsify / confirmed [Type] */
    type: string
    /** 验证阶段（auction/open30/intraday） [Stage] */
    stage?: string | null
    /** 裁决结果（confirmed/falsified/pending） [Result] */
    result?: string | null
    /** 关联验证事件 id（供核验面板回溯） [Event Id] */
    event_id?: string
  }

  /** 来自 contracts/chart.json */
  export interface ChartTarget {
    /** 股票代码 [Code] */
    code: string
    /** 股票名称 [Name] */
    name?: string
  }

  /** 来自 contracts/base.json */
  export interface Conclusion {
    /** confirmed / falsified / pending [Judgement] */
    judgement: "confirmed" | "falsified" | "pending"
    /** [Confidence] */
    confidence?: number
    /** 证伪后的备选结构（中文标签，如 撤退） [New Structure Hint] */
    new_structure_hint?: string
  }

  /** 来自 contracts/iv.json */
  export interface CoverageReport {
    /** [Hdays Required] */
    hdays_required: number
    /** [Hdays Available] */
    hdays_available: number
    /** [Coverage Ratio] */
    coverage_ratio: number
    /** [Recent Hdays] */
    recent_hdays?: Array<string>
    /** [Missing Hdays] */
    missing_hdays?: Array<string>
    /** [Status] */
    status: "ok" | "backfilling" | "insufficient"
  }

  /** 来自 contracts/journal.json */
  export interface DeviationRecord {
    /** 复盘日期 YYYY-MM-DD [Date] */
    date?: string
    /** 预案档：above | inline | below [Expected Scenario] */
    expected_scenario?: string
    /** 计划 vs 实际执行对比 [Plan Vs Execution] */
    plan_vs_execution?: string
    /** 结构/证伪命中评估 [Hypothesis Accuracy] */
    hypothesis_accuracy?: Record<string, unknown>
    /** 阈值调整建议（待人工确认） [Threshold Suggestion] */
    threshold_suggestion?: string
    /** [Plan Scenario] */
    plan_scenario?: string | null
    /** [Actual Scenario] */
    actual_scenario?: string | null
    /** 偏差叙述 [Deviation] */
    deviation?: string
    /** [Cause] */
    cause?: string | null
    /** [Expected Verify] */
    expected_verify?: string | null
    /** [Actual Verify] */
    actual_verify?: string | null
    /** 确认人工号 [Approved By] */
    approved_by?: string | null
    /** 数据缺失/降级（N-16：实际档未知时标 True） [Degraded] */
    degraded?: boolean
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/divergence.json */
  export interface DivergenceFlag {
    /** 目标：阈值名或规则 id，如 limit_up_threshold [Target] */
    target: string
    /** 层级：sector / stock [Level] */
    level?: string
    /** 背离类型，如 price_up_flow_out [Type] */
    type?: string
    /** 观测证据叙述 [Evidence] */
    evidence?: string
    /** 备注 [Note] */
    note?: string
    /** 是否派生标注 [Derived] */
    derived?: boolean
    /** [Observed] */
    observed?: number | null
    /** [Configured] */
    configured?: number | null
    /** [Gap Pct] */
    gap_pct?: number | null
    /** [Direction] */
    direction?: string | null
    /** [Suggestion] */
    suggestion?: string | null
    /** [Confirmed] */
    confirmed?: boolean
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/stock_analysis.json */
  export interface FactRef {
    /** 事实表中的键名，如 close / main_net_yi / ma20_dev [Field] */
    field: string
    /** 给人看的取值文本，如 12.34 / +3.62% / 1.21 亿 [Value] */
    value: string
    /** 数据出处，如 opentdx:stock / opentdx:market_snapshot [Source] */
    source?: string
    /** 采集时刻 ISO 字符串 [Collected At] */
    collected_at?: string
    /** ok | degraded [Quality] */
    quality?: string
    /** 是否派生值（MA/筹码/偏离等） [Derived] */
    derived?: boolean
  }

  /** 来自 contracts/market.json */
  export interface FlowDivergence {
    /** [Code] */
    code: string
    /** [Name] */
    name: string
    /** [Type] */
    type: string
    /** [Note] */
    note?: string
    /** [Confirmed] */
    confirmed?: boolean
  }

  /** 来自 contracts/human_decision.json */
  export interface HumanDecision {
    /** confirm | reject | amend [Action] */
    action: string
    /** 被决策的预案 id / hypothesis_ref [Target] */
    target: string
    /** 决策理由（留痕） [Reason] */
    reason?: string
    /** 操作人工号/昵称 [Approved By] */
    approved_by?: string
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/base.json */
  export interface InputItem {
    /** 字段名，如 sector_limit_up [Field] */
    field: string
    /** 字段值 [Value] */
    value?: unknown
    /** 数据来源，如 opentdx [Source] */
    source?: string
    /** 采集时间 HH:MM:SS [Collected At] */
    collected_at?: string
    /** 质量标记，如 ok [Quality] */
    quality?: string
    /** 是否派生字段 [Derived] */
    derived?: boolean
  }

  /** 来自 contracts/base.json */
  export interface InputRecord {
    /** 如 kline_20261125_1500 [Input Id] */
    input_id: string
    /** [Kind] */
    kind: "kline" | "intraday" | "auction" | "flow" | "sector_stats" | "snapshot" | "announcement" | "signal" | "verdict"
    /** 指向记忆层/快照的引用键 [Ref] */
    ref: string
    /** 摘要，供证据抽屉展示 [Summary] */
    summary?: string
  }

  /** 来自 contracts/iv.json */
  export interface IntervalFeature {
    /** [Code] */
    code: string
    iv: IntervalRef
    /** [Z Pts] */
    z_pts?: number | null
    /** [Pctl120] */
    pctl120?: number | null
    /** [N Valid] */
    n_valid?: number
    /** [Iv Ret] */
    iv_ret?: number | null
    /** [Close Pos] */
    close_pos?: number | null
    /** [Upper Shadow] */
    upper_shadow?: number | null
    /** [Lower Shadow] */
    lower_shadow?: number | null
    /** [Body Ratio] */
    body_ratio?: number | null
    /** [Suppressed Extreme] */
    suppressed_extreme?: boolean
    /** [Pending Missing] */
    pending_missing?: boolean
    /** [Illiquid] */
    illiquid?: boolean
    /** [Hits] */
    hits?: Array<IvRuleHit>
  }

  /** 来自 contracts/iv.json */
  export interface IntervalRef {
    /** [Iv Idx] */
    iv_idx: number
    /** [Iv Code] */
    iv_code: string
    /** [Start] */
    start: string
    /** [End] */
    end: string
  }

  /** 来自 contracts/intraday.json */
  export interface IntradayAlert {
    /** [Code] */
    code?: string | null
    /** [Sector] */
    sector?: string | null
    /** style_shift/structure_alert/… [Kind] */
    kind: string
    /** style_shift | structure_alert | flow_alert | bull_trap | bear_trap | accelerate | retreat [Conclusion] */
    conclusion: string
    /** [Confidence] */
    confidence?: number
    /** HIGH/MEDIUM/LOW [Confidence Label] */
    confidence_label?: string
    /** 自然语言置信度详情 [Confidence Detail] */
    confidence_detail?: string
    /** 引用字段名（每条一个） [Evidence] */
    evidence?: Array<string>
    /** 证据自然语言版本 [Evidence Readable] */
    evidence_readable?: string
    /** 资金流交叉验证，标『仅疑问』，不进入触发条件 [Flow Crosscheck] */
    flow_crosscheck?: Array<string>
    /** 动作建议（≤仓位数字，仅说明） [Suggested Action] */
    suggested_action?: string
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/intraday.json */
  export interface IntradayAlerts {
    /** [Date] */
    date: string
    /** [Alerts] */
    alerts?: Array<IntradayAlert>
    /** [Style Shift] */
    style_shift?: boolean
    /** [Market Trend] */
    market_trend?: string
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/market.json */
  export interface IntradayPoint {
    /** [Time] */
    time: string
    /** [Price] */
    price: number
    /** [Avg] */
    avg: number
    /** [Vol] */
    vol: number
  }

  /** 来自 contracts/iv.json */
  export interface IvBatch {
    /** [Hday] */
    hday: string
    iv: IntervalRef
    /** [Triggered At] */
    triggered_at: string
    /** [Quality] */
    quality?: "ok" | "degraded" | "missing"
    /** [N Symbols] */
    n_symbols?: number
    /** [N Hits] */
    n_hits?: number
    /** [Features] */
    features?: Array<IntervalFeature>
  }

  /** 来自 contracts/iv.json */
  export interface IvRuleHit {
    /** [Rule Id] */
    rule_id: string
    /** [Rule Name] */
    rule_name: string
    /** [Direction] */
    direction: "bullish" | "bearish" | "neutral" | "faking"
    /** [Strength] */
    strength: number
    /** [Evidence Level] */
    evidence_level: "O" | "O1" | "M1" | "M2"
    /** [Entered Kagent] */
    entered_kagent?: boolean
    /** [Basis] */
    basis?: string
    /** [Confirm] */
    confirm?: Array<string>
    /** [Falsify] */
    falsify?: Array<string>
  }

  /** 来自 contracts/journal.json */
  export interface JournalEntry {
    /** [Session Id] */
    session_id: string
    /** [Summary] */
    summary: string
    /** [Deviation Narrative] */
    deviation_narrative: string
    /** 引用 event_id [Cited Event Ids] */
    cited_event_ids?: Array<string>
    /** [Verify Hit Rate] */
    verify_hit_rate?: number | null
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/chart.json */
  export interface KeyLevel {
    /** prev_high / open / prev_low / vwap 等 [Type] */
    type: string
    /** 价位 [Value] */
    value: number
    /** 来源，如 ReviewCard / 今日开盘 [Source] */
    source?: string
  }

  /** 来自 contracts/market.json */
  export interface KeyLevels {
    /** [Code] */
    code: string
    /** [Prev High] */
    prev_high?: number | null
    /** [Open] */
    open?: number | null
    /** [Intraday Ma] */
    intraday_ma?: number | null
    /** [Tests Count] */
    tests_count?: number
    /** [Last Test Price] */
    last_test_price?: number | null
  }

  /** 来自 contracts/market.json */
  export interface KlinePoint {
    /** [Datetime] */
    datetime: string
    /** [Open] */
    open: number
    /** [High] */
    high: number
    /** [Low] */
    low: number
    /** [Close] */
    close: number
    /** [Vol] */
    vol: number
    /** [Amount] */
    amount: number
    /** [Turnover] */
    turnover?: number | null
  }

  /** 来自 contracts/llm.json */
  export interface LLMCallRecord {
    /** 如 LLM-20261125-1602-001 [Call Id] */
    call_id: string
    /** [Agent Id] */
    agent_id: string
    /** 如 P_REVIEW_01 [Prompt Id] */
    prompt_id: string
    /** 如 v1.2 [Prompt Version] */
    prompt_version: string
    /** 如 deepseek-chat [Model] */
    model: string
    /** [Temperature] */
    temperature: number
    /** [Input Refs] */
    input_refs?: Array<string>
    /** [Input Tokens] */
    input_tokens?: number
    /** [Output Tokens] */
    output_tokens?: number
    /** [Latency Ms] */
    latency_ms?: number
    /** [Raw Response] */
    raw_response: string
    /** [Parsed Output] */
    parsed_output: Record<string, unknown>
    /** [Validation] */
    validation: LLMValidation | Record<string, unknown>
    /** [Fallback Used] */
    fallback_used?: boolean
    /** [Cached] */
    cached?: boolean
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/llm.json */
  export interface LLMValidation {
    /** [Schema Valid] */
    schema_valid: boolean
    /** [Field Refs] */
    field_refs: boolean
    /** [Forbidden Words] */
    forbidden_words: boolean
    /** [Format Ok] */
    format_ok: boolean
    /** [Consistency] */
    consistency: boolean
    /** [Length Ok] */
    length_ok: boolean
    /** [Errors] */
    errors?: Array<string>
    /** [Degraded] */
    degraded?: boolean
    /** [Failed Checks] */
    failed_checks?: Array<string>
  }

  /** 来自 contracts/market.json */
  export interface LimitUpStock {
    /** [Code] */
    code: string
    /** [Name] */
    name: string
    /** [Date] */
    date: string
    /** [Boards] */
    boards?: number
    /** [Is St] */
    is_st?: boolean
    /** [Amount] */
    amount?: number
  }

  /** 来自 contracts/market.json */
  export interface MarketSnapshot {
    /** 快照时点 YYYY-MM-DD HH:MM:SS [As Of] */
    as_of: string
    /** [Limit Up] */
    limit_up?: number
    /** [Limit Down] */
    limit_down?: number
    /** [Fail Limit] */
    fail_limit?: number
    /** [Limit Up Ratio] */
    limit_up_ratio?: number
    /** [Advance Decline] */
    advance_decline?: number
    /** [Advance Count] */
    advance_count?: number
    /** [Decline Count] */
    decline_count?: number
    /** [Large Cap Change] */
    large_cap_change?: number
    /** [Small Cap Change] */
    small_cap_change?: number
    /** [Large Small Diff] */
    large_small_diff?: number
    /** [Top Sectors] */
    top_sectors?: Array<SectorMember>
    /** [Sector Inflow] */
    sector_inflow?: Record<string, unknown>
    /** [Sector Stats] */
    sector_stats?: Array<SectorStats>
    /** [Limit Up St] */
    limit_up_st?: number
    /** [Limit Up Ex St] */
    limit_up_ex_st?: number
    /** [Golden Sample] */
    golden_sample?: boolean
    /** [Total Count] */
    total_count?: number
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/market.json */
  export interface MarketState {
    /** 当前已用仓位 [Current Position] */
    current_position?: number
    /** 预案档 above / inline / below [Scenario] */
    scenario?: string
    /** 市场趋势 accelerate / normal / retreat [Trend] */
    trend?: string
  }

  /** 来自 contracts/premarket.json */
  export interface PreMarketBrief {
    /** 交易日 YYYY-MM-DD [Date] */
    date: string
    /** 主线逻辑是否发生变化 [Logic Changed] */
    logic_changed: boolean
    /** 受影响的板块名列表 [Affected Sectors] */
    affected_sectors?: Array<string>
    /** 简报说明 [Note] */
    note?: string
    /** 是否需要人工确认（政策/外盘扰动时标 true） [Requires Human Confirm] */
    requires_human_confirm?: boolean
  }

  /** 来自 contracts/provenance.json */
  export interface Provenance {
    /** [Source] */
    source?: string
    /** [Quality] */
    quality?: string
    /** [Collected At] */
    collected_at?: string
    /** [Data Time] */
    data_time?: string | null
    /** [Derived] */
    derived?: boolean
    /** [Method] */
    method?: string
    /** [Formula] */
    formula?: string | null
  }

  /** 来自 contracts/base.json */
  export interface ReasoningChainStep {
    /** [Step] */
    step: number
    /** 输入源，如 sector_limit_up=4（plan §7.1） [Input] */
    input?: string
    /** 旧字段：输入白名单中的具体字段名（兼容生产方） [Input Field] */
    input_field?: string
    /** 命中规则如 R_STRUCT_02 [Rule] */
    rule: string
    /** [Conclusion] */
    conclusion?: string
  }

  /** 来自 contracts/review.json */
  export interface ReviewCard {
    /** 复盘日期 YYYY-MM-DD [Date] */
    date?: string
    /** 大盘快照（指数/量能/涨跌家数/炸板率） [Market] */
    market?: Record<string, unknown>
    /** 主线板块（含 leader/vanguard/中军） [Main Sectors] */
    main_sectors?: Array<Record<string, unknown>>
    /** 资金背离标注（仅交叉验证） [Flow Divergence] */
    flow_divergence?: Array<Record<string, unknown>>
    /** 自我复核（预案执行/冲动单/盈亏流程） [Self Review] */
    self_review?: Record<string, unknown>
    structure_hypothesis?: StructureHypothesis | null
    /** 持仓 {code, role, logic}，用于预案关联 [Holdings] */
    holdings?: Array<Record<string, unknown>>
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/risk.json */
  export interface RiskCheckResult {
    /** 如 RISK_01 仓位上限 / RISK_02 标的状态 [Rule Id] */
    rule_id: string
    /** [Passed] */
    passed: boolean
    /** [Detail] */
    detail: string
  }

  /** 来自 contracts/risk.json */
  export interface RiskVerdict {
    /** [Passed] */
    passed: boolean
    /** [Blocks] */
    blocks?: Array<RiskCheckResult>
    /** [Reasons] */
    reasons?: Array<string>
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/base.json */
  export interface RuleHit {
    /** 如 R_STRUCT_02 [Rule Id] */
    rule_id: string
    /** 判定：bool（内部）或 'fail'/'pass'（plan §7.1） [Result] */
    result: boolean | string
    /** [Detail] */
    detail?: string
    /** 证据字段名列表 [Evidence] */
    evidence?: Array<string>
  }

  /** 来自 contracts/plan.json */
  export interface Scenario {
    /** 如果…（可观察条件） [Condition] */
    condition: string
    /** 就…（非指令性动作描述） [Action] */
    action: string
    /** 结构化动作指令 */
    structured_action?: ScenarioAction | null
    /** 该档的证伪条件（至少一条） [Falsify] */
    falsify: Array<string>
  }

  /** 来自 contracts/plan.json */
  export interface ScenarioAction {
    /** 原自由文本（保留兼容） [Description] */
    description?: string
    /** ADD/REDUCE/HOLD/CLOSE/WAIT [Action Type] */
    action_type?: string
    /** 标的列表 [Target Codes] */
    target_codes?: Array<string>
    /** 目标仓位比例 [Size Ratio] */
    size_ratio?: number | null
    /** 止损价 [Stop Loss] */
    stop_loss?: number | null
    /** 止盈价 [Take Profit] */
    take_profit?: number | null
    /** 证伪条件 [Falsify] */
    falsify?: string
  }

  /** 来自 contracts/plan.json */
  export interface ScenarioPlan {
    /** [Scenarios] */
    scenarios: ScenarioPlanThreeGears | Record<string, unknown>
    /** 预案日期 YYYY-MM-DD [Date] */
    date?: string
    /** 基准仓位上限 [Base Position Cap] */
    base_position_cap?: number
    /** 观察池分层清单 L1/L2/L3 [Watchlist] */
    watchlist?: Record<string, unknown>
    /** [Structure Hypothesis Ref] */
    structure_hypothesis_ref?: string | null
    /** 引用的 threshold_config 字段名，不得写死数字 [Threshold Refs] */
    threshold_refs?: Array<string>
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/plan.json */
  export interface ScenarioPlanThreeGears {
    above: Scenario
    inline: Scenario
    below: Scenario
  }

  /** 来自 contracts/market.json */
  export interface SectorAnomaly {
    /** [Board Symbol] */
    board_symbol: string
    /** [Board Name] */
    board_name: string
    /** [Anomaly Count] */
    anomaly_count?: number
    /** [Codes] */
    codes?: Array<string>
    /** 异动统计窗口（分钟），默认 5 [Window Min] */
    window_min?: number
  }

  /** 来自 contracts/market.json */
  export interface SectorLimitStats {
    /** [Board Symbol] */
    board_symbol: string
    /** [Board Name] */
    board_name: string
    /** [Limit Up Count] */
    limit_up_count?: number
    /** [Member Count] */
    member_count?: number
    /** [Leaders] */
    leaders?: Array<string>
  }

  /** 来自 contracts/market.json */
  export interface SectorMember {
    /** [Code] */
    code: string
    /** [Name] */
    name: string
    /** [Change Pct] */
    change_pct: number
    /** [Amount] */
    amount: number
    /** [Main Net] */
    main_net?: number | null
    /** [Is Limit Up] */
    is_limit_up?: boolean
    /** [Is Limit Down] */
    is_limit_down?: boolean
  }

  /** 来自 contracts/chart.json */
  export interface SectorRole {
    /** 所属板块，如 机器人 [Sector] */
    sector: string
    /** 龙头 / 先锋 / 中军 / 跟风 [Role] */
    role: string
    /** 连板高度 [Boards] */
    boards?: number
  }

  /** 来自 contracts/market.json */
  export interface SectorStats {
    /** [Board Symbol] */
    board_symbol: string
    /** [Board Name] */
    board_name: string
    /** [Member Count] */
    member_count?: number
    /** [Limit Up Count] */
    limit_up_count?: number
    /** [Limit Up St Count] */
    limit_up_st_count?: number
    /** [Max Boards] */
    max_boards?: number
    /** [Change Pct] */
    change_pct?: number
    /** [Inflow] */
    inflow?: number | null
    /** [Leader Code] */
    leader_code?: string | null
    /** [Vanguard Code] */
    vanguard_code?: string | null
    /** [Mid Cap Code] */
    mid_cap_code?: string | null
    provenance?: Provenance | null
  }

  /** 来自 contracts/signal.json */
  export interface SignalEvent {
    /** 如 EVT-20261125-0930-001，事件流水号 [Event Id] */
    event_id: string
    /** 信号类型，如 BULL_TRAP [Type] */
    type?: string
    /** 目标标的/板块名 [Target] */
    target?: string
    /** 情景判定，如 诱多嫌疑 [Scenario Judgement] */
    scenario_judgement?: string
    /** [Confidence] */
    confidence?: number
    /** HIGH/MEDIUM/LOW [Confidence Label] */
    confidence_label?: string
    /** 自然语言置信度详情 [Confidence Detail] */
    confidence_detail?: string
    /** 动作建议 [Suggested Action] */
    suggested_action?: string
    /** 证伪条件 [Falsify Condition] */
    falsify_condition?: string
    /** 是否需要人工确认 [Need Human Confirm] */
    need_human_confirm?: boolean
    /** [Agent Id] */
    agent_id?: string | null
    /** auction | open30 | intraday | risk | human | plan [Kind] */
    kind?: string | null
    /** [Conclusion] */
    conclusion?: string | null
    /** [Structure Type] */
    structure_type?: string | null
    /** [Verdict] */
    verdict?: string | null
    /** [Code] */
    code?: string | null
    /** [Sector] */
    sector?: string | null
    /** 引用字段名（可含资金流交叉验证）；plan §7.4 为字典 [Evidence] */
    evidence?: Array<string> | Record<string, unknown>
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/market.json */
  export interface SizeBiasTimer {
    /** [Timestamp] */
    timestamp: string
    /** [Large Cap Change] */
    large_cap_change: number
    /** [Small Cap Change] */
    small_cap_change: number
    /** [Diff] */
    diff: number
    /** [Minutes Consecutive] */
    minutes_consecutive?: number
    /** [Direction] */
    direction?: string
  }

  /** 来自 contracts/stock_analysis.json */
  export interface StockAnalysis {
    /** SA-YYYYMMDD-HHMMSS-<code> [Id] */
    id: string
    /** [Code] */
    code: string
    /** [Name] */
    name?: string
    /** [Market] */
    market?: string
    /** 交易日 YYYY-MM-DD [As Of] */
    as_of?: string
    /** 生成时刻 ISO 字符串 [At] */
    at?: string
    /** [Trigger] */
    trigger?: "manual" | "watch" | "pulse_alert" | "schedule"
    /** [Action] */
    action?: "buy" | "watch" | "avoid" | "sell"
    /** [Confidence] */
    confidence?: number
    /** 主观多头概率 [P Bull] */
    p_bull?: number
    /** 结论先行：一句判断 + 动作 [Verdict] */
    verdict?: string
    /** 大级别结构（缠论走势/中枢/均线/突破） [Structure] */
    structure?: string
    /** 背驰分析 [Divergence] */
    divergence?: string
    /** 买卖点定位（第几类/无明确买卖点） [Buy Sell Point] */
    buy_sell_point?: string
    /** 市场情绪（事实表给定，LLM 只转述） [Sentiment] */
    sentiment?: string
    /** 资金意图 [Money] */
    money?: string
    /** 识别到的形态及其强弱 [Pattern] */
    pattern?: string
    /** 多头因素（含权重） [Bull Factors] */
    bull_factors?: Array<string>
    /** 空头因素（含权重） [Bear Factors] */
    bear_factors?: Array<string>
    /** 多空权衡（核心主观输出） [Judgement] */
    judgement?: string
    plan?: AnalysisPlan
    /** 明确不该做的事 [Dont Do] */
    dont_do?: Array<string>
    /** 一句话总结 [Reason] */
    reason?: string
    /** 证伪条件，必填 ≥1 [Falsify] */
    falsify?: Array<string>
    /** 本次分析引用的历史判定（date/text），供 UI 展示对照 [History Used] */
    history_used?: Array<Record<string, unknown>>
    /** 持仓上下文（成本/浮盈/规则止损/距止损/T+1/建议档 stance）；空=未持仓 [Holding] */
    holding?: Record<string, unknown>
    /** 调仓落地说明：把 action 翻译成「对你这个仓位意味着什么」（如「T+1 锁定：今日只能等，不补仓不做 T」） [Position View] */
    position_view?: Array<string>
    /** [Facts] */
    facts?: Array<FactRef>
    /** 事实表人话行（喂 LLM 的原文，留档可回放） [Facts Text] */
    facts_text?: Array<string>
    /** [Source] */
    source?: "llm" | "rules"
    /** [Fallback Used] */
    fallback_used?: boolean
    /** [Failed Checks] */
    failed_checks?: Array<string>
    /** 程序对模型计划做的**校正**（如盈亏比按价位反算）。不影响结论，仅供核对 [Plan Notes] */
    plan_notes?: Array<string>
    /** [Model] */
    model?: string
    /** [Latency Ms] */
    latency_ms?: number
    /** [Prompt Id] */
    prompt_id?: string
    /** [Prompt Version] */
    prompt_version?: string
    /** 对应 AnalysisTrace.id，供 UI 打开「分析轨迹」；空=无轨迹 [Trace Id] */
    trace_id?: string
    /** 降级原因分类：truncated/refusal/tool_loop/format/numeric/forbidden/action/falsify/confidence/provider/empty/unsupported/other。不同类别修法完全不同，UI 据此给不同提示 [Failure Kind] */
    failure_kind?: string
    /** {'kind','label','hint'}：给人看的一句话原因 + 该怎么修 [Failure Hint] */
    failure_hint?: Record<string, unknown>
  }

  /** 来自 contracts/review.json */
  export interface StructureHypothesis {
    /** 若{可观察条件}则{结构}延续，否则{备选结构} [Guess] */
    guess: string
    /** 判断日期 YYYY-MM-DD [Date] */
    date?: string
    /** 结构置信度（经 Area 3 校准器，样本不足时=原始值） [Structure Confidence] */
    structure_confidence?: number
    /** 结构置信度原始值（校准前） [Raw Structure Confidence] */
    raw_structure_confidence?: number
    /** HIGH/MEDIUM/LOW [Confidence Label] */
    confidence_label?: string
    /** 自然语言置信度详情 [Confidence Detail] */
    confidence_detail?: string
    /** 证据：涨停/炸板/涨跌家数/集中度 [Evidence] */
    evidence?: Record<string, unknown>
    /** 大小盘偏向 [Size Bias] */
    size_bias?: Record<string, unknown>
    /** 板块资金流向（outflow/inflow/switch） [Sector Flow] */
    sector_flow?: Record<string, unknown>
    /** [Structure Type] */
    structure_type: "trend_continuation" | "grouping" | "euphoria" | "reversal" | "speculation" | "chaos" | "range_bound" | "weak" | string
    /** [Fallback Structure] */
    fallback_structure: "trend_continuation" | "grouping" | "euphoria" | "reversal" | "speculation" | "chaos" | "range_bound" | "weak" | string
    /** 三段验证点：竞价/开盘30/盘中 [Verify Points] */
    verify_points?: Record<string, unknown>
    /** 可证伪条件（≥2条） [Falsify Conditions] */
    falsify_conditions: Array<string>
    /** 假设卡唯一标识，供 ScenarioPlan 引用 [Input Id] */
    input_id?: string
    /** LLM 推理链摘要（每步引用输入字段名），供证据抽屉展示 [Reasoning Chain] */
    reasoning_chain?: Array<Record<string, unknown>>
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/t_trading.json */
  export interface TTradeRecord {
    suggestion: TTradeSuggestion
    /** [Risk Passed] */
    risk_passed: boolean
    /** 拦截的 rule_id [Risk Blocks] */
    risk_blocks?: Array<string>
    /** [Approved By] */
    approved_by?: string | null
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/t_trading.json */
  export interface TTradeSuggestion {
    /** [Code] */
    code: string
    /** [Name] */
    name: string
    /** buy(正T) | sell(反T) [Direction] */
    direction: string
    /** positive | reverse [T Type] */
    t_type: string
    /** [Reason] */
    reason: string
    /** 必设证伪条件 [Falsify] */
    falsify: string
    /** 做 T 仓位占比 ≤1/3 [Position] */
    position: number
    /** [Settled Today] */
    settled_today?: boolean
    /** 建议置信度：偏离中值接近度 × 量能衰减度（plan §5.2，N-12） [Confidence] */
    confidence?: number
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/journal.json */
  export interface ThresholdProposal {
    /** 复盘日期 YYYY-MM-DD [Date] */
    date: string
    /** 阈值指标，如 fail_rate [Metric] */
    metric: string
    /** 当前统计值 [Current Value] */
    current_value: number
    /** 当前生效阈值 [Threshold] */
    threshold: number
    /** raise | lower [Direction] */
    direction: string
    /** 规则统计生成的原因 [Reason] */
    reason: string
    /** 采纳人工号（None=待确认） [Approved By] */
    approved_by?: string | null
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/analysis_trace.json */
  export interface ToolCallRecord {
    /** 工具/数据源名，如 opentdx.stock / openkph.dadan_trend [Name] */
    name: string
    /** [Args] */
    args?: Record<string, unknown>
    /** [Ok] */
    ok?: boolean
    /** [Latency Ms] */
    latency_ms?: number
    /** [Bytes] */
    bytes?: number
    /** [Note] */
    note?: string
  }

  /** 来自 contracts/risk.json */
  export interface TradeIntent {
    /** 关联事件 id，如 EVT-20261126-1420-001 [Event Id] */
    event_id?: string
    /** 意图类型，如 T_SELL / T_BUY [Type] */
    type?: string
    /** 目标标的 {code, name} [Target] */
    target?: Record<string, unknown>
    /** 本次调整仓位比例 [Size Ratio] */
    size_ratio?: number
    /** 是否当日必须了结 [Must Close Today] */
    must_close_today?: boolean
    /** T 的证伪条件 [Falsify] */
    falsify?: string
    /** [Reason] */
    reason?: string
    /** 风控预检结果，如 PASS [Risk Precheck] */
    risk_precheck?: string
    /** [Code] */
    code?: string | null
    /** buy | sell [Direction] */
    direction?: string | null
    /** [Signal Ref] */
    signal_ref?: string | null
    /** [Risk Approved] */
    risk_approved?: boolean
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/base.json */
  export interface UILinks {
    /** [Chart Marks] */
    chart_marks?: Array<ChartMark>
    /** [Evidence Ref] */
    evidence_ref?: string | null
  }

  /** 来自 contracts/base.json */
  export interface UnifiedEnvelope {
    /** [Agent Id] */
    agent_id: "Orchestrator" | "ReviewAgent" | "PlanAgent" | "PreMarketAgent" | "AuctionAgent" | "Open30Agent" | "IntradaySentinel" | "TTradingAgent" | "RiskAgent" | "JournalAgent"
    /** 唯一事件 id（EVT-YYYYMMDD-HHMMSS-NNN） [Event Id] */
    event_id?: string
    /** [Timestamp] */
    timestamp?: string
    /** 规则版本号 [Rule Version] */
    rule_version?: string
    /** 引用过的原始输入（plan §7.1 为字符串数组；内部仍可用 InputRecord） [Input Refs] */
    input_refs?: Array<string | InputRecord>
    /** 本次引用的原始输入明细 [Inputs] */
    inputs?: Array<InputItem>
    /** [Reasoning Chain] */
    reasoning_chain?: Array<ReasoningChainStep>
    /** LLM 原始输出（脱敏） [Llm Raw] */
    llm_raw?: Record<string, unknown>
    /** [Rules Hit] */
    rules_hit?: Array<RuleHit>
    conclusion?: Conclusion | null
    /** 被验证的假设卡 id（H-YYYYMMDD） [Verification Of] */
    verification_of?: string
    badge_update?: BadgeUpdate | null
    ui_links?: UILinks | null
    /** [Verdict] */
    verdict?: "confirmed" | "falsified" | "pending" | null
    /** [Structure Type] */
    structure_type?: "trend_continuation" | "grouping" | "euphoria" | "reversal" | "speculation" | "chaos" | "range_bound" | "weak" | null
    /** LLM 输出与规则引擎冲突时标 true [Conflict] */
    conflict?: boolean
    /** [Parsed Output] */
    parsed_output?: Record<string, unknown>
  }

  /** 来自 contracts/chart.json */
  export interface VerificationMark {
    /** 时间 HH:MM [Time] */
    time: string
    /** auction | open30 | intraday [Stage] */
    stage: string
    /** pending | confirmed | falsified [Result] */
    result: string
    /** 关联 SignalEvent.event_id [Event Id] */
    event_id?: string
    /** 证伪证据，如 板块涨停9→4 [Evidence] */
    evidence?: string
    /** 关联假设卡，如 H-01 [Link] */
    link?: string
  }

  /** 来自 contracts/verification.json */
  export interface VerificationResult {
    /** [Structure Type] */
    structure_type: string
    auction?: VerificationVerdict | null
    open30?: VerificationVerdict | null
    intraday?: VerificationVerdict | null
    /** [Overall] */
    overall?: "confirmed" | "falsified" | "pending"
    /** 被证伪的假设卡，回写验证记录（仅验证 Agent 可写） [Falsified Writes Back] */
    falsified_writes_back?: Array<Record<string, unknown>>
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/verification.json */
  export interface VerificationVerdict {
    /** auction | open30 | intraday [Stage] */
    stage: string
    /** 被验证的假设卡 id（H-YYYYMMDD） [Hypothesis Id] */
    hypothesis_id: string
    /** 写者 Agent（AuctionAgent/Open30Agent/IntradaySentinel 白名单） [Written By] */
    written_by?: string | null
    /** 取代本卡的新的假设卡 id；非空且徽章为 confirmed 时迁移 recompute [Superseded By] */
    superseded_by?: string | null
    /** [Structure Type] */
    structure_type?: string | null
    /** [Confirmed] */
    confirmed?: number
    /** [Falsified] */
    falsified?: number
    /** [Pending] */
    pending?: number
    /** [Result] */
    result: "confirmed" | "falsified" | "pending"
    /** [Matched Points] */
    matched_points?: Array<string>
    /** [Failed Points] */
    failed_points?: Array<string>
    /** 证伪后的备选结构枚举（规则写；confirmed 时为 None） [New Structure Hint] */
    new_structure_hint?: "trend_continuation" | "grouping" | "euphoria" | "reversal" | "speculation" | "chaos" | "range_bound" | "weak" | null
    /** LLM/降级说明文本（仅 Open30Agent 填） [Hint Text] */
    hint_text?: string
    /** 动作建议（≤仓位数字，仅说明） [Suggested Action] */
    suggested_action?: string
    /** [Evidence Refs] */
    evidence_refs?: Array<string>
    /** 本段验证事件 id（ids.next_event_id 生成，供图表核验） [Event Id] */
    event_id?: string
    /** [Chart Marks] */
    chart_marks?: Array<ChartMark>
    /** [Timestamp] */
    timestamp?: string
  }

  /** 来自 contracts/verification.json */
  export interface VerifyPoint {
    /** [Stage] */
    stage: "auction" | "open30" | "intraday"
    /** 展示文案（如“龙头高开≥2%且有量”） [Text] */
    text: string
    /** 白名单指标名（见 VERIFICATION_METRICS） [Metric] */
    metric: string
    /** [Comparator] */
    comparator?: "ge" | "le" | "eq" | "bool"
    /** threshold_config 键名；None=纯 bool/文本 [Threshold Ref] */
    threshold_ref?: string | null
    /** 可选点：缺失不记 pending（仅影响降级口径） [Optional] */
    optional?: boolean
  }

  /** 来自 contracts/stock_analysis.json */
  export interface WatchItem {
    /** [Code] */
    code: string
    /** [Name] */
    name?: string
    /** [Added At] */
    added_at?: string
    /** [Note] */
    note?: string
    /** [Last Analysis Id] */
    last_analysis_id?: string
    /** [Last Action] */
    last_action?: string
    /** [Last Confidence] */
    last_confidence?: number
    /** [Last At] */
    last_at?: string
    /** [Next Due Ms] */
    next_due_ms?: number
  }

  /** 来自 contracts/market.json */
  export interface YesterdayLimitPremium {
    /** [Date] */
    date: string
    /** [Avg Premium] */
    avg_premium?: number
    /** [Count] */
    count?: number
  }

}
