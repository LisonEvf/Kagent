'use strict';

/**
 * Kagent Electron 主进程。
 *
 * 职责边界对齐 tdxview：
 *  - renderer 只跑 React/Vite 产物，sandbox + contextIsolation，不能直接访问 Node；
 *  - preload 只暴露窗口控制、桌面信息和 JSON-RPC 转发（window.kagentDesktop）；
 *  - Python 后端是独立子进程（开发态 `python -m kagent.desktop`，打包态
 *    `resources/backend/Kagent-backend.exe`），经 stdin/stdout JSON Lines 通信；
 *  - main 不承载业务逻辑，也不监听任何 HTTP 端口。
 *
 * 用户数据目录仍由 Python 侧 `kagent.paths` 决定（%LOCALAPPDATA%/Kagent/data）；
 * Electron 自己的 profile 放到 %LOCALAPPDATA%/Kagent/electron，便于整体排查。
 */

const { app, BrowserWindow, Menu, Tray, dialog, ipcMain } = require('electron');
const { spawn, spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline');
const { pathToFileURL } = require('node:url');

const APP_TITLE = 'Kagent';
const APP_ID = 'com.kagent.desktop';
const IS_WIN = process.platform === 'win32';
const DEBUG = process.argv.includes('--debug') || process.env.KAGENT_DESKTOP_DEBUG === '1';
const START_HIDDEN = process.argv.includes('--hidden');
// Python lifespan 要依次停 scheduler / FastTicker / opentdxd；1.8s 不够，
// 过早 child.kill() 会留下孤儿 tdx_server，占住 state.duckdb 让下次启动失败。
const BACKEND_STOP_TIMEOUT_MS = 15_000;

let mainWindow = null;
let backend = null;
let tray = null;
let quitting = false;
let logStream = null;
let logDir = '';

function appDataRoot() {
  const base = process.env.LOCALAPPDATA || app.getPath('appData');
  return path.join(base, 'Kagent');
}

function configureUserData() {
  const root = appDataRoot();
  logDir = path.join(root, 'logs');
  fs.mkdirSync(logDir, { recursive: true });
  const electronProfile = path.join(root, 'electron');
  fs.mkdirSync(electronProfile, { recursive: true });
  app.setPath('userData', electronProfile);
  app.setName(APP_TITLE);
}

function openLog() {
  try {
    logStream = fs.createWriteStream(path.join(logDir, 'desktop.log'), { flags: 'a' });
  } catch (err) {
    logStream = null;
  }
}

function log(...args) {
  const line = `[${new Date().toISOString()}] ${args
    .map((v) => (v instanceof Error ? v.stack || v.message : String(v)))
    .join(' ')}`;
  if (logStream) logStream.write(line + '\n');
  if (!app.isPackaged) process.stderr.write(line + '\n');
}

function readArg(argv, name) {
  for (let i = 0; i < argv.length; i += 1) {
    const item = argv[i];
    if (item === name) return argv[i + 1] ?? null;
    if (item.startsWith(`${name}=`)) return item.slice(name.length + 1);
  }
  return null;
}

function normalizeEdition(raw) {
  const value = String(raw || '').trim().toLowerCase();
  if (!value) return '';
  if (['local', 'standalone', 'offline', 'desktop'].includes(value)) return 'local';
  if (['cloud', 'gateway'].includes(value)) return 'cloud';
  throw new Error(`edition 必须是 local 或 cloud：${raw}`);
}

function resolveEdition(argv) {
  const cli = normalizeEdition(readArg(argv, '--edition'));
  if (cli) return cli;
  const env = normalizeEdition(process.env.KAGENT_EDITION);
  if (env) return env;
  if (app.isPackaged) {
    const exe = path.basename(process.execPath).toLowerCase();
    if (exe.includes('local')) return 'local';
    if (exe.includes('cloud')) return 'cloud';
    for (const candidate of [
      path.join(path.dirname(process.execPath), 'edition.txt'),
      path.join(process.resourcesPath, 'edition.txt'),
    ]) {
      try {
        if (fs.existsSync(candidate)) {
          const fromFile = normalizeEdition(fs.readFileSync(candidate, 'utf8'));
          if (fromFile) return fromFile;
        }
      } catch (err) {
        log('读取 edition.txt 失败：', err);
      }
    }
  }
  return 'local';
}

function resolveDevUrl() {
  const raw = String(process.env.KAGENT_DEV_URL || '').trim();
  if (!raw) return '';
  try {
    const url = new URL(raw);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return '';
    return url.toString();
  } catch {
    return '';
  }
}

function resolveLaunchSpec(edition, argv) {
  const args = ['--edition', edition];
  const remote = readArg(argv, '--remote-url') || process.env.KAGENT_REMOTE_URL;
  if (edition === 'cloud' && remote) args.push('--remote-url', String(remote));
  if (app.isPackaged) {
    const cwd = path.join(process.resourcesPath, 'backend');
    const exe = path.join(cwd, IS_WIN ? 'Kagent-backend.exe' : 'Kagent-backend');
    return { command: exe, args, cwd };
  }
  return {
    command: process.env.KAGENT_PYTHON || 'python',
    args: ['-u', '-m', 'kagent.desktop', ...args],
    cwd: path.resolve(__dirname, '..', '..'),
  };
}

function ipcError(id, message, code = 'backend_unavailable', retryable = false) {
  return {
    jsonrpc: '2.0',
    id: id ?? null,
    error: { code: -32000, message, data: { code, retryable } },
  };
}

function killProcessTree(child) {
  if (!child) return;
  if (IS_WIN && child.pid) {
    try {
      // Windows 的 child.kill() 只杀 Python；用 taskkill /T 连同 opentdxd
      // 等孙进程一起收掉，避免残留 daemon 锁住 state.duckdb。
      spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], {
        stdio: 'ignore', windowsHide: true,
      });
      return;
    } catch { /* fall through to child.kill */ }
  }
  try { child.kill(); } catch { /* ignore */ }
}

