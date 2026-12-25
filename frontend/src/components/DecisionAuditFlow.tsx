/**
 * 右栏决策审计流：规则/验证/结果/人工留痕；不是“团队讨论”。
 *
 * AI 反例单独走 advisory 区，永远不进入 decision 事件，也不改 action/risk。
 */

import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import type {
  ActionPayload, AnalysisState, Bootstrap, DecisionAuditEvent,
  DecisionChallengeState, PhaseAnalysis,
} from '../types'
import { palette } from '../theme'
import { pct } from '../format'

const FILTERS = [
  { id: 'all', label: '全部' },
  { id: 'decision', label: '决策' },
  { id: 'verification', label: '验证' },
  { id: 'result', label: '结果' },
  { id: 'human', label: '人工' },
] as const
type FilterId = (typeof FILTERS)[number]['id']

const AUTHORITY_LABEL: Record<string, string> = {
  decision: '规则决策',
  audit: '审计',
  human: '人工',
  advisory: 'AI 建议 · 无投票权',
}

const CHALLENGE_LABEL: Record<string, string> = {
  counterexample: '反例',
  missing_evidence: '缺证据',
  internal_conflict: '内部矛盾',
}

const PHASE_CN: Record<string, string> = {
  AUCTION: '竞价', OPEN_VERIFY: '开盘 30 分', INTRADAY_MONITOR: '盘中',
  T_WINDOW: '尾盘', CLOSE_JOURNAL: '收盘', IDLE: '盘后',
}

function timeText(at: string): string {
  if (!at) return '时间未记录'
  // 只裁出已有时间；不用当前时间倒推。
  const m = at.match(/T?(\d{2}):(\d{2})/)
  return m ? `${m[1]}:${m[2]}` : at.slice(0, 16)
}

function actorColor(actor: string): string {
  if (actor === 'RiskOfficer') return palette.agent.risk
  if (actor === 'DataSteward') return palette.agent.flow
  if (actor === 'OutcomeAuditor') return palette.agent.sentinel
  if (actor === 'Human') return palette.agent.human
  return palette.agent.plan
}

function actorGlyph(actor: string): string {
  if (actor === 'RiskOfficer') return '风'
  if (actor === 'DataSteward') return '数'
  if (actor === 'OutcomeAuditor') return '验'
  if (actor === 'Human') return '人'
  return '编'
}

function eventMatches(e: DecisionAuditEvent, f: FilterId): boolean {
  if (f === 'all') return true
  if (f === 'decision') return e.authority === 'decision'
  if (f === 'human') return e.authority === 'human'
  if (f === 'verification') {
    return e.event_type === 'verification' || e.event_type === 'forecast_freeze'
  }
  if (f === 'result') {
    return e.event_type === 'forecast_result' || e.event_type === 'review'
      || e.event_type === 'flip'
  }
  return true
}

function AuditEvent({
  e, onEvidence,
}: {
  e: DecisionAuditEvent
  onEvidence: (cardId: string | null) => void
}) {
  const color = actorColor(e.actor)
  return (
    <div className={`msg ${e.tone === 'ok' ? 'normal' : e.tone}`}>
      <div className="avatar" style={{
        color, borderColor: `${color}44`, background: `${color}14`,
      }}>
        {actorGlyph(e.actor)}
      </div>
      <div className="msg-body">
        <div className="msg-head">
          <span className="who" style={{ color }}>{e.actor}</span>
          <span className="role">{e.title}</span>
          <span className="tm">{timeText(e.at)}</span>
          <span className="tag">{AUTHORITY_LABEL[e.authority] ?? e.authority}</span>
        </div>
        <p className="msg-text">{e.text}</p>
        {e.evidence_refs.length > 0 && (
          <div className="msg-refs">
            {e.evidence_refs.slice(0, 3).map((r, i) => (
              <button type="button" className="ref" key={`${r.field}-${i}`}
                title={r.field} onClick={() => onEvidence(e.card_id)}>
                {r.label} <b>{r.value}</b>
              </button>
            ))}
          </div>
        )}
        <div className="msg-foot">
          <span>{e.event_id}</span>
          {e.target_ref && <span>{e.target_ref}</span>}
          {e.snapshot_id && <span>{e.snapshot_id}</span>}
        </div>
      </div>
    </div>
  )
}

function ChallengeCard({
  c, targetTitle,
}: {
  c: NonNullable<DecisionChallengeState['items']>[number]
  targetTitle: string
}) {
  const tone = c.severity === 'high' ? 'block' : c.severity === 'medium' ? 'warn' : 'normal'
  return (
    <div className={`msg ${tone}`}>
      <div className="avatar" style={{
        color: palette.agent.review, borderColor: `${palette.agent.review}44`,
        background: `${palette.agent.review}14`,
      }}>?</div>
      <div className="msg-body">
        <div className="msg-head">
          <span className="who" style={{ color: palette.agent.review }}>AI 反例审查</span>
          <span className="role">{CHALLENGE_LABEL[c.challenge_type] ?? c.challenge_type}</span>
          <span className="tag">advisory · 无投票权</span>
        </div>
        <p className="msg-text">{c.claim}</p>
        <div className="msg-foot" style={{ display: 'block' }}>
          <div>对象：{targetTitle || c.target_ref}</div>
          {c.evidence_refs.length > 0 && <div>引用：{c.evidence_refs.join(' / ')}</div>}
          <div>待验证：{c.test_condition}</div>
        </div>
      </div>
    </div>
  )
}

