/** 展示格式化（统一符号/单位/涨跌色）。 */

export const pct = (v: number | null | undefined, digits = 2): string => {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  const s = v >= 0 ? '+' : ''
  return `${s}${v.toFixed(digits)}%`
}

export const pctRaw = (v: number, digits = 2): string =>
  `${(v * 100).toFixed(digits)}%`

export const yi = (v: number | null | undefined, digits = 0): string => {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  if (Math.abs(v) < 1) return `${v.toFixed(2)} 亿`
  return `${v.toLocaleString('zh-CN', { maximumFractionDigits: digits })} 亿`
}

export const num = (v: number, digits = 2): string =>
  v.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })

export const toneOf = (v: number): 'up' | 'down' | 'flat' => (v > 0 ? 'up' : v < 0 ? 'down' : 'flat')

export const sign = (v: number): string => (v >= 0 ? '+' : '')

export const clock = (iso: string): string => {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`
}

export const md = (iso: string): string => {
  if (!iso) return '—'
  return iso.length >= 10 ? iso.slice(5, 10) : iso
}
