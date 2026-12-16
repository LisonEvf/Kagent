/**
 * Responsive + accessibility probes for the 2026-12-16 frontend smoke.
 * Writes var/frontend-smoke/accessibility-responsive/results.json and screenshots.
 */
import { chromium } from 'playwright'
import { mkdirSync, writeFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const ROOT = path.resolve(HERE, '../..')
const BASE = process.env.SMOKE_BASE || 'http://127.0.0.1:5174/'
const OUT = path.join(ROOT, 'var/frontend-smoke/accessibility-responsive')
mkdirSync(OUT, { recursive: true })
const AXE = path.join(ROOT, 'frontend/node_modules/axe-core/axe.min.js')
const norm = (s) => String(s ?? '').replace(/\s+/g, ' ').trim()

const browser = await chromium.launch({
  headless: true,
  executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})

const VIEWS = [
  { id: '1280', width: 1280, height: 900 },
  { id: '1366', width: 1366, height: 900 },
  { id: '1440', width: 1440, height: 900 },
  { id: '1600', width: 1600, height: 1000 },
  { id: '1920', width: 1920, height: 1080 },
  { id: '1024', width: 1024, height: 900 },
  { id: '768', width: 768, height: 1024 },
  { id: '390', width: 390, height: 844 },
]
const responsive = []
for (const v of VIEWS) {
  const ctx = await browser.newContext({ viewport: { width: v.width, height: v.height }, locale: 'zh-CN', timezoneId: 'Asia/Shanghai' })
  const p = await ctx.newPage()
  const errors = []
  p.on('pageerror', (e) => errors.push(e.message))
  await p.goto(BASE, { waitUntil: 'domcontentloaded' })
  await p.waitForSelector('.topline', { timeout: 30000 })
  await p.evaluate(() => localStorage.clear())
  await p.reload({ waitUntil: 'domcontentloaded' })
  await p.waitForSelector('.topline', { timeout: 30000 })
  await p.waitForTimeout(2600)
  if (await p.locator('.modal .dr-close').count()) {
    await p.locator('.modal .dr-close').first().click()
    await p.waitForTimeout(350)
  }
  const m = await p.evaluate(() => {
    const t = document.querySelector('.topline')
    const tr = t.getBoundingClientRect()
    const buttons = [...t.querySelectorAll('button')].map((b) => {
      const r = b.getBoundingClientRect()
      const name = (b.getAttribute('aria-label') || b.textContent.replace(/\s+/g, ' ').trim() || b.getAttribute('title') || b.title || '')
      return { name: name.slice(0, 24), x: Math.round(r.x), right: Math.round(r.right), w: Math.round(r.width), inside: r.left >= tr.left - 0.5 && r.right <= tr.right + 0.5 }
    }).filter((b) => b.w > 0)
    const clipped = buttons.filter((b) => !b.inside)
    const board = document.querySelector('.board3')
    const cols = [...document.querySelectorAll('.board3 > aside, .board3 > .stage3, .board3 > .bcol, .board3 > main')].map((e) => {
      const r = e.getBoundingClientRect()
      return { cls: String(e.className).split(' ').slice(0, 2).join('.'), x: Math.round(r.x), w: Math.round(r.width) }
    })
    return {
      vw: innerWidth,
      vh: innerHeight,
      docScrollWidth: document.documentElement.scrollWidth,
      docClientWidth: document.documentElement.clientWidth,
      bodyScrollWidth: document.body.scrollWidth,
      horizontalOverflow: document.documentElement.scrollWidth > innerWidth + 1,
      topbar: { clientWidth: t.clientWidth, scrollWidth: t.scrollWidth, scrollLeft: t.scrollLeft, clippedButtons: clipped, buttons },
      boardDisplay: board ? getComputedStyle(board).display : '',
      boardCols: cols,
      topbarVisible: tr.height > 0 && tr.width > 0,
      watchPoolVisible: !!document.querySelector('.watchpool3') && document.querySelector('.watchpool3').getBoundingClientRect().width > 0,
      timelineVisible: !!document.querySelector('.timeline3') && document.querySelector('.timeline3').getBoundingClientRect().height > 0,
    }
  })
  await p.screenshot({ path: path.join(OUT, `responsive-${v.id}.png`) })
  await p.locator('.moremenu > button').click()
  await p.waitForSelector('.mm-pop')
  await p.waitForTimeout(80)
  const menu = await p.evaluate(() => {
    const pop = document.querySelector('.mm-pop')
    if (!pop) return { insideViewport: false, hitAll: false, docSW: document.documentElement.scrollWidth }
    const r = pop.getBoundingClientRect()
    const items = [...pop.querySelectorAll('.mm-item')]
    return {
      insideViewport: r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight,
      hitAll: items.every((el) => {
        const b = el.getBoundingClientRect()
        const hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2)
        return !!hit && el.contains(hit)
      }),
      docSW: document.documentElement.scrollWidth,
    }
  })
  await p.keyboard.press('Escape')
  await p.waitForSelector('.mm-pop', { state: 'detached' })
  responsive.push({ ...v, ...m, menu, errors })
  console.log('VIEW', v.id, JSON.stringify({
    overflow: m.horizontalOverflow, docSW: m.docScrollWidth, topbarSW: m.topbar.scrollWidth,
    clipped: m.topbar.clippedButtons.map((b) => b.name), menu: menu.insideViewport && menu.hitAll, errors: errors.length,
  }))
  await ctx.close()
}

