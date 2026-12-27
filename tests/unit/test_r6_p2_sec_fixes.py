"""R6 P2 安全批次（#2534 F361/F364/F321/F365 + F307 + F309）回归测试。"""
from __future__ import annotations

import importlib.util
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _clear_ambient_proxy(monkeypatch):
    """隔离本机环境 HTTPS_PROXY（避免本地出网代理泄漏进非代理语义测试）。"""
    from app.core.config import settings

    monkeypatch.setattr(settings, "HTTPS_PROXY", None, raising=False)
    monkeypatch.setattr(settings, "HTTP_PROXY", None, raising=False)


# ── F364 (#2534) worldbank_choropleth 代理侧 DNS SSRF 与重定向门 ─────────────


async def test_f364_proxy_configured_restricts_boundary_to_allowlist_and_passes_redirect_gate(
    monkeypatch,
):
    import app.tools.worldbank_tools as wb
    from app.core.config import settings
    from app.services.data_fabric.security import DataFabricSecurity

    monkeypatch.setattr(settings, "HTTPS_PROXY", "http://proxy.corp.example:3128", raising=False)
    monkeypatch.setattr(settings, "HTTP_PROXY", None, raising=False)
    monkeypatch.setattr(
        DataFabricSecurity,
        "validate_url",
        staticmethod(lambda url, allow_private=False: url),
    )
    calls = []

    async def fake_cached_get(provider, url, **kwargs):
        calls.append((provider, url, kwargs))
        return {"type": "FeatureCollection", "features": []}

    monkeypatch.setattr(wb, "cached_get_json", fake_cached_get)

    # 1) 配置了出站代理：非白名单自定义域名直接拒绝，不发请求
    blocked = await wb.load_remote_boundaries(boundaries="https://evil.example.com/ne.geojson")
    assert blocked["success"] is False and blocked["code"] == "api_unavailable"
    assert "代理" in blocked["message"]
    assert calls == []

    # 2) 缺省 Natural Earth 在白名单内放行，且 cached_get_json 收到 redirect_gate（禁止自动跟跳）
    ok = await wb.load_remote_boundaries(boundaries=None)
    assert ok["success"] is True
    assert len(calls) == 1
    gate = calls[0][2].get("redirect_gate")
    assert callable(gate), "redirect_gate must be passed to cached_get_json"
    assert gate("https://other.example.net/x.geojson") is not None
    assert gate(wb.DEFAULT_BOUNDARIES_URL) is None

    # 3) 显式环境白名单扩展生效
    monkeypatch.setenv("WORLDBANK_BOUNDARIES_PROXY_ALLOWLIST", "geo.example.org")
    ok2 = await wb.load_remote_boundaries(boundaries="https://geo.example.org/ne.geojson")
    assert ok2["success"] is True and len(calls) == 2


async def test_f364_redirect_gate_rejects_ssrf_hop_and_sanitizes_userinfo(monkeypatch):
    import app.tools.worldbank_tools as wb
    from app.services.data_fabric.security import DataFabricSecurity, DataFabricSecurityError

    def fake_validate(url, allow_private=False):
        if "127.0.0.1" in url or "internal" in url:
            raise DataFabricSecurityError(f"SSRF blocked http://user:pass@internal/x ({url})")
        return url

    monkeypatch.setattr(DataFabricSecurity, "validate_url", staticmethod(fake_validate))
    err = wb._boundary_redirect_gate("http://user:pass@internal/x")
    assert err is not None and "user:pass" not in err
    assert wb._boundary_redirect_gate("https://example.com/a.geojson") is None


# ── F365 (#2534) CI 自动分诊取消前复核在途作业 ──────────────────────────────


def _load_triage():
    name = "ci_queue_triage_f365_test"
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / "ci_queue_triage.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_f365_pre_cancel_check_skips_cancel_and_force_cancel():
    mod = _load_triage()
    cancelled, forced = [], []

    out = mod.cancel_with_landing_check(
        "o/r", 101,
        cancel=lambda r, i: cancelled.append(i),
        force_cancel=lambda r, i: forced.append(i),
        run_status=lambda r, i: "in_progress",
        sleep=lambda s: None,
        verify_delays=(0.0,),
        pre_cancel_check=lambda r, i: False,
    )
    assert out == "skipped-protected" and cancelled == [] and forced == []

    checks = iter([True, False])
    out2 = mod.cancel_with_landing_check(
        "o/r", 102,
        cancel=lambda r, i: cancelled.append(i),
        force_cancel=lambda r, i: forced.append(i),
        run_status=lambda r, i: "in_progress",
        sleep=lambda s: None,
        verify_delays=(0.0,),
        pre_cancel_check=lambda r, i: next(checks),
    )
    assert out2 == "skipped-protected"
    assert cancelled == [102] and forced == []


