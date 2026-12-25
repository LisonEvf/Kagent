/** UI v2 领域类型：与后端 /api/v2 契约一一对应（kagent/live/judgements.py / service.py）。 */

export type Stance = 'ATTACK' | 'DEFEND' | 'OBSERVE'
export type JudgementStatus = 'SUSPENDED' | 'CONFIRMED' | 'FALSIFIED' | 'REVISED' | 'PENDING'
export type Tone = 'up' | 'down' | 'flat'
export type EvidenceTab = 'input' | 'llm' | 'rules' | 'verify' | 'iv'
export type DecisionAction = 'accept' | 'doubt' | 'ignore' | 'confirm'

export interface Meta {
  source: string
  quality: 'ok' | 'degraded'
  collected_at: string
  trade_date: string
  next_trading_day: string
  generated_at: string
  ttl_s: number
  data_mode: string
  narrative?: {
    provider: string
    model: string
    source: 'llm' | 'template'
    enabled: boolean
    reason?: string
    prompt_id?: string
    prompt_version?: string
    latency_ms?: number
    cached?: boolean
    provider_info?: { provider: string; model: string; base_url: string; configured: boolean }
  }
}

export interface PhaseBlock {
  name: string
  note: string
  /** 精确市场机制时段（与后端 market_segment 同源，可选兼容旧后端） */
  segment?: string
  segment_note?: string
  next_check: string
}

export interface IndexQuote {
  code: string
  name: string
  close: number
  pre_close: number
  /** 盘前无报价时为 null（不是 0，更不是 -100） */
  chg: number | null
  /** 盘前该指数还没有报价 */
  no_quote?: boolean
  amount_yi: number
  high: number
  low: number
  open: number
  spark?: number[]
  ma20?: number
  dev_ma20?: number
}

export interface Breadth {
  n: number
  up: number
  down: number
  flat: number
  limit_up: number
  limit_down: number
  up_gt5: number
  down_lt5: number
  median: number
  mean: number
  amount_yi: number
  main_net_yi: number
  up_ratio: number
  limit_up_ratio: number
  // ---- D13/D14：新增维度（后端已输出，此前前端未声明）----
  /** 炸板家数。**缺失时为 undefined，不是 0**——「0 家炸板」是极强证据，不能被「没样本」冒充 */
  fail_limit?: number | null
  /** 炸板率，0-1 小数（与 `up_ratio` 同口径）。**注意不是百分数** */
  fail_rate?: number | null
  fail_limit_ratio?: number | null
  /** 触及涨停家数（炸板率的分母来源：只含触板样本） */
  touched_limit?: number | null
  /** 涨停晋级率，**百分数**（昨日涨停今日仍涨停） */
  promotion_rate?: number | null
  /** 亏钱效应，**百分数**（昨日涨停股今日平均跌幅取负，正数 = 在亏钱） */
  loss_effect?: number | null
  /** 昨日涨停池中匹配到今日行情的样本数（晋级率的分母） */
  prev_pool_n?: number | null
  open_n?: number
  open_up?: number
  open_flat?: number
  open_down?: number
  open_ratio?: number
}

/** 情绪周期判定（`kagent.analysis.sentiment_cycle` 的产物，经 sentiment_wiring 聚合）。
 *
 *  `available=false` 表示**证据不足、未判定**——UI 必须如实显示，
 *  不能兜底成「退潮」（那是编造结论）。
 */
export interface SentimentCycle {
  available: boolean
  phase: 'ice' | 'warmup' | 'hot' | 'overheat' | 'cooling' | 'unknown' | null
  /** W4：阶段序码（标签枚举，不是0-100强度分/概率） */
  stage_level?: number | null
  /** @deprecated W4 前的固定标签分；不可再读作强度/概率 */
  score?: number | null
  description: string
  conditions?: Record<string, 'matched' | 'not_matched' | 'unavailable'>
  missing_conditions?: string[]
  metrics: {
    promotion_rate: number | null
    loss_effect: number | null
    limit_down_seal: number | null
    consecutive_limit_up: number | null
    breadth_ratio: number | null
    fail_rate: number | null
  } | null
  /** 缺失的关键指标名（available=false 时非空） */
  missing: string[]
  /** 参与了判定、但数据源未提供完整支持的指标 */
  degraded?: string[]
}

/** W4：四维市场读数；没有综合分，不产生动作（动作只在 playbook）。 */
export interface MarketReadDimension {
  available: boolean
  state: string
  label: string
  facts: Record<string, any>
  missing?: string[]
  note?: string
  degraded?: string[]
  condition_states?: Record<string, string>
}

export interface MarketRead {
  version: string
  as_of: string
  available: boolean
  complete: boolean
  dimensions: {
    breadth: MarketReadDimension
    sentiment: MarketReadDimension
    liquidity: MarketReadDimension
    mainline_style: MarketReadDimension
  }
  missing: string[]
  decision_entry: 'playbook'
  is_decision: false
  no_composite_score: true
  note: string
  reference_only?: Record<string, any>
}

/** 板块轮动追踪（今日 vs 昨日排名变化）。 */
export interface RotationTracking {
  today_leaders: string[]
  yesterday_leaders: string[]
  new_entries: string[]
  exits: string[]
  /** 领涨连续性 0-1 */
  continuity: number
  rotation_direction: '扩散' | '收敛' | '切换'
}

export interface Liquidity {
  amount_yi: number
  ratio: number
  state: 'EXPANDING' | 'CONTRACTING' | 'NEUTRAL'
  main_net_yi: number
}

export interface SizeBias {
  spread: number
  state: 'SMALL_HOT' | 'LARGE_HOT' | 'BALANCED'
  small: number
  large: number
}

export interface ConceptRow {
  code: string
  name: string
  chg: number
  lead_code: string
  lead_name: string
  lead_chg: number
}

export interface HotConcept {
  name: string
  count: number
  codes: string[]
  limit_ups: number
  amount_yi: number
}

export interface Leader {
  code: string
  name: string
  chg: number
  close: number
  amount_yi: number
  turnover: number
  main_net_yi: number
  concepts: string[]
  sector: string
  /** W3：以下字段只在规范角色对象里出现，旧成交额榜单不保证有 */
  boards?: number
  first_seal?: string
  is_limit_up?: boolean
  role?: string
  role_scope?: 'market_emotion' | 'local_pool' | string
  role_label?: string
  role_reason?: string
  leader_rank?: number
}

export interface StructureBlock {
  type: string
  reasons: string[]
  decided_by: string
}

export interface DailyCtx {
  d: string
  cyb_chg: number
  sh_chg: number
  kc_chg: number
  spread: number
  amt_total_yi: number
  amt_ratio: number
  tech_strength: number
}

export interface Market {
  date: string
  structure: StructureBlock
  tone: Stance
  indexes: IndexQuote[]
  breadth: Breadth
  /** 情绪周期聚合（D14-04）。证据不足时 available=false，**不可兜底成退潮** */
  sentiment?: SentimentCycle
  /** 最高连板高度；无涨停时可能为 null */
  streak_max?: number | null
  liquidity: Liquidity
  size_bias: SizeBias
  concepts: ConceptRow[]
  industries: ConceptRow[]
  hot_concepts: HotConcept[]
  /** @deprecated W3 起是成交额活跃股的兼容别名；正名 active_amount_leaders。 */
  leaders: Leader[]
  /** 成交额活跃股（不是龙头） */
  active_amount_leaders?: Leader[]
  /** W3 市场情绪龙头：全市场涨停池最高连板，最高板可并列 */
  market_emotion_leaders?: Leader[]
  market_emotion_leader?: Leader | null
  market_emotion_leaders_meta?: {
    version?: string
    status?: 'ok' | 'no_limit_up' | 'unknown' | string
    leaders_n?: number
  }
  role_definition_version?: string
  /** W4：四维事实读数（无综合分，不是动作） */
  market_read?: MarketRead
  /** W4：旧宽度标签仅参考，不是主结构标签 */
  legacy_breadth_label?: {
    type?: string
    reasons?: string[]
    source?: string
    reference_only?: boolean
  }
  /** 题材线：市场自己的共动结构切出来的主线，**每条线各有各的龙头**。
   *  取代旧的"全市场只有一个 leaders 列表 + 按下标分配角色"。 */
  theme_lines?: ThemeLinesBlock
  top_list: Array<{ code: string; name: string; chg: number; close: number; amount_yi: number }>
  bottom_list: Array<{ code: string; name: string; chg: number; close: number; amount_yi: number }>
  daily: DailyCtx[]
  /** A3（D7-24）：板块轮动（板块级聚合）。取数失败时 available=false。 */
  rotation?: RotationBlock
}

