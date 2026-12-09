/**
 * 判断卡（视觉中心）：结论醒目 + 状态挂起 + 置信度演化 + WHEN/WHY/HOW 证据三联。
 * 所有数字来自后端 /api/v2/bootstrap（opentdx 真实数据），不含硬编码行情。
 */

import { useState } from 'react'
import type { DecisionAction, Judgement } from '../types'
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

/** 盘内验证点的结果文案。**未到时间/缺数据都不是证伪。** */
const RESULT_LABEL: Record<string, string> = {
  hit: '成立',
  miss: '证伪',
  pending: '缺数据',
  skipped: '未到',
}

export function JudgementCard({
  j,
  decision,
  onEvidence,
  onDecide,
}: {
  j: Judgement
  decision?: DecisionAction
  onEvidence: (j: Judgement, tab: 'input' | 'llm' | 'rules' | 'verify') => void
  onDecide: (j: Judgement, action: DecisionAction) => void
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
    <article className={`jcard stance-${j.stance}`}>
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
      </div>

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

        {/* 盘内验证点：让判断在**当前阶段**就能被检验，而不是都等次日 */}
        {(j.intraday_points?.length ?? 0) > 0 && (
          <div className="jintraday">
            <div className="ji-head">
              <span className="lb">盘内验证</span>
              <span className="faint">{j.intraday_phase_label}</span>
              {j.intraday_summary && (
                <span className={`ji-sum ${j.intraday_summary.miss > 0 ? 'bad' : 'ok'}`}>
                  {j.intraday_summary.note}
                </span>
              )}
            </div>
            {j.intraday_points!.map((p) => (
              <div className={`ji-row ${p.result ?? ''}`} key={p.at + p.label}
                title={`判据：${p.criterion}`}>
                <span className="ji-at mono">{p.at}</span>
                <span className={`ji-res ${p.result ?? ''}`}>
                  {RESULT_LABEL[p.result ?? ''] ?? '—'}
                </span>
                <span className="ji-label">{p.label}</span>
                <span className="ji-note faint">{p.note ?? p.criterion}</span>
              </div>
            ))}
          </div>
        )}

        {/* 基于复盘：这张判断的同类历史表现 */}
        {j.review_context && (j.review_context.settled_total > 0 || j.review_context.own_flips > 0) && (
          <div className="jreview">
            <span className="lb">复盘先验</span>
            <span className="faint">{j.review_context.prior_note}</span>
            {j.review_context.own_flips > 0 && (
              <span className="jr-flip" title={j.review_context.recent_flips.map((f) => `${f.cause}：${f.lesson}`).join('\n')}>
                同类曾证实后证伪 {j.review_context.own_flips} 次
                {j.review_context.own_flip_causes.length > 0 &&
                  `（${j.review_context.own_flip_causes.join('/')}）`}
              </span>
            )}
          </div>
        )}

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
  return (
    <div className="deck">
      {judgements.map((j) => (
        <JudgementCard key={j.id} j={j} decision={decisions[j.id]}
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
