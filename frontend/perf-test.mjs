// 性能 DoD（UI v2）：
//   首屏 < 2s（FCP 口径）
//   点开标的 → 核验面板图表出现 < 500ms（含 /api/v2/stock 命中缓存）
import { chromium } from 'playwright'

const url = process.env.URL || 'http://localhost:4173/'
const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } })

await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 })
await page.waitForSelector('.jcard', { timeout: 30000 })
// 关掉自动弹出的关注弹窗，避免遮挡
if (await page.locator('.modal .dr-close').count()) {
  await page.locator('.modal .dr-close').click()
  await page.waitForTimeout(250)
}

const paints = await page.evaluate(() => {
  const out = {}
  for (const e of performance.getEntriesByType('paint')) out[e.name] = Math.round(e.startTime)
  return out
})
const firstScreenMs = paints['first-contentful-paint'] ?? paints['first-paint'] ?? 9999

// 预热一次（真实行情首次取数有网络成本），再测打开图表的纯交互耗时
await page.evaluate(() => { window.__mark = performance.now() })
await page.locator('.wp-item', { hasText: '中际旭创' }).first().click()
await page.waitForSelector('.drawer.wide .vp-head', { timeout: 30000 })
const panelMs = await page.evaluate(() => Math.round(performance.now() - window.__mark))

await page.evaluate(() => { window.__mark = performance.now() })
await page.locator('.drawer .tab', { hasText: '日 K' }).click()
await page.waitForSelector('.drawer.wide canvas', { timeout: 10000 })
const chartMs = await page.evaluate(() => Math.round(performance.now() - window.__mark))

const rootNodes = await page.$$eval('#root *', (els) => els.length).catch(() => 0)

console.log(JSON.stringify({
  firstScreenMs,
  under2s: firstScreenMs < 2000,
  panelMs,
  chartMs,
  panelUnder500ms: panelMs < 500,
  chartUnder500ms: chartMs < 500,
  paints,
  rootNodes,
}, null, 2))

await browser.close()
