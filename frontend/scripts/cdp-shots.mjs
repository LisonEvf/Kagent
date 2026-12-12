/**
 * 用真实 Chrome（CDP）截图，确保截图与浏览器里看到的一致。
 *
 * 用法：node scripts/cdp-shots.mjs <outDir> [width x height, ...]
 * 依赖：先起一个带 --remote-debugging-port=9333 的 Chrome，以及 vite（5199）+ 后端（8000）。
 */
import { writeFile, mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'

const CDP = process.env.CDP ?? 'http://127.0.0.1:9333'
const APP = process.env.APP ?? 'http://localhost:5199/'
const outDir = resolve(process.argv[2] ?? 'docs/ui-shots/ui-redesign')
const SIZES = (process.argv[3] ?? '1366x768,1600x1000,1920x1080,2560x1440')
  .split(',')
  .map((s) => s.split('x').map(Number))

const ver = await (await fetch(`${CDP}/json/version`)).json()
const target = await (await fetch(`${CDP}/json/new?about:blank`, { method: 'PUT' })).json()
const ws = new WebSocket(target.webSocketDebuggerUrl)
await new Promise((r) => ws.addEventListener('open', r, { once: true }))

let seq = 0
const pending = new Map()
ws.addEventListener('message', (ev) => {
  const msg = JSON.parse(ev.data)
  if (msg.id && pending.has(msg.id)) {
    const { resolve: res, reject } = pending.get(msg.id)
    pending.delete(msg.id)
    msg.error ? reject(new Error(JSON.stringify(msg.error))) : res(msg.result)
  }
})
const send = (method, params = {}) =>
  new Promise((res, reject) => {
    const id = ++seq
    pending.set(id, { resolve: res, reject })
    ws.send(JSON.stringify({ id, method, params }))
  })

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const evaluate = async (expr) => {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true })
  return r.result?.value
}
const shot = async (path) => {
  const r = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
  await writeFile(path, Buffer.from(r.data, 'base64'))
}

await send('Page.enable')
await send('Runtime.enable')
await mkdir(outDir, { recursive: true })
console.log('browser', ver.Browser, '\n')

const summary = []
for (const [w, h] of SIZES) {
  await send('Emulation.setDeviceMetricsOverride', {
    width: w, height: h, deviceScaleFactor: 1, mobile: false,
  })
  await send('Page.navigate', { url: APP })
  await sleep(4500)
  // 关掉自动弹出的关注弹窗（它的 backdrop 会给整屏加 filter）
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 })
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 })
  await sleep(900)

  const tag = `${w}x${h}`
  const info = await evaluate(`(() => {
    const q = (s) => document.querySelector(s);
    const box = (s) => { const e = q(s); if (!e) return null; const b = e.getBoundingClientRect(); return { x: Math.round(b.x), y: Math.round(b.y), w: Math.round(b.width), h: Math.round(b.height) }; };
    const stage = q('.stage');
    const nav = q('.nav') || q('.statusbar');
    return {
      viewport: [innerWidth, innerHeight],
      docOverflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      nav: box('.nav'), rail: box('.leftrail'), stage: box('.stage'), aside: box('.rightrail'),
      stageScroll: stage ? stage.scrollHeight : null,
      tabs: [...document.querySelectorAll('.nav-tab')].map((e) => e.textContent.trim()),
      active: q('.nav-tab.on')?.textContent?.trim() ?? null,
    };
  })()`)
  summary.push({ tag, ...info })
  await shot(resolve(outDir, `main-${tag}.png`))

  // 宽屏再抓一张「转置（T）」后的关键视图
  if (w >= 1600) {
    const tabs = info.tabs ?? []
    for (const label of tabs.slice(0, 4)) {
      const ok = await evaluate(`(() => {
        const el = [...document.querySelectorAll('.nav-tab')].find((e) => e.textContent.trim().startsWith(${JSON.stringify(label)}));
        if (!el) return false; el.click(); return true;
      })()`)
      if (!ok) continue
      await sleep(900)
      await shot(resolve(outDir, `tab-${tag}-${label}.png`))
    }
  }
}

await writeFile(resolve(outDir, 'summary.json'), JSON.stringify(summary, null, 2), 'utf8')
console.log(JSON.stringify(summary.map((s) => ({ tag: s.tag, xOverflow: s.docOverflowX, stageScroll: s.stageScroll, active: s.active })), null, 1))
ws.close()
await fetch(`${CDP}/json/close/${target.id}`)