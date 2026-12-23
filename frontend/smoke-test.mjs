// UI 冒烟测试：构建产物 + 真实后端。
// 信息层级（docs/UI_CONCLUSION_FIRST_PLAN.md）变更后重写：
//   - 今日复盘结论：.cfl-row（按验证状态分组，默认全收起）
//   - 右栏整体判断：.jr-item（轻量索引）
//   - 证据：hover / focus 摘要 .ev-pop；点击行/Enter 开 EvidenceDrawer；点「摘要」pin
// 用法：npm run build && npm run preview（默认 4173），然后 npm run smoke
import { chromium } from 'playwright'

const url = process.env.URL || 'http://localhost:4173/'
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } })
const errors = []
const groupRank = { confirmed: 0, pending: 1, falsified: 2 }
page.on('pageerror', (e) => errors.push(`PAGEERROR: ${e.message}`))
page.on('console', (msg) => { if (msg.type() === 'error') errors.push(`CONSOLE.ERROR: ${msg.text()}`) })
page.on('response', (res) => { if (res.status() >= 500) errors.push(`HTTP${res.status()}: ${res.url()}`) })

await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 })
await page.waitForSelector('.app3', { timeout: 30000 })
await page.waitForTimeout(2000)

// 首次打开会自动弹出关注弹窗；先收起，避免遮挡后续操作。
const autoModal = await page.locator('.modal .dr-close').count()
if (autoModal) {
  await page.locator('.modal .dr-close').first().click()
  await page.waitForTimeout(250)
}

// 当前是盘后（offhours）：默认渲染复盘报告。若在回看态，先返回实时。
const backLive = page.getByRole('button', { name: '返回实时' })
if (await backLive.count()) {
  await backLive.click()
  await page.waitForTimeout(500)
}
await page.waitForSelector('.rvrep', { timeout: 15000 }).catch(() => {})
if (!(await page.locator('.rvrep').count())) {
  console.error('[smoke] 需要盘后（offhours）复盘视图；当前不是盘后，或后端/回看状态未返回 ReviewReport。')
  await browser.close()
  process.exit(2)
}
await page.waitForTimeout(500)
await page.mouse.move(4, 990)
await page.waitForTimeout(250)

const title = await page.title()
const reportDate = await page.locator('.rv-date').innerText()
const timelineNodes = await page.locator('.timeline3 .tl3').count()
const tiles = await page.locator('.rv-tile').count()
const claims = await page.locator('.cfl-row').count()
const railJudgements = await page.locator('.jr-item').count()
const falsifiedClaims = await page.locator('.cfl-group.falsified .cfl-row').count()
const groups = await page.evaluate(() => [...document.querySelectorAll('.cfl-group')].map((g) => ({
  group: g.className.replace('cfl-group', '').trim(),
  count: g.querySelectorAll('.cfl-row').length,
})))
const actionWords = await page.locator('.cfl-act').count()
const evidentsAtStart = await page.locator('.cf-fold-body').count()
const oldDoubleStatus = await page.evaluate(() => document.body.innerText.replace(/\s+/g, ' ').includes('已采信 已采信'))
const oldTilesAbsent = await page.locator('.rv-tiles').count()

// hover → 只读摘要（role=tooltip）；移开消失。
const firstRow = page.locator('.cfl-row').first()
await firstRow.hover()
await page.waitForTimeout(280)
const hoverPop = await page.locator('.ev-pop[role="tooltip"]').count()
const hoverPopText = hoverPop ? (await page.locator('.ev-pop').innerText()).slice(0, 120) : ''
await page.mouse.move(4, 990)
await page.waitForTimeout(220)
const hoverClosed = await page.locator('.ev-pop').count()

// 点「摘要」→ pin（role=region，aria-expanded=true）；Esc → 关闭并回焦 pin，不因 focus 重开。
const pinBtn = firstRow.locator('.cfl-pin')
await pinBtn.click()
await page.waitForTimeout(280)
const pinPop = await page.locator('.ev-pop[role="region"]').count()
const pinExpanded = await pinBtn.getAttribute('aria-expanded')
await page.keyboard.press('Escape')
await page.waitForTimeout(300)
const pinClosed = await page.locator('.ev-pop').count()
const pinFocus = await page.evaluate(() => document.activeElement?.className || '')

// 点击行 → EvidenceDrawer；关闭后不自动重开摘要。
await firstRow.locator('.cfl-main').click()
await page.waitForSelector('.drawer .ev-table', { timeout: 10000 })
const evidenceRows = await page.locator('.drawer .ev-table tbody tr').count()
const evidenceTabs = await page.locator('.drawer .tab').count()
const drawerWithPop = await page.locator('.ev-pop').count()
await page.locator('.drawer .dr-close').click()
await page.waitForTimeout(400)
const drawerClosed = await page.locator('.drawer').count()
const noPopAfterDrawer = await page.locator('.ev-pop').count()
await page.mouse.move(4, 990)
await page.waitForTimeout(150)

