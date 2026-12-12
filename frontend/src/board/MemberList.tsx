/**
 * 成员清单：搜索 + 排序 + 只看涨停（v3）。
 *
 * 线内几十只时滚动找票很累，所以补一个搜索框，与排序/筛选叠加生效。
 */

import { useMemo, useState } from 'react'
import type { ThemeRole } from '../types'
import { pct, toneOf } from '../format'
import { useFocus } from './useFocus'

type SortKey = 'chg' | 'amount' | 'boards'

const SORT_LABEL: Record<SortKey, string> = { chg: '按涨幅', amount: '按成交额', boards: '按连板' }

export function MemberList({
  roles, total, onHover, highlightCode,
}: {
  roles: ThemeRole[]
  total: number
  /** 悬停成员时通知图表高亮对应曲线 */
  onHover?: (code: string | null) => void
  /** 由图表悬停触发的反向高亮 */
  highlightCode?: string | null
}) {
  const [all, setAll] = useState(false)
  const [sort, setSort] = useState<SortKey>('chg')
  const [limitUpOnly, setLimitUpOnly] = useState(false)
  const [q, setQ] = useState('')

  const sorted = useMemo(() => {
    let base = limitUpOnly ? roles.filter((r) => r.is_limit_up) : roles
    const kw = q.trim().toLowerCase()
    if (kw) base = base.filter((r) => r.name.toLowerCase().includes(kw) || r.code.includes(kw))
    const key = (r: ThemeRole) =>
      sort === 'amount' ? r.amount_yi : sort === 'boards' ? r.boards : r.chg
    return [...base].sort((a, b) => key(b) - key(a))
  }, [roles, sort, limitUpOnly, q])

  const shown = all || q.trim() ? sorted : sorted.slice(0, 12)
  const luCount = roles.filter((r) => r.is_limit_up).length

  if (!roles.length) return null

  return (
    <div className="memlist" onMouseLeave={() => onHover?.(null)}>
      <div className="memlist-head">
        <span>成员 {total > roles.length ? `（展示前 ${roles.length}）` : `（${roles.length}）`}</span>
        <input
          className="memsearch"
          value={q}
          placeholder="搜索名称/代码"
          onChange={(e) => setQ(e.target.value)}
        />
        {luCount > 0 && (
          <button
            className={`wp-toggle${limitUpOnly ? ' on' : ''}`}
            onClick={() => setLimitUpOnly((v) => !v)}
            title={limitUpOnly ? '显示全部成员' : `只看涨停成员（${luCount} 只）`}
          >
            {limitUpOnly ? `只看涨停 ${luCount}` : '只看涨停'}
          </button>
        )}
        <select
          className="wp-sort"
          value={sort}
          onChange={(e) => setSort(e.target.value as SortKey)}
          title="成员排序"
        >
          {(Object.keys(SORT_LABEL) as SortKey[]).map((k) => (
            <option key={k} value={k}>{SORT_LABEL[k]}</option>
          ))}
        </select>
        {sorted.length > 12 && !q.trim() && (
          <button className="icobtn wide" onClick={() => setAll((v) => !v)}>
            {all ? '收起' : `展开全部 ${sorted.length}`}
          </button>
        )}
      </div>
      <div className={`memlist-grid${all || q.trim() ? ' all' : ''}`}>
        {shown.map((r) => (
          <button
            key={r.code}
            className={`memchip ${toneOf(r.chg)}${highlightCode === r.code ? ' hl' : ''}`}
            title={`${r.name} ${r.code} · ${r.role} · 额 ${r.amount_yi.toFixed(1)}亿${r.boards ? ` · ${r.boards}板` : ''}`}
            onMouseEnter={() => onHover?.(r.code)}
            onClick={() => useFocus.getState().openStock(r.code, r.name)}
          >
            <span className="nm">{r.name}</span>
            <span className="ch">{pct(r.chg)}</span>
            {sort === 'amount' && <span className="amt">{r.amount_yi.toFixed(0)}亿</span>}
            {r.is_limit_up && <span className="lu">涨停</span>}
            {r.boards >= 2 && <span className="bd">{r.boards}板</span>}
          </button>
        ))}
        {shown.length === 0 && (
          <span className="faint" style={{ fontSize: 10.5, padding: 4 }}>
            {q.trim() ? `没有匹配「${q}」的成员` : '该条件下没有成员'}
          </span>
        )}
      </div>
    </div>
  )
}