class BackendBridge {
  constructor(spec, options = {}) {
    this.spec = spec;
    this.onExit = options.onExit || (() => {});
    this.child = null;
    this.ready = false;
    this.info = null;
    this.stopping = false;
    this.pending = new Map();
    this.startResolve = null;
    this.startReject = null;
    this.startTimer = null;
    this.stderr = null;
  }

  start() {
    return new Promise((resolve, reject) => {
      this.startResolve = resolve;
      this.startReject = reject;
      if (this.info) {
        resolve(this.info);
        return;
      }
      try {
        this.child = spawn(this.spec.command, this.spec.args, {
          cwd: this.spec.cwd,
          env: {
            ...process.env,
            PYTHONUTF8: '1',
            PYTHONIOENCODING: 'utf-8',
            PYTHONUNBUFFERED: '1',
            KAGENT_DESKTOP: '1',
          },
          stdio: ['pipe', 'pipe', 'pipe'],
          windowsHide: true,
        });
      } catch (err) {
        this._failStart(err);
        return;
      }

      this.startTimer = setTimeout(() => {
        this._failStart(new Error('本地后端启动超时（300 秒）'));
        try { this.child.kill(); } catch { /* ignore */ }
      }, 300_000);

      try {
        this.stderr = fs.createWriteStream(path.join(logDir, 'backend.log'), { flags: 'a' });
      } catch {
        this.stderr = null;
      }

      const rl = readline.createInterface({ input: this.child.stdout });
      rl.on('line', (line) => this._onLine(line));
      this.child.stderr.setEncoding('utf8');
      this.child.stderr.on('data', (chunk) => {
        if (this.stderr) this.stderr.write(chunk);
        if (!app.isPackaged) process.stderr.write(chunk);
      });
      this.child.on('error', (err) => {
        log('后端进程启动失败：', err);
        this._failStart(err);
      });
      this.child.on('exit', (code, signal) => {
        this._onExit(code, signal);
      });
    });
  }

