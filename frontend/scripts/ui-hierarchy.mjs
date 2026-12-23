/**
 * 信息层级与决策语言验收 — Playwright + 真实本地 dev server。
 *
 * 用法：node frontend/scripts/ui-hierarchy.mjs [url]
 * 默认 url = http://localhost:5173/ （需真实后端 8000 + 盘后复盘视图）
 *
 * D16-03 验收点（docs/UI_DECISION_CLARITY_PLAN.md）：
 *   - 1366×768：顶栏决策条可见（下一交易日 / 空仓等待，不买 / why / 权限 / 什么会改变）
 *   - 主区顺序：执行边界 → 为什么这样判断 → 验证与观察 → 证据与过程
 *   - 5 条判断按倾向分组（偏空 → 偏多 → 背景），状态做行徽章，每行有「所以」
 *   - 旧歧义词清零：持币观望 / 今天不动手 / 今日上限 / 随时准备撤退 / 只做竞价确认 …
 *   - 两张名单：盘中重点盯 2 只；计划观察 3 只，研究模式下均为「只看 · 不买」
 *   - hover / pin / Esc / drawer / 折叠 / 依据 / 审计；摘要卡全在视口内
 *   - 1920×911 与 390×844：无横向溢出；pin 卡在视口内；390 tap 行开 drawer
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
const TEND_ORDER = ['bearish', 'bullish', 'background']
const OLD_WORDS = ['持币观望', '今天不动手', '今日上限', '今日建议', '随时准备撤退', '只做竞价确认', '观望·待确认', '今日复盘结论']

function check(name, pass, detail) {
  if (!pass) failures.push({ name, detail })
  console.log(`${pass ? 'PASS' : 'FAIL'} ${name}${detail === undefined ? '' : ' :: ' + JSON.stringify(detail)}`)
}

async function closeAuto(page) {
  await page.waitForTimeout(2200)
  const close = page.locator('.modal .dr-close').first()
  if (await close.count()) {
    await close.click().catch(() => {})
    await page.waitForTimeout(450)
  }
  for (let i = 0; i < 2; i++) {
    if (!(await page.locator('[role="dialog"]').count())) break
    await page.keyboard.press('Escape')
    await page.waitForTimeout(260)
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
  return page.evaluate((oldWords) => {
    const q = (s) => document.querySelector(s)
    const rect = (e) => e ? e.getBoundingClientRect() : null
    const rv = q('.rvrep')
    const fb = q('.focusbody3')
    const rail = q('.rail-insight .bcol-body')
    const first = q('.cfl-row')
    const fr = rect(first)
    const hc = q('.cf-head-change')
    const db = q('.decision-brief')
    const dbRect = rect(db)
    const boundary = q('.sc-boundary')
    const claimsBlock = q('.cf-claims-block')
    const nextBlock = q('.cf-next')
    const text = document.body.innerText
    const count = (w) => text.split(w).length - 1
    return {
      rvH: Math.round(rect(rv)?.height || 0),
      rvTop: Math.round(rect(rv)?.top || 0),
      focusH: Math.round(rect(fb)?.height || 0),
      docOverflowX: document.documentElement.scrollWidth - innerWidth,
      dbOverflowX: db ? db.scrollWidth - db.clientWidth : null,
      dbH: Math.round(dbRect?.height || 0),
      dbVisible: !!dbRect && dbRect.top >= 0 && dbRect.top < innerHeight,
      db: db ? {
        scope: db.querySelector('.db-scope')?.textContent?.trim() || '',
        word: db.querySelector('.stword')?.textContent?.trim() || '',
        why: [...db.querySelectorAll('.db-why-item')].map((e) => e.textContent?.replace(/\s+/g, ' ').trim() || ''),
        perm: db.querySelector('.db-perm')?.textContent?.replace(/\s+/g, ' ').trim() || '',
        change: db.querySelector('.db-change')?.textContent?.replace(/\s+/g, ' ').trim() || '',
      } : null,
      boundaryText: boundary?.textContent?.replace(/\s+/g, ' ').trim().slice(0, 240) || '',
      boundaryTop: boundary ? Math.round(rect(boundary).top + (fb?.scrollTop || 0)) : null,
      order: {
        boundary: boundary ? rect(boundary).top : null,
        claims: claimsBlock ? rect(claimsBlock).top : null,
        next: nextBlock ? rect(nextBlock).top : null,
      },
      claims: document.querySelectorAll('.cfl-row').length,
      railItems: document.querySelectorAll('.jr-item').length,
      groups: [...document.querySelectorAll('.cfl-group[data-tendency]')].map((g) => ({
        key: g.dataset.tendency,
        count: g.querySelectorAll('.cfl-row').length,
        label: g.querySelector('.cfl-tend')?.textContent?.trim() || '',
        note: g.querySelector('.cfl-gh-note')?.textContent?.trim() || '',
      })),
      railGroups: [...document.querySelectorAll('.jr-group[data-tendency]')].map((g) => ({
        key: g.dataset.tendency,
        count: g.querySelectorAll('.jr-item').length,
        label: g.querySelector('.cfl-tend')?.textContent?.trim() || '',
      })),
      statusPills: [...document.querySelectorAll('.cfl-row .cfl-status')].map((e) => e.textContent?.replace(/[✓○×↻]/g, '').trim() || ''),
      railStatuses: [...document.querySelectorAll('.jr-status')].map((e) => e.textContent?.trim() || ''),
      soTexts: [...document.querySelectorAll('.cfl-so')].map((e) => e.textContent?.replace(/\s+/g, ' ').trim() || ''),
      falsifiedClaims: document.querySelectorAll('.cfl-group[data-group="falsified"] .cfl-row').length,
      old: Object.fromEntries(oldWords.map((w) => [w, count(w)])),
      foldBodies: document.querySelectorAll('.cf-fold-body').length,
      rvTiles: document.querySelectorAll('.rv-tiles').length,
      doubleStatus: text.replace(/\s+/g, ' ').includes('已采信 已采信'),
      firstRowInView: !!fr && fr.top >= 0 && fr.top < innerHeight,
      headChangeText: hc?.innerText || '',
      headChangeClipped: hc ? hc.scrollWidth > hc.clientWidth + 1 : null,
      rail: rail ? { h: Math.round(rect(rail).height), sh: rail.scrollHeight } : null,
      bodyText: text.length,
      next: nextBlock ? {
        text: nextBlock.textContent?.replace(/\s+/g, ' ').trim() || '',
        focus: nextBlock.querySelectorAll('.cf-focus-row').length,
        plans: nextBlock.querySelectorAll('.cf-plan[data-plan-code]').length,
        planBadges: [...nextBlock.querySelectorAll('.cf-plan[data-plan-code] .cf-plan-badge')].map((e) => e.textContent?.trim() || ''),
        planStances: [...nextBlock.querySelectorAll('.cf-plan[data-plan-code] .cf-plan-stance')].map((e) => e.textContent?.trim() || ''),
      } : null,
    }
  }, OLD_WORDS)
}

async function popFits(page, w, h) {
  const pop = page.locator('.ev-pop')
  if (!(await pop.count())) return { ok: false, box: null }
  const b = await pop.boundingBox()
  return { ok: !!b && b.x >= 0 && b.y >= 0 && b.x + b.width <= w + 0.5 && b.y + b.height <= h + 0.5, box: b }
}

function checkDecision(m, tag) {
  check(`${tag} decision scope is next trading day`, !!m.db && /下一交易日 \d{2}-\d{2}/.test(m.db.scope), m.db?.scope)
  check(`${tag} decision word is 空仓等待，不买`, m.db?.word === '空仓等待，不买', m.db?.word)
  check(`${tag} decision why = 结构/情绪/量能/上涨占比`, !!m.db && ['结构', '情绪', '量能', '上涨占比'].every((x) => m.db.why.join(' ').includes(x)), m.db?.why)
  check(`${tag} decision permission = 研究观察 · 自动分配暂停`, !!m.db && m.db.perm.includes('研究观察') && m.db.perm.includes('自动分配暂停'), m.db?.perm)
  check(`${tag} decision what-changes uses 判断卡 falsify`, !!m.db && m.db.change.includes('什么会改变') && m.db.change.includes('才重新评估') && m.db.change.includes('研究模式') && m.db.change.includes('17'), m.db?.change)
}

// ───────────────────────────── 1366 ─────────────────────────────
{
  const W = 1366; const H = 768
  const { page, errors } = await openPage(W, H)
  const m = await measure(page)
  results['1366'] = m

  check('1366 report height <= 1600', m.rvH <= 1600, m.rvH)
  check('1366 decision bar visible and no overflow', m.dbVisible === true && m.dbOverflowX === 0 && m.dbH <= 80, { dbH: m.dbH, dbOverflowX: m.dbOverflowX })
  checkDecision(m, '1366')
  check('1366 old ambiguous words all gone', Object.values(m.old).every((n) => n === 0), m.old)
  check('1366 no 已采信 已采信', m.doubleStatus === false)
  check('1366 no rv-tiles', m.rvTiles === 0)
  check('1366 claims = rail = status pills = 所以', m.claims >= 3 && m.railItems === m.claims && m.statusPills.length === m.claims && m.soTexts.length === m.claims, { claims: m.claims, rail: m.railItems, status: m.statusPills.length, so: m.soTexts.length })
  check('1366 tendency groups ordered bearish → background', m.groups.length >= 1 && m.groups[0].key === 'bearish' && m.groups.some((g) => g.key === 'background') && m.groups.every((g, i) => i === 0 || TEND_ORDER.indexOf(m.groups[i - 1].key) <= TEND_ORDER.indexOf(g.key)), m.groups)
  check('1366 偏空 first (主线转弱 / 情绪退潮), each has specific 所以', m.groups[0].count === 2 && m.soTexts[0]?.includes('不买') && m.soTexts[1]?.includes('不追') && m.soTexts[0] !== m.soTexts[1], m.soTexts.slice(0, 2))
  check('1366 background group note + each row has specific 所以', m.groups.find((g) => g.key === 'background')?.note === '不构成开仓理由' && m.groups.find((g) => g.key === 'background')?.count === 3 && m.soTexts.slice(-3).every((x) => x.length >= 6), m.soTexts.slice(-3))
  check('1366 rail mirrors tendency groups', m.railGroups.length === m.groups.length && m.railGroups.every((g, i) => g.key === m.groups[i].key && g.count === m.groups[i].count) && m.railStatuses.length === m.claims, m.railGroups)
  check('1366 statuses kept: 4 已采信 / 1 待验证', m.statusPills.filter((x) => x === '已采信').length === 4 && m.statusPills.filter((x) => x === '待验证').length === 1, m.statusPills)
  check('1366 boundary before 为什么 before 验证与观察', m.order.boundary != null && m.order.claims != null && m.order.next != null && m.order.boundary < m.order.claims && m.order.claims < m.order.next, m.order)
  check('1366 boundary is 执行边界 (do / avoid, no verdict headline)', m.boundaryText.includes('执行边界') && m.boundaryText.includes('现在做') && m.boundaryText.includes('现在不做') && !m.boundaryText.includes('空仓等待，不买'), m.boundaryText.slice(0, 120))
  check('1366 two watch lists: 2 focus + 3 plans; 只看 · 不买', !!m.next && m.next.focus === 2 && m.next.plans === 3 && m.next.planBadges.every((x) => x === '只看 · 不买') && m.next.planStances.every((x) => x === '已封死涨停'), { focus: m.next?.focus, plans: m.next?.plans, badges: m.next?.planBadges, stances: m.next?.planStances })
  check('1366 watch copy: 不是买入清单 / 回踩观察区 / 失效位 / 目标参考', !!m.next && m.next.text.includes('不是买入清单') && m.next.text.includes('盘中重点盯') && m.next.text.includes('计划观察') && m.next.text.includes('回踩观察区') && m.next.text.includes('失效位') && m.next.text.includes('目标参考'), m.next?.text.slice(0, 140))
  check('1366 evidence folds closed by default', m.foldBodies === 0)
  check('1366 header change fully visible', m.headChangeClipped === false, m.headChangeText)
  if (m.claims <= 6) check('1366 rail fits without scroll', !!m.rail && m.rail.sh <= m.rail.h + 1, m.rail)
  check('1366 no horizontal overflow', m.docOverflowX === 0, m.docOverflowX)
  check('1366 first judgment in first view', m.firstRowInView === true)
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
  check('1366 basis text has 执行边界 / 依据 / 约束', (await page.locator('.ev-pop').innerText()).includes('执行边界的依据') && (await page.locator('.ev-pop').innerText()).includes('约束'))
  await page.keyboard.press('Escape'); await page.waitForTimeout(250)
  await page.locator('.cf-audit-btn').click(); await page.waitForTimeout(300)
  check('1366 audit popover opens', (await page.locator('.ev-pop').count()) === 1)
  check('1366 audit mentions strict hit', (await page.locator('.ev-pop').innerText()).includes('严格命中'))
  await page.keyboard.press('Escape'); await page.waitForTimeout(200)

  check('1366 no page/console errors', errors.length === 0, errors.slice(0, 4))
  await page.close()
}

// ───────────────────── 键盘可达（新开页，避免指针交互影响 :focus-visible） ─────────────────────
{
  const { page, errors } = await openPage(1366, 768)
  let tabCount = 0
  for (let i = 0; i < 80; i++) {
    await page.keyboard.press('Tab')
    tabCount++
    const active = await page.evaluate(() => document.activeElement?.className || '')
    if (active.includes('cfl-main')) break
  }
  await page.waitForFunction(
    () => document.querySelectorAll('.ev-pop[role="tooltip"]').length === 1,
    null,
    { timeout: 1500 },
  ).catch(() => {})
  const kbPop = await page.locator('.ev-pop[role="tooltip"]').count()
  check('1366 Tab reaches a judgement row', tabCount <= 80, tabCount)
  check('1366 keyboard focus opens tooltip', kbPop === 1, kbPop)
  await page.keyboard.press('Escape'); await page.waitForTimeout(180)
  check('1366 Esc closes keyboard tooltip', (await page.locator('.ev-pop').count()) === 0)
  check('1366 keyboard page has no console errors', errors.length === 0, errors.slice(0, 4))
  await page.close()
}

// ───────────────────── 回看模式：顶栏不能再显示“此刻”的决策 ─────────────────────
{
  const { page, errors } = await openPage(1366, 768)
  await page.locator('.tl3', { hasText: '10:00' }).click()
  await page.waitForTimeout(900)
  check('1366 review mode replaces latest decision', (await page.locator('.review-mode').count()) === 1 && (await page.locator('.decision-brief .stword').count()) === 0)
  check('1366 review mode label is the archived slot', (await page.locator('.review-mode').innerText()).includes('正在回看') && (await page.locator('.review-mode').innerText()).includes('10:00'), (await page.locator('.review-mode').innerText()).replace(/\s+/g, ' ').slice(0, 90))
  check('1366 review mode shows frozen phase report', (await page.locator('.phrep').count()) === 1 && (await page.locator('.rvrep').count()) === 0)
  check('1366 review mode has return-live button', (await page.locator('.review-mode .db-live-btn').count()) === 1)
  await page.locator('.review-mode .db-live-btn').click()
  await page.waitForTimeout(900)
  check('1366 return live restores the decision bar', (await page.locator('.review-mode').count()) === 0 && (await page.locator('.decision-brief .stword').innerText()) === '空仓等待，不买' && (await page.locator('.rvrep').count()) === 1)
  check('1366 review-mode page has no console errors', errors.length === 0, errors.slice(0, 4))
  await page.close()
}

// ───────────────────────────── 1920 ─────────────────────────────
{
  const { page, errors } = await openPage(1920, 911)
  const m = await measure(page)
  results['1920'] = m
  check('1920 report height <= 1600', m.rvH <= 1600, m.rvH)
  check('1920 decision bar visible / no overflow', m.dbVisible && m.dbOverflowX === 0)
  checkDecision(m, '1920')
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
  check('390 decision visible / no overflow', m.dbVisible && m.dbOverflowX === 0 && m.dbH <= 230, { dbH: m.dbH, dbOverflowX: m.dbOverflowX })
  check('390 claims exist', m.claims >= 3, m.claims)
  check('390 task-first order still boundary < claims < next', m.order.boundary != null && m.order.claims != null && m.order.next != null && m.order.boundary < m.order.claims && m.order.claims < m.order.next, m.order)
  await page.screenshot({ path: resolve(outDir, 'hierarchy-after-390.png') })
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
  await page.close()
}

await browser.close()
console.log('\nTHRESHOLD FAILURES:', JSON.stringify(failures, null, 2))
process.exit(failures.length ? 1 : 0)
