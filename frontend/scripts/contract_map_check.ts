/**
 * E10 acceptance：用后端 golden fixture 断言「映射后无 undefined」。
 * 对齐 audit N-28 / FN-04：演示数据与后端契约零映射 → 新增 contract.ts 映射层。
 *
 * 运行：node --experimental-strip-types scripts/contract_map_check.ts
 * 后端 golden fixtures：tests/fixtures/contracts/{7.1,7.3,7.4,7.5}.json
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join, resolve } from 'node:path'
import {
  envelopeToBundle,
  verdictToBadge,
  reviewToCard,
  planToCards,
  mapPhase,
  discussionToMessage,
} from '../src/contract.ts'

const __dirname = dirname(fileURLToPath(import.meta.url))
const fixturesDir = resolve(__dirname, '../../tests/fixtures/contracts')

function load(name: string): Record<string, unknown> {
  const raw = readFileSync(join(fixturesDir, name), 'utf8')
  return JSON.parse(raw)
}

// 断言对象树中无 undefined（递归）
function assertNoUndefined(label: string, obj: unknown): void {
  const bad: string[] = []
  const walk = (v: unknown, path: string): void => {
    if (v === undefined) {
      bad.push(path)
      return
    }
    if (Array.isArray(v)) {
      v.forEach((item, i) => walk(item, `${path}[${i}]`))
      return
    }
    if (v && typeof v === 'object') {
      for (const [k, val] of Object.entries(v as Record<string, unknown>)) {
        walk(val, path ? `${path}.${k}` : k)
      }
    }
  }
  walk(obj, label)
  if (bad.length) {
    throw new Error(`[${label}] 发现 ${bad.length} 处 undefined：${bad.slice(0, 12).join(', ')}`)
  }
}

let pass = 0
const fail: string[] = []

function tryOnce(label: string, fn: () => unknown): void {
  try {
    const out = fn()
    assertNoUndefined(label, out)
    pass++
    console.log(`  ✓ ${label}`)
  } catch (e) {
    fail.push(`${label}: ${(e as Error).message}`)
    console.log(`  ✗ ${label}: ${(e as Error).message}`)
  }
}

console.log('=== E10 contract.ts 映射层验收（后端 golden fixture）===\n')

// 7.1 UnifiedEnvelope → EvidenceBundle
tryOnce('7.1 envelopeToBundle', () => {
  return envelopeToBundle(load('7.1.json') as never)
})

// 7.3 VerificationVerdict → 徽章/记录
tryOnce('7.3 verdictToBadge', () => {
  return verdictToBadge(load('7.3.json') as never)
})

// 7.4 SignalEvent → discussionToMessage（诱多/盘中信号）
tryOnce('7.4 discussionToMessage', () => {
  return discussionToMessage({
    agent_id: 'IntradaySentinel',
    event_id: load('7.4.json').event_id,
    kind: 'intraday',
    conclusion: load('7.4.json').conclusion ?? 'BULL_TRAP',
    phase: '盘中监控',
    time: '11:05',
    at_refs: [],
  })
})

// 合成 ReviewCard / ScenarioPlan fixture（覆盖 plan §7.3 / §7.4 形状）
tryOnce('合成 reviewToCard', () => {
  return reviewToCard({
    date: '2026-11-26',
    market: { limit_up: 12, fail_limit: 0.18, advance_up: 320, advance_down: 98 },
    structure_hypothesis: {
      guess: '若板块涨停≥8 且龙头封板早 → 抱团延续，否则撤退',
      structure_type: 'grouping',
      fallback_structure: 'reversal',
      falsify_conditions: ['板块涨停跌破 6 家', '炸板率升破 20%'],
      input_id: 'H-20261126-01',
      structure_confidence: 0.75,
    },
  })
})

tryOnce('合成 planToCards', () => {
  return planToCards({
    scenarios: {
      above: { condition: '板块涨停≥8 且龙头封板早', action: '加仓至 60%', falsify: ['板块涨停跌破 6 家'] },
      inline: { condition: '板块涨停 6-8 家', action: '维持仓位 40%', falsify: ['板块涨停跌破 6 家'] },
      below: { condition: '板块涨停<6 家', action: '减仓至 20%', falsify: ['炸板率升破 25%'] },
    },
    base_position_cap: 0.6,
  })
})

// 相位映射：后端 phase 名 → 前端 PhaseState
tryOnce('mapPhase 相位映射', () => {
  const out: Record<string, unknown> = {}
  for (const p of ['AFTER_HOURS', 'INTRADAY', 'CLOSE', 'AUCTION', 'PLAN_READY', 'RISK_HALT']) {
    out[p] = mapPhase(p)
  }
  assertNoUndefined('mapPhase', out)
  return out
})

console.log(`\n=== 结果：${pass} 通过，${fail.length} 失败 ===`)
if (fail.length) {
  for (const f of fail) console.log(`  ✗ ${f}`)
  process.exit(1)
}
console.log('E10 映射层验收通过：映射后无 undefined')
