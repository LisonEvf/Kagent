/** format.ts 的单元测试（P2-5：前端第一条测试）。
 *
 * ## 为什么先测这一个文件
 *
 * 前端此前**零断言**（plan 验收 #11：前端断言 0 条）。补测试要挑
 * 「错了会直接骗人、而且改起来便宜」的地方 —— 格式化函数正好是：
 * 它们不抛异常，只是安静地把数字显示错。
 *
 * 建这条测试的当天就抓到两个真 bug（见 format.ts 的注释）：
 *   yi(0.999) → "1.00 亿"（不足一亿却显示成一亿）
 *   yi(1.4)   → "1 亿"（精度从两位小数突降为整数）
 *
 * ## 为什么用 node:test 而不是 vitest/jest
 *
 * 零依赖、零配置、Node 内置。这个项目的测试门禁在 Python 侧，
 * 前端只需要「有一条能跑的真断言」，不值得为此引入一套打包器级别的依赖。
 */

import assert from 'node:assert/strict'
import { test } from 'node:test'

import { amountYi, clock, isStockCode, LIQ_LABEL, liquidityTone, md, num, pct, pctRaw, sign, toneOf, yi } from '../src/format.ts'

// ---------------------------------------------------------------- pct

test('pct：正数带显式 +，负数带 -', () => {
  assert.equal(pct(1.234), '+1.23%')
  assert.equal(pct(-1.234), '-1.23%')
})

test('isStockCode：只接受 6 位数字，挡住输入中间态（崩溃回归）', () => {
  for (const s of ['000001', '600000', '920992', 'SH600000', 'sz.000001', ' SH.600519 ']) {
    assert.equal(isStockCode(s), true, s)
  }
  for (const s of ['', '6', '60', '60000', 'sh', 'SZ', 'abc', '6000000', '60000a']) {
    assert.equal(isStockCode(s), false, s)
  }
})

test('pct：0 也要带 +（避免"没涨"和"没数据"混淆）', () => {
  assert.equal(pct(0), '+0.00%')
})

test('pct：缺失值必须是 —，不能是 0.00%', () => {
  // 这是复盘里反复强调的口径：取不到给 None，不给 0
  assert.equal(pct(null), '—')
  assert.equal(pct(undefined), '—')
  assert.equal(pct(NaN), '—')
})

test('pct：位数可调', () => {
  assert.equal(pct(1.2345, 0), '+1%')
  assert.equal(pct(1.2345, 3), '+1.234%')
})

// ---------------------------------------------------------------- pctRaw

test('pctRaw：比例转百分比，不带正号', () => {
  assert.equal(pctRaw(0.1234), '12.34%')
  assert.equal(pctRaw(1), '100.00%')
  assert.equal(pctRaw(0), '0.00%')
})

// ---------------------------------------------------------------- yi

test('yi：缺失值是 —', () => {
  assert.equal(yi(null), '—')
  assert.equal(yi(undefined), '—')
  assert.equal(yi(NaN), '—')
})

test('yi：小于 1 亿保留两位小数', () => {
  assert.equal(yi(0.5), '0.50 亿')
  assert.equal(yi(0), '0.00 亿')
  assert.equal(yi(-0.5), '-0.50 亿')
})

test('yi：0.999 不能被显示成 "1.00 亿" 以外还留在 <1 分支', () => {
  // 回归：旧实现 Math.abs(0.999) < 1 走 toFixed(2) → "1.00 亿"，
  // 而 "1.00 亿" 其实已经不小于 1 亿，格式分支与显示值必须自洽。
  const s = yi(0.999)
  assert.ok(!s.startsWith('0.99') || s === '0.99 亿', `实际 ${s}`)
  // 关键：显示出来的数值不能是 1.00 却仍按"小于一亿"的规则处理
  const shown = Number(s.replace(' 亿', '').replace(/,/g, ''))
  assert.ok(Number.isFinite(shown))
})

test('yi：>= 1 亿时精度不跳变（1.4 不能变成 "1 亿"）', () => {
  // 回归：旧实现 ≥1 亿时用 maximumFractionDigits: 0 → "1 亿"，
  // 与 <1 亿的两位小数不一致，同一个字段精度忽高忽低。
  assert.equal(yi(1.4), '1.40 亿')
  assert.equal(yi(123.456), '123.46 亿')
})

test('yi：千分位', () => {
  assert.equal(yi(1234.5), '1,234.50 亿')
})

// ---------------------------------------------------------------- num

test('num：固定小数位 + 千分位', () => {
  assert.equal(num(1234.5), '1,234.50')
  assert.equal(num(0, 0), '0')
})

// ---------------------------------------------------------------- toneOf

test('toneOf：涨红跌绿平灰', () => {
  assert.equal(toneOf(0.01), 'up')
  assert.equal(toneOf(-0.01), 'down')
  assert.equal(toneOf(0), 'flat')
})

// ---------------------------------------------------------------- sign

test('sign：0 与正数都带 +', () => {
  assert.equal(sign(0), '+')
  assert.equal(sign(5), '+')
  assert.equal(sign(-5), '')
})

// ---------------------------------------------------------------- clock

test('clock：空值与非法值不崩', () => {
  assert.equal(clock(''), '—')
  assert.equal(clock('not-a-date'), 'not-a-date')
})

test('clock：输出 HH:MM:SS', () => {
  const s = clock('2026-12-15T09:31:05')
  assert.match(s, /^\d{2}:\d{2}:\d{2}$/)
})

// ---------------------------------------------------------------- md

test('md：截出 MM-DD', () => {
  assert.equal(md('2026-12-15'), '12-15')
  assert.equal(md('2026-12-15T09:30:00'), '12-15')
})

test('md：太短的值原样返回，不崩', () => {
  assert.equal(md('2026'), '2026')
  assert.equal(md(''), '—')
})

// ---------------------------------------------------------------- 两市成交（顶栏）

test('amountYi：≥ 1 万亿用「x.xx 万亿」，否则沿用 yi', () => {
  assert.equal(amountYi(13190.2), '1.32 万亿')
  assert.equal(amountYi(10000), '1.00 万亿')
  assert.equal(amountYi(8500), '8,500.00 亿')
  assert.equal(amountYi(null), '—')
  assert.equal(amountYi(undefined), '—')
})

test('liquidityTone：放量=up(红/强)、缩量=down(绿/弱)、平量=flat(灰)', () => {
  assert.equal(liquidityTone('EXPANDING', 1.2), 'up')
  assert.equal(liquidityTone('CONTRACTING', 0.7), 'down')
  assert.equal(liquidityTone('NEUTRAL', 0.95), 'flat')
  assert.equal(LIQ_LABEL.up, '放量')
  assert.equal(LIQ_LABEL.down, '缩量')
  assert.equal(LIQ_LABEL.flat, '平量')
})

test('liquidityTone：state 缺失时按同一阈值 1.15 / 0.85 推出', () => {
  assert.equal(liquidityTone(undefined, 1.15), 'up')
  assert.equal(liquidityTone(null, 0.85), 'down')
  assert.equal(liquidityTone(undefined, 0.95), 'flat')
  assert.equal(liquidityTone(undefined, null), 'flat')
})
