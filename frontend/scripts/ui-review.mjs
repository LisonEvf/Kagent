/**
 * UI 改版前后对比：截图 + 可量化指标。
 *
 * 用法：node scripts/ui-review.mjs <label> [url]
 * 输出：var/ui-review/<label>-<width>.png + <label>.json
 *
 * 依赖：vite dev server（默认 5173）、真实 Chrome。
 */
import { chromium } from 'playwright'
import { mkdir, writeFile } from 'node:fs/promises'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const label = process.argv[2] ?? 'shot'
const url = process.argv[3] ?? 'http://localhost:5173/'
const outDir = resolve(here, '../../var/ui-review')
await mkdir(outDir, { recursive: true })

const CHROME = process.env.CHROME_PATH ?? 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const SIZES = [
  { w: 1920, h: 1080, tag: '1920' },
  { w: 1440, h: 900, tag: '1440' },
  { w: 1366, h: 768, tag: '1366' },
]

const browser = await chromium.launch({ executablePath: CHROME, headless: true })
const results = []

for (const size of SIZES) {
  const page = await browser.newPage({ viewport: { width: size.w, height: size.h }, deviceScaleFactor: 1 })
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 }).catch(() => {})
  await page.waitForSelector('.app3', { timeout: 20000 }).catch(() => {})
  await page.waitForTimeout(2200)
  // 自动弹出的「关注标的」弹窗不属于看板本体，关掉再量。
  const close = page.locator('.modal .dr-close').first()
  if (await close.count()) {
    await close.click().catch(() => {})
    await page.waitForTimeout(500)
  }

  // 鼠标停在弹窗关闭按钮上，弹窗一关就落到判断条上触发悬浮卡；挪走再截。
  await page.mouse.move(2, Math.round(size.h * 0.75))
  await page.waitForTimeout(400)
  await page.screenshot({ path: resolve(outDir, `${label}-${size.tag}.png`) })

  const m = await page.evaluate(() => {
    const q = (s) => document.querySelector(s)
    const rect = (s) => {
      const e = q(s)
      if (!e) return null
      const r = e.getBoundingClientRect()
      return { top: Math.round(r.top), h: Math.round(r.height), w: Math.round(r.width) }
    }
    const leafText = [...document.querySelectorAll('.app3 *')].filter(
      (el) => el.childNodes.length && [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()),
    )
    const fs = {}
    for (const el of leafText) {
      const k = getComputedStyle(el).fontSize
      fs[k] = (fs[k] ?? 0) + 1
    }
    const parse = (v) => Number.parseFloat(v) || 0
    const small = leafText.filter((el) => {
      const r = el.getBoundingClientRect()
      return r.width > 0 && r.height > 0 && parse(getComputedStyle(el).fontSize) < 11
    }).length
    const visible = leafText.filter((el) => {
      const r = el.getBoundingClientRect()
      return r.width > 0 && r.height > 0
    }).length
    const bar = q('.topline')
    const clips = [...document.querySelectorAll('.topline *, .tl3, .tl3 *, .stancebar *, .focusbar3 *')].filter((el) => {
      const r = el.getBoundingClientRect()
      return r.width > 0 && r.height > 0 && (el.scrollWidth - el.clientWidth > 2 || el.scrollHeight - el.clientHeight > 2) &&
        getComputedStyle(el).overflow !== 'visible'
    }).length
    return {
      fontSizes: fs,
      smallUnder11: `${small}/${visible}`,
      bands: {
        topline: rect('.topline'),
        posstrip: rect('.posstrip'),
        stancebar: rect('.stancebar'),
        timeline3: rect('.timeline3'),
        board: rect('.board3'),
      },
      barOverflowX: bar ? bar.scrollWidth - bar.clientWidth : null,
      docOverflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      docOverflowY: document.documentElement.scrollHeight - document.documentElement.clientHeight,
      cols: q('.board3') ? getComputedStyle(q('.board3')).gridTemplateColumns : null,
      clippedChromeEls: clips,
      bodyBg: getComputedStyle(document.body).backgroundColor,
      accent: getComputedStyle(document.documentElement).getPropertyValue('--accent').trim(),
    }
  })
  results.push({ viewport: `${size.w}x${size.h}`, ...m, errors })
  await page.close()
}

await writeFile(resolve(outDir, `${label}.json`), JSON.stringify(results, null, 2), 'utf8')
for (const r of results) {
  console.log(`\n== ${r.viewport} ==  small<11: ${r.smallUnder11}  barOverflow: ${r.barOverflowX}  docX: ${r.docOverflowX}  clipped: ${r.clippedChromeEls}`)
  console.log('bands:', JSON.stringify(r.bands))
  console.log('fonts:', JSON.stringify(r.fontSizes))
  if (r.errors.length) console.log('errors:', r.errors)
}
await browser.close()
