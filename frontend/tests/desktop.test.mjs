/** desktop.ts 的单元测试（P2-5）。
 *
 * ## 为什么测这个
 *
 * 这是 P1-6 新引入的桥接层。它的**核心契约**是：
 * 浏览器里 `window.pywebview` 不存在 → 一切安静地退化，
 * UI 不渲染窗口按钮、不抛异常、不挂起。
 *
 * 这条契约一旦破坏，代价是**整个 Web 版打不开**（`whenDesktopReady`
 * 若永不 resolve，`BoardApp` 的 useEffect 就会挂着）。
 * 而打包版只在 Windows 桌面里跑得到 —— 出问题时很难第一时间发现。
 */

import assert from 'node:assert/strict'
import { test, before } from 'node:test'

// desktop.ts 直接用全局 window（浏览器里恒存在），Node 里要先给一个最小 shim。
// 只在 import 之前建好，之后每个用例自己改 window.pywebview。
before(() => {
  globalThis.window = globalThis.window ?? {
    addEventListener() {},
    removeEventListener() {},
    setTimeout,
    pywebview: undefined,
  }
})

const { whenDesktopReady, windowCmd, desktopInfo, dragWindow, dragStart } =
  await import('../src/desktop.ts')

function resetWindow() {
  globalThis.window.pywebview = undefined
}

// ---------------------------------------------------------------- 浏览器（非桌面）

test('浏览器里 isDesktop 为 false：whenDesktopReady 必须 resolve(false)', async () => {
  resetWindow()
  const ready = await whenDesktopReady(30)
  assert.equal(ready, false, '浏览器里绝不能返回 true')
})

test('浏览器里各桥接调用返回 undefined 而不是抛异常', () => {
  resetWindow()
  assert.equal(windowCmd('close'), undefined)
  assert.equal(dragWindow(1, 2), undefined)
  assert.equal(dragStart(), undefined)
})

test('desktopInfo 在浏览器里返回 null（不抛）', async () => {
  resetWindow()
  assert.equal(await desktopInfo(), null)
})

// ---------------------------------------------------------------- 桌面

test('桥接已就绪时 whenDesktopReady 立即 resolve(true)', async () => {
  globalThis.window.pywebview = { api: { kagent_window: async () => ({ ok: true }) } }
  const ready = await whenDesktopReady(30)
  assert.equal(ready, true)
  resetWindow()
})

test('pywebview 存在但 api 缺少 kagent_window → 仍判为 false', async () => {
  // 半初始化的桥接不能当成可用：调 kagent_window 会 undefined is not a function
  globalThis.window.pywebview = { api: {} }
  const ready = await whenDesktopReady(30)
  assert.equal(ready, false)
  resetWindow()
})

test('kagent_info 抛异常时 desktopInfo 返回 null（不冒泡）', async () => {
  globalThis.window.pywebview = {
    api: {
      kagent_info: async () => {
        throw new Error('桥接挂了')
      },
    },
  }
  assert.equal(await desktopInfo(), null)
  resetWindow()
})

test('kagent_info 正常时原样返回', async () => {
  const info = { desktop: true, title: 'Kagent', version: '0.1', hwnd: 123 }
  globalThis.window.pywebview = { api: { kagent_info: async () => info } }
  assert.deepEqual(await desktopInfo(), info)
  resetWindow()
})

// ---------------------------------------------------------------- 超时语义

test('桥接通过事件后才就绪：whenDesktopReady 应能捕获到', async () => {
  // 模拟 pywebview 异步注入：先没有，随后派发 pywebviewready
  const listeners = new Map()
  globalThis.window.addEventListener = (name, fn) => listeners.set(name, fn)
  globalThis.window.removeEventListener = (name) => listeners.delete(name)
  resetWindow()

  const p = whenDesktopReady(500)
  // 注入桥接并触发事件
  globalThis.window.pywebview = { api: { kagent_window: async () => ({ ok: true }) } }
  const fn = listeners.get('pywebviewready')
  assert.ok(fn, '必须监听 pywebviewready')
  fn()

  assert.equal(await p, true)
  resetWindow()
})

test('始终没就绪时，超时后 resolve(false) 而不是永久挂起', async () => {
  const listeners = new Map()
  globalThis.window.addEventListener = (name, fn) => listeners.set(name, fn)
  globalThis.window.removeEventListener = (name) => listeners.delete(name)
  resetWindow()
  const t0 = Date.now()
  const ready = await whenDesktopReady(40)
  assert.equal(ready, false)
  assert.ok(Date.now() - t0 < 2000, '不应挂太久')
})