def test_f365_main_apply_rechecks_r2_r3_before_cancel(monkeypatch, capsys):
    mod = _load_triage()
    tip = "a" * 40
    old = "b" * 40
    runs = [
        mod.Run(run_id=201, workflow="CI", head_branch="master", head_sha=old,
                event="push", status="queued", created_at="2026-12-27T00:00:00Z",
                display_title="r201", url="https://example.invalid/201"),
        mod.Run(run_id=202, workflow="CI", head_branch="master", head_sha=tip,
                event="push", status="queued", created_at="2026-12-27T00:00:01Z",
                display_title="r202", url="https://example.invalid/202"),
    ]
    cancelled = []
    probes = {"n": 0}

    def fake_has_in_progress(repo, run_id):
        probes["n"] += 1
        return probes["n"] >= 2

    monkeypatch.setattr(mod, "gh_repo_slug", lambda repo: "o/r")
    monkeypatch.setattr(mod, "gh_list_active_runs", lambda repo: runs)
    monkeypatch.setattr(mod, "gh_default_branch_tip", lambda repo, b: tip)
    monkeypatch.setattr(mod, "gh_latest_pr", lambda repo, r: None)
    monkeypatch.setattr(mod, "gh_run_has_in_progress_jobs", fake_has_in_progress)
    monkeypatch.setattr(mod, "gh_cancel_run", lambda repo, rid: cancelled.append(rid))
    monkeypatch.setattr(mod, "gh_run_status", lambda repo, rid: "completed")
    monkeypatch.setattr(mod, "CANCEL_VERIFY_DELAYS_SECONDS", (0.0,))

    assert mod.main(["--apply", "--rules", "R2"]) == 0
    assert cancelled == [], f"run entered in_progress after snapshot but was cancelled: {cancelled}"
    assert "已跳过 run 201" in capsys.readouterr().err


# ── F321 (#2534) .env.Priv 远端落盘零 0644 窗口 ──────────────────────────────


def test_f321_production_workflow_uses_ssh_stdin_umask077_no_scp(tmp_path):
    yml = (REPO / ".github" / "workflows" / "production.yml").read_text(encoding="utf-8")
    assert "scp .env.Priv" not in yml
    assert ".env.Priv.incoming" not in yml

    lines = [ln.strip() for ln in yml.splitlines() if "< .env.Priv" in ln and "umask 077" in ln]
    assert len(lines) == 2, f"expected deploy + rollback SSH stdin transfer lines, got {lines}"

    bash = shutil.which("bash") or shutil.which("sh")
    if not bash:
        pytest.skip("bash/sh unavailable")
    for target_home in (tmp_path / "deploy", tmp_path / "rollback"):
        target_home.mkdir()
        raw_line = lines[0]
        start = raw_line.index("'") + 1
        end = raw_line.rindex("'")
        script = raw_line[start:end]
        secret = b"DB_PWD=super-secret\nJWT_SECRET_KEY=abc123\n"
        env = dict(os.environ, HOME=str(target_home))
        proc = subprocess.run(
            [bash, "-c", f"umask 022; {script}"],
            input=secret, env=env, capture_output=True, timeout=30,
        )
        assert proc.returncode == 0, proc.stderr.decode(errors="replace")
        out_file = target_home / ".env.Priv"
        assert out_file.read_bytes() == secret
        leftovers = [p.name for p in target_home.iterdir() if p.name != ".env.Priv"]
        assert leftovers == [], f"temp files not atomically moved: {leftovers}"
        if sys.platform != "win32":
            mode = stat.S_IMODE(out_file.stat().st_mode)
            assert mode == 0o600, f"expected 0600 got {oct(mode)}"


