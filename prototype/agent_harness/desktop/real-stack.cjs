'use strict';

/**
 * Real WebGIS stack launcher for the Electron desktop shell.
 *
 * Unlike the standalone static Workbench prototype (mock panels), this mode
 * boots the real product stack:
 *   - real FastAPI backend (`app.main:app`, real ToolRegistry / Pi runtime)
 *   - real Next.js web frontend (`frontend`, all real panels/APIs)
 *   - local Redis-compatible TCP server (fakeredis) for single-machine dev
 *   - Pi vendor shim built from the user's installed Pi when vendor/pi is empty
 *
 * The desktop window then loads the real web app; no demo data/panels.
 */
const { spawn } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const net = require('net');
const os = require('os');
const path = require('path');

function reserveFreePorts(count) {
  // F383：一次性占用 count 个端口并**保持监听**（= 占位），直到各自子进程 spawn 前
  // 才释放。旧实现三次「探测→立刻释放→再继续」：逐个探测可能重复选中同一端口，
  // 且释放到子进程真正 bind 之间隔着数秒（LLM 配置 / vendor shim 准备），本机其他
  // 进程可在这个窗口抢占端口（TOCTOU）。
  return new Promise((resolve, reject) => {
    const held = new Map(); // port → 仍在监听的占位 server
    const fail = (err) => {
      for (const server of held.values()) {
        try { server.close(); } catch (_) { /* ignore */ }
      }
      held.clear();
      reject(err);
    };
    const listenNext = () => {
      if (held.size >= count) {
        const release = (port) => {
          const server = held.get(port);
          if (!server) return;
          held.delete(port);
          try { server.close(); } catch (_) { /* ignore */ }
        };
        resolve({
          ports: [...held.keys()],
          release,
          releaseAll() { for (const port of [...held.keys()]) release(port); },
        });
        return;
      }
      const server = net.createServer();
      server.unref();
      server.once('error', fail);
      server.listen(0, '127.0.0.1', () => {
        const address = server.address();
        const port = address && typeof address === 'object' ? address.port : 0;
        if (!port || held.has(port)) {
          server.close(() => listenNext());
          return;
        }
        held.set(port, server);
        listenNext();
      });
    };
    listenNext();
  });
}

function outputWatcher(pattern, tailSize = 2048) {
  // F383：从子进程自己的 stdout/stderr 里找「它已在预期地址监听」的证据。只看端口
  // 上有没有人回 200 是不够的：端口被抢占时 Next 会悄悄换到 +1 端口继续跑，而占用
  // 原端口的陌生进程会把 Electron 窗口（连同 preload 发放的本机令牌）骗过去。
  let found = false;
  let match = null;
  let tail = '';
  return {
    get found() { return found; },
    get match() { return match; },
    feed(chunk) {
      tail = (tail + String(chunk)).slice(-tailSize);
      if (!found) {
        const hit = tail.match(pattern);
        if (hit) { found = true; match = hit; }
      }
    },
  };
}

function hasRepoLayout(dir) {
  if (!dir) return false;
  const hasProto = fs.existsSync(path.join(dir, 'prototype', 'agent_harness', '__main__.py'));
  const hasFrontend = fs.existsSync(path.join(dir, 'frontend', 'package.json'));
  return hasProto && hasFrontend;
}

function walkUpForRepo(startDirs) {
  const visited = new Set();
  for (const start of startDirs.filter(Boolean)) {
    let cur = path.resolve(start);
    while (!visited.has(cur)) {
      visited.add(cur);
      if (hasRepoLayout(cur) && fs.existsSync(path.join(cur, '.venv'))) return cur;
      const parent = path.dirname(cur);
      if (parent === cur) break;
      cur = parent;
    }
  }
  return '';
}

function resolveRepoRoot() {
  // F382：只信任显式覆盖（WEBGIS_REPO_ROOT）与应用自身的安装锚点（__dirname 上溯、
  // 打包态的 resourcesPath 上溯）。不再信任 process.cwd()——旧实现从 cwd 上溯并执行
  // 找到的第一个「仓库形」目录里的 .venv Python，打包应用若从攻击者预置的假仓库
  // 目录启动，就会执行攻击者放置的解释器/代码（CWE-427 类）。
  const explicit = String(process.env.WEBGIS_REPO_ROOT || '').trim();
  if (explicit) {
    // F384：显式覆盖允许没有 .venv 的源码 checkout（Python 由 WEBGIS_PYTHON / PATH 提供）。
    const root = path.resolve(explicit);
    if (hasRepoLayout(root)) return root;
  }
  return walkUpForRepo([
    __dirname,
    process.resourcesPath || '',
  ]);
}

