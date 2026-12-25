'use strict';

/**
 * Some npm configurations block dependency install scripts, leaving the
 * `electron` package without its runtime binary.  This root postinstall hook
 * restores it from a verified release zip when needed.
 *
 * The URL list prefers the npmmirror CDN (fast in mainland China) and falls
 * back to GitHub.  Nothing is downloaded when the binary and path.txt exist.
 */
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { spawnSync } = require('child_process');

const appDir = path.resolve(__dirname, '..');
const electronDir = path.join(appDir, 'node_modules', 'electron');
const distDir = path.join(electronDir, 'dist');
const pathFile = path.join(electronDir, 'path.txt');
const exePath = path.join(distDir, 'electron.exe');

function digest(file) {
  return new Promise((resolve, reject) => {
    const hash = crypto.createHash('sha256');
    const stream = fs.createReadStream(file);
    stream.on('error', reject);
    stream.on('data', (chunk) => hash.update(chunk));
    stream.on('end', () => resolve(hash.digest('hex')));
  });
}

async function download(url, dest) {
  console.log(`[kagent] downloading Electron runtime: ${url}`);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8 * 60 * 1000);
  try {
    const response = await fetch(url, { redirect: 'follow', signal: controller.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const total = Number(response.headers.get('content-length') || 0);
    if (!response.body) throw new Error('empty response body');
    const writer = fs.createWriteStream(dest);
    let received = 0;
    let lastPrinted = 0;
    for await (const chunk of response.body) {
      received += chunk.length;
      if (!writer.write(chunk)) await new Promise((resolve) => writer.once('drain', resolve));
      if (total && received - lastPrinted > 20 * 1024 * 1024) {
        lastPrinted = received;
        console.log(`[kagent]   ${Math.round((received / total) * 100)}% (${Math.round(received / 1048576)} MB)`);
      }
    }
    await new Promise((resolve, reject) => writer.end((err) => (err ? reject(err) : resolve())));
    return received;
  } finally {
    clearTimeout(timer);
  }
}

async function main() {
  if (process.env.KAGENT_SKIP_ELECTRON_DOWNLOAD === '1') {
    console.log('[kagent] Electron setup skipped by KAGENT_SKIP_ELECTRON_DOWNLOAD=1');
    return;
  }
  if (process.platform !== 'win32') {
    console.log('[kagent] Electron runtime auto-repair is Windows-only; skipping.');
    return;
  }
  if (fs.existsSync(exePath) && fs.existsSync(pathFile)) {
    return;
  }
  if (!fs.existsSync(path.join(electronDir, 'package.json'))) {
    console.error('[kagent] electron package is missing. Run `npm install` first.');
    process.exitCode = 1;
    return;
  }
  const version = JSON.parse(fs.readFileSync(path.join(electronDir, 'package.json'), 'utf8')).version;
  const fileName = `electron-v${version}-win32-x64.zip`;
  const urls = [
    `https://npmmirror.com/mirrors/electron/${version}/${fileName}`,
    `https://github.com/electron/electron/releases/download/v${version}/${fileName}`,
  ];
  const cacheDir = path.join(appDir, '.cache', 'electron');
  fs.mkdirSync(cacheDir, { recursive: true });
  const zipPath = path.join(cacheDir, fileName);
  let lastError = null;
  for (const url of urls) {
    try {
      fs.rmSync(zipPath, { force: true });
      await download(url, zipPath);
      lastError = null;
      break;
    } catch (err) {
      lastError = err;
      console.warn(`[kagent] download failed: ${err.message}`);
    }
  }
  if (lastError) throw lastError;
  const checksumsFile = path.join(electronDir, 'checksums.json');
  if (fs.existsSync(checksumsFile)) {
    const checksums = JSON.parse(fs.readFileSync(checksumsFile, 'utf8'));
    const expected = checksums[fileName];
    if (!expected) throw new Error(`No checksum entry for ${fileName}`);
    const actual = await digest(zipPath);
    if (actual.toLowerCase() !== String(expected).toLowerCase()) {
      fs.rmSync(zipPath, { force: true });
      throw new Error(`Electron checksum mismatch for ${fileName}`);
    }
    console.log('[kagent] Electron SHA-256 verified');
  }
  fs.rmSync(distDir, { recursive: true, force: true });
  fs.mkdirSync(distDir, { recursive: true });
  const result = spawnSync('tar.exe', ['-xf', zipPath, '-C', distDir], { stdio: 'inherit' });
  if (result.status !== 0) {
    throw new Error(`Unable to extract Electron zip (tar exit ${result.status})`);
  }
  fs.writeFileSync(pathFile, 'electron.exe', 'ascii');
  if (!fs.existsSync(exePath)) throw new Error('Electron extraction did not produce electron.exe');
  console.log('[kagent] Electron runtime is ready.');
}

main().catch((err) => {
  console.error('[kagent] Electron runtime setup failed:', err.message);
  console.error('[kagent] Set KAGENT_SKIP_ELECTRON_DOWNLOAD=1 to skip, or run `node node_modules/electron/install.js` manually.');
  process.exitCode = 1;
});