/** 题材线内的角色。同一只票可以在不同线里是不同角色（多龙头的正确表达）。 */
export interface ThemeRole {
  code: string
  name: string
  role: '龙头' | '先锋' | '中军' | '跟风'
  chg: number
  amount_yi: number
  /** 连板数：1=首板，0=未涨停 */
  boards: number
  is_limit_up: boolean
  mv_yi: number
  first_seal: string
  /** 为什么判它是这个角色（给人看的判定依据） */
  reason: string
  /** W3：role 只在所属 scope/line 内成立；跨线要靠 line_id 区分 */
  line_id?: string
  role_scope?: 'line' | string
  role_label?: string
}

export interface ThemeLine {
  line_id: string
  name: string
  /** llm = 模型自动命名；fallback = 代表股缩写 */
  named_by: string
  codes: string[]
  chg: number
  limit_up_n: number
  amount_yi: number
  max_boards: number
  cohesion: number
  /** 稳定性 0~1；null=历史不足/待确认（不是 0 分） */
  stability: number | null
  stability_note: string
  roles: ThemeRole[]
  /** W3：线内龙头可并列；leader 是第一条兼容字段 */
  leaders?: ThemeRole[]
  leader_scope?: 'line'
  leader_status?: 'ok' | 'no_limit_up' | 'unknown'
  /** 凝聚低于 MIN_COHESION：低证据分观察，不是主线 */
  low_confidence?: boolean
  /** 该线**全部**成分（含未入选角色的），按涨幅降序；UI 成员列表用 */
  members?: ThemeRole[]
  /** concept = 概念内共动线（与判断对齐）；market = 全市场共动线 */
  kind?: 'concept' | 'market'
  /** 概念线的概念标识 */
  concept?: { name: string; code: string }
  /** 概念热度（涨停×3 + 涨幅 + 成交额分位 + 上涨占比×2） */
  heat?: number
  /** 同概念内的主组 */
  primary?: boolean
  /** 子群指回主组 */
  sibling_of?: string
  concept_groups?: number
  concept_heat?: number
  up_ratio?: number
  /** 上一次采样的热度与差值（分钟级趋势） */
  heat_prev?: number
  heat_delta?: number
  heat_trend?: 'up' | 'down' | 'flat' | 'new'
  /** 热度采样序列（用于 sparkline） */
  heat_hist?: number[]
  leader: ThemeRole | null
}

export interface StyleShift {
  shifted: boolean
  from: string[]
  to: string[]
  reasons: string[]
  next_check: string
  severity: string
  suggestion: string
}

export interface ThemeLinesBlock {
  available: boolean
  lines: ThemeLine[]
  shift?: StyleShift | null
  stats?: Record<string, unknown>
  reason?: string
}

export interface RotationSector {
  name: string
  code: string
  kind: 'concept' | 'industry' | string
  chg: number
  /** 口径：tdx_board_index=板块指数(close/pre_close, 官方口径) | probe_mean=探针均值(参考，口径不完整) */
  chg_basis?: string
  /** 来源：tdx=板块指数 | probe=探针成分股均值 */
  chg_source?: 'tdx' | 'probe' | string
  /** 探针成分股均涨幅（仅参考，不参与排行与价差） */
  probe_mean?: number
  probe_n?: number
  /** 探针区间（最弱/最强那只探针的涨跌幅） */
  chg_min?: number
  chg_max?: number
  members?: number
  limit_up: number
  limit_down: number
  main_net_yi: number
  leads?: Array<{ code: string; name: string; chg: number }>
}

export interface RotationBlock {
  available: boolean
  strong: RotationSector[]
  weak: RotationSector[]
  spread: number
  /** 价差所用口径（两极板块的 chg_basis） */
  chg_basis?: string
  switching: boolean
  flow_basis?: string
  note?: string
  net_spread?: number
  /** D14-04：今日 vs 昨日板块排名变化。首次运行（无昨日榜）时 continuity=0 */
  tracking?: RotationTracking | null
}

/** B（D7-26）：RotationAnalyst 的矛盾发现条目（不进入判断卡）。 */
export interface Observation {
  pattern: 'ROTATION' | 'STYLE_SHIFT' | 'DIVERGENCE' | 'CONTRADICTION' | 'NONE'
  text: string
  evidence_refs: string[]
  falsify: string
  confidence: number
}

export interface ObservationsBlock {
  ok: boolean
  items: Observation[]
  reason?: string
  note?: string
  provider?: string
  model?: string
  cached?: boolean
}

export interface EvidenceRow {
  field: string
  label: string
  value: string
  when: string
  source: string
  quality: 'ok' | 'warn' | 'bad'
  derived: boolean
  why: string
}

export interface RuleRow {
  id: string
  ok: boolean | null
  detail: string
}

export interface BreakdownRow {
  label: string
  score: number
  weight: number
  note: string
}

export interface HistoryPoint {
  t: string
  v: number
  why: string
  label?: string
}

export interface MetricChip {
  label: string
  value: string
  tone: Tone
}

/** 盘内验证点：一个带明确时刻与判据的可检验断言。 */
export interface IntradayPoint {
  at: string
  phase: string
  label: string
  criterion: string
  refs: string[]
  strict: boolean
  /** hit / miss / pending / skipped —— 未到时间与缺数据都不算证伪 */
  result?: string
  note?: string
}

export interface Judgement {
  id: string
  seq: number
  agent: string
  agent_role: string
  title: string
  claim: string
  /** 后端生成的直白“所以”一句（≤24 字；不新增事实）。缺失时前端回退到倾向固定映射。 */
  takeaway?: string
  stance: Stance
  status: JudgementStatus
  status_label: string
  status_since?: string
  confidence: number
  confidence_prev: number | null
  confidence_delta: number | null
  /** W4：证据分（= confidence 的同值别名）；不是概率/胜率 */
  evidence_strength?: number
  evidence_strength_prev?: number | null
  evidence_strength_delta?: number | null
  /** 证据分校准态：sufficient=false 时 calibrated=null，只显示"未校准" */
  confidence_calibration?: {
    raw?: number
    calibrated?: number | null
    delta?: number | null
    n?: number
    sufficient?: boolean
    note?: string
  } | null
  confidence_history: HistoryPoint[]
  breakdown: BreakdownRow[]
  when: { at: string; trigger: string; detail: string }
  why: { text: string; refs: string[] }
  how: { verify: string; method: string; refs: string[] }
  metrics: MetricChip[]
  evidence: EvidenceRow[]
  rules: RuleRow[]
  falsify: string[]
  confirm: string[]
  codes: string[]
  concepts: string[]
  /** 关联题材线（后端按全量成员反查；可能为空） */
  line_ids?: string[]
  line_names?: string[]
  next_check: string
  horizon: string
  /** 盘内可验证的时间点（09:26 / 10:00 / 13:30 / 14:45），到点即求值。
   *  与次日验证并存：盘内抓到问题当场证伪，盘中确认只是"当前阶段成立"。 */
  intraday_points?: IntradayPoint[]
  /** 验证引擎写回的逐点结果：已采信 = 当日全部 confirm 点 hit（不是次日已验证） */
  verify_points?: Array<{
    key?: string
    kind?: string
    text: string
    result: 'hit' | 'miss' | 'unknown' | string
    actual?: unknown
    detail?: string
    at?: string
  }>
  intraday_phase?: string
  intraday_phase_label?: string
  intraday_summary?: { hit: number; miss: number; pending: number; note: string }
  /** 基于历史复盘的先验：同类判断过去被结算成什么结果。 */
  review_context?: {
    settled_total: number
    hit: number
    miss: number
    changed: number
    accuracy: number | null
    prior_note: string
    /** 该判断自己曾经被证实后证伪过多少次（最该警惕） */
    own_flips: number
    own_flip_causes: string[]
    recent_flips: Array<{ title: string; cause: string; lesson: string; at: string }>
  }
  narrative_source: 'template' | 'llm'
  fallback_used: boolean
  /** A5（D7-25）：同轴对立面。W4 起只有 display_complement，仅供展示、非概率、不参与门控。 */
  counterpart?: {
    stance: Stance
    title: string
    display_complement: number
    display_only: true
    rule: string
  } | null
  llm?: {
    provider?: string
    model?: string
    prompt_id?: string
    prompt_version?: string
    latency_ms?: number
    cached?: boolean
    reason?: string
  }
}

export interface WatchItem {
  code: string
  name: string
  chg: number
  value: string
  kind?: string
  role?: string
  role_scope?: string
  role_label?: string
  role_reason?: string
  line_id?: string
  line_low_confidence?: boolean | null
  sector?: string
  amount_yi?: number
  main_net_yi?: number
  turnover?: number
  alert?: boolean
  judgement_ids?: string[]
  cost?: number
  shares?: number
}

export interface Watchlist {
  L1: WatchItem[]
  L2: WatchItem[]
  L3: WatchItem[]
  note: string
}

