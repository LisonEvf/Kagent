// 把 md 里的 mermaid 块渲染成 PNG，用于目视检查（中文标签是否挤压/溢出）。
// 用法：node scripts/render_mermaid.mjs [md路径] [输出目录] [只渲某几张，如 1,4,9]
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'

const require = createRequire(path.resolve('frontend/package.json'))
const { chromium } = require('playwright')

const mdPath = process.argv[2] || 'docs/ARCH_MERMAID.md'
const outDir = process.argv[3] || 'var/mermaid-render'
const only = process.argv[4] ? new Set(process.argv[4].split(',').map(Number)) : null

const md = readFileSync(mdPath, 'utf8')
const blocks = []
const re = /```mermaid\r?\n([\s\S]*?)```/g
let m
while ((m = re.exec(md)) !== null) {
  const before = md.slice(0, m.index)
  const h = [...before.matchAll(/^#{1,4} (.+)$/gm)].pop()
  blocks.push({ code: m[1], title: h ? h[1].trim() : 'no-heading' })
}

mkdirSync(outDir, { recursive: true })
const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 2400, height: 1600 }, deviceScaleFactor: 1.5 })
await page.setContent('<html><body><div id="c"></div></body></html>')
await page.addScriptTag({ url: 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js', timeout: 60000 })
await page.waitForFunction(() => !!window.mermaid, null, { timeout: 60000 })

let i = 0
for (const b of blocks) {
  i++
  if (only && !only.has(i)) continue
  const svg = await page.evaluate(async ({ code, idx }) => {
    window.mermaid.initialize({ startOnLoad: false, theme: 'default', fontFamily: '"Microsoft YaHei", "PingFang SC", sans-serif' })
    const { svg } = await window.mermaid.render('g' + idx, code)
    return svg
  }, { code: b.code, idx: i })
  const box = await page.evaluate((s) => {
    const d = document.getElementById('c')
    d.innerHTML = s
    const el = d.querySelector('svg')
    el.style.background = '#fff'
    const r = el.getBoundingClientRect()
    return { w: Math.ceil(r.width), h: Math.ceil(r.height) }
  }, svg)
  const el = await page.$('#c')
  const file = path.join(outDir, `${String(i).padStart(2, '0')}.png`)
  await el.screenshot({ path: file })
  // 退化到只包含 svg 的截图更准
  const svgEl = await page.$('#c svg')
  await svgEl.screenshot({ path: file })
  console.log(`${file}  ${box.w}x${box.h}  ${b.title}`)
}
await browser.close()