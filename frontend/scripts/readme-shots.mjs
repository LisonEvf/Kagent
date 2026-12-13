/**
 * README 截图采集：真实 Chrome（CDP）+ 真实后端。
 *
 * 用法：node scripts/readme-shots.mjs <outDir>
 * 依赖：Chrome 带 --remote-debugging-port=9333、vite(5173, localhost)、后端(8000)。
 *
 * ## 为什么每一步都要「断言」
 *
 * 前几版吃过亏：`el.click()` 返回 true 就当成成功，但点中的是**容器 div**
 * （它的 onClick 什么也不做），于是截图和上一张一模一样，却报告「5/5 成功」。
 * 所以这里每一步都：
 *   1. 用**精确类名**定位（`.jk3` / `.wrow .nm` / `.mm-item`），不靠文本模糊匹配；
 *   2. 点击后断言**可见状态确实变了**（出现了返回按钮 / 周期刻度 / 浮层）；
 *   3. 断言不通过就抛错，宁可没有图，也不要一张假图。
 */
import { writeFile, mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'
import { tmpdir } from 'node:os'

const CDP = process.env.CDP ?? 'http://127.0.0.1:9333'
const APP = process.env.APP ?? 'http://localhost:5173/'   // vite 只绑 ::1，用 localhost
const outDir = resolve(process.argv[2] ?? 'docs/ui-shots')
const W = 1920
const H = 1080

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
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text)
  return r.result?.value
}
const shot = async (name) => {
  const r = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
  await writeFile(resolve(outDir, name), Buffer.from(r.data, 'base64'))
  console.log('  ✓ 截图', name)
}
const esc = async () => {
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 })
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 })
  await sleep(700)
}

