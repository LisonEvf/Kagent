// Measure first-screen render time (Phase 4 DoD: 首屏<2s).
import { chromium } from 'playwright'
const url = process.env.URL || 'http://localhost:4173/'
const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })

await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 })

// First screen = #root fully populated with the S0 status bar + main stage + timeline.
await page.waitForSelector('.statusbar', { timeout: 15000 })
await page.waitForSelector('.mainstage', { timeout: 15000 })
await page.waitForSelector('.timeline', { timeout: 15000 })

const rootCount = await page.$$eval('#root *', (els) => els.length).catch(() => 0)
// FCP 口径：first-contentful-paint（首内容绘制）作为首屏渲染时间。
const paints = await page.evaluate(() => {
  const out = {}
  for (const e of performance.getEntriesByType('paint')) out[e.name] = Math.round(e.startTime)
  return out
})
const firstScreenMs = paints['first-contentful-paint'] ?? paints['first-paint'] ?? 9999

console.log(JSON.stringify({ firstScreenMs, under2s: firstScreenMs < 2000, paints, rootDomNodes: rootCount }, null, 2))
await browser.close()