  _failStart(err) {
    if (!this.startReject) return;
    const reject = this.startReject;
    this.startReject = null;
    this.startResolve = null;
    if (this.startTimer) clearTimeout(this.startTimer);
    reject(err);
  }

  _onLine(line) {
    const text = String(line || '').trim();
    if (!text) return;
    let msg;
    try {
      msg = JSON.parse(text);
    } catch {
      log('后端 stdout 出现非 JSON 行（已忽略）：', text.slice(0, 300));
      return;
    }
    if (msg.type === 'ready') {
      this.ready = true;
      this.info = msg;
      if (this.startTimer) clearTimeout(this.startTimer);
      const resolve = this.startResolve;
      this.startResolve = null;
      this.startReject = null;
      if (resolve) resolve(msg);
      return;
    }
    if (msg.type === 'fatal') {
      const err = new Error(msg.message || '本地后端启动失败');
      err.exitCode = Number(msg.exitCode) || 2;
      if (!this.ready) this._failStart(err);
      else log('后端 fatal：', text);
      return;
    }
    if (Object.prototype.hasOwnProperty.call(msg, 'id')) {
      const key = String(msg.id);
      const pending = this.pending.get(key);
      if (!pending) return;
      this.pending.delete(key);
      clearTimeout(pending.timer);
      pending.resolve(msg);
    } else {
      log('未知的后端消息：', text.slice(0, 500));
    }
  }

  rpc(payload) {
    const id = payload && typeof payload === 'object' ? payload.id : null;
    if (!this.child || !this.ready || this.child.exitCode !== null || !this.child.stdin.writable) {
      return Promise.resolve(ipcError(id, '本地后端未就绪', 'backend_unavailable', true));
    }
    const key = String(id);
    if (id == null) {
      try { this.child.stdin.write(`${JSON.stringify(payload)}\n`); } catch (err) { log('写入后端失败：', err); }
      return Promise.resolve(null);
    }
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        this.pending.delete(key);
        resolve(ipcError(id, '本地后端响应超时', 'backend_timeout', true));
      }, 610_000);
      this.pending.set(key, { resolve, timer });
      try {
        this.child.stdin.write(`${JSON.stringify(payload)}\n`);
      } catch (err) {
        this.pending.delete(key);
        clearTimeout(timer);
        log('写入后端失败：', err);
        resolve(ipcError(id, '写入本地后端失败', 'backend_write_failed', true));
      }
    });
  }

  _onExit(code, signal) {
    const wasReady = this.ready;
    this.ready = false;
    for (const [, p] of this.pending) {
      clearTimeout(p.timer);
      p.resolve(ipcError(null, '本地后端进程已退出', 'backend_exited', true));
    }
    this.pending.clear();
    if (this.stderr) {
      try { this.stderr.end(); } catch { /* ignore */ }
      this.stderr = null;
    }
    if (this.startReject) {
      this._failStart(new Error(`本地后端启动失败（退出码 ${code ?? signal ?? '未知'}）`));
    }
    if (!this.stopping && wasReady) {
      log(`后端进程意外退出 code=${code} signal=${signal}`);
      this.onExit(code, signal);
    }
  }

  async stop() {
    this.stopping = true;
    if (!this.child || this.child.exitCode !== null) return;
    const child = this.child;
    try { child.stdin.end(); } catch { /* ignore */ }
    await new Promise((resolve) => {
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        resolve();
      };
      const timer = setTimeout(() => {
        log(`后端 ${BACKEND_STOP_TIMEOUT_MS}ms 内未退出，强制结束进程树`);
        killProcessTree(child);
        finish();
      }, BACKEND_STOP_TIMEOUT_MS);
      child.once('exit', finish);
    });
  }
}

function loadingPage() {
  return path.join(__dirname, 'loading.html');
}