export interface Alert {
  id: string
  level: 'info' | 'warn' | 'danger'
  kind: string
  code: string
  name: string
  title: string
  subtitle: string
  why: string[]
  judgement_id: string | null
  confidence: number
  need_confirm: boolean
  created_at: string
  actions: string[]
  /** T+1 门控（D7-17）：卖出信号对应的建仓状态与行动清单 */
  t1?: T1Gate
}

/** 建仓状态（kagent/live/t1.position_state） */
export interface PositionState {
  state: 'none' | 'today' | 'earlier' | 'unknown'
  label: string
  since: string | null
  sellable: boolean | null
  source?: string
  note: string
}

/** 卖出信号的 T+1 门控结论（kagent/live/t1.sell_gate） */
export interface T1Gate {
  state: PositionState['state']
  sellable: boolean | null
  since?: string | null
  headline: string
  advice: string[]
  note?: string
}

export type AgentRoleKey =
  | 'review' | 'plan' | 'flow' | 'risk' | 'auction'
  | 'open30' | 'sentinel' | 'journal' | 'ttrade' | 'human'

/** LEGACY 旧模板讨论消息；主展示已改为 DecisionAuditFlow。 */
export interface DiscussionMessage {
  id: string
  event_id: string
  date: string
  agent: string
  agent_role: string
  role_key: AgentRoleKey
  time: string
  text: string
  refs: Array<{ label: string; value: string; field: string }>
  at: string[]
  rule_version: string
  tone: 'normal' | 'warn' | 'block' | 'evidence'
  card_id: string | null
  tag: string
  /** true = 当前快照模板生成的情景推演，不是历史落库发言/实时 LLM 讨论 */
  simulated?: boolean
}

/** 决策审计事件：真实规则/验证/结果/人工留痕；不是 Agent 发言。 */
export interface DecisionAuditEvent {
  event_id: string
  trade_date: string
  /** 真实事件时间；没有真实时间时为空串，前端不补造。 */
  at: string
  actor: string
  actor_kind: 'rule' | 'llm' | 'human'
  authority: 'decision' | 'audit' | 'human' | 'advisory'
  event_type: 'data' | 'judgement' | 'verification' | 'forecast_freeze'
    | 'forecast_result' | 'flip' | 'human' | 'review' | string
  title: string
  text: string
  target_ref: string
  card_id: string | null
  snapshot_id: string
  trigger_ref: string
  evidence_refs: Array<{ label: string; value: string; field: string }>
  tone: 'normal' | 'ok' | 'warn' | 'block'
  simulated: false
}

export interface DecisionChallenge {
  id: string
  target_ref: string
  challenge_type: 'counterexample' | 'missing_evidence' | 'internal_conflict'
  claim: string
  evidence_refs: string[]
  test_condition: string
  severity: 'low' | 'medium' | 'high'
  /** LLM 反例：恒定 advisory，无投票权、不改 action/risk/仓位。 */
  authority: 'advisory'
  simulated: false
}

export interface DecisionChallengeRun {
  run_id?: string
  trade_date?: string
  at?: string
  provider?: string
  model?: string
  prompt_id?: string
  prompt_version?: string
  ok?: boolean
  reason?: string
}

export interface DecisionChallengeState {
  available: boolean
  items: DecisionChallenge[]
  run: DecisionChallengeRun | null
  note?: string
}

export interface DecisionAuditState {
  as_of: string
  generated_at: string
  mode: 'decision_audit'
  events: DecisionAuditEvent[]
  counts: Record<string, number>
  challenges: DecisionChallengeState
  note: string
}

export interface VerificationPoint {
  text: string
  value: string
  result: 'pending' | 'confirmed' | 'falsified' | 'warn'
}

export interface VerificationStage {
  stage: string
  label: string
  at: string
  status: 'pending' | 'confirmed' | 'falsified'
  points: VerificationPoint[]
}

export interface VerificationPlan {
  hypothesis_id: string
  stages: VerificationStage[]
  next_check: string
  rule_version: string
  note: string
}

export interface TimelineNode {
  id: string
  time: string
  label: string
  phase: string
  state: 'done' | 'now' | 'next' | 'todo'
  date: string
  /** 该阶段该关注什么（时间轴悬停注释） */
  focus?: string
}

export interface RiskBlock {
  tone: 'OK' | 'WARN' | 'BLOCK'
  position_cap: number
  position_pct: number
  blocks: Array<{ rule: string; text: string }>
  notes: string[]
}

export interface Bootstrap {
  meta: Meta
  phase: PhaseBlock
  market: Market
  judgements: Judgement[]
  /** B（D7-26）：LLM 矛盾发现（不进入判断卡，不改变规则结论）。 */
  observations?: ObservationsBlock
  watchlist: Watchlist
  alerts: Alert[]
  /** 兼容字段：bootstrap 现在返回空数组；真实审计用 decision_audit */
  discussion: DiscussionMessage[]
  decision_audit: DecisionAuditState
  verification: VerificationPlan
  timeline: TimelineNode[]
  risk: RiskBlock
  /** 聚焦观察：剔除封死涨停后，只看加速上涨 / 题材线引领的标的（只读派生）。 */
  focus?: FocusPayload
}

export interface KBar {
  d: string
  o: number
  h: number
  l: number
  c: number
  v: number
  amt: number
  turnover: number
}

export interface IntradayPoint {
  t: string
  p: number
  avg: number
  v: number
}

export interface ChipBin {
  price: number
  weight: number
  profit: boolean
}

export interface ChipData {
  bins: ChipBin[]
  avg_cost: number
  profit_ratio: number
  range90: [number, number]
  peak: number
  last_close: number
  bars_used: number
  method: string
  derived: boolean
  /** 参与计算的日线根数（后端 chip_window 回显） */
  window?: number
  window_src?: 'request' | 'default'
}

export interface KeyLevel {
  type: string
  label: string
  value: number
  source: string
}

export interface StockDetail {
  code: string
  market: string
  name: string
  as_of: string
  quote: {
    close: number
    pre_close: number
    open: number
    high: number
    low: number
    chg: number
    amount_yi: number
    turnover: number
    vol_ratio: number
    main_net_yi: number
    main_net_5d_yi: number
  }
  kline: KBar[]
  intraday: IntradayPoint[]
  chip: ChipData
  key_levels: KeyLevel[]
  flow: {
    main_in_yi: number
    main_out_yi: number
    main_net_yi: number
    retail_net_yi: number
    note: string
    derived: boolean
  }
  sector: { concepts: string[]; industry: string[]; sector_limit_ups: number }
  data_quality: { source: string; quality: string; collected_at: string }
}


// ───────── 交易计划（/api/v2/action）─────────
export interface WindowLook {
  k: string
  v: string
  target: string
  state: 'pending' | 'baseline' | 'live'
}

export interface ActionWindow {
  id: string
  label: string
  time: string
  state: 'done' | 'now' | 'next' | 'later'
  goal: string
  look: WindowLook[]
  do: string[]
  avoid: string[]
  gaps: string[]
}

export interface TradePlan {
  code: string
  name: string
  chg: number
  close: number
  board?: string
  chase_max?: number
  stance: string
  stance_reason: string
  entry: { trigger: string; zone: [number, number]; basis: string }
  add: { trigger: string; zone: [number, number]; basis: string }
  stop: { price: number; pct: number; basis: string }
  target: { t1: number; t2: number; basis: string }
  rr: number
  size: { pct: number; risk_pct: number; basis: string }
  falsify: string[]
  window: string
  evidence: string[]
  gaps: string[]
  judgement_id: string | null
  execution?: { status: 'executed' | 'pending'; fills_n: number; avg_price: number | null }
  position?: PositionState
  t1?: string
  t2?: string
  /** 策略层：今天到底买不买得到（涨停/一字/开板/追高） */
  actionability?: Actionability
  /** 策略层：凯利仓位（受单票上限与市场状态预算双重约束） */
  kelly?: KellyResult
}

export interface Actionability {
  level: 'TRADABLE' | 'EXTENDED' | 'LIMIT_UP_OPEN' | 'SEALED' | 'ONE_WORD' | 'UNKNOWN'
  label: string
  tradable: boolean
  reasons: string[]
  next_day_note: string
  entry_unreachable: boolean
  seal_ratio: number | null
  gap_to_limit_pct: number | null
}

export interface KellyResult {
  pct: number
  kelly_raw: number
  edge: number
  p_win: number
  b: number
  rr: number
  fraction: number
  sample: 'history' | 'insufficient' | 'prior' | 'invalid'
  cap: number
  binding: 'kelly' | 'cap' | 'none' | 'untradable'
  reasons: string[]
}

