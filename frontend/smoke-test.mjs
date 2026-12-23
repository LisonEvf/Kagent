// UI 冒烟测试：构建产物 + 真实后端。
// D16-03（docs/UI_DECISION_CLARITY_PLAN.md）后：
//   - 顶栏决策条：下一交易日 / 空仓等待，不买 / why / 权限 / 什么会改变
//   - 主区：执行边界 → 为什么（偏空 / 偏多 / 背景）→ 验证与观察（两张名单）→ 证据
//   - 证据：hover / focus 摘要 .ev-pop；点击行/Enter 开 EvidenceDrawer；点「摘要」pin
// 用法：npm run build && npm run preview（默认 4173），然后 npm run smoke
// 需盘后（offhours）真实后端；盘中请用其它快照日环境。
import { chromium } from 'playwright'

const url = process.env.URL || 'http://localhost:4173/'
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } })
const errors = []
const OLD_WORDS = ['持币观望', '今天不动手', '今日上限', '今日建议', '随时准备撤退', '只做竞价确认', '观望·待确认', '今日复盘结论']
page.on('pageerror', (e) => errors.push(`PAGEERROR: ${e.message}`))
page.on('console', (msg) => { if (msg.type() === 'error') errors.push(`CONSOLE.ERROR: ${msg.text()}`) })
page.on('response', (res) => { if (res.status() >= 500) errors.push(`HTTP${res.status()}: ${res.url()}`) })

await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 })
await page.waitForSelector('.app3', { timeout: 30000 })
await page.waitForTimeout(2000)

// 首次打开可能自动弹出关注弹窗；先收起。
if (await page.locator('.modal .dr-close').count()) {
  await page.locator('.modal .dr-close').first().click()
  await page.waitForTimeout(250)
}

// 当前是盘后（offhours）：默认渲染复盘报告。若在回看态，先返回实时。
const backLive = page.getByRole('button', { name: '返回实时' })
if (await backLive.count()) {
  await backLive.click()
  await page.waitForTimeout(500)
}
await page.waitForSelector('.rvrep', { timeout: 15000 }).catch(() => {})
if (!(await page.locator('.rvrep').count())) {
  console.error('[smoke] 需要盘后（offhours）复盘视图；当前不是盘后，或后端/回看状态未返回 ReviewReport。')
  await browser.close()
  process.exit(2)
}
await page.waitForTimeout(600)
await page.mouse.move(4, 990)
await page.waitForTimeout(250)

const title = await page.title()
const reportDate = await page.locator('.rv-date').innerText()
const timelineNodes = await page.locator('.timeline3 .tl3').count()
const tiles = await page.locator('.rv-tile').count()
const claims = await page.locator('.cfl-row').count()
const railJudgements = await page.locator('.jr-item').count()
const evidentsAtStart = await page.locator('.cf-fold-body').count()
const oldDoubleStatus = await page.evaluate(() => document.body.innerText.replace(/\s+/g, ' ').includes('已采信 已采信'))
const oldTilesAbsent = await page.locator('.rv-tiles').count()

const copyAudit = await page.evaluate((oldWords) => {
  const text = document.body.innerText
  const count = (w) => text.split(w).length - 1
  const groups = [...document.querySelectorAll('.cfl-group[data-tendency]')].map((g) => ({
    key: g.dataset.tendency,
    count: g.querySelectorAll('.cfl-row').length,
    label: g.querySelector('.cfl-tend')?.textContent?.trim() || '',
    note: g.querySelector('.cfl-gh-note')?.textContent?.trim() || '',
  }))
  const railGroups = [...document.querySelectorAll('.jr-group[data-tendency]')].map((g) => ({
    key: g.dataset.tendency,
    count: g.querySelectorAll('.jr-item').length,
    label: g.querySelector('.cfl-tend')?.textContent?.trim() || '',
  }))
  const db = document.querySelector('.decision-brief')
  const next = document.querySelector('.cf-next')
  const planRows = [...document.querySelectorAll('.cf-plan[data-plan-code]')]
  const focusRows = [...document.querySelectorAll('.cf-focus-row')]
  const planBadges = planRows.map((r) => r.querySelector('.cf-plan-badge')?.textContent?.trim() || '')
  const planStances = planRows.map((r) => r.querySelector('.cf-plan-stance')?.textContent?.trim() || '')
  return {
    oldWords: Object.fromEntries(oldWords.map((w) => [w, count(w)])),
    groups,
    railGroups,
    statusPills: [...document.querySelectorAll('.cfl-row .cfl-status')].map((e) => e.textContent?.replace(/[✓○×↻]/g, '').trim() || ''),
    railStatuses: [...document.querySelectorAll('.jr-status')].map((e) => e.textContent?.trim() || ''),
    soTexts: [...document.querySelectorAll('.cfl-so')].map((e) => e.textContent?.trim() || ''),
    decision: {
      text: db?.textContent?.replace(/\s+/g, ' ').trim() || '',
      scope: db?.querySelector('.db-scope')?.textContent?.trim() || '',
      word: db?.querySelector('.stword')?.textContent?.trim() || '',
      why: [...(db?.querySelectorAll('.db-why-item') || [])].map((e) => e.textContent?.replace(/\s+/g, ' ').trim() || ''),
      perm: db?.querySelector('.db-perm')?.textContent?.replace(/\s+/g, ' ').trim() || '',
      change: db?.querySelector('.db-change')?.textContent?.replace(/\s+/g, ' ').trim() || '',
    },
    next: {
      text: next?.textContent?.replace(/\s+/g, ' ').trim() || '',
      focusRows: focusRows.length,
      planRows: planRows.length,
      planBadges,
      planStances,
      note: next?.querySelector('.cf-watch-note')?.textContent?.replace(/\s+/g, ' ').trim() || '',
    },
    falsified: document.querySelectorAll('.cfl-group[data-group="falsified"] .cfl-row').length,
  }
}, OLD_WORDS)