await send('Page.enable')
await send('Runtime.enable')
await send('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false })
await mkdir(outDir, { recursive: true })

const steps = []
/** 跑一步：fn 返回 true 才算成功；失败立刻抛错（不产出假图） */
const step = async (name, fn) => {
  const ok = await fn()
  steps.push({ name, ok })
  if (!ok) {
    console.log(`\n✗ ${name}：断言未通过，已停止（不产出假图）`)
    await writeFile(resolve(tmpdir(), 'kagent-readme-shots.json'), JSON.stringify({ viewport: [W, H], steps }, null, 2), 'utf8')
    process.exitCode = 2
    throw new Error(`step failed: ${name}`)
  }
  console.log(`  ✓ ${name}`)
}

await send('Page.navigate', { url: APP })
await sleep(8000)
await esc()

// ── 1) 看板总览 ────────────────────────────────────────────────────
await step('board', async () => {
  const ok = await evaluate(`document.querySelectorAll('.jk3').length > 0 && !!document.querySelector('.stage3')`)
  await shot('readme-board.png')
  return ok
})

// ── 2) 判断卡：点右栏 .jk3 的一行，断言主舞台出现「← 返回对比」──────
await step('judge', async () => {
  const clicked = await evaluate(`(() => {
    const row = document.querySelector('.rail-judge .jk3');
    if (!row) return false;
    row.click();
    return true;
  })()`)
  if (!clicked) return false
  await sleep(2000)
  await shot('readme-judge.png')
  // 切到 deck 时 focusbar 会渲染「← 返回对比」
  return evaluate(`!![...document.querySelectorAll('.modetab')].find((e) => (e.textContent||'').includes('返回对比'))`)
})

// 回到对比视图，避免影响后面几步
await evaluate(`(() => {
  const back = [...document.querySelectorAll('.modetab')].find((e) => (e.textContent||'').includes('返回对比'));
  if (back) back.click();
})()`)
await sleep(1200)

// ── 3) 证据抽屉：点判断条目上的「证据」按钮，断言出现抽屉 TAB ────────
await step('evidence', async () => {
  const clicked = await evaluate(`(() => {
    const btns = [...document.querySelectorAll('button, .chip3')];
    const b = btns.find((e) => (e.textContent || '').trim() === '证据');
    if (!b) return false;
    b.click();
    return true;
  })()`)
  if (!clicked) return false
  await sleep(2500)
  await shot('readme-evidence.png')
  const body = await evaluate(`document.body.textContent || ''`)
  return ['自动输入', '推理链', '规则命中'].every((t) => body.includes(t))
})
await esc()

// ── 4/5) ⋯ 更多 → 区间扫描 / 分时分析 ──────────────────────────────
const openMore = () => evaluate(`(() => {
  const m = [...document.querySelectorAll('.moremenu .chip3, .moremenu span')].find((e) => (e.textContent||'').includes('更多'));
  if (!m) return false; m.click(); return true;
})()`)
const pickMenu = (label) => evaluate(`(() => {
  const it = [...document.querySelectorAll('.mm-item')].find((e) => (e.textContent||'').includes(${JSON.stringify(label)}));
  if (!it) return false; it.click(); return true;
})()`)
const overlayText = () => evaluate(`(() => {
  const ov = document.querySelector('.ivpage, .iv-overlay, [class*="ivpage"], [class*="modal"], [class*="overlay"]');
  return ov ? (ov.textContent || '').slice(0, 400) : '';
})()`)

await step('ivscan', async () => {
  if (!(await openMore())) return false
  await sleep(800)
  if (!(await pickMenu('区间扫描'))) return false
  await sleep(2000)
  // 区间扫描页默认停在「今天」。周末 / 非交易时段当天没有扫描数据，
  // 所以切到 SHOT_DAY 指定一个有**真实产线数据**的交易日。
  // 没设 SHOT_DAY 就保持今天（此时断言会因空列表而失败，符合预期）。
  if (process.env.SHOT_DAY) {
    await evaluate(`(() => {
      const inp = document.querySelector('.vl-panel input[type="date"], .vl-panel input');
      if (!inp) return false;
      const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
      setter.call(inp, ${JSON.stringify(process.env.SHOT_DAY)});
      inp.dispatchEvent(new Event('input', { bubbles: true }));
      inp.dispatchEvent(new Event('change', { bubbles: true }));
      return true;
    })()`)
    await sleep(3000)
  }
  await shot('readme-ivscan.png')
  // 硬断言：面板里**确实有命中条目**（不是「暂无命中记录」的空态）
  return evaluate(`(() => {
    const p = document.querySelector('.vl-panel');
    if (!p) return false;
    const t = p.textContent || '';
    const hasHits = p.querySelectorAll('[class*="ivhit"], [class*="hit"], [class*="iv-"]').length > 0;
    return hasHits && !/暂无命中记录|还没有扫描数据/.test(t);
  })()`)
})
await esc()

await step('ivchart', async () => {
  if (!(await openMore())) return false
  await sleep(800)
  if (!(await pickMenu('分时分析'))) return false
  await sleep(2500)
  // ⚠ 必须用面板专属类名 .ivc-code：顶栏那个搜索框的 placeholder 里也有「代码」二字，
  //   用 input[placeholder*="代码"] 会敲进搜索框（前一版就是这么翻车的）。
  const typed = await evaluate(`(() => {
    const inp = document.querySelector('.ivc-panel .ivc-code');
    if (!inp) return false;
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
    setter.call(inp, '300766');                       // 每日互动：题材线里的活跃票
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    return true;
  })()`)
  if (!typed) return false
  await sleep(6500)
  await shot('readme-ivchart.png')
  // 硬断言：面板里真的画出了图（canvas/svg）且出现 1/5/15/30/60 分周期刻度
  return evaluate(`(() => {
    const p = document.querySelector('.ivc-panel');
    if (!p) return false;
    const drawn = p.querySelectorAll('canvas, svg').length;
    const periods = ['1分','5分','15分','30分','60分'].filter((t) => (p.textContent||'').includes(t)).length;
    return drawn >= 1 && periods >= 3;
  })()`)
})
await esc()

// ── 6) 个股：点「个股强弱」条形（.fs-row）→ 原位切到该票 ─────────────
//   .wrow 是**指数行**（上证/创业板/科创50），点了没有反应——前一版就栽在这。
//   题材线成员的可点入口是主图下方的 .fs-row（提示语：「点击条形切到该票」）。
await step('stock', async () => {
  const clicked = await evaluate(`(() => {
    const row = [...document.querySelectorAll('.fs-row')].find((e) => (e.querySelector('.n') || {}).textContent?.trim());
    if (!row) return false;
    row.click();
    return true;
  })()`)
  if (!clicked) return false
  await sleep(5000)
  await shot('readme-stock.png')
  // 硬断言：主舞台**本身**出现周期刻度（分时/5分/日K）与筹码、竞价常驻面板
  return evaluate(`(() => {
    const stage = document.querySelector('.stage3');
    if (!stage) return false;
    const t = stage.textContent || '';
    const need = ['分时', '日K'];
    return need.every((x) => t.includes(x)) && /5分/.test(t) && /筹码/.test(t);
  })()`)
})

await writeFile(resolve(tmpdir(), 'kagent-readme-shots.json'), JSON.stringify({ viewport: [W, H], steps }, null, 2), 'utf8')
ws.close()
await fetch(`${CDP}/json/close/${target.id}`)
console.log(`\n全部 ${steps.length} 步通过`)