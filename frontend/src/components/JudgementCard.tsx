/**
 * 判断卡（视觉中心）：结论醒目 + 状态挂起 + 置信度演化 + WHEN/WHY/HOW 证据三联。
 * 所有数字来自后端 /api/v2/bootstrap（opentdx 真实数据），不含硬编码行情。
 */

import { useState } from 'react'
import type { DecisionAction, Judgement } from '../types'
import { useCollapse } from '../useCollapse'
import { Sparkline } from './Sparkline'
import { palette } from '../theme'

const STATUS_GLYPH: Record<string, string> = {
  SUSPENDED: '⏳',
  CONFIRMED: '✅',
  FALSIFIED: '❌',
  REVISED: '🔁',
  PENDING: '⌛',
}

const STANCE_LABEL: Record<string, string> = {
  ATTACK: '进攻',
  DEFEND: '防守',
  OBSERVE: '观察',
}

export function JudgementCard({
  j,
  decision,
  onEvidence,
  onDecide,
  collapsed = false,
  onToggleCollapse,
}: {
  j: Judgement
  decision?: DecisionAction
  onEvidence: (j: Judgement, tab: 'input' | 'llm' | 'rules' | 'verify') => void
  onDecide: (j: Judgement, action: DecisionAction) => void
  /** 折叠态：只显示状态行 + 标题 + 置信度，正文全部收起 */
  collapsed?: boolean
  onToggleCollapse?: (id: string) => void
}) {
  const [showBreak, setShowBreak] = useState(false)
  const hist = j.confidence_history.map((h) => h.v)
  const confTone = j.confidence >= 0.7 ? 'high' : j.confidence >= 0.5 ? 'mid' : 'low'
  const delta = j.confidence_delta
  const prevLabel = j.confidence_history.length >= 2
    ? j.confidence_history[j.confidence_history.length - 2]
    : null
  const decided = Boolean(decision)

  return (
    <article className={`jcard stance-${j.stance}${collapsed ? ' collapsed' : ''}`}>
      <div className={`jstatus ${j.status}`}>
        <span className="suspend-dot" />
        <span className="stxt">
          {STATUS_GLYPH[j.status] ?? '⏳'}{' '}
          {j.status_label.replace(/(\d{4})-/, '').replace(' 验证', '')}
        </span>
        <span className="suspend-tag">{j.status}</span>
        {j.narrative_source === 'llm' ? (
          <span className="llm-badge on"
            title={`LLM 叙述：${j.llm?.provider ?? ''} · ${j.llm?.model ?? ''}${j.llm?.latency_ms ? ` · ${j.llm.latency_ms}ms` : ''}`}>
            LLM
          </span>
        ) : (
          <span className="llm-badge" title={`规则模板${j.llm?.reason ? ` · ${j.llm.reason}` : ''}`}>
            模板
          </span>
        )}
        <span className="meta">
          <b>{j.agent}</b>·{j.agent_role} · {j.id.replace('J-2026', 'J-')}
        </span>
        {onToggleCollapse && (
          <button
            className="jcollapse"
            onClick={() => onToggleCollapse(j.id)}
            title={collapsed ? '展开这张判断卡' : '折叠这张判断卡'}
            aria-expanded={!collapsed}
            aria-label={collapsed ? '展开判断卡' : '折叠判断卡'}
          >
            {collapsed ? '▸' : '▾'}
          </button>
        )}
      </div>

      {collapsed ? (
        /* 折叠态：保留「标题 + 置信度 + 立场」这些决策必需的信息，
           把 WHY/HOW/WHEN/对立面/指标这些细节收起。 */
        <div className="jfolded">
          <h3>{j.title}</h3>
          <span className={`conf ${confTone} mono`}>{j.confidence.toFixed(2)}</span>
          {delta !== null && delta !== undefined && (
            <span className={`delta ${delta >= 0 ? 'up' : 'down'} mono`}>
              {delta >= 0 ? '▲' : '▼'}{Math.abs(delta).toFixed(2)}
            </span>
          )}
          <span className="folded-stance">{STANCE_LABEL[j.stance] ?? j.stance}</span>
        </div>
      ) : (
      <div className="jbody">
        <h3>{j.title}</h3>
        <p className="jclaim">{j.claim}</p>

        <div className="jmetrics">
          {j.metrics.map((m) => (
            <span className="metric" key={m.label}>
              <span>{m.label}</span>
              <b className={m.tone}>{m.value}</b>
            </span>
          ))}
          <span className="metric">
            <span>立场</span>
            <b>{STANCE_LABEL[j.stance] ?? j.stance}</b>
          </span>
        </div>

        {j.counterpart && (
          <div className="jcounter"
            title={`A5 反向卡：同一证据轴上的对立面。${j.counterpart.rule}`}>
            <span className="lb">对立面</span>
            <span className={`cp-stance cp-${j.counterpart.stance}`}>
              {STANCE_LABEL[j.counterpart.stance] ?? j.counterpart.stance}
            </span>
            <span className="cp-title">{j.counterpart.title}</span>
            <span className="cp-conf">置信 {j.counterpart.confidence.toFixed(2)}</span>
          </div>
        )}

        <div className="w3">
          <div>
            <div className="k"><i>⏱</i>WHEN 何时</div>
            <div className="v"><span className="at">{j.when.at}</span><br />{j.when.trigger}</div>
          </div>
          <div className="why">
            <div className="k"><i>◉</i>WHY 为何</div>
            <div className="v">{j.why.text}</div>
          </div>
          <div className="how">
            <div className="k"><i>✓</i>HOW 如何验证</div>
            <div className="v">{j.how.verify}</div>
          </div>
        </div>

        <div className="jfalsify">
          <span className="lb">证伪条件</span>
          {j.falsify.map((f) => <span className="fl" key={f}>{f}</span>)}
          <button className="jlink" onClick={() => setShowBreak((v) => !v)}>
            {showBreak ? '收起打分分解' : '打分分解 ▾'}
          </button>
        </div>

        {showBreak && (
          <div className="jbreak">
            {j.breakdown.map((b) => (
              <div className="row" key={b.label}>
                <div className="t">
                  <span>{b.label} · 权重 {Math.round(b.weight * 100)}%</span>
                  <span className="mono">{b.note}</span>
                </div>
                <div className="bar"><i style={{ width: `${Math.round(b.score * 100)}%` }} /></div>
              </div>
            ))}
          </div>
        )}

        <div className="jfoot">
          <div className="conf">
            <span className="lb">置信度</span>
            <span className={`v ${confTone}`}>{j.confidence.toFixed(2)}</span>
            {delta !== null && delta !== undefined && (
              <span className={`delta ${delta >= 0 ? 'pos' : 'neg'}`}>
                {delta >= 0 ? '▲' : '▼'}{Math.abs(delta).toFixed(2)}
              </span>
            )}
            {prevLabel && (
              <span className="prev">{prevLabel.t} {prevLabel.v.toFixed(2)}</span>
            )}
          </div>
          <Sparkline data={hist} width={92} height={26}
            color={j.confidence >= 0.7 ? palette.up : palette.pending}
            baseline={0.5} dots />

          <div className="jactions">
            <button className="jbtn ev" onClick={() => onEvidence(j, 'input')}>
              证据 {j.evidence.length}
            </button>
            <button className="jbtn" onClick={() => onEvidence(j, 'verify')}>
              验证 {j.confirm.length}
            </button>
            <button className={`jbtn accept ${decided ? 'done' : ''}`}
              onClick={() => onDecide(j, 'accept')}>
              {decision === 'accept' ? '已采纳' : '采纳'}
            </button>
            <button className={`jbtn ${decided ? 'done' : ''}`}
              onClick={() => onDecide(j, 'doubt')}>
              {decision === 'doubt' ? '已存疑' : '存疑'}
            </button>
          </div>
        </div>
      </div>
      )}
    </article>
  )
}

