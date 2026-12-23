/**
 * 时段结论卡（SlotConclusion）。
 *
 * 用户反馈：「各个时间段的现在做什么不做什么还是太规则化了，可以结合当下市场情况和
 * 判断进一步结论化提示，而且要存档，过后回到这个时间段可以看到当时的结论」。
 *
 * 这里展示的是**结论**（后端 slot_conclusion.build 派生：verdict / headline /
 * 现在做 / 现在不做 / 依据），不是 `action.windows` 的通用规则清单。
 *
 * 信息层级（见 docs/UI_CONCLUSION_FIRST_PLAN.md）：
 *   - 结论与 now-do / now-not 留在卡面
 *   - 「依据 8 项」默认收起；hover / focus 或点击打开 evidence layer 的摘要卡
 *   - 不再把 8 项依据（含结构理由、门控、仓位、计划）平铺在正文里
 */

import { useRef } from 'react'
import type { SlotConclusion } from '../types'
import { useEvidenceLayer } from './EvidenceLayer'

export interface SlotConclusionArchiveInfo {
  state?: string
  frozen_at?: string | null
  frozen_reason?: string | null
  last_observed_at?: string | null
  observations?: number
}

function hm(iso?: string | null): string {
  if (!iso) return ''
  const s = String(iso)
  return s.length >= 16 ? s.slice(11, 16) : s
}

function hms(iso?: string | null): string {
  if (!iso) return ''
  const s = String(iso)
  return s.length >= 19 ? s.slice(11, 19) : s
}

const FROZEN_REASON: Record<string, string> = {
  slot_changed: '时段切换时冻结',
  slot_expired: '时段到点后冻结',
  manual: '手动冻结',
}

type BasisGroup = '依据' | '约束' | '状态'

function groupOf(k: string): BasisGroup {
  if (['门控', '仓位', '计划'].includes(k)) return '约束'
  if (['状态'].includes(k)) return '状态'
  return '依据'
}

/** 依据 popover 的内容：把 8 项拆成 依据 / 约束 / 状态 三组，避免一堆 chip 同权平铺。 */
export function BasisEvidence({ c, boundary = false }: { c: SlotConclusion; boundary?: boolean }) {
  const groups: BasisGroup[] = ['依据', '约束', '状态']
  return (
    <div className="evp evp-basis">
      <div className="evp-top">
        <span className="cf-status reference"><i aria-hidden="true">◇</i>规则派生</span>
        <span className="evp-score">状态 <b>{c.verdict || '—'}</b></span>
        <span className="grow" />
        <span className="evp-src">{c.scope || '当前时段'}</span>
      </div>
      <div className="evp-title">{boundary ? '执行边界的依据' : '时段结论的依据'}</div>
      {groups.map((g) => {
        const rows = (c.basis ?? []).filter((b) => groupOf(b.k) === g)
        if (rows.length === 0) return null
        return (
          <div className="evp-basis-group" key={g}>
            <div className="evp-basis-h">{g}<span>{rows.length} 项</span></div>
            <div className="evp-basis-rows">
              {rows.map((b) => (
                <div className="evp-basis-row" key={`${b.k}|${b.v}`}>
                  <span className="evp-basis-k">{b.k}</span>
                  <b className="evp-basis-v">{b.v}</b>
                  {b.note && <span className="evp-basis-note">{b.note}</span>}
                </div>
              ))}
            </div>
          </div>
        )
      })}
      <div className="evp-boundary">
        规则派生：把已有的 playbook / 门控 / 市场事实写成当下结论，不改任何判定。
        「结构参考」是 RuleEngine 给出的参考标签；不是对明日的预测。
      </div>
      <div className="evp-foot">
        <span>口径时间 {c.date}{c.at ? ` · ${hm(c.at)}` : ''}</span>
        <span className="grow" />
        <span>Esc 或点击外部关闭</span>
      </div>
    </div>
  )
}

