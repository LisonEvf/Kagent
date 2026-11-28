/**
 * UI 领域类型（对应 plan §7 契约 + §8 UI 规范）。
 * 与后端 pydantic 契约字段对齐，但按展示需要重组。
 */

// 采信徽章 5 态（§7.1 / §8.6）
export type BadgeState = 'confirmed' | 'recompute' | 'pending' | 'falsified' | 'warning'

export const BADGE_GLYPH: Record<BadgeState, string> = {
  confirmed: '✅',
  recompute: '🔁',
  pending: '⏳',
  falsified: '❌',
  warning: '⚠️',
}

export const BADGE_LABEL: Record<BadgeState, string> = {
  confirmed: '已采信',
  recompute: '需重算',
  pending: '待验证',
  falsified: '已证伪',
  warning: '待处理',
}

// 状态机阶段（§8.2 S0-S9）
export type PhaseState =
  | 'IDLE'
  | 'AFTER_HOURS_REVIEW'
  | 'PLAN_READY'
  | 'PREMARKET'
  | 'AUCTION'
  | 'OPEN_VERIFY'
  | 'INTRADAY_MONITOR'
  | 'T_WINDOW'
  | 'BLOCK'
  | 'RISK_HALT'
  | 'CLOSE_JOURNAL'

// 证据链四 TAB（§8.3）
export type EvidenceTab = 'input' | 'llm' | 'rules' | 'verification'

// 单条自动捕获输入（§8.3 TAB1）
export interface InputRow {
  field: string
  value: string
  collectedAt: string
  source: string
  quality: 'ok' | 'warn' | 'bad'
  derived: boolean
}

// 单条 LLM 推理步骤（§8.3 TAB2）
export interface LlmStep {
  idx: number
  text: string
  inputRefs: string[]
  promptId: string
  summary: string
}

// 单条规则命中（§8.3 TAB3）
export interface RuleHit {
  ruleId: string
  threshold: string
  result: 'pass' | 'fail' | 'skip'
  note?: string
  flowNotTriggered?: boolean
}

// 验证记录（§8.3 TAB4）
export interface VerificationRecord {
  nodeId: string
  phase: string
  time: string
  badgeBefore: BadgeState
  badgeAfter: BadgeState
  eventId: string
  chartRef?: { code: string; time: string }
}

// 证据抽屉当前对象
export interface EvidenceBundle {
  eventId: string
  agent: string
  conclusion: string
  inputs: InputRow[]
  llm: LlmStep[]
  rules: RuleHit[]
  verification: VerificationRecord[]
  rawJson: string
}

// 结论卡（§8.6 / §8.2 各态）
export interface ConclusionCard {
  id: string
  agent: string
  role: 'review' | 'plan' | 'flow' | 'risk' | 'human' | 'auction' | 'open30' | 'sentinel' | 'ttrade' | 'journal'
  title: string
  conclusion: string
  confidence: number
  badge: BadgeState | null
  evidenceSummary: string
  source: string
  missingEvidence: boolean
  falsifyConditions?: string[]
  // 关联 event_id（供 Stage 内查 EvidenceBundle 做四 TAB）
  eventId?: string
  // 徽章对应的核验时间（badge 展示 verifiedAt，来自后端 VerificationVerdict.timestamp）
  verifiedAt?: string
  // 四按钮
  showEvidence?: boolean
  showJournal?: boolean
  showVerify?: boolean
  showAccept?: boolean
  cardType?: 'review' | 'plan' | 'verification' | 't' | 'risk' | 'journal'
}

// 讨论流消息（§8.4）
export interface DiscussionMessage {
  id: string
  eventId: string
  agent: string
  role: string
  phase: string
  time: string
  text: string
  atRefs?: string[]      // @责任链引用
  inputRef?: string      // 关联 event_id
  ruleVersion?: string
  rawInput?: string      // 原始输入（可展开）
  unverifiable?: boolean // 不可核验
}

// 盘中结构化事件（§8.2 E5：折叠/角标/事件抽屉）
export interface IntradayEvent {
  id: string
  eventId: string
  agent: string
  // 信号类型（对齐后端 SignalEvent.kind）
  kind: 'intraday' | 'auction' | 'open30' | 'risk' | 'human' | 'plan' | 'custom'
  // 语义标签（如 STYLE_SHIFT / BULL_TRAP）
  label: string
  text: string
  confidence: number
  phase: string
  time: string
  handled: boolean   // 是否已处理（采纳/忽略）
  lastAction?: 'accept' | 'ignore'  // 最近一次人工处置（采纳/忽略）
  target?: string    // 关联标的/板块
  code?: string      // 关联代码
  needConfirm?: boolean
}

// 标的芯片（§8.6）
export interface StockChip {
  code: string
  name: string
  layer: 'L1' | 'L2' | 'L3'
  changePct?: number
  role?: 'leader' | 'pioneer' | 'military' | 'holding' | 'candidate'
  badge?: BadgeState
  alert?: boolean
}

// 时间轴节点
export interface TimelineNode {
  id: string
  time: string
  label: string
  phase: PhaseState
  active: boolean
  tone?: 'ok' | 'warn' | 'block'
}

// 风控状态（状态条 §8.7）
export type RiskTone = 'OK' | 'WARN' | 'BLOCK'

// 市场基调灯（状态条）
export type MarketTone = 'ATTACK' | 'DEFEND' | 'OBSERVE'

// 核验面板周期 TAB
export type ChartPeriod = 'intraday' | 'D5' | 'DAILY' | 'WEEKLY'
