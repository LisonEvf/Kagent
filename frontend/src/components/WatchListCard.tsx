/**
 * 自选观察卡：把「持续监听」的结果摆在左栏。
 *
 * 每行只回答三件事：
 * 1. 这是什么票（代码/名称）；
 * 2. 现在的结论是什么（动作 + 证据分 + 是不是规则兜底）；
 * 3. 什么时候会自动再分析（next_due）。
 *
 * 点击整行进核验面板（与观察池一致）。
 */

import type { WatchItem } from '../types'
import { palette } from '../theme'

const ACTION_META: Record<string, { label: string; color: string }> = {
  buy: { label: '可考虑', color: palette.up },
  sell: { label: '离场', color: palette.block },
  avoid: { label: '回避', color: palette.block },
  watch: { label: '观察', color: palette.pending },
}

function dueText(ms: number): string {
  if (!ms) return '待分析'
  const left = Math.round((ms - Date.now()) / 1000)
  if (left <= 0) return '即将复算'
  if (left < 60) return `${left}s 后复算`
  return `${Math.round(left / 60)}m 后复算`
}

export function WatchListCard({
  items,
  limit,
  onOpenStock,
  onRemove,
}: {
  items: WatchItem[]
  limit: number
  onOpenStock: (code: string, name: string) => void
  onRemove: (code: string) => void
}) {
  if (items.length === 0) {
    return (
      <section className="wp-section watch-card">
        <div className="wp-section-head">
          <b>★ 自选观察</b><span className="ln" />
          <span style={{ fontSize: 12, color: 'var(--faint)' }}>0 / {limit}</span>
        </div>
        <div className="wp-empty">
          还没有自选。<br />
          打开任意标的的核验面板点「加入自选」，<br />
          盘中会按异动自动复算并在结论变化时提醒。
        </div>
      </section>
    )
  }

  return (
    <section className="wp-section watch-card">
      <div className="wp-section-head">
        <b>★ 自选观察</b><span className="ln" />
        <span style={{ fontSize: 12, color: 'var(--faint)' }}>{items.length} / {limit}</span>
      </div>
      {items.map((it) => {
        const meta = ACTION_META[it.last_action] ?? null
        return (
          <div
            key={it.code}
            className="wp-item watch-item"
          >
            <button
              type="button"
              className="watch-open"
              aria-label={`查看 ${it.name || it.code}${meta ? `（${meta.label}）` : ''}，代码 ${it.code}`}
              onClick={() => onOpenStock(it.code, it.name)}
            >
              <span className="nm">
                {it.name || it.code}
                {meta && (
                  <span className="role" style={{ color: meta.color, borderColor: meta.color }}>
                    {meta.label}
                  </span>
                )}
              </span>
              <span className="val num" style={{ fontSize: 12.5 }}>
                {it.has_analysis && it.last_confidence
                  ? it.last_confidence.toFixed(2)
                  : '—'}
              </span>
              <span className="sub">
                <span className="cd">{it.code}</span>
                <span className="num">{it.has_analysis && it.last_confidence ? `证据分` : '未分析'}</span>
                <span>{dueText(it.next_due_ms)}</span>
                {it.last_source === 'rules' && <span className="bad">规则版</span>}
              </span>
            </button>
            <button
              className="watch-x"
              title="移出自选"
              aria-label={`移出自选 ${it.name || it.code}`}
              onClick={() => onRemove(it.code)}
            >
              ×
            </button>
          </div>
        )
      })}
    </section>
  )
}