/** 市场状态（策略层）：结构市 / 无主线轮动 / 震荡 / 防御 / 证据不足 */
export interface RegimePayload {
  state: 'STRUCTURE' | 'ROTATION' | 'TREND' | 'DEFENSE' | 'DATA_MISSING'
  label: string
  desc: string
  score: number
  confidence: number
  factors: Record<string, number | string | null>
  evidence: string[]
  warnings: string[]
  fallback: boolean
  can_open_new: boolean
  max_total: number
}

export interface GatePayload {
  verdict: 'OPEN' | 'CONFIRM_ONLY' | 'HOLD_ONLY' | 'CONFLICT'
  label: string
  factor: number
  reason: string
  cited: Array<[string, string, string, number]>
  veto_card: string | null
}

/** 今日决策卡：回答「今天做什么、开多大、能不能买到」 */
export interface Playbook {
  action: 'OPEN' | 'SMALL' | 'CONFIRM_ONLY' | 'HOLD_ONLY' | 'NO_TRADE'
  action_label: string
  mode: string
  mode_label: string
  can_open_new: boolean
  max_total: number
  new_positions: { count: number; single_cap: number; single_pct: number }
  headline: string
  why: string[]
  next_day_plan: string[]
  checklist: Array<{ phase: string; item: string; value: string; target: string; state: string }>
  blocked: Array<{ code: string; name: string; level: string; label: string; reason: string; next_day_note: string }>
  alternatives: {
    items?: Array<{
      code: string; name: string; chg: number; close: number; amount_yi: number
      vol_ratio: number; main_net_yi: number; score: number; reasons: string[]
    }>
    /** 入场模板命中：中军蓄势 / 回踩确认（RR≥2，已按 score 排序） */
    setups?: {
      available?: boolean
      items?: Array<{
        code: string; name: string; kind: string
        chg: number; close: number; amount_yi: number; vol_ratio: number
        main_net_yi: number | null
        entry: number; stop: number; target: number
        risk_reward: number; score: number
        reasons: string[]
        entry_zone?: number[]
        actionability?: {
          level: string; label: string; tradable: boolean
          entry_unreachable?: boolean; reasons?: string[]
        }
      }>
      by_kind?: Record<string, number>
      scanned_n?: number
      passed_n?: number
      coarse_n?: number
      truncated_n?: number
      output_truncated_n?: number
      kline_failed_n?: number
      rejected_sample?: string[]
      note?: string
    }
    rejected_sample?: string[]
    basis?: string
    note?: string
    /** true = 当前剧本不允许开仓/预算为 0，候选只能观察，不是可购买清单 */
    watch_only?: boolean
    hot_members_n?: number
  }
  regime: RegimePayload
  gate: GatePayload
  /** D11-10：本次动作是否由滞回带「保持」而来（边界附近不来回跳档） */
  hysteresis_held?: boolean
  /** D11-09：凯利归一化后的逐票权重（不是等权摊平） */
  allocations?: Array<{
    code: string; name: string; kelly_pct: number; weight: number; reason: string
    group?: string; group_label?: string; trimmed_from?: number; trim_reason?: string
  }>
  /** D11-08：按主线的暴露汇总 */
  sector_exposure?: Array<{ group: string; label: string; weight: number; codes: string[] }>
  /** D11-08：板块暴露上限触发的裁剪记录 */
  sector_trims?: Array<{ code: string; name: string; group: string; before: number; after: number; reason: string }>
  /** 方法闸门（例如研究观察期暂停自动分配）：独立的权限说明，不是动作词 */
  method_guard?: {
    active?: boolean
    reason_code?: string
    summary?: string
    switches?: Record<string, boolean>
    suppressed?: { action?: string; action_label?: string; can_open_new?: boolean; max_total?: number; allocations_n?: number }
  }
  gaps: string[]
}

export interface HoldingPlan {
  code: string
  name: string
  cost: number
  shares: number
  close: number
  pnl_pct: number
  pnl_amount: number
  value: number
  stop: number
  ma20: number
  action: string
  reason: string
  bought_at?: string
  position?: PositionState
  falsify: string[]
  window: string
  t1?: string
  t2?: string
}

/** 历史记忆（/api/v2/history*）：每日档案 + 回放兑现 + 统计 */
export interface HistoryDaySummary {
  date: string
  structure: string | null
  regime: string | null
  action: string | null
  up_ratio: number | null
  limit_up: number | null
  amount_yi: number | null
  judgements_n: number
  confirmed: number
  falsified: number
  plans_n: number
  filled_n: number
  wins_n: number
  trades_n: number
  market_source: string
}

export interface HistoryOutcome {
  kind: 'plan' | 'card'
  ref_id: string
  as_of: string
  status: 'pending' | 'filled' | 'not_filled' | 'skipped' | 'done'
  entry_price: number | null
  returns: Record<string, number>
  win: boolean | null
  note: string
}

export interface HistoryJudgementRow {
  id: string
  theme: string | null
  title: string | null
  stance: string | null
  confidence: number | null
  status: string | null
  source: string
}

export interface HistoryPlanRow {
  code: string
  name: string
  stance?: string
  zone: [number, number] | null
  stop: number | null
  target1: number | null
  tradable: boolean
  exec_level: string | null
  kelly_pct: number | null
}

export interface HistoryDayDetail {
  date: string
  market: {
    source: string
    note?: string
    indices?: Record<string, { name: string; chg: number | null }>
    breadth?: {
      up: number | null; down: number | null; up_ratio: number | null
      limit_up: number | null; limit_down: number | null
    }
    liquidity?: { amount_yi: number | null; ratio: number | null; state: string | null }
    size_bias?: { spread: number | null; state: string | null }
    structure?: string | null
    hot_concepts?: string[]
  }
  strategy: {
    regime?: string
    gate?: string
    action?: string
    max_total?: number
    blocked_n?: number
    structure?: string
  }
  judgements: HistoryJudgementRow[]
  plans: HistoryPlanRow[]
  outcomes: HistoryOutcome[]
  signals: Record<string, { n: number; names: string[] }>
  trades: { n?: number; buy_n?: number; sell_n?: number; buy_amount?: number; sell_amount?: number }
  /** 当日盘中轨迹（D12-04）：某张卡在盘中的姿态/证据分变化 */
  trail?: HistoryTrail[]
  warnings: string[]
}

export interface HistoryTrail {
  card_id: string
  n: number
  first: { at: string; stance: string | null; confidence: number | null; status: string | null; title?: string }
  last: HistoryTrail['first']
  baseline: { at: string; stance: string | null; confidence: number | null; status: string | null } | null
  conf_swing: number | null
  points: HistoryTrail['first'][]
}

export interface HistoryThemeStat {
  theme: string
  total: number
  decided: number
  confirmed: number
  falsified: number
  confirmed_rate: number | null
  avg_confidence: number | null
  calibration: number | null
  sufficient: boolean
}

export interface HistoryStats {
  trade: {
    paired: number; wins: number; losses: number; win_rate: number | null
    avg_win_pct: number | null; avg_loss_pct: number | null; payoff_b: number | null
    open_buys: number; sufficient: boolean; min_paired: number
  }
  strategy: {
    plans_frozen: number; filled: number; wins: number; losses: number; skipped: number
    win_rate: number | null; avg_win_pct: number | null; avg_loss_pct: number | null
    payoff_b: number | null; sufficient: boolean; min_paired: number
  }
  themes: HistoryThemeStat[]
  kelly_inputs: {
    from_fills: { win_rate: number | null; samples: number; b: number }
    from_ledger: { win_rate: number | null; samples: number; b: number }
    chosen: 'ledger' | 'fills' | 'prior'
  }
  ledger_rows: number
  generated_at: string
}

export interface HistoryTimeline {
  items: HistoryDaySummary[]
  total_days: number
  range: [string, string] | null
  stats: HistoryStats
}

/** 交易类型研判（/api/v2/trade-types） */
export interface TradeTypesPayload {
  as_of: string
  holdings_n: number
  allowed: string[]
  kinds: Record<string, {
    label: string
    ok: boolean
    reasons: string[]
    params: Record<string, string | number>
    missing: string[]
  }>
}

/** 纸面账户（/api/v2/paper）：自动执行 + 教训 */
export interface PaperClosed {
  code: string
  name: string
  open_date: string
  close_date: string
  open_price: number
  close_price: number
  shares: number
  pnl: number
  ret_pct: number
  win: boolean
  reason_open: string
  reason_close: string
  plan_ref: string
  playbook_action: string
  regime: string
  kelly_pct: number
  bars_held: number
}

export interface PaperFill {
  id: string
  date: string
  code: string
  name: string
  side: 'buy' | 'sell'
  price: number
  shares: number
  amount: number
  fee: number
  reason: string
  plan_ref: string
  playbook_action: string
  regime: string
  signal_kind: string
  kelly_pct: number
  equity_before: number
}

