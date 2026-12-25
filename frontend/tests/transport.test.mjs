/** Electron IPC bridge 传输：JSON-RPC 2.0 信封、旧路由过渡映射、stream.poll。 */

import assert from 'node:assert/strict'
import { test, beforeEach } from 'node:test'

import { BridgeTransport } from '../src/transport/bridge.ts'

let calls = []
let handler = null

beforeEach(() => {
  calls = []
  handler = null
  globalThis.window = {
    setTimeout,
    clearTimeout,
    kagentDesktop: {
      rpc: async (req) => {
          calls.push(req)
          if (handler) return handler(req)
          return { jsonrpc: '2.0', id: req.id, result: { ok: true } }
      },
    },
  }
})

test('request：把 fetch 形状映射成 route.call JSON-RPC，不依赖 HTTP', async () => {
  const t = new BridgeTransport()
  const res = await t.request('/api/v2/stock/600000?chip_window=60', {
    method: 'POST', body: JSON.stringify({ note: 'test' }),
  }, 12_000)
  assert.deepEqual(res, { ok: true })
  assert.equal(calls.length, 1)
  const req = calls[0]
  assert.equal(req.jsonrpc, '2.0')
  assert.equal(req.method, 'route.call')
  assert.equal(req.params.method, 'POST')
  assert.equal(req.params.path, '/api/v2/stock/600000')
  assert.deepEqual(req.params.query, { chip_window: '60' })
  assert.deepEqual(req.params.body, { note: 'test' })
  assert.equal(req.params.timeout_ms, 12_000)
})

test('invoke：语义 operation 直接作为 JSON-RPC method', async () => {
  const t = new BridgeTransport()
  handler = (req) => ({ jsonrpc: '2.0', id: req.id, result: { forced: req.params.force } })
  assert.deepEqual(await t.invoke('bootstrap.get', { force: true }), { forced: true })
  assert.equal(calls[0].method, 'bootstrap.get')
  assert.deepEqual(calls[0].params, { force: true })
})

test('invoke：结构化错误保留 code/retryable', async () => {
  const t = new BridgeTransport()
  handler = (req) => ({
    jsonrpc: '2.0', id: req.id,
    error: {
      code: -32000, message: '股票代码必须是六位数字',
      data: { code: 'invalid_argument', retryable: false },
    },
  })
  await assert.rejects(
    () => t.invoke('stock.get', { code: 'bad' }),
    (err) => err.message.includes('六位') && err.code === 'invalid_argument' && err.retryable === false,
  )
})

test('invoke：bridge 响应超时不会挂死页面', async () => {
  const t = new BridgeTransport()
  handler = () => new Promise(() => {})
  await assert.rejects(() => t.invoke('tick.get', {}, { timeoutMs: 20 }), /超时/)
})

test('subscribe：轮询 stream.poll 并把 tick/message 交给统一回调', async () => {
  const t = new BridgeTransport()
  let poll = 0
  handler = (req) => {
    assert.equal(req.method, 'stream.poll')
    poll += 1
    if (poll === 1) {
      assert.equal(req.params.after, null)
      return { jsonrpc: '2.0', id: req.id, result: { seq: 0, events: [] } }
    }
    if (poll === 2) {
      assert.equal(req.params.after, 0)
      return {
        jsonrpc: '2.0', id: req.id,
        result: {
          seq: 2,
          events: [
            { seq: 1, event: 'tick.snapshot', data: { seq: 7 } },
            { seq: 2, event: 'message', data: { type: 'ping', seq: 3 } },
          ],
        },
      }
    }
    return { jsonrpc: '2.0', id: req.id, result: { seq: 2, events: [] } }
  }
  const got = []
  const off = t.subscribe(['tick', 'market'], (event, data) => got.push({ event, data }))
  await new Promise((resolve) => setTimeout(resolve, 650))
  off()
  assert.ok(poll >= 2)
  assert.deepEqual(got, [
    { event: 'tick.snapshot', data: { seq: 7 } },
    { event: 'message', data: { type: 'ping', seq: 3 } },
  ])
})

test('initTransport：有 Electron preload bridge 选 bridge，否则回退 HTTP', async () => {
  globalThis.window = {
    addEventListener() {},
    removeEventListener() {},
    setTimeout,
    clearTimeout,
  }
  const fallback = await import('../src/transport/index.ts?case=http-fallback')
  assert.equal((await fallback.initTransport()).kind, 'http')

  globalThis.window.kagentDesktop = {
    windowCmd: async () => ({ ok: true }),
    rpc: async () => ({ jsonrpc: '2.0', id: 'x', result: {} }),
  }
  const active = await import('../src/transport/index.ts?case=bridge-active')
  assert.equal((await active.initTransport()).kind, 'bridge')
})
