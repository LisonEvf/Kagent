// 桌面态顶栏 / 窗口按钮的回归检查（用假 pywebview 桥在 Chrome 里渲染）。
//
// 为什么要它：Night Ledger v6 把顶栏改成 48px、并重写了 ≤1180 的换行规则，
// 桌面态多出的 3 个窗口按钮（146px）立刻被挤掉 —— 1024–1311 / 1500–1638 两段
// 宽度里最小化、关闭根本点不到。单测 desktop.ts 的桥接函数测不出这种布局回归。
//
// 用法（需要 5173 的 vite dev 与 8000 的后端在跑）：
//   node scripts/check-desktop-window.mjs
// 可用 WIDTHS=1024,1366,1480 URL=http://127.0.0.1:5173/ 覆盖。
//
// 每个宽度都检查：顶栏 48px 单行不溢出；三枚按钮都在视口内且 elementFromPoint
// 命中的是自己；点最小化/最大化/关闭各发出一条对应命令；双击顶栏空白发
// toggle_maximize；拖 40px 有 kagent_drag 调用；「更多」菜单打开后不被裁切。

import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const url = process.env.URL || 'http://127.0.0.1:5173/'
const widths = (process.env.WIDTHS || '1024,1180,1300,1366,1440,1480,1536,1600,1680,1920').split(',').map(Number)

const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
})

let failed = 0

