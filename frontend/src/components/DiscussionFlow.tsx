/**
 * LEGACY 情景模板组件（已不被 BoardApp 使用）。
 *
 * 主右栏请使用 DecisionAuditFlow：真实事件审计 + 独立 advisory 反例。
 */

import { useMemo, useState } from 'react'
import type { AnalysisState, Bootstrap, DiscussionMessage, PhaseAnalysis } from '../types'
import { palette } from '../theme'
import { pct } from '../format'

const AGENT_GLYPH: Record<string, string> = {
  review: '复',
  plan: '预',
  flow: '资',
  risk: '风',
  auction: '竞',
  open30: '开',
  sentinel: '监',
  journal: '日',
  ttrade: 'T',
  human: '你',
}

const FILTERS = [
  { id: 'all', label: '全部' },
  { id: 'split', label: '仅分歧' },
  { id: 'risk', label: '仅风控' },
  { id: 'evidence', label: '带证据' },
] as const

type FilterId = (typeof FILTERS)[number]['id']

function renderText(text: string) {
  const parts = text.split(/(@[^\s，。；,.;:：]+)/g)
  return parts.map((p, i) =>
    p.startsWith('@')
      ? <span className="at" key={i}>{p}</span>
      : <span key={i}>{p}</span>,
  )
}

const PHASE_CN: Record<string, string> = {
  AUCTION: '竞价', OPEN_VERIFY: '开盘 30 分', INTRADAY_MONITOR: '盘中',
  T_WINDOW: '尾盘', CLOSE_JOURNAL: '收盘', IDLE: '盘后',
}

export function DiscussionFlow({
  data,
  analysis,
  onRunAnalysis,
  onEvidence,
  hideHead = false,
}: {
  data: Bootstrap
  analysis: AnalysisState | null
  onRunAnalysis: () => void
  onEvidence: (cardId: string | null) => void
  /**
   * 藏在看板右栏里时传 true：外层 `bcol-head` 已经给了标题，
   * 这里再画一个 `.feed-head` 就是同一屏两个「团队讨论」（旧版被审计抓到的重复标题）。
   */
  hideHead?: boolean
}) {
  const [filter, setFilter] = useState<FilterId>('all')
  const { discussion, risk } = data

  const list = useMemo(() => {
    if (filter === 'split') return discussion.filter((m) => m.tone === 'warn' || m.tone === 'block' || m.at.length > 0)
    if (filter === 'risk') return discussion.filter((m) => m.agent === 'RiskAgent')
    if (filter === 'evidence') return discussion.filter((m) => m.refs.length > 0)
    return discussion
  }, [discussion, filter])

  const warnings = discussion.filter((m) => m.tone === 'warn' || m.tone === 'block').length

  return (
    <aside className="rightrail">
      {!hideHead && (
        <div className="feed-head">
          <h3>规则情景推演</h3>
          <span className="live"><i />模拟 · {discussion.length} 条</span>
        </div>
      )}

      {discussion.some((m) => m.simulated) && (
        <div className="feed-simnote" role="note">
          规则情景推演：由当前快照模板生成，不是历史发言，也不是实时 LLM 讨论。
        </div>
      )}

      <div className="feed-filters">
        {FILTERS.map((f) => (
          <button key={f.id} className={`fchip ${filter === f.id ? 'on' : ''}`}
            onClick={() => setFilter(f.id)}>
            {f.label}
            {f.id === 'split' && <span className="mono" style={{ marginLeft: 4 }}>{warnings}</span>}
          </button>
        ))}
      </div>

      <div className="feed-scroll">
        {analysis?.latest && <PhaseCard a={analysis.latest} onRun={onRunAnalysis} />}
        {list.map((m) => <Message key={m.id} m={m} onEvidence={onEvidence} />)}
        {list.length === 0 && (
          <div className="wp-empty">当前过滤下没有消息</div>
        )}
      </div>

      <div className="riskdesk">
        <div className="rh">
          <span className={`lamp ${risk.tone}`} />
          <b>风控裁决</b>
          <span className="faint">· {risk.tone}</span>
          <span style={{ marginLeft: 'auto' }} className="mono faint">{risk.notes[0] ?? ''}</span>
        </div>
        <ul>
          {risk.notes.slice(1).map((n) => <li key={n}>{n}</li>)}
        </ul>
        <div className="cap">
          仓位 <b className="mono">{Math.round(risk.position_pct * 100)}%</b>
          <div className="bar"><i style={{ width: `${risk.position_pct * 100}%` }} /></div>
          <span className="faint mono">上限 {Math.round(risk.position_cap * 100)}%</span>
        </div>
        <div className="note">
          BLOCK 不可被 Agent 覆盖；人工复核可覆盖但需留理由（plan §6.3）
        </div>
      </div>

      <div className="feed-foot">
        <span>无聊天输入 · 判断只通过卡片按钮确认</span>
        <span style={{ marginLeft: 'auto' }} className="mono">{data.verification.rule_version}</span>
      </div>
    </aside>
  )
}

function Message({ m, onEvidence }: { m: DiscussionMessage; onEvidence: (id: string | null) => void }) {
  const color = palette.agent[m.role_key] ?? palette.dim
  return (
    <div className={`msg ${m.tone}`}>
      <div className="avatar" style={{ color, borderColor: `${color}44`, background: `${color}14` }}>
        {AGENT_GLYPH[m.role_key] ?? 'A'}
      </div>
      <div className="msg-body">
        <div className="msg-head">
          <span className="who" style={{ color }}>{m.agent}</span>
          <span className="role">{m.agent_role}</span>
          <span className="tm">{m.time}</span>
          {m.tag && <span className="tag">{m.tag}</span>}
        </div>
        <p className="msg-text">{renderText(m.text)}</p>
        {m.refs.length > 0 && (
          <div className="msg-refs">
            {m.refs.map((r) => (
              <button type="button" className="ref" key={r.field + r.label} title={r.field}
                onClick={() => onEvidence(m.card_id)}>
                {r.label} <b>{r.value}</b>
              </button>
            ))}
          </div>
        )}
        <div className="msg-foot">
          <span>{m.event_id}</span>
          <span>{m.rule_version}</span>
          {m.card_id && <span>{m.card_id}</span>}
        </div>
      </div>
    </div>
  )
}

export function DiscussionSummary({ data }: { data: Bootstrap }) {
  const b = data.market.breadth
  const j1 = data.judgements[0]
  return (
    <div className="rule-strip">
      <span className="tag">今日共识</span>
      <b>结构参考 {data.market.structure.type}</b>
      <span className="why">
        涨停 {b.limit_up} · 上涨占比 {(b.up_ratio * 100).toFixed(0)}% · 中位 {pct(b.median)}
      </span>
      <span className="why" style={{ marginLeft: 'auto' }}>
        最高证据分判断：{j1?.title} {j1 ? j1.confidence.toFixed(2) : '—'}
      </span>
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
