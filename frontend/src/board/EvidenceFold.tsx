/** 证据折叠行：默认收起，标题行给"是什么 + 关键数字"，展开后才渲染内容。 */

import { useId, useState, type ReactNode } from 'react'

export function EvidenceFold({
  title, summary, children, defaultOpen = false, tone, meta,
}: {
  title: string
  summary?: ReactNode
  children: ReactNode
  defaultOpen?: boolean
  tone?: 'amber' | 'down' | 'flat'
  meta?: ReactNode
}) {
  const [open, setOpen] = useState(defaultOpen)
  const id = useId()
  return (
    <section className={`cf-fold${open ? ' is-open' : ''}${tone ? ` tone-${tone}` : ''}`}>
      <button
        type="button"
        className="cf-fold-sum"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="cf-fold-title">{title}</span>
        {meta && <span className="cf-fold-meta">{meta}</span>}
        {summary != null && <span className="cf-fold-summary">{summary}</span>}
        <span className="grow" />
        <span className="cf-fold-chev" aria-hidden="true">{open ? '收起' : '展开'}</span>
      </button>
      {open && <div id={id} className="cf-fold-body">{children}</div>}
    </section>
  )
}
