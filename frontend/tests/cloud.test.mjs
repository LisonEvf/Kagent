/** cloud.ts 的单元测试：桌面端 ?kagent_machine=... 直接建立机器码会话。
 *
 * 机器码就是 Sub2API API Key，不再有 /cloud/v1/activate 交换：
 * - 普通浏览器开发（没有 kagent_machine）绝不发起请求；
 * - 带机器码进来时只做格式校验 / 去掉地址栏参数 / 记 sessionStorage，不 fetch。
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

function setWindow(href) {
  globalThis.window = {
    location: { href },
    history: { replaceState: (...args) => historyCalls.push(args) },
    sessionStorage: makeStorage(),
  }
}

beforeEach(() => {
  historyCalls = []
  fetchCalls = []
  globalThis.fetch = async (url) => {
    fetchCalls.push(url)
    throw new Error('cloud bootstrap must not fetch')
  }
  setWindow('https://cloud.example/')
})

const { cloudBootstrap, isCloudClient, cloudMachineCode, syncAppMode } = await import('../src/cloud.ts')

test('普通浏览器：没有 kagent_machine 时不发请求，返回 false', async () => {
  assert.equal(await cloudBootstrap(), false)
  assert.equal(fetchCalls.length, 0)
  assert.equal(isCloudClient(), false)
})

test('桌面端带机器码：不发 activate 请求，去掉地址栏参数，直接标记会话', async () => {
  setWindow(`https://cloud.example/?kagent_machine=${MC}&x=1`)
  const ok = await cloudBootstrap()
  assert.equal(ok, true)
  assert.equal(fetchCalls.length, 0, '机器码直连不能交换激活 token')

  assert.equal(historyCalls.length, 1)
  const replaced = historyCalls[0][2]
  assert.ok(!replaced.includes('kagent_machine'), '地址栏机器码要清掉')
  assert.ok(replaced.includes('x=1'), '原有查询参数要保留')

  assert.equal(isCloudClient(), true)
  assert.equal(cloudMachineCode(), MC)
})

test('机器码小写输入会规范化为大写', async () => {
  setWindow(`https://cloud.example/?kagent_machine=${MC.toLowerCase()}`)
  assert.equal(await cloudBootstrap(), true)
  assert.equal(cloudMachineCode(), MC)
})

test('机器码格式错误：抛错且不标记为已激活', async () => {
  setWindow('https://cloud.example/?kagent_machine=bad')
  await assert.rejects(() => cloudBootstrap(), /机器码格式不正确/)
  assert.equal(isCloudClient(), false)
  assert.equal(fetchCalls.length, 0)
  assert.equal(historyCalls.length, 0)
})

test('已有会话但没有机器码参数：刷新不重复处理', async () => {
  setWindow(`https://cloud.example/?kagent_machine=${MC}`)
  await cloudBootstrap()
  assert.equal(historyCalls.length, 1)

  // 模拟刷新：参数已被去掉，sessionStorage 还在。
  window.location.href = 'https://cloud.example/'
  assert.equal(await cloudBootstrap(), true)
  assert.equal(historyCalls.length, 1, '刷新不应再改 URL')
  assert.equal(fetchCalls.length, 0)
})

test('local 版启动：清掉旧 WebView profile 残留的云端会话标记', async () => {
  window.sessionStorage.setItem('kagent.cloud.active', '1')
  window.sessionStorage.setItem('kagent.cloud.machine', MC)
  globalThis.fetch = async (url) => {
    fetchCalls.push(url)
    return { ok: true, json: async () => ({ edition: 'local', local_llm: true, cloud_account: false }) }
  }
  const mode = await syncAppMode()
  assert.equal(mode.edition, 'local')
  assert.equal(fetchCalls[0], '/api/v2/app/mode')
  assert.equal(isCloudClient(), false)
  assert.equal(cloudMachineCode(), '')
  assert.equal(await cloudBootstrap(), false, 'local 版继续启动也不能恢复旧 cloud 标记')
})

test('cloud 版启动：保留机器码会话，不把它当作 local', async () => {
  window.sessionStorage.setItem('kagent.cloud.active', '1')
  window.sessionStorage.setItem('kagent.cloud.machine', MC)
  globalThis.fetch = async (url) => {
    fetchCalls.push(url)
    return { ok: true, json: async () => ({ edition: 'cloud', local_llm: false, cloud_account: true }) }
  }
  const mode = await syncAppMode()
  assert.equal(mode.local_llm, false)
  assert.equal(isCloudClient(), true)
  assert.equal(cloudMachineCode(), MC)
  // 模拟刷新：URL 里的机器码已被 replaceState 清掉，但后端仍是 cloud，
  // syncAppMode 不能清掉会话标记，cloudBootstrap 也不需要再看到 URL 参数。
  window.location.href = 'https://cloud.example/'
  assert.equal(await cloudBootstrap(), true)
  assert.equal(isCloudClient(), true)
  assert.equal(cloudMachineCode(), MC)
})
