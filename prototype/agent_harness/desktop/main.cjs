'use strict';

const {
  app,
  BrowserWindow,
  Menu,
  dialog,
  ipcMain,
  screen,
  shell,
} = require('electron');
const { spawn } = require('child_process');
const fs = require('fs');
const http = require('http');
const net = require('net');
const os = require('os');
const path = require('path');
const { fileURLToPath } = require('url');
const { startRealStack } = require('./real-stack.cjs');

const APP_NAME = 'WebGIS Agent Workbench';
app.setName(APP_NAME);

const userDataDir = process.env.WEBGIS_DESKTOP_USER_DATA || path.join(os.homedir(), '.webgis-agent-harness-desktop');
fs.mkdirSync(userDataDir, { recursive: true });
app.setPath('userData', userDataDir);
app.setPath('logs', path.join(userDataDir, 'logs'));

const logPath = path.join(userDataDir, 'backend.log');
const statePath = path.join(userDataDir, 'window-state.json');

let mainWindow = null;
let backendProcess = null;
let backendUrl = '';
let backendHealthUrl = '';
let backendPort = null;
let backendStartPromise = null;
let realStack = null;
let realMode = false;
let localDesktopToken = '';
let logStream = null;
let logTail = '';
let isQuitting = false;

function safeJsonRead(file) {
  try { return JSON.parse(fs.readFileSync(file, 'utf-8')); } catch (_) { return null; }
}

function walkUpForRepo(startDirs) {
  const visited = new Set();
  for (const start of startDirs.filter(Boolean)) {
    let cur = path.resolve(start);
    for (let i = 0; i < 12; i++) {
      if (visited.has(cur)) break;
      visited.add(cur);
      const hasProto = fs.existsSync(path.join(cur, 'prototype', 'agent_harness', '__main__.py'));
      const hasVenv = fs.existsSync(path.join(cur, '.venv'));
      if (hasProto && (hasVenv || i === 0)) return cur;
      const parent = path.dirname(cur);
      if (parent === cur) break;
      cur = parent;
    }
  }
  return '';
}

function resolvePythonModuleRoot() {
  // Packaged via extraResources (desktop/.backend-stage/*).
  const packaged = path.join(process.resourcesPath || '', 'backend');
  if (fs.existsSync(path.join(packaged, 'prototype', 'agent_harness', '__main__.py'))) {
    return packaged;
  }
  // F382：与 real-stack.cjs 同口径——只信任应用自身锚点（__dirname 上溯）、显式
  // WEBGIS_REPO_ROOT 与可执行文件目录；不再信任 process.cwd()（这个目录会进 PYTHONPATH）。
  const repo = walkUpForRepo([
    path.resolve(__dirname, '..', '..', '..'),
    process.env.WEBGIS_REPO_ROOT,
    path.dirname(app.getPath('exe')),
  ]);
  if (repo) return repo;
  return path.resolve(__dirname, '..', '..', '..');
}

function resolveRepoRoot(moduleRoot) {
  // F382：同上，不信任 process.cwd()。
  const fromRepo = walkUpForRepo([
    moduleRoot,
    process.env.WEBGIS_REPO_ROOT,
    path.dirname(app.getPath('exe')),
  ]);
  return fromRepo || moduleRoot;
}

function resolvePython(repoRoot) {
  if (process.env.WEBGIS_PYTHON && fs.existsSync(process.env.WEBGIS_PYTHON)) {
    return process.env.WEBGIS_PYTHON;
  }
  const venvPython = process.platform === 'win32'
    ? path.join(repoRoot, '.venv', 'Scripts', 'python.exe')
    : path.join(repoRoot, '.venv', 'bin', 'python');
  if (fs.existsSync(venvPython)) return venvPython;
  return 'python';
}

function pickFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const address = server.address();
      const port = address && typeof address === 'object' ? address.port : 0;
      server.close(() => (port ? resolve(port) : reject(new Error('failed to allocate local port'))));
    });
  });
}