// 证据默认折叠：优先点分钟时间线；若当天未生成，退到任意一个可用折叠按钮。
const mnrSum = page.locator('.cf-fold.mnr button.cf-fold-sum')
const minuteAvailable = (await mnrSum.count()) > 0
if (minuteAvailable) await mnrSum.click()
else await page.locator('button.cf-fold-sum').first().click()
await page.waitForTimeout(500)
const evidentsAfterOpen = await page.locator('.cf-fold-body').count()
await page.evaluate(() => { const el = document.querySelector('.focusbody3'); if (el) el.scrollTop = 0 })
await page.waitForTimeout(250)

// 右侧洞察栏：整体判断 / 团队讨论标签切换、筛选。
await page.getByRole('tab', { name: /团队讨论/ }).click()
await page.waitForSelector('.rail-insight .msg', { timeout: 10000 })
const messages = await page.locator('.rail-insight .msg').count()
await page.getByRole('button', { name: '仅风控' }).click()
await page.waitForTimeout(150)
const riskMessages = await page.locator('.rail-insight .msg').count()
await page.getByRole('tab', { name: /整体判断/ }).click()
await page.waitForTimeout(150)
const railSelected = await page.getByRole('tab', { name: /整体判断/ }).getAttribute('aria-selected')

// 观察池 → 个股原位视图 → 返回。
const memberRow = page.locator('.watchpool3 .watchpool-line .wrow:not(.wrow-more)')
if ((await memberRow.count()) === 0) {
  // 默认“只看线内龙头”在某些交易日可能没有任何命中；展开全部成员再点。
  await page.locator('.wp-toggle').click()
  await page.waitForTimeout(200)
}
await memberRow.first().click()
await page.waitForSelector('.stockpage', { timeout: 10000 })
await page.waitForTimeout(300)
await page.locator('.back-btn').click()
await page.waitForSelector('.rvrep', { timeout: 10000 })

// 搜索与告警历史浮层。
await page.getByRole('button', { name: '搜索标的' }).click()
await page.waitForSelector('.searchwrap')
await page.locator('.searchbar input').fill('中际')
await page.waitForTimeout(900)
const searchHits = await page.locator('.searchwrap .hit').count()
await page.keyboard.press('Escape')
await page.waitForTimeout(200)
await page.getByRole('button', { name: /实时告警/ }).click()
await page.waitForSelector('.vl-overlay')
await page.waitForSelector('.vl-overlay .ah-row', { timeout: 5000 })
const alertRows = await page.locator('.vl-overlay .ah-row').count()
await page.getByRole('button', { name: /关闭 \(Esc\)/ }).click()
await page.waitForTimeout(150)

// 前端不再提供模型接入入口：模型 / 上游由云端多源中转决定。
const modelSettingsButtons = await page.locator('button[title*="模型接入"], .settings-wrap').count()

await browser.close()

const report = {
  title,
  reportDate,
  timelineNodes,
  tiles,
  claims,
  railJudgements,
  falsifiedClaims,
  groups,
  actionWords,
  minuteAvailable,
  evidentsAtStart,
  evidentsAfterOpen,
  oldDoubleStatus,
  oldTilesAbsent,
  hoverPop,
  hoverPopText,
  hoverClosed,
  pinPop,
  pinExpanded,
  pinClosed,
  pinFocus,
  evidenceRows,
  evidenceTabs,
  drawerWithPop,
  drawerClosed,
  noPopAfterDrawer,
  messages,
  riskMessages,
  railSelected,
  searchHits,
  alertRows,
  modelSettingsButtons,
  errors,
  ok:
    timelineNodes === 7 &&
    tiles === 0 &&
    oldTilesAbsent === 0 &&
    claims >= 3 &&
    railJudgements === claims &&
    groups.length >= 1 &&
    groups[0].group === 'confirmed' &&
    groups.every((g, i) => i === 0 || groupRank[groups[i - 1].group] <= groupRank[g.group]) &&
    actionWords === claims - falsifiedClaims &&
    evidentsAtStart === 0 &&
    evidentsAfterOpen >= 1 &&
    oldDoubleStatus === false &&
    hoverPop === 1 &&
    hoverPopText.includes('证据分') &&
    hoverClosed === 0 &&
    pinPop === 1 &&
    pinExpanded === 'true' &&
    pinClosed === 0 &&
    pinFocus.includes('cfl-pin') &&
    evidenceRows >= 3 &&
    evidenceTabs === 5 &&
    drawerWithPop === 0 &&
    drawerClosed === 0 &&
    noPopAfterDrawer === 0 &&
    messages >= 1 &&
    riskMessages >= 1 &&
    railSelected === 'true' &&
    searchHits >= 1 &&
    alertRows >= 1 &&
    modelSettingsButtons === 0 &&
    errors.length === 0,
}
console.log(JSON.stringify(report, null, 2))
process.exit(report.ok ? 0 : 1)
