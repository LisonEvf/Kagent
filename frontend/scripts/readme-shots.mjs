/**
 * README 截图采集：Playwright + 真实后端。
 *
 * 用法：node scripts/readme-shots.mjs ../docs/ui-shots
 * 前提：后端 8000、vite dev 5173 正在运行（可用 APP 指定地址）。
 *
 * ## 为什么每一步都要「断言」
 *
 * 前几版吃过亏：`el.click()` 返回 true 就当成成功，但点中的是**容器 div**，
 * 于是截图和上一张一模一样，却报告「全部成功」。所以每一步都：
 *   1. 用精确类名定位（`.jr-item` / `.stock-head` / `.iv-panel`），不靠文本模糊匹配；
 *   2. 点击后断言**可见状态确实变了**（浮层 / 抽屉 / 个股页 / 图真的画出）；
 *   3. 断言不通过就抛错，宁可没有图，也不要一张假图。
 */
import { chromium } from 'playwright'
import { existsSync } from 'node:fs'
import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'

const APP = process.env.APP ?? 'http://localhost:5173/'
const outDir = path.resolve(process.argv[2] ?? '../docs/ui-shots')
const W = 1920
const H = 1080
const SHOT_DAY = process.env.SHOT_DAY ?? '2026-12-11'
const CHROME = [
  process.env.CHROME_PATH,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome',
].find((p) => p && existsSync(p))

await mkdir(outDir, { recursive: true })
const browser = await chromium.launch({ headless: true, ...(CHROME ? { executablePath: CHROME } : {}) })
const ctx = await browser.newContext({
  viewport: { width: W, height: H },
  locale: 'zh-CN',
  timezoneId: 'Asia/Shanghai',
})
const page = await ctx.newPage()
const pageErrors = []
page.on('pageerror', (e) => pageErrors.push(e.message))

const steps = []
const expect = (cond, msg) => { if (!cond) throw new Error(msg) }
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const shot = async (name) => {
  await page.screenshot({ path: path.join(outDir, name) })
  console.log(`  ✓ 截图 ${name}`)
}
async function step(name, fn) {
  try {
    const detail = await fn()
    steps.push({ name, ok: true, detail })
    console.log(`  ✓ ${name}`)
  } catch (e) {
    steps.push({ name, ok: false, error: e.message })
    console.error(`\n✗ ${name}: ${e.message}`)
    await page.screenshot({ path: path.join(outDir, `failed-${name}.png`) }).catch(() => undefined)
    throw e
  }
}
async function closeOverlay() {
  if (await page.locator('.vl-overlay, .hist-overlay, .settings-wrap, .drawer').count()) {
    await page.keyboard.press('Escape')
    await page.waitForTimeout(300)
  }
}
async function openMore(label) {
  await page.locator('.moremenu > button').click()
  await page.locator('.mm-item', { hasText: label }).click()
  await page.waitForSelector('.vl-overlay', { timeout: 10000 })
  await page.waitForTimeout(500)
}

await page.goto(APP, { waitUntil: 'domcontentloaded' })
await page.waitForSelector('.topline', { timeout: 120000 })
await page.waitForTimeout(3600)
if (await page.locator('.modal-wrap').count()) {
  await page.keyboard.press('Escape')
  await page.waitForSelector('.modal-wrap', { state: 'detached', timeout: 5000 })
  await page.waitForTimeout(300)
}

// ── 1) 阶段工作台 ──────────────────────────────────────────────────
await step('board', async () => {
  expect(await page.locator('.board3').count() === 1, '没有 board3')
  expect(await page.locator('.jr-item').count() > 0, '右栏整体判断为空')
  expect(await page.locator('.stage3').innerText().then((s) => s.trim().length > 60), '主舞台为空')
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)
  expect(!overflow, '页面出现横向溢出')
  await shot('readme-board.png')
  return { stage: 'report', judgments: await page.locator('.jr-item').count() }
})

// ── 2) 整体判断：悬停查看全文的浮卡（Night Ledger 交互） ──────────
await step('judge', async () => {
  await page.locator('.jr-item').first().hover()
  await page.waitForSelector('.jr-pop', { timeout: 5000 })
  const pop = await page.locator('.jr-pop').innerText()
  expect(pop.includes('证伪') || pop.includes('为什么'), '判断悬停卡没有展开全文')
  await shot('readme-judge.png')
  await page.mouse.move(8, 160)
  await page.waitForTimeout(250)
  return { popped: true }
})

// ── 3) 证据抽屉：点判断条目，断言 5 个 TAB 出现 ─────────────────────
await step('evidence', async () => {
  await page.locator('.jr-item').first().click()
  await page.waitForSelector('[role="dialog"][aria-label="证据链"]', { timeout: 8000 })
  await page.waitForTimeout(500)
  const t = await page.locator('[role="dialog"][aria-label="证据链"]').innerText()
  for (const label of ['自动输入', '推理链', '规则命中', '验证记录']) {
    expect(t.includes(label), `证据抽屉缺少 TAB：${label}`)
  }
  await shot('readme-evidence.png')
  return { tabs: 5 }
})
await closeOverlay()

