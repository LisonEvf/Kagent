// UI v2 冒烟测试：构建产物 + 真实后端，检查关键视图可渲染、无控制台错误。
// 用法：npm run build && npm run preview（默认 4173），然后 node smoke-test.mjs
import { chromium } from 'playwright'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const url = process.env.URL || 'http://localhost:4173/'
const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } })

const errors = []
page.on('pageerror', (e) => errors.push(`PAGEERROR: ${e.message}`))
page.on('console', (msg) => { if (msg.type() === 'error') errors.push(`CONSOLE.ERROR: ${msg.text()}`) })
page.on('response', (res) => { if (res.status() >= 500) errors.push(`HTTP${res.status()}: ${res.url()}`) })

await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 })
await page.waitForSelector('.jcard', { timeout: 30000 })
await page.waitForTimeout(1200)

const title = await page.title()
const cards = await page.locator('.jcard').count()
const suspended = await page.locator('.jstatus.SUSPENDED').count()
const timelineNodes = await page.locator('.tl-node').count()
const messages = await page.locator('.msg').count()
const alerts = await page.locator('.stage-head .sb-btn.primary').innerText().catch(() => '')
const actionWindows = await page.locator('.awin').count()
const actionPlans = await page.locator('.plan').count()
const actionGaps = await page.locator('.action-gaps span').count()
const modalAuto = await page.locator('.modal').count()

// 自动弹出的关注弹窗先收起，后面单独验证它
if (modalAuto) {
  await page.locator('.modal .dr-close').click()
  await page.waitForTimeout(300)
}

// 证据抽屉
await page.locator('.jbtn.ev').first().click()
await page.waitForSelector('.drawer .ev-table', { timeout: 10000 })
const evidenceRows = await page.locator('.drawer .ev-table tbody tr').count()
const tabs = await page.locator('.drawer .tab').count()
await page.locator('.drawer .dr-close').click()
await page.waitForTimeout(300)

// 核验面板（K 线 / 分时 / 筹码）：点第一只「非指数」标的（持仓/龙头会变，不写死名字）
const items = page.locator('.wp-item')
const indexNames = ['上证指数', '深证成指', '创业板指', '科创50', '中证1000', '上证50']
let opened = false
for (let i = 0; i < Math.min(await items.count(), 24); i++) {
  const text = (await items.nth(i).innerText()).replace(/\s+/g, ' ')
  if (indexNames.some((n) => text.includes(n))) continue
  await items.nth(i).click()
  try {
    await page.waitForSelector('.drawer.wide .vp-head', { timeout: 4000 })
    opened = true
    break
  } catch {
    await page.keyboard.press('Escape')
  }
}
if (!opened) throw new Error('无法打开核验面板：观察池里没有可点击的个股')
const hasCanvas = await page.locator('.drawer.wide canvas').count()
const tabsCount = await page.locator('.drawer.wide .tab').count()
await page.locator('.drawer .tab', { hasText: '筹码分布' }).click()
await page.waitForTimeout(600)
const chipSvg = await page.locator('.drawer.wide svg').count()

// 关掉核验面板，避免遮挡状态条
await page.locator('.drawer .dr-close').click()
await page.waitForTimeout(300)

// 模型接入弹窗（UI 换 LLM）
await page.locator('.statusbar .sb-chip', { hasText: '叙述' }).click()
await page.waitForSelector('.settings', { timeout: 10000 })
await page.waitForSelector('.s-preset', { timeout: 10000 })
const presets = await page.locator('.s-preset').count()
const hasTestBtn = await page.locator('.s-foot .sb-btn', { hasText: '测试连接' }).count()
const hasSaveBtn = await page.locator('.s-foot .sb-btn.primary').count()
await page.locator('.settings .dr-close').click()
await page.waitForTimeout(200)

await page.screenshot({ path: join(tmpdir(), 'kagent-smoke-v2.png') })
await browser.close()

const report = {
  title,
  cards,
  suspended,
  timelineNodes,
  messages,
  alertsText: alerts,
  modalAuto,
  evidenceRows,
  evidenceTabs: tabs,
  verifyTabs: tabsCount,
  verifyCanvas: hasCanvas,
  chipSvg,
  settingsPresets: presets,
  settingsButtons: hasTestBtn + hasSaveBtn,
  actionWindows,
  actionPlans,
  actionGaps,
  errors,
  ok:
    // 判断卡数量由规则引擎按当日数据生成（4~6 张），不写死 4
    cards >= 3 && suspended === cards && timelineNodes === 8 && messages >= 8 &&
    evidenceRows >= 3 && tabs === 4 && tabsCount === 3 && hasCanvas > 0 &&
    chipSvg > 0 && presets >= 8 && hasTestBtn === 1 && hasSaveBtn === 1 &&
    actionWindows === 5 && actionPlans >= 1 && actionGaps >= 1 &&
    errors.length === 0,
}
console.log(JSON.stringify(report, null, 2))
process.exit(report.ok ? 0 : 1)