function fetchHealthUrl(fullUrl) {
  return new Promise((resolve) => {
    if (!fullUrl) { resolve(false); return; }
    const req = http.get(fullUrl, { timeout: 1500 }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.on('timeout', () => { req.destroy(); resolve(false); });
  });
}

function fetchHealth(url) {
  return fetchHealthUrl(url ? `${url}/api/health` : '');
}

function appendLog(text) {
  logTail = (logTail + text).slice(-12000);
  if (logStream) {
    try { logStream.write(text); } catch (_) { /* ignore */ }
  }
}

function sendToWindow(channel, payload) {
  if (mainWindow && !mainWindow.isDestroyed()) {
    try { mainWindow.webContents.send(channel, payload); } catch (_) { /* ignore */ }
  }
}

function notifyLoading(progress) {
  sendToWindow('desktop:loading-progress', progress);
}

function notifyBackendStatus(status) {
  sendToWindow('desktop:backend-status', {
    ...status,
    backendUrl,
    port: backendPort,
  });
}

async function stopBackend() {
  if (realStack) {
    const stack = realStack;
    realStack = null;
    localDesktopToken = '';
    const stream = logStream;
    logStream = null;
    try { await stack.stop(); } catch (_) { /* ignore */ }
    try { if (stream) stream.end(); } catch (_) { /* ignore */ }
    backendProcess = null;
    notifyBackendStatus({ state: 'stopped' });
    return;
  }
  const child = backendProcess;
  backendProcess = null;
  if (!child) return;
  const stream = logStream;
  logStream = null;
  await new Promise((resolve) => {
    let finished = false;
    const finish = () => {
      if (finished) return;
      finished = true;
      try { if (stream) stream.end(); } catch (_) { /* ignore */ }
      resolve();
    };
    child.once('exit', finish);
    try { child.kill(); } catch (_) { finish(); return; }
    setTimeout(() => {
      if (finished) return;
      if (process.platform === 'win32' && child.pid) {
        try {
          spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
        } catch (_) { /* ignore */ }
      } else {
        try { child.kill('SIGKILL'); } catch (_) { /* ignore */ }
      }
      setTimeout(finish, 1500);
    }, 2000);
  });
  notifyBackendStatus({ state: 'stopped' });
}

async function startBackend({ loadAfterStart = false } = {}) {
  if (backendStartPromise) return backendStartPromise;
  backendStartPromise = doStartBackend(loadAfterStart)
    .catch(async (err) => {
      await stopBackend();
      throw err;
    })
    .finally(() => {
      backendStartPromise = null;
    });
  return backendStartPromise;
}

async function doStartBackend(loadAfterStart) {
  // F384：real 模式强依赖源码 checkout 的 .venv 与 frontend/node_modules/next，安装包并不
  // 携带它们——打包安装版默认 real 必然启动失败。打包态（app.isPackaged）默认改为自包含
  // 的 prototype 模式（随包带 Python 源码 + MapLibre）；开发态（npm start）仍默认 real。
  // 打包版要跑真实栈：显式 WEBGIS_DESKTOP_MODE=real 并用 WEBGIS_REPO_ROOT 指向源码 checkout。
  const mode = process.env.WEBGIS_DESKTOP_MODE || (app.isPackaged ? 'prototype' : 'real');
  realMode = mode !== 'prototype';
  if (realMode) {
    if (realStack && backendUrl && await fetchHealthUrl(backendHealthUrl)) {
      if (loadAfterStart) await navigateToBackend();
      return getBackendInfo(true);
    }
    await stopBackend();
    logTail = '';
    fs.mkdirSync(userDataDir, { recursive: true });
    logStream = fs.createWriteStream(logPath, { flags: 'a' });
    appendLog(`\n=== ${new Date().toISOString()} start REAL web stack (mode=${mode}) ===\n`);
    notifyLoading({ stage: 'real-stack', message: '正在启动真实 WebGIS 栈（Redis + FastAPI + Next.js）…', detail: '不再使用静态假面板' });
    const stack = startRealStack({
      userDataDir,
      log: appendLog,
      progress: (p) => notifyLoading({ stage: p.step, message: p.message, percent: p.percent }),
    });
    realStack = stack;
    try {
      const info = await stack.start();
      localDesktopToken = info.localToken || '';
      backendUrl = info.url;
      backendHealthUrl = `${info.backendUrl}/api/v1/health`;
      backendPort = Number(new URL(info.url).port) || null;
      notifyLoading({ stage: 'ready', message: '真实 Web 版已就绪，正在打开…' });
      notifyBackendStatus({ state: 'ready' });
      if (loadAfterStart) await navigateToBackend();
      return getBackendInfo(true);
    } catch (err) {
      realStack = null;
      try { await stack.stop(); } catch (_) { /* ignore */ }
      throw err;
    }
  }
  if (backendProcess && backendProcess.exitCode === null && backendUrl && await fetchHealth(backendUrl)) {
    if (loadAfterStart) await navigateToBackend();
    return getBackendInfo(false);
  }
  await stopBackend();

  const moduleRoot = resolvePythonModuleRoot();
  const repoRoot = resolveRepoRoot(moduleRoot);
  const python = resolvePython(repoRoot);
  const packagedMaplibre = path.join(process.resourcesPath || '', 'maplibre');
  const mapLibreDir = fs.existsSync(path.join(packagedMaplibre, 'maplibre-gl.mjs'))
    ? packagedMaplibre
    : path.join(repoRoot, 'frontend', 'node_modules', 'maplibre-gl', 'dist');
  const port = await pickFreePort();
  backendPort = port;
  backendUrl = `http://127.0.0.1:${port}`;
  const dbPath = path.join(userDataDir, 'prototype.sqlite3');
  logTail = '';

  fs.mkdirSync(userDataDir, { recursive: true });
  logStream = fs.createWriteStream(logPath, { flags: 'a' });
  const args = [
    '-m', 'prototype.agent_harness',
    '--host', '127.0.0.1',
    '--port', String(port),
    '--db', dbPath,
  ];
  appendLog(`\n=== ${new Date().toISOString()} spawn ${python} ${args.join(' ')} (cwd=${moduleRoot}) ===\n`);

  notifyLoading({ stage: 'python', message: '正在启动 Python Agent Harness 后端…', detail: `${python}\n${args.join(' ')}` });

  let spawnError = null;
  const child = spawn(python, args, {
    cwd: moduleRoot,
    env: {
      ...process.env,
      PYTHONUNBUFFERED: '1',
      PYTHONIOENCODING: 'utf-8',
      PYTHONDONTWRITEBYTECODE: '1',
      AGENT_HARNESS_MAPLIBRE_DIR: mapLibreDir,
      PYTHONPATH: [moduleRoot, process.env.PYTHONPATH].filter(Boolean).join(path.delimiter),
    },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });
  backendProcess = child;

  child.stdout.on('data', (chunk) => appendLog(chunk.toString('utf-8')));
  child.stderr.on('data', (chunk) => appendLog(chunk.toString('utf-8')));
  child.on('error', (err) => {
    spawnError = err;
    appendLog(`\n[spawn error] ${err.stack || err.message || err}\n`);
  });
  child.on('exit', (code, signal) => {
    appendLog(`\n[backend exit] code=${code} signal=${signal}\n`);
    if (backendProcess === child) {
      backendProcess = null;
      notifyBackendStatus({ state: isQuitting ? 'stopped' : 'exited', exitCode: code });
    }
  });

  const deadline = Date.now() + 45000;
  while (Date.now() < deadline) {
    if (spawnError) {
      throw new Error(`无法启动 Python 可执行文件：${spawnError.message}\n${logTail.slice(-3000)}`);
    }
    if (child.exitCode !== null) {
      throw new Error(`后端进程提前退出（exit=${child.exitCode}）。\n${logTail.slice(-4000)}`);
    }
    if (await fetchHealth(backendUrl)) {
      notifyLoading({ stage: 'ready', message: '后端已就绪，正在打开 Workbench…' });
      notifyBackendStatus({ state: 'ready' });
      if (loadAfterStart) await navigateToBackend();
      return getBackendInfo(true);
    }
    await new Promise((resolve) => setTimeout(resolve, 350));
  }
  throw new Error(`后端健康检查超时。\n${logTail.slice(-4000)}`);
}

async function navigateToBackend() {
  if (mainWindow && !mainWindow.isDestroyed() && backendUrl) {
    await mainWindow.loadURL(backendUrl);
  }
}

function getBackendInfo(ready = false) {
  return {
    appName: APP_NAME,
    isDesktop: true,
    backendUrl,
    port: backendPort,
    backendReady: ready,
    electron: process.versions.electron,
    chrome: process.versions.chrome,
    logPath,
  };
}

function saveWindowState() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  try {
    const state = {
      maximized: mainWindow.isMaximized(),
      bounds: mainWindow.getNormalBounds(),
    };
    fs.writeFileSync(statePath, JSON.stringify(state, null, 2), 'utf-8');
  } catch (_) { /* ignore */ }
}