function isAllowedNavigation(target, current, devUrl) {
  const baseOf = (raw) => {
    try {
      const u = new URL(raw);
      u.hash = '';
      u.search = '';
      return u.href;
    } catch {
      return '';
    }
  };
  const t = baseOf(target);
  const c = baseOf(current);
  if (!t) return false;
  if (t === c) return true;
  const allowed = new Set([
    pathToFileURL(loadingPage()).href,
    pathToFileURL(path.resolve(__dirname, '..', 'dist', 'index.html')).href,
  ]);
  if (allowed.has(t)) return true;
  if (devUrl) {
    try {
      if (new URL(t).origin === new URL(devUrl).origin) return true;
    } catch { /* ignore */ }
  }
  return false;
}

function createWindow() {
  const iconPath = path.resolve(__dirname, '..', '..', 'assets', 'kagent.ico');
  mainWindow = new BrowserWindow({
    width: 1480,
    height: 920,
    minWidth: 1024,
    minHeight: 640,
    show: false,
    frame: false,
    backgroundColor: '#071118',
    title: APP_TITLE,
    icon: fs.existsSync(iconPath) ? iconPath : undefined,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
      devTools: !app.isPackaged || DEBUG,
    },
  });

  mainWindow.once('ready-to-show', () => {
    // 开机自启（--hidden）时只进托盘，不抢用户当前窗口；手动启动仍照常显示。
    if (mainWindow && !mainWindow.isDestroyed() && !(START_HIDDEN && tray)) mainWindow.show();
  });
  mainWindow.on('maximize', () => mainWindow?.webContents.send('window:maximized', true));
  mainWindow.on('unmaximize', () => mainWindow?.webContents.send('window:maximized', false));
  mainWindow.on('closed', () => { mainWindow = null; });
  // 关闭窗口 = 最小化到托盘，而不是退出：pulse 后台线程只有在 Electron
  // 主进程与 Python sidecar 都活着时才会继续做盘中验证 / 收盘冻结。
  // 真正退出走托盘菜单「退出 Kagent」（app.quit → before-quit 停 sidecar）。
  mainWindow.on('close', (event) => {
    if (quitting || !tray) return;
    event.preventDefault();
    mainWindow.hide();
  });
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  mainWindow.webContents.on('will-attach-webview', (event) => event.preventDefault());
  mainWindow.webContents.on('will-navigate', (event, url) => {
    const current = mainWindow?.webContents.getURL() || '';
    if (!isAllowedNavigation(String(url || ''), current, resolveDevUrl())) event.preventDefault();
  });
  mainWindow.webContents.on('did-fail-load', (_event, code, desc, url) => {
    log(`页面加载失败 code=${code} ${desc} ${url}`);
  });
  mainWindow.webContents.on('console-message', (...args) => {
    const details = args[0] && typeof args[0] === 'object' && 'message' in args[0] ? args[0] : null;
    const level = Number(details ? details.level : args[1]);
    const message = String(details ? details.message : args[2] ?? '');
    if (level >= 2) log(`renderer console [${level}]: ${message}`);
  });
  void mainWindow.loadFile(loadingPage());
}

function showMainWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

function autoStartEnabled() {
  if (!(IS_WIN && app.isPackaged)) return false;
  try {
    return Boolean(app.getLoginItemSettings().openAtLogin);
  } catch {
    return false;
  }
}

function setAutoStart(enabled) {
  if (!(IS_WIN && app.isPackaged)) return;
  try {
    app.setLoginItemSettings({
      openAtLogin: Boolean(enabled),
      path: process.execPath,
      args: enabled ? ['--hidden'] : [],
    });
  } catch (err) {
    log('设置开机自启失败：', err);
  }
}