for (const width of widths) {
  const height = width >= 1400 ? 920 : width >= 1100 ? 800 : 640
  const page = await browser.newPage({ viewport: { width, height } })
  const errors = []
  page.on('pageerror', (e) => errors.push(`PAGEERROR ${e.message}`))

  // 假 pywebview：只回窗口桥，记录命令让断言可回读。
  await page.addInitScript(() => {
    window.__cmds = []
    window.__drag = 0
    window.__max = false
    window.pywebview = {
      api: {
        kagent_window: async (cmd) => {
          window.__cmds.push(cmd)
          if (cmd === 'toggle_maximize') window.__max = !window.__max
          return { ok: true, maximized: window.__max }
        },
        kagent_info: async () => ({ desktop: true, title: 'Kagent', version: 'probe', hwnd: 1 }),
        kagent_drag: async () => { window.__drag += 1; return { ok: true } },
        kagent_drag_start: async () => ({ ok: true, was_maximized: window.__max, maximized: window.__max, scale: 1 }),
        kagent_probe: async () => ({}),
      },
    }
  })

  try {
    await page.goto(url, { waitUntil: 'networkidle', timeout: 30000 })
    await page.waitForSelector('.app--desktop .win-ctl', { timeout: 30000 })
    await page.waitForTimeout(1200)
    const modal = page.locator('.modal .dr-close')
    if (await modal.count()) await modal.first().click().catch(() => {})
    await page.waitForTimeout(300)

    const geo = await page.evaluate(() => {
      const bar = document.querySelector('.topline')
      const ctl = document.querySelector('.win-ctl')
      const btns = [...document.querySelectorAll('.win-btn')]
      const br = bar.getBoundingClientRect()
      const cr = ctl.getBoundingClientRect()
      const cs = getComputedStyle(bar)
      const link = document.querySelector('.topline .brand a')
      const lr = link?.getBoundingClientRect()
      const lhit = lr ? document.elementFromPoint(lr.x + lr.width / 2, lr.y + lr.height / 2) : null
      const brand = document.querySelector('.topline .brand')
      const dr = brand?.getBoundingClientRect()
      const markHit = dr ? document.elementFromPoint(dr.x + 4, dr.y + dr.height / 2) : null
      return {
        barH: Math.round(br.height), wrap: cs.flexWrap, overflow: cs.overflow,
        scrollW: bar.scrollWidth, clientW: bar.clientWidth,
        ctlRight: cr.right, ctlTop: cr.top, ctlBottom: cr.bottom,
        brandLink: link ? {
          href: link.getAttribute('href'), target: link.getAttribute('target'),
          rel: link.getAttribute('rel'), text: link.textContent.trim(),
          w: Math.round(lr.width), h: Math.round(lr.height),
          hits: !!lhit && (lhit === link || link.contains(lhit)),
          wholeHits: !!markHit && (markHit === link || link.contains(markHit)),
        } : null,
        buttons: btns.map((b) => {
          const r = b.getBoundingClientRect()
          const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)
          return {
            aria: b.getAttribute('aria-label'), w: Math.round(r.width), h: Math.round(r.height),
            hits: !!hit && (hit === b || b.contains(hit)),
          }
        }),
      }
    })
    assert.equal(geo.barH, 48, `[${width}] 顶栏应为 48px（v6 壳层），实际 ${geo.barH}`)
    assert.equal(geo.wrap, 'nowrap', `[${width}] 顶栏不许换行，窗口按钮会掉下去`)
    assert.equal(geo.overflow, 'hidden', `[${width}] 顶栏应保持 overflow:hidden 的防溢出守卫`)
    assert.ok(geo.scrollW <= geo.clientW, `[${width}] 顶栏内容溢出：${geo.scrollW} > ${geo.clientW}`)
    assert.ok(geo.brandLink, `[${width}] 左上角 KAGENT logo 缺少链接`)
    assert.equal(geo.brandLink.href, 'https://github.com/LisonEvf/Kagent')
    assert.equal(geo.brandLink.target, '_blank')
    assert.match(geo.brandLink.rel || '', /noopener/)
    assert.equal(geo.brandLink.text, 'KAGENT')
    assert.ok(geo.brandLink.hits, `[${width}] logo 链接被别的元素盖住`)
    assert.ok(geo.brandLink.wholeHits, `[${width}] 品牌色块那一小块没被链接热区盖住`)
    // hover 有可见反馈：颜色会变成 accent（不是硬编码，取 :hover 后 computed color）
    const linkColor0 = await page.locator('.brand-link').evaluate((el) => getComputedStyle(el).color)
    await page.locator('.brand-link').hover()
    await page.waitForTimeout(150)
    const linkColor1 = await page.locator('.brand-link').evaluate((el) => getComputedStyle(el).color)
    assert.notEqual(linkColor1, linkColor0, `[${width}] logo 链接 hover 没有可见反馈`)
    await page.mouse.move(4, height - 4)

    assert.ok(geo.ctlRight <= width + 0.5, `[${width}] 窗口按钮被挤出右侧：${geo.ctlRight}`)
    assert.ok(geo.ctlTop >= 0 && geo.ctlBottom <= geo.barH + 0.5, `[${width}] 窗口按钮不在顶栏内`)
    assert.equal(geo.buttons.length, 3, `[${width}] 应有 3 个窗口按钮`)
    assert.deepEqual(geo.buttons.map((b) => b.aria), ['最小化', '最大化', '关闭'])
    for (const b of geo.buttons) {
      assert.ok(b.h == 47 || b.h == 46, `[${width}] ${b.aria} 高度异常：${b.h}`)
      assert.ok(b.w >= 44, `[${width}] ${b.aria} 宽度太窄，难点击：${b.w}`)
      assert.ok(b.hits, `[${width}] ${b.aria} 被别的元素盖住，点不到`)
    }

    const center = async (i) => {
      const b = await page.locator('.win-btn').nth(i).boundingBox()
      await page.mouse.click(b.x + b.width / 2, b.y + b.height / 2)
      await page.waitForTimeout(120)
    }
    await center(0)
    await center(1)
    assert.equal(await page.locator('.win-btn').nth(1).getAttribute('title'), '还原', `[${width}] 最大化后应切到「还原」`)
    await center(2)
    const cmds = await page.evaluate(() => [...window.__cmds])
    assert.deepEqual(cmds.slice(0, 4), ['state', 'minimize', 'toggle_maximize', 'close'], `[${width}] 窗口按钮命令不对：${cmds}`)

    // 双击顶栏空白 = 最大化/还原
    const n0 = await page.evaluate(() => window.__cmds.length)
    const gb = await page.locator('.topline .grow').boundingBox()
    await page.mouse.dblclick(gb.x + gb.width / 2, gb.y + gb.height / 2)
    await page.waitForTimeout(250)
    const afterDbl = await page.evaluate((n) => window.__cmds.slice(n), n0)
    assert.deepEqual(afterDbl, ['toggle_maximize'], `[${width}] 双击空白应 toggle_maximize：${afterDbl}`)

    // 鼠标拖动 40px = 有 kagent_drag 调用（增量拖动）
    await page.evaluate(() => { window.__drag = 0 })
    await page.mouse.move(gb.x + gb.width / 2, gb.y + gb.height / 2)
    await page.mouse.down()
    await page.mouse.move(gb.x + gb.width / 2 + 40, gb.y + gb.height / 2 + 20, { steps: 5 })
    await page.mouse.up()
    await page.waitForTimeout(250)
    assert.ok(await page.evaluate(() => window.__drag) > 0, `[${width}] 拖顶栏没有触发 kagent_drag`)

    // 「更多」菜单是浮层：打开时该把顶栏 overflow 放开，且菜单完整落在视口里
    await page.locator('.moremenu > button').click()
    await page.waitForSelector('.mm-pop', { timeout: 5000 })
    await page.waitForTimeout(200)
    const menu = await page.evaluate(() => {
      const pop = document.querySelector('.mm-pop')
      const r = pop.getBoundingClientRect()
      const item = pop.querySelector('.mm-item')
      const ir = item.getBoundingClientRect()
      const top = document.elementFromPoint(ir.x + ir.width / 2, ir.y + ir.height / 2)
      return {
        inside: r.x >= 0 && r.y >= 0 && r.right <= innerWidth + 0.5 && r.bottom <= innerHeight + 0.5,
        hittable: !!top && (top === item || item.contains(top)),
        overflow: getComputedStyle(document.querySelector('.topline')).overflow,
      }
    })
    assert.equal(menu.overflow, 'visible', `[${width}] 更多菜单打开时顶栏应放开 overflow`)
    assert.ok(menu.inside, `[${width}] 更多菜单超出视口`)
    assert.ok(menu.hittable, `[${width}] 更多菜单项点不到`)
    assert.deepEqual(errors, [], `[${width}] 页面报错：${errors.join(' / ')}`)

    console.log(`  ok ${width}px  bar=${geo.barH} nowrap hit=3 drag=${await page.evaluate(() => window.__drag)} menu=in-viewport`)
  } catch (err) {
    failed += 1
    console.error(`  FAIL ${width}px  ${err.message}`)
  } finally {
    await page.close()
  }
}

await browser.close()
if (failed) {
  console.error(`\n${failed}/${widths.length} 个宽度未通过`)
  process.exit(1)
}
console.log(`\n全部 ${widths.length} 个宽度通过`)