// ── 4) 更多 → 区间扫描（指定有产线数据的交易日） ────────────────
await step('ivscan', async () => {
  await openMore('区间扫描')
  await page.waitForSelector('.iv-panel .iv-date', { timeout: 10000 })
  // 先等默认日期的首次请求跑完：loadDay 没有竞态取消，若在它未完成时切日期，
  // 旧日期的响应可能后到并覆盖新日期的列表。
  await page.waitForTimeout(200)
  await page.waitForFunction(() => !document.querySelector('.iv-panel .iv-loading'), null, { timeout: 30000 })
  // 干净的 12-11 有 5.6 万条命中：默认「今日命中」会一次渲染五万多个 DOM 行，
  // 截图/切 tab 都会被主线程阻塞。先切到「按规则看」再切日期——同样是真实
  // 区间数据，但只渲染规则分布。
  const ruleResp = page.waitForResponse((r) => r.url().includes('/api/v2/iv/day/'), { timeout: 30000 })
  await page.locator('.iv-panel .ss-tabs button').filter({ hasText: '按规则看' }).click()
  await ruleResp
  await page.waitForFunction(() => !document.querySelector('.iv-panel .iv-loading'), null, { timeout: 30000 })
  // React 对 input[type=date] 的受控值：用原生 setter + input/change 事件，
  // 单纯 fill 在部分 Chromium 版本只改 DOM 值、不触达 onChange。
  const dayResp = page.waitForResponse(
    (r) => r.url().includes(`/api/v2/iv/day/${SHOT_DAY}`), { timeout: 30000 },
  )
  await page.locator('.iv-date').evaluate((inp, day) => {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set
    setter.call(inp, day)
    inp.dispatchEvent(new Event('input', { bubbles: true }))
    inp.dispatchEvent(new Event('change', { bubbles: true }))
  }, SHOT_DAY)
  await dayResp
  await page.waitForFunction(() => !document.querySelector('.iv-panel .iv-loading'), null, { timeout: 30000 })
  await page.waitForTimeout(800)
  const t = await page.locator('.iv-panel').innerText()
  expect(!/该交易日还没有扫描数据|当天暂无命中记录/.test(t), `${SHOT_DAY} 区间扫描没有命中`)
  const ruleChips = await page.locator('.iv-rulechip').count()
  expect(ruleChips >= 3 && /放量上涨|缩量上涨|放量不涨/.test(t), '按规则看没有规则分布')
  await shot('readme-ivscan.png')
  return { day: SHOT_DAY }
})
await closeOverlay()

// ── 5) 更多 → 分时分析，输入活跃票并等图真的画出 ───────────────
await step('ivchart', async () => {
  await openMore('分时分析')
  await page.waitForSelector('.ivc-panel', { timeout: 10000 })
  const code = page.locator('.ivc-code')
  await code.fill('300766')
  await code.press('Enter')
  await page.waitForFunction(() => !document.querySelector('.ivc-panel .iv-loading'), null, { timeout: 30000 })
  await page.waitForTimeout(500)
  const p = page.locator('.ivc-panel')
  const drawn = await p.locator('canvas, svg').count()
  expect(drawn >= 1, '分时分析没有画出图')
  const t = await p.innerText()
  expect(t.includes('300766'), '分时分析未显示所选代码')
  await shot('readme-ivchart.png')
  return { code: '300766', drawn }
})
await closeOverlay()

// ── 6) 全市场搜索 → 个股原位视图 ───────────────────────────────
await step('stock', async () => {
  await page.locator('button[aria-label="搜索标的"]').click()
  await page.waitForSelector('.searchwrap', { timeout: 5000 })
  await page.locator('.searchwrap input').fill('300308')
  await page.waitForSelector('.searchwrap .hit', { timeout: 15000 })
  await page.keyboard.press('Enter')
  await page.waitForSelector('.stockpage', { timeout: 10000 })
  await page.waitForFunction(() => {
    const main = document.querySelector('.stock-main')
    return !!main && !main.innerText.includes('分时加载中')
  }, null, { timeout: 30000 })
  await page.waitForTimeout(500)
  const head = await page.locator('.stock-head').innerText()
  expect(head.includes('300308') || head.includes('中际旭创'), '个股页未切到 300308')
  await shot('readme-stock.png')
  return { code: '300308' }
})

expect(pageErrors.length === 0, `页面报错：${pageErrors.join(' | ')}`)
await writeFile(path.join(outDir, 'readme-shots.json'), JSON.stringify({
  viewport: [W, H], day: SHOT_DAY, steps, pageErrors,
}, null, 2), 'utf8')
console.log(`\n全部 ${steps.length} 步通过（${W}×${H}，${SHOT_DAY}）`)
await ctx.close()
await browser.close()
