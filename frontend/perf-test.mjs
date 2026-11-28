// Performance DoD smoke test (Phase 4/5):
//   Phase 4 DoD: 首屏 < 2s  (first-paint / last-contentful-paint)
//   Phase 5 DoD: 点击标的 500ms 内打开图表 (click chip -> verify-panel canvas)
import { chromium } from 'playwright'

const url = process.env.URL || 'http://localhost:4173/'
const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })

const consoleWarnings = []
page.on('console', (m) => { if (m.type() === 'warning') consoleWarnings.push(m.text()) })

await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 })

// --- Phase 4 DoD: 首屏 < 2s ---
const paints = await page.evaluate(() => {
  const e = performance.getEntriesByType('paint').reduce((a, x) => { a[x.name] = x.startTime; return a }, {})
  return e
})
await page.waitForSelector('.card', { timeout: 15000 })

// --- Phase 5 DoD: 点击标的 500ms 内打开图表 ---
// Inject a marker, click a chip, then poll for the canvas and report delta.
await page.evaluate(() => { window.__mark = performance.now() })
await page.locator('.watch-item').first().click()
const chartOpenMs = await page.evaluate(async () => {
  const start = window.__mark
  const deadline = start + 5000
  while (performance.now() < deadline) {
    const c = document.querySelector('.verify-panel canvas, canvas.annotation')
    if (c) return Math.round(performance.now() - start)
    await new Promise((r) => setTimeout(r, 10))
  }
  return -1
})

console.log(JSON.stringify({
  phase4_firstScreen: paints,
  phase4_firstScreenUnder2s: (paints['first-paint'] ?? 9999) < 2000,
  phase4_cardRendered: true,
  phase5_chartOpenMs: chartOpenMs,
  phase5_chartOpenUnder500ms: chartOpenMs >= 0 && chartOpenMs < 500,
  consoleWarnings,
}, null, 2))
await browser.close()
