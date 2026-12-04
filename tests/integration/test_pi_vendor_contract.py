"""Pi vendor RPC 协议契约测试（ADR-0282 / goal-pi-native-host-vnext）。

针对**真实 vendored rpc-entry**（非 mock）锁定上游 wire 契约：分帧、信封、
事件词表、agent_settled 唯一终判、abort 信号、U+2028 分帧安全、内建编码
工具不可见、persona 注入。LLM 边界由本地确定性 stub 承担（OpenAI 兼容流
式）—— 无需真实凭据即可在本地/CI 复现（区别于 test_pi_real_llm_e2e.py
的 cost-gated 车道）。

门控纪律：需要 node + 已构建的 vendor dist（scripts/build-vendor-pi.sh）。
缺失时显式 skip 并给出修复命令 —— 绝不静默绿；也绝不把 skip 当作通过。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
EXTENSION_PATH = REPO_ROOT / "app" / "extensions" / "webgis-tools" / "index.mjs"

requires_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="vendor contract lane needs node on PATH"
)

BUILTIN_CODING_TOOLS = {"bash", "read", "write", "edit", "grep", "find", "ls", "powershell"}

# Minimal deterministic v3 surface dump — independent of the Python registry so
# this lane pins the *vendor protocol*, not tool inventory (that has its own
# unit lanes). Two native tools + the execute proxy mirror production shapes.
CONTRACT_DUMP = {
    "version": 3,
    "abi": {"version": 1, "policy": "pi_tool_spec.v1"},
    "registry_generation": "gen-contract",
    "surface_fingerprint": "fp-contract",
    "tools": [
        {
            "name": "webgis_map_intent",
            "label": "Map Intent",
            "description": "Parse user intent for a map task",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
            "spec": {"fingerprint": "fp-map-intent", "version": 1, "policy": "pi_tool_spec.v1"},
        },
        {
            "name": "webgis_cartography_status",
            "label": "Cartography Status",
            "description": "Zero-arg status read",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
            "spec": {"fingerprint": "fp-status", "version": 1, "policy": "pi_tool_spec.v1"},
        },
    ],
    "default_active": ["webgis_map_intent", "webgis_cartography_status"],
    "execute_proxy": "webgis_execute",
}

# ADR-0288 discovery lane dump (v4): one direct front-door tool + one DEFERRED
# long-tail tool whose searchable schema text lives behind a local $ref with a
# Chinese property description (A3: query terms must match $defs content).
DISCOVERY_DUMP = {
    "version": 4,
    "abi": {"version": 1, "policy": "pi_tool_spec.v1"},
    "registry_generation": "gen-discovery",
    "surface_fingerprint": "fp-discovery",
    "tools": [
        {
            "name": "webgis_map_intent",
            "label": "Map Intent",
            "description": "Parse user intent for a map task",
            "exposure": "direct",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
                "additionalProperties": False,
            },
            "spec": {"fingerprint": "fp-map-intent", "version": 1, "policy": "pi_tool_spec.v1"},
        },
        {
            "name": "nearest_facility",
            "label": "Nearest Facility",
            "description": "Compute nearest facilities from points",
            "exposure": "deferred",
            "parameters": {
                "type": "object",
                "properties": {
                    "facilities": {"$ref": "#/$defs/FacilityCollection"},
                },
                "$defs": {
                    "FacilityCollection": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {
                                    "type": "string",
                                    "description": "学校名称——就近设施检索的目标",
                                }
                            },
                        },
                    }
                },
                "additionalProperties": False,
            },
            "spec": {"fingerprint": "fp-nearest", "version": 1, "policy": "pi_tool_spec.v1"},
        },
    ],
    "default_active": ["webgis_map_intent"],
    "execute_proxy": "webgis_execute",
}

STUB_LLM_JS = r"""
import http from 'node:http';
import fs from 'node:fs';
const port = Number(process.env.STUB_PORT || 0);
const mode = process.env.STUB_MODE || 'tool-then-text';
const requests = [];
const srv = http.createServer((req, res) => {
  // The harness probes loopback reachability via /healthz BEFORE the vendor
  // child connects — answer any non-completions path with a plain 200 and do
  // NOT count it (request indexing drives the scripted turns).
  if (!req.url.includes('/chat/completions')) {
    // #9986 abort-batch lane: stand-in for the WebGIS bridge execute endpoint.
    // STUB_BRIDGE_DELAY_SECOND_S > 0 holds the response so the probe's abort
    // lands MID-BATCH (after the first tool_execution_start, before any end).
    if (req.url.includes('/pi-tools/execute')) {
      const delayMs = Number(process.env.STUB_BRIDGE_DELAY_SECOND_S || 0) * 1000;
      setTimeout(() => {
        res.writeHead(200, { 'content-type': 'application/json' });
        res.end(JSON.stringify({ content: [{ type: 'text', text: 'bridge ok' }], isError: false }));
      }, delayMs);
      return;
    }
    res.writeHead(200, { 'content-type': 'text/plain' });
    res.end('ok');
    return;
  }
  let body = ''; req.on('data', (c) => (body += c));
  req.on('end', async () => {
    requests.push(body);
    const parsed = JSON.parse(body || '{}');
    const msgs = parsed.messages || [];
    const last = msgs[msgs.length - 1];
    // Per-request declaration log (A2/A3 evidence): which tool names the
    // model actually saw. Appended as JSON lines to STUB_LOG when set.
    if (process.env.STUB_LOG) {
      const toolNames = (parsed.tools || []).map((t) => t.function?.name || t.name);
      const msgs = parsed.messages || [];
      const lastUser = [...msgs].reverse().find((m) => m.role === 'user');
      const rawContent = lastUser?.content;
      const lastUserText = (typeof rawContent === 'string' ? rawContent
        : Array.isArray(rawContent) ? rawContent.map((c) => c?.text || c?.type || '').join(' ')
        : JSON.stringify(rawContent ?? '')).slice(-120);
      fs.appendFileSync(process.env.STUB_LOG,
        JSON.stringify({ req: requests.length, tools: toolNames,
          lastUser: lastUserText }) + '\n');
    }
    const reqIdx = requests.length;
    // ADR-0301 WP5 / C24：429×2 → 第三次成功（vendor auto-retry 观测面）。
    // always-429：重试耗尽的诚实失败分支（auto_retry_end success=false）。
    // GOAL-20261127-01（WP5 故障矩阵）：always-500 / always-401 / stream-cut。
    if (mode === 'always-429') {
      res.writeHead(429, { 'content-type': 'application/json', 'retry-after': '0' });
      res.end(JSON.stringify({ error: { message: 'rate limited (stub)', type: 'rate_limit_error' } }));
      return;
    }
    if (mode === 'always-500') {
      res.writeHead(500, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ error: { message: 'backend exploded (stub)', type: 'server_error' } }));
      return;
    }
    if (mode === 'always-401') {
      // 不盲重试语义的证据源：认证失败即使 vendor 决定不重试，也必须诚实
      // 终态 + 宿主健康观测（kind=unknown 词表——401 无自愈等待意义）。
      res.writeHead(401, { 'content-type': 'application/json' });
      res.end(JSON.stringify({ error: { message: 'invalid api key (stub)', type: 'authentication_error' } }));
      return;
    }
    if (mode === 'provider-fail-then-succeed' && reqIdx <= 2) {
      res.writeHead(429, { 'content-type': 'application/json', 'retry-after': '0' });
      res.end(JSON.stringify({ error: { message: 'rate limited (stub)', type: 'rate_limit_error' } }));
      return;
    }
    let toolCall = null;
    let toolCalls = null; // #9986 abort-batch lane: 2 tool_calls in ONE completion
    if (mode === 'tool-then-text') {
      const wantsTool = !(last && last.role === 'tool');
      if (wantsTool) {
        toolCall = { name: process.env.STUB_TOOL || 'webgis_map_intent',
                     arguments: process.env.STUB_TOOL_ARGS || '{"query":"成都小学分布"}' };
      }
    } else if (mode === 'multi-tool') {
      const wantsTool = !(last && last.role === 'tool');
      if (wantsTool) {
        toolCalls = [
          { name: process.env.STUB_TOOL || 'webgis_map_intent',
            arguments: process.env.STUB_TOOL_ARGS || '{"query":"成都小学分布"}' },
          { name: process.env.STUB_TOOL_2 || 'webgis_cartography_status',
            arguments: '{}' },
        ];
      }
    } else if (mode === 'discovery') {
      // req1: tool_search(query) -> req2: the discovered tool directly -> req3: text.
      if (reqIdx === 1) {
        toolCall = { name: 'tool_search',
                     arguments: JSON.stringify({ query: process.env.STUB_SEARCH_QUERY || 'buffer' }) };
      } else if (reqIdx === 2) {
        toolCall = { name: process.env.STUB_TOOL || 'nearest_facility',
                     arguments: process.env.STUB_TOOL_ARGS || '{}' };
      }
    } else if (mode === 'codemode-nested') {
      // req1: codemode(script) -> req2: text.
      if (reqIdx === 1) {
        toolCall = { name: 'codemode',
                     arguments: JSON.stringify({ code: process.env.STUB_CODE || 'return 1;' }) };
      }
    }
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    const sse = (o) => res.write(`data: ${JSON.stringify(o)}\n\n`);
    // stream-cut：发一半后毁流（传输层断流）→ vendor 侧 MALFORMED/TIMEOUT
    // 分类证据源（宿主 classify_retry_error_text 的 timeout 词表对应）。
    if (mode === 'stream-cut') {
      sse({ id: 'c' + reqIdx, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { content: 'partial' } }] });
      setTimeout(() => { res.destroy(); }, 50);
      return;
    }
    const id = 'c' + reqIdx;
    const firstDelayS = Number(process.env.STUB_DELAY_FIRST_S || 0);
    if (firstDelayS > 0 && reqIdx === 1) { await new Promise((r) => setTimeout(r, firstDelayS * 1000)); }
    if (toolCall || toolCalls) {
      const calls = toolCalls || [toolCall];
      // Real OpenAI-completions shape: one delta per tool_call, each carrying
      // its streaming `index` (0-based position within the completion).
      calls.forEach((tc, i) => {
        sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
          choices: [{ index: 0, delta: { tool_calls: [{ index: i,
            id: toolCalls ? 'call_' + reqIdx + '_' + i : 'call_' + reqIdx,
            type: 'function',
            function: { name: tc.name, arguments: tc.arguments } }] } }] });
      });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] });
    } else {
      const delayS = Number(process.env.STUB_DELAY_SECOND_S || 0);
      if (delayS > 0) { await new Promise((r) => setTimeout(r, delayS * 1000)); }
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { content: process.env.STUB_TEXT || 'final answer text' } }] });
      sse({ id, object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] });
    }
    res.write('data: [DONE]\n\n'); res.end();
  });
});
// slow mode: the tool call itself is emitted late so abort lands mid-turn
if (mode === 'slow-tool') {
  // handled by the tool extension, not here
}
srv.listen(port, '127.0.0.1', () => console.error(`STUB_READY ${srv.address().port}`));
process.on('SIGTERM', () => process.exit(0));
"""

PROBE_JS = r"""
// Drive the real rpc-entry: handshake -> scripted turn(s) -> (optional abort)
// -> collect every stdout line as JSON. Usage:
//   node probe.mjs <entry> <ext> <dump> <stubPort> <promptFile> [--abort-after-tool-start]
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [entry, ext, dump, stubPort, promptFile] = process.argv.slice(2);
const abortAfterTool = process.argv.includes('--abort-after-tool-start');
const slowTool = process.argv.includes('--slow-tool');
// #10470 lane: exercise the new_session RPC (session runtime rebuild +
// extension rebind) BEFORE the scripted prompt — the surface must survive.
const withNewSession = process.argv.includes('--with-new-session');
const compactAfterSettled = process.argv.includes('--compact-after-settled');
const steerMidTurn = process.argv.includes('--steer-mid-turn');
const continuityCheck = process.argv.includes('--continuity-check');
// GOAL-20261128-01 (v1.7.0 #12523): write a schema-INVALID models.json
// (contextWindow as string) — the runtime must surface a typed warning and
// must NOT mis-execute the turn against a phantom model.
const brokenModelsJson = process.argv.includes('--broken-models-json');
// GOAL-20261128-01 (C26): pass the agent dir via the --agent-dir argv flag
// instead of the PI_CODING_AGENT_DIR env (flag > env; precedes mode dispatch,
// so --mode rpc honors it). The env var is omitted entirely in this lane.
const useAgentDirFlag = process.argv.includes('--agent-dir-flag');

