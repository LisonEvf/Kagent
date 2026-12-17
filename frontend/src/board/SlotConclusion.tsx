/**
 * 时段结论卡（SlotConclusion）。
 *
 * 用户反馈：「各个时间段的现在做什么不做什么还是太规则化了，可以结合当下市场情况和
 * 判断进一步结论化提示，而且要存档，过后回到这个时间段可以看到当时的结论」。
 *
 * 这里展示的是**结论**（后端 slot_conclusion.build 派生：verdict / headline /
 * 现在做 / 现在不做 / 依据），不是 `action.windows` 的通用规则清单。
 * - 实时：`action.slot_conclusion`（随行情刷新，时段结束后冻结进档案）
 * - 回看：`/api/v2/slot-conclusion?date=` → `slots[reviewKey]`（冻结的那一份）
 */

import type { SlotConclusion } from '../types'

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

export function SlotConclusionCard({
  conclusion, archive, review = false,
}: {
  conclusion: SlotConclusion
  archive?: SlotConclusionArchiveInfo | null
  /** 回看模式：展示冻结快照的来源与时间 */
  review?: boolean
}) {
  const c = conclusion
  const frozen = review && archive?.state === 'frozen'
  const stamp = review
    ? frozen
      ? `已冻结 ${hm(archive?.frozen_at)} · 当时那份，之后不再改`
      : archive?.state === 'live'
        ? `进行中 · 尚未冻结 · ${hms(archive?.last_observed_at)} 更新`
        : '存档'
    : `更新于 ${hms(c.at)} · 时段结束后自动冻结存档`

  return (
    <section
      className={`sc-card tone-${c.tone || 'unknown'}${review ? ' review' : ''}`}
      aria-label="时段结论"
      data-testid="slot-conclusion"
    >
      <header className="sc-head">
        <span className="sc-kicker">{review ? '该时段结论' : '时段结论'}</span>
        <span className={`sc-verdict ${c.tone || 'unknown'}`}>{c.verdict || '—'}</span>
        <b className="sc-headline">{c.headline}</b>
        <span className="grow" />
        <span className="sc-stamp faint" title={frozen ? FROZEN_REASON[String(archive?.frozen_reason || '')] || '' : c.at}>
          {stamp}
        </span>
      </header>
      {c.scope && <div className="sc-scope faint">{c.scope}</div>}

      <div className="sc-cols">
        <div className="sc-col do">
          <h5>现在做</h5>
          <ul>{(c.do ?? []).map((x) => <li key={x}>{x}</li>)}</ul>
        </div>
        <div className="sc-col avoid">
          <h5>现在不做</h5>
          <ul>{(c.avoid ?? []).map((x) => <li key={x}>{x}</li>)}</ul>
        </div>
      </div>

      {(c.basis ?? []).length > 0 && (
        <div className="sc-basis">
          <span className="sc-basis-k">依据</span>
          {(c.basis ?? []).map((b) => (
            <span className="sc-b" key={`${b.k}|${b.v}`} title={b.note || ''}>
              <i>{b.k}</i>
              <b>{b.v}</b>
              {b.note && <em>{b.note}</em>}
            </span>
          ))}
        </div>
      )}

      <div className="sc-foot faint">
        {c.note || '只读派生：来自 playbook / 门控 / 市场快照，不改任何判定。'}
        {!review && c.date ? ` · ${c.date}` : ''}
      </div>
    </section>
  )
}
