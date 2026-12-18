/** cloud.ts 的单元测试：桌面壳 ?kagent_machine=... → /cloud/v1/activate 握手。
 *
 * 这里最关键的两条契约：
 * - 普通浏览器开发（没有 kagent_machine）绝不能多发 activate 请求；
 * - 带机器码进来时必须用 POST 激活、把地址栏参数去掉，并把激活态记进 sessionStorage。
 */

import assert from 'node:assert/strict'
import { test, beforeEach } from 'node:test'

const MC = 'KAG-AAAA-BBBB-CCCC-DDDD'

function makeStorage() {
  const map = new Map()
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
    _map: map,
  }
}

let historyCalls = []
let fetchCalls = []
let nextResponse = { status: 200, body: { ok: true } }

function setWindow(href) {
  globalThis.window = {
    location: { href },
    history: { replaceState: (...args) => historyCalls.push(args) },
    sessionStorage: makeStorage(),
  }
}

function setFetchResponse(status, body) {
  nextResponse = { status, body }
}

beforeEach(() => {
  historyCalls = []
  fetchCalls = []
  nextResponse = { status: 200, body: { ok: true } }
  globalThis.fetch = async (url, init) => {
    fetchCalls.push({ url, init })
    return new Response(JSON.stringify(nextResponse.body), {
      status: nextResponse.status,
      headers: { 'Content-Type': 'application/json' },
    })
  }
  setWindow('https://cloud.example/')
})

const { cloudBootstrap, isCloudClient, cloudMachineCode } = await import('../src/cloud.ts')

test('普通浏览器：没有 kagent_machine 时不发请求，返回 false', async () => {
  assert.equal(await cloudBootstrap(), false)
  assert.equal(fetchCalls.length, 0)
  assert.equal(isCloudClient(), false)
})

test('桌面壳带机器码：POST activate，去掉地址栏参数，cookie 会话激活', async () => {
  setWindow(`https://cloud.example/?kagent_machine=${MC}&x=1`)
  const ok = await cloudBootstrap()
  assert.equal(ok, true)
  assert.equal(fetchCalls.length, 1)
  assert.equal(fetchCalls[0].url, '/cloud/v1/activate')
  assert.equal(fetchCalls[0].init.method, 'POST')
  assert.equal(fetchCalls[0].init.credentials, 'same-origin')
  assert.equal(JSON.parse(fetchCalls[0].init.body).machine_code, MC)

  assert.equal(historyCalls.length, 1)
  const replaced = historyCalls[0][2]
  assert.ok(!replaced.includes('kagent_machine'), '地址栏机器码要清掉')
  assert.ok(replaced.includes('x=1'), '原有查询参数要保留')

  assert.equal(isCloudClient(), true)
  assert.equal(cloudMachineCode(), MC)
})

test('激活失败：抛出服务端 detail，不标记为云端已激活', async () => {
  setWindow(`https://cloud.example/?kagent_machine=bad`)
  setFetchResponse(400, { detail: '机器码格式不正确' })
  await assert.rejects(() => cloudBootstrap(), /机器码格式不正确/)
  assert.equal(isCloudClient(), false)
})

test('已有激活态但没有机器码参数：不再重复 POST', async () => {
  setWindow(`https://cloud.example/?kagent_machine=${MC}`)
  await cloudBootstrap()
  assert.equal(fetchCalls.length, 1)

  // 模拟刷新：参数已被去掉，sessionStorage 还在
  window.location.href = 'https://cloud.example/'
  assert.equal(await cloudBootstrap(), true)
  assert.equal(fetchCalls.length, 1, '刷新不应重复激活')
})
