/** 超跌反弹参考（reference_only）：只给复盘/时段报告摊开样本，不是交易信号。 */

import type { MarketRead } from '../types'
import { pct } from '../format'

export interface OversoldReboundReference {
  available?: boolean
  label?: string
  note?: string
  definition?: string
  counts?: { universe?: number; oversold?: number; rebound?: number }
  rates?: { rebound_of_oversold?: number | null }
  items?: Array<{ name?: string; chg?: number | null }>
  caveats?: string[]
}

export function getOversoldRebound(mr?: MarketRead | null): OversoldReboundReference | null {
  const ref = (mr?.reference_only?.oversold_rebound ?? null) as OversoldReboundReference | null
  return ref && typeof ref === 'object' ? ref : null
}

export function oversoldReboundLine(ref: OversoldReboundReference): string {
  const c = ref.counts
  if (!c || typeof c.oversold !== 'number') return ref.label ?? '样本不足'
  const rate = typeof ref.rates?.rebound_of_oversold === 'number'
    ? `（${(ref.rates.rebound_of_oversold * 100).toFixed(1)}%）`
    : ''
  return `${ref.label ?? '样本不足'} · 超跌 ${c.oversold} 只 / 收阳收回 ${c.rebound ?? 0} 只${rate}`
}

export function oversoldReboundTitle(ref: OversoldReboundReference): string {
  const preview = (ref.items ?? [])
    .slice(0, 4)
    .map((x) => `${x.name ?? '—'} ${typeof x.chg === 'number' ? pct(x.chg) : '—'}`)
    .join('、')
  return [
    ref.definition,
    preview ? `参考样本：${preview}` : '',
    ...(ref.caveats ?? []),
  ].filter(Boolean).join('；')
}