export function JudgementDeck({
  judgements,
  decisions,
  onEvidence,
  onDecide,
}: {
  judgements: Judgement[]
  decisions: Record<string, DecisionAction>
  onEvidence: (j: Judgement, tab: 'input' | 'llm' | 'rules' | 'verify') => void
  onDecide: (j: Judgement, action: DecisionAction) => void
}) {
  // 折叠状态按卡 id 记忆到 localStorage（刷新后保留习惯，但新卡默认展开）
  const { isCollapsed, toggle, setAll, anyCollapsed } = useCollapse('judgement')
  const ids = judgements.map((j) => j.id)
  const allFolded = ids.length > 0 && ids.every((id) => isCollapsed(id))

  return (
    <div className="deck">
      {ids.length > 0 && (
        <div className="deck-cf">
          <button
            className="sb-btn"
            onClick={() => setAll(ids, !allFolded)}
            title={allFolded ? '展开全部判断卡' : '收起全部判断卡，只看标题与置信度'}
          >
            {allFolded ? '▸ 展开全部' : '▾ 收起全部'}
          </button>
          {anyCollapsed(ids) && <span className="faint">已折叠部分判断卡</span>}
        </div>
      )}
      {judgements.map((j) => (
        <JudgementCard key={j.id} j={j} decision={decisions[j.id]}
          collapsed={isCollapsed(j.id)} onToggleCollapse={toggle}
          onEvidence={onEvidence} onDecide={onDecide} />
      ))}
    </div>
  )
}

export function deckStats(judgements: Judgement[]) {
  const suspended = judgements.filter((j) => j.status === 'SUSPENDED')
  const avg = suspended.reduce((s, j) => s + j.confidence, 0) / (suspended.length || 1)
  const rising = suspended.filter((j) => (j.confidence_delta ?? 0) > 0).length
  return {
    n: judgements.length,
    suspended: suspended.length,
    avg,
    rising,
    next: suspended.map((j) => j.next_check).sort()[0] ?? '—',
    top: suspended.slice().sort((a, b) => b.confidence - a.confidence)[0],
  }
}