// hover → 只读摘要（role=tooltip）；移开消失。
const firstRow = page.locator('.cfl-row').first()
await firstRow.hover()
await page.waitForTimeout(280)
const hoverPop = await page.locator('.ev-pop[role="tooltip"]').count()
const hoverPopText = hoverPop ? (await page.locator('.ev-pop').innerText()).slice(0, 160) : ''
await page.mouse.move(4, 990)
await page.waitForTimeout(220)
const hoverClosed = await page.locator('.ev-pop').count()

// 点「摘要」→ pin（role=region，aria-expanded=true）；Esc → 关闭并回焦 pin，不因 focus 重开。
const pinBtn = firstRow.locator('.cfl-pin')
await pinBtn.click()
await page.waitForTimeout(280)
const pinPop = await page.locator('.ev-pop[role="region"]').count()
const pinExpanded = await pinBtn.getAttribute('aria-expanded')
await page.keyboard.press('Escape')
await page.waitForTimeout(300)
const pinClosed = await page.locator('.ev-pop').count()
const pinFocus = await page.evaluate(() => document.activeElement?.className || '')

// 点击行 → EvidenceDrawer；关闭后不自动重开摘要。
await firstRow.locator('.cfl-main').click()
await page.waitForSelector('.drawer .ev-table', { timeout: 10000 })
const evidenceRows = await page.locator('.drawer .ev-table tbody tr').count()
const evidenceTabs = await page.locator('.drawer .tab').count()
const drawerWithPop = await page.locator('.ev-pop').count()
await page.locator('.drawer .dr-close').click()
await page.waitForTimeout(400)
const drawerClosed = await page.locator('.drawer').count()
const noPopAfterDrawer = await page.locator('.ev-pop').count()
await page.mouse.move(4, 990)
await page.waitForTimeout(150)

// 证据默认折叠：优先点分钟时间线；若当天未生成，退到任意一个可用折叠按钮。
const mnrSum = page.locator('.cf-fold.mnr button.cf-fold-sum')
const minuteAvailable = (await mnrSum.count()) > 0
if (minuteAvailable) await mnrSum.click()
else await page.locator('button.cf-fold-sum').first().click()
await page.waitForTimeout(500)
const evidentsAfterOpen = await page.locator('.cf-fold-body').count()
await page.evaluate(() => { const el = document.querySelector('.focusbody3'); if (el) el.scrollTop = 0 })
await page.waitForTimeout(250)

// 右侧洞察栏：整体判断 / 团队讨论标签切换、筛选。
await page.getByRole('tab', { name: /团队讨论/ }).click()
await page.waitForSelector('.rail-insight .msg', { timeout: 10000 })
const messages = await page.locator('.rail-insight .msg').count()
await page.getByRole('button', { name: '仅风控' }).click()
await page.waitForTimeout(150)
const riskMessages = await page.locator('.rail-insight .msg').count()
await page.getByRole('tab', { name: /整体判断/ }).click()
await page.waitForTimeout(150)
const railSelected = await page.getByRole('tab', { name: /整体判断/ }).getAttribute('aria-selected')

// 观察池 → 个股原位视图 → 返回。
const memberRow = page.locator('.watchpool3 .watchpool-line .wrow:not(.wrow-more)')
if ((await memberRow.count()) === 0) {
  await page.locator('.wp-toggle').click()
  await page.waitForTimeout(200)
}
await memberRow.first().click()
await page.waitForSelector('.stockpage', { timeout: 10000 })
await page.waitForTimeout(300)
await page.locator('.back-btn').click()
await page.waitForSelector('.rvrep', { timeout: 10000 })

// 搜索与告警历史浮层。
await page.getByRole('button', { name: '搜索标的' }).click()
await page.waitForSelector('.searchwrap')
await page.locator('.searchbar input').fill('中际')
await page.waitForTimeout(900)
const searchHits = await page.locator('.searchwrap .hit').count()
await page.keyboard.press('Escape')
await page.waitForTimeout(200)
await page.getByRole('button', { name: /实时告警/ }).click()
await page.waitForSelector('.vl-overlay')
await page.waitForSelector('.vl-overlay .ah-row', { timeout: 5000 })
const alertRows = await page.locator('.vl-overlay .ah-row').count()
await page.getByRole('button', { name: /关闭 \(Esc\)/ }).click()
await page.waitForTimeout(150)

