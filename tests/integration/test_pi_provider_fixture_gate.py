"""WP1/WP2（GOAL-20261127-01）：可控 provider fixture 驱动真实 vendored RPC。

任务书 WP1 验收语料的 fixture 门：mock HTTP provider（真实 HTTP，不 mock
dispatch）× 真实 v1.6.1 rpc-entry，产出 **route/attempt/usage 证据链对照**：

- F1 恢复链：429×2 → vendor auto-retry → 恢复成功 —— 结构化 provider-obs
  行 ×2（精确 status/retry_after）+ auto_retry 事件链 + message_end usage
  事实 + 宿主消费链（parse → 桥 → 健康表 rate_limit 位）逐环可核；
- F2 耗尽链：持续 429 → 重试预算耗尽的诚实失败 —— obs ×≥3 + finalError +
  健康表连续失败计数（cooldown 开启 → 下次路由自动规避的证据源）。

与既有 vendor contract 车道的关系：本文件**不重复**断言 wire 形状（那里
已锁 auto_retry/agent_settled 语义），只新增「结构化观测 → 路由健康权威」
的消费闭环证据（WP2 增量），并按任务书要求把 route-receipt/usage/重试链
证据对照落成机器可读报告（pytest -s 复核）。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest


def _load_contract_module():
    path = Path(__file__).parent / "test_pi_vendor_contract.py"
    spec = importlib.util.spec_from_file_location("_pi_provider_fixture_mod", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_C = _load_contract_module()
pytestmark = [
    _C.pytest.mark.heavy,
    _C.pytest.mark.skipif(bool(_C._needs_build()), reason=_C._needs_build() or "vendor built"),
]


@pytest.fixture()
def make_harness(tmp_path):
    """与 vendor contract 车道同款 harness 工厂（stub 环境须在 boot 前注入）。"""
    made = []

    def _make(**kwargs):
        h = _C._VendorHarness(0, tmp_path, **kwargs)  # 0 = OS 分配端口
        h.start_stub()
        made.append(h)
        return h

    try:
        yield _make
    finally:
        for h in made:
            h.stop_stub()


def _parse_obs_lines(provider_events):
    """stderr 行 → 结构化观测（宿主 parse_provider_observation 同款纯函数）。"""
    from app.services.chat.pi_rpc_client import parse_provider_observation

    parsed = []
    for line in provider_events or []:
        obs = parse_provider_observation(line)
        if obs is not None:
            parsed.append(obs)
    return parsed


def _extract_usage_fact(events):
    """message_end 事件 → 宿主账本记账事实（usage 链证据）。"""
    from app.services.chat.model_runtime.usage_ledger import extract_usage_fact

    facts = []
    for event in events:
        fact = extract_usage_fact(event)
        if fact is not None:
            facts.append(fact)
    return facts


def test_provider_fixture_recovery_chain(make_harness):
    """F1：429×2 → 重试恢复 —— 观测/事件/usage/健康四链对照（真实 RPC）。"""
    from app.services.chat.model_runtime.health import get_llm_provider_health
    from app.services.chat.model_runtime.provider import classify_status_failure

    harness = make_harness(mode="provider-fail-then-succeed")
    result = harness.run_turn("fixture recovery chain turn")
    events = _C._events(result)

    # 链1：结构化 provider-obs（每 attempt 精确信号）
    obs = _parse_obs_lines(result.get("providerEvents"))
    assert [o["status"] for o in obs] == [429, 429], obs
    assert all(o["retry_after"] is not None for o in obs), obs

    # 链2：auto_retry 事件链（结构化兜底通道）
    starts = [e for e in events if e.get("type") == "auto_retry_start"]
    assert [s.get("attempt") for s in starts] == [1, 2], starts
    ends = [e for e in events if e.get("type") == "auto_retry_end"]
    assert len(ends) == 1 and ends[0].get("success") is True, ends
    settled = [e for e in events if e.get("type") == "agent_settled"]
    assert len(settled) == 1 and settled[0].get("aborted") is not True, settled

    # 链3：usage 事实（message_end → 账本提炼，assistant 主链一次）
    facts = _extract_usage_fact(events)
    assistant_facts = [f for f in facts if f.kind == "assistant"]
    assert assistant_facts, [f.kind for f in facts]
    assert all(f.model for f in assistant_facts), assistant_facts

    # 链4：宿主消费闭环（桥侧 _on_provider_observation 同语义）→ 健康表
    health = get_llm_provider_health()
    health.reset()
    try:
        model = assistant_facts[0].model or ""
        provider = assistant_facts[0].provider or "webgis"
        for o in obs:
            failure = classify_status_failure(o["status"])
            health.record_failure(provider, model, kind=failure.value)
        snap = health.snapshot()
        key = f"{provider}/{model}"
        assert key in snap, snap
        assert snap[key]["rate_limited_recently"] is True, snap[key]
        assert snap[key]["total_failure"] == 2, snap[key]
    finally:
        health.reset()

    report = {
        "chain_obs": obs,
        "chain_retry": {"starts": len(starts), "end_success": ends[0].get("success")},
        "chain_usage": {
            "model": assistant_facts[0].model,
            "input": assistant_facts[0].usage.get("input"),
            "output": assistant_facts[0].usage.get("output"),
            "cost_source": (
                "provider" if assistant_facts[0].cost_from_provider
                else ("estimated" if assistant_facts[0].cost_total_micro_usd is not None else "unknown")
            ),
        },
        "chain_health": {"rate_limited_recently": True, "total_failure": 2},
    }
    print("FIXTURE_REPORT " + json.dumps(report, ensure_ascii=False, sort_keys=True))


def test_provider_fixture_exhaustion_chain(make_harness):
    """F2：持续 429 → 重试预算耗尽 → 诚实失败 + 健康表冷却证据。"""
    from app.services.chat.model_runtime.health import get_llm_provider_health
    from app.services.chat.model_runtime.provider import classify_status_failure

    harness = make_harness(mode="always-429")
    result = harness.run_turn("fixture exhaustion chain turn")
    events = _C._events(result)

    obs = _parse_obs_lines(result.get("providerEvents"))
    assert len(obs) >= 3, obs
    assert all(o["status"] == 429 for o in obs), obs

    ends = [e for e in events if e.get("type") == "auto_retry_end"]
    assert ends and ends[-1].get("success") is False, ends
    assert str(ends[-1].get("finalError") or ""), ends[-1]
    settled = [e for e in events if e.get("type") == "agent_settled"]
    assert len(settled) == 1, settled

    # 健康表：连续 429 → 退避计数达阈值 → 冷却开启（下次路由规避的证据源）
    health = get_llm_provider_health()
    health.reset()
    try:
        for o in obs:
            failure = classify_status_failure(o["status"])
            health.record_failure("webgis", "m-fixture", kind=failure.value)
        snap = health.snapshot()["webgis/m-fixture"]
        assert snap["total_failure"] >= 3
        assert snap["rate_limited_recently"] is True
        assert snap["available"] is False, snap  # 冷却开启
        assert snap["cooldown_remaining_s"] > 0, snap
    finally:
        health.reset()

    # 耗尽分支的 message_end 是诚实失败面：stop_reason='error'、金额 unknown
    # （vendor usage 零值不被宿主冒充为「确认免费」—— M29 语义）。
    facts = [f for f in _extract_usage_fact(events) if f.kind == "assistant"]
    assert all(f.stop_reason == "error" for f in facts), facts
    assert all(f.cost_total_micro_usd is None and f.cost_from_provider is not True
               for f in facts), facts


def test_provider_fixture_500_matrix(make_harness):
    """F3：5xx → classify=provider_unavailable → 健康表退避计数（可重试类）。"""
    from app.services.chat.model_runtime.health import get_llm_provider_health
    from app.services.chat.model_runtime.provider import classify_status_failure

    harness = make_harness(mode="always-500")
    result = harness.run_turn("fixture 500 matrix turn")
    events = _C._events(result)

    obs = _parse_obs_lines(result.get("providerEvents"))
    assert obs and all(o["status"] == 500 for o in obs), obs
    settled = [e for e in events if e.get("type") == "agent_settled"]
    assert len(settled) == 1, settled  # 恰一次终态（不挂死）

    health = get_llm_provider_health()
    health.reset()
    try:
        for o in obs:
            failure = classify_status_failure(o["status"])
            assert failure.value == "provider_unavailable", failure
            health.record_failure("webgis", "m-fixture", kind=failure.value)
        snap = health.snapshot()["webgis/m-fixture"]
        assert snap["consecutive_failures"] == len(obs)  # 5xx 进退避计数
        assert snap["last_failure_kind"] == "provider_unavailable"
    finally:
        health.reset()


def test_provider_fixture_401_no_blind_retry_signal(make_harness):
    """F4：401 —— 观测面如实记录（宿主 classify=auth_failure；GOAL-20261128-01
    WP3 起 typed，此前落 unknown）；turn 恰一次终态。重试策略权在 vendor
    （不盲重试的语义由 vendor 决定），宿主只保证信号不丢、不伪造成功。"""
    from app.services.chat.model_runtime.health import get_llm_provider_health
    from app.services.chat.model_runtime.provider import classify_status_failure

    harness = make_harness(mode="always-401")
    result = harness.run_turn("fixture 401 matrix turn")
    events = _C._events(result)

    obs = _parse_obs_lines(result.get("providerEvents"))
    assert obs and all(o["status"] == 401 for o in obs), obs
    settled = [e for e in events if e.get("type") == "agent_settled"]
    assert len(settled) == 1, settled
    # 401 无 usage 冒充：assistant message_end（若在）必须 stop_reason=error
    facts = [f for f in _extract_usage_fact(events) if f.kind == "assistant"]
    assert all(f.stop_reason == "error" for f in facts), facts

    health = get_llm_provider_health()
    health.reset()
    try:
        failure = classify_status_failure(401)
        assert failure.value == "auth_failure"  # 认证失败（与配置无效/模型不存在可区分）
        health.record_failure("webgis", "m-fixture", kind=failure.value)
        snap = health.snapshot()["webgis/m-fixture"]
        assert snap["last_failure_kind"] == "auth_failure"
        assert snap["rate_limited_recently"] is False
    finally:
        health.reset()


def test_provider_fixture_stream_cut(make_harness):
    """F5：流中断 → turn 诚实终态（不伪成功）；事件流恰一次 settled。"""
    harness = make_harness(mode="stream-cut")
    result = harness.run_turn("fixture stream cut turn")
    events = _C._events(result)
    settled = [e for e in events if e.get("type") == "agent_settled"]
    assert len(settled) == 1, settled  # 恰一次终态（恢复/失败由 vendor 判定）
    # 恢复成功 → auto_retry_end success；未恢复 → success=false finalError。
    # 两种都合法；锁定「不挂死、不伪造」：
    ends = [e for e in events if e.get("type") == "auto_retry_end"]
    if ends:
        assert isinstance(ends[-1].get("success"), bool), ends[-1]


# ── F4（ADR-0335 WP5）：totalFromProvider 经真实 vendor 序列化的端到端 ────────

_APPEND_PROBE_JS = r"""
// Boot-only probe: real rpc-entry + a tiny probe extension that calls
// pi.appendUsage twice (billed / catalog) on session start — NO LLM call.
// Collect stdout JSON events for a bounded window and report the
// entry_appended usage entries plus every [append-probe] stderr line.
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [entry, webgisExt, probeExtDir, dump] = process.argv.slice(2);
const agentDir = mkdtempSync(join(tmpdir(), 'pi-append-'));
mkdirSync(probeExtDir, { recursive: true });
writeFileSync(join(probeExtDir, 'index.mjs'), `
export default function extension(pi) {
  let done = false;
  let attempts = 0;
  const fire = () => {
    if (done) return;
    if (typeof pi.appendUsage !== "function") {
      console.error("[append-probe] appendUsage unavailable");
      return;
    }
    attempts += 1;
    try {
      pi.appendUsage({ kind: "probe_billed", provider: "webgis", model: "stub-model",
        usage: { input: 10, output: 5, cacheRead: 0, cacheWrite: 0, totalTokens: 15,
          cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0.001,
                  totalFromProvider: true } },
        note: "billed" });
      pi.appendUsage({ kind: "probe_catalog", provider: "webgis", model: "stub-model",
        usage: { input: 7, output: 3, cacheRead: 0, cacheWrite: 0, totalTokens: 10,
          cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0.002 } },
        note: "catalog" });
      pi.appendUsage({ kind: "probe_malformed", provider: "webgis", model: "stub-model",
        usage: { input: 4, output: 1, cacheRead: 0, cacheWrite: 0, totalTokens: 5,
          cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0.007,
                  totalFromProvider: "true" } },
        note: "malformed" });
      done = true;
      console.error("[append-probe] appended ok");
    } catch (e) {
      if (attempts < 20) setTimeout(fire, 400);
      else console.error("[append-probe] append failed: " + (e?.message ?? e));
    }
  };
  if (typeof pi.on === "function") { try { pi.on("session_start", fire); } catch {} }
  setTimeout(fire, 600);
}
`);
writeFileSync(join(agentDir, 'models.json'), JSON.stringify({
  providers: { webgis: {
    baseUrl: 'http://127.0.0.1:9/v1',
    api: 'openai-completions', apiKey: '$STUB_KEY',
    compat: { supportsDeveloperRole: false, supportsReasoningEffort: false },
    models: [{ id: 'stub-model', name: 'stub-model', reasoning: false }],
  } },
}));
writeFileSync(join(agentDir, 'settings.json'), JSON.stringify({
  defaultProvider: 'webgis', defaultModel: 'stub-model' }));