async function createWindow() {
  const display = screen.getPrimaryDisplay().workAreaSize;
  const saved = safeJsonRead(statePath);
  const width = Math.min(saved?.bounds?.width || 1440, display.width);
  const height = Math.min(saved?.bounds?.height || 940, display.height);
  const options = {
    width,
    height,
    minWidth: 1080,
    minHeight: 700,
    title: APP_NAME,
    backgroundColor: '#f3f3f3',
    icon: path.join(__dirname, 'assets', 'icon.png'),
    autoHideMenuBar: false,
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
      backgroundThrottling: false,
    },
  };
  if (saved?.bounds && Number.isFinite(saved.bounds.x) && Number.isFinite(saved.bounds.y)) {
    options.x = saved.bounds.x;
    options.y = saved.bounds.y;
  }

  mainWindow = new BrowserWindow(options);
  mainWindow.webContents.on('will-navigate', (event, targetUrl) => {
    // F309：精确 origin / loading.html 白名单，拒绝 userinfo 与任意 file:// 导航。
    if (isTrustedAppUrl(targetUrl)) return;
    event.preventDefault();
    try {
      const u = new URL(targetUrl);
      if ((u.protocol === 'https:' || u.protocol === 'http:') && !u.username && !u.password) {
        shell.openExternal(targetUrl);
      }
    } catch (_) { /* ignore malformed */ }
  });
  if (saved?.maximized) mainWindow.maximize();
  mainWindow.once('ready-to-show', () => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.show();
  });
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    // F309：旧 `url.startsWith(backendUrl)` 可被 `http://127.0.0.1:<port>@evil/` 绕过，
    // 且子窗口默认继承 preload。改为解析后精确 origin 比对；其余一律 deny 子窗口，
    // 仅把合法 http(s) 交给系统浏览器（不暴露 agentDesktop 桥）。
    let exactTrusted = false;
    try {
      const u = new URL(url);
      if (!u.username && !u.password && u.protocol !== 'file:' && backendUrl) {
        exactTrusted = u.origin === new URL(backendUrl).origin;
      }
    } catch (_) { exactTrusted = false; }
    if (exactTrusted) return { action: 'allow' };
    try {
      const u = new URL(url);
      if ((u.protocol === 'https:' || u.protocol === 'http:') && !u.username && !u.password) {
        shell.openExternal(url);
      }
    } catch (_) { /* ignore */ }
    return { action: 'deny' };
  });
  mainWindow.on('close', saveWindowState);
  mainWindow.on('closed', () => { mainWindow = null; });
  await mainWindow.loadFile(path.join(__dirname, 'loading.html'));
}