function PhaseCard({ a, onRun }: { a: PhaseAnalysis; onRun: () => void }) {
  const tone = a.confidence >= 0.7 ? 'high' : a.confidence >= 0.55 ? 'mid' : 'low'
  return (
    <div className="pa-card">
      <div className="pa-head">
        <span className="pa-phase">{PHASE_CN[a.phase] ?? a.phase}</span>
        <span className="pa-agent">{a.agent}</span>
        <span className="pa-time">{a.at}</span>
        <span className={`pa-src ${a.source}`}>{a.source === 'llm' ? 'LLM' : '模板'}</span>
        <button className="pa-run" onClick={onRun} title="立即生成一次（忽略限频）">↻</button>
      </div>
      <div className="pa-headline">{a.headline}</div>
      <div className="pa-view">{a.view}</div>
      <div className="pa-foot">
        <span className={`pa-conf ${tone}`}>证据分 {a.confidence.toFixed(2)}</span>
        {a.evidence.slice(0, 2).map((e) => <span className="pa-ev" key={e}>{e}</span>)}
      </div>
      {a.falsify && <div className="pa-falsify">证伪：{a.falsify}</div>}
    </div>
  )
}

export function DecisionAuditFlow({
  data,
  analysis,
  action,
  onRunAnalysis,
  onEvidence,
  hideHead = false,
}: {
  data: Bootstrap
  analysis: AnalysisState | null
  action?: ActionPayload | null
  onRunAnalysis: () => void
  onEvidence: (cardId: string | null) => void
  hideHead?: boolean
}) {
  const [filter, setFilter] = useState<FilterId>('all')
  const [challenges, setChallenges] = useState<DecisionChallengeState>(
    data.decision_audit.challenges,
  )
  const [chBusy, setChBusy] = useState(false)
  const [chErr, setChErr] = useState('')
  useEffect(() => {
    setChallenges(data.decision_audit.challenges)
  }, [data.decision_audit])

  const audit = data.decision_audit
  const allEvents = useMemo(() => {
    const base = audit.events
    const extra = action?.decision_audit_events ?? []
    const seen = new Set(base.map((e) => e.event_id))
    return [...base, ...extra.filter((e) => !seen.has(e.event_id))]
  }, [audit.events, action])
  const events = useMemo(
    () => allEvents.filter((e) => eventMatches(e, filter)),
    [allEvents, filter],
  )
  const targetTitle = useMemo(() => {
    const m = new Map<string, string>()
    for (const e of allEvents) {
      if (e.target_ref && e.title) m.set(e.target_ref, e.title)
    }
    return m
  }, [allEvents])

  const askChallenge = async () => {
    setChBusy(true); setChErr('')
    try {
      const res = await api.decisionChallenge()
      setChallenges(res.latest)
      if (!res.ok) setChErr(res.run?.reason || '模型未给出可验证的反例')
    } catch (err) {
      setChErr(err instanceof Error ? err.message : String(err))
    } finally {
      setChBusy(false)
    }
  }

  return (
    <aside className="rightrail">
      {!hideHead && (
        <div className="feed-head">
          <h3>决策审计</h3>
          <span className="live"><i />真实事件 · {audit.events.length} 条</span>
        </div>
      )}
      <div className="feed-simnote" role="note">
        只记录规则结论、验证、冻结预测和人工留痕。时间来自真实事件；无时间不补造。
      </div>

      <div className="feed-filters">
        {FILTERS.map((f) => (
          <button key={f.id} type="button" className={`fchip ${filter === f.id ? 'on' : ''}`}
            onClick={() => setFilter(f.id)}>{f.label}</button>
        ))}
      </div>

      <div className="feed-scroll">
        {events.length === 0 ? (
          <div className="wp-empty">当前筛选下没有真实事件</div>
        ) : events.map((e) => (
          <AuditEvent key={e.event_id} e={e} onEvidence={onEvidence} />
        ))}
      </div>

      <div className="riskdesk" style={{ marginTop: 12 }}>
        <div className="rh">
          <span className="lamp WARN" />
          <b>AI 反例（可选）</b>
          <span className="faint">· advisory · 无投票权</span>
        </div>
        <div className="note" style={{ marginBottom: 8 }}>
          只由用户手动请求；不改 action / risk / 仓位，也不进入学习样本。
        </div>
        <button type="button" className="icobtn wide" disabled={chBusy}
          onClick={() => void askChallenge()}>
          {chBusy ? '生成中…' : '生成 AI 反例'}
        </button>
        {chErr && <div className="note" role="alert">未能生成：{chErr}</div>}
        {(challenges.items || []).map((c) => (
          <ChallengeCard key={c.id} c={c}
            targetTitle={targetTitle.get(c.target_ref) ?? c.target_ref} />
        ))}
        {!challenges.available && !chErr && (
          <div className="note">{challenges.note || '尚未生成'}</div>
        )}
        {analysis?.latest && (
          <div style={{ marginTop: 12 }}>
            <div className="note">阶段叙述（LLM，非规则，仅供阅读）</div>
            <PhaseCard a={analysis.latest} onRun={onRunAnalysis} />
          </div>
        )}
      </div>
    </aside>
  )
}

export function DecisionAuditSummary({ data }: { data: Bootstrap }) {
  const b = data.market.breadth
  const audit = data.decision_audit
  return (
    <div className="rule-strip">
      <span className="tag">审计</span>
      <b>真实事件 {audit.events.length}</b>
      <span className="why">
        决策 {audit.counts.decision ?? 0} · 审计 {audit.counts.audit ?? 0}
        {' '}· 人工 {audit.counts.human ?? 0}
      </span>
      <span className="why" style={{ marginLeft: 'auto' }}>
        结构 {data.market.structure.type} · 涨停 {b.limit_up} · 涨占 {pct(b.up_ratio)}
      </span>
    </div>
  )
}
