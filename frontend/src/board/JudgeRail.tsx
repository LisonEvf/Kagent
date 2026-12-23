/**
 * 整体判断（右栏 · 整天层面）——主区“为什么这样判断”的轻量索引。
 *
 * D16-03（docs/UI_DECISION_CLARITY_PLAN.md）：
 *   - 与主区同序：偏空 → 偏多 → 背景；已证伪最后；组内共享 useJudgeSort
 *   - 行 = 状态图标 + 标题 + 状态词 + 证据分 + 下一验证；不再有独立一套动作词
 *   - hover / :focus-visible → 证据摘要；点击 / Enter → EvidenceDrawer
 */

import { useRef } from 'react'
import type { Bootstrap, Judgement } from '../types'
import { useEvidenceLayer } from './EvidenceLayer'
import { JudgementEvidence } from './JudgementEvidence'
import { groupJudgementsByTendency, reliabilityOf, scoreText, soWhatOf, tendencyOf } from './judgeWords'
import { useJudgeSort } from './useJudgeSort'

function nextText(s?: string | null): string {
  if (!s) return '—'
  return s.length >= 16 && /^\d{4}-\d{2}-\d{2}/.test(s) ? s.slice(5, 16) : s
}

function RailRow({ j, onOpen }: { j: Judgement; onOpen: (j: Judgement) => void }) {
  const layer = useEvidenceLayer()
  const r = reliabilityOf(j.status)
  const t = tendencyOf(j.stance)
  const soWhat = soWhatOf(j)
  const falsified = j.status === 'FALSIFIED'
  const liRef = useRef<HTMLLIElement>(null)
  const active = layer.activeId === j.id
  const content = <JudgementEvidence j={j} />
  const label = `判断证据摘要：${j.title}`
  const popId = `ev-pop-${j.id}`
  const soPart = falsified ? '已证伪，不作为依据。' : `${t.label}。所以：${soWhat}。`

  return (
    <li
      ref={liRef}
      className={`jr-item ${r.tone}${active ? ' is-active' : ''}`}
      data-judgement-id={j.id}
      onMouseEnter={() => { if (liRef.current) layer.hoverEnter(j.id, liRef.current, content, label, 'side') }}
      onMouseLeave={() => layer.hoverLeave(j.id)}
    >
      <button
        type="button"
        className="jr-main"
        aria-haspopup="dialog"
        aria-label={`${r.label}。${soPart}${j.title}。证据分 ${scoreText(j)}，非概率。下一验证 ${nextText(j.next_check)}。点击查看证据链。`}
        aria-describedby={active ? popId : undefined}
        onClick={() => { layer.close(); onOpen(j) }}
        onFocus={(e) => {
          if (e.currentTarget.matches(':focus-visible') && liRef.current) {
            layer.focusEnter(j.id, liRef.current, content, label, 'side')
          }
        }}
        onBlur={() => layer.focusLeave(j.id)}
      >
        <span className="jr-line1">
          <span className={`jr-mark ${r.tone}`} aria-hidden="true">{r.icon}</span>
          <span className="jr-title">{j.title}</span>
        </span>
        <span className="jr-meta">
          <span className={`jr-status ${r.tone}`}>{r.label}</span>
          <span className="jr-score">证据 {scoreText(j)}</span>
          <span className="grow" />
          <span className="jr-next">下一验证 {nextText(j.next_check)}</span>
        </span>
      </button>
    </li>
  )
}

export function JudgeRail({
  data,
  onOpen,
}: {
  data: Bootstrap
  onOpen: (j: Judgement) => void
}) {
  const [sort] = useJudgeSort()
  const { groups, falsified } = groupJudgementsByTendency(data.judgements, sort)
  const confirmed = data.judgements.filter((j) => reliabilityOf(j.status).group === 'confirmed').length
  const pending = data.judgements.filter((j) => reliabilityOf(j.status).group === 'pending').length

  return (
    <div className="jr-index">
      <div className="jr-bar">
        <span className="jr-bar-hint">悬停看摘要 · 点击看证据链</span>
        <span className="grow" />
        <span className="jr-count">已采信 {confirmed} · 待验证 {pending}</span>
      </div>

      {groups.map((g) => (
        <section
          className={`jr-group ${g.key}`}
          key={g.key}
          data-tendency={g.key}
          aria-label={`${g.info.label} ${g.items.length} 条：${g.info.note}`}
        >
          <div className="jr-gh">
            <span className={`cfl-tend tend-${g.info.tone}`}>{g.info.label}</span>
            <span className="jr-gh-count">{g.items.length}</span>
            <span className="jr-gh-note">{g.info.note}</span>
          </div>
          <ul className="jr-list">
            {g.items.map((j) => <RailRow key={j.id} j={j} onOpen={onOpen} />)}
          </ul>
        </section>
      ))}

      {falsified.length > 0 && (
        <section className="jr-group falsified" data-group="falsified" aria-label={`已证伪 ${falsified.length} 条：已被验证点证伪，不作为依据`}>
          <div className="jr-gh">
            <span className="cf-status falsified"><i aria-hidden="true">×</i>已证伪</span>
            <span className="jr-gh-count">{falsified.length}</span>
            <span className="jr-gh-note">已被验证点证伪 · 不作为依据</span>
          </div>
          <ul className="jr-list">
            {falsified.map((j) => <RailRow key={j.id} j={j} onOpen={onOpen} />)}
          </ul>
        </section>
      )}

      {data.judgements.length === 0 && (
        <div style={{ padding: 12, fontSize: 12.5, color: 'var(--faint)' }}>暂无判断</div>
      )}
    </div>
  )
}