export interface TradeVerdict {
  code: string
  name: string
  close_date: string
  pnl: number
  ret_pct: number
  win: boolean
  category: 'PATTERN_LOSS' | 'DECEPTION' | 'EXECUTION_SLIP' | 'LUCK'
  label: string
  actionable: boolean
  evidence: string[]
  flags: string[]
  note: string
}

export interface LessonProposal {
  kind: string
  label: string
  statement: string
  samples: number
  sufficient: boolean
  evidence: string[]
  suggestion: string
  requires_human_confirm: boolean
  applies_to: string[]
}

export interface PaperReview {
  summary: {
    total: number
    headline: string
    by_category: Record<string, {
      label: string
      n: number
      wins: number
      win_rate: number | null
      avg_ret_pct: number | null
      sum_pnl: number
      actionable: boolean
      samples: TradeVerdict[]
    }>
  }
  lessons: {
    lessons: LessonProposal[]
    headline: string
    gates: { min_samples: number; flag_share: number }
    counts: Record<string, number>
    auto_applied: boolean
  }
}

export interface PaperAccount {
  name: string
  created_at: string
  stats: {
    initial_cash: number
    cash: number
    equity: number
    market_value: number
    realized_pnl: number
    unrealized_pnl: number
    total_return_pct: number
    max_drawdown: number
    fills_n: number
    closed_n: number
    win_rate: number | null
    avg_win_pct: number | null
    avg_loss_pct: number | null
    payoff_b: number | null
    open_positions: Array<{
      code: string; name: string; shares: number; cost: number
      opened_at: string; last_price: number; market_value: number; unrealized_pnl: number
    }>
  }
  positions: PaperAccount['stats']['open_positions']
  fills: PaperFill[]
  closed: PaperClosed[]
  equity_curve: Array<{ date: string; equity: number; cash: number; market_value: number; realized_pnl: number }>
  last_run: string
  last_action: string
  runs: number
  /** 为什么（没）买入：一句话解释，直接来自执行引擎的同一套判定 */
  why_idle: { code: string; blocked: boolean; text: string; tag?: string }
  log: Array<{ as_of: string; action: string; buys: number; sells: number; equity: number; at: string }>
  review: PaperReview
  /** 纸面状态文件不可读/保存失败时的可见告警（不能静默把账户归零） */
  state_warning?: string | null
}

/** 入场模板候选雷达（L1，只读观察；不是买入建议） */
export interface CandidateRadarItem {
  code: string
  name: string
  kind: string
  score: number
  risk_reward: number
  chg: number
  close: number
  entry: number
  entry_zone: [number, number]
  stop: number
  target: number
  zone_state: string
  zone_label: string
  tradable: boolean
  actionability_label: string
  blocked: boolean
  blocked_reason: string
  allocated: boolean
  allocation_weight: number
  first_seen: string
  is_new_today: boolean
  reasons: string[]
}

export interface CandidateRadarEvent {
  at: string
  kind: 'new' | 'entered_zone' | 'left_zone' | string
  code: string
  name: string
  item_kind: string
  zone_state: string
  zone_label: string
  close: number
  blocked: boolean
  message: string
}

export interface CandidateRadar {
  day: string
  observed_at: string
  generated_at: string
  phase: string
  blocked: boolean
  watch_only: boolean
  blocked_reason: string
  summary: {
    n: number
    n_in_zone: number
    n_near_zone: number
    n_new_today: number
    n_untradable: number
    n_allocated: number
    allocated_weight: number
    blocked: boolean
    watch_only: boolean
    playbook_action: string
    action_label: string
    max_total: number
    headline: string
  }
  items: CandidateRadarItem[]
  events: CandidateRadarEvent[]
  baseline_only: boolean
  note: string
}

export interface ActionPayload {
  as_of: string
  generated_at: string
  phase: string
  phase_note: string
  next_trading_day: string
  summary: {
    stance: string
    executable: number
    max_new_positions: number
    max_total: number
    headline: string
  }
  windows: ActionWindow[]
  plans: TradePlan[]
  holdings: HoldingPlan[]
  limits: { total_cap: number; single_cap: number; risk_per_trade: number; stop_atr: number; note: string }
  gaps: string[]
  /** W3：计划来源必须显式；当前为 active_amount_leaders（成交额活跃股，不是龙头） */
  plan_source?: { key: string; label: string } | string
  plan_source_label?: string
  /** 策略层：今日决策卡（状态 → 打法 → 总仓 → 动作） */
  playbook?: Playbook
  /** 入场模板候选雷达（L1，只读；独立于观察池/自选） */
  candidate_radar?: CandidateRadar
  /** 当前时段的结论（只读派生；回看时改读存档的冻结结论） */
  slot_conclusion?: SlotConclusion | null
  /** /action 真实构建后追加的规则审计事件（Playbook / 风控闸） */
  decision_audit_events?: DecisionAuditEvent[]
}


// ───────── 竞价面板（/api/v2/auction）─────────
export interface AuctionSummary {
  ok: boolean
  pre_close: number
  last_price: number
  open_pct: number
  matched_last: number
  unmatched_last: number
  trend: string
  series: Array<{ t: string; p: number; m: number }>
  n: number
}

export interface BoardOpenStats {
  n: number
  up_open: number
  flat_open: number
  down_open: number
  ratio: number
  label: string
  strong: Array<{ name: string; open_pct: number }>
}

export interface AuctionCheck {
  k: string
  ok: boolean
  value: string
}

export interface AuctionPayload {
  as_of: string
  generated_at: string
  market: { n: number; open_n: number; open_up: number; open_ratio: number }
  verdict: { level: 'ok' | 'half' | 'wait' | 'no'; text: string; checks: AuctionCheck[] }
  boards: Array<{ name: string; code: string; stats: BoardOpenStats }>
  leaders: Array<{
    code: string
    name: string
    chg: number
    pre_close: number
    auction: AuctionSummary
    vol_ratio: number | null
    /** 分板溢价被吃线（%，D7-16）与是否超限 */
    chase_max?: number
    over_ceil?: boolean
    role_scope?: 'market_emotion' | 'active_amount' | string
    role_label?: string
    boards?: number | null
    role_reason?: string
  }>
  /** W3：竞价面板给市场情绪龙头单独一份，别再拿 leaders[0] 当龙头 */
  market_emotion_leaders?: AuctionPayload['leaders']
  active_amount_leaders?: AuctionPayload['leaders']
  premium: {
    base_date: string
    pool_n: number
    matched_n: number
    avg_open: number
    avg_close: number
    positive: boolean
    samples: Array<{ code: string; name: string; open_pct: number; close_pct: number }>
  } | null
  holdings_t: Array<{
    code: string
    name: string
    dev_th?: number
    t: { ok: boolean; last_p: number; avg: number; deviation_pct: number; vol_ratio: number; side: string; reason: string }
  }>
  gaps: string[]
}


// ───────── 成交回单（/api/v2/fills）─────────
export interface FillRow {
  date: string
  code: string
  name: string
  side: 'buy' | 'sell'
  price: number
  shares: number
  amount: number
  time: string
}

export interface FillIssue {
  code: string
  text: string
}

export interface DeviationRow extends FillRow {
  plan: string | null
  plan_zone: [number, number] | null
  issues: FillIssue[]
}

export interface DeviationSummary {
  n: number
  buy_n: number
  sell_n: number
  buy_amount: number
  sell_amount: number
  net_cash: number
  off_plan: number
  chase: number
  below_stop: number
  sell_no_position: number
  average_down: number
  not_executed: number
  clean: boolean
}

export interface FillsAnalysis {
  rows: DeviationRow[]
  summary: DeviationSummary
  not_executed: Array<{ code: string; name: string; zone: [number, number]; stop: number }>
}

export interface FillsResponse {
  ok: boolean
  parsed: {
    ok: boolean
    rows: FillRow[]
    errors: Array<{ line: number; reason: string }>
    columns: Record<string, number>
  }
  analysis: FillsAnalysis | null
  added?: number
  total?: number
}


// ───────── 轻量行情切片（/api/v2/market）─────────
export interface PulseState {
  seq: number
  phase: string
  collected_at: string
  alerts_seq: number
  last_run?: string
  duration_ms?: number
  interval_s: number
  trading: boolean
  /** D7-30：午间休市（11:30–13:00）——脉冲降频且暂停 LLM 调用 */
  lunch_break?: boolean
  llm_allowed?: boolean
  /** D11-01：降级/异常计数。同一 scope 反复失败 ≥3 次 → status="amber"，状态条亮黄灯 */
  faults?: FaultsSnapshot
  /** D11-10：两套调度的职责归属（scheduler / pulse / request / deferred） */
  triggers?: TriggerOwners
}

