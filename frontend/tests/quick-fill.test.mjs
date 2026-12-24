/**
 * 个股「记录买卖」快速记账的规则测试。
 *
 * 回归点（2026-12-23）：
 *  - 保存成功后立刻卸载表单 → 「已记账」提示永远看不到、回单状态也不刷新
 *    → 用户报「个股界面录入买卖未能录入成功」。现在保存后保留回执与最近成交，
 *    这里锁住校验规则与回执文案的内容（含方向、代码、价格、股数、日期/时间）。
 *  - 买入 A 股必须 100 股整数倍；卖出允许任意正整数（清仓碎股）。
 */

import assert from 'node:assert/strict'
import { test } from 'node:test'

import { fillReceiptText, validateFillDraft } from '../src/components/quickFillRules.ts'

const ok = {
  side: 'buy', price: '12.71', shares: '300', date: '2026-12-23', time: '10:40',
}

test('validateFillDraft：合法买入通过', () => {
  assert.equal(validateFillDraft(ok), null)
})

test('validateFillDraft：空/非法价格必须报错（不能静默按 0 记）', () => {
  assert.equal(validateFillDraft({ ...ok, price: '' }), '请填成交价')
  assert.equal(validateFillDraft({ ...ok, price: '0' }), '请填成交价')
  assert.equal(validateFillDraft({ ...ok, price: 'abc' }), '请填成交价')
})

test('validateFillDraft：买入数量 100 整数倍规则仍在', () => {
  assert.equal(validateFillDraft({ ...ok, shares: '50' }), '买入至少 100 股')
  assert.equal(validateFillDraft({ ...ok, shares: '150' }), '买入数量必须是 100 的整数倍')
  assert.equal(validateFillDraft({ ...ok, shares: '100.5' }), '请填整数股数')
  assert.equal(validateFillDraft({ ...ok, shares: '0' }), '请填整数股数')
})

test('validateFillDraft：卖出不套用买入的 100 股整数倍限制', () => {
  assert.equal(validateFillDraft({ ...ok, side: 'sell', shares: '50' }), null)
  assert.equal(validateFillDraft({ ...ok, side: 'sell', shares: '150' }), null)
  assert.equal(validateFillDraft({ ...ok, side: 'sell', shares: '0' }), '请填整数股数')
})

test('validateFillDraft：日期 / 时间非法要报错', () => {
  assert.equal(validateFillDraft({ ...ok, date: '' }), '请选择成交日期')
  assert.equal(validateFillDraft({ ...ok, time: '' }), '请填写成交时间')
  assert.equal(validateFillDraft({ ...ok, time: '25:99' }), null) // 只校验形态；范围交给 input type=time
})

test('fillReceiptText：成功回执包含方向/名称代码/价格数量/日期时间', () => {
  const s = fillReceiptText({
    side: 'buy', code: '300058', name: '蓝色光标', price: 12.71, shares: 300,
    date: '2026-12-23', time: '10:40',
  })
  assert.equal(s, '买入 蓝色光标 300058 · 12.71 × 300 股 · 2026-12-23 10:40')
})

test('fillReceiptText：卖出与缺名称也能读（不出现 undefined）', () => {
  const s = fillReceiptText({
    side: 'sell', code: '002482', name: '', price: 9.87, shares: 100,
    date: '2026-12-23', time: '23:03',
  })
  assert.equal(s, '卖出 002482 · 9.87 × 100 股 · 2026-12-23 23:03')
  assert.ok(!s.includes('undefined'))
})