const agentDir = mkdtempSync(join(tmpdir(), 'pi-contract-'));
writeFileSync(join(agentDir, 'models.json'), JSON.stringify(brokenModelsJson ? {
  // v1.7.0 #12523 repro shape: contextWindow typed Number in the vendor
  // schema — a string must fail validation and land in diagnostics.
  providers: { webgis: {
    baseUrl: `http://127.0.0.1:${stubPort}/v1`,
    api: 'openai-completions', apiKey: '$STUB_KEY',
    compat: { supportsDeveloperRole: false, supportsReasoningEffort: false },
    models: [{ id: 'stub-model', name: 'stub-model', reasoning: false,
               contextWindow: '32000' }],
  } },
} : {
  providers: { webgis: {
    baseUrl: `http://127.0.0.1:${stubPort}/v1`,
    api: 'openai-completions', apiKey: '$STUB_KEY',
    compat: { supportsDeveloperRole: false, supportsReasoningEffort: false },
    models: [{ id: 'stub-model', name: 'stub-model', reasoning: false }],
  } },
}));
writeFileSync(join(agentDir, 'settings.json'), JSON.stringify({
  defaultProvider: 'webgis', defaultModel: 'stub-model' }));
// slow tool variant: swap the dump's tool for a sleeping one via env is not
// possible (dump is static) — instead the slow behavior lives in the stub
// LLM's second response delay. For abort tests we abort after the FIRST
// tool_execution_start regardless.

const spawnArgv = [entry, '--mode', 'rpc', '--no-session',
  '--no-builtin-tools', '--extension', ext];
if (useAgentDirFlag) {
  // C26 lane: --agent-dir instead of PI_CODING_AGENT_DIR env. PI_SESSION_DIR
  // stays env-provided (session dir has no CLI form in v1.7.0).
  spawnArgv.push('--agent-dir', agentDir);
}
const spawnEnv = { ...process.env,
  PI_SESSION_DIR: join(agentDir, 'sessions'), PI_OFFLINE: '1',
  PI_SKIP_VERSION_CHECK: '1', WEBGIS_NATIVE_TOOLS_PATH: dump,
  WEBGIS_API_BASE: process.env.WEBGIS_API_BASE || 'http://127.0.0.1:9',
  WEBGIS_BRIDGE_SECRET: 'contract-secret', STUB_KEY: 'k' };
if (!useAgentDirFlag) {
  spawnEnv.PI_CODING_AGENT_DIR = agentDir;
}
const child = spawn('node', spawnArgv, { env: spawnEnv,
  stdio: ['pipe', 'pipe', 'pipe'],
});
let out = ''; let err = '';
child.stdout.setEncoding('utf8'); child.stdout.on('data', (d) => (out += d));
child.stderr.setEncoding('utf8'); child.stderr.on('data', (d) => (err += d));
const send = (o) => child.stdin.write(JSON.stringify(o) + '\n');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

await sleep(1200);
send({ id: '1', type: 'get_state' });
await sleep(250);
if (withNewSession) {
  send({ id: '1b', type: 'new_session' });
  await sleep(600);
}
const prompt = readFileSync(promptFile, 'utf8');
send({ id: '2', type: 'prompt', sessionId: 'contract-session', message: prompt });

// ADR-0301 WP6 gate：运行中 steer —— 首 LLM 响应被 STUB_DELAY_FIRST_S 拖慢，
// steer 在 agent 运行中到达（vendor 语义：当前 assistant turn 的工具跑完后、
// 下一次 LLM 调用前注入）。
let steerSent = false;
if (steerMidTurn) {
  await sleep(700);
  send({ id: 'st', type: 'steer', message: 'STEER-MARKER change course' });
  steerSent = true;
}

let aborted = false;
if (abortAfterTool) {
  const dl = Date.now() + 20000;
  while (Date.now() < dl) {
    await sleep(80);
    if (out.includes('tool_execution_start')) break;
  }
  await sleep(300);
  send({ id: '3', type: 'abort' });
  aborted = true;
}

