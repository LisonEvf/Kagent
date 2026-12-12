/**
 * 冒烟测试：走真实用户路径，收集 **HTTP ≥400 / 页面异常 / 空屏**。
 *
 * 稳定性要点（之前会偶发 3–5 项失败）：
 *   - 每次点击页签后**等待该页签变成选中**（.stab.on），而不是固定 sleep；
 *   - 切换窗口/周期会触发取数，等「取数中」消失再断言；
 *   - 个股流程统一走顶栏 🔍 搜索，不依赖观察池里此刻有没有个股。
 *
 * 用法：node scripts/smoke.mjs [url] [code]
 */
import { chromium } from 'playwright'
import { mkdir, writeFile } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const url = process.argv[2] ?? 'http://localhost:5199/'
const CODE = process.argv[3] ?? '300308'
const here = dirname(fileURLToPath(import.meta.url))
const outDir = resolve(here, '../../docs')
await mkdir(outDir, { recursive: true })

const b = await chromium.launch()
const p = await b.newPage({ viewport: { width: 1920, height: 1080 } })

const consoleErrors = []
const pageErrors = []
const httpErrors = []
p.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 200)) })
p.on('pageerror', (e) => pageErrors.push(String(e).slice(0, 300)))
p.on('response', (r) => {
  if (r.status() >= 400) httpErrors.push(`${r.status()} ${r.url().replace('http://localhost:5199', '')}`)
})

const steps = []
async function step(name, fn) {
  const before = { http: httpErrors.length, err: pageErrors.length }
  let ok = true
  let note = ''
  try {
    note = (await fn()) ?? ''
  } catch (e) {
    ok = false
    note = `EXCEPTION ${String(e).slice(0, 140)}`
  }
  const t = { name, ok, note, newHttp: httpErrors.slice(before.http), newErrors: pageErrors.slice(before.err) }
  t.broken = !ok || t.newHttp.length > 0 || t.newErrors.length > 0
  steps.push(t)
  console.log(`${t.broken ? '✗' : '✓'} ${name.padEnd(16)} ${note}`)
  if (t.newHttp.length) console.log('    HTTP', t.newHttp.join(' | '))
  if (t.newErrors.length) console.log('    ERR ', t.newErrors.join(' | '))
}

/** 点页签并等它真正选中（避免渲染竞态） */
async function selectTab(label) {
  // 精确匹配：'5分' 不能把 '15分' 也匹配上
  const tab = p.locator('.stab').filter({ hasText: new RegExp(`^${label}$`) })
  await tab.click({ timeout: 8000 })
  await p.waitForFunction(
    (l) => {
      const on = document.querySelector('.stab.on')
      return Boolean(on && on.textContent.includes(l))
    },
    label,
    { timeout: 8000 },
  )
  // 等取数完成（页签栏的「取数中…」消失）
  await p.waitForFunction(
    () => !document.body.innerText.includes('取数中'),
    undefined,
    { timeout: 8000 },
  ).catch(() => {})
  await p.waitForTimeout(350)
}

await p.goto(url, { waitUntil: 'networkidle' })
await p.waitForTimeout(4500)
await p.keyboard.press('Escape')
await p.waitForTimeout(700)

await step('看板首屏', async () => {
  const strip = await p.locator('.strip-row').count()
  if (!strip) throw new Error('判断条为空')
  return `判断条=${strip}`
})

await step('动作条 + 今日建议', async () => {
  const a = await p.locator('.actbanner').count()
  const s = await p.locator('.stancebar .stword').first().innerText().catch(() => '')
  if (!a || !s) throw new Error('缺少动作条或今日建议')
  return `actbanner=${a} 建议=${s}`
})

// ── 主区内容：不再有手动页签，改由时间轴驱动 ──
await step('合并对比视图', async () => {
  await p.waitForFunction(
    () => document.querySelectorAll('.cmp polyline, .breadth-bar').length > 0,
    undefined,
    { timeout: 12000 },
  ).catch(() => {})
  const n = await p.locator('.cmp polyline, .breadth-bar').count()
  const idx = await p.locator('.idxstrip .ixc').count()
  if (!n) throw new Error('对比图为空（等待 12s 仍未渲染）')
  if (!idx) throw new Error('指数条为空（大盘内容应并入对比视图）')
  const tabs = await p.locator('.modetab').count()
  if (tabs > 1) throw new Error(`仍有 ${tabs} 个手动模式页签（应只剩"返回对比"）`)
  return `图=${n} 指数=${idx}`
})

