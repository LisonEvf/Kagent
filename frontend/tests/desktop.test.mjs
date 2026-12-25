/** desktop.ts 的单元测试（Electron preload 桥）。
 *
 * 核心契约：
 *   - 浏览器里 window.kagentDesktop 不存在 → 所有桥接调用安静退化；
 *   - Electron 里只有同时具备 windowCmd+rpc 才算桌面；
 *   - 窗口状态监听返回可清理的函数；info 抛异常不冒泡。
 */

import assert from 'node:assert/strict'
import { test, before } from 'node:test'

before(() => {
  globalThis.window = globalThis.window ?? {
    addEventListener() {},
    removeEventListener() {},
    setTimeout,
    kagentDesktop: undefined,
  }
})

const { whenDesktopReady, windowCmd, desktopInfo, onMaximizeChange } =
  await import('../src/desktop.ts')

function resetWindow() {
  globalThis.window.kagentDesktop = undefined
}

test('浏览器里 isDesktop 为 false：whenDesktopReady resolve(false)', async () => {
  resetWindow()
  assert.equal(await whenDesktopReady(), false)
})

test('浏览器里桥接调用返回 undefined 而不是抛异常', () => {
  resetWindow()
  assert.equal(windowCmd('close'), undefined)
  assert.equal(typeof onMaximizeChange(() => {}), 'function')
  onMaximizeChange(() => {})()
})

test('desktopInfo 在浏览器里返回 null（不抛）', async () => {
  resetWindow()
  assert.equal(await desktopInfo(), null)
})

test('Electron 桥接已就绪时 whenDesktopReady 立即 resolve(true)', async () => {
  globalThis.window.kagentDesktop = { windowCmd: async () => ({ ok: true }) }
  assert.equal(await whenDesktopReady(), true)
  resetWindow()
})

test('只有 windowCmd 缺少 rpc 仍可视为桌面（窗口控制独立于业务传输）', async () => {
  globalThis.window.kagentDesktop = { windowCmd: async () => ({ ok: true }) }
  assert.equal(await whenDesktopReady(), true)
  resetWindow()
})

test('info 抛异常时 desktopInfo 返回 null（不冒泡）', async () => {
  globalThis.window.kagentDesktop = {
    info: async () => { throw new Error('桥接挂了') },
  }
  assert.equal(await desktopInfo(), null)
  resetWindow()
})

test('info 正常时原样返回', async () => {
  const info = { desktop: true, title: 'Kagent', version: '0.1', bridge: true }
  globalThis.window.kagentDesktop = { info: async () => info }
  assert.deepEqual(await desktopInfo(), info)
  resetWindow()
})

test('onMaximizeChange 注册监听并返回清理函数', () => {
  globalThis.window.kagentDesktop = {
    onMaximizeChange: (cb) => {
      cb(true)
      return () => { globalThis.__off = true }
    },
  }
  let value = false
  const off = onMaximizeChange((v) => { value = v })
  assert.equal(value, true)
  off()
  assert.equal(globalThis.__off, true)
  delete globalThis.__off
  resetWindow()
})
