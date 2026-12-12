/**
 * 原型截图：把 docs/ui-shots/proto/*.html 用真实 Chrome 渲染成 PNG（不同尺寸）。
 *
 * 用法：node scripts/proto-shot.mjs [file] [sizes]
 * 依赖：--remote-debugging-port=9333 的 Chrome
 */
import { writeFile, mkdir } from 'node:fs/promises'
import { resolve, dirname } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const CDP = process.env.CDP ?? 'http://127.0.0.1:9333'
const protoDir = resolve(here, '../docs/ui-shots/proto')
const files = (process.argv[2] ?? 'v3-layout.html').split(',')
const SIZES = (process.argv[3] ?? '1366x768,1920x1080')
  .split(',')
  .map((s) => s.split('x').map(Number))

const target = (await (await fetch(`${CDP}/json/new?about:blank`, { method: 'PUT' })).json())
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
  new Promise((res, rej) => {
    const id = ++seq
    pending.set(id, { resolve: res, reject: rej })
    ws.send(JSON.stringify({ id, method, params }))
  })
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

await send('Page.enable')
await mkdir(resolve(protoDir, 'shots'), { recursive: true })

for (const f of files) {
  for (const [w, h] of SIZES) {
    await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false })
    await send('Page.navigate', { url: pathToFileURL(resolve(protoDir, f)).href })
    await sleep(700)
    const r = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
    const out = resolve(protoDir, 'shots', `${f.replace('.html', '')}-${w}x${h}.png`)
    await writeFile(out, Buffer.from(r.data, 'base64'))
    console.log('shot', out)
  }
}
ws.close()
await fetch(`${CDP}/json/close/${target.id}`)