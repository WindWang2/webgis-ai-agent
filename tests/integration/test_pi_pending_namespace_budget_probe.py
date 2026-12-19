"""WP4 受控实验：v1.10.0 ``registerPendingNamespace`` 延迟注册第二层工具
（ADR-0353）。

问题（goal 任务书 WP4）：把第二层工具的 vendor 注册从 load() 挪到
pending namespace（ready 在 session_start 后才 resolve），宿主首轮投影的
预算占用/余量是否变化？

测量口径（诚实边界，先说清楚）：
- 宿主预算字段（``pi_doctor`` tier2_budget / surface_budget、
  ``scripts/pi_tool_description_budget.py``）从**宿主 ToolCatalog 投影**
  计算，与 vendor 注册时机解耦 —— 生产面 683 工具升级前后预算数字逐字节
  一致（见 planning/.../DECISIONS.md WP4 节），fixture 的 3 个探针工具
  （exposure=deferred）不在生产 dump 面、也不进模型首轮声明面。
- 本实验活体测量 **vendor 侧**事实：pending 声明 → session_start（C18：
  rpc 模式由 ``new_session`` 触发）→ ready resolve → 注册完成的时序契约、
  ``<ns>__<tool>`` 命名契约（注册成功自证）、两模式下既有模型声明面
  逐名一致、spawn→settled 时延。

判据（任务书）：「余量增加且不破坏严格清单与工具名完整性测试」→ 保留
可选开关；否则只保留评估结论。实验结论见 DECISIONS.md（WP4 节）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

pytest.importorskip("app.services.chat.pi_compat", reason="app package importable")

requires_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="pending-namespace probe needs node"
)


def _vendor_entry() -> Path | None:
    from app.services.chat.pi_compat import pi_vendor_identity

    ident = pi_vendor_identity()
    return Path(ident.entry_path) if ident.entry_built else None


pytestmark = [
    pytest.mark.heavy,
    requires_node,
    pytest.mark.skipif(_vendor_entry() is None, reason=(
        "vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` "
        "(pending-namespace probe skipped explicitly, never silent-green)")),
]

# 打点扩展：budgetlab 命名空间 3 个探针工具；观察行落 OBS_FILE（JSONL）。
# reg_count 是 fixture 本地注册计数（ getAllTools 在 load/handler 早期未
# 初始化，不可用 —— 用本地事实，不用会抛错的 API）。eager 模式 load() 即
# 注册；pending 模式声明 pending namespace，ready 在 session_start + 50ms
# 后 resolve（模拟「第二层工具在路上的窗口」）。
BUDGETLAB_EXT = r"""
import { appendFileSync } from 'node:fs';
const OBS = process.env.BUDGETLAB_OBS;
const MODE = process.env.BUDGETLAB_MODE || 'eager';
const obs = (event, regCount) => {
  appendFileSync(OBS, JSON.stringify({ event, mode: MODE, reg_count: regCount, ts: Date.now() }) + '\n');
};
export default function budgetlab(pi) {
  let regCount = 0;
  const TOOLS = ['a', 'b', 'c'].map((k) => ({
    name: `budgetlab__probe_${k}`,
    label: `probe ${k}`,
    description: `budgetlab deferred-layer probe ${k} (WP4 controlled experiment fixture)`,
    parameters: { type: 'object', properties: {}, additionalProperties: false },
    exposure: 'deferred',
    async execute() {
      return { content: [{ type: 'text', text: 'ok' }], details: {}, isError: false };
    },
  }));
  const registerAll = () => {
    for (const t of TOOLS) pi.registerTool(t);
    regCount = TOOLS.length;
    obs('registered', regCount);
  };
  if (MODE === 'eager') {
    registerAll();
    obs('load_done', regCount);
  } else {
    let resolveReady;
    const ready = new Promise((resolve) => { resolveReady = resolve; });
    pi.registerPendingNamespace(
      { name: 'budgetlab', description: 'WP4 deferred second layer' }, ready);
    obs('pending_declared', regCount);
    pi.on('session_start', () => {
      obs('session_start', regCount);
      setTimeout(() => { registerAll(); resolveReady(); }, 50);
    });
  }
}
"""

# 单进程驱动：stub LLM 记录每次调用收到的工具声明名（模型面权威取证）；
# new_session 触发 session_start（C18）；pending 模式等 obs 出现 registered
# 再发 prompt（确定性时序）。一次 prompt 到 settled。
DRIVER = r"""
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync, readFileSync, appendFileSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import http from 'node:http';

