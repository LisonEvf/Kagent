'use strict';

/**
 * electron-builder 配置。
 *
 * 构建前 `scripts/build_win.ps1` 已把 Python 后端放进
 * `dist/backend/Kagent-backend/`；这里把它作为 extraResources 装到
 * `resources/backend/`，renderer 的 `dist/` 走默认 asar。
 * 输出目录是 `dist/electron/win-unpacked`（--win dir），由构建脚本再
 * 重命名到最终 `dist/Kagent-<edition>/`。
 */
const path = require('node:path');

const edition = (process.env.KAGENT_EDITION || 'local').trim().toLowerCase();
if (!['local', 'cloud'].includes(edition)) {
  throw new Error(`KAGENT_EDITION 必须是 local / cloud：${edition}`);
}
const root = path.resolve(__dirname, '..');
const appName = `Kagent-${edition}`;

/** @type {import('electron-builder').Configuration} */
module.exports = {
  appId: 'com.kagent.desktop',
  productName: appName,
  directories: {
    output: path.join(root, 'dist', 'electron'),
  },
  files: [
    'dist/**/*',
    'electron/**/*',
    'package.json',
    '!dist/**/*.map',
  ],
  extraResources: [
    {
      from: path.join(root, 'dist', 'backend', 'Kagent-backend'),
      to: 'backend',
      filter: ['**/*'],
    },
  ],
  asar: true,
  npmRebuild: false,
  win: {
    target: [{ target: 'dir', arch: ['x64'] }],
    icon: path.join(root, 'assets', 'kagent.ico'),
    artifactName: `${appName}-\${arch}.\${ext}`,
  },
};
