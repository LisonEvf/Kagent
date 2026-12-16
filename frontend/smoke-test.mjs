// UI 冒烟测试：构建产物 + 真实后端。只检查当前看板的主路径，不写死判断条数。
// 用法：npm run build && npm run preview（默认 4173），然后 npm run smoke
import { chromium } from 'playwright'

const url = process.env.URL || 'http://localhost:4173/'
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } })
const errors = []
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

// 从时间轴点「收盘复盘」得到的报表是稳定的盘后视图。
await page.locator('.tl3', { hasText: '15:00' }).click()
await page.waitForSelector('.rvrep', { timeout: 10000 })
await page.waitForTimeout(500)
await page.mouse.move(4, 900)

const title = await page.title()
const reportDate = await page.locator('.rv-date').innerText()
const timelineNodes = await page.locator('.timeline3 .tl3').count()
const tiles = await page.locator('.rv-tile').count()
const claims = await page.locator('.rv-claim').count()
const railJudgements = await page.locator('.jr-item').count()
const activeClaimsAtStart = await page.locator('.rv-claim.open').count()

// 复盘结论：首条默认展开，可收起再展开。
const firstClaim = page.locator('.rv-claim-main').first()
const expandedAtStart = await firstClaim.getAttribute('aria-expanded')
await firstClaim.click()
await page.waitForTimeout(150)
const collapsedAfterClick = await firstClaim.getAttribute('aria-expanded')
await firstClaim.click()
await page.waitForTimeout(150)
const expandedAgain = await firstClaim.getAttribute('aria-expanded')

// 证据链抽屉。
await page.getByRole('button', { name: /查看证据链/ }).first().click()
await page.waitForSelector('.drawer .ev-table', { timeout: 10000 })
const evidenceRows = await page.locator('.drawer .ev-table tbody tr').count()
const evidenceTabs = await page.locator('.drawer .tab').count()
await page.locator('.drawer .dr-close').click()
await page.waitForTimeout(200)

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
await page.locator('.watchpool3 .watchpool-line .wrow:not(.wrow-more)').first().click()
await page.waitForSelector('.stockpage', { timeout: 10000 })
await page.waitForTimeout(300)
await page.locator('.back-btn').click()
await page.waitForSelector('.rvrep', { timeout: 10000 })

// 搜索与告警历史浮层。
await page.getByRole('button', { name: '搜索标的' }).click()
await page.waitForSelector('.searchwrap')
await page.locator('.searchbar input').fill('中际')
await page.waitForTimeout(250)
const searchHits = await page.locator('.searchwrap .hit').count()
await page.keyboard.press('Escape')
await page.waitForTimeout(200)
await page.getByRole('button', { name: /实时告警/ }).click()
await page.waitForSelector('.vl-overlay')
await page.waitForSelector('.vl-overlay .ah-row', { timeout: 5000 })
const alertRows = await page.locator('.vl-overlay .ah-row').count()
await page.getByRole('button', { name: /关闭 \(Esc\)/ }).click()
await page.waitForTimeout(150)

// 模型设置。
await page.locator('button[title="模型接入（Ctrl+,）"]').click()
await page.waitForSelector('.settings', { timeout: 10000 })
await page.waitForSelector('.s-preset', { timeout: 10000 })
const settingsPresets = await page.locator('.s-preset').count()
await page.locator('.settings .dr-close').click()
await page.waitForTimeout(150)

await browser.close()

const report = {
  title,
  reportDate,
  timelineNodes,
  tiles,
  claims,
  railJudgements,
  activeClaimsAtStart,
  expandedAtStart,
  collapsedAfterClick,
  expandedAgain,
  evidenceRows,
  evidenceTabs,
  messages,
  riskMessages,
  railSelected,
  searchHits,
  alertRows,
  settingsPresets,
  errors,
  ok:
    timelineNodes === 7 &&
    tiles === 6 &&
    claims >= 3 &&
    railJudgements === claims &&
    activeClaimsAtStart === 1 &&
    expandedAtStart === 'true' &&
    collapsedAfterClick === 'false' &&
    expandedAgain === 'true' &&
    evidenceRows >= 3 &&
    evidenceTabs === 5 &&
    messages >= 1 &&
    riskMessages >= 1 &&
    railSelected === 'true' &&
    searchHits >= 1 &&
    alertRows >= 1 &&
    settingsPresets >= 8 &&
    errors.length === 0,
}
console.log(JSON.stringify(report, null, 2))
process.exit(report.ok ? 0 : 1)
