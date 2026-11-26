// Measure first-screen render time (Phase 4 DoD: 首屏<2s).
import { chromium } from 'playwright'
const url = process.env.URL || 'http://127.0.0.1:4173/'
const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })

await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 })

// First screen = #root fully populated with the S0 status bar + main stage + timeline.
await page.waitForSelector('.statusbar', { timeout: 15000 })
await page.waitForSelector('.mainstage', { timeout: 15000 })
await page.waitForSelector('.timeline', { timeout: 15000 })

const rootCount = await page.$$eval('#root *', (els) => els.length).catch(() => 0)
// performance.now() in the page is time-since-navigation-start; first-screen render time.
const firstScreenMs = await page.evaluate(() => Math.round(performance.now()))

console.log(JSON.stringify({ firstScreenMs, under2s: firstScreenMs < 2000, rootDomNodes: rootCount }, null, 2))
await browser.close()
