/**
 * 为什么这样判断 · 判断账本（主区唯一的详细判断列表）。
 *
 * D16-03（docs/UI_DECISION_CLARITY_PLAN.md）：
 *   - 主分组 = 倾向：偏空 → 偏多 → 背景；已证伪单独收在最后，不进入“所以”
 *   - 组内仍 已采信 → 待验证；再按证据分（可切按时间）；不跨状态混排
 *   - 行内常显：标题 + 状态徽章 + 「所以」+ 证据分原值 + 下一验证 / 证伪条数
 *   - 证据不铺在行内：hover / :focus-visible → 摘要 tooltip；点「摘要」→ pin；
 *     点击行 / Enter → EvidenceDrawer 全量证据链
 */

import { useRef } from 'react'
import type { Judgement } from '../types'
import { useEvidenceLayer } from './EvidenceLayer'
import { JudgementEvidence } from './JudgementEvidence'
import { groupJudgementsByTendency, reliabilityOf, scoreText, soWhatOf, tendencyOf } from './judgeWords'
import { useJudgeSort } from './useJudgeSort'

function nextText(s?: string | null): string {
  if (!s) return '—'
  return s.length >= 16 && /^\d{4}-\d{2}-\d{2}/.test(s) ? s.slice(5, 16) : s
}

function LedgerRow({ j, onOpen }: { j: Judgement; onOpen: (j: Judgement) => void }) {
  const layer = useEvidenceLayer()
  const r = reliabilityOf(j.status)
  const t = tendencyOf(j.stance)
  const soWhat = soWhatOf(j)
  const falsified = j.status === 'FALSIFIED'
  const liRef = useRef<HTMLLIElement>(null)
  const pinRef = useRef<HTMLButtonElement>(null)
  const active = layer.activeId === j.id
  const pinned = active && layer.activeMode === 'pinned'
  const content = <JudgementEvidence j={j} />
  const popLabel = `判断证据摘要：${j.title}`
  const soPart = falsified ? '已证伪，不作为依据。' : `${t.label}。所以：${soWhat}。`

  const open = () => {
    if (!liRef.current) return
    layer.hoverEnter(j.id, liRef.current, content, popLabel, 'below')
  }

  return (
    <li
      ref={liRef}
      className={`cfl-row ${r.tone} ${falsified ? 'falsified' : t.key}${active ? ' is-active' : ''}`}
      data-judgement-id={j.id}
      onMouseEnter={open}
      onMouseLeave={() => layer.hoverLeave(j.id)}
    >
      <button
        type="button"
        className="cfl-main"
        aria-haspopup="dialog"
        aria-label={`${r.label}。${soPart}${j.title}。证据分 ${scoreText(j)}，非概率。下一验证 ${nextText(j.next_check)}。证伪 ${j.falsify.length} 条。`}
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
        <span className={`cf-status cfl-status ${r.tone}`}><i aria-hidden="true">{r.icon}</i>{r.label}</span>
        <span className={`cfl-so ${falsified ? 'muted' : `tend-${t.tone}`}`}>
          <em>{falsified ? '不采用' : '所以'}</em>
          {falsified ? '已证伪，不作为依据' : soWhat}
        </span>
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
  const { groups, falsified } = groupJudgementsByTendency(judgements, sort)

  if (judgements.length === 0) return <div className="cmp-empty">今日暂无复盘条目</div>

  return (
    <div className="cfl">
      <div className="cfl-bar">
        <span className="cfl-bar-note">
          按倾向分组 · 组内已采信优先{sort === 'conf' ? '，再按证据分（非概率）' : '，再按验证时间'}排序
        </span>
        <span className="grow" />
        <div className="jr-sortgroup" role="group" aria-label="为什么这样判断：组内排序">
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
        <section
          className={`cfl-group tend-${g.info.tone} ${g.key}`}
          key={g.key}
          data-tendency={g.key}
          aria-label={`${g.info.label} ${g.items.length} 条：${g.info.note}`}
        >
          <div className="cfl-gh">
            <span className={`cfl-tend tend-${g.info.tone}`}>{g.info.label}</span>
            <span className="cfl-count">{g.items.length}</span>
            <span className="cfl-gh-note">{g.info.note}</span>
          </div>
          <ul className="cfl-list">
            {g.items.map((j) => <LedgerRow key={j.id} j={j} onOpen={onOpen} />)}
          </ul>
        </section>
      ))}

      {falsified.length > 0 && (
        <section className="cfl-group falsified" data-group="falsified" aria-label={`已证伪 ${falsified.length} 条：已被验证点证伪，不作为依据`}>
          <div className="cfl-gh">
            <span className="cf-status falsified"><i aria-hidden="true">×</i>已证伪</span>
            <span className="cfl-count">{falsified.length}</span>
            <span className="cfl-gh-note">已被验证点证伪 · 不作为依据</span>
          </div>
          <ul className="cfl-list">
            {falsified.map((j) => <LedgerRow key={j.id} j={j} onOpen={onOpen} />)}
          </ul>
        </section>
      )}
    </div>
  )
}
