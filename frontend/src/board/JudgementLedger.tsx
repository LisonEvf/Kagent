/**
 * 今日复盘结论 · 判断账本（主区唯一的详细判断列表）。
 *
 * 信息层级（见 docs/UI_CONCLUSION_FIRST_PLAN.md）：
 *   - 按验证状态分组：已采信 → 待验证 → 已证伪
 *   - 组内默认按证据分降序；不跨状态混排
 *   - 行内常显：标题（结论）、行动倾向、证据分原值、下一验证、证伪条数
 *   - 证据不铺在行内：hover / :focus-visible → 摘要 tooltip；点「摘要」→ pin；
 *     点击行 / Enter → EvidenceDrawer 全量证据链
 */

import { useRef } from 'react'
import type { Judgement } from '../types'
import { useEvidenceLayer } from './EvidenceLayer'
import { JudgementEvidence } from './JudgementEvidence'
import { actionWord, groupJudgements, reliabilityOf, scoreText } from './judgeWords'
import { useJudgeSort } from './useJudgeSort'

function nextText(s?: string | null): string {
  if (!s) return '—'
  return s.length >= 16 && /^\d{4}-\d{2}-\d{2}/.test(s) ? s.slice(5, 16) : s
}

function LedgerRow({ j, onOpen }: { j: Judgement; onOpen: (j: Judgement) => void }) {
  const layer = useEvidenceLayer()
  const r = reliabilityOf(j.status)
  const w = actionWord(j)
  const liRef = useRef<HTMLLIElement>(null)
  const pinRef = useRef<HTMLButtonElement>(null)
  const active = layer.activeId === j.id
  const pinned = active && layer.activeMode === 'pinned'
  const content = <JudgementEvidence j={j} />
  const popLabel = `判断证据摘要：${j.title}`

  const open = () => {
    if (!liRef.current) return
    layer.hoverEnter(j.id, liRef.current, content, popLabel, 'below')
  }

  return (
    <li
      ref={liRef}
      className={`cfl-row ${r.tone}${active ? ' is-active' : ''}`}
      data-judgement-id={j.id}
      onMouseEnter={open}
      onMouseLeave={() => layer.hoverLeave(j.id)}
    >
      <button
        type="button"
        className="cfl-main"
        aria-haspopup="dialog"
        aria-label={`${r.label}。${w.text}。${j.title}。证据分 ${scoreText(j)}，非概率。下一验证 ${nextText(j.next_check)}。证伪 ${j.falsify.length} 条。`}
        aria-describedby={active ? `ev-pop-${j.id}` : undefined}
        onClick={() => { layer.close(); onOpen(j) }}
        onFocus={(e) => {
          if (e.currentTarget.matches(':focus-visible') && liRef.current) {
            layer.focusEnter(j.id, liRef.current, content, popLabel, 'below')
          }
        }}
        onBlur={() => layer.focusLeave(j.id)}
      >
        <span className="cfl-title">{j.title}</span>
        {j.status !== 'FALSIFIED' && <span className={`cfl-act ${w.tone}`}>{w.text}</span>}
        <span className="cfl-score" title="证据分不是概率/胜率；原值不截断">证据 {scoreText(j)}</span>
        <span className="cfl-next">下一验证 {nextText(j.next_check)} · 证伪 {j.falsify.length}</span>
      </button>
      <button
        type="button"
        ref={pinRef}
        className="cfl-pin"
        aria-label={`固定「${j.title}」的证据摘要`}
        aria-expanded={pinned}
        aria-controls={active ? `ev-pop-${j.id}` : undefined}
        onClick={(e) => {
          e.stopPropagation()
          if (liRef.current) layer.togglePin(j.id, liRef.current, content, popLabel, 'below', pinRef.current)
        }}
      >
        摘要
      </button>
    </li>
  )
}

export function JudgementLedger({ judgements, onOpen }: {
  judgements: Judgement[]
  onOpen: (j: Judgement) => void
}) {
  const [sort, setSort] = useJudgeSort()
  const groups = groupJudgements(judgements, sort)

  if (judgements.length === 0) return <div className="cmp-empty">今日暂无复盘条目</div>

  return (
    <div className="cfl">
      <div className="cfl-bar">
        <span className="cfl-bar-note">按验证状态分组；组内按证据分（非概率）排序</span>
        <span className="grow" />
        <div className="jr-sortgroup" role="group" aria-label="今日复盘结论排序（组内）">
          {(['conf', 'time'] as const).map((k) => (
            <button
              key={k}
              type="button"
              className={`jr-sort ${sort === k ? 'on' : ''}`}
              aria-pressed={sort === k}
              onClick={() => setSort(k)}
            >
              {k === 'conf' ? '按证据分' : '按时间'}
            </button>
          ))}
        </div>
      </div>

      {groups.map((g) => (
        <section className={`cfl-group ${g.group}`} key={g.group} aria-label={`${g.info.label} ${g.items.length} 条`}>
          <div className="cfl-gh">
            <span className={`cf-status ${g.info.tone}`}><i aria-hidden="true">{g.info.icon}</i>{g.info.label}</span>
            <span className="cfl-count">{g.items.length}</span>
            <span className="cfl-gh-note">{g.info.note}</span>
          </div>
          <ul className="cfl-list">
            {g.items.map((j) => <LedgerRow key={j.id} j={j} onOpen={onOpen} />)}
          </ul>
        </section>
      ))}
    </div>
  )
}
