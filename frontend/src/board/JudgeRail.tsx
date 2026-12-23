/**
 * 整体判断（右栏 · 整天层面）——主区「今日复盘结论」的轻量索引。
 *
 * 信息层级（见 docs/UI_CONCLUSION_FIRST_PLAN.md）：
 *   - 不做第二份完整卡：没有 claim、why、metrics，也没有第二遍「已采信」
 *   - 与主区同序：已采信 → 待验证 → 已证伪；组内证据分降序（共享 useJudgeSort）
 *   - hover / :focus-visible → 证据摘要；点击 / Enter → EvidenceDrawer
 *   - 滚动证据时它是始终可见的 5 条索引
 */

import { useRef } from 'react'
import type { Bootstrap, Judgement } from '../types'
import { useEvidenceLayer } from './EvidenceLayer'
import { JudgementEvidence } from './JudgementEvidence'
import { actionWord, groupJudgements, reliabilityOf, scoreText } from './judgeWords'
import { useJudgeSort } from './useJudgeSort'

function nextText(s?: string | null): string {
  if (!s) return '—'
  return s.length >= 16 && /^\d{4}-\d{2}-\d{2}/.test(s) ? s.slice(5, 16) : s
}

function RailRow({ j, onOpen }: { j: Judgement; onOpen: (j: Judgement) => void }) {
  const layer = useEvidenceLayer()
  const r = reliabilityOf(j.status)
  const w = actionWord(j)
  const liRef = useRef<HTMLLIElement>(null)
  const active = layer.activeId === j.id
  const content = <JudgementEvidence j={j} />
  const label = `判断证据摘要：${j.title}`
  const popId = `ev-pop-${j.id}`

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
        aria-label={`${r.label}。${w.text}。${j.title}。证据分 ${scoreText(j)}，非概率。下一验证 ${nextText(j.next_check)}。点击查看证据链。`}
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
          {j.status !== 'FALSIFIED' && <span className={`jr-act ${w.tone}`}>{w.text}</span>}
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
  const groups = groupJudgements(data.judgements, sort)
  const pending = data.judgements.filter((j) => reliabilityOf(j.status).group === 'pending').length

  return (
    <div className="jr-index">
      <div className="jr-bar">
        <span className="jr-bar-hint">悬停 / 聚焦看摘要 · 点击看证据链</span>
        <span className="grow" />
        {pending > 0 && <span className="jr-count">待验证 <b>{pending}</b></span>}
      </div>

      {groups.map((g) => (
        <section className={`jr-group ${g.group}`} key={g.group} aria-label={`${g.info.label} ${g.items.length} 条`}>
          <div className="jr-gh">
            <span className={`cf-status ${g.info.tone}`}><i aria-hidden="true">{g.info.icon}</i>{g.info.label}</span>
            <span className="jr-gh-count">{g.items.length}</span>
            <span className="jr-gh-note">{g.info.note}</span>
          </div>
          <ul className="jr-list">
            {g.items.map((j) => <RailRow key={j.id} j={j} onOpen={onOpen} />)}
          </ul>
        </section>
      ))}

      {data.judgements.length === 0 && (
        <div style={{ padding: 12, fontSize: 12.5, color: 'var(--faint)' }}>暂无判断</div>
      )}
    </div>
  )
}
