"""R6 P3 #2538 回归测试：原型/桌面健壮性、日志脱敏、健康信息暴露与 CI 密钥环境加固。

F377  deploy/docker-entrypoint.sh redact_url 只掩码 userinfo
F378  桌面 real 模式把 LLM baseUrl 明文写 backend.log（已在 8f94928f1 修复，此处补回归）
F379  匿名 /api/v1/health 暴露 Pi worker 拓扑与 vendor 入口形态
F380  原型权限门未集中执行（Pi 扩展黑名单 / 环境缺省 fail-open / Mock 面板动作绕审批）
F381  Mock 小数缓冲区距离被 int() 截断
F382  桌面 resolveRepoRoot 信任 process.cwd()
F383  选空闲端口「探测释放再启动」TOCTOU 与端口重复分配
F384  打包桌面版默认 real 模式在没有源码 .venv / node_modules 的机器上无法启动
F385  Pi 权限回调服务在鉴权前无界读取请求头
F386  Pi 子进程 spawn 失败时权限回调服务器泄漏
F387  real stack 启停竞态遗留孤儿 next dev
F388  Workbench 输入框 Enter 未判 isComposing / keyCode 229
F389  Workbench 每个 SSE delta 全量重投影并重建 transcript
F390  Workbench 权限请求失败后按钮永久禁用
F391  Workbench 发送前清空输入框，422 后草稿不可恢复
F413  公共 API 磁盘缓存容量配额 / 过期清扫（独立模块，未接线）
F416  CI 真实 LLM 密钥步骤缺少受保护 environment / 默认分支限制

Electron ``.cjs`` 与静态 Workbench 的回归测试沿用 ``tests/unit/test_r6_p2_sec_fixes.py``
的做法：在 Node ``vm`` 中动态执行真实模块源码，用可控的子进程 / HTTP / DOM 替身驱动。
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
DESKTOP = REPO / "prototype" / "agent_harness" / "desktop"
REAL_STACK_CJS = DESKTOP / "real-stack.cjs"
MAIN_CJS = DESKTOP / "main.cjs"
PI_EXTENSION = REPO / "prototype" / "agent_harness" / "pi_extension.mjs"
WORKBENCH = REPO / "prototype" / "agent_harness" / "static" / "workbench.html"
ENTRYPOINT = REPO / "deploy" / "docker-entrypoint.sh"
WORKFLOW = REPO / ".github" / "workflows" / "quality-e2e.yml"

NODE = shutil.which("node")
requires_node = pytest.mark.skipif(NODE is None, reason="node not installed")


def _run_node(js: str, *args: object, timeout: float = 120) -> dict:
    """在 node 里执行 ``js``（argv[1..] = args），解析 stdout 的 ``RESULT:<json>``。"""
    proc = subprocess.run(
        [NODE, "-e", js, *(str(a) for a in args)],
        capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
        cwd=str(REPO),
    )
    assert proc.returncode == 0, f"node exited {proc.returncode}\n--- stderr ---\n{proc.stderr}\n--- stdout ---\n{proc.stdout}"
    match = re.search(r"^RESULT:(.*)$", proc.stdout, flags=re.MULTILINE)
    assert match, f"node script printed no RESULT line:\n{proc.stdout}\n{proc.stderr}"
    return json.loads(match.group(1))


# ── F377：docker-entrypoint.sh redact_url ─────────────────────────────────────


def _redact_python_body() -> str:
    text = ENTRYPOINT.read_text(encoding="utf-8")
    match = re.search(
        r"REDACT_URL_INPUT=\"\$1\" python3 - <<'REDACT_EOF'\n(.*?)\nREDACT_EOF", text, flags=re.DOTALL
    )
    assert match, "redact_url 必须委托给 python3 的 URL 解析（而不是只做 sed 文本替换）"
    return match.group(1)


def _redact_with_python(url: str) -> str:
    proc = subprocess.run(
        [sys.executable, "-c", _redact_python_body()],
        env={**os.environ, "REDACT_URL_INPUT": url},
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


_F377_SECRET_URLS = [
    "postgresql://gis:s3cret@db.example.com:5432/gis?sslmode=verify-full&password=q1w2e3&sslpassword=topsecret",
    "postgresql://db.example.com:5432/gis?sslpassword=topsecret2",
    "postgresql://gis:p%40ss@db.example.com/gis?password=hunter2&sslmode=require",
    "mysql://root:toor@[::1]:3306/gis?x=passwordis123",
]
_F377_SECRETS = (
    "s3cret", "q1w2e3", "topsecret", "topsecret2", "hunter2", "p%40ss", "toor",
    "password=", "sslpassword=", "passwordis123",
)


@pytest.mark.parametrize("url", _F377_SECRET_URLS)
def test_f377_redact_url_drops_query_secrets_and_masks_userinfo(url):
    out = _redact_with_python(url)
    for secret in _F377_SECRETS:
        assert secret not in out, f"{secret!r} leaked from {url!r} -> {out!r}"
    assert re.match(r"^[a-z]+://", out), out
    assert "/gis" in out, out
    assert "***@" not in out or ":***@" in out, out


def test_f377_redact_url_fail_closed_on_unparseable_and_keeps_scheme_host_db():
    # 没法按 URL 拆解的串（无 scheme / 非法端口 / 坏 IPv6 括号）打占位符，绝不回显原文
    for raw in (
        "not a url://user:leak-me@host/db",
        "postgresql://user:leak-me@host:not_a_port/db",
        "postgresql://user:leak-me@[::1/db",
    ):
        out = _redact_with_python(raw)
        assert "leak-me" not in out, (raw, out)
        assert out == "<db-url-redacted>", (raw, out)
    # 可用形态原样保留 scheme://[user:***@]host[:port]/db；query 整段丢弃
    assert _redact_with_python("sqlite:///./data/webgis.db") == "sqlite:///./data/webgis.db"
    assert _redact_with_python(
        "postgresql://gis:s3cret@db.example.com:5432/gis?sslmode=require"
    ) == "postgresql://gis:***@db.example.com:5432/gis"
    assert _redact_with_python("mysql://[::1]:3306/gis?x=1") == "mysql://[::1]:3306/gis"
    assert _redact_with_python("<unset>") == "<unset>"
    assert _redact_with_python("") == "<unset>"


def test_f377_entrypoint_script_only_logs_redacted_display_url():
    text = ENTRYPOINT.read_text(encoding="utf-8")
    func = re.search(r"^redact_url\(\) \{\n(.*?)^\}", text, flags=re.DOTALL | re.MULTILINE)
    assert func, "redact_url() 必须存在"
    assert "sed -E" not in func.group(1), "只掩码 userinfo 的 sed 版 redact_url 不能回潮"
    assert "REDACT_EOF" in func.group(1) and "urlsplit" in func.group(1)
    # 既有 tests/test_deploy_db_state.py 把脚本里**第一个** <<'PYEOF' 段当作 _db_state 的
    # 探测程序执行：redact_url 必须用自己的 heredoc 标记，不能抢在它前面（否则 12 个
    # 既有用例执行到的是脱敏程序）。
    first_pyeof = text.split("<<'PYEOF'\n", 1)[1].split("\nPYEOF", 1)[0]
    assert "get_table_names" in first_pyeof and "alembic_version" in first_pyeof
    assert "urlsplit" not in first_pyeof and "REDACT_URL_INPUT" not in first_pyeof
    # 所有 log 行只能引用脱敏后的 DB_URL_DISPLAY，不能直接展开 ${DATABASE_URL
    for line in text.splitlines():
        if "log " in line and "${DATABASE_URL" in line:
            raise AssertionError(f"log 直接展开了原始 DATABASE_URL: {line.strip()}")
    assert text.count("DB_URL_DISPLAY") >= 4  # 赋值 + legacy / up-to-date / retry 三处日志


@pytest.mark.skipif(shutil.which("sh") is None, reason="sh not available")
def test_f377_redact_url_shell_function_end_to_end_never_prints_query_passwords(tmp_path):
    """真实走 sh 调用脚本里的 redact_url（python3 由 PATH shim 提供）——修复前
    ``?password=…`` 会原样出现在输出里。"""
    shim = tmp_path / "bin"
    shim.mkdir()
    python3 = shim / "python3"
    python3.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    python3.chmod(python3.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    extracted = subprocess.run(
        ["sed", "-n", "/^redact_url() {/,/^}/p", str(ENTRYPOINT)],
        capture_output=True, text=True, timeout=30,
    ).stdout.replace("\r\n", "\n")
    assert extracted.startswith("redact_url()"), extracted[:80]
    urls = _F377_SECRET_URLS + ["postgresql://gis:s3cret@db.example.com:5432/gis", "<unset>"]
    script = extracted + "\n" + "\n".join(
        f"printf '%s\\n' \"$(redact_url '{url}')\"" for url in urls
    )
    env = {**os.environ, "PATH": f"{shim}{os.pathsep}{os.environ.get('PATH', '')}"}
    proc = subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=120, env=env)
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    assert len(lines) == len(urls), proc.stdout
    for line in lines:
        for secret in _F377_SECRETS:
            assert secret not in line, f"{secret!r} leaked: {line!r}"
    assert lines[-1] == "<unset>"
    assert lines[-2] == "postgresql://gis:***@db.example.com:5432/gis"


# ── F378 / F382 / F383 / F387：在 Node vm 里执行真实 real-stack.cjs ──────────────

_RS_PRELUDE = r"""
const fs = require('fs');
const path = require('path');
const os = require('os');
const net = require('net');
const vm = require('vm');
const assert = require('assert');
const { EventEmitter } = require('events');

const [realStackPath, udataDir, cfgJson] = process.argv.slice(1);
const cfg = JSON.parse(cfgJson);
os.homedir = () => cfg.fakeHome;

const spawned = [];
const taskkills = [];
const logs = [];
class FakeStream extends EventEmitter {}
let stack = null;

function emitEvidence(child) {
  if (child.kind === 'redis') {
    child.stdout.emit('data', Buffer.from('redis-ready\n'));
  } else if (child.kind === 'backend') {
    const port = child.args[child.args.indexOf('--port') + 1];
    child.stderr.emit('data', Buffer.from('INFO:     Uvicorn running on http://127.0.0.1:' + port + ' (Press CTRL+C to quit)\n'));
  } else {
    const port = child.args[child.args.indexOf('-p') + 1];
    const shown = cfg.nextPortDelta ? Number(port) + cfg.nextPortDelta : port;
    child.stdout.emit('data', Buffer.from('▲ Next.js 16.5.1 (Turbopack)\n- Local:         http://127.0.0.1:' + shown + '\n'));
  }
}

function spawnFake(cmd, args, opts) {
  if (cmd === 'taskkill') { taskkills.push(String(args[args.indexOf('/pid') + 1])); return new EventEmitter(); }
  const kind = args.includes('uvicorn') ? 'backend' : (args.includes('dev') ? 'frontend' : 'redis');
  const child = new EventEmitter();
  child.stdout = new FakeStream();
  child.stderr = new FakeStream();
  child.pid = 20000 + spawned.length;
  child.exitCode = null;
  child.kind = kind;
  child.cmd = cmd;
  child.args = args;
  child.opts = opts || {};
  spawned.push(child);
  if (cfg.scenario === 'impostor' && kind === 'backend') {
    // 端口被别的进程占着：我们的 uvicorn bind 失败后退出，且永远不会打印 running-on
    setTimeout(() => { child.exitCode = 1; }, 30);
  } else if (cfg.scenario === 'stop_race' && kind === 'backend') {
    // 用户在后端健康等待期间点了停止：证据稍后才到，健康检查随后 200
    setTimeout(() => emitEvidence(child), 40);
  } else {
    setImmediate(() => emitEvidence(child));
  }
  return child;
}

