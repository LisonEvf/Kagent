// 校验 docs/ARCH_MERMAID.md 里每个 mermaid 代码块能否被 mermaid 解析（语法级，不渲染像素）。
// 用法：node scripts/check_mermaid.mjs [md路径]
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'

const require = createRequire(path.resolve('frontend/package.json'))
const { chromium } = require('playwright')

const mdPath = process.argv[2] || 'docs/ARCH_MERMAID.md'
const md = readFileSync(mdPath, 'utf8')

// 抽取 ```mermaid ... ``` 块
const blocks = []
const re = /```mermaid\r?\n([\s\S]*?)```/g
let m
while ((m = re.exec(md)) !== null) {
  const startLine = md.slice(0, m.index).split('\n').length
  // 取块前面的最近一个标题，便于定位
  const before = md.slice(0, m.index)
  const h = [...before.matchAll(/^#{1,4} (.+)$/gm)].pop()
  blocks.push({ code: m[1], line: startLine, title: h ? h[1].trim() : '(no heading)' })
}

const browser = await chromium.launch()
const page = await browser.newPage()
await page.setContent('<html><body></body></html>')

// 用 CDN 的 mermaid 做 parse 校验
await page.addScriptTag({ url: 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js', timeout: 60000 })
await page.waitForFunction(() => !!window.mermaid, null, { timeout: 60000 })
await page.evaluate(() => window.mermaid.initialize({ startOnLoad: false }))

let bad = 0
for (const b of blocks) {
  const res = await page.evaluate(async (code) => {
    try {
      await window.mermaid.parse(code)
      return { ok: true }
    } catch (e) {
      return { ok: false, err: String(e && e.message ? e.message : e) }
    }
  }, b.code)
  if (res.ok) {
    console.log(`OK   L${b.line}  ${b.title}`)
  } else {
    bad++
    console.log(`FAIL L${b.line}  ${b.title}\n     ${res.err.replace(/\n/g, '\n     ')}`)
  }
}
await browser.close()
console.log(`\n${blocks.length - bad}/${blocks.length} parsed OK`)
process.exit(bad ? 1 : 0)