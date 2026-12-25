/** 聚焦关注「关键线段」：只给可复核的分时窗口，不改变关注结论。 */

import assert from 'node:assert/strict'
import { test } from 'node:test'

import { findFocusSegment } from '../src/board/focusChartModel.ts'

function minute(i) {
  const base = i < 120 ? 9 * 60 + 30 + i : 13 * 60 + (i - 120)
  return `${String(Math.floor(base / 60)).padStart(2, '0')}:${String(base % 60).padStart(2, '0')}`
}

function pts(prices) {
  return prices.map((p, i) => ({ t: minute(i), p, avg: p, v: 100 + i }))
}

test('引领信号：选出全日涨幅最大的 20 点窗口', () => {
  const prices = Array.from({ length: 40 }, (_, i) => (
    i < 10 ? 10 : i <= 29 ? 10 + (i - 9) * 0.05 : 10.8
  ))
  const seg = findFocusSegment(pts(prices), ['lead'])
  assert.ok(seg)
  assert.equal(seg.label, '日内引领段')
  assert.equal(seg.start, minute(9))
  assert.equal(seg.end, minute(29))
  assert.equal(seg.gainPct, 10)
})

test('加速信号：只看近 90 点，不被上午的旧行情带走', () => {
  const prices = Array.from({ length: 130 }, (_, i) => {
    if (i < 5) return 10
    if (i <= 25) return 10 + (i - 5) * 0.1   // 早期 +20%，不应选中
    if (i < 100) return 11.8
    return 11.8 + Math.min(i - 99, 16) * 0.02 // 尾段缓升
  })
  const seg = findFocusSegment(pts(prices), ['accel'])
  assert.ok(seg)
  assert.equal(seg.label, '近期加速段')
  assert.ok(Number(seg.start.replace(':', '')) >= 1000)
  assert.ok(seg.gainPct < 5)
})

test('无有效点或全段下跌：不伪造关键线段', () => {
  assert.equal(findFocusSegment([], ['lead']), null)
  assert.equal(findFocusSegment(pts(Array.from({ length: 30 }, (_, i) => 10 - i * 0.02)), ['lead']), null)
})
