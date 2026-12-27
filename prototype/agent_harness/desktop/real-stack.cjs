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

function pickFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const address = server.address();
      const port = address && typeof address === 'object' ? address.port : 0;
      server.close(() => resolve(port));
    });
  });
}

function walkUpForRepo(startDirs) {
  const visited = new Set();
  for (const start of startDirs.filter(Boolean)) {
    let cur = path.resolve(start);
    while (!visited.has(cur)) {
      visited.add(cur);
      const hasProto = fs.existsSync(path.join(cur, 'prototype', 'agent_harness', '__main__.py'));
      const hasVenv = fs.existsSync(path.join(cur, '.venv'));
      const hasFrontend = fs.existsSync(path.join(cur, 'frontend', 'package.json'));
      if (hasProto && hasVenv && hasFrontend) return cur;
      const parent = path.dirname(cur);
      if (parent === cur) break;
      cur = parent;
    }
  }
  return '';
}

function resolveRepoRoot() {
  return walkUpForRepo([
    __dirname,
    process.cwd(),
    process.resourcesPath || '',
    path.dirname(process.execPath || ''),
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

function startRealStack({ userDataDir, log, progress }) {
  const repoRoot = resolveRepoRoot();
  if (!repoRoot) throw new Error('找不到仓库根目录（需要 prototype / .venv / frontend）');
  const python = resolvePython(repoRoot);
  const frontendDir = path.join(repoRoot, 'frontend');
  const nextBin = path.join(frontendDir, 'node_modules', 'next', 'dist', 'bin', 'next');
  if (!fs.existsSync(nextBin)) throw new Error(`真实 Web 前端未安装：缺少 ${nextBin}`);
  const children = [];
  let stopped = false;

  const stop = () => {
    if (stopped) return Promise.resolve();
    stopped = true;
    for (const child of children) killTree(child);
    return new Promise((resolve) => setTimeout(resolve, 600));
  };

  const start = async () => {
    const redisPort = await pickFreePort();
    const backendPort = await pickFreePort();
    const frontendPort = await pickFreePort();
    const dbPath = path.join(userDataDir, 'webgis-real.db').replace(/\\/g, '/');
    const redisUrl = `redis://127.0.0.1:${redisPort}/0`;
    const shim = preparePiVendorShim(repoRoot, userDataDir);
    const llm = resolveLlmConfig(userDataDir);
    if (!llm) log('警告：未找到 LLM 配置（llm-config.json / Pi auth 或 WEBGIS_LLM_API_KEY），真实 Agent 可能无法调用模型');
    else {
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
    const redis = spawn(python, ['-u', '-c', redisCode], { cwd: repoRoot, windowsHide: true });
    children.push(redis);
    log(`[real-stack] redis spawn pid=${redis.pid} port=${redisPort}`);
    for (let i = 0; i < 40; i++) {
      if (await portOpen(redisPort)) break;
      await new Promise((r) => setTimeout(r, 250));
    }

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
    const backend = spawn(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(backendPort)], {
      cwd: repoRoot,
      env,
      windowsHide: true,
    });
    children.push(backend);
    backend.stdout.on('data', (d) => log(`[backend] ${d}`));
    backend.stderr.on('data', (d) => log(`[backend] ${d}`));
    log(`[real-stack] backend spawn pid=${backend.pid} port=${backendPort} shim=${shim || 'vendor/pi'}`);

    const backendHealth = `http://127.0.0.1:${backendPort}/api/v1/health`;
    let backendReady = false;
    for (let i = 0; i < 90; i++) {
      if (stopped) throw new Error('已取消启动');
      if (await requestOk(backendHealth, 1500)) { backendReady = true; break; }
      if (backend.exitCode !== null) throw new Error(`真实后端提前退出（code=${backend.exitCode}）`);
      await new Promise((r) => setTimeout(r, 1000));
    }
    if (!backendReady) throw new Error('真实后端启动超时（90s）');

    progress({ step: 'frontend', percent: 70, message: '启动真实 Next.js Web 前端…' });
    const frontendEnv = {
      ...process.env,
      NEXT_PUBLIC_API_URL: `http://127.0.0.1:${backendPort}`,
      NEXT_PUBLIC_WS_URL: `ws://127.0.0.1:${backendPort}`,
      NEXT_PUBLIC_AUTH_DISABLED: 'false',
    };
    const frontend = spawn(process.env.WEBGIS_NODE || 'node', [nextBin, 'dev', '-p', String(frontendPort), '-H', '127.0.0.1'], {
      cwd: frontendDir,
      env: frontendEnv,
      windowsHide: true,
    });
    children.push(frontend);
    frontend.stdout.on('data', (d) => log(`[frontend] ${d}`));
    frontend.stderr.on('data', (d) => log(`[frontend] ${d}`));
    log(`[real-stack] frontend spawn pid=${frontend.pid} port=${frontendPort}`);

    const frontendUrl = `http://127.0.0.1:${frontendPort}`;
    let frontendReady = false;
    for (let i = 0; i < 120; i++) {
      if (stopped) throw new Error('已取消启动');
      if (await requestOk(`${frontendUrl}/`, 3000)) { frontendReady = true; break; }
      if (frontend.exitCode !== null) throw new Error(`真实前端提前退出（code=${frontend.exitCode}）`);
      await new Promise((r) => setTimeout(r, 1000));
    }
    if (!frontendReady) throw new Error('真实前端启动超时（120s）');

    progress({ step: 'ready', percent: 100, message: '真实 Web 版已就绪' });
    return {
      url: frontendUrl,
      backendUrl: `http://127.0.0.1:${backendPort}`,
      localToken,
      stop,
    };
  };

  return { start, stop, repoRoot };
}

module.exports = { startRealStack, resolveRepoRoot, resolveLlmConfig };