function buildMenu() {
  const sendMenu = (action) => () => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send('desktop:menu-action', action);
  };
  const template = [
    {
      label: '文件',
      submenu: [
        { label: '新建会话', accelerator: 'CmdOrCtrl+N', click: sendMenu('new-session') },
        { label: 'Fork 当前会话', accelerator: 'CmdOrCtrl+Shift+F', click: sendMenu('fork') },
        { type: 'separator' },
        { label: '导出 Markdown', click: sendMenu('export') },
        { type: 'separator' },
        { role: 'quit', label: '退出' },
      ],
    },
    {
      label: '编辑',
      submenu: [
        { role: 'undo', label: '撤销' },
        { role: 'redo', label: '重做' },
        { type: 'separator' },
        { role: 'cut', label: '剪切' },
        { role: 'copy', label: '复制' },
        { role: 'paste', label: '粘贴' },
        { role: 'selectAll', label: '全选' },
      ],
    },
    {
      label: '视图',
      submenu: [
        { role: 'reload', label: '重新加载' },
        { role: 'forceReload', label: '强制重新加载' },
        { role: 'toggleDevTools', label: '开发者工具', accelerator: 'F12' },
        { type: 'separator' },
        { role: 'resetZoom', label: '实际大小' },
        { role: 'zoomIn', label: '放大' },
        { role: 'zoomOut', label: '缩小' },
        { type: 'separator' },
        { role: 'togglefullscreen', label: '全屏' },
      ],
    },
    {
      label: 'Agent',
      submenu: [
        {
          label: '重启 Python 后端',
          click: async () => {
            try {
              await stopBackend();
              await startBackend({ loadAfterStart: false });
              await navigateToBackend();
            } catch (err) {
              dialog.showErrorBox('后端启动失败', String(err.message || err));
            }
          },
        },
        {
          label: '在系统浏览器中打开',
          click: () => { if (backendUrl) shell.openExternal(backendUrl); },
        },
        {
          label: '打开后端日志',
          click: () => { shell.openPath(logPath); },
        },
      ],
    },
    {
      label: '帮助',
      submenu: [
        {
          label: '关于 WebGIS Agent Workbench',
          click: () => {
            dialog.showMessageBox({
              type: 'info',
              title: '关于',
              message: 'WebGIS Agent Workbench（Desktop Prototype）',
              detail: `Electron ${process.versions.electron} · Chrome ${process.versions.chrome}\n后端：${backendUrl || 'starting'}\n数据目录：${userDataDir}`,
            });
          },
        },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

// F309：精确的应用内可信 URL（仅 loading.html 与当前后端/前端源 origin，
// 且不允许 userinfo）；供 will-navigate 与全部 IPC sender 校验共用。
function isTrustedAppUrl(targetUrl) {
  try {
    const u = new URL(targetUrl);
    if (u.username || u.password) return false;
    if (u.protocol === 'file:') {
      return path.resolve(fileURLToPath(u)) === path.resolve(__dirname, 'loading.html');
    }
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return false;
    if (backendUrl && u.origin === new URL(backendUrl).origin) return true;
    if ((u.hostname === '127.0.0.1' || u.hostname === 'localhost' || u.hostname === '[::1]') && backendPort) {
      const port = Number(u.port || (u.protocol === 'http:' ? 80 : 443));
      return port === Number(backendPort);
    }
    return false;
  } catch (_) {
    return false;
  }
}

function isTrustedIpcSender(event) {
  try {
    const frame = event && event.senderFrame;
    if (!frame || !isTrustedAppUrl(frame.url || '')) return false;
    // 必须是主 frame 发起（嵌入的 iframe 即便同源也不授予桌面特权）。
    if (event.sender && event.sender.mainFrame && frame !== event.sender.mainFrame) return false;
    if (mainWindow && !mainWindow.isDestroyed() && event.sender !== mainWindow.webContents) return false;
    return true;
  } catch (_) {
    return false;
  }
}

function registerIpc() {
  ipcMain.on('desktop:get-local-token', (event) => {
    event.returnValue = isTrustedIpcSender(event) ? (localDesktopToken || '') : '';
  });
  ipcMain.handle('desktop:get-info', async (event) => {
    if (!isTrustedIpcSender(event)) throw new Error('untrusted IPC sender');
    return {
      ...getBackendInfo(realMode ? await fetchHealthUrl(backendHealthUrl) : await fetchHealth(backendUrl)),
    };
  });
  ipcMain.handle('desktop:restart-backend', async (event) => {
    if (!isTrustedIpcSender(event)) throw new Error('untrusted IPC sender');
    await stopBackend();
    return startBackend({ loadAfterStart: false });
  });
  ipcMain.handle('desktop:retry-loading', async (event) => {
    if (!isTrustedIpcSender(event)) throw new Error('untrusted IPC sender');
    await stopBackend();
    const info = await startBackend({ loadAfterStart: false });
    setTimeout(() => { navigateToBackend().catch(() => {}); }, 60);
    return info;
  });
  ipcMain.handle('desktop:open-in-browser', async (event) => {
    if (!isTrustedIpcSender(event)) throw new Error('untrusted IPC sender');
    if (backendUrl) await shell.openExternal(backendUrl);
    return { ok: Boolean(backendUrl) };
  });
  ipcMain.handle('desktop:open-backend-log', async (event) => {
    if (!isTrustedIpcSender(event)) throw new Error('untrusted IPC sender');
    await shell.openPath(logPath);
    return { ok: true };
  });
}

// Single desktop instance per machine/userData profile; backend belongs to it.
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });

  app.on('before-quit', (event) => {
    if (!isQuitting && (backendProcess || realStack)) {
      event.preventDefault();
      isQuitting = true;
      stopBackend().finally(() => app.quit());
    } else {
      isQuitting = true;
    }
  });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') app.quit();
  });

  app.on('activate', async () => {
    if (!mainWindow) await createWindow();
  });

  app.whenReady().then(async () => {
    registerIpc();
    buildMenu();
    await createWindow();
    try {
      await startBackend({ loadAfterStart: true });
    } catch (err) {
      notifyLoading({
        stage: 'error',
        message: '后端启动失败（可点击重试）',
        detail: String(err && (err.message || err)),
      });
    }
  }).catch((err) => {
    console.error(err);
    app.quit();
  });
}