const entry = process.argv[2];
const extPath = process.argv[3];
const mode = process.argv[4];
const resultFile = process.argv[5];
const obsFile = resultFile + '.obs';

const declaredLog = [];
const stub = http.createServer((req, res) => {
  let body = ''; req.on('data', (c) => (body += c));
  req.on('end', () => {
    try {
      const parsed = JSON.parse(body || '{}');
      declaredLog.push((parsed.tools || []).map((t) => t?.function?.name).filter(Boolean));
    } catch {}
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    const sse = (o) => res.write(`data: ${JSON.stringify(o)}\n\n`);
    sse({ id: 's1', object: 'chat.completion.chunk', created: 1, model: 'stub',
      choices: [{ index: 0, delta: { content: 'ack' } }] });
    sse({ id: 's1', object: 'chat.completion.chunk', created: 1, model: 'stub',
      choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] });
    res.write('data: [DONE]\n\n'); res.end();
  });
});
await new Promise((resolve) => stub.listen(0, '127.0.0.1', resolve));

const agentDir = mkdtempSync(join(tmpdir(), 'pi-budgetlab-'));
writeFileSync(join(agentDir, 'models.json'), JSON.stringify({
  providers: { webgis: {
    baseUrl: `http://127.0.0.1:${stub.address().port}/v1`,
    api: 'openai-completions', apiKey: '$K',
    compat: { supportsDeveloperRole: false, supportsReasoningEffort: false },
    models: [{ id: 'stub-model', name: 'stub-model', reasoning: false }],
  } },
}));
writeFileSync(join(agentDir, 'settings.json'), JSON.stringify({
  defaultProvider: 'webgis', defaultModel: 'stub-model' }));

const t0 = Date.now();
const child = spawn('node', [entry, '--mode', 'rpc', '--no-session',
  '--no-builtin-tools', '--extension', extPath], {
  env: { ...process.env, PI_CODING_AGENT_DIR: agentDir,
    PI_SESSION_DIR: join(agentDir, 'sessions'), PI_OFFLINE: '1',
    PI_SKIP_VERSION_CHECK: '1', K: 'k',
    BUDGETLAB_MODE: mode, BUDGETLAB_OBS: obsFile },
  stdio: ['pipe', 'pipe', 'pipe'],
});
let out = '';
child.stdout.setEncoding('utf8'); child.stdout.on('data', (d) => (out += d));
const send = (o) => child.stdin.write(JSON.stringify(o) + '\n');
await new Promise((r) => setTimeout(r, 1200));
// rpc 启动会话不触发扩展 session_start（C18 契约：new_session 触发）。
send({ id: 'ns1', type: 'new_session' });
const nsDeadline = Date.now() + 15000;
while (Date.now() < nsDeadline) {
  await new Promise((r) => setTimeout(r, 100));
  if (out.includes('"id":"ns1"')) break;
}
// pending 模式：等 fixture 观察行出现 registered 再 prompt（确定性时序）。
let registeredSeen = mode === 'eager';
const regDeadline = Date.now() + 15000;
while (!registeredSeen && Date.now() < regDeadline) {
  await new Promise((r) => setTimeout(r, 100));
  try {
    registeredSeen = existsSync(obsFile) && readFileSync(obsFile, 'utf8').includes('"event":"registered"');
  } catch {}
}
send({ id: '1', type: 'prompt', sessionId: 'budgetlab',
  message: 'acknowledge' });