/** D11-01：被吞掉的失败也要可见——否则分不清「规则说不做」和「代码坏了」 */
export interface FaultsSnapshot {
  total: number
  by_scope: Record<string, number>
  recent: { scope: string; kind: string; message: string; at: string }[]
  last_at: string
  status: 'ok' | 'amber' | 'unknown'
  loud: { scope: string; count: number }[]
}

/** D11-10：谁负责触发什么。deferred 表示「暂未接线」，不得假装在跑 */
export interface TriggerOwners {
  owners: Record<string, string[]>
  overlaps: { a: string; b: string; why: string; resolution: string }[]
  note: string
}

export interface MarketSlice {
  meta: {
    source: string
    quality: 'ok' | 'degraded'
    collected_at: string
    generated_at: string
    trade_date: string
    next_trading_day: string
  }
  phase: PhaseBlock
  market: Market
  watchlist: Watchlist
  risk: RiskBlock
  pulse: PulseState
}


// ───────── 1 秒逐笔层（/api/v2/tick）─────────
export interface TickQuote {
  code: string
  name: string
  price: number
  pre_close: number
  chg: number
  amount_yi: number
  vol: number
  t: string
}

export interface TickPayload {
  t: string
  ts: string
  seq: number
  quality: 'ok' | 'degraded' | 'init'
  error: string
  trading: boolean
  indexes: TickQuote[]
  leaders: TickQuote[]
  holdings: TickQuote[]
  auction: {
    active: boolean
    leaders: Array<{
      code: string; name: string; price: number; matched: number
      unmatched: number; open_pct: number
    }>
  }
}

// ───────── 分阶段分析（/api/v2/analysis）─────────
export interface PhaseAnalysis {
  phase: string
  at: string
  agent: string
  role: string
  role_key: AgentRoleKey
  headline: string
  view: string
  confidence: number
  evidence: string[]
  falsify: string
  source: 'llm' | 'template'
  model: string
  latency_ms?: number
  prompt_id?: string
  prompt_version?: string
}

export interface AnalysisState {
  seq: number
  latest: PhaseAnalysis | null
  history: Record<string, PhaseAnalysis>
  profiles: Record<string, { agent: string; role: string; min_interval: number; focus: string }>
  enabled: boolean
}

// ───────── 个股单票分析（P_STOCK_01）─────────
// 与后端 kagent/contracts/stock_analysis.py 一一对应。

export type StockAction = 'buy' | 'watch' | 'avoid' | 'sell'
export type AnalysisTrigger = 'manual' | 'watch' | 'pulse_alert' | 'schedule'

/** 一条事实：LLM 只能引用这里出现过的数，可回溯到具体字段。 */
export interface FactRef {
  field: string
  value: string
  source: string
  collected_at: string
  quality: string
  derived: boolean
}

/** 交易计划：目标位/止损/盈亏比/仓位都是模型的**判断**，不是盘面数据。 */
export interface AnalysisPlan {
  entry: string
  target_price: number
  stop_loss: number
  rrr: number
  kelly_pct: number
  size_reason: string
}

/** 一条历史判定（来自 .hermes 会话存档，用于对照"上次怎么说") */
export interface HistoryRef {
  date: string
  text: string
}

/** 持仓上下文（P_STOCK_04）：没有持仓时后端返回 {held:false}。 */
export interface AnalysisHolding {
  held: boolean
  /** 建议档：none 未持仓 / hold 持有 / tighten 收紧 / exit 离场 / locked T+1 锁定 */
  stance: 'none' | 'hold' | 'tighten' | 'exit' | 'locked'
  stance_label?: string
  cost?: number
  shares?: number
  pnl_pct?: number
  pnl_amt?: number
  /** 规则止损位（与盘中告警同一口径） */
  stop?: number
  dist_stop_pct?: number
  ma20?: number
  above_ma20?: boolean
  trail_armed?: boolean
  bought_at?: string
  /** False = 当日建仓 T+1 锁定，今日不可卖 */
  sellable?: boolean | null
  t1_state?: string
  t1_label?: string
}

export interface StockAnalysis {
  id: string
  code: string
  name: string
  market: string
  as_of: string
  at: string
  trigger: AnalysisTrigger
  action: StockAction
  confidence: number
  /** 主观多头概率（与 action 自洽校验过） */
  p_bull: number
  /** 结论先行：一句判断 + 动作 */
  verdict: string
  /** 大级别结构（缠论走势/中枢/均线/突破） */
  structure: string
  /** 背驰分析 */
  divergence: string
  /** 买卖点定位 */
  buy_sell_point: string
  sentiment: string
  money: string
  /** 识别到的形态及其强弱 */
  pattern: string
  bull_factors: string[]
  bear_factors: string[]
  /** 多空权衡与最终取向（核心主观输出） */
  judgement: string
  plan: AnalysisPlan
  /** 明确不该做的事 */
  dont_do: string[]
  reason: string
  falsify: string[]
  /** 本次引用的历史判定，供 UI 做"前后对照" */
  history_used: HistoryRef[]
  /** 持仓上下文（成本/浮盈/规则止损/T+1）；空或 held=false 表示未持仓 */
  holding?: AnalysisHolding | null
  /** 调仓落地说明：把 action 翻译成「对你这个仓位意味着什么」 */
  position_view?: string[]
  facts: FactRef[]
  facts_text: string[]
  /** llm = 模型结论；rules = 规则兜底（UI 必须明示） */
  source: 'llm' | 'rules'
  fallback_used: boolean
  failed_checks: string[]
  /** 程序对模型计划的校正（如盈亏比按价位反算），不属于失败 */
  plan_notes: string[]
  model: string
  latency_ms: number
  prompt_id?: string
  prompt_version?: string
  /** 对应 AnalysisTrace.id，用于打开「轨迹」tab；空=无轨迹（老记录） */
  trace_id?: string
}

/** 存档摘要（列表用，不含 facts 正文） */
export interface AnalysisSummary {
  id: string
  code: string
  name: string
  as_of: string
  at: string
  trigger: string
  action: string
  confidence: number
  p_bull: number
  source: string
  model: string
  verdict: string
  pattern: string
  reason: string
  falsify: string[]
  target_price: number
  stop_loss: number
  rrr: number
  kelly_pct: number
  dont_do: string[]
  history_used: HistoryRef[]
}

export interface StockAnalysisLatest {
  ok: boolean
  state: 'none' | 'running' | 'done'
  job_id?: string
  analysis: StockAnalysis | null
}

export interface StockAnalysisJob {
  ok: boolean
  state: 'none' | 'running' | 'done'
  job_id?: string
  analysis?: StockAnalysis | null
  error?: string
  /** 后端建议的等待预算（秒）：已按「LLM 超时 × 重试次数 + 余量」算好 */
  wait_budget_s?: number
}

// ───────── 自选（持续观察）─────────
export interface WatchItem {
  code: string
  name: string
  added_at: string
  note: string
  last_analysis_id: string
  last_action: string
  last_confidence: number
  last_at: string
  next_due_ms: number
  // 后端 _decorate 补充
  has_analysis: boolean
  last_reason: string
  last_source: string
  last_falsify: string[]
  last_label: string
}

export interface WatchList {
  n: number
  limit: number
  items: WatchItem[]
  min_interval_s: number
  note: string
}
// ───────── 分析轨迹（提示词 / 模型原文 / 取数调用）─────────
export interface ToolCallRecord {
  name: string
  args: Record<string, unknown>
  ok: boolean
  latency_ms: number
  bytes: number
  note: string
}

export interface TraceAttempt {
  attempt: number
  stage: string
  ok: boolean
  detail: string
  chars?: number
}

export interface AnalysisTrace {
  id: string
  code: string
  at: string
  system_prompt: string
  user_prompt: string
  facts_text: string
  prompt_chars: number
  prompt_truncated: boolean
  raw_response: string
  response_chars: number
  response_truncated: boolean
  parsed_ok: boolean
  finish_reason: string
  prompt_tokens: number
  completion_tokens: number
  reasoning_chars: number
  tool_calls: ToolCallRecord[]
  attempts: TraceAttempt[]
  final_source: 'llm' | 'rules'
  failure_kind: string
  model: string
  latency_ms: number
}


// ───────────────────────── 区间扫描（融合方案 C4–C7）─────────────────────────
// 来源：/api/v2/iv/*（scanner 的区间判断，只读、不过滤、可回顾）

export type IvEvidenceLevel = 'O' | 'O1' | 'M1' | 'M2'
export type IvDirection = 'bullish' | 'bearish' | 'neutral' | 'faking'

