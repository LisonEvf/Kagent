/**
 * 信息层级验收（结论优先 / 证据被动）— Playwright + 真实本地 dev server。
 *
 * 用法：node frontend/scripts/ui-hierarchy.mjs [url]
 * 默认 url = http://localhost:5173/ （需真实后端 8000 + 盘后复盘视图）
 *
 * 验收点（docs/UI_CONCLUSION_FIRST_PLAN.md §7）：
 *   - 1366×768：复盘报告默认 <=1600px；首屏是今日复盘结论；5 行默认全收起
 *   - 分组 已采信 → 待验证；5 个动作词可见；无「已采信 已采信」；无 rv-tiles
 *   - hover / 左键 pin / Esc / 点击 drawer；摘要卡全在视口内；不能只靠 hover
 *   - 证据折叠：初始 0 个 fold body；展开后 >=1
 *   - 1920×911 与 390×844：无页面横向溢出；pin 卡在视口内；390 tap 行开 drawer
 */
import { chromium } from 'playwright'
import { mkdir } from 'node:fs/promises'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const outDir = resolve(here, '../../var/ui-review')
await mkdir(outDir, { recursive: true })
const url = process.argv[2] || process.env.URL || 'http://localhost:5173/'
const browser = await chromium.launch({ channel: 'chrome', headless: true })
const failures = []
const results = {}
const groupRank = { confirmed: 0, pending: 1, falsified: 2 }

function check(name, pass, detail) {
  if (!pass) failures.push({ name, detail })
  console.log(`${pass ? 'PASS' : 'FAIL'} ${name}${detail === undefined ? '' : ' :: ' + JSON.stringify(detail)}`)
}

async function closeAuto(page) {
  await page.waitForTimeout(2200)
  const close = page.locator('.modal .dr-close').first()
  if (await close.count()) {
    await close.click().catch(() => {})
    await page.waitForTimeout(500)
  }
  for (let i = 0; i < 2; i++) {
    if (!(await page.locator('[role="dialog"]').count())) break
    await page.keyboard.press('Escape')
    await page.waitForTimeout(300)
  }
}

async function openPage(w, h) {
  const page = await browser.newPage({ viewport: { width: w, height: h } })
  const errors = []
  page.on('pageerror', (e) => errors.push('PAGEERROR ' + String(e)))
  page.on('console', (m) => { if (m.type() === 'error') errors.push('CONSOLE ' + m.text().slice(0, 240)) })
  await page.goto(url, { waitUntil: 'networkidle', timeout: 60000 })
  await closeAuto(page)
  await page.waitForSelector('.rvrep', { timeout: 15000 })
  await page.mouse.move(4, h - 20)
  await page.waitForTimeout(450)
  return { page, errors }
}

async function measure(page) {
  return page.evaluate(() => {
    const rv = document.querySelector('.rvrep')
    const fb = document.querySelector('.focusbody3')
    const rail = document.querySelector('.rail-insight .bcol-body')
    const first = document.querySelector('.cfl-row')
    const fr = first?.getBoundingClientRect()
    const hc = document.querySelector('.cf-head-change')
    return {
      rvH: Math.round(rv?.getBoundingClientRect().height || 0),
      focusH: Math.round(fb?.getBoundingClientRect().height || 0),
      docOverflowX: document.documentElement.scrollWidth - innerWidth,
      claims: document.querySelectorAll('.cfl-row').length,
      railItems: document.querySelectorAll('.jr-item').length,
      actionWords: document.querySelectorAll('.cfl-act').length,
      falsifiedClaims: document.querySelectorAll('.cfl-group.falsified .cfl-row').length,
      groups: [...document.querySelectorAll('.cfl-group')].map((g) => g.className.replace('cfl-group', '').trim()),
      foldBodies: document.querySelectorAll('.cf-fold-body').length,
      rvTiles: document.querySelectorAll('.rv-tiles').length,
      doubleStatus: document.body.innerText.replace(/\s+/g, ' ').includes('已采信 已采信'),
      firstRowInView: !!fr && fr.top >= 0 && fr.top < innerHeight,
      headChangeText: hc?.innerText || '',
      headChangeClipped: hc ? hc.scrollWidth > hc.clientWidth + 1 : null,
      rail: rail ? { h: Math.round(rail.getBoundingClientRect().height), sh: rail.scrollHeight } : null,
      bodyText: document.body.innerText.length,
    }
  })
}