# ── F307 + F309：Node 动态执行 real-stack.resolveLlmConfig 与 main.cjs ────────


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_f307_resolve_llm_config_never_sends_foreign_provider_key_to_bigmodel(tmp_path):
    js = r"""
const fs = require('fs');
const os = require('os');
const path = require('path');
const assert = require('assert');
const fakeHome = process.argv[1];
const cfgHome = process.argv[2];

os.homedir = () => fakeHome;
process.env.HOME = fakeHome;
fs.mkdirSync(path.join(fakeHome, '.pi', 'agent'), { recursive: true });

const { resolveLlmConfig } = require(process.argv[3]);

fs.writeFileSync(path.join(fakeHome, '.pi', 'agent', 'auth.json'), JSON.stringify({
  openai: { type: 'api_key', key: 'sk-openai-SECRET' },
  deepseek: { type: 'api_key', key: 'sk-deepseek-SECRET' },
}));
let cfg = resolveLlmConfig(cfgHome);
assert.strictEqual(cfg, null, 'must NOT return foreign-only keys, got: ' + JSON.stringify(cfg));

fs.writeFileSync(path.join(fakeHome, '.pi', 'agent', 'auth.json'), JSON.stringify({
  'zai-coding-cn': { type: 'api_key', key: 'zai-real-key' },
}));
cfg = resolveLlmConfig(cfgHome);
assert(cfg && cfg.apiKey === 'zai-real-key' && cfg.baseUrl.includes('bigmodel.cn'));

process.env.WEBGIS_LLM_BASE_URL = 'https://api.other-vendor.example/v1';
cfg = resolveLlmConfig(cfgHome);
assert.strictEqual(cfg, null, 'must NOT pair zai key with non-BigModel baseUrl');
delete process.env.WEBGIS_LLM_BASE_URL;

process.env.LLM_API_KEY = 'env-key-123';
process.env.WEBGIS_LLM_BASE_URL = 'https://custom.example.com/v4';
cfg = resolveLlmConfig(cfgHome);
assert(cfg && cfg.baseUrl === 'https://custom.example.com/v4' && cfg.apiKey === 'env-key-123');
console.log('F307_NODE_OK');
"""
    script = REPO / "prototype" / "agent_harness" / "desktop" / "real-stack.cjs"
    proc = subprocess.run(
        ["node", "-e", js, str(tmp_path / "home"), str(tmp_path / "udata"), str(script)],
        capture_output=True, text=True, timeout=30,
        env={k: v for k, v in os.environ.items()
             if k not in ("LLM_API_KEY", "LLM_BASE_URL", "WEBGIS_LLM_API_KEY",
                          "WEBGIS_LLM_BASE_URL", "WEBGIS_LLM_MODEL", "WEBGIS_LLM_CONFIG")},
    )
    assert proc.returncode == 0, proc.stderr
    assert "F307_NODE_OK" in proc.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_f309_main_cjs_navigation_window_open_and_ipc_sender_guards():
    js = r"""
const fs = require('fs');
const vm = require('vm');
const path = require('path');
const os = require('os');
const assert = require('assert');
const { pathToFileURL } = require('url');

const mainPath = process.argv[1];
const mainDir = path.dirname(mainPath);
const tmpUdata = fs.mkdtempSync(path.join(os.tmpdir(), 'f309-udata-'));
const handlers = {};
let windowOpenHandler = null;
let willNavigate = null;
let mainWin = null;

const fakeApp = {
  setName() {}, setPath() {}, getPath() { return tmpUdata; },
  requestSingleInstanceLock() { return false; }, quit() {}, on() {},
};
const fakeIpcMain = {
  handle(name, fn) { handlers[name] = fn; },
  on(name, fn) { handlers[name] = fn; },
};
class FakeBrowserWindow {
  constructor(opts) {
    this.opts = opts;
    this.mainFrame = { url: '' };
    this.webContents = {
      on(ev, fn) { if (ev === 'will-navigate') willNavigate = fn; },
      setWindowOpenHandler(fn) { windowOpenHandler = fn; },
      send() {}, mainFrame: this.mainFrame,
    };
    mainWin = this;
  }
  loadFile(p) { this.mainFrame.url = pathToFileURL(p).href; return Promise.resolve(); }
  loadURL(u) { this.mainFrame.url = u; return Promise.resolve(); }
  once() {} on() {} isDestroyed() { return false; } show() {} maximize() {}
}
const electronMock = {
  app: fakeApp, BrowserWindow: FakeBrowserWindow,
  Menu: { setApplicationMenu() {}, buildFromTemplate() { return {}; } },
  dialog: {}, ipcMain: fakeIpcMain,
  screen: { getPrimaryDisplay() { return { workAreaSize: { width: 1920, height: 1080 } }; } },
  shell: { openExternal() { return Promise.resolve(); }, openPath() {} },
};
const origRequire = require;
const sandbox = {
  require(mod) {
    if (mod === 'electron') return electronMock;
    if (mod === './real-stack.cjs') return { startRealStack() { return {}; } };
    return origRequire(mod);
  },
  process: Object.assign(Object.create(process), {
    env: Object.assign({}, process.env, { WEBGIS_DESKTOP_USER_DATA: tmpUdata }),
  }),
  __dirname: mainDir, __filename: mainPath,
  console, setTimeout, clearTimeout, URL, Promise, globalThis: null,
};
sandbox.globalThis = sandbox;
const src = fs.readFileSync(mainPath, 'utf8') +
  '\n;globalThis.__test = { createWindow, registerIpc, setBackend: (u) => {' +
  ' backendUrl = u; backendPort = Number(new URL(u).port); localDesktopToken = "tok-123"; } };';
vm.runInNewContext(src, sandbox, { filename: mainPath });
const t = sandbox.__test;
t.setBackend('http://127.0.0.1:18345');
t.registerIpc();
t.createWindow().then(() => {
  assert(willNavigate && windowOpenHandler);

  const ev = (url) => ({ prevented: false, preventDefault() { this.prevented = true; }, url });
  const e1 = ev('http://127.0.0.1:18345@evil.example/');
  willNavigate(e1, e1.url);
  assert.strictEqual(e1.prevented, true, 'userinfo will-navigate must be blocked');

  const e2 = ev('https://evil.example/page');
  willNavigate(e2, e2.url);
  assert.strictEqual(e2.prevented, true);

  const e3 = ev('http://127.0.0.1:18345/workbench');
  willNavigate(e3, e3.url);
  assert.strictEqual(e3.prevented, false, 'same-origin navigation must be allowed');

  assert.strictEqual(windowOpenHandler({ url: 'http://127.0.0.1:18345@evil.example/' }).action, 'deny');
  assert.strictEqual(windowOpenHandler({ url: 'http://127.0.0.1:9999/' }).action, 'deny');
  assert.strictEqual(windowOpenHandler({ url: 'http://127.0.0.1:18345/ok' }).action, 'allow');

  const badFrame = { url: 'https://evil.example/' };
  const badEvent = { senderFrame: badFrame, sender: { mainFrame: badFrame }, returnValue: undefined };
  handlers['desktop:get-local-token'](badEvent);
  assert.strictEqual(badEvent.returnValue, '');
  return assert.rejects(() => handlers['desktop:restart-backend'](badEvent), /untrusted IPC sender/)
    .then(() => {
      const goodEvent = {
        senderFrame: mainWin.webContents.mainFrame,
        sender: mainWin.webContents,
        returnValue: undefined,
      };
      handlers['desktop:get-local-token'](goodEvent);
      assert.strictEqual(goodEvent.returnValue, 'tok-123', 'loading.html main frame gets local token');

      const iframeEvent = {
        senderFrame: { url: mainWin.mainFrame.url },
        sender: mainWin.webContents, // mainFrame !== senderFrame → iframe
        returnValue: undefined,
      };
      handlers['desktop:get-local-token'](iframeEvent);
      assert.strictEqual(iframeEvent.returnValue, '', 'iframe sender must not get token');
      console.log('F309_NODE_OK');
    });
}).catch((err) => { console.error(err); process.exit(1); });
"""
    main_cjs = REPO / "prototype" / "agent_harness" / "desktop" / "main.cjs"
    proc = subprocess.run(
        ["node", "-e", js, str(main_cjs)],
        capture_output=True, text=True, timeout=45,
    )
    assert proc.returncode == 0, proc.stderr
    assert "F309_NODE_OK" in proc.stdout
