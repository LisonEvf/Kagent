/**
 * UI 截图脚本：抓取 4 个关键视图，供人工评审。
 * 用法：node scripts/shots.mjs [url]
 * 输出：docs/ui-shots/*.png
 */
import { chromium } from 'playwright'
import { mkdir } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const url = process.argv[2] ?? 'http://localhost:5173/'
const here = dirname(fileURLToPath(import.meta.url))
const out = resolve(here, '../../docs/ui-shots')
await mkdir(out, { recursive: true })

const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 1 })
const errors = []
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
page.on('pageerror', (e) => errors.push(String(e)))

await page.goto(url, { waitUntil: 'networkidle' })
await page.waitForSelector('.jcard', { timeout: 30000 })
await page.waitForTimeout(1200)

// 1) 主视图（含自动弹出的关注弹窗）
await page.screenshot({ path: `${out}/01-overview.png` })

// 关闭弹窗 → 干净的挂起台
const closeBtn = page.locator('.modal .dr-close').first()
if (await closeBtn.count()) await closeBtn.click()
await page.waitForTimeout(400)
await page.screenshot({ path: `${out}/02-deck.png` })

// 2) 证据抽屉
await page.locator('.jbtn.ev').first().click()
await page.waitForTimeout(500)
await page.screenshot({ path: `${out}/03-evidence.png` })
await page.locator('.drawer .dr-close').click()
await page.waitForTimeout(300)

// 3) 核验面板：分时
await page.locator('.wp-item', { hasText: '中际旭创' }).first().click()
await page.waitForSelector('.drawer.wide .vp-head', { timeout: 30000 })
await page.waitForTimeout(2000)
await page.screenshot({ path: `${out}/04-verify-intraday.png` })

// 4) 日K
await page.locator('.drawer .tab', { hasText: '日 K' }).click()
await page.waitForTimeout(900)
await page.screenshot({ path: `${out}/05-verify-daily.png` })

// 5) 筹码分布
await page.locator('.drawer .tab', { hasText: '筹码分布' }).click()
await page.waitForTimeout(700)
await page.screenshot({ path: `${out}/06-verify-chip.png` })
await page.locator('.drawer .dr-close').click()
await page.waitForTimeout(300)

// 6) 关注弹窗（重新打开）
await page.locator('.stage-head .sb-btn.primary').click()
await page.waitForTimeout(2500)
await page.screenshot({ path: `${out}/07-attention.png` })

// 7) 舞台下半：市场脉冲 + 验证清单
await page.locator('.modal .dr-close').click()
await page.waitForTimeout(300)
await page.evaluate(() => {
  const el = document.querySelector('.stage')
  if (el) el.scrollTop = el.scrollHeight
})
await page.waitForTimeout(400)
await page.screenshot({ path: `${out}/08-pulse.png` })

const dims = await page.evaluate(() => ({
  scrollW: document.documentElement.scrollWidth,
  clientW: document.documentElement.clientWidth,
  scrollH: document.documentElement.scrollHeight,
  clientH: document.documentElement.clientHeight,
}))

console.log(JSON.stringify({ out, dims, errors }, null, 2))
await browser.close()
