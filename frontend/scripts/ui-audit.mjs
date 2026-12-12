/**
 * UI 结构审计：在真实浏览器里量一遍「桌面端逻辑性」的可测指标。
 *
 * 用法：node scripts/ui-audit.mjs [url]
 *
 * 只看结构性事实（不是审美判断），每条都能量化复测：
 *   1. 首屏浪费：内容结束位置以下留白高度 / 内容区高度
 *   2. 控件密度：顶栏可视区里能放下的控件 vs 实际控件总数（放不下就是溢出隐藏）
 *   3. 横向溢出：document.scrollWidth > clientWidth
 *   4. 最小命中区域：< 24px 的可点击元素数（桌面端误点）
 *   5. 字号过小：< 11px 的正文元素占比（可读性）
 *   6. 标题重复：同一屏出现「判断挂起台」的次数
 *   7. 目标尺寸：在 1280 / 1366 / 1440 / 1600 / 1920 / 2560 下逐档量
 *
 * 输出：docs/ui-audit.json + 控制台表格
 */
import { chromium } from 'playwright'
import { mkdir, writeFile } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const url = process.argv[2] ?? 'http://localhost:5199/'
const here = dirname(fileURLToPath(import.meta.url))
const outDir = resolve(here, '../../docs')
await mkdir(outDir, { recursive: true })

const SIZES = [
  { w: 1280, h: 720, tag: '720p' },
  { w: 1366, h: 768, tag: 'laptop' },
  { w: 1440, h: 900, tag: 'macbook' },
  { w: 1536, h: 864, tag: 'win125' },
  { w: 1600, h: 900, tag: 'fhd' },
  { w: 1920, h: 1080, tag: 'fhd1080' },
  { w: 2560, h: 1440, tag: 'qhd' },
]

const browser = await chromium.launch()
const results = []

for (const size of SIZES) {
  const page = await browser.newPage({
    viewport: { width: size.w, height: size.h },
    deviceScaleFactor: 1,
  })
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.goto(url, { waitUntil: 'networkidle' })
  await page.waitForSelector('.jcard, .jk3', { timeout: 30000 })
  // 关掉自动弹出的关注弹窗，保证量的是主界面
  const close = page.locator('.modal .dr-close').first()
  if (await close.count()) { await close.click().catch(() => {}) }
  await page.waitForTimeout(600)

  const m = await page.evaluate(() => {
    const px = (v) => Number.parseFloat(v) || 0
    const stage = document.querySelector('.stage3') || document.querySelector('.stage')
    const bar = document.querySelector('.statusbar, .topline')
    const body = document.querySelector('.board3') || document.querySelector('.body')
    const rect = (el) => (el ? el.getBoundingClientRect() : null)

    // 1) 首屏浪费：最后一个 cs 区块底部 → stage 可视底部
    let blank = null
    if (stage) {
      const sr = stage.getBoundingClientRect()
      const kids = [...stage.children]
      const last = kids.length ? kids[kids.length - 1].getBoundingClientRect() : null
      const contentBottom = last ? last.bottom : sr.top
      blank = Math.max(0, Math.round(sr.bottom - contentBottom))
    }

    // 2) 顶栏控件放不下（scrollWidth > clientWidth = 被裁掉/要横滚）
    const barOverflow = bar ? bar.scrollWidth - bar.clientWidth : null
    const barChips = bar ? bar.querySelectorAll('.chip3, .sb-chip, .sb-btn').length : 0

    // 4) 小命中区
    const clickable = [...document.querySelectorAll('button, [role=button], .clickable, .wp-item, .msg-refs .ref, .tab')]
    const tiny = clickable.filter((el) => {
      // 只统计**真正可交互**的元素：disabled / aria-disabled / pointer-events:none 的占位
      // 不该被算进「容易误点」。
      if (el.disabled || el.getAttribute('aria-disabled') === 'true') return false
      if (el.getAttribute('aria-hidden') === 'true') return false
      if (getComputedStyle(el).pointerEvents === 'none') return false
      const r = el.getBoundingClientRect()
      if (r.width === 0 || r.height === 0) return false
      return r.height < 24 || r.width < 24
    })
    const tinySamples = tiny.slice(0, 8).map((el) => {
      const r = el.getBoundingClientRect()
      return `${el.className || el.tagName} ${Math.round(r.width)}x${Math.round(r.height)}`
    })

    // 5) 小字号
    const all = [...document.querySelectorAll('.stage3 *, .watchpool3 *, .rail-feed *')]
    const textish = all.filter((el) => {
      if (!el.childNodes.length) return false
      const hasText = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())
      return hasText
    })
    const small = textish.filter((el) => px(getComputedStyle(el).fontSize) < 11)
    const fsHist = {}
    for (const el of textish) {
      const fs = getComputedStyle(el).fontSize
      fsHist[fs] = (fsHist[fs] ?? 0) + 1
    }

    // 6) 标题重复
    const h2 = [...document.querySelectorAll('.stage-head h2')].map((e) => e.textContent.trim())
    const sectionTitles = [...document.querySelectorAll('.cs-title')].map((e) => e.textContent.trim())
    const dupTitles = h2.filter((t) => sectionTitles.includes(t))

    // 7) 各栏实际宽度
    const cols = body ? getComputedStyle(body).gridTemplateColumns : null

    return {
      docOverflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      docOverflowY: document.documentElement.scrollHeight - document.documentElement.clientHeight,
      blankBelowContent: blank,
      stageScrollH: stage ? stage.scrollHeight : null,
      stageClientH: stage ? stage.clientHeight : null,
      barOverflow,
      barChips,
      tinyClickable: tiny.length,
      tinySamples,
      tinyTotal: clickable.length,
      smallText: small.length,
      textTotal: textish.length,
      fontSizeHist: fsHist,
      stageH2: h2,
      sectionTitles,
      dupTitles,
      gridCols: cols,
      bodyH: rect(body)?.height ?? null,
    }
  })

  results.push({ size: size.tag, viewport: `${size.w}x${size.h}`, ...m, errors })
  await page.close()
}

await writeFile(resolve(outDir, 'ui-audit.json'), JSON.stringify(results, null, 2), 'utf8')

// 控制台表格
const rows = results.map((r) => ({
  size: r.size,
  vp: r.viewport,
  'bodyH': r.bodyH,
  'cols': r.gridCols,
  'xOverflow': r.docOverflowX,
  'barOverflow': r.barOverflow,
  'barChips': r.barChips,
  'stageScroll': `${r.stageScrollH}/${r.stageClientH}`,
  'blankBelow': r.blankBelowContent,
  'tiny<24': `${r.tinyClickable}/${r.tinyTotal}`,
  'small<11px': `${r.smallText}/${r.textTotal}`,
}))
console.table(rows)
console.log('\n重复标题:', JSON.stringify(results[results.length - 1].dupTitles))
console.log('字号分布:', JSON.stringify(results[results.length - 1].fontSizeHist))
console.log('小命中区样本:', JSON.stringify(results[results.length - 1].tinySamples, null, 1))

await browser.close()