// Smoke test: load the built app headlessly, capture console errors + network failures, screenshot.
import { chromium } from 'playwright'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const url = process.env.URL || 'http://localhost:4173/'

const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })

const errors = []
page.on('pageerror', (e) => errors.push(`PAGEERROR: ${e.message}`))
page.on('console', (msg) => {
  if (msg.type() === 'error') errors.push(`CONSOLE.ERROR: ${msg.text()}`)
})
page.on('requestfailed', (req) => errors.push(`NETFAIL: ${req.url()} ${req.failure()?.errorText}`))
page.on('response', (res) => {
  if (res.status() >= 500) errors.push(`HTTP${res.status()}: ${res.url()}`)
})

await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 })
// The demo SSE plays over ~14s; give it time to render multiple phases/messages.
await page.waitForTimeout(16000)

const title = await page.title()
const root = await page.$('#root')
const rootChildCount = root ? await root.$$eval('*', (els) => els.length) : 0
const phaseText = await page.locator('.phase').first().innerText().catch(() => '(none)')
const cards = await page.locator('.card').count()
const timelineNodes = await page.locator('.tl-node').count()
const msgs = await page.locator('.disc-msg, [class*="disc"]').count()

await page.screenshot({ path: join(tmpdir(), 'kagent-smoke.png'), fullPage: true })
await browser.close()

console.log(JSON.stringify({
  title,
  rootMounted: !!root,
  rootChildCount,
  phaseText,
  cardCount: cards,
  timelineNodeCount: timelineNodes,
  messageCount: msgs,
  errorCount: errors.length,
  errors,
}, null, 2))