const http = {
  get(url, opts, cb) {
    const req = new EventEmitter();
    req.destroy = () => {};
    req.setTimeout = () => req;
    setImmediate(() => {
      if (cfg.scenario === 'stop_race' && String(url).includes('/api/v1/health') && !globalThis.__stoppedOnce) {
        globalThis.__stoppedOnce = true;
        stack.stop().catch(() => {});
      }
      const res = new EventEmitter();
      res.statusCode = 200;
      res.resume = () => {};
      cb(res);
      res.emit('end');
    });
    return req;
  },
};

const netMock = Object.assign(Object.create(net), {
  connect() {
    const s = new EventEmitter();
    s.destroy = () => {};
    s.setTimeout = () => s;
    setImmediate(() => s.emit('connect'));
    return s;
  },
});

const envCopy = Object.assign({}, process.env, { WEBGIS_REPO_ROOT: cfg.repoRoot || '', WEBGIS_PYTHON: cfg.python || '' });
for (const k of ['WEBGIS_LLM_API_KEY', 'WEBGIS_LLM_BASE_URL', 'WEBGIS_LLM_MODEL', 'WEBGIS_LLM_CONFIG', 'LLM_API_KEY', 'LLM_BASE_URL', 'LLM_MODEL']) delete envCopy[k];
Object.assign(envCopy, cfg.env || {});
const fastTimeout = (fn, ms, ...a) => setTimeout(fn, Math.min(ms, 5), ...a);
// worktree 本身位于主仓库目录内：从测试目录上溯会找到真实 checkout。把「存在性」限制在
// 测试根目录之内（existsOnlyUnder），仓库根目录解析只看得见测试自己摆出来的假仓库。
const fsMock = Object.assign(Object.create(fs), {
  existsSync(p) { return String(p).startsWith(cfg.existsOnlyUnder || '') ? fs.existsSync(p) : false; },
});
const origRequire = require;
const moduleObj = { exports: {} };
const sandbox = {
  require(m) {
    if (m === 'child_process') return { spawn: spawnFake };
    if (m === 'http') return http;
    if (m === 'net') return netMock;
    if (m === 'fs') return fsMock;
    return origRequire(m);
  },
  module: moduleObj,
  exports: moduleObj.exports,
  process: Object.assign(Object.create(process), {
    env: envCopy,
    resourcesPath: cfg.resourcesPath || '',
    execPath: cfg.execPath || process.execPath,
    cwd: () => cfg.fakeCwd,
  }),
  console,
  setTimeout: fastTimeout,
  clearTimeout,
  URL,
  Promise,
  Buffer,
  __dirname: cfg.moduleDir || path.join(cfg.fakeCwd, 'app', 'prototype', 'agent_harness', 'desktop'),
  Symbol, Object, Array, Error, String, Number, Boolean, Math, JSON, RegExp, Map, Set, Date,
};
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync(realStackPath, 'utf8'), sandbox, { filename: realStackPath });
const api = moduleObj.exports;