async function popFits(page, w, h) {
  const pop = page.locator('.ev-pop')
  if (!(await pop.count())) return { ok: false, box: null }
  const b = await pop.boundingBox()
  return { ok: !!b && b.x >= 0 && b.y >= 0 && b.x + b.width <= w + 0.5 && b.y + b.height <= h + 0.5, box: b }
}

// ───────────────────────────── 1366 ─────────────────────────────
{
  const W = 1366; const H = 768
  const { page, errors } = await openPage(W, H)
  const m = await measure(page)
  results['1366'] = m
  check('1366 report height <= 1600', m.rvH <= 1600, m.rvH)
  check('1366 claims = rail = actionWords', m.claims >= 3 && m.railItems === m.claims && m.actionWords === m.claims - m.falsifiedClaims, m)
  check('1366 groups ordered confirmed → pending → falsified', m.groups.length >= 1 && m.groups[0] === 'confirmed' && m.groups.every((g, i) => i === 0 || groupRank[m.groups[i - 1]] <= groupRank[g]), m.groups)
  check('1366 no 已采信 已采信', m.doubleStatus === false)
  check('1366 no rv-tiles', m.rvTiles === 0)
  check('1366 first row in first view', m.firstRowInView === true)
  check('1366 header change fully visible', m.headChangeClipped === false, m.headChangeText)
  check('1366 evidence folds closed by default', m.foldBodies === 0)
  if (m.claims <= 6) check('1366 rail fits without scroll', !!m.rail && m.rail.sh <= m.rail.h + 1, m.rail)
  check('1366 no horizontal overflow', m.docOverflowX === 0, m.docOverflowX)
  await page.screenshot({ path: resolve(outDir, 'hierarchy-after-1366.png') })

  // hover every main row + rail row; summary must fit
  for (let i = 0; i < m.claims; i++) {
    const row = page.locator('.cfl-row').nth(i)
    await row.hover(); await page.waitForTimeout(230)
    const f = await popFits(page, W, H)
    check(`1366 hover main row ${i} fits`, f.ok, f.box)
    await page.mouse.move(4, H - 20); await page.waitForTimeout(90)
  }
  for (let i = 0; i < m.railItems; i++) {
    const row = page.locator('.jr-item').nth(i)
    await row.hover(); await page.waitForTimeout(230)
    const f = await popFits(page, W, H)
    check(`1366 hover rail row ${i} fits`, f.ok, f.box)
    await page.mouse.move(4, H - 20); await page.waitForTimeout(90)
  }

  // pin → Esc → focus back; no auto reopen
  const pin = page.locator('.cfl-pin').first()
  await pin.click(); await page.waitForTimeout(250)
  check('1366 pin opens region', (await page.locator('.ev-pop[role="region"]').count()) === 1)
  check('1366 pin aria-expanded', (await pin.getAttribute('aria-expanded')) === 'true')
  await page.keyboard.press('Escape'); await page.waitForTimeout(320)
  check('1366 Esc closes pin', (await page.locator('.ev-pop').count()) === 0)
  check('1366 Esc returns focus to pin', (await page.evaluate(() => document.activeElement?.className || '')).includes('cfl-pin'))

  // click row → drawer; close → no popover
  await page.locator('.cfl-main').first().click()
  await page.waitForSelector('.drawer .ev-table', { timeout: 10000 })
  check('1366 drawer opens', (await page.locator('.drawer').count()) === 1)
  check('1366 drawer opens without summary', (await page.locator('.ev-pop').count()) === 0)
  const evRows = await page.locator('.drawer .ev-table tbody tr').count()
  check('1366 drawer has evidence rows', evRows >= 3, evRows)
  // verify tab uses per-judgement conditions
  await page.locator('.drawer .tab', { hasText: '验证记录' }).click()
  await page.waitForTimeout(200)
  check('1366 verify tab shows per-judgement falsify', (await page.locator('.drawer .vpoint').count()) >= 1)
  await page.locator('.drawer .dr-close').click()
  await page.waitForTimeout(400)
  check('1366 drawer closed', (await page.locator('.drawer').count()) === 0)
  check('1366 no popover after drawer close', (await page.locator('.ev-pop').count()) === 0)
  await page.mouse.move(4, H - 20); await page.waitForTimeout(150)

  // opened folds：优先分钟时间线；若当天未生成/出错，退到任意可用折叠按钮。
  const mnrBtn = page.locator('.cf-fold.mnr button.cf-fold-sum')
  const minuteAvailable = (await mnrBtn.count()) > 0
  const foldBtn = minuteAvailable ? mnrBtn : page.locator('button.cf-fold-sum').first()
  await foldBtn.click()
  await page.waitForTimeout(600)
  const folds = await page.locator('.cf-fold-body').count()
  check('1366 fold opens', folds >= 1, folds)
  if (minuteAvailable) check('1366 expanded minute timeline shows 18 events', (await page.locator('.mnr-ev').count()) === 18)

  // basis / structure / audit triggers
  await foldBtn.click(); await page.waitForTimeout(200)
  await page.evaluate(() => { const el = document.querySelector('.focusbody3'); if (el) el.scrollTop = 0 })
  await page.waitForTimeout(250)
  await page.locator('.sc-ev-trigger').click(); await page.waitForTimeout(300)
  check('1366 basis popover opens', (await page.locator('.ev-pop').count()) === 1)
  check('1366 basis text has 依据/约束/状态', (await page.locator('.ev-pop').innerText()).includes('依据') && (await page.locator('.ev-pop').innerText()).includes('约束'))
  await page.keyboard.press('Escape'); await page.waitForTimeout(250)
  await page.locator('.cf-audit-btn').click(); await page.waitForTimeout(300)
  check('1366 audit popover opens', (await page.locator('.ev-pop').count()) === 1)
  check('1366 audit mentions strict hit', (await page.locator('.ev-pop').innerText()).includes('严格命中'))
  await page.keyboard.press('Escape'); await page.waitForTimeout(200)

  check('1366 no page/console errors', errors.length === 0, errors.slice(0, 4))
  await page.close()
}

