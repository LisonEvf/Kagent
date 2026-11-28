/**
 * 后端契约 → 前端类型映射层（plan §E10 / audit N-28、FN-04）。
 *
 * 对齐后端 pydantic 契约（kagent/contracts/*，model_dump 后的 JSON）：
 * - UnifiedEnvelope → EvidenceBundle（§8.3 四 TAB）
 * - VerificationVerdict → 徽章 / 核验记录（§7.5 / §13.4，徽章白名单 B4）
 * - ReviewCard / ScenarioPlan → 结论卡（各态主舞台）
 * - 后端 phase 名 → 前端 PhaseState（§E11 相位映射）
 * - 后端 discussion 事件 → DiscussionMessage
 *
 * 硬约束（FN-04 结论）：映射后**不得出现 undefined**（否则 Stage/抽屉渲染崩）。
 * 所有字段防御性兜底；acceptance「用后端 golden fixture 断言映射后无 undefined」
 * 见 frontend/scripts/contract_map_check.mjs。
 */
import type {
  BadgeState,
  ConclusionCard,
  DiscussionMessage,
  EvidenceBundle,
  InputRow,
  LlmStep,
  PhaseState,
  RuleHit,
  VerificationRecord,
} from './types'

// ───────── 中文标签（后端枚举 → 前端展示）─────────
const VERDICT_CN: Record<string, string> = {
  confirmed: '已采信',
  falsified: '已证伪',
  pending: '待验证',
}

const STRUCTURE_CN: Record<string, string> = {
  trend_continuation: '趋势延续',
  grouping: '抱团延续',
  euphoria: '情绪高潮',
  reversal: '撤退',
  speculation: '妖股炒作',
  chaos: '混沌',
  range_bound: '震荡',
  weak: '弱',
}

const EMOJI_BADGE: Record<string, BadgeState> = {
  '✅': 'confirmed',
  '🔁': 'recompute',
  '⏳': 'pending',
  '❌': 'falsified',
  '✔️': 'accepted',
}

// ───────── 后端契约形状（对应 kagent/contracts/*）─────────
export interface BackendInputItem {
  field: string
  value: unknown
  source?: string
  collected_at?: string
  quality?: string
  derived?: boolean
}
export interface BackendReasoningStep {
  step: number
  input?: string
  input_field?: string
  rule: string
  conclusion?: string
}
export interface BackendRuleHit {
  rule_id: string
  result: boolean | string
  detail?: string
  evidence?: string[]
}
export interface BackendConclusion {
  judgement: 'confirmed' | 'falsified' | 'pending'
  confidence?: number
  new_structure_hint?: string
}
export interface BackendChartMark {
  time: string
  type: string
  stage?: string | null
  result?: string | null
  event_id?: string
}
export interface BackendUnifiedEnvelope {
  agent_id: string
  event_id: string
  timestamp?: string
  rule_version?: string
  input_refs?: (string | { input_id: string })[]
  inputs?: BackendInputItem[]
  reasoning_chain?: BackendReasoningStep[]
  llm_raw?: Record<string, unknown>
  rules_hit?: BackendRuleHit[]
  conclusion?: BackendConclusion
  verification_of?: string
  badge_update?: { target: string; from: string; to: string }
  ui_links?: { chart_marks?: BackendChartMark[]; evidence_ref?: string | null }
  verdict?: string | null
  structure_type?: string | null
  conflict?: boolean
  parsed_output?: Record<string, unknown>
}
export interface BackendVerificationVerdict {
  stage: string
  hypothesis_id: string
  written_by?: string | null
  superseded_by?: string | null
  structure_type?: string | null
  confirmed?: number
  falsified?: number
  pending?: number
  result: 'confirmed' | 'falsified' | 'pending'
  matched_points?: string[]
  failed_points?: string[]
  new_structure_hint?: string | null
  hint_text?: string
  suggested_action?: string
  evidence_refs?: string[]
  event_id?: string
  chart_marks?: BackendChartMark[]
  timestamp?: string
}
export interface BackendHypothesis {
  guess: string
  structure_type: string
  fallback_structure: string
  falsify_conditions: string[]
  input_id?: string
  structure_confidence?: number
}
export interface BackendReviewCard {
  date?: string
  market?: Record<string, unknown>
  main_sectors?: Array<Record<string, unknown>>
  structure_hypothesis?: BackendHypothesis | null
  holdings?: Array<Record<string, unknown>>
}
export interface BackendScenario {
  condition: string
  action: string
  falsify: string[]
}
export interface BackendScenarioPlan {
  scenarios: Record<string, BackendScenario>
  date?: string
  base_position_cap?: number
  watchlist?: Record<string, unknown>
}