// 点时间轴 → 该时段专属卡片必须出现（验证"点时间轴即切内容"）
for (const [node, expectCard] of [
  ['竞价验证', '竞价全景'],
  ['收盘复盘', '明日'],  // 不可开新仓时标题为「明日观察位」，只校验前缀
]) {
  await step(`时间轴→${node}`, async () => {
    await p.locator('.tl3', { hasText: node }).click()
    await p.waitForTimeout(2200)
    const cards = await p.locator('.xcard header b').allInnerTexts()
    if (!cards.some((c) => c.includes(expectCard))) {
      throw new Error(`点了「${node}」但没有出现「${expectCard}」卡片（当前：${cards.join('/')}）`)
    }
    return `卡片=${cards.slice(0, 2).join('/')}`
  })
}

await step('退出回看', async () => {
  const btn = p.locator('.reviewbar button', { hasText: '返回实时' }).first()
  if (await btn.count()) await btn.click()
  else await p.keyboard.press('Escape')
  await p.waitForTimeout(1200)
  const bar = await p.locator('.reviewbar').count()
  return `回看条=${bar}`
})

await step('搜索进入个股', async () => {
  // 不再需要先切「判断卡」页签（页签已按用户要求删除）
  await p.locator('.topline .chip3.btn', { hasText: '搜索' }).click({ timeout: 5000 })
  await p.locator('.searchbar input, .searchwrap input').first().fill(CODE)
  await p.waitForTimeout(900)
  await p.locator('.hit, .searchwrap .hit').first().click()
  await p.waitForSelector('.stock-head', { timeout: 10000 })
  const nm = await p.locator('.stock-head .nm').innerText()
  if (!nm || nm === CODE) throw new Error(`名称未解析：${nm}`)
  return `名称=${nm}`
})

await step('个股-分时', async () => {
  await selectTab('分时')
  return `竞价侧栏=${await p.locator('.auaside').count()} 筹码=${await p.locator('.cr-win').count()}`
})

for (const [tab, expectWin] of [['日K', '60'], ['5分', '5']]) {
  await step(`个股-${tab}`, async () => {
    await selectTab(tab)
    const win = await p.locator('.cr-win').innerText()
    if (!win.includes(expectWin)) throw new Error(`筹码窗口=${win}，应为 ${expectWin} 日`)
    return `筹码窗口=${win}`
  })
}

// 筹码 + 竞价改为右栏常驻（不再各占一个页签）
await step('个股-右栏常驻', async () => {
  const chips = await p.locator('.stock-aside .chip-rail').count()
  const auction = await p.locator('.stock-aside .auaside').count()
  if (!chips) throw new Error('右栏缺筹码面板')
  if (!auction) throw new Error('右栏缺竞价面板')
  const tabs = await p.locator('.stab').allInnerTexts()
  if (tabs.includes('筹码') || tabs.includes('竞价')) throw new Error('筹码/竞价仍是页签')
  return `筹码+竞价常驻 页签=${tabs.length}`
})

// 周期切换：15/30/60 分钟都要能出图
await step('个股-多周期', async () => {
  for (const t of ['15分', '30分', '60分']) {
    await selectTab(t)
    const svg = await p.locator('.stock-main svg').count()
    if (!svg) throw new Error(`${t} 无图`)
  }
  return '15/30/60 均可'
})

await step('个股-分析', async () => {
  await selectTab('分析')
  return 'ok'
})

await step('Esc 返回看板', async () => {
  await p.keyboard.press('Escape')
  await p.waitForTimeout(900)
  if (await p.locator('.stock-head').count()) throw new Error('仍在个股模式')
  return 'ok'
})

await step('判断条手风琴', async () => {
  // 盘中会不定时自动弹出告警卡（backdrop 会挡住点击）：先关掉再操作
  await p.keyboard.press('Escape')
  await p.waitForTimeout(500)
  await p.locator('.sr-main').first().click()
  await p.waitForTimeout(400)
  const open1 = await p.locator('.strip-row.open').count()
  await p.locator('.sr-main').nth(1).click()
  await p.waitForTimeout(400)
  const open2 = await p.locator('.strip-row.open').count()
  if (open1 !== 1 || open2 !== 1) throw new Error(`展开数 ${open1} → ${open2}`)
  return `展开=1 → 1`
})

const report = { url, code: CODE, steps, httpErrors: [...new Set(httpErrors)], pageErrors, consoleErrors }
await writeFile(resolve(outDir, 'smoke-report.json'), JSON.stringify(report, null, 2), 'utf8')

const broken = steps.filter((s) => s.broken)
console.log(`\n失败步骤：${broken.length} / ${steps.length}`)
console.log('唯一 HTTP 错误：', [...new Set(httpErrors)].join(' | ') || '无')

await b.close()