const spawnArgv = [entry, '--mode', 'rpc', '--no-session', '--no-builtin-tools',
  '--extension', webgisExt, '--extension', probeExtDir];
const spawnEnv = { ...process.env,
  PI_SESSION_DIR: join(agentDir, 'sessions'), PI_OFFLINE: '1',
  PI_SKIP_VERSION_CHECK: '1', WEBGIS_NATIVE_TOOLS_PATH: dump,
  WEBGIS_API_BASE: 'http://127.0.0.1:9',
  WEBGIS_BRIDGE_SECRET: 'contract-secret', STUB_KEY: 'k',
  PI_CODING_AGENT_DIR: agentDir };
const child = spawn('node', spawnArgv, { env: spawnEnv,
  stdio: ['pipe', 'pipe', 'pipe'] });
let out = ''; let err = '';
child.stdout.setEncoding('utf8'); child.stdout.on('data', (d) => (out += d));
child.stderr.setEncoding('utf8'); child.stderr.on('data', (d) => (err += d));
const deadline = Date.now() + 20000;
while (Date.now() < deadline) {
  await new Promise((r) => setTimeout(r, 150));
  if (err.includes('[append-probe] appended ok')) break;
}
child.kill('SIGTERM');
const events = out.split('\n').map((l) => {
  try { return JSON.parse(l); } catch { return null; }
}).filter((e) => e && e.type === 'entry_appended' && e.entry?.type === 'usage');
const payload = { events,
  probeLines: err.split('\n').filter((line) => line.includes('[append-probe]')) };
