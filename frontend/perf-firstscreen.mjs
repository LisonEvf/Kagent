// 首屏渲染时间（UI v2，FCP 口径，DoD < 2s）。
import { chromium } from 'playwright'

const url = process.env.URL || 'http://localhost:4173/'
const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } })

await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 })
await page.waitForSelector('.statusbar', { timeout: 15000 })
await page.waitForSelector('.jcard', { timeout: 30000 })
await page.waitForSelector('.timeline', { timeout: 15000 })

const rootCount = await page.$$eval('#root *', (els) => els.length).catch(() => 0)
const paints = await page.evaluate(() => {
  const out = {}
  for (const e of performance.getEntriesByType('paint')) out[e.name] = Math.round(e.startTime)
  return out
})
const firstScreenMs = paints['first-contentful-paint'] ?? paints['first-paint'] ?? 9999
const bootstrapMs = await page.evaluate(() => {
  const e = performance.getEntriesByType('resource').find((r) => r.name.includes('/api/v2/bootstrap'))
  return e ? Math.round(e.duration) : null
})

console.log(JSON.stringify({
  firstScreenMs,
  under2s: firstScreenMs < 2000,
  bootstrapMs,
  paints,
  rootDomNodes: rootCount,
}, null, 2))
await browser.close()