(async () => {
  const out = {};
  if (cfg.scenario === 'resolve_root') {
    out.repoRoot = api.resolveRepoRoot();
  } else {
    try {
      stack = api.startRealStack({ userDataDir: udataDir, log: (m) => logs.push(String(m)), progress: () => {} });
    } catch (err) {
      out.started = false;
      out.error = String((err && err.message) || err);
      out.logs = logs;
      console.log('RESULT:' + JSON.stringify(out));
      return;
    }
    out.repoRoot = stack.repoRoot;
    try {
      const info = await stack.start();
      out.started = true;
      out.info = { url: info.url, backendUrl: info.backendUrl, tokenLen: info.localToken.length };
    } catch (err) {
      out.started = false;
      out.error = String((err && err.message) || err);
    }
    await stack.stop();
    out.kinds = spawned.map((c) => c.kind);
    out.pids = spawned.map((c) => c.pid);
    out.taskkills = taskkills.slice();
    // stop() 之后所有子进程都被回收（Windows 走 taskkill /T；已自行退出的无需再杀）
    out.allKilled = spawned.every((c) => c.exitCode !== null || taskkills.includes(String(c.pid)));
  }
  out.logs = logs;
  console.log('RESULT:' + JSON.stringify(out));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


def _make_fake_repo(root: Path, *, with_venv: bool = True, with_next: bool = True) -> Path:
    (root / "prototype" / "agent_harness").mkdir(parents=True)
    (root / "prototype" / "agent_harness" / "__main__.py").write_text("", encoding="utf-8")
    (root / "frontend").mkdir()
    (root / "frontend" / "package.json").write_text("{}", encoding="utf-8")
    if with_venv:
        (root / ".venv").mkdir()
    if with_next:
        (root / "frontend" / "node_modules" / "next" / "dist" / "bin").mkdir(parents=True)
        (root / "frontend" / "node_modules" / "next" / "dist" / "bin" / "next").write_text("", encoding="utf-8")
    return root


def _run_real_stack(tmp_path: Path, scenario: str, **cfg: object) -> dict:
    fake_home = tmp_path / "home"
    fake_home.mkdir(exist_ok=True)
    udata = tmp_path / "udata"
    udata.mkdir(exist_ok=True)
    repo = tmp_path / "repo"
    if not repo.exists():
        _make_fake_repo(repo)
    base = dict(
        scenario=scenario, fakeHome=str(fake_home), fakeCwd=str(tmp_path / "cwd"),
        repoRoot=str(repo), python=str(tmp_path / "python.exe"), existsOnlyUnder=str(tmp_path),
    )
    base.update(cfg)
    return _run_node(_RS_PRELUDE, REAL_STACK_CJS, udata, json.dumps(base))


@requires_node
def test_f378_real_stack_log_line_never_contains_llm_userinfo_or_query(tmp_path):
    """F378（已在 8f94928f1 修复，回归锚）：持久 backend.log 收到的 LLM base 只能是
    origin + pathname——baseUrl 带 userinfo 与 ?key= 时凭证不得落盘。"""
    result = _run_real_stack(
        tmp_path, "happy",
        env={
            "WEBGIS_LLM_API_KEY": "sk-live-SECRETKEY",
            "WEBGIS_LLM_BASE_URL": "https://agent:pa55word@llm.example.com:8443/v4?api_key=qk-SECRET&x=1",
            "WEBGIS_LLM_MODEL": "glm-5.3",
        },
    )
    assert result["started"] is True, result
    joined = "\n".join(result["logs"])
    assert "pa55word" not in joined and "qk-SECRET" not in joined and "sk-live-SECRETKEY" not in joined
    assert "[real-stack] LLM model=glm-5.3 base=https://llm.example.com:8443/v4" in joined
    # 解析失败的 baseUrl 也不回显原文
    result_bad = _run_real_stack(
        tmp_path, "happy",
        env={"WEBGIS_LLM_API_KEY": "k", "WEBGIS_LLM_BASE_URL": "not a url with secret"},
    )
    joined_bad = "\n".join(result_bad["logs"])
    assert "secret" not in joined_bad
    assert "base=<url>" in joined_bad


@requires_node
def test_f382_resolve_repo_root_ignores_cwd_and_honors_explicit_override(tmp_path):
    """F382：cwd 上溯找到的「仓库形」目录不能被信任；只认 WEBGIS_REPO_ROOT 与应用自身锚点。"""
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    attacker = _make_fake_repo(tmp_path / "cwd" / "Downloads" / "planted")
    module_dir = tmp_path / "app" / "prototype" / "agent_harness" / "desktop"
    module_dir.mkdir(parents=True)

    def run(**cfg: object) -> str:
        base = dict(scenario="resolve_root", fakeHome=str(fake_home), fakeCwd=str(attacker.parent),
                    repoRoot="", python="", moduleDir=str(module_dir), existsOnlyUnder=str(tmp_path))
        base.update(cfg)
        return _run_node(_RS_PRELUDE, REAL_STACK_CJS, str(tmp_path), json.dumps(base))["repoRoot"]

    # 1) 只有 cwd 是（假）仓库、应用自身目录不在任何仓库树里 → 不信任（修复前会返回 attacker）
    assert run() == ""
    # 1b) 应用自身目录在攻击者可控目录之下且 cwd 另有假仓库 → 只认应用自身锚点上溯的结果
    inside = _make_fake_repo(tmp_path / "install" / "WebGIS", with_venv=False)
    module_under_install = inside / "resources" / "app.asar" / "prototype" / "agent_harness" / "desktop"
    module_under_install.mkdir(parents=True)
    (inside / ".venv").mkdir()
    assert run(moduleDir=str(module_under_install)) == str(inside)
    # 2) 显式 WEBGIS_REPO_ROOT：允许没有 .venv 的 checkout（Python 由 WEBGIS_PYTHON 提供）
    explicit = _make_fake_repo(tmp_path / "explicit", with_venv=False)
    assert run(repoRoot=str(explicit)) == str(explicit)
    # 3) 打包态：resourcesPath 上溯（ unpacked 构建放在仓库 checkout 内）
    packaged_resources = attacker / "dist" / "win-unpacked" / "resources"
    packaged_resources.mkdir(parents=True)
    assert run(resourcesPath=str(packaged_resources)) == str(attacker)
    # 4) 显式覆盖指向不存在的目录 → 回落到应用锚点，而不是 cwd
    assert run(repoRoot=str(tmp_path / "nope")) == ""


@requires_node
def test_f383_reserve_free_ports_holds_distinct_ports_until_release():
    """F383：三个端口一次性占位且保持监听——逐个「探测→释放」会重复选中 / 留下抢占窗口。"""
    result = _run_node(
        r"""
const net = require('net');
const assert = require('assert');
const { reserveFreePorts, outputWatcher } = require(process.argv[1]);
(async () => {
  const r = await reserveFreePorts(3);
  assert.strictEqual(r.ports.length, 3);
  assert.strictEqual(new Set(r.ports).size, 3, 'ports must be distinct');
  const tryBind = (port) => new Promise((resolve) => {
    const s = net.createServer();
    s.once('error', (e) => resolve('held:' + e.code));
    s.listen(port, '127.0.0.1', () => s.close(() => resolve('free')));
  });
  const held = [];
  for (const p of r.ports) held.push(await tryBind(p));
  assert.deepStrictEqual(held, ['held:EADDRINUSE', 'held:EADDRINUSE', 'held:EADDRINUSE'], 'ports stay reserved');
  r.release(r.ports[1]);
  assert.strictEqual(await tryBind(r.ports[1]), 'free', 'released port can be bound by the child');
  assert.strictEqual(await tryBind(r.ports[0]), 'held:EADDRINUSE', 'other ports still held');
  r.releaseAll();
  for (const p of r.ports) assert.strictEqual(await tryBind(p), 'free');
  // outputWatcher: evidence split across chunks still matches; non-matching never flips
  const w = outputWatcher(/Uvicorn running on http:\/\/127\.0\.0\.1:1234\b/);
  w.feed('INFO:     Uvicorn running on http://127.0.');
  assert.strictEqual(w.found, false);
  w.feed('0.1:1234 (Press CTRL+C to quit)');
  assert.strictEqual(w.found, true);
  const n = outputWatcher(/- Local:\s+https?:\/\/[^\s]+?:(\d+)/);
  n.feed('▲ Next.js 16.5.1\n- Local:  http://127.0.0.1:3011\n');
  assert.strictEqual(n.match[1], '3011');
  const miss = outputWatcher(/- Local:\s+https?:\/\/[^\s]+?:(\d+)/);
  miss.feed('- Network:       http://192.168.1.5:3011\n');
  assert.strictEqual(miss.found, false);
  console.log('RESULT:' + JSON.stringify({ ok: true }));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
""",
        REAL_STACK_CJS,
    )
    assert result["ok"] is True


@requires_node
def test_f383_start_happy_path_distinct_ports_and_all_children_reclaimed(tmp_path):
    result = _run_real_stack(tmp_path, "happy")
    assert result["started"] is True, result
    assert result["kinds"] == ["redis", "backend", "frontend"]
    ports = re.findall(r"port=(\d+)", "\n".join(result["logs"]))
    assert len(ports) == 3 and len(set(ports)) == 3, ports
    assert result["allKilled"] is True, result
    assert result["info"]["url"].startswith("http://127.0.0.1:") and result["info"]["tokenLen"] == 64


@requires_node
def test_f383_start_rejects_impostor_200_without_child_bind_evidence(tmp_path):
    """端口上有人回 200、但我们的 uvicorn 从未打印 running-on 就退出：不能报就绪
    （修复前第一个 200 即视为后端就绪，Electron 会连到假冒后端）。"""
    result = _run_real_stack(tmp_path, "impostor")
    assert result["started"] is False
    assert "提前退出" in result["error"], result
    assert "frontend" not in result["kinds"], "impostor must not let the stack proceed to the frontend"
    assert result["allKilled"] is True


@requires_node
def test_f383_start_fails_when_next_reports_a_different_port(tmp_path):
    """Next 遇到端口占用会自动换 +1 端口继续跑——只认它自己打印的 Local 端口。"""
    result = _run_real_stack(tmp_path, "happy", nextPortDelta=1)
    assert result["started"] is False
    assert "没有监听预期端口" in result["error"], result
    assert result["allKilled"] is True


@requires_node
def test_f387_stop_during_backend_wait_never_spawns_orphans_frontend(tmp_path):
    """F387：backend 健康等待期间 stop()，随后即使健康检查通过也不得再拉起 next dev。"""
    result = _run_real_stack(tmp_path, "stop_race")
    assert result["started"] is False
    assert "已取消启动" in result["error"], result
    assert "frontend" not in result["kinds"], f"orphan next dev spawned after stop(): {result}"
    assert set(result["kinds"]) == {"redis", "backend"}
    assert result["allKilled"] is True, result


@requires_node
def test_f384_real_mode_without_repo_gives_actionable_error(tmp_path):
    """F384：打包版没有源码 .venv / frontend/node_modules 时，错误要说清怎么办。"""
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    module_dir = tmp_path / "app" / "prototype" / "agent_harness" / "desktop"
    module_dir.mkdir(parents=True)
    cfg = dict(scenario="start", fakeHome=str(fake_home), fakeCwd=str(tmp_path / "cwd"),
               repoRoot="", python="", moduleDir=str(module_dir), existsOnlyUnder=str(tmp_path))
    result = _run_node(_RS_PRELUDE, REAL_STACK_CJS, str(tmp_path / "udata"), json.dumps(cfg))
    assert result["started"] is False
    assert "WEBGIS_REPO_ROOT" in result["error"] and "WEBGIS_DESKTOP_MODE=prototype" in result["error"]
    # 有仓库根但没装 frontend/node_modules/next → 同样给出可操作错误
    repo = _make_fake_repo(tmp_path / "repo2", with_next=False)
    cfg["repoRoot"] = str(repo)
    result2 = _run_node(_RS_PRELUDE, REAL_STACK_CJS, str(tmp_path / "udata"), json.dumps(cfg))
    assert "真实 Web 前端未安装" in result2["error"] and "WEBGIS_REPO_ROOT" in result2["error"]


# ── F384：main.cjs 打包态默认模式 ──────────────────────────────────────────────

_MAIN_PRELUDE = r"""
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const { EventEmitter } = require('events');

const [mainPath, cfgJson] = process.argv.slice(1);
const cfg = JSON.parse(cfgJson);
const mainDir = path.dirname(mainPath);
const spawned = [];
let realStackCalls = 0;
class FakeStream extends EventEmitter {}
function spawnFake(cmd, args, opts) {
  const c = new EventEmitter();
  c.stdout = new FakeStream();
  c.stderr = new FakeStream();
  c.pid = 4242;
  c.exitCode = null;
  c.kill = () => { c.exitCode = -9; return true; };
  c.cmd = cmd;
  c.args = args;
  spawned.push(c);
  return c;
}
const http = {
  get(url, opts, cb) {
    const req = new EventEmitter();
    req.destroy = () => {};
    setImmediate(() => { const res = new EventEmitter(); res.statusCode = 200; res.resume = () => {}; cb(res); });
    return req;
  },
};
const fakeApp = {
  isPackaged: Boolean(cfg.isPackaged),
  setName() {}, setPath() {},
  getPath(p) { return p === 'exe' ? cfg.exePath : cfg.udata; },
  requestSingleInstanceLock() { return true; }, quit() {}, on() {},
  whenReady() { return new Promise(() => {}); }, // 测试直接调用 doStartBackend
};
const electronMock = {
  app: fakeApp,
  BrowserWindow: class { constructor() { this.webContents = { on() {}, setWindowOpenHandler() {}, send() {} }; } once() {} on() {} isDestroyed() { return true; } },
  Menu: { setApplicationMenu() {}, buildFromTemplate() { return {}; } },
  dialog: {}, ipcMain: { handle() {}, on() {} },
  screen: { getPrimaryDisplay() { return { workAreaSize: { width: 1920, height: 1080 } }; } },
  shell: {},
};
const envCopy = Object.assign({}, process.env, { WEBGIS_DESKTOP_USER_DATA: cfg.udata });
for (const k of ['WEBGIS_DESKTOP_MODE', 'WEBGIS_REPO_ROOT', 'WEBGIS_PYTHON']) delete envCopy[k];
Object.assign(envCopy, cfg.env || {});
const origRequire = require;
const fsMock = Object.assign(Object.create(fs), {
  existsSync(p) { return String(p).startsWith(cfg.existsOnlyUnder || '') ? fs.existsSync(p) : false; },
});
const sandbox = {
  require(m) {
    if (m === 'electron') return electronMock;
    if (m === './real-stack.cjs') {
      return { startRealStack() { realStackCalls += 1; return { start: async () => ({ url: 'http://127.0.0.1:4001', backendUrl: 'http://127.0.0.1:4002', localToken: 't'.repeat(64) }), stop: async () => {} }; } };
    }
    if (m === 'child_process') return { spawn: spawnFake };
    if (m === 'http') return http;
    if (m === 'fs') return fsMock;
    return origRequire(m);
  },
  process: Object.assign(Object.create(process), {
    env: envCopy,
    resourcesPath: cfg.resourcesPath || '',
    cwd: () => cfg.fakeCwd,
  }),
  console, setTimeout, clearTimeout, URL, Promise, Buffer,
  __dirname: cfg.moduleDir || mainDir, __filename: mainPath,
  Symbol, Object, Array, Error, String, Number, Boolean, Math, JSON, RegExp, Map, Set, Date,
};
sandbox.globalThis = sandbox;
const src = fs.readFileSync(mainPath, 'utf8') +
  '\n;globalThis.__t = { doStartBackend, realMode: () => realMode, resolvePythonModuleRoot, resolveRepoRoot };';
vm.runInNewContext(src, sandbox, { filename: mainPath });
const t = sandbox.__t;

(async () => {
  const out = { isPackaged: Boolean(cfg.isPackaged) };
  try {
    const info = await t.doStartBackend(false);
    out.backendUrl = info.backendUrl;
  } catch (err) { out.error = String((err && err.message) || err); }
  out.realMode = t.realMode();
  out.realStackCalls = realStackCalls;
  out.spawnArgs = spawned.map((c) => c.args.join(' '));
  if (cfg.probeModuleRoot) {
    out.moduleRoot = t.resolvePythonModuleRoot();
  }
  console.log('RESULT:' + JSON.stringify(out));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


def _run_main(tmp_path: Path, **cfg: object) -> dict:
    udata = tmp_path / "udata"
    udata.mkdir(exist_ok=True)
    base = dict(
        udata=str(udata), exePath=str(tmp_path / "WebGIS.exe"), fakeCwd=str(tmp_path / "cwd"),
        existsOnlyUnder=str(tmp_path),
    )
    base.update(cfg)
    return _run_node(_MAIN_PRELUDE, MAIN_CJS, json.dumps(base))


@requires_node
def test_f384_packaged_build_defaults_to_prototype_mode_dev_defaults_to_real(tmp_path):
    """F384：打包安装版没有源码 .venv / frontend/node_modules，默认 real 必启动失败——
    打包态默认 prototype；开发态仍默认 real；显式 WEBGIS_DESKTOP_MODE 可覆盖。"""
    packaged = _run_main(tmp_path, isPackaged=True)
    assert packaged["realMode"] is False, packaged
    assert packaged["realStackCalls"] == 0
    assert any("-m prototype.agent_harness" in a for a in packaged["spawnArgs"]), packaged

    dev = _run_main(tmp_path, isPackaged=False)
    assert dev["realMode"] is True and dev["realStackCalls"] == 1, dev
    assert dev["backendUrl"] == "http://127.0.0.1:4001"

    explicit_real = _run_main(tmp_path, isPackaged=True, env={"WEBGIS_DESKTOP_MODE": "real"})
    assert explicit_real["realMode"] is True and explicit_real["realStackCalls"] == 1, explicit_real

    explicit_proto = _run_main(tmp_path, isPackaged=False, env={"WEBGIS_DESKTOP_MODE": "prototype"})
    assert explicit_proto["realMode"] is False and explicit_proto["realStackCalls"] == 0, explicit_proto


@requires_node
def test_f382_prototype_mode_module_root_never_comes_from_cwd(tmp_path):
    """F382 同类：prototype 模式的 Python 模块根目录会进 PYTHONPATH，也不能信任 cwd。"""
    attacker = _make_fake_repo(tmp_path / "cwd" / "planted", with_venv=False, with_next=False)
    module_dir = tmp_path / "app" / "prototype" / "agent_harness" / "desktop"
    module_dir.mkdir(parents=True)
    result = _run_main(
        tmp_path, isPackaged=True, probeModuleRoot=True,
        moduleDir=str(module_dir), fakeCwd=str(attacker), resourcesPath=str(tmp_path / "no-resources"),
    )
    assert result["moduleRoot"], result
    assert not Path(result["moduleRoot"]).resolve().is_relative_to(attacker.resolve()), result
    assert Path(result["moduleRoot"]).resolve().is_relative_to(tmp_path.resolve()), result
    # 显式 WEBGIS_REPO_ROOT 优先于可执行文件目录 / cwd
    explicit = _make_fake_repo(tmp_path / "explicit", with_venv=False, with_next=False)
    result2 = _run_main(
        tmp_path, isPackaged=True, probeModuleRoot=True, moduleDir=str(module_dir),
        fakeCwd=str(attacker), resourcesPath=str(tmp_path / "no-resources"),
        env={"WEBGIS_REPO_ROOT": str(explicit)},
    )
    assert Path(result2["moduleRoot"]).resolve() == explicit.resolve(), result2


# ── F379：匿名 /health 不披露 worker 拓扑 ──────────────────────────────────────


def _f379_facts() -> dict:
    return dict(enabled=True, bridge_present=True, alive=True, entry_built=True, probe_ok=True)


def test_f379_anonymous_health_hides_worker_topology_and_vendor(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.routes import health as health_mod
    from app.core.auth import get_current_user_optional

    monkeypatch.setattr(health_mod, "_pi_mode_facts", _f379_facts)
    monkeypatch.setattr(health_mod, "_live_agent_runtime", lambda: "pi")
    monkeypatch.setattr(health_mod, "_pi_workers_alive", lambda: "1/2")
    monkeypatch.setattr(health_mod, "_pi_vendor_summary", lambda: "built (release)")

    app = FastAPI()
    app.include_router(health_mod.router, prefix="/api/v1")
    client = TestClient(app)
    body = client.get("/api/v1/health").json()
    # 存活事实与 ADR-0286 D3 要求的运行时披露保持匿名可见
    assert body["status"] == "healthy"
    assert body["agent_runtime"] == "pi"
    assert body["agent_runtime_mode"] == "native" and body["agent_runtime_reason"] == ""
    # F379：池拓扑与 vendor 入口形态对匿名调用方不可见
    assert body["pi_workers_alive"] is None and body["pi_vendor"] is None
    # 带了无效 Bearer → 401（可选鉴权依赖确实挂在 /health 上，而不是被绕过）
    assert client.get("/api/v1/health", headers={"Authorization": "Bearer garbage"}).status_code == 401

    authed = FastAPI()
    authed.include_router(health_mod.router, prefix="/api/v1")
    authed.dependency_overrides[get_current_user_optional] = lambda: {"user_id": "u-ops", "role": "admin"}
    body2 = TestClient(authed).get("/api/v1/health").json()
    assert body2["pi_workers_alive"] == "1/2" and body2["pi_vendor"] == "built (release)"


def test_f379_frontend_health_client_sends_jwt_when_signed_in():
    """F379 前端侧：运营面板拉 /health 不再 skipAuth（已登录时带 JWT 才能拿到拓扑）。"""
    client = (REPO / "frontend" / "lib" / "api" / "system-health.ts").read_text(encoding="utf-8")
    match = re.search(r"export async function getHealthBasic\([^)]*\)[^{]*\{(.*?)\n\}", client, flags=re.DOTALL)
    assert match, "getHealthBasic 必须存在"
    body = match.group(1)
    assert "skipAuth" not in body, "getHealthBasic 不能再 skipAuth，否则已登录也拿不到 pi_workers_alive/pi_vendor"
    assert "apiFetch<HealthBasic>('/api/v1/health'" in body


# ── F380 / F381：原型权限门与 Mock 距离 ────────────────────────────────────────


def _proto_harness(permission_mode: str = "ask"):
    from prototype.agent_harness.harness import AgentHarness
    from prototype.agent_harness.store import SQLiteStore
    from prototype.agent_harness.turn_loop import MockTurnLoop

    store = SQLiteStore(":memory:")
    return AgentHarness(store, MockTurnLoop(step_delay=0)), store


async def _collect(harness, session_id: str, text: str, decide=None):
    events = []
    async for event in harness.stream_turn(session_id, text):
        events.append(event)
        if decide and event["type"] == "permission.requested":
            harness.resolve_permission(event["payload"]["id"], decide(event["payload"]))
    return events


def _side_effect_types(events):
    return [e["type"] for e in events if e["type"] in {"tool.call", "map.layer.updated", "artifact.created"}]


def test_f380_central_side_effect_table_allowlists_only_map_status():
    from prototype.agent_harness.turn_loop import (
        PERMISSION_COVERS,
        READ_ONLY_TOOLS,
        permission_covers,
        tool_requires_permission,
    )

    assert READ_ONLY_TOOLS == {"webgis_map_status"}
    for tool in (
        "webgis_data_inspect", "webgis_buffer", "webgis_overlay", "webgis_analysis",
        "webgis_model_run", "webgis_review", "webgis_query", "webgis_python",
        "webgis_layer_upsert", "totally_unknown_tool", "",
    ):
        assert tool_requires_permission(tool) is True, tool
    assert tool_requires_permission("webgis_map_status") is False
    assert permission_covers("webgis_buffer") == ("webgis_buffer", "webgis_layer_upsert")
    assert permission_covers("webgis_overlay") == ("webgis_overlay",)
    for covered in PERMISSION_COVERS["webgis_buffer"]:
        assert tool_requires_permission(covered) is True


@pytest.mark.parametrize("prompt,tool,layer_id", [
    ("把「成都小学 POI」叠加到地图上", "webgis_overlay", "chengdu_schools"),
    ("运行模型「学校可达性」", "webgis_model_run", "model_output"),
    ("复核「精度核查」的抽样结果", "webgis_review", None),
    ("查询数据湖里的学校表 SQL", "webgis_query", None),
    ("帮我看看这段 python 代码", "webgis_python", None),
    ("分析成都小学 POI 的空间热点", "webgis_analysis", "analysis_hotspot"),
])
def test_f380_mock_panel_actions_go_through_permission_gate(prompt, tool, layer_id):
    import asyncio

    # 1) ask + 拒绝：不发 tool.call、不上图、不登记产物
    harness, store = _proto_harness()
    try:
        session = harness.create_session(permission_mode="ask")
        events = asyncio.run(_collect(harness, session.id, prompt, decide=lambda p: "denied"))
        requested = [e for e in events if e["type"] == "permission.requested"]
        assert requested and requested[0]["payload"]["tool"] == tool, [e["type"] for e in events]
        assert requested[0]["payload"]["risk"] == "medium"
        assert _side_effect_types(events) == [], _side_effect_types(events)
        assert events[-1]["type"] == "turn.completed"
        proj = harness.get_bundle(session.id)["projection"]
        assert proj["map_layers"] == [] and proj["artifacts"] == []
        assert any(t["status"] == "denied" for t in proj["tools"])

        # 2) plan：harness 自动拒绝，同样没有副作用
        plan_session = harness.create_session(permission_mode="plan")
        plan_events = asyncio.run(_collect(harness, plan_session.id, prompt))
        decided = [e for e in plan_events if e["type"] == "permission.decided"]
        assert decided and decided[0]["payload"]["decision"] == "denied"
        assert _side_effect_types(plan_events) == []
        assert harness.get_bundle(plan_session.id)["projection"]["map_layers"] == []

        # 3) ask + 批准：副作用事件照常发出
        ok_session = harness.create_session(permission_mode="ask")
        ok_events = asyncio.run(_collect(harness, ok_session.id, prompt, decide=lambda p: "approved"))
        calls = [e for e in ok_events if e["type"] == "tool.call"]
        assert calls and calls[0]["payload"]["name"] == tool
        layers = [e["payload"]["id"] for e in ok_events if e["type"] == "map.layer.updated"]
        assert (layer_id in layers) if layer_id else (layers == [])
        # 直接驱动 MockTurnLoop（不经 harness）也必须先 yield permission.requested
        kinds_before_permission = asyncio.run(_side_effects_before_first_permission(prompt))
        assert kinds_before_permission == [], kinds_before_permission
    finally:
        store.close()


async def _side_effects_before_first_permission(prompt: str) -> list[str]:
    """直接跑 MockTurnLoop：permission.requested 之前出现的副作用事件类型。"""
    from prototype.agent_harness.turn_loop import MockTurnLoop

    agen = MockTurnLoop(step_delay=0).run_turn(_ctx("direct", prompt, "ask"))
    side: list[str] = []
    try:
        while True:
            draft = await agen.__anext__()
            if draft.type == "permission.requested":
                return side
            if draft.type in {"tool.call", "map.layer.updated", "artifact.created"}:
                side.append(draft.type)
    except StopAsyncIteration:
        return ["<no permission.requested>"] + side
    finally:
        await agen.aclose()


def _ctx(session_id: str, text: str, mode: str):
    from prototype.agent_harness.models import AgentSession
    from prototype.agent_harness.turn_loop import TurnContext

    return TurnContext(
        session=AgentSession(id=session_id, title="t", model="mock-gis-1", permission_mode=mode),
        turn_id=f"turn-{session_id}", user_input=text, cancel_event=asyncio.Event(),
        model="mock-gis-1", permission_mode=mode, map_layers=[], recent_messages=[],
    )


def test_f380_mock_data_inspect_steps_are_gated_too():
    import asyncio

    for prompt, tool in (("成都小学分布", "webgis_data_inspect"), ("做缓冲区", "webgis_data_inspect")):
        harness, store = _proto_harness()
        try:
            session = harness.create_session(permission_mode="plan")
            events = asyncio.run(_collect(harness, session.id, prompt))
            requested = [e["payload"]["tool"] for e in events if e["type"] == "permission.requested"]
            assert requested and requested[0] == tool, (prompt, requested)
            assert _side_effect_types(events) == [], (prompt, _side_effect_types(events))
            assert harness.get_bundle(session.id)["projection"]["map_layers"] == []
        finally:
            store.close()


def test_f380_harness_fails_closed_when_adapter_skips_permission_request():
    """适配器（任何来源）直接发副作用 tool.call / map.layer.updated：ask/plan 模式整轮
    failed、不落副作用事件；auto 模式按定义免审批；只读工具不受影响。"""
    from prototype.agent_harness.harness import AgentHarness
    from prototype.agent_harness.models import EventDraft
    from prototype.agent_harness.store import SQLiteStore

    class RogueLoop:
        def __init__(self, drafts):
            self.drafts = drafts

        async def run_turn(self, ctx):
            for draft in self.drafts:
                yield draft

    def run(mode: str, drafts, decide=None):
        store = SQLiteStore(":memory:")
        harness = AgentHarness(store, RogueLoop(drafts))
        session = harness.create_session(permission_mode=mode)
        events = asyncio.run(_collect(harness, session.id, "x", decide=decide))
        types = [e["type"] for e in events]
        side = [t for t in types if t in {"tool.call", "map.layer.updated", "artifact.created"}]
        failed = [e["payload"].get("error", "") for e in events if e["type"] == "turn.failed"]
        store.close()
        return types, side, failed

    rogue_call = [EventDraft("tool.call", {"id": "t1", "name": "webgis_overlay", "args": {}, "risk": "low"})]
    types, side, failed = run("ask", rogue_call)
    assert side == [] and types[-1] == "turn.failed", types
    assert failed and "未经审批" in failed[0] and "webgis_overlay" in failed[0], failed

    types_plan, side_plan, failed_plan = run("plan", rogue_call)
    assert side_plan == [] and types_plan[-1] == "turn.failed" and "未经审批" in failed_plan[0]

    types_auto, side_auto, _ = run("auto", rogue_call)
    assert side_auto == ["tool.call"] and types_auto[-1] == "turn.completed"

    readonly = [EventDraft("tool.call", {"id": "t1", "name": "webgis_map_status", "args": {}, "risk": "low"})]
    types_ro, side_ro, _ = run("ask", readonly)
    assert side_ro == ["tool.call"] and types_ro[-1] == "turn.completed"

    # 已批准一次后，另一次未审批的副作用调用仍然 fail-closed（不是"批一次全放行"）
    twice = [
        EventDraft("permission.requested", {"id": "p1", "tool": "webgis_overlay", "args": {}, "risk": "medium", "reason": "r"}),
        EventDraft("tool.call", {"id": "t1", "name": "webgis_overlay", "args": {}, "risk": "medium"}),
        EventDraft("tool.call", {"id": "t2", "name": "webgis_overlay", "args": {}, "risk": "medium"}),
    ]
    types2, side2, failed2 = run("ask", twice, decide=lambda p: "approved")
    assert side2 == ["tool.call"] and types2[-1] == "turn.failed", types2
    assert "未经审批" in failed2[0]

    # 批准后放行的调用覆盖到的副作用事件可以通过（buffer 批准覆盖 layer_upsert）
    covered = [
        EventDraft("permission.requested", {"id": "p1", "tool": "webgis_buffer", "args": {}, "risk": "medium", "reason": "r"}),
        EventDraft("tool.call", {"id": "t1", "name": "webgis_buffer", "args": {}, "risk": "medium"}),
        EventDraft("tool.call", {"id": "t2", "name": "webgis_layer_upsert", "args": {}, "risk": "low"}),
        EventDraft("map.layer.updated", {"id": "buffer_300m", "name": "x", "kind": "buffers"}),
        EventDraft("artifact.created", {"id": "a1", "name": "b.geojson", "kind": "geojson", "ref": "ref:x"}),
    ]
    types_ok, side_ok, failed_ok = run("ask", covered, decide=lambda p: "approved")
    assert failed_ok == [] and types_ok[-1] == "turn.completed"
    assert side_ok == ["tool.call", "tool.call", "map.layer.updated", "artifact.created"]

    # 副作用事件只能跟在已批准的调用之后
    types3, side3, failed3 = run("ask", [EventDraft("map.layer.updated", {"id": "buffer_300m", "name": "x", "kind": "buffers"})])
    assert side3 == [] and types3[-1] == "turn.failed" and "已批准" in failed3[0]


def test_f380_pi_extension_fails_closed_without_callback_and_gates_all_side_effect_tools():
    """真实执行 pi_extension.mjs：只有 webgis_map_status 免审批；其余工具在 ask 模式
    一律回调，回调地址 / 令牌缺失或权限模式未声明时拒绝；显式 auto 才放行。"""
    runner = r"""
const http = require('node:http');
const { pathToFileURL } = require('node:url');
const [extPath, mode, decision] = process.argv.slice(1);
(async () => {
  const requests = [];
  let server = null;
  if (mode !== 'nocallback' && mode !== 'auto') {
    server = http.createServer((req, res) => {
      let body = '';
      req.on('data', (c) => { body += c; });
      req.on('end', () => {
        let tool = null;
        try { tool = JSON.parse(body).tool; } catch (_) { tool = null; }
        requests.push({ url: req.url, token: req.headers['x-prototype-token'], tool });
        res.setHeader('content-type', 'application/json');
        if (decision === 'fail') { res.statusCode = 500; res.end('{}'); return; }
        res.end(JSON.stringify({ decision }));
      });
    });
    await new Promise((r) => server.listen(0, '127.0.0.1', r));
    process.env.PROTOTYPE_PI_CALLBACK_URL = 'http://127.0.0.1:' + server.address().port;
    process.env.PROTOTYPE_PI_CALLBACK_TOKEN = 'tok-123';
  }
  if (mode === 'auto') process.env.PROTOTYPE_PI_PERMISSION_MODE = 'auto';
  if (mode === 'weird') process.env.PROTOTYPE_PI_PERMISSION_MODE = 'plan-ish';
  const mod = await import(pathToFileURL(extPath).href);
  const tools = {};
  mod.default({ registerTool(def) { tools[def.name] = def; } });
  const results = {};
  for (const [name, def] of Object.entries(tools)) {
    const out = await def.execute('call-1', name === 'webgis_buffer' ? { distance_m: 300 } : { query: 'q' });
    results[name] = { denied: Boolean(out.isError), hasLayer: Boolean(out.details && out.details.layer), hasArtifacts: Array.isArray(out.details && out.details.artifacts) };
  }
  if (server) await new Promise((r) => server.close(r));
  console.log('RESULT:' + JSON.stringify({ results, requested: requests.map((r) => r.tool), urls: requests.map((r) => r.url), tokensOk: requests.every((r) => r.token === 'tok-123') }));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""
    ext = str(PI_EXTENSION)
    side_effect_tools = {
        "webgis_data_inspect", "webgis_buffer", "webgis_overlay", "webgis_analysis",
        "webgis_model_run", "webgis_review", "webgis_query", "webgis_python",
    }

    def run(mode: str, decision: str = "approved") -> dict:
        return _run_node(runner, ext, mode, decision)

    # 缺省（环境变量一个都没有）：按 ask 处理且回调缺失 → 副作用工具全部拒绝，只读工具放行
    nocb = run("nocallback")
    assert set(nocb["results"]) == side_effect_tools | {"webgis_map_status"}
    for tool in side_effect_tools:
        assert nocb["results"][tool]["denied"] is True, (tool, nocb)
        assert nocb["results"][tool]["hasLayer"] is False and nocb["results"][tool]["hasArtifacts"] is False
    assert nocb["results"]["webgis_map_status"]["denied"] is False
    # 显式 auto：宿主明确声明才放行
    auto = run("auto")
    assert all(auto["results"][t]["denied"] is False for t in side_effect_tools)
    # ask + 回调批准：全部副作用工具（含 data_inspect / review / query / python）都回调，只读工具不回调
    approved = run("ask", "approved")
    assert set(approved["requested"]) == side_effect_tools, approved["requested"]
    assert approved["urls"] and all(u == "/permission" for u in approved["urls"])
    assert approved["tokensOk"] is True
    assert all(approved["results"][t]["denied"] is False for t in side_effect_tools)
    # ask + 拒绝 / HTTP 失败 / 未知模式值 → fail-closed
    denied = run("ask", "denied")
    assert all(denied["results"][t]["denied"] is True for t in side_effect_tools)
    failed = run("ask", "fail")
    assert all(failed["results"][t]["denied"] is True for t in side_effect_tools)
    weird = run("weird", "approved")
    assert set(weird["requested"]) == side_effect_tools, "unknown mode must behave as ask (call back)"


def test_f380_pi_turn_loop_risk_and_mock_permission_metadata_follow_side_effect_table():
    from prototype.agent_harness import pi_turn_loop, turn_loop

    src = Path(pi_turn_loop.__file__).read_text(encoding="utf-8")
    assert 'tool_name == "webgis_buffer" else "low"' not in src, "risk 不能再按工具名硬编码"
    assert "tool_requires_permission(tool_name)" in src
    # Mock 场景里每个 tool.call 之前都有同工具的 permission.requested（只读工具除外）
    src = Path(turn_loop.__file__).read_text(encoding="utf-8")
    assert 'WRITE_TOOLS' not in src


# ── F381：Mock 小数距离不被截断 ────────────────────────────────────────────────


def test_f381_fractional_buffer_distance_is_consistent_across_permission_result_and_layer():
    import asyncio

    harness, store = _proto_harness()
    try:
        session = harness.create_session(permission_mode="auto")
        events = asyncio.run(_collect(harness, session.id, "把成都小学 POI 做 500.5m 缓冲区"))
        perms = [e["payload"] for e in events if e["type"] == "permission.requested" and e["payload"]["tool"] == "webgis_buffer"]
        results = [e["payload"] for e in events if e["type"] == "tool.result" and e["payload"].get("name") == "webgis_buffer"]
        layers = [e["payload"] for e in events if e["type"] == "map.layer.updated" and e["payload"].get("kind") == "buffers"]
        assert perms and results and layers
        assert perms[0]["args"]["distance_m"] == 500.5
        assert results[0]["data"]["distance_m"] == 500.5, results[0]
        assert layers[0]["distance_m"] == 500.5 and layers[0]["name"] == "500.5m 缓冲区"
        arts = [e["payload"] for e in events if e["type"] == "artifact.created" and "buffer_" in e["payload"]["name"]]
        assert arts[0]["name"] == "buffer_500.5m.geojson" and arts[0]["ref"] == "ref:geojson-buffer-500.5"

        # 跟进更新场景（此前连权限参数都被 int() 截断）
        update = asyncio.run(_collect(harness, session.id, "把缓冲区改成 750.25 米"))
        up_perms = [e["payload"] for e in update if e["type"] == "permission.requested" and e["payload"]["tool"] == "webgis_buffer"]
        up_layers = [e["payload"] for e in update if e["type"] == "map.layer.updated" and e["payload"].get("kind") == "buffers"]
        assert up_perms[0]["args"]["distance_m"] == 750.25
        assert up_layers[0]["distance_m"] == 750.25 and up_layers[0]["name"] == "750.25m 缓冲区"
        buf = next(layer for layer in harness.get_bundle(session.id)["projection"]["map_layers"] if layer["kind"] == "buffers")
        assert buf["distance_m"] == 750.25
        # 向后兼容：整数距离仍然是 int（既有事件载荷逐字节不变）
        integer_distance = _collect_distance(harness, session.id, "把缓冲区改成 800 米")
        assert integer_distance == 800 and isinstance(integer_distance, int)
    finally:
        store.close()


def _collect_distance(harness, session_id: str, text: str):
    import asyncio

    events = asyncio.run(_collect(harness, session_id, text))
    layers = [e["payload"] for e in events if e["type"] == "map.layer.updated" and e["payload"].get("kind") == "buffers"]
    return layers[0]["distance_m"]


# ── F385 / F386：Pi 权限回调服务 ──────────────────────────────────────────────


class _FakeStdin:
    def write(self, b):
        pass

    async def drain(self):
        pass

    def is_closing(self):
        return False

    def close(self):
        pass


class _FakeProc:
    def __init__(self, data: bytes = b"") -> None:
        self.stdout = asyncio.StreamReader()
        self.stdout.feed_data(data)
        if data:
            self.stdout.feed_eof()
        self.stderr = asyncio.StreamReader()
        self.stderr.feed_eof()
        self.stdin = _FakeStdin()
        self.returncode = None

    def terminate(self):
        self.returncode = -15

    def kill(self):
        self.returncode = -9

    async def wait(self):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


def _capture_callback_servers(monkeypatch) -> list:
    from prototype.agent_harness import pi_turn_loop

    servers: list = []
    real_start_server = asyncio.start_server

    async def fake_start_server(handler, host="127.0.0.1", port=0, **kwargs):
        srv = await real_start_server(handler, host, port, **kwargs)
        srv.handler_kwargs = kwargs
        servers.append(srv)
        return srv

    monkeypatch.setattr(pi_turn_loop.asyncio, "start_server", fake_start_server)
    return servers


def _pi_ctx(mode: str = "ask"):
    from prototype.agent_harness.models import AgentSession
    from prototype.agent_harness.turn_loop import TurnContext

    return TurnContext(
        session=AgentSession(id="s-f385", title="t", model="pi/glm-5.3", permission_mode=mode),
        turn_id="t-f385", user_input="hi", cancel_event=asyncio.Event(), model="pi/glm-5.3",
        permission_mode=mode, map_layers=[], recent_messages=[],
    )


async def _drive_callback_server(monkeypatch, *, token_out: list | None = None, keep_open: bool = True):
    """启动 PiTurnLoopAdapter.run_turn 到「Pi 子进程已 spawn」的状态，返回 (agen, servers)。"""
    from prototype.agent_harness import pi_turn_loop

    servers = _capture_callback_servers(monkeypatch)
    proc = _FakeProc()
    captured_env: dict = {}

    async def fake_spawn(*a, **kw):
        captured_env.update(kw.get("env") or {})
        return proc

    monkeypatch.setattr(pi_turn_loop.asyncio, "create_subprocess_exec", fake_spawn)
    monkeypatch.setattr(pi_turn_loop.PiTurnLoopAdapter, "_build_args", lambda self, ctx: ["fake-pi"])
    adapter = pi_turn_loop.PiTurnLoopAdapter(timeout=30)
    agen = adapter.run_turn(_pi_ctx("ask"))
    first = asyncio.create_task(agen.__anext__())
    for _ in range(200):
        if servers and captured_env:
            break
        await asyncio.sleep(0.01)
    assert servers, "callback server was never started"
    if token_out is not None:
        token_out.append(captured_env.get("PROTOTYPE_PI_CALLBACK_TOKEN", ""))
    return agen, servers, first


async def _close_adapter(agen, *tasks) -> None:
    """先取消仍在等待 Pi 事件的 asend/__anext__ 任务，再关闭生成器（否则 aclose 会报 already running）。"""
    for task in tasks:
        task.cancel()
    for task in tasks:
        with contextlib.suppress(BaseException):
            await task
    with contextlib.suppress(RuntimeError):
        await agen.aclose()


async def test_f385_callback_server_rejects_oversized_request_head_before_auth(monkeypatch):
    from prototype.agent_harness import pi_turn_loop

    # 服务端视角：记录处理器对每个连接回的状态码（客户端在连接被重置时可能读不到响应）
    responded: list[int] = []
    real_respond = pi_turn_loop._respond

    async def recording_respond(writer, status, body):
        responded.append(status)
        return await real_respond(writer, status, body)

    monkeypatch.setattr(pi_turn_loop, "_respond", recording_respond)
    agen, servers, first = await _drive_callback_server(monkeypatch)
    try:
        port = servers[0].sockets[0].getsockname()[1]
        assert servers[0].handler_kwargs.get("limit") == pi_turn_loop._MAX_LINE_BYTES

        async def send(payload: bytes, chunk: int = 32 * 1024) -> bytes:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            try:
                for i in range(0, len(payload), chunk):
                    writer.write(payload[i:i + chunk])
                    try:
                        await writer.drain()
                    except (ConnectionResetError, BrokenPipeError):
                        break  # 服务端已按上限关闭连接
                try:
                    return await asyncio.wait_for(reader.read(4096), timeout=5)
                except (ConnectionResetError, BrokenPipeError, asyncio.TimeoutError):
                    return b""
            finally:
                writer.close()

        # 1) 头部总量 > 64 KiB（每行都 < 8 KiB，共 70 行）：鉴权之前就 431 关闭
        big_headers = b"POST /permission HTTP/1.1\r\nHost: x\r\n" + b"".join(
            b"X-A-%d: %s\r\n" % (i, b"a" * 1000) for i in range(70)
        )
        resp = await send(big_headers)
        assert resp.startswith(b"HTTP/1.1 431") or resp == b"", resp[:64]

        # 2) 单行 > 8 KiB
        resp = await send(b"POST /permission HTTP/1.1\r\nX-Big: " + b"b" * 9000)
        assert resp.startswith(b"HTTP/1.1 431"), resp[:64]

        # 3) 头部条数 > 256（总量很小也拒绝）
        resp = await send(b"POST /permission HTTP/1.1\r\n" + b"".join(b"X-N-%d: 1\r\n" % i for i in range(300)))
        assert resp.startswith(b"HTTP/1.1 431"), resp[:64]

        # 4) 没 token 的正常请求仍是 403 + denied（既有 fail-closed 语义不变）
        resp = await send(b"POST /permission HTTP/1.1\r\nHost: x\r\nContent-Length: 2\r\n\r\n{}")
        assert resp.startswith(b"HTTP/1.1 403"), resp[:64]
        await asyncio.sleep(0.05)
        assert responded[:4] == [431, 431, 431, 403], responded
    finally:
        await _close_adapter(agen, first)


async def test_f385_request_head_reader_is_bounded_and_valid_requests_still_work(monkeypatch):
    from prototype.agent_harness import pi_turn_loop

    # 单元：有界读取器
    async def read_head(data: bytes, limit: int = pi_turn_loop._MAX_LINE_BYTES):
        reader = asyncio.StreamReader(limit=limit)
        reader.feed_data(data)
        reader.feed_eof()
        return await pi_turn_loop._read_request_head(reader)

    line, headers = await read_head(b"POST /permission HTTP/1.1\r\nX-A: 1\r\nX-B: two\r\n\r\n")
    assert line == "POST /permission HTTP/1.1" and headers == {"x-a": "1", "x-b": "two"}
    # 单行超限 → _RequestTooLarge（而不是无界读完）
    with pytest.raises(pi_turn_loop._RequestTooLarge):
        await read_head(b"POST /permission HTTP/1.1\r\nX-Big: " + b"c" * 9000)
    # 总量超限（每行 1 KiB）→ 65 行即拒
    payload = b"POST /permission HTTP/1.1\r\n" + b"".join(b"X-A-%d: %s\r\n" % (i, b"a" * 1000) for i in range(65))
    with pytest.raises(pi_turn_loop._RequestTooLarge):
        await read_head(payload)
    # 条数超限
    with pytest.raises(pi_turn_loop._RequestTooLarge):
        await read_head(b"POST /permission HTTP/1.1\r\n" + b"".join(b"X-N-%d: 1\r\n" % i for i in range(257)))
    # 客户端没发请求行就断开
    reader = asyncio.StreamReader(limit=8192)
    reader.feed_eof()
    with pytest.raises(ConnectionError):
        await pi_turn_loop._read_request_head(reader)

    # 端到端：带正确 token 的合法回调仍能走完整权限流程（200 + approved）
    token_box: list = []
    agen, servers, first = await _drive_callback_server(monkeypatch, token_out=token_box)
    second = None
    try:
        token = token_box[0]
        assert token
        port = servers[0].sockets[0].getsockname()[1]
        body = json.dumps({"tool": "webgis_buffer", "args": {"distance_m": 300}, "reason": "r"}).encode()
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(
            b"POST /permission HTTP/1.1\r\nHost: x\r\nX-Prototype-Token: " + token.encode() + b"\r\n"
            b"Content-Type: application/json\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
        )
        await writer.drain()
        draft = await asyncio.wait_for(asyncio.shield(first), timeout=5)
        assert draft.type == "permission.requested" and draft.payload["tool"] == "webgis_buffer"
        assert draft.payload["risk"] == "medium"
        second = asyncio.create_task(agen.asend("approved"))
        resp = await asyncio.wait_for(reader.read(4096), timeout=5)
        assert resp.startswith(b"HTTP/1.1 200"), resp[:80]
        assert b'{"decision": "approved"}' in resp or b'{"decision":"approved"}' in resp
        writer.close()
        # asend 返回后适配器继续等下一条 Pi 事件；关掉生成器即可清理
    finally:
        await _close_adapter(agen, *([second] if second is not None else []))


async def test_f386_callback_server_is_closed_when_pi_spawn_fails(monkeypatch):
    """连续 3 次 spawn 失败，不能留下任何仍在 accept 的监听器（已实测复现的泄漏）。"""
    from prototype.agent_harness import pi_turn_loop

    servers = _capture_callback_servers(monkeypatch)

    async def failing_spawn(*a, **kw):
        raise FileNotFoundError("pi")

    monkeypatch.setattr(pi_turn_loop.asyncio, "create_subprocess_exec", failing_spawn)
    monkeypatch.setattr(pi_turn_loop.PiTurnLoopAdapter, "_build_args", lambda self, ctx: ["fake-pi"])
    adapter = pi_turn_loop.PiTurnLoopAdapter(timeout=5)
    for _ in range(3):
        agen = adapter.run_turn(_pi_ctx("ask"))
        with pytest.raises(FileNotFoundError):
            await agen.__anext__()
        await agen.aclose()
    assert len(servers) == 3
    for srv in servers:
        assert srv.is_serving() is False, "callback server still accepting after spawn failure"
        await asyncio.wait_for(srv.wait_closed(), timeout=5)  # 已 close 且等待完成


# ── F388 / F389 / F390 / F391：静态 Workbench ──────────────────────────────────

_WB_PRELUDE = r"""
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const [htmlPath, scenario] = process.argv.slice(1);
const html = fs.readFileSync(htmlPath, 'utf8');
const match = html.match(/<script type="module">([\s\S]*?)<\/script>/);
assert(match, 'workbench must contain its module script');
let src = match[1].replace(/^import .*$/gm, '');
const hook = '\n;globalThis.__wb = { state, render, sendMessage, handleStreamEvent, renderTranscript, scheduleRender, decidePermission, quickSend, $, el, project, updateControls };\n';
const idx = src.lastIndexOf('})();');
assert(idx > 0, 'module IIFE closing not found');
src = src.slice(0, idx) + hook + src.slice(idx);

class FakeElement {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.childNodes = [];
    this.parentNode = null;
    this.className = '';
    this.style = { setProperty() {}, cssText: '' };
    this.listeners = {};
    this._text = '';
    this.disabled = false;
    this.value = '';
    this.id = '';
    this.open = false;
    this.resets = 0;
    this.scrollHeight = 1000;
    this.scrollTop = 0;
    this.clientHeight = 500;
    this.dataset = {};
    this.title = '';
    this.href = '';
    this.type = '';
  }
  get classList() {
    const self = this;
    return {
      add(...c) { self.className = (self.className + ' ' + c.join(' ')).trim(); },
      remove(...c) { const drop = new Set(c); self.className = self.className.split(/\s+/).filter((x) => x && !drop.has(x)).join(' '); },
      toggle(c, force) { const has = self.className.split(/\s+/).includes(c); const want = force === undefined ? !has : Boolean(force); if (want) this.add(c); else this.remove(c); return want; },
      contains(c) { return self.className.split(/\s+/).includes(c); },
    };
  }
  set innerHTML(v) { if (v === '' || v === undefined || v === null) { this.childNodes = []; this._text = ''; } this.resets += 1; }
  get innerHTML() { return this._text; }
  set textContent(v) { this.childNodes = []; this._text = String(v); }
  get textContent() { return this._text + this.childNodes.map((n) => n.textContent).join(''); }
  appendChild(n) { if (n.parentNode) n.parentNode.removeChild(n); n.parentNode = this; this.childNodes.push(n); return n; }
  append(...nodes) { for (const n of nodes) { if (typeof n === 'string') { const t = new FakeElement('#text'); t._text = n; this.appendChild(t); } else { this.appendChild(n); } } }
  removeChild(n) { const i = this.childNodes.indexOf(n); if (i >= 0) { this.childNodes.splice(i, 1); n.parentNode = null; } return n; }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  querySelector(sel) {
    const cls = sel.startsWith('.') ? sel.slice(1) : sel;
    const walk = (n) => { for (const c of n.childNodes) { if (typeof c.className === 'string' && c.className.split(/\s+/).includes(cls)) return c; const r = walk(c); if (r) return r; } return null; };
    return walk(this);
  }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  dispatch(type, ev) { const e = Object.assign({ defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, target: this }, ev || {}); for (const fn of this.listeners[type] || []) fn(e); return e; }
  setAttribute() {} getAttribute() { return null; } focus() {} blur() {} closest() { return null; }
  getBoundingClientRect() { return { x: 0, y: 0, width: 800, height: 600, top: 0, left: 0 }; }
}

const registry = new Map();
const rafQueue = [];
const document = {
  documentElement: new FakeElement('html'),
  body: new FakeElement('body'),
  getElementById(id) { if (!registry.has(id)) { const e = new FakeElement('div'); e.id = id; registry.set(id, e); } return registry.get(id); },
  createElement: (tag) => new FakeElement(tag),
  createElementNS: (_ns, tag) => new FakeElement(tag),
  querySelectorAll: () => [],
  querySelector: () => null,
  addEventListener() {},
  title: '',
};
const storage = new Map();
const fakeMaplibre = {
  Map: class { constructor() { this.handlers = {}; } on(ev, fn) { (this.handlers[ev] = this.handlers[ev] || []).push(fn); return this; } addControl() {} easeTo() {} resize() {} getLayer() { return false; } getSource() { return null; } addSource() {} addLayer() {} removeLayer() {} removeSource() {} setLayoutProperty() {} setPaintProperty() {} },
  NavigationControl: class {}, ScaleControl: class {},
  Popup: class { setLngLat() { return this; } setDOMContent() { return this; } addTo() { return this; } },
};
const sandbox = {
  console, setTimeout, clearTimeout, setInterval, clearInterval,
  TextDecoder, AbortController, URLSearchParams, URL, Promise, Object, Array, JSON, Math,
  Number, String, Boolean, Error, Map, Set, Symbol, RegExp, Date, parseInt, parseFloat, isNaN,
  document,
  localStorage: { getItem: (k) => (storage.has(k) ? storage.get(k) : null), setItem: (k, v) => storage.set(k, String(v)), removeItem: (k) => storage.delete(k) },
  requestAnimationFrame: (cb) => { rafQueue.push(cb); return rafQueue.length; },
  __flushRaf() { const q = rafQueue.splice(0); for (const cb of q) cb(); },
  fetch: (...a) => (globalThis.__fetch ? globalThis.__fetch(...a) : Promise.resolve({ ok: true, status: 200, json: async () => ({}), body: { getReader() { return { read: async () => ({ done: true }) }; } } })),
  maplibreModule: { default: fakeMaplibre },
  PANELS: [], PANEL_BY_ID: {},
  navigator: { clipboard: { writeText: async () => {} } },
  addEventListener() {}, removeEventListener() {},
  location: { href: '', search: '' },
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.runInNewContext(src, sandbox, { filename: htmlPath });
const wb = sandbox.__wb;
const $$ = (id) => wb.$(id);
const transcript = $$('transcript');
const session = { id: 'sess-1', title: 't', model: 'mock-gis-1', permission_mode: 'ask' };
const tick = (ms) => new Promise((r) => setTimeout(r, ms));
const okJson = (body) => ({ ok: true, status: 200, json: async () => body, body: { getReader() { return { read: async () => ({ done: true }) }; } } });
const emptyStream = () => ({ ok: true, status: 200, json: async () => ({}), body: { getReader() { return { read: async () => ({ done: true }) }; } } });

(async () => {
  await tick(20); // let loadHealth()/refreshSessions() settle
  const out = { scenario };

  if (scenario === 'ime') {
    wb.state.current = session.id; wb.state.session = session;
    const input = $$('message-input');
    let posts = 0;
    globalThis.__fetch = async (url, init) => {
      if (init && init.method === 'POST') posts += 1;
      if (String(url).includes('/api/sessions/sess-1')) return okJson({ session, events: [] });
      return emptyStream();
    };
    input.value = 'nihao';
    const composing = input.dispatch('keydown', { key: 'Enter', isComposing: true, keyCode: 229, shiftKey: false });
    assert.strictEqual(composing.defaultPrevented, false, 'IME composing Enter must not be swallowed');
    assert.strictEqual(posts, 0, 'IME composing Enter must not send');
    await tick(10);
    assert.strictEqual(posts, 0, 'IME composing Enter must not send (async)');
    const legacy229 = input.dispatch('keydown', { key: 'Enter', keyCode: 229, shiftKey: false });
    assert.strictEqual(legacy229.defaultPrevented, false);
    assert.strictEqual(posts, 0, 'legacy keyCode 229 must not send');
    const normal = input.dispatch('keydown', { key: 'Enter', keyCode: 13, shiftKey: false });
    assert.strictEqual(normal.defaultPrevented, true, 'plain Enter prevents default and sends');
    await tick(10);
    assert.strictEqual(posts, 1, 'plain Enter sends exactly once');
    const shiftEnter = input.dispatch('keydown', { key: 'Enter', keyCode: 13, shiftKey: true });
    assert.strictEqual(shiftEnter.defaultPrevented, false, 'Shift+Enter stays a newline');
    await tick(10);
    assert.strictEqual(posts, 1);
    // 合成已结束（compositionend 之后）的 Enter 照常发送
    input.value = 'hao';
    const afterComposition = input.dispatch('keydown', { key: 'Enter', isComposing: false, keyCode: 13, shiftKey: false });
    assert.strictEqual(afterComposition.defaultPrevented, true);
    await tick(10);
    assert.strictEqual(posts, 2);
  } else if (scenario === 'stream') {
    globalThis.__fetch = async () => emptyStream();
    wb.state.current = session.id; wb.state.session = session;
    wb.state.events.push(
      { seq: 1, turn_id: 't1', type: 'session.created', payload: {} },
      { seq: 2, turn_id: 't1', type: 'user.message', payload: { text: 'zuo huanchongqu' } },
      { seq: 3, turn_id: 't1', type: 'assistant.delta', payload: { channel: 'text', text: 'xian ' } },
    );
    wb.render();
    const resetsAfterFull = transcript.resets;
    const N = 2000;
    const t0 = Date.now();
    for (let i = 0; i < N; i++) wb.handleStreamEvent({ seq: 4 + i, turn_id: 't1', type: 'assistant.delta', payload: { channel: 'text', text: 'zi' } });
    out.deltaMs = Date.now() - t0;
    assert.strictEqual(transcript.resets, resetsAfterFull, 'text deltas must not rebuild the transcript');
    assert.strictEqual(wb.state.events.length, 3 + N);
    const textNode = () => transcript.querySelector('.msg-assistant').querySelector('.text');
    assert.strictEqual(textNode().textContent, 'xian ' + 'zi'.repeat(N), 'delta text appended in order');
    // 非增量事件：全量重绘按帧合并
    wb.handleStreamEvent({ seq: 4 + N, turn_id: 't1', type: 'turn.completed', payload: {} });
    assert.strictEqual(transcript.resets, resetsAfterFull, 'full render is deferred to the next frame');
    sandbox.__flushRaf();
    assert.strictEqual(transcript.resets, resetsAfterFull + 1, 'exactly one coalesced full render');
    assert.strictEqual(textNode().textContent, 'xian ' + 'zi'.repeat(N), 'full render keeps the streamed text');
    for (let i = 0; i < 50; i++) wb.handleStreamEvent({ seq: 5 + N + i, turn_id: 't1', type: 'plan.updated', payload: { steps: [{ id: 's', title: 't', status: 'done' }] } });
    assert.strictEqual(transcript.resets, resetsAfterFull + 1);
    sandbox.__flushRaf();
    assert.strictEqual(transcript.resets, resetsAfterFull + 2, '50 events in one frame → one rebuild');
    // 换了 turn 的 delta 不能追加到旧气泡：走全量
    wb.handleStreamEvent({ seq: 55 + N, turn_id: 't2', type: 'assistant.delta', payload: { channel: 'text', text: 'other' } });
    assert.strictEqual(transcript.resets, resetsAfterFull + 2);
    sandbox.__flushRaf();
    assert.strictEqual(transcript.resets, resetsAfterFull + 3);
  } else if (scenario === 'permission') {
    globalThis.__fetch = async () => emptyStream();
    wb.state.current = session.id; wb.state.session = session;
    wb.state.events.push(
      { seq: 1, turn_id: 't1', type: 'user.message', payload: { text: 'zuo huanchongqu' } },
      { seq: 2, turn_id: 't1', type: 'permission.requested', payload: { id: 'perm-1', tool: 'webgis_buffer', args: { layer: 'x', distance_m: 300 }, risk: 'medium', reason: 'r' } },
    );
    wb.render();
    const card = transcript.querySelector('.permission-inline');
    assert(card, 'permission card rendered');
    const actions = card.querySelector('.permission-actions');
    const approve = actions.childNodes[0];
    const deny = actions.childNodes[1];
    assert.strictEqual(approve.disabled, false);
    const calls = [];
    globalThis.__fetch = async (url, init) => { calls.push({ url: String(url), method: init && init.method }); throw new TypeError('Failed to fetch'); };
    approve.listeners.click[0]();
    await tick(10);
    assert.strictEqual(calls.length, 1, 'approve POST attempted');
    assert(calls[0].url.includes('/api/permissions/perm-1'));
    assert.strictEqual(approve.disabled, false, 'F390: buttons re-enabled after the decision request failed');
    assert.strictEqual(deny.disabled, false);
    assert($$('toast').textContent.includes('Failed to fetch'), 'failure surfaced via toast');
    // 成功：按钮保持禁用，等 permission.decided 事件重绘
    globalThis.__fetch = async () => okJson({ permission: { status: 'approved' } });
    approve.listeners.click[0]();
    await tick(10);
    assert.strictEqual(approve.disabled, true, 'success keeps buttons disabled until re-render');
  } else if (scenario === 'draft') {
    wb.state.current = session.id; wb.state.session = session;
    const input = $$('message-input');
    assert(/<textarea id="message-input"[^>]*maxlength="20000"/.test(html), 'F391: textarea carries maxlength=20000');
    const calls = [];
    globalThis.__fetch = async (url, init) => {
      calls.push({ url: String(url), method: init && init.method });
      return { ok: false, status: 422, json: async () => ({ detail: [{ loc: ['body', 'text'], msg: 'String should have at most 20000 characters' }] }) };
    };
    input.value = 'x'.repeat(20001);
    await wb.sendMessage();
    assert.strictEqual(calls.length, 0, 'oversized draft is not sent');
    assert.strictEqual(input.value.length, 20001, 'oversized draft stays in the composer');
    assert($$('toast').textContent.includes('20000'), 'oversize toast names the limit');
    // 服务端拒绝（422 / 409 / 404 都一样）：草稿恢复
    const draft = 'zhe shi yi tiao cao gao';
    input.value = draft;
    await wb.sendMessage();
    const post = calls.find((c) => c.method === 'POST');
    assert(post, 'message POST attempted');
    assert.strictEqual(input.value, draft, 'F391: draft restored after the server rejected the message');
    assert($$('toast').textContent.includes('20000'), '422 detail surfaced via toast');
    // 服务端接收了：不恢复（输入框保持为空）
    globalThis.__fetch = async (url, init) => {
      if (init && init.method === 'POST') {
        const text = JSON.parse(init.body).text;
        const enc = new TextEncoder();
        const evs = [
          { seq: 1, turn_id: 't1', type: 'turn.started', payload: { turn_id: 't1' } },
          { seq: 2, turn_id: 't1', type: 'user.message', payload: { text } },
          { seq: 3, turn_id: 't1', type: 'turn.completed', payload: { turn_id: 't1' } },
        ];
        const chunks = evs.map((e) => 'data: ' + JSON.stringify(e) + '\n\n');
        let i = 0;
        return { ok: true, status: 200, json: async () => ({}), body: { getReader() { return { read: async () => (i < chunks.length ? { done: false, value: enc.encode(chunks[i++]) } : { done: true }) }; } } };
      }
      if (String(url).includes('/api/sessions/sess-1')) return okJson({ session, events: [{ seq: 1, turn_id: 't1', type: 'user.message', payload: { text: 'ok' } }] });
      return okJson({ sessions: [] });
    };
    input.value = 'ok';
    await wb.sendMessage();
    assert.strictEqual(input.value, '', 'accepted message: composer stays empty');
    assert.strictEqual(wb.state.streaming, false);
    // 草稿恢复不覆盖用户在等待期间重新输入的内容
    globalThis.__fetch = async () => ({ ok: false, status: 409, json: async () => ({ detail: 'session already has an active turn' }) });
    input.value = 'first';
    const pending = wb.sendMessage();
    input.value = 'typed meanwhile';
    await pending;
    assert.strictEqual(input.value, 'typed meanwhile', 'restore never clobbers a freshly typed draft');
  } else {
    throw new Error('unknown scenario ' + scenario);
  }
  out.ok = true;
  console.log('RESULT:' + JSON.stringify(out));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


def _run_workbench(scenario: str) -> dict:
    return _run_node(_WB_PRELUDE, WORKBENCH, scenario)


@requires_node
def test_f388_workbench_ignores_enter_while_ime_is_composing():
    result = _run_workbench("ime")
    assert result["ok"] is True


@requires_node
def test_f389_stream_deltas_append_incrementally_and_full_renders_are_coalesced():
    result = _run_workbench("stream")
    assert result["ok"] is True


@requires_node
def test_f390_permission_buttons_reenabled_when_decision_request_fails():
    result = _run_workbench("permission")
    assert result["ok"] is True


@requires_node
def test_f391_oversized_draft_is_not_sent_and_rejected_draft_is_restored():
    result = _run_workbench("draft")
    assert result["ok"] is True


# ── F413：公共 API 落盘缓存配额（独立模块） ───────────────────────────────────


def _quota_dir(tmp_path: Path) -> Path:
    d = tmp_path / "api_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cache_name(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest() + ".json"


def _put_cache(d: Path, key: str, pad: int, *, ttl: float = 3600.0, age: float = 0.0, expires_at: float | None = None) -> Path:
    now = time.time() - age
    payload = {
        "url": f"https://api.example/{key}",
        "fetched_at": now,
        "expires_at": now + ttl if expires_at is None else expires_at,
        "ttl_s": ttl,
        "data": {"pad": "z" * pad},
    }
    p = d / _cache_name(key)
    p.write_text(json.dumps(payload), encoding="utf-8")
    os.utime(p, (now, now))
    return p


def test_f413_expired_files_are_swept_and_only_cache_named_files_are_touched(tmp_path):
    from app.lib.public_api_cache_quota import DiskCacheQuota

    d = _quota_dir(tmp_path)
    expired = _put_cache(d, "expired", 100, ttl=10, age=100)
    fresh = _put_cache(d, "fresh", 100)
    unreadable = d / _cache_name("unreadable")
    unreadable.write_text("not json at all", encoding="utf-8")
    notes = d / "notes.txt"
    notes.write_text("operator notes", encoding="utf-8")
    (d / "sub").mkdir()
    quota = DiskCacheQuota(d, max_bytes=10**9, max_files=10**6, sweep_interval_s=0)
    assert quota.sweep_expired() == 1
    assert not expired.exists()
    assert fresh.exists(), "fresh entry must survive the sweep"
    assert unreadable.exists(), "unknown-age envelope falls back to mtime age (24h), not deleted on sight"
    assert notes.exists() and (d / "sub").exists(), "non-cache files must never be touched"
    # 超过兜底寿命的「读不出 expires_at」文件与零字节文件才清
    old = time.time() - 2 * 86400
    os.utime(unreadable, (old, old))
    empty = d / _cache_name("empty")
    empty.write_bytes(b"")
    assert quota.sweep_expired() == 2
    assert not unreadable.exists() and not empty.exists()
    assert fresh.exists() and notes.exists()


def test_f413_reserve_evicts_lru_before_materializing_and_skips_oversize(tmp_path):
    from app.lib.public_api_cache_quota import DiskCacheQuota

    d = _quota_dir(tmp_path)
    a = _put_cache(d, "a", 290, age=300)
    b = _put_cache(d, "b", 290, age=200)
    c = _put_cache(d, "c", 290, age=100)
    quota = DiskCacheQuota(d, max_bytes=1024, max_files=10, sweep_interval_s=3600)
    before = {p.name: p.stat().st_size for p in d.iterdir()}
    assert sum(before.values()) > 1024 - 300

    ok = quota.reserve(incoming_bytes=300)
    assert ok is True
    decision = quota.last_decision
    assert decision.allowed and decision.evicted >= 1
    assert not a.exists(), "oldest (LRU) entry evicted first"
    assert c.exists(), "newest entry survives"
    after = {p.name: p.stat().st_size for p in d.iterdir()}
    assert sum(after.values()) + 300 <= 1024
    # keep_name（即将覆盖写入的文件）不计入现有占用、绝不被驱逐
    keep = c.name
    ok2 = quota.reserve(incoming_bytes=1024, keep_name=keep)
    assert ok2 is True and c.exists() and not b.exists()

    # 单条超过 max_bytes：物化之前就判 False，且不驱逐任何别人
    d2 = _quota_dir(tmp_path / "second")
    x = _put_cache(d2, "x", 100)
    quota2 = DiskCacheQuota(d2, max_bytes=512, max_files=10)
    assert quota2.reserve(incoming_bytes=513) is False
    assert quota2.last_decision.allowed is False and quota2.last_decision.evicted == 0
    assert x.exists()
    # 预算被配置成 0 / 负数 → 一律不落盘（不是"无上限"）
    assert DiskCacheQuota(d2, max_bytes=0).reserve(incoming_bytes=1) is False
    assert DiskCacheQuota(d2, max_files=0).reserve(incoming_bytes=1) is False
    with pytest.raises(ValueError):
        quota2.reserve(incoming_bytes=-1)


def test_f413_max_files_cap_and_env_overrides(tmp_path, monkeypatch):
    from app.lib.public_api_cache_quota import (
        DEFAULT_MAX_BYTES,
        DEFAULT_MAX_FILES,
        DiskCacheQuota,
        _env_int,
    )

    d = _quota_dir(tmp_path)
    for i in range(6):
        _put_cache(d, f"k{i}", 10, age=60 - i)
    quota = DiskCacheQuota(d, max_bytes=10**9, max_files=3)
    assert quota.reserve(incoming_bytes=10) is True
    remaining = sorted(p.name[:6] for p in d.iterdir())
    assert len(remaining) == 2, remaining  # 6 → 2，加上即将写入的一条正好 3
    assert quota.usage()[0] == 2

    monkeypatch.setenv("PUBLIC_API_CACHE_MAX_BYTES", "4096")
    monkeypatch.setenv("PUBLIC_API_CACHE_MAX_FILES", "7")
    q = DiskCacheQuota.for_env(d)
    assert (q.max_bytes, q.max_files) == (4096, 7)
    # 非法 / 非正值回落默认，不能把上限关掉
    monkeypatch.setenv("PUBLIC_API_CACHE_MAX_BYTES", "not-a-number")
    monkeypatch.setenv("PUBLIC_API_CACHE_MAX_FILES", "0")
    q2 = DiskCacheQuota.for_env(d)
    assert (q2.max_bytes, q2.max_files) == (DEFAULT_MAX_BYTES, DEFAULT_MAX_FILES)
    monkeypatch.delenv("PUBLIC_API_CACHE_MAX_BYTES")
    monkeypatch.delenv("PUBLIC_API_CACHE_MAX_FILES")
    assert _env_int("PUBLIC_API_CACHE_MAX_BYTES", DEFAULT_MAX_BYTES) == DEFAULT_MAX_BYTES
    assert q2.directory == d


def test_f413_sweep_is_throttled_and_over_budget_forces_it(tmp_path, monkeypatch):
    from app.lib.public_api_cache_quota import DiskCacheQuota

    d = _quota_dir(tmp_path)
    live = _put_cache(d, "live", 100, ttl=10_000)
    dying = _put_cache(d, "dying", 100, ttl=10_000)
    clock = {"now": 1_000_000.0}
    quota = DiskCacheQuota(d, max_bytes=10**9, max_files=10**6, sweep_interval_s=30, clock=lambda: clock["now"])
    reads = {"n": 0}
    real = DiskCacheQuota._read_expires_at

    def counting(path):
        reads["n"] += 1
        return real(path)

    monkeypatch.setattr(DiskCacheQuota, "_read_expires_at", staticmethod(counting))
    assert quota.reserve(incoming_bytes=10) is True  # 首次：清扫
    first = reads["n"]
    assert first >= 2
    assert quota.reserve(incoming_bytes=10) is True  # 30s 内、未超预算：不再读文件头
    assert reads["n"] == first
    clock["now"] += 31
    assert quota.reserve(incoming_bytes=10) is True
    assert reads["n"] == first + 2
    # 目录超预算 → 立即清扫，过期文件先于 LRU 被清掉（这里清掉过期的一条后就放得下，不驱逐）
    payload = json.loads(dying.read_text())
    payload["expires_at"] = clock["now"] - 1
    dying.write_text(json.dumps(payload))
    live_size = live.stat().st_size
    tight = DiskCacheQuota(
        d, max_bytes=live_size + 10 + 40, max_files=10**6, sweep_interval_s=3600, clock=lambda: clock["now"]
    )
    assert tight.reserve(incoming_bytes=10) is True
    assert not dying.exists()
    assert tight.last_decision.swept_expired == 1 and tight.last_decision.evicted == 0
    assert live.exists()


def test_f413_concurrent_reserves_never_exceed_file_cap_and_missing_dir_is_empty(tmp_path):
    from app.lib.public_api_cache_quota import DiskCacheQuota

    missing = DiskCacheQuota(tmp_path / "does-not-exist", max_bytes=1000, max_files=5)
    assert missing.usage() == (0, 0)
    assert missing.sweep_expired() == 0
    assert missing.reserve(incoming_bytes=10) is True

    d = _quota_dir(tmp_path)
    quota = DiskCacheQuota(d, max_bytes=10**9, max_files=4, sweep_interval_s=3600)
    errors: list[BaseException] = []
    barrier = threading.Barrier(8)

    def worker(i: int) -> None:
        try:
            barrier.wait(timeout=10)
            for j in range(20):
                incoming = _cache_name(f"w{i}-{j}")
                if quota.reserve(incoming_bytes=10, keep_name=incoming):
                    (d / incoming).write_text(json.dumps({"expires_at": time.time() + 3600, "data": {}}), encoding="utf-8")
        except BaseException as exc:  # noqa: BLE001 - 收集到主线程断言
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors, errors
    # 下一次写入之前，配额把目录压回 max_files 以内（线程间写入与判定交错造成的瞬时超出被回收）
    assert quota.reserve(incoming_bytes=10) is True
    assert len(list(d.iterdir())) <= 3, len(list(d.iterdir()))


def _f413_age(path: Path, age_s: float) -> None:
    """把单个文件的 mtime 往前拨 ``age_s`` 秒（让各条目年龄可区分，LRU 驱逐顺序确定）。"""
    stamp = time.time() - age_s
    os.utime(path, (stamp, stamp))


def test_f413_disk_cache_writes_are_capped_by_byte_and_file_budgets(tmp_path, monkeypatch):
    """F413 接线：``_write_disk`` 落盘前经 ``DiskCacheQuota`` 预留——累计字节 / 文件数超预算时
    先清扫过期、再按 mtime-LRU 驱逐最旧条目；最新写入的条目保留。"""
    from app.lib import public_api_cache as pac

    monkeypatch.setenv("PUBLIC_API_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_API_CACHE_MAX_BYTES", "1000")
    monkeypatch.setenv("PUBLIC_API_CACHE_MAX_FILES", "3")
    pac.clear_memory_cache()
    blob = {"pad": "x" * 300}
    for i in range(6):
        pac._write_disk(f"k{i}", f"https://example.test/{i}", blob, 3600.0)
        _f413_age(tmp_path / pac._disk_file_name(f"k{i}"), 1000.0 - i * 10.0)
    files = list(tmp_path.iterdir())
    assert 0 < len(files) <= 3, [p.name for p in files]
    assert sum(p.stat().st_size for p in files) <= 1000
    names = {p.name for p in files}
    assert pac._disk_file_name("k5") in names
    assert pac._disk_file_name("k0") not in names


def test_f413_oversized_entry_is_skipped_without_raising(tmp_path, monkeypatch):
    """单条就超过字节预算：不落盘、不抛错（回源结果照常交付）。"""
    from app.lib import public_api_cache as pac

    monkeypatch.setenv("PUBLIC_API_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_API_CACHE_MAX_BYTES", "200")
    pac.clear_memory_cache()
    pac._write_disk("big", "https://example.test/big", {"pad": "x" * 5000}, 3600.0)
    assert list(tmp_path.iterdir()) == []
    # 预算放宽后同一实例缓存不致把旧预算钉死（环境变量变化 → 新实例）
    monkeypatch.setenv("PUBLIC_API_CACHE_MAX_BYTES", "10000")
    pac._write_disk("small", "https://example.test/small", {"pad": "x" * 10}, 3600.0)
    assert [p.name for p in tmp_path.iterdir()] == [pac._disk_file_name("small")]


# ── F416：CI 真实 LLM 密钥步骤 ───────────────────────────────────────────────


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_f416_real_llm_secret_only_reaches_a_protected_default_branch_dispatch_job():
    doc = _workflow()
    jobs = doc["jobs"]
    secret_users = [
        job_id for job_id, job in jobs.items()
        if any("secrets.LLM_API_KEY" in str(v) for step in job.get("steps", []) for v in [step.get("env", {}), step.get("run", "")])
    ]
    assert secret_users == ["journey-pi-real-llm"], secret_users
    job = jobs["journey-pi-real-llm"]
    assert job["environment"]["name"] == "pi-real-llm-e2e"
    condition = job["if"]
    assert "github.event_name == 'workflow_dispatch'" in condition
    assert "inputs.pi-real-e2e" in condition
    assert "github.event.repository.default_branch" in condition and "github.ref ==" in condition
    assert job["permissions"] == {"contents": "read"}
    assert isinstance(job["timeout-minutes"], int) and job["timeout-minutes"] > 0
    # 只有手动 dispatch + 勾选 + 默认分支才拿得到密钥；nightly / PR / 特性分支都不会
    step = next(s for s in job["steps"] if "secrets.LLM_API_KEY" in str(s.get("env", {})))
    assert step["env"]["PI_REAL_E2E"] == "1"
    assert "test_pi_real_llm_e2e.py" in step["run"]
    # 旧的 journey-real 内嵌 step 已移除
    real = jobs["journey-real"]
    assert not any("secrets.LLM_API_KEY" in str(s.get("env", {})) for s in real["steps"])
    assert not any("pi-real-e2e" in str(s.get("if", "")) for s in real["steps"])


def test_f416_real_llm_job_does_not_inherit_stub_llm_base_url():
    """旧 step 继承了 journey-real 的 LLM_BASE_URL=stub，真实 LLM 用例实际从不运行；
    新 job 不设 LLM_BASE_URL（走应用默认或 environment variable 覆盖）。"""
    job = _workflow()["jobs"]["journey-pi-real-llm"]
    assert "LLM_BASE_URL" not in job["env"]
    assert "LLM_API_KEY" not in job["env"]
    assert job["env"]["PI_AUTOSTART"] == "true"
    assert job["env"]["USE_REDIS"] == "true"
    assert "redis" in job["services"]
