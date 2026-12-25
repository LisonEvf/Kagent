'use strict';

/**
 * 启动 Electron 的薄封装。
 *
 * 某些 agent/Harness 宿主会全局设置 ELECTRON_RUN_AS_NODE=1，让 electron.exe
 * 退化成 plain Node；空字符串并非在所有版本都生效，所以 spawn 前直接删除。
 * 用法：node scripts/launch-electron.cjs [electron 参数]
 */
const { spawn } = require('node:child_process');
const path = require('node:path');

const appDir = path.resolve(__dirname, '..');
let electronPath;
try {
  electronPath = require('electron');
} catch (err) {
  console.error('[kagent] Electron 未安装，请先在 frontend 执行 npm install。');
  console.error(String(err?.message || err));
  process.exit(1);
}
if (typeof electronPath !== 'string') {
  console.error('[kagent] 无法定位 Electron 可执行文件，请重新安装 npm 依赖。');
  process.exit(1);
}

const env = { ...process.env };
delete env.ELECTRON_RUN_AS_NODE;
delete env.ELECTRON_NO_ATTACH_CONSOLE;

const args = process.argv.slice(2);
const child = spawn(electronPath, args.length ? args : ['.'], {
  cwd: appDir,
  env,
  stdio: 'inherit',
  windowsHide: false,
});
child.on('error', (err) => {
  console.error('[kagent] Electron 启动失败：', err.message);
  process.exit(1);
});
child.on('exit', (code, signal) => {
  if (signal) {
    try { process.kill(process.pid, signal); } catch { process.exit(1); }
  } else {
    process.exit(code ?? 0);
  }
});