function resolvePython(repoRoot) {
  if (process.env.WEBGIS_PYTHON) return process.env.WEBGIS_PYTHON;
  const venvPython = process.platform === 'win32'
    ? path.join(repoRoot, '.venv', 'Scripts', 'python.exe')
    : path.join(repoRoot, '.venv', 'bin', 'python');
  return fs.existsSync(venvPython) ? venvPython : 'python';
}

function findGlobalPiRelease() {
  const installRoot = path.join(os.homedir(), '.pi', 'agent', 'install');
  const currentFile = path.join(installRoot, 'current-version');
  if (fs.existsSync(currentFile)) {
    const version = fs.readFileSync(currentFile, 'utf8').trim();
    const release = path.join(installRoot, 'releases', version);
    if (fs.existsSync(path.join(release, 'node_modules', '@earendil-works', 'pi-coding-agent', 'dist', 'bundle', 'rpc-entry.js'))) {
      return release;
    }
  }
  const releases = path.join(installRoot, 'releases');
  if (fs.existsSync(releases)) {
    for (const name of fs.readdirSync(releases).sort().reverse()) {
      const release = path.join(releases, name);
      if (fs.existsSync(path.join(release, 'node_modules', '@earendil-works', 'pi-coding-agent', 'dist', 'bundle', 'rpc-entry.js'))) {
        return release;
      }
    }
  }
  return '';
}

function copyDir(src, dest) {
  fs.mkdirSync(dest, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    const from = path.join(src, entry.name);
    const to = path.join(dest, entry.name);
    if (entry.isDirectory()) copyDir(from, to);
    else if (entry.isFile()) fs.copyFileSync(from, to);
  }
}

function preparePiVendorShim(repoRoot, userDataDir) {
  const bundled = path.join(repoRoot, 'vendor', 'pi', 'packages', 'coding-agent', 'dist', 'bundle', 'rpc-entry.js');
  if (fs.existsSync(bundled)) return '';
  const release = findGlobalPiRelease();
  if (!release) return '';
  const shim = path.join(userDataDir, 'pi-vendor-shim');
  const entry = path.join(shim, 'packages', 'coding-agent', 'dist', 'bundle', 'rpc-entry.js');
  const nodeModules = path.join(shim, 'node_modules');
  if (!fs.existsSync(entry) || !fs.existsSync(nodeModules)) {
    fs.rmSync(shim, { recursive: true, force: true });
    fs.mkdirSync(path.join(shim, 'packages', 'coding-agent', 'dist'), { recursive: true });
    fs.writeFileSync(path.join(shim, 'package.json'), '{"name":"pi-vendor-shim","private":true}\n');
    copyDir(
      path.join(release, 'node_modules', '@earendil-works', 'pi-coding-agent', 'dist', 'bundle'),
      path.join(shim, 'packages', 'coding-agent', 'dist', 'bundle'),
    );
    const targetModules = path.join(release, 'node_modules');
    try {
      fs.symlinkSync(targetModules, nodeModules, process.platform === 'win32' ? 'junction' : 'dir');
    } catch (_) {
      copyDir(targetModules, nodeModules);
    }
  }
  return shim;
}