console.error('RESULT=' + JSON.stringify(payload));
"""


def test_provider_fixture_appendusage_totalfromprovider(tmp_path):
    """F4（ADR-0335 WP5，fixture ≥2 之一：携带）：真实 rpc-entry —— 探针扩展
    经 ``pi.appendUsage`` 记带 ``cost.totalFromProvider=true`` 的 usage →
    vendor UsageEntry 序列化**原样保留**（session-manager appendUsage 按引用
    存储）→ entry_appended 事件 → 宿主 ``build_usage_fact_block`` 提取
    ``cost_from_provider=True`` 且台账入 provider 桶（cost_source=provider
    精确成本链路全通）。"""
    entry = _C._vendor_entry()
    assert entry is not None, "vendor entry must be built"
    probe_js = tmp_path / "probe_append.mjs"
    probe_js.write_text(_APPEND_PROBE_JS, encoding="utf-8")
    dump = tmp_path / "native-tools.json"
    dump.write_text(json.dumps(_C.CONTRACT_DUMP), encoding="utf-8")
    import subprocess
    res = subprocess.run(
        ["node", str(probe_js), str(entry), str(_C.EXTENSION_PATH),
         str(tmp_path / "append-probe-ext"), str(dump)],
        capture_output=True, text=True, timeout=60, check=False,
    )
    payload = None
    for line in reversed(res.stderr.splitlines()):
        if line.startswith("RESULT="):
            payload = json.loads(line[len("RESULT="):])
            break
    assert payload is not None, f"probe produced no RESULT: rc={res.returncode} err={res.stderr[:600]}"
    assert any("appended ok" in line for line in payload["probeLines"]), payload["probeLines"]

    from app.services.chat.pi_event_mapper import build_usage_fact_block
    from app.services.chat.pi_usage_ledger import ledger_for_session

    facts = {}
    for event in payload["events"]:
        fact = build_usage_fact_block(event)
        assert fact is not None, event
        facts[str(fact.get("kind"))] = fact
    assert set(facts) == {"probe_billed", "probe_catalog", "probe_malformed"}, facts.keys()
    billed = facts["probe_billed"]
    catalog = facts["probe_catalog"]
    malformed = facts["probe_malformed"]
    # 携带 totalFromProvider=true → 精确成本（provider 桶）。
    assert billed["cost_from_provider"] is True, billed
    assert billed["cost_total"] == 0.001
    # 未携带（fixture 之二在同一探针内）→ 目录价 estimated（None = 非供应商报价）。
    assert catalog["cost_from_provider"] is None, catalog
    assert catalog["cost_total"] == 0.002
    # 畸形（fixture 之三：字符串 "true"）→ vendor appendUsage 按引用存储原样
    # 保留（无形状校验），宿主严判 isinstance(bool) → None → estimated（绝不
    # 把非布尔真值当供应商报价）。
    assert malformed["cost_from_provider"] is None, malformed
    assert malformed["cost_total"] == 0.007
    # 台账合流：provider 1 + estimated 2，金额精确累计（1000 + 2000 + 7000 micro-USD）。
    ledger = ledger_for_session("fixture-append-probe")
    assert ledger.observe(billed) == "usage_recorded"
    assert ledger.observe(catalog) == "usage_recorded"
    assert ledger.observe(malformed) == "usage_recorded"
    snap = ledger.snapshot()
    assert snap["cost_entries"] == {"provider": 1, "estimated": 2, "unknown": 0}
    assert snap["cost_total_micro_usd"] == 10000