// ───────── 1. UnifiedEnvelope → EvidenceBundle（§8.3 四 TAB）─────────
export function envelopeToBundle(env: BackendUnifiedEnvelope): EvidenceBundle {
  const inputs: InputRow[] = (env.inputs ?? []).map((i) => ({
    field: i.field ?? '',
    value: String(i.value ?? ''),
    collectedAt: i.collected_at ?? '',
    source: i.source ?? '',
    quality: (i.quality as InputRow['quality']) ?? 'ok',
    derived: !!i.derived,
  }))

  const llm: LlmStep[] = (env.reasoning_chain ?? []).map((s) => ({
    idx: s.step,
    text: s.conclusion ?? `${s.rule}：${s.input ?? s.input_field ?? ''}`,
    inputRefs: [s.input, s.input_field].filter((x): x is string => !!x),
    promptId: s.rule ?? '',
    summary: '',
  }))

  const rules: RuleHit[] = (env.rules_hit ?? []).map((r) => {
    const result = normalizeRuleResult(r.result)
    return {
      ruleId: r.rule_id ?? '',
      threshold: r.detail ?? '',
      result,
      flowNotTriggered: result === 'skip',
    }
  })

  return {
    eventId: env.event_id ?? '',
    agent: env.agent_id ?? '',
    conclusion: synthesizeConclusion(env),
    inputs,
    llm,
    rules,
    verification: buildVerificationRecords(env),
    rawJson: JSON.stringify(env),
  }
}

function synthesizeConclusion(env: BackendUnifiedEnvelope): string {
  const c = env.conclusion
  if (c) {
    const parts = [VERDICT_CN[c.judgement] ?? c.judgement]
    if (env.structure_type) parts.push(STRUCTURE_CN[env.structure_type] ?? env.structure_type)
    if (c.new_structure_hint) parts.push(`备选：${c.new_structure_hint}`)
    return parts.join(' · ')
  }
  if (env.verdict) return VERDICT_CN[env.verdict] ?? env.verdict
  return ''
}

function normalizeRuleResult(r: boolean | string): RuleHit['result'] {
  if (typeof r === 'boolean') return r ? 'pass' : 'fail'
  if (r === 'pass') return 'pass'
  if (r === 'fail') return 'fail'
  return 'skip'
}

function buildVerificationRecords(env: BackendUnifiedEnvelope): VerificationRecord[] {
  const records: VerificationRecord[] = []
  for (const m of env.ui_links?.chart_marks ?? []) {
    records.push({
      nodeId: `${env.agent_id}:${m.stage ?? ''}:${m.time}`,
      phase: m.stage ?? '',
      time: m.time,
      badgeBefore: 'pending',
      badgeAfter: badgeFromResult(m.result ?? ''),
      eventId: m.event_id ?? env.event_id ?? '',
      chartRef: { code: '', time: m.time },
    })
  }
  const bu = env.badge_update
  if (bu) {
    records.push({
      nodeId: `badge:${bu.target}`,
      phase: '',
      time: env.timestamp ?? '',
      badgeBefore: EMOJI_BADGE[bu.from] ?? 'pending',
      badgeAfter: EMOJI_BADGE[bu.to] ?? 'pending',
      eventId: env.event_id ?? '',
    })
  }
  return records
}

function badgeFromResult(result: string): BadgeState {
  if (result === 'confirmed') return 'confirmed'
  if (result === 'falsified') return 'falsified'
  return 'pending'
}

// ───────── 2. VerificationVerdict → 徽章 / 核验记录（§7.5 / B4 白名单）─────────
export interface VerdictBadge {
  badge: BadgeState
  records: VerificationRecord[]
}

export function verdictToBadge(v: BackendVerificationVerdict): VerdictBadge {
  // §7.3 / B4：徽章只能由验证 Agent 写入；superseded_by 且 confirmed → recompute（旧卡迁移）
  let badge: BadgeState
  if (v.superseded_by && v.result === 'confirmed') badge = 'recompute'
  else if (v.result === 'confirmed') badge = 'confirmed'
  else if (v.result === 'falsified') badge = 'falsified'
  else badge = 'pending'

  const records: VerificationRecord[] = (v.chart_marks ?? []).map((m) => ({
    nodeId: `${v.stage}:${m.time}`,
    phase: v.stage,
    time: m.time,
    badgeBefore: 'pending',
    badgeAfter: badge,
    eventId: m.event_id ?? v.event_id ?? '',
    chartRef: { code: '', time: m.time },
  }))
  if (records.length === 0) {
    records.push({
      nodeId: `${v.stage}:${v.hypothesis_id}`,
      phase: v.stage,
      time: v.timestamp ?? '',
      badgeBefore: 'pending',
      badgeAfter: badge,
      eventId: v.event_id ?? '',
    })
  }
  return { badge, records }
}

