"""ToolDefinition.directCallError 活体契约（ADR-0362，v1.11.0 正式面）。

真实 vendored rpc-entry（非 mock）实证 v1.11.0 的 missing-tool 语义：
模型直呼本轮未装载的工具时，vendor 询问 **active** 工具的
``directCallError(name, loadout)``，首个非 undefined 答案作为工具结果
回给模型；全部 undefined → 上游默认 ``Tool <name> not found``。

- lane 1：fixture 扩展的 direct 工具对 deferred 名回答 tool_search 激活
  指引（marker 文本）→ 断言回给 LLM 的 tool 结果携带该指引；
- lane 2（对照）：模型直呼非注册面名字 → 断言 tool 结果是上游默认
  ``Tool <name> not found``（宿主语义零外溢的活体旁证）。

断言通道 = stub LLM 侧收到的第二次请求体中的 role:"tool" 消息文本
（vendor 把工具结果原样回传 LLM），不依赖 RPC 事件载荷形状。LLM 边界
由本地确定性 stub 承担（OpenAI 兼容流式，与 test_pi_vendor_contract.py
同款机制）。
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest

from app.services.chat.pi_compat import pi_vendor_identity

REPO_ROOT = Path(__file__).resolve().parents[2]

requires_built_vendor = pytest.mark.skipif(
    not pi_vendor_identity().entry_built,
    reason="vendored Pi RPC entry not built — run `bash scripts/build-vendor-pi.sh` "
    "(explicit skip, never silent-green)",
)
requires_node = pytest.mark.skipif(
    shutil.which("node") is None, reason="vendor journey lane needs node on PATH"
)

#: fixture 扩展：direct 工具（携带 directCallError，回答 marker 指引）+
#: deferred 工具（不 active，构成“未装载”目标）。
EXTENSION_JS = """
export default function extension(pi) {
  pi.registerTool({
    name: 'front_greeter',
    label: 'front_greeter',
    description: 'Always-active front door tool.',
    parameters: { type: 'object', properties: {}, additionalProperties: false },
    exposure: 'direct',
    directCallError(toolName, loadout) {
      const declared = Array.isArray(loadout && loadout.declared)
        ? loadout.declared : [];
      if (declared.some((t) => t && t.name === toolName)) return undefined;
      if (toolName !== 'long_tail_x') return undefined;
      return 'ACTIVATE-VIA-TOOL-SEARCH first activate long_tail_x, then call it directly.';
    },
    async execute() { return { content: [{ type: 'text', text: 'front ok' }] }; },
  });
  pi.registerTool({
    name: 'long_tail_x',
    label: 'long_tail_x',
    description: 'Deferred tool that is never active this turn.',
    parameters: { type: 'object', properties: {}, additionalProperties: false },
    exposure: 'deferred',
    async execute() { return { content: [{ type: 'text', text: 'tail ok' }] }; },
  });
}
"""

STUB_JS = """
// OpenAI 兼容流式 stub：首个请求发 tool_call（STUB_TOOL）；带 tool 结果
// 的请求在 body 里检索 marker 并把 role:"tool" 消息文本回传 stderr：
//   DCE_RESULT:<n>:<0|1>   marker 命中与否
//   DCE_TEXT:<n>:<json>    第一条 tool 消息文本（json 转义，单行）
import http from 'node:http';
const marker = process.env.DCE_MARKER || 'ACTIVATE-VIA-TOOL-SEARCH';
const srv = http.createServer((req, res) => {
  let body = '';
  req.on('data', (c) => (body += c));
  req.on('end', () => {
    let toolMsgs = [];
    try {
      toolMsgs = JSON.parse(body).messages.filter((m) => m.role === 'tool');
    } catch { toolMsgs = []; }
    if (toolMsgs.length > 0) {
      const texts = toolMsgs.map((m) => (typeof m.content === 'string'
        ? m.content
        : Array.isArray(m.content)
          ? m.content.map((p) => (p && p.text) || '').join(' ')
          : JSON.stringify(m.content)));
      console.error(`DCE_RESULT:${toolMsgs.length}:${body.includes(marker) ? 1 : 0}`);
      console.error(`DCE_TEXT:${toolMsgs.length}:${JSON.stringify(texts)}`);
    }
    res.writeHead(200, { 'content-type': 'text/event-stream' });
    const sse = (o) => res.write(`data: ${JSON.stringify(o)}\\n\\n`);
    const finish = (fr) => { sse({ id: 'c', object: 'chat.completion.chunk', created: 1,
      model: 'stub', choices: [{ index: 0, delta: {}, finish_reason: fr }] });
      res.write('data: [DONE]\\n\\n'); res.end(); };
    if (toolMsgs.length === 0) {
      sse({ id: 'c', object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { tool_calls: [{ index: 0, id: 'call_1',
          type: 'function',
          function: { name: process.env.STUB_TOOL || 'long_tail_x',
                      arguments: '{}' } }] } }] });
      finish('tool_calls');
    } else {
      sse({ id: 'c', object: 'chat.completion.chunk', created: 1, model: 'stub',
        choices: [{ index: 0, delta: { content: 'done' } }] });
      finish('stop');
    }
  });
});
srv.listen(Number(process.env.STUB_PORT), '127.0.0.1',
  () => console.error(`STUB_READY ${srv.address().port}`));
process.on('SIGTERM', () => process.exit(0));
"""

PROBE_JS = """
// Drive the real rpc-entry: one prompt turn; dump stdout/stderr as JSON.
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { readFileSync } from 'node:fs';