/** 一条区间命中。``rule_id`` 为空表示「该标的在该区间没有触发任何规则」的向量快照行。 */
export interface IvHit {
  hday: string
  iv_idx: number
  iv_code: string
  sym: string
  rule_id: string
  rule_name: string
  direction: IvDirection
  strength: number
  evidence_level: IvEvidenceLevel
  /** 是否被 Kagent 决策链采用。**只作标记，不参与过滤**（G3） */
  entered_kagent: boolean
  basis: string
  z_pts: number | null
  pctl120: number | null
  close_pos: number | null
  upper_shadow: number | null
  lower_shadow: number | null
  body_ratio: number | null
  iv_ret: number | null
  suppressed_extreme: boolean
  pending_missing: boolean
  illiquid: boolean
  triggered_at: string
}

export interface IvDayResponse {
  hday: string
  available: boolean
  n_hits: number
  hits: IvHit[]
  /** 后端是否对结果做过筛选（一旦有筛选必须为 true，前端要显式提示） */
  filtered: boolean
  error?: string
}

export interface IvStockResponse {
  code: string
  available: boolean
  n_hits: number
  hits: IvHit[]
  error?: string
}

export interface IvCoverage {
  hdays_required: number
  hdays_available: number
  coverage_ratio: number
  recent_hdays: string[]
  missing_hdays: string[]
  status: 'ok' | 'backfilling' | 'insufficient'
}

export interface IvBackfillStatus {
  running: boolean
  started_at: string | null
  finished_at: string | null
  target_hdays: string[]
  done_hdays: string[]
  current: string | null
  done_symbols: number
  total_symbols: number
  failed_symbols: number
  last_error: string | null
}

export interface IvStatusResponse {
  coverage: IvCoverage | null
  backfill: IvBackfillStatus | null
  intraday_dir?: string
  error?: string
}

/** 某区间的一次扫描元信息：区分「没命中」与「没跑」 */
export interface IvIntervalMeta {
  hday: string
  iv_idx: number
  iv_code: string
  status: 'ok' | 'backend_missing' | 'error'
  /** ok = 正常；degraded = 快照不可用/横截面为空。**必须让用户看见** */
  quality?: 'ok' | 'degraded'
  note?: string
  error?: string
  n_hits?: number
  n_symbols?: number
  elapsed_ms?: number
  triggered_at?: string
}

export interface IvScanMetaResponse {
  hday: string
  available: boolean
  intervals?: Record<string, IvIntervalMeta>
  error?: string
}


// ───────────────────────── 分时分析（周期 / 历史 / 量价筹码竞价 / 规则标注） ─────────────────────────
export interface IvChartBar {
  t: string          // HH:MM
  o: number | null
  h: number | null
  l: number | null
  c: number | null
  v: number          // 成交量（手）
  avg: number | null // 累计均价
}

export interface IvChartAuction {
  t: string
  vol: number
  price: number | null
  ratio_of_day: number
  note: string
}

export interface IvChartChips {
  bins: Array<{ price: number; weight: number }>
  avg_cost: number
  profit_ratio: number
  range90: [number, number] | number[]
  peak: number
  last_close: number
  bars_used: number
  method: string
  derived: boolean
  as_of: string
}

export interface IvChartMark {
  iv_code: string
  iv_idx: number
  x0: number
  x1: number
  rule_id: string
  rule_name: string
  direction: IvDirection
  evidence_level: IvEvidenceLevel
  strength: number
  basis: string
  z_pts: number | null
  close_pos: number | null
  /** 规则自带的确认条件（人用来跟踪后续） */
  confirm?: string[]
  /** 规则自带的否证条件（被打脸时立即作废） */
  falsify?: string[]
}

/** 多日推演：连续多日的规则变化 + 位置 → 资金意图与博弈点。 */
export interface IvInferSequenceDay {
  hday: string
  groups: Record<string, number>
  directions: Record<string, number>
  rules: Record<string, number>
  max_z: number | null
  avg_z: number | null
  close: number | null
  high: number | null
  low: number | null
  close_pos: number | null
  n_hits: number
}

export interface IvInferTransition {
  status: 'ok' | 'insufficient'
  label: string
  direction: 'bullish' | 'bearish' | 'neutral'
  from_intent?: string
  to_intent?: string
  churn?: number | null
  note: string
  window?: string[]
  source?: string
}

export interface IvInferIntent {
  label: string
  direction: 'bullish' | 'bearish' | 'neutral' | 'unclear'
  summary: string
  dominant_group?: string
  group_intent?: string
  evidence: string[]
  falsify: string[]
  source: string
}

export interface IvInferBattle {
  available: boolean
  note?: string
  pivot?: number | null
  support?: number | null
  resistance?: number | null
  invalidate_long?: number | null
  invalidate_short?: number | null
  window_days?: string[]
  basis?: string
  intraday_close_pos?: number | null
  source?: string
}

export interface IvInferResponse {
  code: string
  status: 'ok' | 'no_data' | 'error'
  window?: string[]
  n_days?: number
  sequence: IvInferSequenceDay[]
  transition: IvInferTransition | null
  position: { position: string; trend: string; phase: string; pos120: number | null; label: string }
  battle: IvInferBattle
  intent: IvInferIntent | null
  falsify: string[]
  disclaimer?: string
  error?: string
}

export interface IvChartResponse {
  code: string
  day: string
  period: number
  is_today: boolean
  bars: IvChartBar[]
  auction: IvChartAuction | null
  chips: IvChartChips | null
  /** 集合竞价逐笔（仅当日） */
  auction_ticks?: Array<{ t: string; price: number; matched: number; unmatched: number }>
  iv_marks: IvChartMark[]
  quality: 'ok' | 'degraded' | 'missing'
  source?: string
}

// ───────── 5 分钟量能结构（/api/v2/iv/vol-structure/{code}）─────────
export type VolStructureTone = 'positive' | 'negative' | 'neutral' | 'unknown'
export type VolStructureDir = 'up' | 'down' | 'flat'

export interface VolStructureBaselineMeta {
  available: boolean
  lookback_days: number
  min_valid: number
  n_days: number
  from: string | null
  to: string | null
  source: string
}

export interface VolStructurePosition {
  available: boolean
  label: 'low' | 'mid' | 'high' | 'unknown' | string
  pos120: number | null
  pos250: number | null
  trend?: string | null
  phase?: string | null
  as_of?: string | null
  n_days?: number
  prev_close?: number | null
}

export interface VolStructureSideStats {
  bars: number
  minutes: number
  vol: number | null
  vol_per_min: number | null
  z: number | null
  rel: number | null
  avg_ret_pct?: number | null
  /** v1 pilot：该方向 leg 的累计 |涨跌%|×100 ÷ 该方向量能倍数 */
  efficiency?: number | null
}

export interface VolStructureSummary {
  up: VolStructureSideStats
  down: VolStructureSideStats
  flat: VolStructureSideStats
  up_down_volume_ratio: number | null
  up_volume_share: number | null
  /** v1 pilot：绝对放量 / 仅相对占优（两边 z<0）/ mixed / unknown */
  volume_regime?: string
  /** v1 pilot：low_downtrend_late 等趋势语境 */
  trend_context?: string
  up_efficiency?: number | null
  down_efficiency?: number | null
  close: number | null
  high: number | null
  low: number | null
  vwap: number | null
  close_pos: number | null
  close_vs_vwap_pct: number | null
  drawdown_from_high_pct: number | null
  window_ret_pct: number | null
  chg_pct: number | null
  bars: number
  minutes: number
}

export interface VolStructureLeg {
  seq: number
  dir: VolStructureDir
  start: string
  end: string
  bars: number
  minutes: number
  ret_pct: number | null
  vol: number | null
  vol_per_min: number | null
  z: number | null
  rel: number | null
  efficiency: number | null
}

export interface VolStructureBar {
  t: string
  c: number | null
  ret_pct: number | null
  dir: VolStructureDir
  vol: number | null
  z: number | null
  rel: number | null
}

export interface VolStructureHypothesis {
  key: string
  label: string
  tone: VolStructureTone
  evidence: string[]
  falsify: string[]
  note: string
}

export interface VolStructureResponse {
  code: string
  day: string
  window: number
  available: boolean
  quality: 'ok' | 'degraded' | 'missing' | string
  quality_notes?: string[]
  reason?: string | null
  bars_used: number
  excluded: Array<{ t: string; why: string }>
  baseline: VolStructureBaselineMeta
  position: VolStructurePosition
  summary: VolStructureSummary | null
  legs: VolStructureLeg[]
  bars: VolStructureBar[]
  hypothesis: VolStructureHypothesis
  caveats: string[]
  disclaimer: string
  rule_version: string
  source?: string
}


/**
 * 契约自动生成的类型（`types.gen.ts`，由 `python -m scripts.gen_types` 生成、门禁校验）。
 *
 * 手写 UI 类型仍留在本文件；与契约同名但不同义的名字用 `Contract.*` 访问，
 * 避免静默覆盖（见 types.gen.ts 文件头）。页面正逐步迁移到 `Contract.*`，
 * 尚未全量切换——这一点在 README「已知限制」里如实写明。
 */