// 前端不再提供模型接入入口：模型 / 上游由云端多源中转决定。
const modelSettingsButtons = await page.locator('button[title*="模型接入"], .settings-wrap').count()

await browser.close()

const { groups, railGroups, statusPills, railStatuses, soTexts, decision, next, oldWords, falsified } = copyAudit
const report = {
  title,
  reportDate,
  timelineNodes,
  tiles,
  oldTilesAbsent,
  claims,
  railJudgements,
  groups,
  railGroups,
  statusPills,
  railStatuses,
  soTexts,
  decision,
  next,
  falsified,
  oldWords,
  evidentsAtStart,
  evidentsAfterOpen,
  minuteAvailable,
  oldDoubleStatus,
  hoverPop,
  hoverPopText,
  hoverClosed,
  pinPop,
  pinExpanded,
  pinClosed,
  pinFocus,
  evidenceRows,
  evidenceTabs,
  drawerWithPop,
  drawerClosed,
  noPopAfterDrawer,
  messages,
  riskMessages,
  railSelected,
  searchHits,
  alertRows,
  modelSettingsButtons,
  errors,
  ok:
    timelineNodes === 7 &&
    tiles === 0 &&
    oldTilesAbsent === 0 &&
    claims >= 3 &&
    railJudgements === claims &&
    groups.length >= 1 &&
    groups[0].key === 'bearish' &&
    groups.every((g, i) => i === 0 || ['bearish', 'bullish', 'background'].indexOf(groups[i - 1].key) <= ['bearish', 'bullish', 'background'].indexOf(g.key)) &&
    groups.some((g) => g.key === 'background') &&
    railGroups.length === groups.length &&
    railGroups.every((g, i) => g.key === groups[i].key && g.count === groups[i].count) &&
    statusPills.length === claims &&
    statusPills.filter((x) => x === '已采信').length >= 1 &&
    statusPills.filter((x) => x === '待验证').length >= 1 &&
    railStatuses.length === claims &&
    soTexts.length === claims &&
    soTexts[0]?.includes('不买') &&
    soTexts[1]?.includes('不追') &&
    soTexts.every((x) => x.length >= 6) &&
    groups.find((g) => g.key === 'background')?.note === '不构成开仓理由' &&
    falsified === 0 &&
    oldWords['持币观望'] === 0 &&
    oldWords['今天不动手'] === 0 &&
    oldWords['今日上限'] === 0 &&
    oldWords['今日建议'] === 0 &&
    oldWords['随时准备撤退'] === 0 &&
    oldWords['只做竞价确认'] === 0 &&
    oldWords['观望·待确认'] === 0 &&
    oldWords['今日复盘结论'] === 0 &&
    decision.scope.includes('下一交易日') &&
    decision.word === '空仓等待，不买' &&
    decision.why.length >= 3 &&
    decision.why.join(' ').includes('结构') &&
    decision.why.join(' ').includes('情绪') &&
    decision.why.join(' ').includes('量能') &&
    decision.perm.includes('研究观察') &&
    decision.perm.includes('自动分配暂停') &&
    decision.change.includes('什么会改变') &&
    decision.change.includes('才重新评估') &&
    decision.change.includes('研究模式') &&
    decision.change.includes('仍不自动开仓') &&
    decision.change.includes('17') &&
    next.text.includes('验证与观察') &&
    next.focusRows === 2 &&
    next.planRows === 3 &&
    next.planBadges.every((x) => x === '只看 · 不买') &&
    next.planStances.every((x) => x === '已封死涨停') &&
    next.note.includes('不是买入建议') &&
    next.text.includes('盘中重点盯') &&
    next.text.includes('计划观察') &&
    next.text.includes('不是买入清单') &&
    next.text.includes('回踩观察区') &&
    next.text.includes('失效位') &&
    next.text.includes('目标参考') &&
    evidentsAtStart === 0 &&
    evidentsAfterOpen >= 1 &&
    oldDoubleStatus === false &&
    hoverPop === 1 &&
    hoverPopText.includes('证据分') &&
    hoverPopText.includes('所以') &&
    hoverClosed === 0 &&
    pinPop === 1 &&
    pinExpanded === 'true' &&
    pinClosed === 0 &&
    pinFocus.includes('cfl-pin') &&
    evidenceRows >= 3 &&
    evidenceTabs === 5 &&
    drawerWithPop === 0 &&
    drawerClosed === 0 &&
    noPopAfterDrawer === 0 &&
    messages >= 1 &&
    riskMessages >= 1 &&
    railSelected === 'true' &&
    searchHits >= 1 &&
    alertRows >= 1 &&
    modelSettingsButtons === 0 &&
    errors.length === 0,
}
console.log(JSON.stringify(report, null, 2))
process.exit(report.ok ? 0 : 1)
