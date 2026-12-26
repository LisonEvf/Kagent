/** Electron 主进程的托盘契约：关窗不再等于退出。 */

import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const source = fs.readFileSync(path.join(here, '..', 'electron', 'main.cjs'), 'utf8')

test('关闭窗口隐藏到托盘，真正退出走 app.quit', () => {
  assert.match(source, /new Tray\(/)
  assert.match(source, /mainWindow\.on\('close'/)
  assert.match(source, /event\.preventDefault\(\)/)
  assert.match(source, /label: '退出 Kagent'[\s\S]{0,80}app\.quit\(\)/)
  assert.doesNotMatch(source, /app\.on\('window-all-closed', \(\) => \{ app\.quit\(\); \}\);/)
})

test('打包版托盘菜单可设置开机自启并 --hidden 启动', () => {
  assert.match(source, /setLoginItemSettings/)
  assert.match(source, /args: enabled \? \['--hidden'\] : \[\]/)
  assert.match(source, /START_HIDDEN/)
})

test('退出时给后端收尾时间，超时按进程树清理 opentdxd', () => {
  assert.match(source, /BACKEND_STOP_TIMEOUT_MS\s*=\s*15_000/)
  assert.match(source, /child\.stdin\.end\(\)/)
  assert.match(source, /spawnSync\('taskkill', \['\/pid', String\(child\.pid\), '\/T', '\/F'\]/)
  assert.match(source, /killProcessTree\(child\)/)
})