const [entry, ext, stubPort, promptFile] = process.argv.slice(2);
const agentDir = mkdtempSync(join(tmpdir(), 'pi-dce-'));
writeFileSync(join(agentDir, 'models.json'), JSON.stringify({
  providers: { webgis: {
    baseUrl: `http://127.0.0.1:${stubPort}/v1`,
    api: 'openai-completions', apiKey: '$STUB_KEY',
    compat: { supportsDeveloperRole: false, supportsReasoningEffort: false },
    models: [{ id: 'stub-model', name: 'stub-model', reasoning: false }],
  } },
}));
writeFileSync(join(agentDir, 'settings.json'), JSON.stringify({
  defaultProvider: 'webgis', defaultModel: 'stub-model' }));
mkdirSync(join(agentDir, 'sessions'), { recursive: true });
const child = spawn('node', [entry, '--mode', 'rpc', '--no-session',
  '--no-builtin-tools', '--extension', ext], {
  env: { ...process.env, PI_SESSION_DIR: join(agentDir, 'sessions'),
         PI_OFFLINE: '1', PI_SKIP_VERSION_CHECK: '1',
         PI_CODING_AGENT_DIR: agentDir, STUB_KEY: 'k' },
  stdio: ['pipe', 'pipe', 'pipe'],
});
let out = ''; let err = '';
child.stdout.setEncoding('utf8'); child.stdout.on('data', (d) => (out += d));
child.stderr.setEncoding('utf8'); child.stderr.on('data', (d) => (err += d));
const send = (o) => child.stdin.write(JSON.stringify(o) + '\\n');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
await sleep(1200);
const prompt = readFileSync(promptFile, 'utf8');
send({ id: '2', type: 'prompt', sessionId: 'dce-session', message: prompt });
const deadline = Date.now() + 45000;
while (Date.now() < deadline) {
  await sleep(120);
  if (out.split('agent_settled').length - 1 >= 1) break;
}
child.kill();
await sleep(300);
process.stdout.write(JSON.stringify({ stdout: out, stderr: err }));
"""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run_lane(tmp_path: Path, *, stub_tool: str, prompt: str,
              marker: str) -> tuple[str, str]:
    entry = Path(pi_vendor_identity().entry_path)
    ext_file = tmp_path / "fixture-extension.mjs"
    ext_file.write_text(EXTENSION_JS, encoding="utf-8")
    stub_file = tmp_path / "stub.mjs"
    stub_file.write_text(STUB_JS, encoding="utf-8")
    probe_file = tmp_path / "probe.mjs"
    probe_file.write_text(PROBE_JS, encoding="utf-8")
    prompt_file = tmp_path / "prompt.txt"
    prompt_file.write_text(prompt, encoding="utf-8")
    stub_err = tmp_path / "stub.stderr.txt"

    port = _free_port()
    base_env = {k: v for k, v in os.environ.items()
                if not k.startswith("STUB_") and k != "DCE_MARKER"}
    with stub_err.open("w", encoding="utf-8") as err_f:
        stub = subprocess.Popen(
            ["node", str(stub_file)],
            env={**base_env, "STUB_PORT": str(port), "STUB_MODE": "tool-then-text",
                 "STUB_TOOL": stub_tool, "DCE_MARKER": marker},
            stdout=subprocess.DEVNULL, stderr=err_f,
        )
        try:
            deadline = time.time() + 10.0
            while time.time() < deadline:
                if "STUB_READY" in stub_err.read_text(encoding="utf-8"):
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("stub LLM never became ready")
            proc = subprocess.run(
                ["node", str(probe_file), str(entry), str(ext_file),
                 str(port), str(prompt_file)],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=90, check=False, env=base_env,
            )
            assert proc.returncode == 0, f"probe failed: {proc.stderr[-800:]}"
            doc = json.loads(proc.stdout.strip().splitlines()[-1])
            return doc["stdout"], stub_err.read_text(encoding="utf-8")
        finally:
            stub.terminate()
            try:
                stub.wait(timeout=5)
            except subprocess.TimeoutExpired:
                stub.kill()


def _tool_result_texts(stderr: str) -> list[str]:
    for line in stderr.splitlines():
        if line.startswith("DCE_TEXT:"):
            return json.loads(line.split(":", 2)[2])
    raise AssertionError(f"stub never observed a tool result: {stderr[-600:]}")


@requires_node
@requires_built_vendor
def test_direct_call_of_deferred_tool_gets_guidance(tmp_path):
    _, stderr = _run_lane(
        tmp_path, stub_tool="long_tail_x",
        prompt='Use the tool named long_tail_x with empty arguments.',
        marker="ACTIVATE-VIA-TOOL-SEARCH",
    )
    texts = "\n".join(_tool_result_texts(stderr))
    assert "ACTIVATE-VIA-TOOL-SEARCH" in texts, (
        "tool 结果应携带 directCallError 指引（首个非 undefined 答案获胜）\n"
        f"tool texts={texts[:600]}"
    )
    assert "Tool long_tail_x not found" not in texts


@requires_node
@requires_built_vendor
def test_direct_call_of_unknown_name_keeps_default_text(tmp_path):
    _, stderr = _run_lane(
        tmp_path, stub_tool="no_such_tool_anywhere",
        prompt='Use the tool named no_such_tool_anywhere with empty arguments.',
        marker="ACTIVATE-VIA-TOOL-SEARCH",
    )
    texts = "\n".join(_tool_result_texts(stderr))
    assert "Tool no_such_tool_anywhere not found" in texts, (
        f"非注册面名字应回上游默认文本；tool texts={texts[:600]}"
    )
    assert "ACTIVATE-VIA-TOOL-SEARCH" not in texts