const countHits = (hay, needle) => hay.split(needle).length - 1;
const settleTarget = 1; // steer 注入当前 run（vendor 语义），不新起 run
const deadline = Date.now() + 45000;
while (Date.now() < deadline) {
  await sleep(120);
  if (countHits(out, 'agent_settled') >= settleTarget) break;
}
if (continuityCheck) {
  // ADR-0301 WP6 gate S6：同 worker 进程内 turn journal 连续性 ——
  // 第二 turn 的 messageCount 必须单调增长（历史保持）。
  send({ id: 'c1', type: 'get_state' });
  await sleep(300);
  send({ id: 'c2', type: 'prompt', sessionId: 'contract-session', message: 'continuity turn 2' });
  const dl = Date.now() + 30000;
  while (Date.now() < dl) {
    await sleep(120);
    if (countHits(out, 'agent_settled') >= 2) break;
  }
  send({ id: 'c3', type: 'get_state' });
  await sleep(400);
}
if (compactAfterSettled) {
  // ADR-0301 WP4 / C23：手动 compact 契约。vendor keepRecentTokens(20k)
  // 从尾部保留；**单条超限消息会整条进保留区**（切点前无可摘要内容 →
  // 诚实拒绝 "session too small"），因此用 N 个中等 turn 累积可摘要历史。
  const compactTurns = Number(process.env.STUB_COMPACT_TURNS || 10);
  const fillerUnit = 'compaction filler sentence with deterministic tokens. '
    .repeat(700); // ≈ 35k chars/turn
  let settledWanted = 1;
  for (let i = 1; i <= compactTurns; i++) {
    settledWanted += 1;
    send({ id: '3b' + i, type: 'prompt', sessionId: 'contract-session',
           message: `bulk history turn ${i}\n\n` + fillerUnit });
    const dl = Date.now() + 60000;
    while (Date.now() < dl) {
      await sleep(100);
      if (countHits(out, 'agent_settled') >= settledWanted) break;
    }
  }
  send({ id: '4', type: 'compact' });
  const dl2 = Date.now() + 30000;
  while (Date.now() < dl2) {
    await sleep(120);
    if (out.includes('"command":"compact"')) break;
  }
  send({ id: '5', type: 'prompt', sessionId: 'contract-session', message: 'post-compaction follow-up turn' });
  const dl3 = Date.now() + 30000;
  while (Date.now() < dl3) {
    await sleep(120);
    if (countHits(out, 'agent_settled') >= settledWanted + 1) break;
  }
  send({ id: '6', type: 'get_state' });
  await sleep(400);
}
await sleep(400);
child.kill('SIGKILL');