export function SlotConclusionCard({
  conclusion, archive, review = false, boundary = false,
}: {
  conclusion: SlotConclusion
  archive?: SlotConclusionArchiveInfo | null
  /** 回看模式：展示冻结快照的来源与时间 */
  review?: boolean
  /** 复盘主区：只保留「执行边界」的 do / avoid，不再重复 verdict / headline（主结论在顶栏） */
  boundary?: boolean
}) {
  const c = conclusion
  const layer = useEvidenceLayer()
  const btnRef = useRef<HTMLButtonElement>(null)
  const id = boundary
    ? `basis-${c.date || 'x'}-boundary`
    : `basis-${c.date || 'x'}-${(c.slot || c.verdict || 'slot').replace(/\s+/g, '_')}`
  const pinned = layer.activeId === id && layer.activeMode === 'pinned'
  const active = layer.activeId === id
  const content = <BasisEvidence c={c} boundary={boundary} />
  const label = boundary ? '执行边界的依据' : '时段结论的依据'

  const frozen = review && archive?.state === 'frozen'
  const stamp = review
    ? frozen
      ? `已冻结 ${hm(archive?.frozen_at)} · 当时那份，之后不再改`
      : archive?.state === 'live'
        ? `进行中 · 尚未冻结 · ${hms(archive?.last_observed_at)} 更新`
        : '存档'
    : `更新于 ${hms(c.at)} · 时段结束后自动冻结存档`
  // 复盘主区：「盯聚焦 N 只」已由「验证与观察」的 A 名单独立承载；不在这里重复。
  const doItems = boundary ? (c.do ?? []).filter((x) => !x.startsWith('盯聚焦')) : (c.do ?? [])
  // 复盘主区：「不开新仓」已由 do 的「不挂新单」说了；avoid 中再重复一次会变成长清单。
  const avoidItems = boundary ? (c.avoid ?? []).filter((x) => !x.startsWith('不开新仓（门控')) : (c.avoid ?? [])

  return (
    <section
      className={`sc-card tone-${c.tone || 'unknown'}${review ? ' review' : ''}${boundary ? ' sc-boundary' : ''}`}
      aria-label={boundary ? '执行边界' : '时段结论'}
      data-testid="slot-conclusion"
    >
      {boundary ? (
        <header className="sc-head sc-head-boundary">
          <span className="sc-kicker">执行边界</span>
          <b className="sc-boundary-title">{c.scope || '下一交易日执行'}</b>
          <span className="grow" />
          <span className="sc-stamp faint" title={c.at}>{stamp}</span>
        </header>
      ) : (
        <>
          <header className="sc-head">
            <span className="sc-kicker">{review ? '该时段结论' : '时段结论'}</span>
            <span className="sc-verdict sc-verdict-neutral">{c.verdict || '—'}</span>
            <b className="sc-headline">{c.headline}</b>
            <span className="grow" />
            <span className="sc-stamp faint" title={frozen ? FROZEN_REASON[String(archive?.frozen_reason || '')] || '' : c.at}>
              {stamp}
            </span>
          </header>
          {c.scope && <div className="sc-scope faint">{c.scope}</div>}
        </>
      )}

      <div className="sc-cols">
        <div className="sc-col do">
          <h5>现在做</h5>
          <ul>{doItems.map((x) => <li key={x}>{x}</li>)}</ul>
        </div>
        <div className="sc-col avoid">
          <h5>现在不做</h5>
          <ul>{avoidItems.map((x) => <li key={x}>{x}</li>)}</ul>
        </div>
      </div>

      {(c.basis ?? []).length > 0 && (
        <div className="sc-ev-row">
          <button
            ref={btnRef}
            type="button"
            className="sc-ev-trigger"
            aria-expanded={pinned}
            aria-controls={active ? `ev-pop-${id}` : undefined}
            onClick={() => {
              if (btnRef.current) layer.togglePin(id, btnRef.current, content, label, 'below', btnRef.current)
            }}
            onMouseEnter={() => { if (btnRef.current) layer.hoverEnter(id, btnRef.current, content, label, 'below') }}
            onMouseLeave={() => layer.hoverLeave(id)}
          >
            依据 {c.basis.length} 项 <span className="sc-ev-ico" aria-hidden="true">ⓘ</span>
            <em>含结构 / 情绪 / 量能 / 门控 / 仓位</em>
          </button>
          <span className="sc-ev-note faint">悬停看摘要 · 点击固定</span>
        </div>
      )}

      <div className="sc-foot faint">
        {c.note || '只读派生：来自 playbook / 门控 / 市场快照，不改任何判定。'}
        {!review && c.date ? ` · ${c.date}` : ''}
      </div>
    </section>
  )
}