function resolveLlmConfig(userDataDir) {
  const explicitBase = process.env.WEBGIS_LLM_BASE_URL;
  const explicitKey = process.env.WEBGIS_LLM_API_KEY;
  const explicitModel = process.env.WEBGIS_LLM_MODEL;
  if (explicitKey && !explicitKey.includes('your-api-key')) {
    return { baseUrl: explicitBase || 'https://open.bigmodel.cn/api/coding/paas/v4', apiKey: explicitKey, model: explicitModel || 'glm-5.3' };
  }
  const configPaths = [
    process.env.WEBGIS_LLM_CONFIG,
    path.join(userDataDir || '', 'llm-config.json'),
  ].filter(Boolean);
  for (const cfgPath of configPaths) {
    try {
      if (fs.existsSync(cfgPath)) {
        const cfg = JSON.parse(fs.readFileSync(cfgPath, 'utf8'));
        if (cfg.apiKey && cfg.baseUrl && cfg.model) {
          return { baseUrl: cfg.baseUrl, apiKey: cfg.apiKey, model: cfg.model };
        }
      }
    } catch (_) { /* ignore */ }
  }
  const envBase = process.env.WEBGIS_LLM_BASE_URL || process.env.LLM_BASE_URL;
  const envKey = process.env.LLM_API_KEY;
  const envModel = process.env.LLM_MODEL;
  if (envKey && !envKey.includes('your-api-key')) {
    return { baseUrl: envBase || 'https://open.bigmodel.cn/api/coding/paas/v4', apiKey: envKey, model: envModel || 'glm-5.3' };
  }
  const authPath = path.join(os.homedir(), '.pi', 'agent', 'auth.json');
  try {
    if (fs.existsSync(authPath)) {
      const auth = JSON.parse(fs.readFileSync(authPath, 'utf8'));
      // F307：只读取与目标 base URL 明确匹配的 provider 条目。旧兜底遍历
      // Object.values(auth) 把任意厂商（OpenAI/DeepSeek 等）的 key 发给 BigModel；
      // 反向也不能把 zai key 发给自定义非 BigModel 的 envBase。
      const targetBase = envBase || 'https://open.bigmodel.cn/api/coding/paas/v4';
      let targetHost = '';
      try { targetHost = new URL(targetBase).hostname.toLowerCase(); } catch (_) { targetHost = ''; }
      const isBigModel = targetHost === 'bigmodel.cn' || targetHost.endsWith('.bigmodel.cn');
      const zai = auth && typeof auth === 'object' ? auth['zai-coding-cn'] : null;
      if (isBigModel && zai && zai.key && (!zai.type || zai.type === 'api_key')) {
        return {
          baseUrl: targetBase,
          apiKey: zai.key,
          model: envModel || 'glm-5.3',
        };
      }
    }
  } catch (_) { /* ignore */ }
  return null;
}

function requestOk(url, timeoutMs = 1500) {
  return new Promise((resolve) => {
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('timeout', () => { req.destroy(); resolve(false); });
    req.on('error', () => resolve(false));
  });
}

function portOpen(port, timeoutMs = 1000) {
  return new Promise((resolve) => {
    const socket = net.connect({ host: '127.0.0.1', port });
    const done = (ok) => { socket.destroy(); resolve(ok); };
    socket.setTimeout(timeoutMs, () => done(false));
    socket.on('connect', () => done(true));
    socket.on('error', () => done(false));
  });
}