// ───────── 3. ReviewCard → 结论卡（盘后复盘态）─────────
export function reviewToCard(card: BackendReviewCard): ConclusionCard {
  const hyp = card.structure_hypothesis
  const structureType = hyp?.structure_type ?? ''
  return {
    id: `review:${card.date ?? hyp?.input_id ?? 'day'}`,
    agent: 'ReviewAgent',
    role: 'review',
    title: `结构假设卡 · ${STRUCTURE_CN[structureType] ?? structureType ?? '待判定'}`,
    conclusion: hyp?.guess ?? '结构判定',
    confidence: hyp?.structure_confidence ?? 0,
    badge: 'pending',
    evidenceSummary: summarizeMarket(card.market),
    source: 'opentdx',
    missingEvidence: false,
    falsifyConditions: hyp?.falsify_conditions ?? [],
    cardType: 'review',
    eventId: '',
    showEvidence: true,
    showJournal: true,
    showVerify: true,
    showAccept: true,
  }
}

function summarizeMarket(market?: Record<string, unknown>): string {
  if (!market) return '涨停 / 炸板率 / 涨跌家数 / 炸板率'
  const vals = Object.values(market).filter((v) => v !== null && v !== undefined)
  return vals.length ? vals.map(String).join(' · ') : '涨停 / 炸板率 / 涨跌家数'
}

// ───────── 3b. ScenarioPlan → 结论卡（三档预案态）─────────
export function planToCards(plan: BackendScenarioPlan): ConclusionCard[] {
  const scenarios = plan.scenarios as Record<string, BackendScenario> | null
  const gears: Array<[keyof BackendScenarioPlan['scenarios'], string]> = [
    ['above', '超预期（above）'],
    ['inline', '符合预期（inline）'],
    ['below', '低于预期（below）'],
  ]
  return gears.map(([key, label]) => {
    const s = scenarios?.[key]
    return {
      id: `plan:${key}`,
      agent: 'PlanAgent',
      role: 'plan',
      title: label,
      conclusion: s ? `如果 ${s.condition} → ${s.action}` : '',
      confidence: 0.6,
      badge: 'pending',
      evidenceSummary: '条件/动作/仓位三栏',
      source: 'plan',
      missingEvidence: false,
      falsifyConditions: s?.falsify ?? [],
      cardType: 'plan',
      eventId: '',
      showEvidence: false,
      showJournal: false,
      showVerify: true,
      showAccept: true,
    }
  })
}

// ───────── 4. 后端 phase 名 → 前端 PhaseState（§E11 相位映射）─────────
export const PHASE_MAP: Record<string, PhaseState> = {
  IDLE: 'IDLE',
  AFTER_HOURS: 'AFTER_HOURS_REVIEW',
  PLAN_READY: 'PLAN_READY',
  PREMARKET: 'PREMARKET',
  AUCTION: 'AUCTION',
  OPEN_VERIFY: 'OPEN_VERIFY',
  INTRADAY: 'INTRADAY_MONITOR',
  T_WINDOW: 'T_WINDOW',
  CLOSE: 'CLOSE_JOURNAL',
  RISK_HALT: 'RISK_HALT',
}

export function mapPhase(backendPhase: string): PhaseState {
  return PHASE_MAP[backendPhase] ?? (backendPhase as PhaseState)
}

// ───────── 5. 后端 discussion 事件 → DiscussionMessage ─────────
export function discussionToMessage(ev: Record<string, unknown>): DiscussionMessage {
  const agent = String(ev.agent_id ?? 'Agent')
  const kind = String(ev.kind ?? '')
  const conclusion = ev.conclusion
  const judgement = ev.scenario_judgement
  const summary = ev.summary
  const text = String(conclusion ?? judgement ?? summary ?? '')
  const atRefs = ((ev.at_refs ?? ev.refs ?? []) as unknown[]).map(String)
  const rawInput =
    typeof ev.raw_input === 'string'
      ? ev.raw_input
      : JSON.stringify(ev.parsed_output ?? ev.evidence ?? {})
  return {
    id: String(ev.event_id ?? `${agent}:${kind}:${Date.now()}-${Math.random().toString(36).slice(2, 8)}`),
    eventId: String(ev.event_id ?? ''),
    agent,
    role: kind || 'flow',
    phase: String(ev.phase ?? kind ?? ''),
    time: String(ev.time ?? ''),
    text,
    atRefs,
    inputRef: String(ev.input_ref ?? ''),
    ruleVersion: String(ev.rule_version ?? ''),
    rawInput,
    unverifiable: ev.unverifiable === true,
  }
}