export type { Contract } from './types.gen'


// ───────── 指数分时（/api/v2/index-tick，D15-26 缩略图用）─────────
export interface IndexTickPoint { t: string; p: number; avg: number }
export interface IndexTickItem { code: string; name: string; points: IndexTickPoint[] }
export interface IndexTickResponse { ok: boolean; as_of: string; items: Record<string, IndexTickItem> }

// ───────── 阶段关注档案（/api/v2/watch-archive）─────────
// 每个时段的「关注标的」在时段结束后冻结；进出留原因，供回看/反思。

export interface WatchArchiveSnapshotItem {
  code: string
  name: string
  kind: string
  kinds: string[]
  label: string
  labels?: Record<string, string>
  why: string[]
  facts: Record<string, unknown>
  state?: string
  /** 是否属于「聚焦观察」（加速上涨 / 题材线引领，封死涨停为 false） */
  focus?: boolean
  focus_signals?: string[]
  focus_why?: string[]
  focus_score?: number
}

export interface WatchArchiveEpisode {
  entered_at: string
  entered_slot: string
  entered_label: string
  entered_why: string[]
  exited_at: string | null
  exited_slot: string | null
  exit_reason: string | null
  exit_reason_code: string | null
  exit_reason_basis?: string
  last_label?: string
  last_state?: string
}

export interface WatchArchiveItem {
  code: string
  name: string
  first_seen_at?: string
  first_slot?: string
  last_seen_at?: string
  last_slot?: string
  still_watched?: boolean
  episodes: WatchArchiveEpisode[]
  slots?: string[]
}

export interface WatchArchiveSlot {
  id: string
  label: string
  time: string
  state: 'live' | 'frozen' | 'unobserved'
  opened_at?: string
  first_observed_at?: string
  last_observed_at?: string
  frozen_at?: string | null
  frozen_reason?: string | null
  observations?: number
  items: WatchArchiveSnapshotItem[]
  summary?: { n: number; by_kind?: Record<string, number>; by_label?: Record<string, number> }
}

export interface WatchArchiveSummary {
  date?: string
  n_items: number
  n_episodes: number
  n_exited: number
  n_still_watched: number
  n_slots_observed: number
  n_slots_frozen: number
  exit_reason_counts: Record<string, number>
  by_entered_label: Record<string, number>
  note?: string
}

export interface WatchArchiveDay {
  date: string
  exists: boolean
  slots: Record<string, WatchArchiveSlot>
  slot_list: WatchArchiveSlot[]
  slot_status: Array<{ id: string; label: string; time: string; state: string; n: number }>
  items: Record<string, WatchArchiveItem>
  events: Array<Record<string, unknown>>
  summary: WatchArchiveSummary
  current_slot?: string | null
}

export interface WatchArchiveDates {
  dates: string[]
  latest: string | null
}

// ───────── 时段结论（action.slot_conclusion / /api/v2/slot-conclusion）─────────
// 当下结论：把 playbook / 门控 / 结构·情绪·量能 事实写成「现在做什么 / 不做什么」。
// 每个时段结束后冻结存档，回看时读当时那份结论（不再看此刻的实时结论）。

export interface SlotConclusionBasis {
  k: string
  v: string
  note?: string
}

export interface SlotConclusion {
  version?: number
  slot: string
  slot_label?: string
  time?: string
  date: string
  at: string
  /** 此刻可执行 / 下一交易日执行 */
  scope?: string
  trading?: boolean | null
  verdict: string
  /** attack | probe | confirm | hold | none | unknown */
  tone: string
  headline: string
  /** 现在做 */
  do: string[]
  /** 现在不做 */
  avoid: string[]
  basis: SlotConclusionBasis[]
  numbers?: Record<string, number | string | boolean | null>
  note?: string
}

export interface SlotConclusionSlot {
  id: string
  label: string
  time: string
  state: 'live' | 'frozen' | 'unobserved'
  opened_at?: string
  first_observed_at?: string
  last_observed_at?: string
  frozen_at?: string | null
  frozen_reason?: string | null
  observations?: number
  conclusion?: SlotConclusion | null
  revisions?: Array<{ at: string; verdict: string; tone: string; headline: string }>
}

export interface SlotConclusionSlotStatus {
  id: string
  label: string
  time: string
  state: string
  verdict?: string | null
  headline?: string | null
  frozen_at?: string | null
}

export interface SlotConclusionDay {
  date: string
  exists: boolean
  slots: Record<string, SlotConclusionSlot>
  slot_list: SlotConclusionSlot[]
  slot_status: SlotConclusionSlotStatus[]
  summary: {
    n_slots_observed: number
    n_slots_frozen: number
    n_slots_live: number
    by_slot: Record<string, string | null>
  }
}

// ───────── 聚焦观察（bootstrap.focus，来自 kagent.live.focus_watch）─────────

export interface FocusItem {
  code: string
  name: string
  chg: number
  close: number
  /** 命中信号：accel=加速上涨，lead=题材线引领 */
  signals: string[]
  signal_labels: string[]
  why: string[]
  score: number
  lines: Array<{ line_id: string; line_name: string; role: string; line_chg: number }>
  facts: Record<string, number | boolean>
}

export interface FocusPayload {
  as_of: string
  items: FocusItem[]
  summary: {
    n: number
    n_accel?: number
    n_lead?: number
    n_both?: number
    n_scanned?: number
    n_sealed_excluded?: number
  }
  note: string
}

// ───────── 跟风观察（/api/v2/follow-watch，C-0001 研究落成的只读观察板）─────────

/** 封死涨停：强封板 → 次日跟风候选。 */
export interface FollowSealItem {
  code: string
  name: string
  /** 实际连板数（首板=1） */
  streak: number
  /** 基准分档：首板 / 2板 / 3板 / 4板+ */
  bucket: string
  one_word: boolean
  /** 一字 / 未开板 / 开板回封 / null（分钟数据缺） */
  quality: string | null
  first_seal: string | null
  open_times: number | null
  chg_pct: number | null
  amount_yi: number | null
  vol_ratio: number | null
  chg_20d_pct: number | null
  /** 该分类在 C-0001 主样本里的次日高开率（%），不是个股预测 */
  ref_rate: number
  ref_label: string
  tags: string[]
}

/** 命中「出货不顺利」价量代理的股票（不是高开诱多信号）。 */
export interface FollowDistItem {
  code: string
  name: string
  patterns: string[]
  chg_pct: number | null
  high_chg_pct: number | null
  upper_shadow_pct: number | null
  vol_ratio: number | null
  chg_20d_pct: number | null
  amount_yi: number | null
  ref_rate: number
  ref_rate_hi: number
  ref_label: string
}

export interface FollowMarket {
  n: number
  limit_up: number
  fail_limit: number
  touched: number
  fail_rate: number | null
  max_streak: number
  up_ratio: number | null
  median_chg_pct: number | null
  amount_yi: number | null
  /** 当日全市场高开率（同日基准） */
  gap_up_rate: number | null
  /** 当日全市场高开股中「开→收<0」的占比（解释条件高开低走时用） */
  gap_pos_fade_rate: number | null
}

export interface FollowVerifyAgg {
  n: number
  matched: number
  gap_up_rate: number | null
  avg_gap_pct: number | null
  avg_o2c_pct: number | null
  avg_chg_pct: number | null
  promotion_rate: number | null
  promoted_n: number
  fade_rate: number | null
  fade_rate_cond: number | null
  ref_rate: number | null
}

export interface FollowVerifyLuItem {
  code: string
  name: string
  streak: number | null
  bucket: string | null
  quality: string | null
  one_word: boolean | null
  gap_pct: number | null
  o2c_pct: number | null
  chg_pct: number | null
  is_lu: boolean
}

export interface FollowVerify {
  prev_date: string
  lu: FollowVerifyAgg | null
  dist: FollowVerifyAgg | null
  lu_items: FollowVerifyLuItem[] | null
}

export interface FollowCalibration {
  study: string
  sample: string
  definition: string
  all: number
  seal: Record<string, number>
  seal_ex_one: Record<string, number>
  dist: Record<string, number>
  fade: Record<string, number>
}

export interface FollowWatchDay {
  date: string
  built_at: string
  source: string
  calibration_version: string
  market: FollowMarket
  seal: FollowSealItem[]
  dist: FollowDistItem[]
  dist_counts: Record<string, number>
  verify: FollowVerify | null
  dates: string[]
  latest: string
  calibration: FollowCalibration
  dist_patterns: string[]
  dist_defs: Record<string, string>
  seal_defs: Record<string, string>
  notes: string[]
  stale: boolean
  snapshot_date: string | null
}
