/**
 * 窄屏交互回归（1366）：MCP 浏览器窗口没法缩，这里用 Playwright 精确量宽度。
 *
 * 检查项：
 *   1. 看板模式四栏宽度 + 顶栏不裁切；
 *   2. 进个股模式后判断条自动折叠到 44px（用户确认的行为）；
 *   3. 个股主图实际宽度 ≥ 480（折叠判断条换来的宽度确实用上了）；
 *   4. Esc 回到看板，判断条恢复。
 */
import { chromium } from 'playwright'

const url = process.argv[2] ?? 'http://localhost:5199/'
const b = await chromium.launch()
const p = await b.newPage({ viewport: { width: 1366, height: 768 } })
const errs = []
p.on('pageerror', (e) => errs.push(String(e)))

const box = (sel) =>
  p.evaluate((s) => {
    const e = document.querySelector(s)
    if (!e) return null
    const r = e.getBoundingClientRect()
    return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]
  }, sel)

await p.goto(url, { waitUntil: 'networkidle' })
await p.waitForTimeout(3500)
await p.keyboard.press('Escape')
await p.waitForTimeout(600)

const board = {
  cols: await p.evaluate(() => getComputedStyle(document.querySelector('.board3')).gridTemplateColumns),
  barOverflow: await p.evaluate(() => {
    const b = document.querySelector('.topline')
    return b.scrollWidth - b.clientWidth
  }),
  stage: await box('.stage3'),
  judge: await box('.rail-judge'),
}

await p.locator('.wrow').nth(5).click()
await p.waitForTimeout(2500)
const stock = {
  cols: await p.evaluate(() => getComputedStyle(document.querySelector('.board3')).gridTemplateColumns),
  judge: await box('.rail-judge'),
  main: await box('.stock-main'),
  intraday: await box('.intraday'),
  chipRail: await box('.chip-rail'),
}
await p.screenshot({ path: 'docs/ui-shots/mcp-1366-stock.png' })

await p.keyboard.press('Escape')
await p.waitForTimeout(900)
const back = {
  hasStock: await p.evaluate(() => !!document.querySelector('.stock-head')),
  cols: await p.evaluate(() => getComputedStyle(document.querySelector('.board3')).gridTemplateColumns),
}
await p.screenshot({ path: 'docs/ui-shots/mcp-1366-board.png' })

console.log(JSON.stringify({ board, stock, back, errs }, null, 1))
await b.close()