const lines = out.split('\n').filter(Boolean);
const parsed = [];
for (const line of lines) { try { parsed.push(JSON.parse(line)); } catch { parsed.push({ unparseable: line.slice(0, 120) }); } }
const providerEvents = err.split('\n').filter((l) => l.includes('provider-obs') || l.includes('provider_response')).slice(-8);
// GOAL-20261128-01: models.json diagnostic lines (v1.7.0 #12523 surfaces
// them on stderr at startup and rebind; bounded capture for assertions).
const modelsJsonWarnings = err.split('\n')
  .filter((l) => l.includes('models.json error'))
  .map((l) => l.replace(/\x1b\[[0-9;]*m/g, '').slice(0, 200))
  .slice(-4);
process.stderr.write('RESULT=' + JSON.stringify({
  lines: parsed, stderrHead: err.split('\n').slice(0, 5).join(' | ').slice(0, 400), aborted,
  providerEvents, steerSent, modelsJsonWarnings,
}) + '\n');
"""


def _vendor_entry() -> Path | None:
    from app.services.chat.pi_compat import pi_vendor_identity

    ident = pi_vendor_identity()
    return Path(ident.entry_path) if ident.entry_built else None


def _vendor_root() -> Path:
    """Resolved vendor root (哨兵注 2 隔离口径): PI_VENDOR_DIR override wins,
    default stays REPO_ROOT/vendor/pi — same resolution as production
    (pi_compat._vendor_root), so the deployed-bundle lane exercises the
    isolated checkout when the sentinel drives one."""
    from app.services.chat.pi_compat import pi_vendor_identity

    ident = pi_vendor_identity()
    if ident.vendor_dir:
        return Path(ident.vendor_dir)
    return REPO_ROOT / "vendor" / "pi"


def _needs_build() -> str:
    if _vendor_entry() is None:
        return (
            "vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` "
            "(explicit skip, never silent-green)"
        )
    return ""


pytestmark = [
    pytest.mark.heavy,
    requires_node,
    pytest.mark.skipif(bool(_needs_build()), reason=_needs_build() or "vendor built"),
]


class _VendorHarness:
    """One stub LLM process; one rpc-entry probe per turn."""

    def __init__(self, stub_port: int, tmp: Path, mode: str = "tool-then-text",
                 tool: str | None = None, tool_args: str | None = None,
                 stub_text: str | None = None, delay_second_s: float = 0,
                 dump: dict | None = None, search_query: str | None = None,
                 code: str | None = None,
                 bridge_delay_second_s: float = 0):
        self.stub_port = stub_port
        self.tmp = tmp
        self.stub_js = tmp / f"stub_{time.monotonic_ns()}.mjs"
        self.stub_js.write_text(STUB_LLM_JS, encoding="utf-8")
        self.probe_js = tmp / "probe.mjs"
        self.probe_js.write_text(PROBE_JS, encoding="utf-8")
        self.dump = tmp / "native-tools.json"
        self.dump.write_text(json.dumps(dump or CONTRACT_DUMP), encoding="utf-8")
        env = {**os.environ, "STUB_PORT": str(stub_port), "STUB_MODE": mode}
        if tool:
            env["STUB_TOOL"] = tool
        if tool_args:
            env["STUB_TOOL_ARGS"] = tool_args
        if stub_text:
            env["STUB_TEXT"] = stub_text
        if delay_second_s:
            env["STUB_DELAY_SECOND_S"] = str(delay_second_s)
        if bridge_delay_second_s:
            env["STUB_BRIDGE_DELAY_SECOND_S"] = str(bridge_delay_second_s)
        if search_query:
            env["STUB_SEARCH_QUERY"] = search_query
        if code:
            env["STUB_CODE"] = code
        # Per-request declaration log (discovery lanes read it back).
        self.stub_log = tmp / f"stublog_{time.monotonic_ns()}.jsonl"
        env["STUB_LOG"] = str(self.stub_log)
        self.stub_env = env
        self.stub_proc: subprocess.Popen | None = None

    def start_stub(self) -> None:
        """Boot the stub on an OS-assigned loopback port (STUB_PORT=0) and
        self-verify the port is actually connectable from another process —
        some CI sandboxes filter loopback by port range, and a silently
        unreachable stub would surface as misleading vendor retry events."""
        self.stub_port = _boot_stub(self.stub_js, self.stub_env, self.tmp)
        self.stub_env["STUB_PORT"] = str(self.stub_port)
        _assert_loopback_reachable(self.stub_port)

    def stop_stub(self) -> None:
        if self.stub_proc:
            self.stub_proc.terminate()
            self.stub_proc.wait(timeout=3)
            self.stub_proc = None
        while _STUB_PROCS:
            proc = _STUB_PROCS.pop()
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    def run_turn(self, prompt: str, *, abort_after_tool: bool = False,
                 with_new_session: bool = False,
                 compact_after: bool = False, steer: bool = False,
                 continuity: bool = False,
                 broken_models_json: bool = False,
                 agent_dir_flag: bool = False,
                 api_base: str = "http://127.0.0.1:9") -> dict:
        prompt_file = self.tmp / f"prompt_{time.monotonic_ns()}.txt"
        prompt_file.write_text(prompt, encoding="utf-8")
        args = [
            "node", str(self.probe_js), str(_vendor_entry()), str(EXTENSION_PATH),
            str(self.dump), str(self.stub_port), str(prompt_file),
        ]
        if abort_after_tool:
            args.append("--abort-after-tool-start")
        if with_new_session:
            args.append("--with-new-session")
        if compact_after:
            args.append("--compact-after-settled")
        if steer:
            args.append("--steer-mid-turn")
        if continuity:
            args.append("--continuity-check")
        if broken_models_json:
            args.append("--broken-models-json")
        if agent_dir_flag:
            args.append("--agent-dir-flag")
        env = {**self.stub_env, "WEBGIS_API_BASE": api_base}
        res = subprocess.run(
            args, capture_output=True, text=True, timeout=90, env=env,
        )
        payload = None
        for line in reversed(res.stderr.splitlines()):
            if line.startswith("RESULT="):
                payload = json.loads(line[len("RESULT="):])
                break
        assert payload is not None, f"probe produced no RESULT: rc={res.returncode} err={res.stderr[:600]}"
        return payload


def _boot_stub(js_path: Path, env: dict, tmp: Path) -> int:
    """Boot a stub whose stderr announces ``STUB_READY <port>``; poll a
    stderr FILE (no pipe-buffering games) and return the assigned port."""
    err_file = tmp / f"stub_err_{time.monotonic_ns()}.log"
    with open(err_file, "w") as fh:
        proc = subprocess.Popen(
            ["node", str(js_path)],
            stdout=subprocess.DEVNULL, stderr=fh, env=env,
        )
    deadline = time.monotonic() + 10
    port = None
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"stub crashed at boot: {err_file.read_text()[:400]}")
        text = err_file.read_text()
        m = re.search(r"STUB_READY (\d+)", text)
        if m:
            port = int(m.group(1))
            break
        time.sleep(0.1)
    assert port, f"stub did not announce readiness: {err_file.read_text()[:400]}"
    _STUB_PROCS.append(proc)
    return port


_STUB_PROCS: list[subprocess.Popen] = []


def _assert_loopback_reachable(port: int) -> None:
    import urllib.request

    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2)
    except urllib.error.HTTPError:
        pass  # any HTTP answer proves connectability
    except Exception as exc:  # noqa: BLE001
        pytest.skip(
            f"loopback port {port} not connectable in this environment ({exc}); "
            "vendor child would see retries — environment limitation, not product"
        )


@pytest.fixture()
def make_harness(tmp_path: Path):
    """Factory: options (delay_second_s, tool, ...) must reach the STUB's boot
    env — they are read by the stub process itself, so they cannot be injected
    after boot."""
    made: list[_VendorHarness] = []

    def _make(**kwargs) -> _VendorHarness:
        h = _VendorHarness(0, tmp_path, **kwargs)  # 0 = OS-assigned port
        h.start_stub()
        made.append(h)
        return h

    try:
        yield _make
    finally:
        for h in made:
            h.stop_stub()


@pytest.fixture()
def harness(make_harness):
    return make_harness()


def _events(result: dict) -> list[dict]:
    return [row for row in result["lines"] if isinstance(row, dict) and row.get("type") and "id" not in row]


def _responses(result: dict) -> list[dict]:
    return [row for row in result["lines"] if isinstance(row, dict) and row.get("type") == "response"]


TURN_PROMPT = (
    "成都小学分布\n\n"
    "[WEBGIS_TURN_CONTEXT:contract-session.turn-0001]\n"
    "(Internal routing context; do not quote or modify this marker.)"
)

# 生产形状的 turn 上下文标记（pi_turn_context.attach_turn_context 用
# "\n\n".join(parts) —— marker 与解释行之间是**两个**换行）。TURN_PROMPT 是
# 单换行的历史形状：扩展的 routingSuffix 正则（\]\n\n\(Internal）匹配不上，
# token 提取为空 → 工具在 postToBridge 前被 "missing turn context" 同步拒绝。
# 既有测试只断言 settle/framing，不受影响；abort-batch 车道要真实打到桥
# fetch（慢端点持住批次），必须用生产形状。
BRIDGE_PROMPT = (
    "成都小学分布\n\n"
    "[WEBGIS_TURN_CONTEXT:contract-session.turn-0001]\n\n"
    "(Internal routing context; do not quote or modify this marker.)"
)


async def test_handshake_and_prompt_acceptance(harness):
    result = harness.run_turn(TURN_PROMPT)
    responses = _responses(result)
    state = next((r for r in responses if r.get("command") == "get_state"), None)
    assert state is not None and state.get("success") is True
    assert state["data"]["model"]["provider"] == "webgis"
    prompt_resp = next((r for r in responses if r.get("command") == "prompt"), None)
    assert prompt_resp is not None and prompt_resp.get("success") is True
    disposition = (prompt_resp.get("data") or {}).get("disposition")
    assert disposition in ("started", "queued"), f"unexpected disposition {disposition!r}"


async def test_deployed_bundle_loads_extension_without_builder_dependencies(harness, tmp_path, monkeypatch):
    """The runtime image needs bundle+jiti, even for an .mjs extension.

    Copy the deployment shape outside the vendor workspace so ancestor
    node_modules cannot accidentally satisfy the external dependency.
    """
    import tests.integration.test_pi_vendor_contract as module

    runtime = tmp_path / "runtime"
    package = runtime / "vendor/pi/packages/coding-agent"
    package.mkdir(parents=True)
    shutil.copy2(_vendor_root() / "packages/coding-agent/package.json", package)
    entry = _vendor_entry()
    assert entry is not None and entry.parent.name == "bundle"
    shutil.copytree(entry.parent, package / "dist/bundle")
    jiti = _vendor_root() / "node_modules/jiti"
    shutil.copytree(jiti, runtime / "vendor/pi/node_modules/jiti")
    extension = runtime / "app/extensions/webgis-tools/index.mjs"
    extension.parent.mkdir(parents=True)
    # ADR-0326：扩展以**目录**为单位部署（Dockerfile.prod `COPY app/ ./app/`），
    # index.mjs 的同目录伴生模块（usage_recorder.mjs，零 import）随目录整体
    # 到位 —— node_modules 白名单仍只有 jiti（无 builder 依赖的断言不变）。
    for mjs in Path(EXTENSION_PATH).parent.glob("*.mjs"):
        shutil.copy2(mjs, extension.parent / mjs.name)
    assert sorted(p.name for p in (runtime / "vendor/pi/node_modules").iterdir()) == ["jiti"]
    monkeypatch.setattr(module, "_vendor_entry", lambda: package / "dist/bundle/rpc-entry.js")
    monkeypatch.setattr(module, "EXTENSION_PATH", extension)
    result = harness.run_turn(TURN_PROMPT)
    responses = _responses(result)
    assert any(r.get("command") == "get_state" and r.get("success") is True for r in responses)
    events = _events(result)
    assert any(e.get("type") == "tool_execution_start" and e.get("toolName") == "webgis_map_intent" for e in events)
    assert sum(e.get("type") == "agent_settled" for e in events) == 1
    assert "Cannot find module" not in result["stderrHead"]


async def test_v180_extension_types_declare_append_usage():
    """ADR-0326（goal P5 WP3）能力探测回归：v1.8.0 扩展类型声明含
    ``pi.appendUsage(record: UsageRecord)``（上游 49e0b0065/#12654）。

    旧 vendor（v1.7.0）无该声明 —— 扩展侧 usage_recorder.mjs 与宿主
    能力快照（EXTENSION_USAGE_API min v1.8.0）据此探测降级。经
    _vendor_root() 解析（尊重 PI_VENDOR_DIR，哨兵注 2 隔离口径）。
    """
    types_ts = _vendor_root() / "packages/coding-agent/src/core/extensions/types.ts"
    assert types_ts.is_file(), f"extensions/types.ts missing under {_vendor_root()}"
    src = types_ts.read_text(encoding="utf-8")
    assert re.search(
        r"appendUsage\s*\(\s*record\s*:\s*UsageRecord\s*\)\s*:\s*void", src
    ), "ExtensionAPI.appendUsage(record: UsageRecord): void declaration missing"
    assert "export type UsageRecord" in src


async def test_full_turn_event_sequence_and_sole_terminal(harness):
    """Wire contract: the vocabulary the bridge/mapper rely on, in order, with
    agent_settled appearing exactly once as the sole terminator."""
    result = harness.run_turn(TURN_PROMPT)
    events = _events(result)
    types = [e["type"] for e in events]

    # tool-call streaming deltas (mapper consumes assistantMessageEvent only)
    updates = [e for e in events if e["type"] == "message_update"]
    kinds = {u.get("assistantMessageEvent", {}).get("type") for u in updates}
    assert "toolcall_start" in kinds and "toolcall_end" in kinds
    toolcall_end = next(
        u["assistantMessageEvent"]["toolCall"] for u in updates
        if u.get("assistantMessageEvent", {}).get("type") == "toolcall_end"
    )
    assert toolcall_end["name"] == "webgis_map_intent"

    # tool execution events carry the fields the mapper/step events need
    assert "tool_execution_start" in types and "tool_execution_end" in types
    tstart = next(e for e in events if e["type"] == "tool_execution_start")
    tend = next(e for e in events if e["type"] == "tool_execution_end")
    assert tstart["toolCallId"] == tend["toolCallId"] == toolcall_end["id"]
    assert tstart["toolName"] == "webgis_map_intent"
    # callback target is a dead port → the extension surfaces an error result
    assert tend["isError"] is True

    # agent_end is NOT terminal; carries the authoritative messages list
    aend = next(e for e in events if e["type"] == "agent_end")
    assert aend.get("willRetry") is False
    assert isinstance(aend.get("messages"), list) and aend["messages"]

    # agent_settled: exactly once, after agent_end, sole terminator
    assert types.count("agent_settled") == 1
    assert types.index("agent_end") < types.index("agent_settled")

    # events never carry an id (response/event discrimination contract)
    assert all("id" not in e for e in events)


async def test_abort_mid_tool_settles_aborted(make_harness):
    """Abort lands while the second provider response is deliberately slow —
    the vendor must cancel the in-flight request, surface the extension's
    cancelled tool outcome, and settle exactly once with aborted:true."""
    harness = make_harness(delay_second_s=4)
    result = harness.run_turn(TURN_PROMPT, abort_after_tool=True)
    events = _events(result)
    settled = next(e for e in events if e["type"] == "agent_settled")
    assert settled.get("aborted") is True
    assert [e["type"] for e in events].count("agent_settled") == 1


async def test_abort_batch_gives_every_toolcall_a_terminal_end(make_harness):
    """#9986（v1.6.0）abort 批量终态完整 —— 有意钉 v1.6.0 行为。

    单次 completion 返回 2 个 tool_calls（multi-tool stub 模式），桥端点故意
    慢 3s（stub 内置 /pi-tools/execute 延迟），probe 在第一个
    tool_execution_start 后 300ms 发 abort —— abort 落在批次执行中途。
    v1.6.0 契约（agent-loop.ts）：批次中**未执行**的工具也拿到
    "Operation aborted" error tool result（sequential/parallel 两路都删了
    abort break；prepare 阶段先查 aborted）。客户端可观测断言：

    - agent_settled 恰一次且 aborted:true；
    - **每个** toolcall_end 的 toolCallId 都有对应 tool_execution_end。

    v1.5.2 下未执行的工具没有 end 事件，本测试会失败 —— 这是刻意的版本
    钉扎（升级 pin 时同步此车道）。
    """
    harness = make_harness(mode="multi-tool", bridge_delay_second_s=3)
    result = harness.run_turn(
        # BRIDGE_PROMPT（生产形状标记）→ 扩展真实发出 /pi-tools/execute fetch，
        # 慢端点把批次持住 3s；TURN_PROMPT 的历史单换行标记会在 pre-fetch 被
        # "missing turn context" 同步拒绝（批次瞬间结束，abort 打不到批次）。
        BRIDGE_PROMPT, abort_after_tool=True,
        api_base=f"http://127.0.0.1:{harness.stub_port}",
    )
    events = _events(result)

    settled = [e for e in events if e["type"] == "agent_settled"]
    assert len(settled) == 1, "abort turn must settle exactly once"
    assert settled[0].get("aborted") is True

    # 模型侧看到的 tool_call 全集（stub 发了 2 个）
    call_ids = {
        u["assistantMessageEvent"]["toolCall"]["id"]
        for u in events
        if u["type"] == "message_update"
        and u.get("assistantMessageEvent", {}).get("type") == "toolcall_end"
    }
    assert len(call_ids) == 2, (
        f"stub emitted 2 tool_calls but the model side saw {len(call_ids)}: {call_ids}"
    )

    # #9986 核心断言：每个 toolCallId 都有终态 end（执行过的拿真实结果，
    # 未执行的拿 "Operation aborted" error 结果 —— 不许任何 call 悬空）。
    ends = {e["toolCallId"]: e for e in events if e["type"] == "tool_execution_end"}
    missing = call_ids - set(ends)
    assert not missing, (
        f"#9986: every tool_call needs a terminal tool_execution_end; "
        f"missing={sorted(missing)} (v1.5.2 behavior — batched-but-unexecuted "
        f"tools were dropped without an end event)"
    )
    # abort 批次的终态必须是 error 面（真实执行结果不可能在 300ms 内返回，
    # 慢桥 3s 未及回包；未执行工具是合成的 "Operation aborted"）。
    assert any(ends[cid].get("isError") for cid in call_ids)


async def test_new_session_keeps_tool_surface_alive(make_harness):
    """#10470（v1.6.0）：new_session 后订阅先于 bindExtensions —— 扩展工具
    注册不丢、session_start 单次触发。

    客户端可观测的钉法：new_session RPC 成功 + 下一 prompt 的工具面完整
    （前门/proxy 声明在场）且 tool_execution_start 出现。--no-session 模式
    下 new_session 合法性已核对（rpc-mode.ts ``new_session`` →
    ``AgentSessionRuntime.newSession`` → 未持久化走 ``SessionManager.inMemory``，
    无持久化依赖）。session_start「单次」本身不达 RPC 客户端（属扩展侧
    事件），其可观测面就是本测试的工具面存活断言。
    """
    harness = make_harness()
    result = harness.run_turn(TURN_PROMPT, with_new_session=True)
    responses = _responses(result)
    new_sess = next((r for r in responses if r.get("command") == "new_session"), None)
    assert new_sess is not None, "probe sent new_session but got no response"
    assert new_sess.get("success") is True, f"new_session rejected: {new_sess}"

    events = _events(result)
    assert any(
        e.get("type") == "tool_execution_start" and e.get("toolName") == "webgis_map_intent"
        for e in events
    ), "#10470: tool surface must survive the new_session rebind"
    assert [e["type"] for e in events].count("agent_settled") == 1

    # LLM 实际收到的声明面：前门 + execute proxy 必须在场（session 重建后
    # 扩展注册与默认投影未丢）。
    rows = _read_stub_log(harness)
    declared = rows[0]["tools"]
    assert "webgis_map_intent" in declared
    assert "webgis_execute" in declared


async def test_unicode_line_separators_do_not_break_framing(harness):
    """U+2028/U+2029 inside the prompt must not be treated as record
    separators by the vendor's JSONL writer (strict LF-only framing)."""
    prompt = (
        "分析line1line2 成都小学分布\n\n"
        "[WEBGIS_TURN_CONTEXT:contract-session.turn-u2028]"
    )
    result = harness.run_turn(prompt)
    types = [e["type"] for e in _events(result)]
    assert "agent_settled" in types
    assert not any(isinstance(row, dict) and "unparseable" in row for row in result["lines"])


async def test_no_builtin_coding_tools_reachable(harness):
    """GIS sessions must not see bash/read/write/edit — exposure AND execution
    both fail-closed: the tool never appears in the model-visible declarations."""
    result = harness.run_turn(TURN_PROMPT)
    declared: set[str] = set()
    for e in _events(result):
        if e["type"] == "message_start" and e.get("message", {}).get("role") == "system":
            for t in e["message"].get("toolsAdded", []):
                declared.add(t.get("name"))
    assert declared, "expected tool declarations on the system message"
    leaked = declared & BUILTIN_CODING_TOOLS
    assert not leaked, f"builtin coding tools leaked into GIS session: {sorted(leaked)}"
    assert "webgis_execute" in declared  # proxy front door present


async def test_persona_injected_and_turn_token_recovered(harness):
    """The model-visible system prompt is GeoAgent (coding persona replaced),
    and the model-visible tool list contains only the GIS surface — verified
    end-to-end by asserting on what the stub LLM actually received."""
    import os

    rec_js = harness.tmp / "rec_stub.mjs"
    rec_js.write_text(
        "import { appendFileSync } from 'node:fs';\n" + STUB_LLM_JS.replace(
            "requests.push(body);",
            "requests.push(body); appendFileSync(process.env.REC_FILE, body.slice(0, 24000) + '\\n');",
        ),
        encoding="utf-8",
    )
    rec_file = harness.tmp / "rec.jsonl"
    rec_file.write_text("", encoding="utf-8")
    rec_port = _boot_stub(
        rec_js, {**os.environ, "STUB_PORT": "0", "STUB_MODE": "tool-then-text",
                 "REC_FILE": str(rec_file)}, harness.tmp,
    )
    _assert_loopback_reachable(rec_port)

    prompt_file = harness.tmp / "persona_prompt.txt"
    prompt_file.write_text(TURN_PROMPT, encoding="utf-8")
    res = subprocess.run(
        ["node", str(harness.probe_js), str(_vendor_entry()), str(EXTENSION_PATH),
         str(harness.dump), str(rec_port), str(prompt_file)],
        capture_output=True, text=True, timeout=90,
        env={**os.environ, "WEBGIS_API_BASE": "http://127.0.0.1:9"},
    )
    assert '"agent_settled"' in res.stderr, f"turn did not settle: {res.stderr[:400]}"
    rows = [json.loads(line) for line in rec_file.read_text(encoding="utf-8").splitlines() if line]
    assert rows, "recording stub captured no requests"
    first = rows[0]
    system = ""
    tool_names: set[str] = set()
    msgs = first.get("messages") or []
    for m in msgs:
        if m.get("role") == "system":
            system = str(m.get("content") or "")
            break
    if not system:
        system = str(first.get("system") or "")  # provider-specific top-level field
    for t in first.get("tools") or []:
        fn = t.get("function") or {}
        tool_names.add(fn.get("name") or t.get("name") or "")
    assert system.startswith("You are GeoAgent"), (
        f"persona must lead the system prompt; head={system[:160]!r}"
    )
    assert "coding assistant" not in system[:120], "vendor coding persona must be replaced"
    assert "webgis_map_intent" in tool_names
    assert not (tool_names & BUILTIN_CODING_TOOLS)


# ---------------------------------------------------------------------------
# ADR-0288（G12 W04/W06）：原生发现与嵌套调用契约车道。
# ---------------------------------------------------------------------------

def _read_stub_log(harness) -> list[dict]:
    rows = [
        json.loads(line)
        for line in harness.stub_log.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert rows, "stub declaration log is empty"
    return rows


async def test_tool_search_discovers_deferred_gis_tool(make_harness, tmp_path):
    """A2/A3：中文 query 经 $defs 属性描述发现 deferred 工具，声明面前后可证。

    - 请求1 声明面 = 前门 + proxy + tool_search + codemode（发现入口常驻，
      前门不因发现入口在场而丢失）；
    - tool_search 命中 merge 语义：请求2 声明面**追加** nearest_facility，
      前门仍在（C12）；
    - nearest_facility 直调经本仓扩展 execute 走桥路径（dead port →
      isError:true + 桥侧错误文本 —— 证明不是 vendor "unknown tool" 拒绝）；
    - agent_settled 恰一次。
    """
    harness = make_harness(
        mode="discovery",
        dump=DISCOVERY_DUMP,
        search_query="学校 就近设施",
        tool="nearest_facility",
        tool_args='{"facilities": [{"name": "实验小学"}]}',
    )
    result = harness.run_turn(
        "找能按学校名称做就近设施检索的工具\n\n"
        "[WEBGIS_TURN_CONTEXT:contract-session.turn-disc]\n"
        "(Internal routing context; do not quote or modify this marker.)"
    )
    events = _events(result)
    # 发现入口与发现结果的事件链
    search_end = next(
        (e for e in events
         if e.get("type") == "tool_execution_end" and e.get("toolName") == "tool_search"),
        None,
    )
    assert search_end is not None, "tool_search was never executed"
    content = search_end.get("result", {}).get("content", [])
    search_text = content[0].get("text", "") if content else ""
    assert "nearest_facility" in search_text, f"search result: {search_text[:200]!r}"
    assert "Loaded 1 tool" in search_text
    direct_end = next(
        (e for e in events
         if e.get("type") == "tool_execution_end" and e.get("toolName") == "nearest_facility"),
        None,
    )
    assert direct_end is not None, "discovered tool was never called directly"
    assert direct_end.get("isError") is True, (
        "dead bridge port must yield an honest error (call went through our execute path)"
    )
    # 声明面前后变化：stub 逐请求记录
    log = _read_stub_log(harness)
    first, later = log[0], log[1]
    assert "webgis_map_intent" in first["tools"], "front door must stay declared"
    assert "tool_search" in first["tools"] and "codemode" in first["tools"], (
        "discovery entry points must be declared (C11)"
    )
    assert "nearest_facility" not in first["tools"], (
        "deferred tool must NOT be declared before discovery"
    )
    assert "nearest_facility" in later["tools"], (
        "discovered tool must be declared on the next model request (C12 merge)"
    )
    assert "webgis_map_intent" in later["tools"], "merge must not drop the front door"
    assert not (set(first["tools"]) & BUILTIN_CODING_TOOLS), "A7: no coding tools reachable"
    # 终判唯一
    settled = [e for e in events if e.get("type") == "agent_settled"]
    assert len(settled) == 1


async def test_tool_search_no_match_is_honest(make_harness):
    """发现失败诚实披露：无关 query → No matching tools found，声明面不变。"""
    harness = make_harness(
        mode="discovery",
        dump=DISCOVERY_DUMP,
        search_query="量子纠缠 引力波",
        tool="nearest_facility",
        tool_args="{}",
    )
    result = harness.run_turn(
        "找一个完全不相关的工具\n\n"
        "[WEBGIS_TURN_CONTEXT:contract-session.turn-nomatch]\n"
        "(Internal routing context; do not quote or modify this marker.)"
    )
    events = _events(result)
    search_end = next(
        (e for e in events
         if e.get("type") == "tool_execution_end" and e.get("toolName") == "tool_search"),
        None,
    )
    assert search_end is not None
    content = search_end.get("result", {}).get("content", [])
    search_text = content[0].get("text", "") if content else ""
    assert "No matching tools found" in search_text
    log = _read_stub_log(harness)
    assert "nearest_facility" not in log[-1]["tools"], (
        "a no-match search must not activate anything"
    )
    settled = [e for e in events if e.get("type") == "agent_settled"]
    assert len(settled) == 1


async def test_codemode_nested_calls_carry_parent_tool_call_id(make_harness):
    """A4/W06：codemode 沙箱嵌套调用 —— parentToolCallId 事件 + 直调工具受限。

    脚本经 ctx.executeTool 调 webgis_map_intent（active direct 工具）—— 嵌套
    tool_execution_* 事件必须携带 parentToolCallId（C13），且嵌套 id 形如
    ``<callerId>/<n>``。bash 等未注册工具在脚本里不可达（A7）：脚本引用
    未注册名只会得到 not-found 类错误，不存在进程权限扩大。
    """
    code = (
        "const r1 = await tools.webgis_map_intent({query: '成都小学分布'});\n"
        "const r2 = await tools.webgis_map_intent({query: '北京中学分布'});\n"
        "return 'two reads attempted: ' + String(r1).slice(0, 40);\n"
    )
    harness = make_harness(
        mode="codemode-nested",
        dump=CONTRACT_DUMP,
        code=code,
    )
    result = harness.run_turn(
        "对两个城市分别解析意图并汇总\n\n"
        "[WEBGIS_TURN_CONTEXT:contract-session.turn-code]\n"
        "(Internal routing context; do not quote or modify this marker.)"
    )
    events = _events(result)
    codemode_start = next(
        (e for e in events
         if e.get("type") == "tool_execution_start" and e.get("toolName") == "codemode"),
        None,
    )
    assert codemode_start is not None, "codemode was not invoked"
    parent_id = codemode_start.get("toolCallId", "")
    assert parent_id, "codemode call id missing"
    nested = [
        e for e in events
        if e.get("type") in ("tool_execution_start", "tool_execution_end")
        and e.get("parentToolCallId") == parent_id
    ]
    assert nested, "nested calls must emit tool_execution events with parentToolCallId"
    nested_names = {e.get("toolName") for e in nested}
    assert nested_names == {"webgis_map_intent"}, (
        f"nested reach must be the called GIS tool only; got {nested_names}"
    )
    for e in nested:
        assert e.get("toolCallId", "").startswith(parent_id + "/"), (
            "nested call ids are <callerId>/<n>"
        )
        if e.get("type") == "tool_execution_end":
            # dead bridge port: nested GIS calls fail honestly through our path
            assert e.get("isError") is True
    # codemode 本体完成 + 唯一终判
    codemode_end = next(
        (e for e in events
         if e.get("type") == "tool_execution_end" and e.get("toolName") == "codemode"),
        None,
    )
    assert codemode_end is not None
    settled = [e for e in events if e.get("type") == "agent_settled"]
    assert len(settled) == 1


async def test_manual_compaction_contract_and_post_compaction_usability(make_harness):
    """C23（ADR-0301 WP4）：手动 compact 的 v1.6.1 wire 契约。

    锁定：`compact` 命令 → `compaction_start`（reason="manual"）→
    `compaction_end`（result 含 summary/tokensBefore/estimatedTokensAfter，
    aborted 不得为 true）→ response(success=true, data=result 形状) →
    **压缩后回话仍可用**（第二次 prompt 正常 settle）→ `get_state` 一致。
    这是 GIS 会话上下文可恢复性的 vendor 侧前提（宿主 compaction 投影在
    turn_journal 域，有自己的车道）。

    尺寸前提：vendor `keepRecentTokens` 默认 20000 —— 最近 ~20k token 的
    内容保留不摘要，会话必须超过该窗口才有可压缩内容（"session too small"
    是 vendor 的诚实拒绝，本测试以确定性 filler 越过窗口）。
    """
    # 未脚本化的 stub 模式：对一切请求（含 vendor 摘要请求）回纯文本 ——
    # 摘要 LLM 调用因此真实成功，而不是被 stub 的工具调用倾向打回。
    # 首 prompt 为中等 filler；其余 bulk turn 由 probe 按 STUB_COMPACT_TURNS 自建。
    filler = "compaction filler sentence with deterministic tokens. " * 700
    harness = make_harness(mode="warmup-text")
    result = harness.run_turn(
        "compaction contract warmup turn\n\n" + filler, compact_after=True)
    lines = result["lines"]

    compaction_start = next(
        (r for r in lines if r.get("type") == "compaction_start"), None)
    assert compaction_start is not None, "compaction_start missing"
    assert compaction_start.get("reason") == "manual", compaction_start

    compaction_end = next(
        (r for r in lines if r.get("type") == "compaction_end"), None)
    assert compaction_end is not None, "compaction_end missing"
    assert compaction_end.get("aborted") is not True, compaction_end
    assert not compaction_end.get("errorMessage"), compaction_end
    compaction_result = compaction_end.get("result") or {}
    assert isinstance(compaction_result.get("summary"), str), compaction_result
    assert compaction_result["summary"], "summary must be non-empty"
    assert isinstance(compaction_result.get("tokensBefore"), int), compaction_result
    assert isinstance(compaction_result.get("estimatedTokensAfter"), int), compaction_result

    compact_resp = next(
        (r for r in lines
         if r.get("type") == "response" and r.get("command") == "compact"
         and r.get("id") == "4"), None)
    assert compact_resp is not None and compact_resp.get("success") is True, compact_resp

    # 压缩后回话：bulk turns + 首轮 + 压缩后轮全部收敛。
    settled_count = sum(1 for r in lines if r.get("type") == "agent_settled")
    assert settled_count >= 12, f"post-compaction turn did not settle: {settled_count}"
    state = next(
        (r for r in lines
         if r.get("type") == "response" and r.get("command") == "get_state"
         and r.get("id") == "6"), None)
    assert state is not None and state.get("success") is True, state
    state_data = state.get("data") or {}
    assert isinstance(state_data.get("messageCount"), int), state_data


async def test_provider_429_retry_observability(make_harness):
    """C24（ADR-0301 WP5）：provider 429 → vendor auto-retry → 分层可观测。

    事件面（真实 v1.6.1 wire）：auto_retry_start ×2（attempt 1,2）→
    auto_retry_end(success) → agent_settled 恰一次且非 aborted。
    扩展面：after_provider_response（v1.6.1 起覆盖 4xx/5xx 与每次重试）
    → 扩展有界 stderr 行 `provider_response status=429`（宿主
    PiStderrDiagnostics 有界环消费——provider 失败证据进诊断面，不含
    任何 header 原文/请求全文）。
    """
    harness = make_harness(mode="provider-fail-then-succeed")
    result = harness.run_turn("429 retry observability turn")
    events = _events(result)
    starts = [e for e in events if e.get("type") == "auto_retry_start"]
    assert len(starts) == 2, [e.get("type") for e in events]
    assert [s.get("attempt") for s in starts] == [1, 2], starts
    ends = [e for e in events if e.get("type") == "auto_retry_end"]
    assert len(ends) == 1 and ends[0].get("success") is True, ends
    settled = [e for e in events if e.get("type") == "agent_settled"]
    assert len(settled) == 1 and settled[0].get("aborted") is not True, settled
    provider_lines = [
        line for line in result.get("providerEvents", [])
        if "status=429" in line
    ]
    assert provider_lines, result.get("providerEvents")


async def test_provider_429_exhaustion_fails_honestly(make_harness):
    """C24 负分支：持续 429 → vendor 重试预算耗尽 → 诚实失败终态。

    锁定：auto_retry_start ×3（attempts 1..3）→ auto_retry_end(success=false)
    携带非空 finalError → agent_settled 恰一次（不挂死、不伪成功）→
    扩展 stderr 观测到 ≥3 次 status=429。治理侧（retry budget/no-progress）
    以这些权威证据推进——本测试钉住证据源本身。"""
    harness = make_harness(mode="always-429")
    result = harness.run_turn("429 exhaustion honest failure turn")
    events = _events(result)
    starts = [e for e in events if e.get("type") == "auto_retry_start"]
    assert len(starts) >= 3, [e.get("type") for e in events]
    ends = [e for e in events if e.get("type") == "auto_retry_end"]
    assert ends and ends[-1].get("success") is False, ends
    assert str(ends[-1].get("finalError") or ""), ends[-1]
    settled = [e for e in events if e.get("type") == "agent_settled"]
    assert len(settled) == 1, settled
    provider_lines = [
        line for line in result.get("providerEvents", [])
        if "status=429" in line
    ]
    assert len(provider_lines) >= 3, provider_lines


async def test_v170_broken_models_json_warns_and_does_not_misexecute(make_harness):
    """J1 / C25（ADR-0307，v1.7.0 #12523）：非法 models.json（contextWindow
    字符串）→ ① stderr 出现 `models.json error:` typed 警告（启动时机）；
    ② 警告**不致命**——进程存活、get_state 正常应答；③ **不误执行**——
    prompt 诚实失败（success=false + 非空 error），零 agent_settled、零
    工具执行（不拿幽灵模型跑 turn）。

    本测试即 v1.7.0 升级裁决证据：v1.6.1 上警告行不存在（仅裸 "No API key"
    类错误），v1.7.0 起根因可定位。
    """
    harness = make_harness(mode="tool-then-text")
    result = harness.run_turn(
        "broken models json typed warning turn", broken_models_json=True,
    )
    # ① typed 警告可达（stderr；多行消息首行含锚点前缀）。
    warnings = result.get("modelsJsonWarnings") or []
    assert any("models.json error" in w for w in warnings), result.get("stderrHead")
    # ② 进程存活：get_state 正常应答（warning ≠ fatal；vendor 仅 type:error
    #    才退出）。
    state = next(
        (r for r in result["lines"]
         if isinstance(r, dict) and r.get("type") == "response"
         and r.get("command") == "get_state"), None)
    assert state is not None and state.get("success") is True, state
    # ③ 不误执行：prompt 诚实失败，无 agent 事件、无工具执行。
    prompt_resp = next(
        (r for r in result["lines"]
         if isinstance(r, dict) and r.get("type") == "response"
         and r.get("command") == "prompt"), None)
    assert prompt_resp is not None and prompt_resp.get("success") is False, prompt_resp
    assert str(prompt_resp.get("error") or ""), prompt_resp
    events = _events(result)
    assert not [e for e in events if e.get("type") == "agent_settled"], events
    assert not [e for e in events if e.get("type") == "tool_execution_start"], events


async def test_v170_agent_dir_flag_resolves_profile_in_rpc_mode(make_harness):
    """C26（ADR-0307，v1.7.0 agent-dir-arg.ts）：`--agent-dir` 在 --mode rpc
    下与 PI_CODING_AGENT_DIR env 等效（flag 先于 mode 分发改写 env）。

    本车道**完全不设** PI_CODING_AGENT_DIR env：models.json/settings.json 只
    存在于 --agent-dir 指向的临时目录 —— 模型解析成功 + 整 turn settle 即
    证明 vendor 读的是旗标目录的 profile。宿主现状走 env 注入不受影响；
    本契约锁的是「flag 形态可用」这一上游事实，供未来宿主消费。
    """
    harness = make_harness(mode="tool-then-text")
    result = harness.run_turn(
        "agent dir flag rpc probe turn", agent_dir_flag=True,
    )
    assert not (result.get("modelsJsonWarnings") or []), result.get("stderrHead")
    state = next(
        (r for r in result["lines"]
         if isinstance(r, dict) and r.get("type") == "response"
         and r.get("command") == "get_state"), None)
    assert state is not None and state.get("success") is True, state
    model = ((state.get("data") or {}).get("model") or {})
    assert model.get("id") == "stub-model", model
    assert model.get("provider") == "webgis", model
    settled = [e for e in _events(result) if e.get("type") == "agent_settled"]
    assert len(settled) == 1 and settled[0].get("aborted") is not True, settled
    assert any(
        e.get("type") == "tool_execution_start" for e in _events(result)
    ), "flag-provided profile must drive a full tool round-trip"


async def test_v170_surface_exposes_no_image_generation_tools(harness):
    """WP4 / C30（ADR-307）：v1.7.0 codemode `models.generateImages()` 是
    沙箱全局（非注册工具，execute.ts:776-894）——GIS Agent 的 RPC 工具面
    **不得**出现任何图像生成工具；codemode 工具描述提及 models 全局是文档
    文本，不是新工具。

    真实 rpc-entry 实证（C26 车道同源证据）：toolsAdded = dump 投影工具
    （webgis_map_intent/webgis_cartography_status）+ 宿主常驻
    （webgis_execute）+ vendor 内置发现扩展（tool_search/codemode）——
    加性锁定：上游未来若把图像能力注册成工具，本车道立即红。
    """
    harness_obj = harness
    result = harness_obj.run_turn("surface purity probe turn")
    tool_names: set[str] = set()
    for row in result["lines"]:
        if not isinstance(row, dict):
            continue
        message = row.get("message")
        if isinstance(message, dict):
            for added in message.get("toolsAdded") or []:
                if isinstance(added, dict) and added.get("name"):
                    tool_names.add(added["name"])
    assert tool_names, "probe produced no toolsAdded evidence"
    assert tool_names <= {
        "webgis_map_intent", "webgis_cartography_status",
        "webgis_execute", "tool_search", "codemode",
    }, f"unexpected tools on GIS RPC surface: {sorted(tool_names)}"
    assert not any(
        "image" in name.lower() or "generate" in name.lower()
        for name in tool_names
    ), f"image-generation capability leaked onto GIS surface: {sorted(tool_names)}"
    # 负面维度二：事件流里不得出现任何图像工具执行。
    executed = {
        e.get("toolName") for e in _events(result)
        if e.get("type") == "tool_execution_start"
    }
    assert not any(
        name and ("image" in name.lower() or "generate" in name.lower())
        for name in executed
    ), executed


async def _real_stderr_typed_projection(tmp: Path, models_json: "str | None") -> dict:
    """真实 rpc-entry 的 stderr **字节** → 宿主真实 ``PiRpcClient._read_stderr``
    读循环 → ``typed_projection()``。

    单测里的投影用例喂的是手写行；本helper 让宿主投影吃真实 vendor 字节
    （review round 2 建议的 stderr 字节 golden）。``models_json=None`` 表示把
    models.json 建成**目录**（load_error 形态）。不带 --extension：只看 vendor
    自身的配置诊断，避免扩展噪声。
    """
    import subprocess as sp

    from app.services.chat.pi_rpc_client import PiRpcClient

    agent_dir = tmp / f"agentdir_{time.monotonic_ns()}"
    agent_dir.mkdir()
    target = agent_dir / "models.json"
    if models_json is None:
        target.mkdir()
    else:
        target.write_text(models_json, encoding="utf-8")
    env = {
        **os.environ,
        "PI_CODING_AGENT_DIR": str(agent_dir),
        "PI_SESSION_DIR": str(agent_dir / "sessions"),
        "PI_OFFLINE": "1", "PI_SKIP_VERSION_CHECK": "1",
    }
    proc = sp.Popen(
        ["node", str(_vendor_entry()), "--mode", "rpc", "--no-session",
         "--no-builtin-tools"],
        stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=sp.PIPE, env=env,  # 二进制管道（同生产）
    )
    client = PiRpcClient(pi_rpc_entry=tmp / "unused-entry.js")
    reader = asyncio.ensure_future(client._read_stderr(proc))
    try:
        # File 行紧跟锚点行（同一次 console.error）—— 它到齐即块完整。
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            block = client.stderr_diagnostics.typed_projection().get("models_config")
            if block and "File: <path>" in block["detail"]:
                break
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.3)  # 让紧随其后的诊断行（块终止行）也进环
    finally:
        proc.kill()
        proc.wait(timeout=10)
        await asyncio.wait_for(reader, 10)  # kill → EOF → 读循环自行退出
    return client.stderr_diagnostics.typed_projection()


async def test_v170_typed_projection_eats_real_vendor_stderr_bytes(tmp_path: Path):
    """C25 / review round 2：宿主 typed 投影吃**真实 vendor stderr 字节**
    （经真实读循环），四类配置失败各自的 category 与 detail 形态。

    - schema_invalid：typebox 条目按形态出面，路径出常量 ``File: <path>``；
    - parse_error：Node ``JSON.parse`` 报错内嵌 ~20 字符**源码片段**（实测可
      带出 models.json 字面值）—— 锚点行自由文本整体不出面，字面值零命中；
    - load_error：只出 errno token；
    - provider_composition：schema 合法但 compose 失败（自定义 provider 缺
      baseUrl）—— 只出 provider id token。
    四类都不得出现服务器绝对路径。availability_refresh 仅源码锚定，未在真实
    vendor 上复现，不在本车道内。
    """
    from app.services.chat.pi_rpc_client import MODELS_JSON_CATEGORIES

    def _assert_closed(proj: dict) -> None:
        """块外只剩计数；块里只有 category/severity/detail；服务器路径不出面。"""
        assert set(proj) == {"window_lines", "vendor_diagnostic_lines", "models_config"}
        assert set(proj["models_config"]) == {"category", "severity", "detail"}
        assert proj["models_config"]["category"] in MODELS_JSON_CATEGORIES
        assert str(tmp_path) not in json.dumps(proj)

    # 1) schema 非法（上游 #12523 的复现形状）
    proj = await _real_stderr_typed_projection(tmp_path, json.dumps({
        "providers": {"webgis": {
            "baseUrl": "http://127.0.0.1:9/v1", "api": "openai-completions",
            "apiKey": "$STUB_KEY",
            "models": [{"id": "stub-model", "name": "stub-model", "reasoning": False,
                        "contextWindow": "32000"}],
        }},
    }))
    block = proj["models_config"]
    assert block["category"] == "schema_invalid", block
    assert block["severity"] == "warning"
    assert block["detail"] == [
        "- providers.webgis.models.0.contextWindow: must be number",
        "File: <path>",
    ], block
    _assert_closed(proj)

    # 2) JSON 语法错紧挨字面密钥：片段不得穿过投影
    proj = await _real_stderr_typed_projection(
        tmp_path, '{"providers": {"webgis": {"apiKey":: "TOPSECRETVALUE1234567890"}}}',
    )
    block = proj["models_config"]
    assert block["category"] == "parse_error", block
    assert block["detail"][-1] == "File: <path>", block
    blob = json.dumps(proj, ensure_ascii=False)
    for leaked in ("TOPSECR", "TOPSECRETVALUE", "apiKey", "Unexpected token"):
        assert leaked not in blob, leaked
    _assert_closed(proj)

    # 3) models.json 不可读（建成目录 → EISDIR）
    proj = await _real_stderr_typed_projection(tmp_path, None)
    block = proj["models_config"]
    assert block["category"] == "load_error", block
    assert "errno EISDIR" in block["detail"], block
    assert block["detail"][-1] == "File: <path>", block
    _assert_closed(proj)

    # 4) provider 组合错：schema 合法但自定义 provider 缺 baseUrl（compose 失败）
    proj = await _real_stderr_typed_projection(tmp_path, json.dumps({
        "providers": {"webgis": {
            "api": "openai-completions", "apiKey": "$STUB_KEY",
            "models": [{"id": "stub-model", "name": "stub-model", "reasoning": False}],
        }},
    }))
    block = proj["models_config"]
    assert block["category"] == "provider_composition", block
    # 只出 provider id token；组合错的自由文本不出面
    assert block["detail"] == ["provider webgis"], block
    assert "baseUrl" not in json.dumps(proj)
    _assert_closed(proj)


async def test_graceful_stdin_eof_shutdown_and_adjacent_sigterm(harness):
    """A14 / vendor C14：stdin EOF → vendor 有序 shutdown（dispose 等清理），
    进程在窗口内**自行退出**（无需任何信号，exit code 0）；EOF 与 SIGTERM
    相邻到达（进程管理器常见形态）时，首信号不截断清理 —— 仍有序退出
    （SIGTERM 语义 exit code 143），绝不需要 SIGKILL 兜底。"""
    import subprocess as sp

    def _spawn() -> sp.Popen:
        agent_dir = harness.tmp / f"agentdir_{time.monotonic_ns()}"
        agent_dir.mkdir()
        (agent_dir / "models.json").write_text(json.dumps({
            "providers": {"webgis": {
                "baseUrl": f"http://127.0.0.1:{harness.stub_port}/v1",
                "api": "openai-completions", "apiKey": "$STUB_KEY",
                "compat": {"supportsDeveloperRole": False, "supportsReasoningEffort": False},
                "models": [{"id": "stub-model", "name": "stub-model", "reasoning": False}],
            }},
        }), encoding="utf-8")
        (agent_dir / "settings.json").write_text(json.dumps({
            "defaultProvider": "webgis", "defaultModel": "stub-model",
        }), encoding="utf-8")
        env = {
            **os.environ,
            "PI_CODING_AGENT_DIR": str(agent_dir),
            "PI_SESSION_DIR": str(agent_dir / "sessions"),
            "PI_OFFLINE": "1", "PI_SKIP_VERSION_CHECK": "1", "STUB_KEY": "k",
        }
        return sp.Popen(
            ["node", str(_vendor_entry()), "--mode", "rpc", "--no-session",
             "--no-builtin-tools"],
            stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE,
            env=env, text=True,
        )

    # Case 1: 纯 EOF —— 有序自行退出（零信号）。
    proc = _spawn()
    try:
        proc.stdin.write(json.dumps({"id": "r1", "type": "get_state"}) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        assert '"type":"response"' in line, f"no handshake response: {line[:200]!r}"
        t0 = time.monotonic()
        proc.stdin.close()
        rc = proc.wait(timeout=10)
        elapsed = time.monotonic() - t0
        assert rc == 0, f"orderly EOF shutdown must exit 0, got {rc}"
        assert elapsed < 8.0, f"shutdown took {elapsed:.2f}s — beyond the host window"
    finally:
        if proc.poll() is None:
            proc.kill()

    # Case 2: EOF + SIGTERM 相邻 —— 首信号不截断清理（vendor 语义），仍有序退出。
    proc2 = _spawn()
    try:
        proc2.stdin.write(json.dumps({"id": "r2", "type": "get_state"}) + "\n")
        proc2.stdin.flush()
        line = proc2.stdout.readline()
        assert '"type":"response"' in line, f"no handshake response: {line[:200]!r}"
        proc2.stdin.close()
        proc2.terminate()  # 立即跟随 —— 进程管理器常见形态
        rc2 = proc2.wait(timeout=10)
        # 有序终态二选一：0（EOF 清理先完成，信号落在退出后）或 143
        # （SIGTERM 中断清理，vendor 语义码）。关键不变量：不需要 SIGKILL、
        # 不悬挂 —— 首信号绝不触发 vendor 的"第二信号立即强退"路径。
        assert rc2 in (0, 143), f"orderly outcome expected, got {rc2}"
    finally:
        if proc2.poll() is None:
            proc2.kill()