function createTray() {
  if (tray) return;
  const iconPath = path.resolve(__dirname, '..', '..', 'assets', 'kagent.ico');
  if (!fs.existsSync(iconPath)) {
    log('托盘图标不存在，关闭窗口仍直接退出');
    return;
  }
  try {
    tray = new Tray(iconPath);
    tray.setToolTip(`${APP_TITLE} · 后台运行中（关闭窗口不退出，仍会做盘中验证与收盘对账）`);
    const refreshMenu = () => {
      if (!tray) return;
      tray.setContextMenu(Menu.buildFromTemplate([
        { label: '打开 Kagent', click: showMainWindow },
        { type: 'separator' },
        {
          label: '开机自启（最小化到托盘）',
          type: 'checkbox',
          checked: autoStartEnabled(),
          enabled: IS_WIN && app.isPackaged,
          click: (item) => {
            setAutoStart(Boolean(item.checked));
            refreshMenu();
          },
        },
        { type: 'separator' },
        { label: '退出 Kagent', click: () => app.quit() },
      ]));
    };
    refreshMenu();
    tray.on('click', showMainWindow);
    tray.on('double-click', showMainWindow);
    log('托盘已就绪：关闭窗口将最小化到托盘');
  } catch (err) {
    tray = null;
    log('托盘创建失败：', err);
  }
}

async function loadFrontend(edition, info, devUrl) {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  const machine = edition === 'cloud' && info?.machine_code ? String(info.machine_code) : '';
  if (devUrl) {
    const url = new URL(devUrl);
    if (machine) url.searchParams.set('kagent_machine', machine);
    await mainWindow.loadURL(url.toString());
  } else {
    const index = path.resolve(__dirname, '..', 'dist', 'index.html');
    if (!fs.existsSync(index)) {
      throw new Error(`找不到前端产物：${index}。先执行 cd frontend && npm run build`);
    }
    await mainWindow.loadFile(index, machine ? { query: { kagent_machine: machine } } : undefined);
  }
  log(`renderer loaded: ${mainWindow.webContents.getURL()}`);
}

function registerIpc() {
  ipcMain.handle('kagent:rpc', async (_event, payload) => {
    if (!backend) return ipcError(payload?.id, '本地后端尚未启动', 'backend_unavailable', true);
    return backend.rpc(payload);
  });

  ipcMain.handle('kagent:window', (event, cmd) => {
    const win = BrowserWindow.fromWebContents(event.sender);
    if (!win || win !== mainWindow) return { ok: false, error: 'window not ready' };
    try {
      if (cmd === 'minimize') win.minimize();
      else if (cmd === 'maximize') win.maximize();
      else if (cmd === 'restore') win.unmaximize();
      else if (cmd === 'toggle_maximize') {
        if (win.isMaximized()) win.unmaximize();
        else win.maximize();
      } else if (cmd === 'close') win.close();
      else if (cmd === 'state') return { ok: true, maximized: win.isMaximized() };
      else return { ok: false, error: `unknown cmd: ${cmd}` };
      return { ok: true, maximized: win.isMaximized() };
    } catch (err) {
      log(`window cmd ${cmd} 失败：`, err);
      return { ok: false, error: err instanceof Error ? err.message : String(err) };
    }
  });

  ipcMain.handle('kagent:info', () => ({
    desktop: true,
    title: APP_TITLE,
    version: app.getVersion(),
    bridge: true,
    electron: process.versions.electron,
    chrome: process.versions.chrome,
    node: process.versions.node,
  }));
}

function fatal(message, exitCode = 2) {
  const text = String(message || 'Kagent 启动失败');
  log(text);
  try {
    dialog.showErrorBox('Kagent 启动失败', text);
  } catch {
    /* 无桌面会话时仍落到日志 */
  }
  app.exit(exitCode);
}

