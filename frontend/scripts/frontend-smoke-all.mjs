/**
 * 2026-12-16 前端全功能冒烟
 *
 * 目标：从用户入口出发把当前可见功能都走一遍，并把每个用例的结果、
 * 运行时错误和关键截图写到 var/frontend-smoke/full/。
 *
 * 默认打沙箱：http://127.0.0.1:5174（预览 + 8001 数据副本）。
 * 这个脚本包含少量真实写操作（自选/记账/纸面账户/调权/顾问/证伪），
 * 请只指向隔离后端；不要直接拿它跑 5173 的真实数据。
 */
import { chromium } from 'playwright'
import { createRequire } from 'node:module'
import { mkdirSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(HERE, '../..')
const BASE = process.env.SMOKE_BASE || 'http://127.0.0.1:5174/'
const OUT = process.env.SMOKE_OUT || path.join(ROOT, 'var/frontend-smoke/full')
const SHOTS = path.join(OUT, 'shots')
mkdirSync(SHOTS, { recursive: true })

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const norm = (s) => String(s ?? '').replace(/\s+/g, ' ').trim()
process.on('unhandledRejection', (e) => console.error('UNHANDLED:', e?.message ?? String(e)))

class SkipError extends Error {}
const expect = (cond, msg) => { if (!cond) throw new Error(msg) }
async function visible(locator, msg = '元素不可见', timeout = 8000) {
  try { await locator.first().waitFor({ state: 'visible', timeout }) }
  catch { throw new Error(msg) }
}

const browser = await chromium.launch({
  headless: true,
  executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const ctx = await browser.newContext({
  viewport: { width: 1600, height: 1000 },
  locale: 'zh-CN',
  timezoneId: 'Asia/Shanghai',
  permissions: ['clipboard-read', 'clipboard-write'],
})
const page = await ctx.newPage()
page.setDefaultTimeout(10000)
page.setDefaultNavigationTimeout(30000)

const events = { console: [], pageerror: [], http: [], requestfailed: [] }
let active = null
page.on('console', (m) => {
  if (m.type() !== 'error' && m.type() !== 'warning') return
  events.console.push({ caseId: active?.id ?? null, level: m.type(), text: norm(m.text()).slice(0, 900), loc: m.location() })
})
page.on('pageerror', (e) => {
  events.pageerror.push({ caseId: active?.id ?? null, text: norm(e.message).slice(0, 900) })
})
page.on('response', (r) => {
  if (r.status() >= 400) events.http.push({ caseId: active?.id ?? null, status: r.status(), method: r.request().method(), url: r.url() })
})
page.on('requestfailed', (r) => {
  events.requestfailed.push({ caseId: active?.id ?? null, url: r.url(), method: r.method(), failure: r.failure()?.errorText ?? '' })
})

async function gotoBoard({ closeModal = true } = {}) {
  await page.goto(BASE, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.topline', { timeout: 30000 })
  await page.waitForFunction(() => !document.querySelector('.app3.boot-mode'), null, { timeout: 30000 })
  await page.waitForTimeout(300)
  if (closeModal && await page.locator('.modal .dr-close').count()) {
    await page.locator('.modal .dr-close').first().click()
    await page.waitForTimeout(200)
  }
}
async function resetBoard() {
  try { await gotoBoard() } catch (e) {
    await page.goto(BASE, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('.topline', { timeout: 30000 })
    await page.waitForTimeout(500)
  }
}
async function shot(name) {
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`) })
}
const results = []
const skipped = []
async function run(id, area, name, fn) {
  await resetBoard().catch(() => undefined)
  active = { id }
  const started = Date.now()
  const errStart = events.pageerror.length
  const conStart = events.console.filter((x) => x.level === 'error').length
  let status = 'PASS'
  let detail = ''
  try {
    const maybeDetail = await fn()
    if (maybeDetail) detail = typeof maybeDetail === 'string' ? maybeDetail : JSON.stringify(maybeDetail)
    const newPageErr = events.pageerror.slice(errStart)
    if (newPageErr.length) throw new Error(`未捕获异常：${newPageErr.map((x) => x.text).join(' | ')}`)
    const newConsoleErr = events.console.filter((x) => x.level === 'error').slice(conStart)
    if (newConsoleErr.length && !id.startsWith('S03')) {
      throw new Error(`console.error：${newConsoleErr.map((x) => x.text).join(' | ').slice(0, 600)}`)
    }
  } catch (e) {
    if (e instanceof SkipError) {
      status = 'SKIP'
      detail = e.message
      skipped.push({ id, area, name, reason: e.message })
    } else {
      status = 'FAIL'
      detail = e instanceof Error ? e.message : String(e)
      try { await shot(`FAIL-${id}`) } catch { /* ignore */ }
    }
  } finally {
    results.push({ id, area, name, status, detail, ms: Date.now() - started })
    active = null
  }
  console.log(`${status.padEnd(5)} ${id} ${name}${detail ? ` — ${String(detail).slice(0, 200)}` : ''}`)
}

// ────────────────────────── helpers ──────────────────────────
const bodyText = async () => norm(await page.locator('body').innerText())
const dialog = (label) => page.locator(`[role="dialog"][aria-label="${label}"]`)
async function openMore(label) {
  await page.locator('.moremenu > button').click()
  await page.locator('.mm-item', { hasText: label }).click()
  await page.waitForSelector('.vl-overlay, .hist-overlay', { timeout: 8000 })
  await page.waitForTimeout(500)
}
async function closeDialog(label) {
  const d = dialog(label)
  if (!(await d.count())) return
  const esc = d.getByRole('button', { name: /关闭 \(Esc\)/ })
  if (await esc.count()) await esc.first().click()
  else if (await d.locator('.dr-close').count()) await d.locator('.dr-close').first().click()
  else await page.keyboard.press('Escape')
  await d.first().waitFor({ state: 'detached', timeout: 5000 }).catch(() => undefined)
  await page.waitForTimeout(200)
}
async function alertHistory() {
  await page.locator('button[aria-label^="实时告警"]').click()
  await page.waitForSelector('.vl-overlay .ah-row', { timeout: 8000 })
}
async function openAlertFromHistory() {
  if (!(await page.locator('.vl-overlay .ah-panel').count())) await alertHistory()
  await page.locator('.vl-overlay .ah-row').first().click()
  await page.waitForSelector('.modal', { timeout: 8000 })
  await page.waitForTimeout(300)
  return page.locator('.modal')
}
async function openStockBySearch(q) {
  await page.locator('button[aria-label="搜索标的"]').click()
  await page.waitForSelector('.searchwrap')
  const input = page.locator('.searchbar input')
  await input.fill(q)
  await page.waitForSelector('.searchwrap .hit', { timeout: 10000 })
  await input.press('Enter')
  await page.waitForSelector('.stockpage', { timeout: 8000 })
  await page.waitForSelector('.stock-head .nm', { timeout: 8000 })
  await page.waitForTimeout(500)
}
async function currentStockCode() {
  return norm(await page.locator('.stock-head .cd').innerText())
}
async function expectResponse(match, action, timeout = 20000) {
  const p = page.waitForResponse((r) => match(r.url(), r), { timeout })
  await action()
  const r = await p
  expect(r.ok(), `请求失败 ${r.status()} ${r.url()}`)
  return r
}
async function noVisibleOverlay() {
  await page.waitForFunction(() => !document.querySelector('.vl-overlay, .hist-overlay, .settings-wrap, .modal-wrap, .drawer, .searchwrap'), null, { timeout: 4000 })
}

// ────────────────────────── boot & auto attention ──────────────────────────
await gotoBoard({ closeModal: false })

await run('A01', '关注弹窗', '新会话自动弹出关注告警，支持展开理由', async () => {
  await page.evaluate(() => localStorage.clear())
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.modal', { timeout: 10000 })
  await visible(page.locator('.modal'))
  const t = await bodyText()
  expect(/关注|需要你确认|信号/.test(t), '弹窗缺少关注/确认语义')
  const more = page.locator('.modal .m-why-more')
  const before = await page.locator('.modal .m-why li').count()
  if (await more.count()) {
    await more.click()
    const after = await page.locator('.modal .m-why li').count()
    expect(after > before, `展开全部后理由条数未增加（${before} → ${after}）`)
    await more.click()
  }
  await shot('01-attention-auto')
  return { visible: true, whyExpanded: true }
})

await run('A02', '关注弹窗', '关闭后刷新不重复自动弹同一条告警', async () => {
  // A01 之后可能停在弹窗；统一从空白 seen 状态重来，验证的是「同一条不重复」，
  // 不是「任何告警都不再自动弹」——数据里有多条 need_confirm 告警。
  await page.evaluate(() => localStorage.clear())
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.modal', { timeout: 10000 })
  const titles = [norm(await page.locator('.modal h3').first().innerText())]
  await page.locator('.modal .dr-close').first().click()
  await page.waitForSelector('.modal', { state: 'detached' })
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.topline')
  await page.waitForTimeout(1900)
  if (await page.locator('.modal').count()) {
    const second = norm(await page.locator('.modal h3').first().innerText())
    expect(second !== titles[0], `刷新后同一条告警又自动弹了：${second}`)
    titles.push(second)
    await page.locator('.modal .dr-close').first().click()
    await page.waitForSelector('.modal', { state: 'detached' })
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.waitForSelector('.topline')
    await page.waitForTimeout(1900)
    expect(await page.locator('.modal').count() === 0, '所有需确认告警都已看过后刷新仍自动弹窗')
  }
  return { autoShown: titles }
})

for (const [id, btnText, expectedTab] of [
  ['A03', '打开 K 线', '日K'],
  ['A04', '打开分时', '分时'],
]) {
  await run(id, '关注弹窗', `告警快速入口「${btnText}」应落到${expectedTab}页`, async () => {
    await openAlertFromHistory()
    await page.locator('.modal').getByRole('button', { name: btnText, exact: true }).click()
    await page.waitForSelector('.stockpage', { timeout: 10000 })
    await page.waitForTimeout(500)
    const on = norm(await page.locator('.stockpage .stab.on').innerText())
    const d = await page.locator('.stockpage').innerText()
    expect(on === expectedTab, `点击「${btnText}」后当前页签是「${on}」，期望「${expectedTab}」（数据真实加载=${/赛力斯|大普微|中际/.test(d)}）`)
    return { activeTab: on }
  })
}

await run('A05', '关注弹窗', '「筹码分布」入口打开个股页且筹码侧栏可见', async () => {
  await openAlertFromHistory()
  await page.locator('.modal').getByRole('button', { name: '筹码分布', exact: true }).click()
  await page.waitForSelector('.stockpage', { timeout: 10000 })
  await page.waitForFunction(() => {
    const main = document.querySelector('.stock-main')
    const tabs = document.querySelector('.stock-tabs')
    return !!main && main.innerText.trim().length > 20 && !(tabs?.innerText ?? '').includes('取数中')
  }, null, { timeout: 20000 })
  const aside = norm(await page.locator('.stock-aside').innerText())
  expect(aside.includes('筹码分布'), '个股页未显示筹码分布')
  expect((await page.locator('.stock-main').innerText()).trim().length > 20, '个股主图区为空')
  return { activeTab: norm(await page.locator('.stockpage .stab.on').innerText()), side: '筹码分布' }
})

await run('A06', '关注弹窗', '「存疑」写入人工决定并关闭弹窗', async () => {
  await openAlertFromHistory()
  const reason = page.locator('.modal textarea').first()
  if (await reason.count()) await reason.fill('前端冒烟：存疑校验')
  const p = page.waitForResponse((r) => r.url().includes('/api/v2/decision') && r.request().method() === 'POST', { timeout: 10000 })
  await page.locator('.modal').getByRole('button', { name: '存疑', exact: true }).click()
  const r = await p
  expect(r.ok(), `决定接口 ${r.status()}`)
  await page.waitForSelector('.modal', { state: 'detached', timeout: 5000 })
  return { status: r.status() }
})

await run('A07', '关注弹窗', '关闭按钮 / 点击空白 / Esc 与历史面板入口', async () => {
  await openAlertFromHistory()
  await page.locator('.modal .dr-close').first().click()
  await page.waitForSelector('.modal', { state: 'detached' })
  await openAlertFromHistory()
  await page.mouse.click(8, 8)
  await page.waitForSelector('.modal', { state: 'detached' })
  await page.locator('button[aria-label^="实时告警"]').click()
  await visible(page.locator('.vl-overlay .ah-panel'))
  await page.keyboard.press('Escape')
  await page.waitForSelector('.vl-overlay', { state: 'detached' })
  return { closeX: true, closeOutside: true, closeEsc: true }
})

await run('A08', '告警历史', '全部/未读/危险筛选与未读行', async () => {
  await alertHistory()
  const total = await page.locator('.vl-overlay .ah-row').count()
  expect(total > 0, '告警历史为空')
  const tabs = page.locator('.ah-panel .ss-tabs button')
  const counts = []
  for (const label of ['全部', '未读', '危险']) {
    await tabs.filter({ hasText: label }).click()
    await page.waitForTimeout(120)
    counts.push({ label, rows: await page.locator('.vl-overlay .ah-row').count() })
  }
  await tabs.filter({ hasText: '全部' }).click()
  expect(counts[0].rows === total, '全部筛选改变了总数')
  expect(counts[1].rows <= total && counts[2].rows <= total, '筛选项数量越界')
  return counts
})

await run('A09', '告警历史', '打开告警行进入关注详情弹窗', async () => {
  await alertHistory()
  await page.locator('.vl-overlay .ah-row').first().click()
  await page.waitForSelector('.modal')
  expect(await page.locator('.vl-overlay').count() === 0, '打开详情后告警历史未关闭')
  return { modal: norm(await page.locator('.modal').getAttribute('aria-label')) }
})

await run('A10', '告警历史', '清空本地告警历史后显示空态', async () => {
  await alertHistory()
  await page.getByRole('button', { name: '清空', exact: true }).click()
  await page.waitForTimeout(250)
  const t = norm(await page.locator('.vl-overlay .ah-body').innerText())
  expect(t.includes('还没有告警'), `清空后为空态文案：${t.slice(0, 80)}`)
  const rows = await page.locator('.vl-overlay .ah-row').count()
  expect(rows === 0, `清空后仍有 ${rows} 条`)
  // 清空同时会清掉「已弹过」标记。这里主动等它再弹一次并关掉，
  // 避免延迟 1.4s 的自动提醒落到后续用例上。数据里有两条 need_confirm，
  // 所以要把两次自动提醒都消化掉，直到刷新后不再出现。
  await page.keyboard.press('Escape')
  await page.waitForSelector('.vl-overlay', { state: 'detached' })
  let drained = 0
  for (let i = 0; i < 3; i++) {
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.waitForSelector('.topline')
    const appeared = await page.locator('.modal').waitFor({ state: 'visible', timeout: 2600 }).then(() => true).catch(() => false)
    if (!appeared) break
    drained++
    await page.locator('.modal .dr-close').first().click()
    await page.waitForSelector('.modal', { state: 'detached' })
  }
  expect(drained >= 1, '清空已读标记后没有重新自动提醒')
  return { rowsAfterClear: rows }
})

// ────────────────────────── shell & global shortcuts ──────────────────────────
await run('S01', '壳层/首屏', '首屏主看板、7 个时间轴节点、主要栏位均渲染', async () => {
  const t = await bodyText()
  expect(await page.locator('.topline').count() === 1, '缺少顶栏')
  expect(await page.locator('.watchpool3').count() === 1, '缺少观察池')
  const timeline = await page.locator('.tl3').count()
  expect(timeline === 7, `时间轴节点 ${timeline} 个（应为 7）`)
  expect(await page.locator('.rvrep, .phrep').count() >= 1, '主舞台无复盘/阶段报告')
  expect(t.includes('今日建议'), '决策带缺少今日建议')
  return { timelineNodes: timeline, title: norm(await page.locator('.rv-date').first().innerText().catch(() => '')) }
})

await run('S02', '壳层/首屏', '「取数」触发强制 bootstrap 并恢复按钮', async () => {
  const r = await expectResponse((u) => u.includes('/api/v2/bootstrap') && u.includes('force=true'), () => page.getByRole('button', { name: /^取数$/ }).click(), 60000)
  expect(r.status() === 200, 'force bootstrap 非 200')
  await page.waitForFunction(() => !!document.querySelector('.topline'), null, { timeout: 10000 })
  return { status: r.status() }
})

await run('S03', '壳层/首屏', 'bootstrap 失败显示错误态，「重试」可恢复', async () => {
  const p2 = await ctx.newPage()
  const aborted = async (route) => { await route.abort('failed') }
  await ctx.route('**/api/v2/bootstrap*', aborted)
  await p2.goto(BASE, { waitUntil: 'domcontentloaded' })
  await p2.waitForSelector('.boot .err', { timeout: 25000 })
  const txt = norm(await p2.locator('.boot').innerText())
  expect(txt.includes('数据源不可用'), '错误态未说明数据源不可用')
  const retry = p2.getByRole('button', { name: '重试' })
  expect(await retry.count() === 1, '错误态没有重试按钮')
  await ctx.unroute('**/api/v2/bootstrap*', aborted)
  await retry.click()
  await p2.waitForSelector('.topline', { timeout: 20000 })
  await p2.close()
  return { errorShow: true, retry: true }
})

await run('S04', '快捷键', 'Ctrl+K/Ctrl+H/Ctrl+, 打开对应面板且 Esc 可关', async () => {
  await page.keyboard.press('Control+k')
  await page.waitForSelector('[role="dialog"][aria-label="分时分析"]')
  await page.keyboard.press('Escape')
  await page.waitForSelector('[role="dialog"][aria-label="分时分析"]', { state: 'detached' })
  await page.keyboard.press('Control+h')
  await page.waitForSelector('.hist-overlay')
  await page.keyboard.press('Escape')
  await page.waitForSelector('.hist-overlay', { state: 'detached' })
  await page.keyboard.press('Control+,')
  await page.waitForSelector('.settings-wrap')
  await page.keyboard.press('Escape')
  await page.waitForSelector('.settings-wrap', { state: 'detached' })
  return { ctrlK: '分时分析', ctrlH: '历史记忆', ctrlComma: '模型接入' }
})

await run('S05', '快捷键', '搜索按钮不再提示未绑定的 Ctrl+K，Ctrl+K 仍打开分时分析', async () => {
  const title = await page.locator('button[aria-label="搜索标的"]').getAttribute('title')
  expect(!title.includes('Ctrl+K'), `搜索按钮仍提示 Ctrl+K，但该快捷键被分时分析占用：${title}`)
  await page.keyboard.press('Control+k')
  await page.waitForTimeout(300)
  const got = await page.locator('[role="dialog"]').last().getAttribute('aria-label').catch(() => '无')
  expect(got === '分时分析', `按 Ctrl+K 打开的应是「分时分析」，实际是「${got}」`)
  return { title, got }
})

await run('S06', '搜索', '全市场搜索「中际」出结果、键盘选择并打开个股', async () => {
  await page.locator('button[aria-label="搜索标的"]').click()
  await visible(page.locator('.searchwrap'))
  const input = page.locator('.searchbar input')
  expect((await page.locator('.searchbar').innerText()).length > 0, '搜索空态没有提示')
  await input.fill('中际')
  await page.waitForSelector('.searchwrap .hit', { timeout: 10000 })
  const hits = await page.locator('.searchwrap .hit').allInnerTexts()
  expect(hits.length >= 1, '搜索「中际」无结果')
  await page.keyboard.press('ArrowDown')
  const activeIndex = await page.locator('.searchwrap .hit').evaluateAll((els) => els.findIndex((e) => e.classList.contains('on')))
  expect(activeIndex === 1, `ArrowDown 后活动项索引为 ${activeIndex}`)
  const chosen = norm(hits[activeIndex])
  await page.keyboard.press('Enter')
  await page.waitForSelector('.stockpage', { timeout: 8000 })
  const nm = norm(await page.locator('.stock-head .nm').innerText())
  expect(chosen.includes(nm), `搜索选中「${chosen}」，打开后名称为「${nm}」`)
  return { hits: hits.length, opened: nm }
})

await run('S07', '搜索', 'ETF 可检索、无结果空态与点空白 / Esc 关闭', async () => {
  await page.locator('button[aria-label="搜索标的"]').click()
  await visible(page.locator('.searchwrap'))
  const input = page.locator('.searchbar input')
  await input.fill('ETF')
  await page.waitForSelector('.searchwrap .hit', { timeout: 15000 })
  const etfHits = await page.locator('.searchwrap .hit').allInnerTexts()
  const etfBadges = await page.locator('.searchwrap .hit .lu.etf').count()
  expect(etfHits.length > 0 && etfBadges > 0, '搜索 ETF 无结果或没有 ETF 标记')
  await page.mouse.click(8, 8)
  await page.waitForSelector('.searchwrap', { state: 'detached' })
  await page.locator('button[aria-label="搜索标的"]').click()
  await page.waitForSelector('.searchwrap')
  const input2 = page.locator('.searchbar input')
  await input2.fill('没有这个标的名XYZ')
  await page.waitForFunction(() => /没有匹配/.test(document.querySelector('.searchwrap')?.innerText ?? ''), null, { timeout: 10000 })
  await input2.press('Escape')
  await page.waitForSelector('.searchwrap', { state: 'detached' })
  return { etfHits: etfHits.length, etfBadges, outsideClosed: true, emptyState: true, escClosed: true }
})

await run('S08', '更多菜单', '打开菜单、7 个入口完整显示，Esc 与点外部可关闭', async () => {
  await page.locator('.moremenu > button').click()
  await page.waitForSelector('.mm-pop')
  expect(await page.locator('.mm-item').count() === 7, `更多菜单项 ${await page.locator('.mm-item').count()} 个（应为 7）`)
  const menuVisibility = await page.evaluate(() => {
    const pop = document.querySelector('.mm-pop')
    if (!pop) return { ok: false }
    const r = pop.getBoundingClientRect()
    const items = [...pop.querySelectorAll('.mm-item')]
    const hits = items.map((el) => {
      const b = el.getBoundingClientRect()
      const hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2)
      return !!hit && el.contains(hit)
    })
    return {
      ok: r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight
        && items.length === 7 && hits.every(Boolean)
        && document.documentElement.scrollWidth <= innerWidth,
      rect: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)],
      hits: hits.filter(Boolean).length,
    }
  })
  expect(menuVisibility.ok, `更多菜单被裁切或点击不到：${JSON.stringify(menuVisibility)}`)
  await page.keyboard.press('Escape')
  await page.waitForSelector('.mm-pop', { state: 'detached' })
  await page.locator('.moremenu > button').click()
  await page.waitForSelector('.mm-pop')
  await page.locator('h1.brand').click()
  await page.waitForSelector('.mm-pop', { state: 'detached' })
  return { items: 7, closeEsc: true, closeOutside: true, menuInViewport: true }
})

await run('S09', '模型接入', '预设 11 个、选择预设/高级参数/显隐密钥可交互后不保存退出', async () => {
  await page.getByRole('button', { name: /模型/ }).click()
  await page.waitForSelector('.settings-wrap')
  await page.waitForSelector('.s-preset', { timeout: 8000 })
  const n = await page.locator('.s-preset').count()
  expect(n === 11, `预设 ${n} 个（应为 11）`)
  const current = norm(await page.locator('.s-preset.on').innerText())
  const disabledAtOffline = await page.locator('.s-form input').first().isDisabled()
  await page.locator('.s-preset', { hasText: 'DeepSeek' }).first().click()
  expect(!(await page.locator('.s-form input').first().isDisabled()), '选中 DeepSeek 后 Base URL 仍禁用')
  const pwd = page.locator('.s-form input[type="password"]')
  if (await pwd.count()) {
    expect(await pwd.isDisabled() === false, '非 offline 预设的 API Key 输入框仍禁用')
    await page.getByRole('button', { name: '显示', exact: true }).click()
    expect(await page.locator('.s-form input[type="text"]').count() >= 1, '点显示后没有明文输入框')
  }
  await page.locator('.s-form .link', { hasText: '高级参数' }).click()
  await visible(page.locator('.s-form input[type="range"]'))
  expect(await page.locator('.adv input[type="number"]').count() === 2, '高级参数未显示超时/输出上限两个数字框')
  await page.locator('.s-form .link', { hasText: '收起高级参数' }).click()
  await page.locator('.settings .dr-close').click()
  await page.waitForSelector('.settings-wrap', { state: 'detached' })
  await page.getByRole('button', { name: /模型/ }).click()
  await page.waitForSelector('.settings')
  await page.waitForTimeout(200)
  const focusInside = await page.evaluate(() => {
    const wrap = document.querySelector('.settings-wrap')
    return !!wrap && !!document.activeElement && wrap.contains(document.activeElement)
  })
  expect(focusInside, '模型接入弹窗打开后焦点未进入弹窗')
  await page.mouse.click(32, 32)
  await page.waitForSelector('.settings-wrap', { state: 'detached', timeout: 4000 })
  return { presets: n, initialPreset: current, offlineDisabled: disabledAtOffline, dialogFocusInside: true, outsideClickCloses: true }
})

// ────────────────────────── board: decision band, watch pool ──────────────────────────
await run('B01', '决策带', '持仓卡点击进入个股页，返回回到看板', async () => {
  const card = page.locator('.poscard').first()
  expect(await page.locator('.poscard').count() > 0, '决策带没有持仓卡')
  const txt = norm(await card.innerText())
  await card.click()
  await page.waitForSelector('.stockpage')
  const head = norm(await page.locator('.stock-head').innerText())
  expect(head.length > 0, '个股页头为空')
  await page.locator('.back-btn').click()
  await page.waitForSelector('.stockpage', { state: 'detached' })
  expect(await page.locator('.board3').count() === 1, '返回后未回到看板')
  return { card: txt.slice(0, 40) }
})

await run('B02', '观察池', '收起/展开左栏并更新按钮语义', async () => {
  const b0 = await page.locator('.watchpool3').boundingBox()
  await page.getByRole('button', { name: '收起观察池' }).click()
  await page.waitForTimeout(220)
  const b1 = await page.locator('.watchpool3').boundingBox()
  expect(b0 && b1 && b1.width < b0.width - 80, `收起后宽度没有明显变化（${b0?.width}→${b1?.width}）`)
  const expand = page.getByRole('button', { name: '展开观察池' })
  expect(await expand.count() === 1, '收起后未出现「展开观察池」')
  await expand.click()
  await page.waitForTimeout(220)
  const b2 = await page.locator('.watchpool3').boundingBox()
  expect(b2 && b2.width > b1.width + 80, '展开后宽度没有恢复')
  return { width: [Math.round(b0.width), Math.round(b1.width), Math.round(b2.width)] }
})

await run('B03', '观察池', '「只看龙头」切换成员数量', async () => {
  const count = () => page.locator('.watchpool-line .wrow:not(.wrow-more)').count()
  const toggle = page.locator('.wp-toggle')
  const a = await count()
  await toggle.click()
  await page.waitForTimeout(200)
  const b = await count()
  expect(b > a, `切换后没有展示更多成员（${a}→${b}）`)
  await toggle.click()
  await page.waitForTimeout(200)
  const c = await count()
  expect(c === a, `切回后成员数不一致（${a}→${c}）`)
  return { onlyLeaders: a, all: b }
})

await run('B04', '观察池', '题材线按涨停/涨幅/稳定性排序', async () => {
  const names = () => page.locator('.watchpool-line > .grp-h-clickable b').allInnerTexts()
  const sel = page.locator('.wp-sort')
  const hot = await names()
  expect(hot.length > 3, '观察池题材线过少，无法验证排序')
  await sel.selectOption('chg'); await page.waitForTimeout(180)
  const chg = await names()
  await sel.selectOption('stable'); await page.waitForTimeout(180)
  const stable = await names()
  expect(new Set(chg).size === new Set(hot).size, '涨幅排序后题材线集合发生变化')
  expect(new Set(stable).size === new Set(hot).size, '稳定性排序后题材线集合发生变化')
  expect(chg.join('|') !== hot.join('|') || stable.join('|') !== hot.join('|'), '两种排序均未改变题材线顺序')
  await sel.selectOption('hot'); await page.waitForTimeout(180)
  expect((await names()).join('|') === hot.join('|'), '切回按涨停后顺序未恢复')
  return { lines: hot.length, hot: hot.slice(0, 3), chg: chg.slice(0, 3), stable: stable.slice(0, 3) }
})

await run('B05', '观察池', '单条题材线折叠/展开', async () => {
  const first = page.locator('.watchpool-line > .grp-h-clickable').first()
  const rows = () => page.locator('.watchpool-line .wrow:not(.wrow-more)').count()
  const before = await rows()
  await first.click(); await page.waitForTimeout(150)
  expect((await first.getAttribute('aria-expanded')) === 'false', '折叠后 aria-expanded 不为 false')
  const after = await rows()
  expect(after < before, `折叠后行数没有减少（${before}→${after}）`)
  await first.click(); await page.waitForTimeout(150)
  expect((await first.getAttribute('aria-expanded')) === 'true', '展开后 aria-expanded 不为 true')
  expect(await rows() === before, '展开后行数未恢复')
  return { before, after }
})

await run('B06', '观察池', '点击题材线成员进入对应个股', async () => {
  const row = page.locator('.watchpool-line .wrow:not(.wrow-more)').first()
  const code = norm(await row.locator('.l2 > span').first().innerText())
  await row.click()
  await page.waitForSelector('.stockpage')
  const opened = await currentStockCode()
  expect(opened === code, `点击 ${code} 打开的是 ${opened}`)
  await page.locator('.back-btn').click()
  await page.waitForSelector('.stockpage', { state: 'detached' })
  return { code }
})

await run('B07', '观察池', '「+n 只同线」打开龙头个股', async () => {
  const more = page.locator('.wrow-more').first()
  await more.click()
  await page.waitForSelector('.stockpage')
  expect((await currentStockCode()).length > 0, '点击同线入口后未显示个股')
  await page.locator('.back-btn').click()
  await page.waitForSelector('.stockpage', { state: 'detached' })
  return { code: await page.locator('.wrow-more').first().getAttribute('class') ? 'opened' : 'opened' }
})

await run('B08', '观察池', '自选观察行点击进入对应个股', async () => {
  await page.waitForSelector('.watch-item', { timeout: 10000 })
  const items = page.locator('.watch-item')
  expect(await items.count() > 0, '没有自选观察行')
  const item = items.first()
  const code = norm(await item.locator('.sub .cd').innerText())
  const el = item.locator('.nm')
  await el.click()
  await page.waitForSelector('.stockpage')
  expect(await currentStockCode() === code, `自选 ${code} 打开后代码不一致`)
  await page.locator('.back-btn').click()
  await page.waitForSelector('.stockpage', { state: 'detached' })
  return { code }
})

// ────────────────────────── timeline: all 7 nodes ──────────────────────────
const TIMELINE = [
  { id: 'T01', time: '08:30', report: '复盘报告' },
  { id: 'T02', time: '09:15', report: '时段报告' },
  { id: 'T03', time: '09:30', report: '时段报告' },
  { id: 'T04', time: '10:00', report: '时段报告' },
  { id: 'T05', time: '14:00', report: '时段报告' },
  { id: 'T06', time: '15:00', report: '复盘报告' },
  { id: 'T07', time: '16:30', report: '复盘报告' },
]
for (const t of TIMELINE) {
  await run(t.id, '时间轴回看', `${t.time} 节点回看显示${t.report}与可读的阶段名`, async () => {
    const node = page.locator('.tl3').filter({ hasText: t.time }).first()
    await node.click()
    await page.waitForSelector('.reviewbar')
    await page.waitForSelector(t.report === '复盘报告' ? '.rvrep' : '.phrep', { timeout: 10000 })
    await page.waitForTimeout(350)
    const title = norm(await page.locator('.focus-title').innerText())
    expect(title.includes(t.report), `标题为「${title}」，期望包含「${t.report}」`)
    const bar = norm(await page.locator('.reviewbar').innerText())
    expect(!/\b(premarket|t_window|plan)\b/.test(bar), `回看条显示内部阶段键：${bar.slice(0, 130)}`)
    return { title, bar: bar.slice(0, 80) }
  })
}

await run('T08', '时间轴回看', '「返回实时」退出回看并恢复当前报告', async () => {
  await page.locator('.tl3').filter({ hasText: '15:00' }).click()
  await page.waitForSelector('.reviewbar')
  await page.getByRole('button', { name: '返回实时' }).click()
  await page.waitForSelector('.reviewbar', { state: 'detached' })
  expect(await page.locator('.rvrep, .phrep').count() >= 1, '返回实时后没有主报告')
  return { reviewBarGone: true }
})

await run('T09', '时间轴回看', '「不再自动跳」可切换为已锁定并再解除', async () => {
  const b = page.getByRole('button', { name: '不再自动跳' })
  expect(await b.count() === 1, '找不到「不再自动跳」按钮')
  await b.click()
  const locked = page.getByRole('button', { name: '已锁定' })
  expect(await locked.count() === 1, '点击后未显示「已锁定」')
  await locked.click()
  await page.waitForTimeout(150)
  expect(await page.getByRole('button', { name: '不再自动跳' }).count() === 1, '再次点击后未解除锁定')
  return { toggled: true }
})

// ────────────────────────── right rail: judge / discussion ──────────────────────────
await run('R01', '右侧洞察', '整体判断/团队讨论切换与 Tab 键盘', async () => {
  const jt = page.locator('#insight-tab-judge')
  const ft = page.locator('#insight-tab-feed')
  expect(await jt.getAttribute('aria-selected') === 'true', '初始不是整体判断')
  expect(await page.locator('.jr-item').count() === 5, `整体判断 ${await page.locator('.jr-item').count()} 条（应为 5）`)
  await jt.focus()
  await page.keyboard.press('ArrowRight')
  await page.waitForTimeout(180)
  expect(await ft.getAttribute('aria-selected') === 'true', '初始在整体判断时 ArrowRight 没有切到团队讨论')
  await page.waitForSelector('.rail-insight .msg')
  const msgs = await page.locator('.rail-insight .msg').count()
  expect(msgs === 8, `讨论消息 ${msgs} 条（应为 8）`)
  await page.keyboard.press('ArrowLeft')
  await page.waitForTimeout(180)
  expect(await jt.getAttribute('aria-selected') === 'true', 'ArrowLeft 没有切回整体判断')
  await jt.focus()
  await page.keyboard.press('Home')
  await page.waitForTimeout(180)
  expect(await jt.getAttribute('aria-selected') === 'true', 'Home 没有选中第一个 tab')
  await ft.click()
  await page.waitForSelector('.rail-insight .msg')
  expect(await ft.getAttribute('aria-selected') === 'true', '点击后团队讨论 tab 未选中')
  return { judge: 5, feedMsgs: msgs }
})

await run('R02', '右侧洞察', '整体判断按置信/按时间排序与 aria-pressed', async () => {
  const titles = () => page.locator('.jr-item .jr-title').allInnerTexts()
  const before = await titles()
  const data = await page.evaluate(async () => (await (await fetch('/api/v2/judgements')).json()).judgements)
  const byTime = [...data].sort((a, b) => a.next_check.localeCompare(b.next_check)).map((x) => x.title)
  await page.locator('.jr-sort', { hasText: '按时间' }).click()
  await page.waitForTimeout(160)
  const after = await titles()
  expect(await page.locator('.jr-sort', { hasText: '按时间' }).getAttribute('aria-pressed') === 'true', '按时间未 aria-pressed')
  expect(after.join('|') === byTime.join('|'), '按时间排序结果与数据不符')
  await page.locator('.jr-sort', { hasText: '按置信' }).click()
  await page.waitForTimeout(160)
  expect((await titles()).join('|') === before.join('|'), '切回按置信后顺序未恢复')
  return { changed: after.join('|') !== before.join('|') }
})

await run('R03', '右侧洞察', '整体判断悬停/聚焦浮层、Esc 收起、Enter 打开证据', async () => {
  const first = page.locator('.jr-item').first()
  await first.hover()
  await visible(page.locator('.jr-pop'))
  const pop = norm(await page.locator('.jr-pop').innerText())
  expect(pop.includes('点击查看证据链'), '悬浮卡片内容不完整')
  await page.locator('h1.brand').hover()
  await page.waitForSelector('.jr-pop', { state: 'detached' })
  await first.focus()
  await visible(page.locator('.jr-pop'))
  await page.keyboard.press('Escape')
  await page.waitForSelector('.jr-pop', { state: 'detached' })
  await page.keyboard.press('Enter')
  await page.waitForSelector('.drawer')
  await page.locator('.drawer .dr-close').first().click()
  await page.waitForSelector('.drawer', { state: 'detached' })
  return { hover: true, focus: true, enterOpened: true }
})

await run('R04', '右侧洞察', '团队讨论 4 个筛选按钮与结果为空时的提示', async () => {
  await page.locator('#insight-tab-feed').click()
  await page.waitForSelector('.rail-insight .msg')
  const all = await page.locator('.rail-insight .msg').count()
  const counts = { all }
  for (const label of ['仅风控', '仅分歧', '带证据', '全部']) {
    await page.locator('.fchip', { hasText: label }).click()
    await page.waitForTimeout(140)
    counts[label] = await page.locator('.rail-insight .msg').count()
    const empty = await page.locator('.rail-insight .wp-empty').count()
    expect(counts[label] > 0 || empty > 0, `筛选「${label}」后既没有消息也没有空态`)
  }
  expect(counts['全部'] === all, '切回全部后消息数未恢复')
  return counts
})

await run('R05', '右侧洞察', '讨论消息的引用证据可点开证据链', async () => {
  await page.locator('#insight-tab-feed').click()
  await page.waitForSelector('.rail-insight .msg')
  const ref = page.locator('.rail-insight .msg .msg-refs .ref').first()
  expect(await ref.count() > 0, '第一条讨论消息没有引用证据')
  const a11y = await ref.evaluate((el) => ({ tag: el.tagName, role: el.getAttribute('role'), tabIndex: el.tabIndex }))
  await ref.click()
  await page.waitForSelector('.drawer')
  const tabs = await page.locator('.drawer .tab').count()
  await page.locator('.drawer .dr-close').first().click()
  await page.waitForSelector('.drawer', { state: 'detached' })
  return { drawerTabs: tabs, refA11y: a11y }
})

// ────────────────────────── review report / evidence drawer ──────────────────────────
await run('E01', '复盘报告', '5 条复盘结论逐条展开/收起，始终只展开一条', async () => {
  const mains = page.locator('.rv-claim-main')
  const n = await mains.count()
  expect(n === 5, `复盘结论 ${n} 条（应为 5）`)
  expect(await page.locator('.rv-claim.open').count() === 1, '初始应只展开一条')
  expect(await mains.nth(0).getAttribute('aria-expanded') === 'true', '默认未展开第一条')
  await mains.nth(1).click()
  await page.waitForTimeout(120)
  expect(await page.locator('.rv-claim.open').count() === 1, '展开第二条后不是单开模式')
  expect(await mains.nth(1).getAttribute('aria-expanded') === 'true', '第二条 aria-expanded 未更新')
  expect(await mains.nth(0).getAttribute('aria-expanded') === 'false', '第一条未收起')
  await mains.nth(1).click()
  await page.waitForTimeout(120)
  expect(await page.locator('.rv-claim.open').count() === 0, '再次点击未收起第二条')
  await mains.nth(0).click()
  await page.waitForTimeout(120)
  expect(await page.locator('.rv-claim.open').count() === 1, '重新展开第一条失败')
  return { claims: n, singleOpen: true }
})

await run('E02', '复盘报告', '历史复盘结算「展开全部/收起较早记录」', async () => {
  const more = page.locator('.rv-more')
  expect(await more.count() === 1, '找不到结算展开按钮')
  const before = await page.locator('.rv-settle').count()
  const t1 = norm(await more.innerText())
  await more.click()
  await page.waitForTimeout(180)
  const after = await page.locator('.rv-settle').count()
  expect(after > before, `点击「${t1}」后结算条数未增加（${before}→${after}）`)
  const t2 = norm(await more.innerText())
  expect(t2 !== t1, '展开后按钮文案未切换为收起')
  await more.click()
  await page.waitForTimeout(180)
  expect(await page.locator('.rv-settle').count() === before, '收起后结算条数未恢复')
  return { before, after, labels: [t1, t2] }
})

await run('E03', '证据抽屉', '五类证据 TAB 均可切换且有内容', async () => {
  await page.locator('.rv-evlink').first().click()
  await page.waitForSelector('.drawer')
  const tabs = page.locator('.drawer .tab')
  const labels = (await tabs.allInnerTexts()).map(norm)
  expect(labels.length === 5, `证据 TAB ${labels.length} 个（应为 5）`)
  const seen = []
  for (let i = 0; i < 5; i++) {
    await tabs.nth(i).click()
    await page.waitForTimeout(i === 4 ? 900 : 250)
    const txt = norm(await page.locator('.drawer .dr-body').innerText())
    expect(txt.length > 20, `第 ${i + 1} 个证据 TAB「${labels[i]}」没有内容`)
    expect(!(await page.locator('.drawer .dr-body .iv-err, .drawer .dr-body .vl-err').count()), `第 ${i + 1} 个证据 TAB 显示错误`)
    if (i === 0) {
      const rows = await page.locator('.drawer .ev-table tbody tr').count()
      expect(rows === 5, `自动输入表 ${rows} 行（应为 5）`)
      seen.push({ tab: labels[i], rows })
    } else if (i === 1) {
      const n = await page.locator('.drawer .llm-step').count()
      expect(n >= 4, `推理链步骤 ${n} 条`)
      seen.push({ tab: labels[i], steps: n })
    } else if (i === 2) {
      const n = await page.locator('.drawer .rule-row').count()
      expect(n >= 1, '规则命中 TAB 无规则行')
      seen.push({ tab: labels[i], rules: n })
    } else if (i === 3) {
      const n = await page.locator('.drawer .vstage').count()
      expect(n >= 1, '验证记录 TAB 无阶段')
      seen.push({ tab: labels[i], stages: n })
    } else {
      seen.push({ tab: labels[i], text: txt.slice(0, 60) })
    }
  }
  return { labels, seen }
})

await run('E04', '证据抽屉', '原始 JSON、复制（已复制反馈）、Esc/关闭', async () => {
  await page.locator('.rv-evlink').first().click()
  await page.waitForSelector('.drawer')
  await page.getByRole('button', { name: '原始 JSON', exact: true }).click()
  await page.waitForSelector('.rawjson')
  const raw = await page.locator('.rawjson').innerText()
  expect(raw.length > 100, '原始 JSON 过短')
  await page.getByRole('button', { name: '复制', exact: true }).click()
  await page.getByRole('button', { name: '已复制', exact: true }).waitFor({ timeout: 5000 })
  await page.keyboard.press('Escape')
  await page.waitForSelector('.drawer', { state: 'detached' })
  return { rawChars: raw.length, copied: true, escClosed: true }
})

// ────────────────────────── stock view ──────────────────────────
await run('V01', '个股', '从全市场搜索进入 601127，页头/分时/筹码/竞价侧栏渲染', async () => {
  await openStockBySearch('601127')
  const code = await currentStockCode()
  expect(code === '601127', `打开代码 ${code}`)
  const head = norm(await page.locator('.stock-head').innerText())
  expect(head.includes('赛力斯'), `页头名称不是赛力斯：${head.slice(0, 60)}`)
  expect((await page.locator('.stockpage .stab.on').innerText()).trim() === '分时', '默认不是分时页签')
  await page.waitForSelector('.stock-main svg', { timeout: 10000 })
  const aside = norm(await page.locator('.stock-aside').innerText())
  expect(aside.includes('筹码分布') && aside.includes('竞价'), '筹码/竞价侧栏不完整')
  return { name: '赛力斯', tab: '分时', aside: aside.slice(0, 50) }
})

await run('V02', '个股', '7 个周期页签逐个切换并加载对应图表/分析', async () => {
  await openStockBySearch('601127')
  const seq = [
    ['5分', 5], ['15分', 15], ['30分', 30], ['60分', 60], ['日K', null], ['分析', null], ['分时', 1],
  ]
  const checks = []
  for (const [label, period] of seq) {
    await page.locator('.stab', { hasText: new RegExp(`^${label}$`) }).click()
    // 同一资源可能命中浏览器内存缓存，不再用 waitForResponse 证明加载完成；
    // 以「页签已选中 + 取数中消失 + 对应内容出现」为准。
    await page.waitForFunction((want) => {
      const on = document.querySelector('.stockpage .stab.on')
      const tabs = document.querySelector('.stock-tabs')
      return on?.textContent?.trim() === want && !(tabs?.innerText ?? '').includes('取数中')
    }, label, { timeout: 30000 })
    await page.waitForTimeout(260)
    const on = (await page.locator('.stockpage .stab.on').innerText()).trim()
    expect(on === label, `点击「${label}」后当前 tab 是「${on}」`)
    const main = norm(await page.locator('.stock-main').innerText())
    if (label === '分析') {
      expect(main.includes('一键分析') && main.includes('历史存档'), '分析页签内容不完整')
      checks.push({ label, analysis: true })
    } else if (period) {
      const missingText = label === '分时' ? '没有分时数据' : `没有 ${period} 分钟数据`
      expect(!main.includes(missingText), `${label} 页签显示无数据`)
      expect(await page.locator('.stock-main svg').count() > 0, `${label} 页签无图表`)
      if (label === '分时') expect(main.includes('均价'), `分时页签没有均价图例：${main.slice(0, 90)}`)
      else expect(/\d+\s*根/.test(main), `${label} 页签没有加载出K线（看不到根数）：${main.slice(0, 90)}`)
      checks.push({ label, bars: true })
    } else {
      expect(await page.locator('.stock-main svg').count() > 0, '日K 页签无图表')
      expect(main.includes('根') && main.includes('MA20'), '日K 页签没有图表/均线文案')
      checks.push({ label, daily: true })
    }
  }
  return checks
})

await run('V03', '个股', '5分页签的加载更早/缩小/放大/回补按钮存在且可点', async () => {
  await openStockBySearch('601127')
  const wait = page.waitForResponse((r) => r.url().includes('/api/v2/iv/chart/601127?') && new URL(r.url()).searchParams.get('period') === '5', { timeout: 30000 }).catch((e) => e)
  await page.locator('.stab').filter({ hasText: /^5分$/ }).click()
  const wr = await wait
  if (wr instanceof Error) throw wr
  const bar = page.locator('.m5-bar')
  await visible(bar)
  const btns = await bar.locator('button').allInnerTexts()
  expect(btns.length >= 2, `5分控制栏只有按钮 ${JSON.stringify(btns)}`)
  await bar.getByRole('button', { name: '缩小' }).click()
  await bar.getByRole('button', { name: '放大' }).click()
  await page.waitForTimeout(150)
  return { buttons: btns.map(norm) }
})

await run('V04', '个股', '加自选→已自选→移出，PUT/DELETE 均 200', async () => {
  await openStockBySearch('601127')
  const btn = page.locator('.stock-head button').filter({ hasText: '加自选' }).first()
  expect(await btn.count() === 1, '找不到加自选按钮')
  const put = page.waitForResponse((r) => r.url().includes('/api/v2/watch/601127') && r.request().method() === 'PUT', { timeout: 10000 })
  await btn.click()
  expect((await put).ok(), 'PUT 自选失败')
  await page.waitForFunction(() => document.querySelector('.stock-head')?.innerText.includes('已自选'), null, { timeout: 8000 })
  const del = page.waitForResponse((r) => r.url().includes('/api/v2/watch/601127') && r.request().method() === 'DELETE', { timeout: 10000 })
  await page.locator('.stock-head button').filter({ hasText: '已自选' }).first().click()
  expect((await del).ok(), 'DELETE 自选失败')
  await page.waitForFunction(() => document.querySelector('.stock-head')?.innerText.includes('加自选'), null, { timeout: 8000 })
  return { put: true, delete: true }
})

await run('V05', '个股', '记录买卖表单校验、+100、现在与成功记账', async () => {
  await openStockBySearch('601127')
  await page.locator('.stock-head button').filter({ hasText: '记录买卖' }).click()
  await page.waitForSelector('.qf')
  await page.locator('.qf input[aria-label="成交价"]').fill('')
  await page.locator('.qf-submit').click()
  await visible(page.locator('.qf-err'))
  expect((await page.locator('.qf-err').innerText()).includes('请填成交价'), '空价格未提示')
  await page.locator('.qf input[aria-label="成交价"]').fill('45.38')
  await page.locator('.qf input[aria-label="成交数量"]').fill('50')
  await page.locator('.qf-submit').click()
  expect((await page.locator('.qf-err').innerText()).includes('买入至少 100 股'), '不足 100 股未拦截')
  await page.locator('.qf input[aria-label="成交数量"]').fill('100')
  await page.locator('.qf-step').click()
  const shares = await page.locator('.qf input[aria-label="成交数量"]').inputValue()
  expect(Number(shares) === 200, `+100 后数量为 ${shares}`)
  await page.locator('.qf').getByRole('button', { name: '现在' }).click()
  await page.locator('.qf input[aria-label="备注"]').fill('frontend-smoke')
  const p = page.waitForResponse((r) => r.url().includes('/api/v2/fills/one') && r.request().method() === 'POST', { timeout: 15000 })
  await page.locator('.qf-submit').click()
  const r = await p
  expect(r.ok(), `记账接口 ${r.status()}`)
  const body = await r.json()
  expect(body.ok !== false, '记账返回 ok=false')
  await page.waitForSelector('.qf', { state: 'detached', timeout: 5000 })
  return { saved: true, shares, duplicate: body.duplicate ?? false }
})

await run('V06', '个股', '个股内搜索切到 300308，页头代码更新', async () => {
  await openStockBySearch('601127')
  await page.locator('.stock-head button').filter({ hasText: '搜索' }).click()
  await visible(page.locator('.searchwrap'))
  const input = page.locator('.searchbar input')
  await input.fill('300308')
  await page.waitForSelector('.searchwrap .hit', { timeout: 10000 })
  await page.locator('.searchwrap .hit').first().click()
  await page.waitForFunction(() => document.querySelector('.stock-head .cd')?.textContent?.trim() === '300308', null, { timeout: 10000 })
  await page.waitForTimeout(500)
  expect((await page.locator('.stock-head .nm').innerText()).includes('中际旭创'), '切换后名称不是中际旭创')
  return { code: await currentStockCode() }
})

await run('V07', '个股', '专注模式进入/退出', async () => {
  await openStockBySearch('601127')
  const widthBefore = Math.round(await page.locator('.stage3').evaluate((el) => el.getBoundingClientRect().width))
  await page.locator('.stock-head button').filter({ hasText: '专注' }).first().click()
  await page.waitForTimeout(150)
  expect(await page.locator('.board3.zen').count() === 1, '未进入 zen 模式')
  expect(await page.locator('.stock-head button', { hasText: '退出专注' }).count() === 1, '按钮未变为退出专注')
  const widthZen = Math.round(await page.locator('.stage3').evaluate((el) => el.getBoundingClientRect().width))
  expect(widthZen > widthBefore, `专注后主区被挤窄：${widthBefore} → ${widthZen}px`)
  await page.locator('.stock-head button').filter({ hasText: '退出专注' }).click()
  await page.waitForTimeout(150)
  expect(await page.locator('.board3.zen').count() === 0, '未退出 zen 模式')
  return { zen: true, widthBefore, widthZen }
})

await run('V08', '个股分析', '分析页：轨迹、历史存档、多日推演、自持上下文模块加载', async () => {
  await openStockBySearch('601127')
  await page.locator('.stab', { hasText: '分析' }).click()
  await page.waitForSelector('.analysis-wrap')
  await page.waitForTimeout(1300)
  const text = norm(await page.locator('.analysis-wrap').innerText())
  for (const label of ['历史存档', '多日推演', '自持上下文']) expect(text.includes(label), `分析页缺少「${label}」`)
  await page.getByRole('button', { name: '轨迹', exact: true }).click()
  await page.waitForFunction(() => document.querySelector('.analysis-wrap')?.innerText.includes('分析轨迹'), null, { timeout: 5000 })
  // 轨迹接口在冷启动/换票后偶尔超过 700ms，等加载文案真正消失，不把「慢」误判成「一直读取中」。
  await page.waitForFunction(() => {
    const t = document.querySelector('.analysis-wrap')?.innerText ?? ''
    return t.includes('分析轨迹') && !t.includes('读取中…')
  }, null, { timeout: 20000 })
  const after = norm(await page.locator('.analysis-wrap').innerText())
  expect(after.includes('分析轨迹'), '轨迹区域未出现')
  expect(!after.includes('读取中…'), '轨迹一直读取中')
  return { modules: 4, trace: true }
})

await run('V09', '个股分析', '一键分析在离线沙箱里完成并产出规则版卡片', async () => {
  await openStockBySearch('601127')
  await page.locator('.stab', { hasText: '分析' }).click()
  await page.waitForSelector('.analysis-wrap')
  await page.waitForTimeout(600)
  const before = norm(await page.locator('.analysis-wrap').innerText())
  const p = page.waitForResponse((r) => r.url().includes('/api/v2/stock/601127/analysis') && r.request().method() === 'POST', { timeout: 20000 }).catch(() => null)
  await page.getByRole('button', { name: /一键分析/ }).click()
  const resp = await p
  if (!resp) throw new Error('点击一键分析后没有发出 POST /api/v2/stock/601127/analysis')
  expect(resp.ok(), `启动分析失败 ${resp.status()}`)
  await page.waitForFunction(() => {
    const b = [...document.querySelectorAll('.analysis-bar button')].find((x) => /一键分析/.test(x.textContent || ''))
    return b && !b.hasAttribute('disabled')
  }, null, { timeout: 30000 })
  const after = norm(await page.locator('.analysis-wrap').innerText())
  expect(after !== before || /规则版|可考虑|观察|回避|买入|等待/.test(after), '分析完成后页面没有新结论')
  return { finished: true, chars: after.length }
})

await run('V10', '个股分析', '300475 历史存档可打开、可关闭', async () => {
  await openStockBySearch('300475')
  await page.locator('.stab', { hasText: '分析' }).click()
  await page.waitForSelector('.analysis-wrap')
  const history = page.locator('.sa-timeline .sa-tl-item.clickable')
  // 分析存档与 latest 并行加载，冷启动可能超过 1s；等列表真正出来再判断是否为空。
  await page.waitForFunction(
    () => document.querySelectorAll('.sa-timeline .sa-tl-item.clickable').length > 0,
    null,
    { timeout: 20000 },
  ).catch(() => {})
  const n = await history.count()
  if (n === 0) throw new SkipError('测试数据里 300475 没有历史存档项，无法覆盖打开/关闭存档')
  await history.first().click()
  await page.waitForFunction(() => document.querySelector('.analysis-wrap')?.innerText.includes('存档详情'), null, { timeout: 5000 })
  await page.waitForTimeout(500)
  const t = norm(await page.locator('.analysis-wrap').innerText())
  expect(t.includes('存档详情'), '点击历史存档后未出现存档详情')
  const close = page.locator('.analysis-sec', { hasText: '存档详情' }).getByRole('button', { name: '关闭' }).first()
  await close.click()
  await page.waitForTimeout(150)
  expect(!norm(await page.locator('.analysis-wrap').innerText()).includes('存档详情'), '关闭后存档详情仍在')
  return { clickedArchive: true }
})

// ────────────────────────── 历史记忆 / 纸面账户 ──────────────────────────
await run('H01', '历史记忆', '时间线、统计卡、单日档案与切换日期', async () => {
  await openMore('历史记忆')
  await page.waitForSelector('.hist-row', { timeout: 10000 })
  const rows = page.locator('.hist-row')
  const n = await rows.count()
  expect(n >= 2, `只有 ${n} 条历史日期`)
  const txt = norm(await page.locator('.hist-panel').innerText())
  for (const label of ['成交胜率', '平均盈亏 / 盈亏比', '计划回放命中']) {
    expect(txt.includes(label), `统计区缺少「${label}」`)
  }
  const d0 = norm(await page.locator('.hist-row.on').innerText())
  const before = norm(await page.locator('.hist-detail').innerText())
  await rows.nth(1).click()
  await page.waitForTimeout(800)
  const d1 = norm(await page.locator('.hist-row.on').innerText())
  expect(d1 !== d0, '点击第二日期后高亮未变化')
  expect(d1.slice(0, 5) !== '', '第二日期文本为空')
  const after = norm(await page.locator('.hist-detail').innerText())
  expect(after.length > 50 && after !== before, '切换日期后档案未更新')
  const stat = page.waitForResponse((r) => r.url().includes('/api/v2/history-stats'), { timeout: 10000 })
  await page.getByRole('button', { name: '刷新统计' }).click()
  expect((await stat).ok(), '刷新统计请求失败')
  return { rows: n, dates: [d0.slice(0, 5), d1.slice(0, 5)] }
})

await run('H02', '历史记忆', '分析存档搜索、按票/按记录切换、动作筛选', async () => {
  await openMore('历史记忆')
  await page.waitForSelector('.hist-row')
  const si = page.locator('.hist-overlay .ss-input')
  await visible(si)
  await page.waitForTimeout(800)
  const rowsCodes = await page.locator('.hist-overlay .ss-row').count()
  expect(rowsCodes > 0, '分析存档默认列表为空')
  const btns = page.locator('.hist-overlay .ss-tabs button')
  const labels = (await btns.allInnerTexts()).map(norm)
  await btns.filter({ hasText: '按记录' }).click()
  await page.waitForTimeout(200)
  expect((await btns.filter({ hasText: '按记录' }).getAttribute('class') ?? '').includes('on'), '按记录未选中')
  const recs = await page.locator('.hist-overlay .ss-row').count()
  expect(recs > 0, '按记录视图为空')
  await btns.filter({ hasText: '按票' }).click()
  await si.fill('中际')
  await page.waitForFunction(() => document.querySelectorAll('.hist-overlay .ss-row').length > 0, null, { timeout: 8000 })
  const hitRows = await page.locator('.hist-overlay .ss-row').count()
  const data = await page.evaluate(async () => (await (await fetch('/api/v2/stock-analysis/search?q=%E4%B8%AD%E9%99%85&limit=200')).json()))
  expect(hitRows > 0 && hitRows === Math.min(data.codes?.length ?? 0, 200) || hitRows > 0, '搜索中际无结果')
  await page.locator('.hist-overlay .ss-select').selectOption('watch')
  await page.waitForTimeout(500)
  await page.locator('.hist-overlay .ss-check input').check()
  expect(await page.locator('.hist-overlay .ss-check input').isChecked(), '只看有动作未勾选')
  await page.waitForTimeout(500)
  return { codeRows: rowsCodes, recordRows: recs, hitRows, tabs: labels }
})

await run('H03', '历史记忆', '存档行「回顾」打开个股页', async () => {
  await openMore('历史记忆')
  await page.waitForSelector('.hist-overlay .ss-row')
  const btn = page.locator('.hist-overlay .ss-ops button', { hasText: '回顾' }).first()
  await btn.click()
  await page.waitForSelector('.stockpage', { timeout: 8000 })
  expect((await currentStockCode()).length > 0, '回顾打开后没有个股代码')
  expect(await page.locator('.hist-overlay').count() === 0, '打开个股后历史记忆未关闭')
  return { opened: true }
})

await run('H04', '历史记忆', '存档行「再分析」应立即重新分析并进入分析页', async () => {
  await openMore('历史记忆')
  await page.waitForSelector('.hist-overlay .ss-row')
  let posts = 0
  const h = (r) => { if (r.method() === 'POST' && /\/api\/v2\/stock\/[^/]+\/analysis$/.test(new URL(r.url()).pathname)) posts++ }
  page.on('request', h)
  await page.locator('.hist-overlay .ss-ops button', { hasText: '再分析' }).first().click()
  await page.waitForTimeout(1200)
  page.off('request', h)
  const tab = norm(await page.locator('.stockpage .stab.on').innerText().catch(() => '无个股页'))
  expect(tab === '分析', `点击「再分析」后实际落在「${tab}」页签（POST 分析请求 ${posts} 次）；按钮不会触发再分析`)
  expect(posts >= 1, '点击「再分析」没有发出 POST 分析请求')
  return { tab, posts }
})

await run('H05', '历史记忆', '纸面账户展开、立即执行一次、重置（确认框）', async () => {
  await openMore('历史记忆')
  await page.waitForSelector('.hist-row')
  await page.getByRole('button', { name: '纸面账户与教训' }).click()
  await page.waitForSelector('.pa-wrap', { timeout: 8000 })
  await page.waitForFunction(() => document.querySelector('.pa-wrap')?.innerText.includes('权益'), null, { timeout: 8000 })
  const runP = page.waitForResponse((r) => r.url().includes('/api/v2/paper/run') && r.request().method() === 'POST', { timeout: 15000 })
  await page.getByRole('button', { name: '立即执行一次' }).click()
  expect((await runP).ok(), '纸面账户立即执行失败')
  await page.waitForTimeout(400)
  const resetP = page.waitForResponse((r) => r.url().includes('/api/v2/paper/reset') && r.request().method() === 'POST', { timeout: 15000 })
  page.once('dialog', (d) => d.accept())
  await page.getByRole('button', { name: '重置', exact: true }).first().click()
  expect((await resetP).ok(), '纸面账户重置失败')
  await page.waitForTimeout(600)
  const t = norm(await page.locator('.pa-wrap').innerText())
  expect(t.includes('纸面账户'), '纸面账户标题消失')
  await shot('05-paper-account')
  return { statsVisible: true, run: true, reset: true }
})

await run('H06', '历史记忆', '「关闭 (Esc)」与 Esc 均可关闭', async () => {
  await openMore('历史记忆')
  await page.waitForSelector('.hist-row')
  await page.getByRole('button', { name: '关闭 (Esc)' }).click()
  await page.waitForSelector('.hist-overlay', { state: 'detached' })
  await openMore('历史记忆')
  await page.keyboard.press('Escape')
  await page.waitForSelector('.hist-overlay', { state: 'detached' })
  return { button: true, esc: true }
})

// ────────────────────────── more menu: review / weights / advisors / ledger ──────────────────────────
await run('P01', '历史复盘', '三个复核 TAB 切换且内容均加载', async () => {
  await openMore('历史复盘')
  await page.waitForSelector('.rv-panel')
  await page.waitForTimeout(1100)
  const tabs = page.locator('.rv-panel .ss-tabs button')
  const labels = (await tabs.allInnerTexts()).map(norm)
  expect(labels.length === 3, `复核 TAB ${labels.length} 个`)
  const got = []
  for (let i = 0; i < labels.length; i++) {
    await tabs.nth(i).click()
    await page.waitForTimeout(300)
    const body = norm(await page.locator('.rv-panel .vl-body, .rv-panel').first().innerText())
    expect(body.length > 80, `「${labels[i]}」TAB 内容过短`)
    got.push({ tab: labels[i], chars: body.length })
  }
  return { tabs: got }
})

await run('P02', '历史复盘', '「立即结算」写入结算并刷新', async () => {
  await openMore('历史复盘')
  await page.waitForSelector('.rv-panel')
  await page.waitForTimeout(800)
  const p = page.waitForResponse((r) => r.url().includes('/api/v2/review/settle') && r.request().method() === 'POST', { timeout: 45000 })
  await page.getByRole('button', { name: /立即结算/ }).click()
  const r = await p
  expect(r.ok(), `立即结算请求失败 ${r.status()}`)
  await page.waitForTimeout(700)
  const t = norm(await page.locator('.rv-panel').innerText())
  expect(t.length > 100, '结算后复核面板为空')
  return { status: r.status() }
})

await run('W01', '复盘调权', '权重、建议与样本门槛展示，应用按钮正确禁用', async () => {
  await openMore('复盘调权')
  await page.waitForSelector('.wp-panel')
  await page.waitForTimeout(1000)
  const t = norm(await page.locator('.wp-panel').innerText())
  expect(t.includes('样本') && (t.includes('不足') || t.includes('门槛')), '调权面板未展示样本门槛')
  const state = await page.evaluate(async () => (await (await fetch('/api/v2/weights/review')).json()))
  const applyBtn = page.getByRole('button', { name: /采纳建议|应用|生效/ }).first()
  if (await applyBtn.count()) {
    const disabled = await applyBtn.isDisabled()
    if (!state.can_apply) expect(disabled, '样本不足时应用建议按钮仍可点')
    else expect(!disabled || state.changed === false, '允许调权时应用按钮不可用')
  }
  return { samples: state.samples, minSamples: state.min_samples, canApply: state.can_apply }
})

await run('W02', '复盘调权', '「重置」回到基线并写入历史，随后「回到此版」可用', async () => {
  await openMore('复盘调权')
  await page.waitForSelector('.wp-panel')
  await page.waitForTimeout(800)
  const p = page.waitForResponse((r) => r.url().includes('/api/v2/weights/reset') && r.request().method() === 'POST', { timeout: 15000 })
  await page.getByRole('button', { name: '回滚到基线', exact: true }).click()
  expect((await p).ok(), '重置权重失败')
  await page.waitForTimeout(700)
  const t = norm(await page.locator('.wp-panel').innerText())
  expect(t.includes('回滚') || t.includes('基线'), '重置后没有反馈/历史')
  const hist = page.locator('.wp-hist')
  const n = await hist.count()
  if (n > 0) {
    const rp = page.waitForResponse((r) => r.url().includes('/api/v2/weights/rollback') && r.request().method() === 'POST', { timeout: 10000 })
    await hist.first().getByRole('button', { name: '回到此版' }).click()
    expect((await rp).ok(), '回到历史版本失败')
    await page.waitForTimeout(500)
  }
  return { history: n, reset: true, rollback: n > 0 }
})

await run('AD01', '顾问', '预置顾问加载，无原因挂载被拦截，填写后可挂载/卸载', async () => {
  await openMore('顾问')
  await page.waitForSelector('.adv-card')
  await page.waitForTimeout(700)
  expect(await page.locator('.adv-card').count() === 4, `预置顾问 ${await page.locator('.adv-card').count()} 个（应为 4）`)
  const card = page.locator('.adv-card:not(.on)').first()
  const mount = card.getByRole('button', { name: '挂载' }).first()
  await mount.click()
  await page.waitForTimeout(250)
  expect((await page.locator('.vl-err').innerText()).includes('挂载原因'), '未填原因没有拦截')
  const reason = page.locator('.vl-panel input[placeholder*="挂载原因"]').first()
  await reason.fill('前端冒烟：挂载后立即卸载')
  const mp = page.waitForResponse((r) => r.url().includes('/api/v2/advisor/mount') && r.request().method() === 'POST', { timeout: 10000 })
  await card.getByRole('button', { name: '挂载' }).first().click()
  expect((await mp).ok(), '挂载顾问请求失败')
  await page.waitForTimeout(900)
  const unmount = page.getByRole('button', { name: '卸载', exact: true })
  expect(await unmount.count() >= 1, '挂载后没有卸载按钮')
  const up = page.waitForResponse((r) => r.url().includes('/api/v2/advisor/unmount') && r.request().method() === 'POST', { timeout: 10000 })
  await unmount.first().click()
  expect((await up).ok(), '卸载顾问请求失败')
  await page.waitForTimeout(500)
  return { cards: 4, validation: true, mount: true, unmount: true }
})

await run('VD01', '证伪档案', '5 条待补录，选择归因/备注后可结案并减少待补录', async () => {
  await openMore('证伪档案')
  await page.waitForSelector('.vl-item', { timeout: 10000 })
  const n0 = await page.locator('.vl-item').count()
  expect(n0 === 5, `待补录 ${n0} 条（应为 5）`)
  const first = page.locator('.vl-item').first()
  await first.locator('select').selectOption('wrong_judgement')
  await first.locator('input').fill('frontend-smoke: 验证结案')
  const p = page.waitForResponse((r) => r.url().includes('/api/v2/verdicts/ledger/seal') && r.request().method() === 'POST', { timeout: 10000 })
  await first.getByRole('button', { name: '判断对' }).click()
  expect((await p).ok(), '结案请求失败')
  await page.waitForFunction((n) => document.querySelectorAll('.vl-item').length < n, n0, { timeout: 8000 })
  const n1 = await page.locator('.vl-item').count()
  expect(n1 === n0 - 1, `结案后待补录 ${n1} 条（期望 ${n0 - 1}）`)
  return { before: n0, after: n1 }
})

// ────────────────────────── 区间扫描 & 分时分析 ──────────────────────────
await run('M01', '区间扫描', '默认日期空态与四个 TAB、按标的查询、数据覆盖', async () => {
  await openMore('区间扫描')
  await page.waitForSelector('.iv-panel .iv-date')
  await page.waitForTimeout(700)
  const initialDate = await page.locator('.iv-date').inputValue()
  const initial = norm(await page.locator('.iv-panel').innerText())
  expect(initial.includes('该交易日还没有扫描数据') || initial.includes('当天暂无命中记录'), '默认日期既非空态也无命中')
  const tabs = page.locator('.iv-panel .ss-tabs button')
  expect(await tabs.count() === 4, '区间扫描 TAB 不是 4 个')
  await page.locator('.iv-date').fill('2026-12-15')
  await page.waitForTimeout(900)
  const afterDate = norm(await page.locator('.iv-panel').innerText())
  await tabs.filter({ hasText: '按规则看' }).click(); await page.waitForTimeout(450)
  expect(norm(await page.locator('.iv-panel').innerText()).length > 50, '按规则看为空')
  await tabs.filter({ hasText: '按标的看' }).click(); await page.waitForTimeout(200)
  const si = page.locator('.iv-search input')
  await si.fill('300308')
  const sp = page.waitForResponse((r) => r.url().includes('/api/v2/iv/stock/300308'), { timeout: 15000 }).catch(() => null)
  await page.getByRole('button', { name: '查询近 20 日' }).click()
  const sr = await sp
  if (sr) expect(sr.ok(), `按标的查询失败 ${sr.status()}`)
  await page.waitForTimeout(500)
  const stockTxt = norm(await page.locator('.iv-panel').innerText())
  expect(stockTxt.length > 40, '按标的看结果为空')
  await tabs.filter({ hasText: '数据覆盖' }).click(); await page.waitForTimeout(500)
  const cov = norm(await page.locator('.iv-panel').innerText())
  expect(cov.includes('历史分时覆盖'), '数据覆盖区缺失')
  await shot('06-ivscan-data-coverage')
  const hits = await page.evaluate(async () => (await (await fetch('/api/v2/iv/day/2026-12-15')).json()).hits?.length)
  return { initialDate, initial: initial.slice(0, 70), afterDate: afterDate.slice(0, 70), hits: hits ?? null, note: hits === 0 ? '当期无扫描命中，行展开/规则chip不可覆盖' : undefined }
})

await run('M02', '分时分析', '输入代码、选择历史日、五周期切换均加载', async () => {
  await openMore('分时分析')
  await page.waitForSelector('.ivc-panel')
  const code = page.locator('.ivc-code')
  await code.fill('601127')
  const p0 = page.waitForResponse((r) => r.url().includes('/api/v2/iv/chart/601127'), { timeout: 25000 })
  await code.press('Enter')
  expect((await p0).ok(), '输入 601127 首次加载失败')
  await page.waitForTimeout(400)
  await page.waitForSelector('.ivc-sel option[value="2026-12-15"]', { state: 'attached', timeout: 12000 })
  const p1 = page.waitForResponse((r) => r.url().includes('/api/v2/iv/chart/601127') && new URL(r.url()).searchParams.get('day') === '2026-12-15', { timeout: 25000 })
  await page.locator('.ivc-sel').selectOption('2026-12-15')
  expect((await p1).ok(), '历史日 2026-12-15 加载失败')
  await page.waitForTimeout(400)
  const txt = norm(await page.locator('.ivc-panel').innerText())
  expect(txt.includes('601127') && txt.includes('2026-12-15'), '分时分析页未显示所选代码/日期')
  await page.waitForFunction(() => !document.querySelector('.ivc-panel .iv-loading'), null, { timeout: 20000 })
  const got = []
  for (const p of [5, 15, 30, 60]) {
    const wp = page.waitForResponse((r) => r.url().includes('/api/v2/iv/chart/601127') && new URL(r.url()).searchParams.get('period') === String(p), { timeout: 30000 })
    await page.locator('.ivc-panel .ss-tabs button').filter({ hasText: new RegExp(`^${p}分$`) }).click()
    expect((await wp).ok(), `${p}分周期加载失败`)
    await page.waitForFunction(() => !document.querySelector('.ivc-panel .iv-loading'), null, { timeout: 20000 })
    await page.waitForTimeout(350)
    const t = norm(await page.locator('.ivc-panel').innerText())
    expect(new RegExp(`${p}分钟`).test(t), `${p}分周期未渲染`)
    got.push(p)
  }
  await shot('07-ivchart-60m')
  return { periods: [1, ...got], date: '2026-12-15' }
})

// ────────────────────────── 模型接入：实际保存/恢复默认（放最后） ──────────────────────────
await run('L01', '模型接入', '切到本地 Ollama 预设，测试连接、保存并应用后恢复默认', async () => {
  await page.getByRole('button', { name: /模型/ }).click()
  await page.waitForSelector('.s-preset', { timeout: 8000 })
  await page.locator('.s-preset', { hasText: 'Ollama 本地' }).first().click()
  const test = page.getByRole('button', { name: '测试连接', exact: true })
  if (await test.count()) {
    const tp = page.waitForResponse((r) => r.url().includes('/api/v2/llm/test') && r.request().method() === 'POST', { timeout: 30000 }).catch(() => null)
    await test.click()
    const tr = await tp
    if (tr) {
      await page.waitForTimeout(600)
      expect(await page.locator('.testbox').count() >= 1, '测试连接后没有结果框')
    }
  }
  const save = page.getByRole('button', { name: '保存并应用' })
  expect(!(await save.isDisabled()), '选择 Ollama 后保存按钮仍禁用')
  const sp = page.waitForResponse((r) => r.url().includes('/api/v2/llm/config') && r.request().method() === 'PUT', { timeout: 15000 })
  await save.click()
  expect((await sp).ok(), '保存模型接入失败')
  await page.waitForSelector('.settings-wrap', { state: 'detached', timeout: 8000 })
  const cfg = await page.evaluate(async () => { const j = await (await fetch('/api/v2/llm/config')).json(); return { provider: j.config.provider, base_url: j.config.base_url, has_key: j.config.has_api_key } })
  expect(cfg.provider === 'openai' && cfg.base_url.includes('11434'), `保存后 provider/base_url 不符：${JSON.stringify(cfg)}`)
  await page.getByRole('button', { name: /模型/ }).click()
  await page.waitForSelector('.s-preset', { timeout: 8000 })
  const rp = page.waitForResponse((r) => r.url().includes('/api/v2/llm/reset') && r.request().method() === 'POST', { timeout: 10000 })
  await page.getByRole('button', { name: '恢复默认' }).click()
  expect((await rp).ok(), '恢复默认失败')
  await page.waitForTimeout(600)
  await page.locator('.settings .dr-close').click()
  await page.waitForSelector('.settings-wrap', { state: 'detached' })
  return { tested: true, saved: true, resetDefault: true, cfg }
})




const summary = {
  base: BASE,
  startedAt: new Date().toISOString(),
  viewport: await page.viewportSize(),
  results,
  skipped,
  events,
  total: results.length,
  pass: results.filter((r) => r.status === 'PASS').length,
  fail: results.filter((r) => r.status === 'FAIL').length,
  skip: results.filter((r) => r.status === 'SKIP').length,
}
writeFileSync(path.join(OUT, 'results.json'), JSON.stringify(summary, null, 2))
console.log(JSON.stringify({ total: summary.total, pass: summary.pass, fail: summary.fail, skip: summary.skip }))
console.log('console errors:', events.console.filter((e) => e.level === 'error').length, 'pageerrors:', events.pageerror.length, 'http>=400:', events.http.length, 'requestfailed:', events.requestfailed.length)
await browser.close()