// ───────────────────────────── 1920 ─────────────────────────────
{
  const { page, errors } = await openPage(1920, 911)
  const m = await measure(page)
  results['1920'] = m
  check('1920 report height <= 1600', m.rvH <= 1600, m.rvH)
  check('1920 first view has claims', m.firstRowInView === true)
  check('1920 rail fits', !!m.rail && m.rail.sh <= m.rail.h + 1, m.rail)
  check('1920 no horizontal overflow', m.docOverflowX === 0)
  await page.screenshot({ path: resolve(outDir, 'hierarchy-after-1920.png') })
  const row = page.locator('.cfl-row').nth(2)
  await row.hover(); await page.waitForTimeout(240)
  const f = await popFits(page, 1920, 911)
  check('1920 hover row fits viewport', f.ok, f.box)
  check('1920 no page/console errors', errors.length === 0, errors.slice(0, 4))
  await page.close()
}

// ───────────────────────────── 390 touch ─────────────────────────────
{
  const { page, errors } = await openPage(390, 844)
  const m = await measure(page)
  results['390'] = m
  check('390 no horizontal overflow', m.docOverflowX === 0, m.docOverflowX)
  check('390 claims exist', m.claims >= 3, m.claims)
  const pin = page.locator('.cfl-pin').first()
  await pin.scrollIntoViewIfNeeded(); await page.waitForTimeout(200)
  await pin.click(); await page.waitForTimeout(350)
  const f = await popFits(page, 390, 844)
  check('390 pinned summary fits viewport', f.ok, f.box)
  check('390 pin aria-expanded', (await pin.getAttribute('aria-expanded')) === 'true')
  await page.keyboard.press('Escape'); await page.waitForTimeout(250)
  check('390 Esc closes pin', (await page.locator('.ev-pop').count()) === 0)
  await page.locator('.cfl-main').first().click()
  await page.waitForSelector('.drawer', { timeout: 10000 })
  check('390 tap row opens drawer', (await page.locator('.drawer').count()) === 1)
  await page.locator('.drawer .dr-close').click()
  await page.waitForTimeout(350)
  check('390 drawer close returns no popover', (await page.locator('.drawer').count()) === 0 && (await page.locator('.ev-pop').count()) === 0)
  check('390 no page/console errors', errors.length === 0, errors.slice(0, 4))
  await page.screenshot({ path: resolve(outDir, 'hierarchy-after-390.png') })
  await page.close()
}

await browser.close()
console.log('\nTHRESHOLD FAILURES:', JSON.stringify(failures, null, 2))
process.exit(failures.length ? 1 : 0)