async function main() {
  configureUserData();
  openLog();
  registerIpc();

  let edition;
  try {
    edition = resolveEdition(process.argv);
  } catch (err) {
    fatal(err instanceof Error ? err.message : String(err), 2);
    return;
  }
  const devUrl = resolveDevUrl();
  log(`Kagent Electron start edition=${edition} packaged=${app.isPackaged} version=${app.getVersion()}`);
  createWindow();
  createTray();
  if (START_HIDDEN && tray) log('以 --hidden 启动：仅驻留托盘');

  const spec = resolveLaunchSpec(edition, process.argv);
  backend = new BackendBridge(spec, {
    onExit: (code, signal) => {
      if (quitting) return;
      try {
        dialog.showErrorBox(
          'Kagent 后端已退出',
          `本地后端进程意外退出（code=${code ?? signal ?? '未知'}）。\n日志：${path.join(logDir, 'backend.log')}`,
        );
      } catch { /* ignore */ }
      app.quit();
    },
  });

  let ready;
  try {
    ready = await backend.start();
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    fatal(`${msg}\n日志目录：${logDir}`, err?.exitCode || 2);
    return;
  }
  try {
    await loadFrontend(edition, ready, devUrl);
  } catch (err) {
    fatal(err instanceof Error ? err.message : String(err), 2);
    return;
  }
  if (DEBUG) mainWindow?.webContents.openDevTools({ mode: 'detach' });

  // 打包/自动冒烟：可选截屏并写结果（只在显式设置环境变量时启用）。
  const smokeShot = process.env.KAGENT_ELECTRON_SMOKE_SCREENSHOT;
  const smokeResult = process.env.KAGENT_ELECTRON_SMOKE_RESULT;
  if (smokeShot || smokeResult) {
    const delay = Number(process.env.KAGENT_ELECTRON_SMOKE_DELAY_MS || 8000);
    setTimeout(async () => {
      try {
        const info = await mainWindow.webContents.executeJavaScript(`(async () => {
          let maxEvents = 0;
          const off = window.kagentDesktop.onMaximizeChange(() => { maxEvents += 1; });
          const initial = await window.kagentDesktop.windowCmd('state');
          await window.kagentDesktop.windowCmd('toggle_maximize');
          await new Promise((resolve) => setTimeout(resolve, 350));
          const toggled = await window.kagentDesktop.windowCmd('state');
          await window.kagentDesktop.windowCmd('toggle_maximize');
          await new Promise((resolve) => setTimeout(resolve, 350));
          const restored = await window.kagentDesktop.windowCmd('state');
          if (typeof off === 'function') off();
          return JSON.stringify({
            transport: window.__kagentTransportKind,
            title: document.title,
            desktop: Boolean(window.kagentDesktop),
            text: (document.body.innerText || '').slice(0, 300),
            window: { initial, toggled, restored, maxEvents },
          });
        })()`);
        if (smokeShot) {
          const image = await mainWindow.webContents.capturePage();
          fs.mkdirSync(path.dirname(smokeShot), { recursive: true });
          fs.writeFileSync(smokeShot, image.toPNG());
        }
        if (smokeResult) {
          fs.writeFileSync(smokeResult, JSON.stringify({
            ok: true,
            url: mainWindow.webContents.getURL(),
            page: JSON.parse(info),
          }, null, 2));
        }
      } catch (err) {
        log('Electron smoke 失败：', err);
        if (smokeResult) {
          try {
            fs.writeFileSync(smokeResult, JSON.stringify({
              ok: false,
              error: err instanceof Error ? err.message : String(err),
            }, null, 2));
          } catch { /* ignore */ }
        }
      } finally {
        app.quit();
      }
    }, Number.isFinite(delay) ? Math.max(500, delay) : 8000);
  }
}

app.on('before-quit', (event) => {
  if (quitting) return;
  event.preventDefault();
  quitting = true;
  void (async () => {
    try { await backend?.stop(); } catch (err) { log('停止后端失败：', err); }
    app.exit(0);
  })();
});

app.on('window-all-closed', () => {
  // 托盘常驻时，关窗不应触发退出；没有托盘（图标缺失等）才回退旧行为。
  if (!tray) app.quit();
});

app.on('second-instance', () => {
  if (!mainWindow) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
});

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.whenReady().then(main).catch((err) => {
    fatal(err instanceof Error ? err.stack || err.message : String(err), 2);
  });
}
