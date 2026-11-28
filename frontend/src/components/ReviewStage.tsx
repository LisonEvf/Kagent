/** ReviewStage §8.1 S1：盘后复盘 · 四维证据内联 TAB（plan §E7）。
 * 渲染 review 卡 + 自动输入 / LLM 推理 / 规则命中 / 验证记录 四 TAB。 */
import { useState } from 'react'
import { AcceptanceBadge } from './AcceptanceBadge'
import type { ConclusionCard as CardType, EvidenceTab } from '../types'
import { EVIDENCE } from '../store/demoData'

const TABS: { id: EvidenceTab; label: string }[] = [
  { id: 'input', label: '自动输入' },
  { id: 'llm', label: 'LLM 推理' },
  { id: 'rules', label: '规则命中' },
  { id: 'verification', label: '验证记录' },
]

export function ReviewStage({ cards }: { cards: CardType[] }) {
  if (cards.length === 0) return <div className="stage-empty">盘后无复盘卡</div>
  return (
    <div className="stage stage-review">
      {cards.map((card) => <ReviewCard key={card.id} card={card} />)}
    </div>
  )
}

function ReviewCard({ card }: { card: CardType }) {
  const [tab, setTab] = useState<EvidenceTab>('input')
  const bundle = card.eventId ? EVIDENCE[card.eventId] : undefined
  return (
    <div className="card review-stage">
      <div className="card-head">
        <span className="card-title">{card.title}</span>
        <span style={{ flex: 1 }} />
        <AcceptanceBadge state={card.badge} />
      </div>
      <div className="card-conclusion">{card.conclusion}</div>
      <div className="card-conf">置信度 {(card.confidence * 100).toFixed(0)}% · 来源：{card.source}</div>
      {card.falsifyConditions && card.falsifyConditions.length > 0 && (
        <div className="card-falsify">
          <b>证伪条件：</b>
          {card.falsifyConditions.map((f, i) => <span key={i} style={{ display: 'block' }}>· {f}</span>)}
        </div>
      )}

      {bundle ? (
        <div className="stage-tabs">
          {TABS.map((t) => (
            <div key={t.id} className={`tab ${tab === t.id ? 'active' : ''}`} onClick={() => setTab(t.id)} role="tab" aria-selected={tab === t.id}>
              {t.label}
            </div>
          ))}
          <div className="stage-tab-body">
            {renderTab(tab, bundle)}
          </div>
        </div>
      ) : (
        <div className="card-evidence">{card.evidenceSummary}</div>
      )}
    </div>
  )
}

function renderTab(tab: EvidenceTab, bundle: NonNullable<typeof EVIDENCE[string]>) {
  if (tab === 'input') {
    return bundle.inputs.length > 0 ? (
      <table className="ev-table">
        <thead><tr><th>字段</th><th>值</th><th>采集</th><th>来源</th><th>quality</th></tr></thead>
        <tbody>
          {bundle.inputs.map((inp, i) => (
            <tr key={i} className={inp.derived ? 'derived-val' : inp.quality === 'warn' ? 'warn-val' : ''}>
              <td>{inp.field}{inp.derived ? ' (derived)' : ''}</td>
              <td>{inp.value}</td>
              <td>{inp.collectedAt}</td>
              <td style={{ fontSize: 11, color: '#5f6368' }}>{inp.source}</td>
              <td className={inp.quality === 'ok' ? 'q-ok' : inp.quality === 'warn' ? 'q-warn' : 'q-bad'}>{inp.quality}</td>
            </tr>
          ))}
        </tbody>
      </table>
    ) : <div style={{ color: '#9aa0a6' }}>无自动捕获输入</div>
  }
  if (tab === 'llm') {
    return bundle.llm.length > 0 ? (
      bundle.llm.map((s) => (
        <div key={s.idx} className="ev-llm-step">
          <div>①{s.idx} {s.text}</div>
          <div className="refs">引用：{s.inputRefs.join('、')}</div>
          <div style={{ fontSize: 11, color: '#9aa0a6' }}>prompt: {s.promptId}</div>
        </div>
      ))
    ) : <div style={{ color: '#9aa0a6' }}>无 LLM 推理（纯规则判定）</div>
  }
  if (tab === 'rules') {
    return bundle.rules.length > 0 ? (
      bundle.rules.map((r, i) => (
        <div key={i} className="ev-rule">
          <span className="rid">{r.ruleId}</span>
          <span>阈值：{r.threshold}</span>
          <span className={r.result === 'pass' ? 'res-pass' : r.result === 'fail' ? 'res-fail' : 'res-skip'}>{r.result}</span>
          {r.flowNotTriggered && <span style={{ color: '#546e7a', fontSize: 11 }}>（资金流不进入触发条件）</span>}
        </div>
      ))
    ) : <div style={{ color: '#9aa0a6' }}>无规则命中</div>
  }
  // verification
  return bundle.verification.length > 0 ? (
    bundle.verification.map((v) => (
      <div key={v.nodeId} className="ev-verify">
        <span>{v.time}</span>
        <span style={{ flex: 1 }}>{v.phase}</span>
        <span>{v.badgeBefore} → {v.badgeAfter}</span>
        {v.chartRef && <span className="chart-ref">📈 {v.chartRef.code} @ {v.chartRef.time}</span>}
      </div>
    ))
  ) : <div style={{ color: '#9aa0a6' }}>无验证记录</div>
}
