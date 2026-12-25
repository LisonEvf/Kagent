/** 判断卡轮询对账：同 ID 合并、成员变化交给 bootstrap。 */

import assert from 'node:assert/strict'
import { test } from 'node:test'

import { reconcileJudgements } from '../src/store/judgements.ts'

const card = (id, extra = {}) => ({
  id,
  title: `title-${id}`,
  claim: `claim-${id}`,
  confidence: 0.5,
  evidence: [{ field: 'f', value: 'v' }],
  ...extra,
})

test('同一批 ID：覆盖服务端字段，保留完整卡的 evidence', () => {
  const current = [card('J-1'), card('J-2')]
  const res = reconcileJudgements(current, [
    { id: 'J-1', confidence: 0.7, evidence: undefined },
    { id: 'J-2', confidence: 0.4 },
  ])
  assert.equal(res.membershipChanged, false)
  assert.equal(res.judgements[0].confidence, 0.7)
  assert.deepEqual(res.judgements[0].evidence, [{ field: 'f', value: 'v' }])
  assert.equal(res.judgements[1].confidence, 0.4)
  assert.equal(res.judgements[1].title, 'title-J-2')
})

test('新增 ID：要求重取完整 bootstrap，不把半张卡拼进去', () => {
  const current = [card('J-1')]
  const res = reconcileJudgements(current, [{ id: 'J-1', confidence: 0.7 }, { id: 'J-2', confidence: 0.6 }])
  assert.equal(res.membershipChanged, true)
  assert.deepEqual(res.judgements, current)
})

test('删除 ID：同样要求重取，不留下过期卡', () => {
  const current = [card('J-1'), card('J-2')]
  const res = reconcileJudgements(current, [{ id: 'J-1', confidence: 0.7 }])
  assert.equal(res.membershipChanged, true)
  assert.equal(res.judgements.length, 2)
})

test('重复 ID（脏数据）也触发重取，避免丢卡', () => {
  const current = [card('J-1')]
  const res = reconcileJudgements(current, [{ id: 'J-1' }, { id: 'J-1' }])
  assert.equal(res.membershipChanged, true)
})