// accessibility: axe on the main screen at 1440
{
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN', timezoneId: 'Asia/Shanghai' })
  const p = await ctx.newPage()
  await p.goto(BASE, { waitUntil: 'domcontentloaded' })
  await p.waitForSelector('.topline')
  await p.waitForTimeout(2300)
  if (await p.locator('.modal .dr-close').count()) {
    await p.locator('.modal .dr-close').first().click()
    await p.waitForTimeout(300)
  }
  await p.addScriptTag({ path: AXE })
  const axeMain = await p.evaluate(async () => {
    const r = await window.axe.run(document, { runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] } })
    return r.violations.map((v) => ({
      id: v.id, impact: v.impact, help: v.help, helpUrl: v.helpUrl,
      nodes: v.nodes.length,
      targets: v.nodes.slice(0, 4).map((n) => n.target.join(' ')),
      summaries: v.nodes.slice(0, 2).map((n) => n.failureSummary?.slice(0, 400)),
    }))
  })
  console.log('AXE main', axeMain.length, axeMain.map((v) => `${v.impact}:${v.id}:${v.nodes}`).join(', '))

  // structural a11y observations (runtime facts, not an axe rule)
  const a11y = await p.evaluate(() => {
    const tl = document.querySelector('.tl3')
    const watch = document.querySelector('.watch-item')
    const watchOpen = document.querySelector('.watch-open')
    const watchX = document.querySelector('.watch-x')
    const more = document.querySelector('.moremenu > button')
    const dt = document.querySelector('#insight-tab-judge')
    return {
      timelineButton: tl ? { tag: tl.tagName, role: tl.getAttribute('role'), tabIndex: tl.tabIndex } : null,
      watchItem: watch ? { tag: watch.tagName, role: watch.getAttribute('role'), tabIndex: watch.tabIndex } : null,
      watchOpen: watchOpen ? { tag: watchOpen.tagName, ariaLabel: watchOpen.getAttribute('aria-label'), tabIndex: watchOpen.tabIndex } : null,
      watchRemove: watchX ? { tag: watchX.tagName, ariaLabel: watchX.getAttribute('aria-label'), tabIndex: watchX.tabIndex } : null,
      moreTrigger: more ? { tag: more.tagName, ariaExpanded: more.getAttribute('aria-expanded'), ariaHaspopup: more.getAttribute('aria-haspopup'), title: more.getAttribute('title') } : null,
      insightTab: dt ? { role: dt.getAttribute('role'), selected: dt.getAttribute('aria-selected'), tabIndex: dt.tabIndex } : null,
      dialogs: [...document.querySelectorAll('[role="dialog"]')].map((d) => d.getAttribute('aria-label')),
    }
  })

  // Open evidence via first claim; measure focus and whether Tab can escape drawer.
  await p.locator('.rv-evlink').first().click()
  await p.waitForSelector('.drawer')
  const focusInfo = await p.evaluate(() => {
    const a = document.activeElement
    const d = document.querySelector('.drawer')
    return {
      activeTag: a?.tagName, activeClass: String(a?.className ?? '').slice(0, 80),
      activeInsideDrawer: !!(a && d && d.contains(a)),
      drawerTabIndex: d?.getAttribute('tabindex'),
      drawerRole: d?.getAttribute('role'),
      drawerAriaModal: d?.getAttribute('aria-modal'),
    }
  })
  const tabSeq = []
  for (let i = 0; i < 22; i++) {
    await p.keyboard.press('Tab')
    tabSeq.push(await p.evaluate(() => {
      const a = document.activeElement
      const d = document.querySelector('.drawer')
      return { tag: a?.tagName, inDrawer: !!(d && a && d.contains(a)), text: String(a?.textContent ?? a?.getAttribute?.('aria-label') ?? '').replace(/\s+/g, ' ').trim().slice(0, 26) }
    }))
  }
  const leftDrawerAt = tabSeq.findIndex((x) => !x.inDrawer)
  await p.screenshot({ path: path.join(OUT, 'a11y-evidence-drawer.png') })

  // open a message reference: verify span is pointer-only
  await p.locator('.drawer .dr-close').click()
  await p.locator('#insight-tab-feed').click()
  await p.waitForSelector('.rail-insight .msg')
  const refA11y = await p.evaluate(() => {
    const el = document.querySelector('.rail-insight .msg .msg-refs .ref')
    return el ? { tag: el.tagName, role: el.getAttribute('role'), tabIndex: el.tabIndex, onclick: typeof el.onclick === 'function' } : null
  })

  // Model settings: accessible name/focus, axe, and light-dismiss from blank space.
  await p.keyboard.press('Control+,')
  await p.waitForSelector('.settings-wrap')
  await p.waitForSelector('.s-preset', { timeout: 8000 })
  await p.waitForTimeout(300)
  const settingsAxe = await p.evaluate(async () => {
    const r = await window.axe.run(document.querySelector('.settings-wrap'), { runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'] } })
    return r.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length }))
  })
  const settingsFocus = await p.evaluate(() => {
    const wrap = document.querySelector('.settings-wrap')
    return {
      dialogName: wrap?.getAttribute('aria-label'),
      focusInside: !!wrap && !!document.activeElement && wrap.contains(document.activeElement),
      activeTag: document.activeElement?.tagName,
      activeClass: String(document.activeElement?.className ?? '').slice(0, 60),
    }
  })
  await p.screenshot({ path: path.join(OUT, 'settings-dialog-1440.png') })
  await p.mouse.click(32, 32)
  await p.waitForSelector('.settings-wrap', { state: 'detached', timeout: 4000 })
  const settingsDialog = { ...settingsFocus, axe: settingsAxe.length, axeViolations: settingsAxe, outsideClickCloses: true }

  // reduced motion probe: animations/transitions should be collapsed by the CSS override
  const reduceCtx = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' })
  const rp = await reduceCtx.newPage()
  await rp.goto(BASE, { waitUntil: 'domcontentloaded' })
  await rp.waitForSelector('.topline')
  await rp.waitForTimeout(500)
  const reduced = await rp.evaluate(() => {
    const el = document.querySelector('.rv-claim, .jr-item, button') || document.body
    const cs = getComputedStyle(el)
    return { matches: matchMedia('(prefers-reduced-motion: reduce)').matches, transitionDuration: cs.transitionDuration, animationDuration: cs.animationDuration }
  })
  await reduceCtx.close()

  const result = { base: BASE, responsive, axeMain, a11y, drawerFocus: focusInfo, tabSeq, leftDrawerAt, refA11y, settingsDialog, reduced }
  writeFileSync(path.join(OUT, 'results.json'), JSON.stringify(result, null, 2))
  console.log('A11Y', JSON.stringify({ axe: axeMain.length, focus: focusInfo, leftDrawerAt, refA11y, reduced }, null, 1).slice(0, 1500))
  await ctx.close()
}
await browser.close()
