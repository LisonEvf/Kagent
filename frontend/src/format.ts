/** 展示格式化（统一符号/单位/涨跌色）。
 *
 * ## 为什么这里值得有测试
 *
 * 格式化函数是「看起来最没风险、实际最容易骗人」的一类代码：
 * 它们不抛异常、不报错，只是安静地把 0.999 亿显示成「1.00 亿」，
 * 或者让同一个字段在不同量级下精度跳变。前端此前**零测试**，
 * 这类错误只能靠肉眼发现。
 *
 * 2026-12-15 建测试时即抓到两处：
 * - `yi(0.999)` → `"1.00 亿"`（不足 1 亿却显示成 1.00 亿）
 * - `yi(1.4)`   → `"1 亿"`（跨过 1 亿后精度从两位小数突降为整数）
 */

/** 涨跌幅：带显式正号；缺失/NaN 一律 `—`（**绝不显示 0.00%**）。 */
export const pct = (v: number | null | undefined, digits = 2): string => {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  const s = v >= 0 ? '+' : ''
  return `${s}${v.toFixed(digits)}%`
}

/** 0~1 的比例 → 百分比（不带正号）。 */
export const pctRaw = (v: number, digits = 2): string =>
  `${(v * 100).toFixed(digits)}%`

/**
 * 是否是**可查询的证券代码**（A 股 / ETF / LOF 等）：6 位数字，允许 SH/SZ/BJ 前缀（可带点）。
 *
 * 为什么需要它：分时输入框是受控的 `code` state，每敲一个键都会触发 effect。
 * 敲到 "6" 就去请求历史 → 后端 `endswith("6")` 匹配了成千上万行 → 前端
 * `Math.min(...bars)` 栈溢出崩溃（已复现）。输入中间态必须停在客户端。
 */
export const isStockCode = (v: string): boolean => {
  const s = (v || '').trim().toUpperCase().replace(/^(SH|SZ|BJ)\.?/, '')
  return /^\d{6}$/.test(s)
}

/** 金额（亿）：< 1 亿保留两位小数，≥ 1 亿按 `digits` 千分位。
 *
 * 修正记录：旧实现 `< 1` 用 `toFixed(2)`、`≥ 1` 用千分位，
 * 导致 0.999 → "1.00 亿"（越界显示）且 1.4 → "1 亿"（精度跳变）。
 * 现在先用同一个精度格式化，再判断进位后的显示值是否仍 < 1，
 * 保证「显示出来的数字」与「用的精度」一致。
 */
export const yi = (v: number | null | undefined, digits = 0): string => {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  if (Math.abs(v) < 1) {
    const fixed = v.toFixed(2)
    // 0.999 → toFixed(2) 得到 "1.00"，已经不小于 1 亿了，必须按大额格式显示
    if (Math.abs(Number(fixed)) < 1) return `${fixed} 亿`
  }
  // minimumFractionDigits 也要给：只设 maximum 会让 1234.5 → "1,234.5 亿"，
  // 而 1.4 → "1.40 亿"，同一个字段的显示位数忽长忽短。
  const d = Math.max(digits, 2)
  return `${v.toLocaleString('zh-CN', {
    minimumFractionDigits: d, maximumFractionDigits: d,
  })} 亿`
}

/** 普通数字：固定小数位 + 千分位。 */
export const num = (v: number, digits = 2): string =>
  v.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })

/** 涨跌色语义：> 0 红（up）、< 0 绿（down）、= 0 灰（flat）。 */
export const toneOf = (v: number): 'up' | 'down' | 'flat' => (v > 0 ? 'up' : v < 0 ? 'down' : 'flat')

/** 两市成交额（亿元）的紧凑写法：≥ 1 万亿用「x.xx 万亿」，否则沿用 yi。 */
export const amountYi = (v: number | null | undefined): string => {
  if (v === null || v === undefined || Number.isNaN(v)) return '—'
  if (Math.abs(v) >= 10000) return `${(v / 10000).toFixed(2)} 万亿`
  return yi(v)
}

/**
 * 量能强弱色：与全站市场方向同一套语言 —— 放量/强 = 红（up），
 * 缩量/弱 = 绿（down），平量 = 灰（flat）。
 *
 * 优先用后端给的 state（EXPANDING / CONTRACTING / NEUTRAL）；
 * state 缺失时按同一阈值 1.15 / 0.85 从 ratio 推出；两者都没有才退回 flat。
 */
export type LiqTone = 'up' | 'down' | 'flat'
export const LIQ_LABEL: Record<LiqTone, string> = { up: '放量', down: '缩量', flat: '平量' }

export const liquidityTone = (state: string | null | undefined, ratio?: number | null): LiqTone => {
  if (state === 'EXPANDING') return 'up'
  if (state === 'CONTRACTING') return 'down'
  if (state === 'NEUTRAL') return 'flat'
  if (typeof ratio === 'number' && Number.isFinite(ratio)) {
    if (ratio >= 1.15) return 'up'
    if (ratio <= 0.85) return 'down'
  }
  return 'flat'
}

/** 显式正号（0 也带 `+`，与 pct 一致）。 */
export const sign = (v: number): string => (v >= 0 ? '+' : '')

/** ISO 时间 → `HH:MM:SS`（本地时区）；解析失败原样返回。 */
export const clock = (iso: string): string => {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`
}

/** ISO 日期 → `MM-DD`。 */
export const md = (iso: string): string => {
  if (!iso) return '—'
  return iso.length >= 10 ? iso.slice(5, 10) : iso
}
