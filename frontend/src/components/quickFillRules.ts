/**
 * 个股快速记账的纯规则：校验 + 回执文案。
 *
 * 从 QuickFillEntry 里拆出来，是为了能在 `node --test` 里直接跑断言：
 * 「买入至少 100 股 / 必须 100 整数倍」与「卖出不受 100 股限制」是最容易在
 * 改 UI 时被悄悄改坏的规则；另外成功回执必须在表单关闭 / 刷新后仍然可读，
 * 不能让用户点了「记账」却看不到任何结果。
 */

export type QuickFillSide = 'buy' | 'sell'

export interface QuickFillDraft {
  side: QuickFillSide
  price: string
  shares: string
  date: string
  time: string
}

/** 返回错误文案；`null` = 通过。 */
export function validateFillDraft(d: QuickFillDraft): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(d.date)) return '请选择成交日期'
  if (!/^\d{2}:\d{2}(:\d{2})?$/.test(d.time)) return '请填写成交时间'
  const p = Number(d.price)
  if (!(p > 0)) return '请填成交价'
  const s = Number(d.shares)
  if (!(s > 0) || !Number.isInteger(s)) return '请填整数股数'
  if (d.side === 'buy' && s < 100) return '买入至少 100 股'
  if (d.side === 'buy' && s % 100 !== 0) return '买入数量必须是 100 的整数倍'
  return null
}

export interface QuickFillReceiptInput {
  side: QuickFillSide
  code: string
  name?: string
  price: number
  shares: number
  date: string
  time?: string
}

/** 成功回执（不带「已记账」前缀，由调用方决定问候语）。 */
export function fillReceiptText(r: QuickFillReceiptInput): string {
  const side = r.side === 'buy' ? '买入' : '卖出'
  const who = r.name ? `${r.name} ${r.code}` : r.code
  const t = r.time ? ` ${r.time}` : ''
  return `${side} ${who} · ${r.price} × ${r.shares} 股 · ${r.date}${t}`
}