function killTree(child) {
  if (!child || child.exitCode !== null) return;
  if (process.platform === 'win32') {
    try {
      spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
      return;
    } catch (_) { /* ignore */ }
  }
  try { child.kill('SIGTERM'); } catch (_) { /* ignore */ }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function startRealStack({ userDataDir, log, progress }) {
  const repoRoot = resolveRepoRoot();
  if (!repoRoot) {
    // F384：打包安装版不带源码 .venv / frontend/node_modules，旧实现只报「找不到仓库根目录」。
    throw new Error(
      '找不到可用的源码仓库根目录（需要 prototype/agent_harness/__main__.py、.venv、frontend/package.json）。'
      + '打包安装版默认使用自包含的 prototype 模式；要在桌面版运行真实 Web 栈，请设置 WEBGIS_REPO_ROOT'
      + ' 指向已装好 .venv 与 frontend/node_modules 的源码 checkout，或改用 WEBGIS_DESKTOP_MODE=prototype。'
    );
  }
  const python = resolvePython(repoRoot);
  const frontendDir = path.join(repoRoot, 'frontend');
  const nextBin = path.join(frontendDir, 'node_modules', 'next', 'dist', 'bin', 'next');
  if (!fs.existsSync(nextBin)) {
    throw new Error(
      `真实 Web 前端未安装：缺少 ${nextBin}（请在 WEBGIS_REPO_ROOT 指向的源码 checkout 里安装 frontend 依赖，或改用 WEBGIS_DESKTOP_MODE=prototype）`
    );
  }
  const children = [];
  let stopped = false;

  const stop = () => {
    if (stopped) return Promise.resolve();
    stopped = true;
    for (const child of children) killTree(child);
    return new Promise((resolve) => setTimeout(resolve, 600));
  };

  const ensureNotStopped = () => {
    if (stopped) throw new Error('已取消启动');
  };

  // F387：stop() 对 stopped 短路返回，而 start() 在 backend 健康等待与拉起 next dev 之间
  // 不再检查 stopped——该窗口里 stop() 之后才创建的 Next.js 子进程没人回收。现在
  // (1) 每次 await 之后、每个 spawn 之前都检查 stopped；(2) 兜底：已停止后才登记的
  // 子进程立即杀掉。
  const track = (child) => {
    children.push(child);
    if (stopped) killTree(child);
    return child;
  };

  const start = async () => {
    // F383：三个端口一次性占位并保持监听，各自子进程 spawn 前才释放（见 reserveFreePorts）。
    const reservation = await reserveFreePorts(3);
    try {
      ensureNotStopped();
      const [redisPort, backendPort, frontendPort] = reservation.ports;
      const dbPath = path.join(userDataDir, 'webgis-real.db').replace(/\\/g, '/');
      const redisUrl = `redis://127.0.0.1:${redisPort}/0`;
      const shim = preparePiVendorShim(repoRoot, userDataDir);
      const llm = resolveLlmConfig(userDataDir);
      if (!llm) log('警告：未找到 LLM 配置（llm-config.json / Pi auth 或 WEBGIS_LLM_API_KEY），真实 Agent 可能无法调用模型');
      else {
        // F378：只打 origin + pathname（URL 解析天然去掉 userinfo 与 query），解析失败不打原文。
        let safeBase = String(llm.baseUrl || '');
        try { const u = new URL(safeBase); safeBase = `${u.protocol}//${u.host}${u.pathname}`; } catch (_) { safeBase = '<url>'; }
        log(`[real-stack] LLM model=${llm.model} base=${safeBase}`);
      }
      // F292：一次性本地访问令牌（只存内存并经 preload 安全通道给窗口，绝不写日志）。
      const localToken = crypto.randomBytes(32).toString('hex');

      progress({ step: 'redis', percent: 8, message: '启动本地 Redis…' });
      const redisCode = [
        'import fakeredis._clients._tcp_server as ts',
        'from fakeredis import TcpFakeServer',
        'orig = ts.encode_reply',
        'def encode_reply(value, protocol, nested=False):',
        '    if isinstance(value, (bytes, str)):',
        '        data = ts.to_bytes(value)',
        '        if len(data) > 1024 or nested or b"\\r" in data or b"\\n" in data:',
        '            return ts._bulk(data)',
        '    return orig(value, protocol, nested)',
        'ts.encode_reply = encode_reply',
        `s = TcpFakeServer(("127.0.0.1", ${redisPort}))`,
        'print("redis-ready", flush=True)',
        's.serve_forever()',
      ].join('\n') + '\n';
      ensureNotStopped();
      reservation.release(redisPort);
      const redis = track(spawn(python, ['-u', '-c', redisCode], { cwd: repoRoot, windowsHide: true }));
      // F383：以子进程自己打印的 redis-ready 为准，而不是「端口能连上」。
      const redisReady = outputWatcher(/(^|\n)redis-ready\r?\n/);
      redis.stdout.on('data', (d) => redisReady.feed(d));
      redis.stderr.on('data', (d) => log(`[redis] ${d}`));
      log(`[real-stack] redis spawn pid=${redis.pid} port=${redisPort}`);
      let redisUp = false;
      for (let i = 0; i < 40; i++) {
        ensureNotStopped();
        if (redis.exitCode !== null) throw new Error(`本地 Redis 提前退出（code=${redis.exitCode}）`);
        if (redisReady.found && (await portOpen(redisPort))) { redisUp = true; break; }
        await sleep(250);
      }
      if (!redisUp) throw new Error('本地 Redis 启动超时（10s 内未观察到 redis-ready）');

      progress({ step: 'backend', percent: 25, message: '启动真实 FastAPI 后端（711 工具 + Pi runtime）…' });
      const env = {
        ...process.env,
        PYTHONDONTWRITEBYTECODE: '1',
        DATABASE_URL: `sqlite:///${dbPath}`,
        AUTH_DISABLED: 'false',
        DESKTOP_LOCAL_TOKEN: localToken,
        PI_AUTOSTART: 'true',
        REDIS_URL: redisUrl,
        CELERY_BROKER_URL: `redis://127.0.0.1:${redisPort}/0`,
        CELERY_RESULT_BACKEND: `redis://127.0.0.1:${redisPort}/1`,
        WEBGIS_API_BASE: `http://127.0.0.1:${backendPort}`,
        API_PORT: String(backendPort),
        CORS_ORIGINS: JSON.stringify([`http://127.0.0.1:${frontendPort}`, `http://localhost:${frontendPort}`]),
        GIS_TOOL_SURFACE_WARMUP: '0',
      };
      if (shim) env.PI_VENDOR_DIR = shim;
      if (llm) {
        env.LLM_BASE_URL = llm.baseUrl;
        env.LLM_MODEL = llm.model;
        env.LLM_API_KEY = llm.apiKey;
      }
      ensureNotStopped();
      reservation.release(backendPort);
      const backend = track(spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(backendPort)], {
        cwd: repoRoot,
        env,
        windowsHide: true,
      }));
      // F383：uvicorn 只有在 bind 成功后才会打印 "Uvicorn running on http://127.0.0.1:<port>"；
      // 健康检查必须同时看到这条证据（证明是我们的子进程在监听）再拿 200。
      const backendBound = outputWatcher(new RegExp(`Uvicorn running on http://127\\.0\\.0\\.1:${backendPort}\\b`));
      backend.stdout.on('data', (d) => log(`[backend] ${d}`));
      backend.stderr.on('data', (d) => { backendBound.feed(d); log(`[backend] ${d}`); });
      log(`[real-stack] backend spawn pid=${backend.pid} port=${backendPort} shim=${shim || 'vendor/pi'}`);

      const backendHealth = `http://127.0.0.1:${backendPort}/api/v1/health`;
      let backendReady = false;
      for (let i = 0; i < 90; i++) {
        ensureNotStopped();
        // 先判子进程存活：端口上若是别的进程在回 200，不能当成后端就绪。
        if (backend.exitCode !== null) throw new Error(`真实后端提前退出（code=${backend.exitCode}）`);
        if (backendBound.found && (await requestOk(backendHealth, 1500))) { backendReady = true; break; }
        await sleep(1000);
      }
      if (!backendReady) throw new Error('真实后端启动超时（90s）');

      progress({ step: 'frontend', percent: 70, message: '启动真实 Next.js Web 前端…' });
      const frontendEnv = {
        ...process.env,
        NEXT_PUBLIC_API_URL: `http://127.0.0.1:${backendPort}`,
        NEXT_PUBLIC_WS_URL: `ws://127.0.0.1:${backendPort}`,
        NEXT_PUBLIC_AUTH_DISABLED: 'false',
      };
      ensureNotStopped();
      reservation.release(frontendPort);
      const frontend = track(spawn(process.env.WEBGIS_NODE || 'node', [nextBin, 'dev', '-p', String(frontendPort), '-H', '127.0.0.1'], {
        cwd: frontendDir,
        env: frontendEnv,
        windowsHide: true,
      }));
      // F383：Next 在端口被占用时会自动改用 +1..+10 端口并继续运行；只认它自己打印的
      // "- Local: http://127.0.0.1:<frontendPort>"，端口不符立即失败而不是去连陌生进程。
      const frontendBound = outputWatcher(/- Local:\s+https?:\/\/[^\s]+?:(\d+)/);
      frontend.stdout.on('data', (d) => { frontendBound.feed(d); log(`[frontend] ${d}`); });
      frontend.stderr.on('data', (d) => { frontendBound.feed(d); log(`[frontend] ${d}`); });
      log(`[real-stack] frontend spawn pid=${frontend.pid} port=${frontendPort}`);

      const frontendUrl = `http://127.0.0.1:${frontendPort}`;
      let frontendReady = false;
      for (let i = 0; i < 120; i++) {
        ensureNotStopped();
        if (frontend.exitCode !== null) throw new Error(`真实前端提前退出（code=${frontend.exitCode}）`);
        if (frontendBound.found) {
          const reportedPort = String(frontendBound.match?.[1] || '');
          if (reportedPort !== String(frontendPort)) {
            throw new Error(
              `真实前端没有监听预期端口 ${frontendPort}（Next 报告 ${reportedPort || '未知'}，端口可能已被其他进程占用）`
            );
          }
          if (await requestOk(`${frontendUrl}/`, 3000)) { frontendReady = true; break; }
        }
        await sleep(1000);
      }
      if (!frontendReady) throw new Error('真实前端启动超时（120s）');

      progress({ step: 'ready', percent: 100, message: '真实 Web 版已就绪' });
      return {
        url: frontendUrl,
        backendUrl: `http://127.0.0.1:${backendPort}`,
        localToken,
        stop,
      };
    } finally {
      reservation.releaseAll();
    }
  };

  return { start, stop, repoRoot };
}

module.exports = { startRealStack, resolveRepoRoot, resolveLlmConfig, reserveFreePorts, outputWatcher };