const deadline = Date.now() + 60000;
let settled = false;
while (Date.now() < deadline) {
  await new Promise((r) => setTimeout(r, 100));
  if (out.includes('agent_settled')) { settled = true; break; }
}
const wallMs = Date.now() - t0;
await new Promise((r) => setTimeout(r, 300));
child.kill('SIGKILL'); stub.close();
writeFileSync(resultFile, JSON.stringify(
  { mode, settled, wallMs, registeredSeen, declaredLog }, null, 1) + '\n');
process.stderr.write(`DONE mode=${mode} settled=${settled} wallMs=${wallMs}\n`);
"""


def _run_mode(tmp_path: Path, mode: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    ext = tmp_path / f"budgetlab_{mode}.mjs"
    ext.write_text(BUDGETLAB_EXT, encoding="utf-8")
    driver = tmp_path / f"driver_{mode}.mjs"
    driver.write_text(DRIVER, encoding="utf-8")
    result_file = tmp_path / f"result_{mode}.json"
    res = subprocess.run(
        ["node", str(driver), str(_vendor_entry()), str(ext), mode, str(result_file)],
        capture_output=True, text=True, timeout=120,
        env={**os.environ, "WEBGIS_API_BASE": "http://127.0.0.1:1"},
    )
    assert "DONE" in res.stderr, f"driver failed ({mode}): {res.stderr[:600]}"
    result = json.loads(result_file.read_text(encoding="utf-8"))
    obs = [
        json.loads(line)
        for line in (result_file.parent / (result_file.name + ".obs"))
        .read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return result, obs


def test_pending_namespace_budget_probe(tmp_path: Path) -> None:
    """两模式活体对照：pending 时序契约 + 命名契约 + 既有声明面不变。"""
    eager_result, eager_obs = _run_mode(tmp_path, "eager")
    pending_result, pending_obs = _run_mode(tmp_path, "pending")

    assert eager_result["settled"] and pending_result["settled"], (
        f"both modes must settle: {eager_result} {pending_result}")

    # eager：load() 即注册（fixture 本地计数 3）
    eager_events = [o["event"] for o in eager_obs]
    assert "registered" in eager_events and "load_done" in eager_events
    assert eager_obs[eager_events.index("registered")]["reg_count"] == 3

    # pending：load 阶段只声明（reg_count=0），session_start（new_session
    # 触发，C18）先于 ready resolve；注册完成后 reg_count=3（<ns>__<tool>
    # 命名契约由注册成功自证 —— 名字不合规 registerTool 会拒绝）
    pending_events = [o["event"] for o in pending_obs]
    assert pending_events[0] == "pending_declared"
    assert pending_obs[0]["reg_count"] == 0
    assert "session_start" in pending_events, f"no session_start: {pending_obs}"
    assert "registered" in pending_events, f"pending never registered: {pending_obs}"
    ss_idx = pending_events.index("session_start")
    reg_idx = pending_events.index("registered")
    assert ss_idx < reg_idx, "registration must follow session_start in pending mode"
    assert pending_obs[reg_idx]["reg_count"] == 3
    assert pending_result["registeredSeen"] is True

    # 既有模型声明面不受注册时机扰动：两模式首个 LLM 调用收到的工具名集合
    # 逐名一致（budgetlab 探针是 deferred exposure，两模式都不进声明面 ——
    # 这正是「注册时机与模型首轮投影解耦」的活体证据）
    eager_declared = set(eager_result["declaredLog"][0])
    pending_declared = set(pending_result["declaredLog"][0])
    assert eager_declared == pending_declared, (
        "first-turn declared surface must not drift between eager/pending: "
        f"eager-only={sorted(eager_declared - pending_declared)} "
        f"pending-only={sorted(pending_declared - eager_declared)}")
    assert not any(n.startswith("budgetlab__") for n in eager_declared), (
        "deferred fixture tools must stay out of the model declaration")

    # 时延有界（stub 旅程的宽上限；数值如实进 DECISIONS.md，不硬断言差值
    # —— pending 模式的收益/代价结论由数据给出，不写假值）
    assert eager_result["wallMs"] < 60000 and pending_result["wallMs"] < 60000
