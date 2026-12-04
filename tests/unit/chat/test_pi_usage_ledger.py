"""ADR-0326 — pi.appendUsage() 用量记账单测（goal P5 WP3）。

覆盖：
1. 字段齐全 → ``usage_recorded`` 事实块贯穿 mapper / 进程台账 / 续作检查点
   / GET /chat/sessions/{id}/runtime 的 continuation.last_usage；
2. 字段缺席/非法（bool/负值/NaN/inf/缺 cost）→ ``usage_unknown`` 且缺席字段
   记 ``"unknown"``（绝不补 0 冒充事实）；
3. 失败不写假值：非 usage 条目/畸形事件 → 无事实、台账零累计、零 SSE；
4. 幂等重放不重复累计（同 entry id 去重；新 entry id 正常累计）；
5. runtime 块暴露最近用量；无记录时按能力态区分
   ``usage_recorder_unavailable``（vendor < v1.8.0）/ ``no_usage_observed``；
6. 扩展侧 usage_recorder.mjs 在无 appendUsage 的旧 vendor 上不抛错
   （能力探测；node 直驱桩 pi）。
"""
from __future__ import annotations

import contextlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services.chat.continuation_checkpoint import (
    load_continuation_checkpoint,
    observe_usage_event,
    refresh_after_settle,
)
from app.services.chat.pi_event_mapper import (
    build_usage_fact_block,
    map_event_to_sse,
)
from app.services.chat.pi_usage_ledger import (
    USAGE_STATUS_RECORDED,
    USAGE_STATUS_UNKNOWN,
    USAGE_STATUS_WORDS,
    ledger_for_session,
    observe_usage_event as ledger_observe,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SID = "sess-p5-wp3"

#: vendor v1.8.0 UsageEntry（usage-recorder.mjs 记账形状；cache_warm 同构）。
def _usage_event(entry_id="u-1", **overrides):
    entry = {
        "type": "usage",
        "id": entry_id,
        "parentId": "p-1",
        "timestamp": "2026-12-04T16:00:00.000Z",
        "kind": "cache_warm",
        "provider": "webgis-openai-completions",
        "model": "glm-5.3",
        "usage": {
            "input": 1200,
            "output": 340,
            "cacheRead": 800,
            "cacheWrite": 0,
            "totalTokens": 2340,
            "cost": {"input": 0.001, "output": 0.002, "cacheRead": 0.0,
                     "cacheWrite": 0.0, "total": 0.003},
        },
    }
    entry.update(overrides)
    return {"type": "entry_appended", "entry": entry}


@pytest.fixture(autouse=True)
def _reset_ledger_state():
    """进程内台账/能力缓存按用例隔离。"""
    import app.services.chat.pi_usage_ledger as ledger_mod

    ledger_mod._LEDGERS.clear()
    ledger_mod._USAGE_API_STATE_CACHE.clear()
    yield
    ledger_mod._LEDGERS.clear()
    ledger_mod._USAGE_API_STATE_CACHE.clear()


@pytest_asyncio.fixture
async def db_factory(tmp_path, monkeypatch):
    from app.core import database as db_mod
    from app.models.db_model import Base

    eng = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'wp3_usage.db'}",
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fac = async_sessionmaker(bind=eng, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _patched():
        async with fac() as db:
            yield db

    monkeypatch.setattr(db_mod, "async_db_session", _patched)
    yield fac
    await eng.dispose()


class _MemCheckpointStore:
    def __init__(self) -> None:
        self.refs: dict[tuple[str, str], dict] = {}
        self.aliases: dict[tuple[str, str], str] = {}
        self.writes = 0

    async def resolve_alias(self, sid: str, alias: str) -> str:
        return self.aliases.get((sid, alias), alias)

    async def store(self, sid: str, payload: dict, prefix: str = "") -> str:
        self.writes += 1
        ref = f"ref:{prefix}:{self.writes}"
        self.refs[(sid, ref)] = payload
        return ref

    async def set_alias(self, sid: str, ref: str, alias: str) -> None:
        self.aliases[(sid, alias)] = ref

    async def get(self, sid: str, ref: str):
        return self.refs.get((sid, ref))

    async def overwrite(self, sid: str, ref: str, payload: dict, **kw) -> bool:
        if (sid, ref) not in self.refs:
            return False
        self.refs[(sid, ref)] = payload
        return True


def _patch_checkpoint_authorities(monkeypatch):
    import app.services.chat.continuation_checkpoint as cc

    fake_store = _MemCheckpointStore()

    async def _no_plan(session_id, store=None):
        return None

    monkeypatch.setattr(cc, "_load_plan", _no_plan)
    monkeypatch.setattr(cc, "_default_store", lambda: fake_store)
    return fake_store


def _patch_runtime_bridge(monkeypatch):
    import app.agent_pi_bridge as bridge_mod

    class _StubRpc:
        async def request(self, cmd, data=None):
            return {"totalMessages": 2, "toolCalls": 0}

    class _StubBridge:
        _bound_gis_session_id = SID
        _active_turn_sid = None
        rpc = _StubRpc()

    async def _fake_bridge(session_id=None):
        return _StubBridge()

    monkeypatch.setattr(bridge_mod, "get_pi_bridge", _fake_bridge)


async def test_usage_all_fields_enter_mapper_ledger_checkpoint_runtime(
    db_factory, monkeypatch,
):
    """① 字段齐全 → usage_recorded 贯穿 mapper/台账/检查点/runtime。"""
    from app.api.routes.session_model_views import get_session_runtime

    _patch_checkpoint_authorities(monkeypatch)
    _patch_runtime_bridge(monkeypatch)
    event = _usage_event()

    # 1) mapper 纯事实块（闭合词表 + 有界字段）
    block = build_usage_fact_block(event)
    assert block is not None
    assert block["status"] == USAGE_STATUS_RECORDED
    assert block["kind"] == "cache_warm"
    assert block["provider"] == "webgis-openai-completions"
    assert block["model"] == "glm-5.3"
    assert block["input"] == 1200
    assert block["output"] == 340
    assert block["cache_read"] == 800
    assert block["cache_write"] == 0
    assert block["total_tokens"] == 2340
    assert block["cost_total"] == pytest.approx(0.003)
    assert block["entry_id"] == "u-1"
    assert block["recorded_at"] == "2026-12-04T16:00:00.000Z"

    # 2) 事件面：不入 SSE（用量是运营事实），台账入账
    sse = map_event_to_sse(event, SID)
    assert sse is None
    status = ledger_observe(SID, event)
    assert status == USAGE_STATUS_RECORDED
    snap = ledger_for_session(SID).snapshot()
    assert snap["available"] is True
    assert snap["usage_events_counted"] == 1
    assert snap["totals"]["total_tokens"] == 2340

    # 3) 检查点 usage 块 + settle 向前携带；单缝喂台账（review P1-1：
    # observe_usage_event 是唯一宿主挂点，双 drain 循环共用）
    await observe_usage_event(SID, "t-wp3-1", event)
    snap_seam = ledger_for_session(SID).snapshot()
    assert snap_seam["available"] is True, "observe_usage_event must feed the ledger"
    assert snap_seam["last_usage"]["entry_id"] == "u-1"
    # review P2-2：同 entry_id 重放不重复刷新（sequence/fingerprint 不漂移）
    await observe_usage_event(SID, "t-wp3-1", event)
    cp_once = await load_continuation_checkpoint(SID)
    seq_after_replay = cp_once["sequence"]
    await refresh_after_settle(SID, "t-wp3-1", source="settle")
    cp = await load_continuation_checkpoint(SID)
    assert cp is not None
    assert cp["usage"] == block
    assert cp["sequence"] == seq_after_replay + 1, "settle bump only — replay must not bump"

    # 4) runtime continuation.last_usage
    async with db_factory() as db:
        resp = await get_session_runtime(SID, _conv=None, db=db)
    last_usage = resp.model_dump()["continuation"]["last_usage"]
    assert last_usage["available"] is True
    assert last_usage["status"] == USAGE_STATUS_RECORDED
    assert last_usage["total_tokens"] == 2340
    assert last_usage["model"] == "glm-5.3"


async def test_usage_missing_or_invalid_fields_record_unknown(monkeypatch):
    """② 字段缺席/非法 → usage_unknown，缺席字段记 unknown（不编造）。"""
    _patch_checkpoint_authorities(monkeypatch)

    partial = _usage_event(entry_id="u-partial", usage={
        "input": 100,
        "output": True,           # bool 非法
        "cacheRead": -5,          # 负值非法
        "cacheWrite": float("inf"),
        "totalTokens": "many",
        # cost 整个缺席
    })
    block = build_usage_fact_block(partial)
    assert block is not None
    assert block["status"] == USAGE_STATUS_UNKNOWN
    assert block["input"] == 100
    for key in ("output", "cache_read", "cache_write", "total_tokens", "cost_total"):
        assert block[key] == "unknown"

    # usage 对象整体缺席 → 全 unknown（仍诚实收账，不丢事件）
    absent = _usage_event(entry_id="u-absent", usage=None)
    block2 = build_usage_fact_block(absent)
    assert block2["status"] == USAGE_STATUS_UNKNOWN
    assert block2["input"] == "unknown"
    assert block2["cost_total"] == "unknown"

    # NaN cost 拒收
    nan = _usage_event(entry_id="u-nan", usage={
        "input": 1, "output": 1, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 2,
        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0,
                 "total": float("nan")},
    })
    block3 = build_usage_fact_block(nan)
    assert block3["status"] == USAGE_STATUS_UNKNOWN
    assert block3["cost_total"] == "unknown"

    # 台账视角：unknown 事实入账但非法字段不进 totals
    assert ledger_observe(SID, partial) == USAGE_STATUS_UNKNOWN
    snap = ledger_for_session(SID).snapshot()
    assert snap["totals"]["input"] == 100
    assert snap["totals"]["total_tokens"] == 0  # unknown 不补 0 也 不累计假值

    # 检查点同样收 usage_unknown 事实
    await observe_usage_event(SID, "t-wp3-2", partial)
    cp = await load_continuation_checkpoint(SID)
    assert cp is not None
    assert cp["usage"]["status"] == USAGE_STATUS_UNKNOWN

    assert USAGE_STATUS_WORDS == {
        "usage_recorded", "usage_unknown", "usage_recorder_unavailable",
    }


async def test_usage_failure_writes_no_facts(monkeypatch):
    """③ 失败不写假值：非 usage 条目/畸形事件 → 无事实、台账零累计、零 SSE。"""
    _patch_checkpoint_authorities(monkeypatch)

    # 消息类 entry_appended（高频）→ None
    assert build_usage_fact_block({
        "type": "entry_appended", "entry": {"type": "message", "id": "m-1"},
    }) is None
    # 非 entry_appended 事件 → None
    assert build_usage_fact_block({"type": "agent_end", "messages": []}) is None
    # entry 缺席/形状怪异 → None（不崩）
    assert build_usage_fact_block({"type": "entry_appended"}) is None
    assert build_usage_fact_block({"type": "entry_appended", "entry": 42}) is None
    assert build_usage_fact_block("not-a-dict") is None

    # 台账：垃圾进 → 无事实、零累计
    assert ledger_observe(SID, {"type": "entry_appended"}) is None
    assert ledger_observe(SID, None) is None
    snap = ledger_for_session(SID).snapshot()
    assert snap["available"] is False
    assert snap["usage_events_counted"] == 0
    assert snap["totals"]["input"] == 0

    # 检查点：垃圾事件不刷新 usage 块
    await observe_usage_event(SID, "t-wp3-3", {"type": "entry_appended"})
    cp = await load_continuation_checkpoint(SID)
    assert cp is None or not cp.get("usage")


async def test_usage_idempotent_replay_no_double_count(monkeypatch):
    """④ 幂等重放：同 entry id 不重复累计；新 entry id 正常累计。"""
    e1 = _usage_event(entry_id="u-dup")
    assert ledger_observe(SID, e1) == USAGE_STATUS_RECORDED
    assert ledger_observe(SID, dict(e1)) == USAGE_STATUS_RECORDED  # 重放
    assert ledger_observe(SID, e1) == USAGE_STATUS_RECORDED        # 再重放
    snap = ledger_for_session(SID).snapshot()
    assert snap["usage_events_counted"] == 1
    assert snap["totals"]["input"] == 1200
    assert snap["totals"]["total_tokens"] == 2340

    e2 = _usage_event(entry_id="u-next", usage={
        "input": 10, "output": 20, "cacheRead": 0, "cacheWrite": 0,
        "totalTokens": 30,
        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0,
                 "total": 0.0},
    })
    assert ledger_observe(SID, e2) == USAGE_STATUS_RECORDED
    snap2 = ledger_for_session(SID).snapshot()
    assert snap2["usage_events_counted"] == 2
    assert snap2["totals"]["input"] == 1210
    assert snap2["totals"]["total_tokens"] == 2370
    # 最近用量被新条目替换
    assert snap2["last_usage"]["entry_id"] == "u-next"

    # 无 id 的条目不去重（诚实逐条入账），但也不崩
    e3 = _usage_event(entry_id="")
    assert ledger_observe(SID, e3) == USAGE_STATUS_RECORDED
    assert ledger_for_session(SID).snapshot()["usage_events_counted"] == 3


async def test_runtime_last_usage_states(db_factory, monkeypatch):
    """⑤ runtime 块三态：有量→暴露；无量+能力缺席→unavailable；无量+能力在→no_usage_observed。"""
    import app.services.chat.pi_usage_ledger as ledger_mod
    from app.api.routes.session_model_views import get_session_runtime

    _patch_checkpoint_authorities(monkeypatch)
    _patch_runtime_bridge(monkeypatch)

    # (a) 无任何用量 + vendor 无 appendUsage（< v1.8.0）→ usage_recorder_unavailable
    monkeypatch.setattr(
        ledger_mod, "vendor_usage_api_state", lambda: "unavailable",
    )
    async with db_factory() as db:
        resp = await get_session_runtime(SID, _conv=None, db=db)
    last = resp.model_dump()["continuation"]["last_usage"]
    assert last == {"available": False, "reason": "usage_recorder_unavailable"}

    # (b) 无任何用量 + vendor 支持 → no_usage_observed（不伪造空用量）
    monkeypatch.setattr(
        ledger_mod, "vendor_usage_api_state", lambda: "available",
    )
    async with db_factory() as db:
        resp = await get_session_runtime(SID, _conv=None, db=db)
    last = resp.model_dump()["continuation"]["last_usage"]
    assert last == {"available": False, "reason": "no_usage_observed"}

    # (c) 有用量 → 暴露最近一次（事实来自检查点 usage 块，与能力态补丁无关）
    await observe_usage_event(SID, "t-wp3-5", _usage_event(entry_id="u-rt"))
    async with db_factory() as db:
        resp = await get_session_runtime(SID, _conv=None, db=db)
    last = resp.model_dump()["continuation"]["last_usage"]
    assert last["available"] is True
    assert last["entry_id"] == "u-rt"


def _run_node(code: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["node", "--input-type=module", "-e", code],
        capture_output=True, timeout=30,
    )


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node on PATH")
def test_extension_recorder_no_throw_without_append_usage():
    """⑥ 能力探测：无 appendUsage 的旧 vendor 桩上 recordUsage 不抛错、
    返回 usage_recorder_unavailable；有 API 时记账一次且幂等。"""
    recorder = (REPO_ROOT / "app/extensions/webgis-tools/usage_recorder.mjs").as_uri()
    usage_json = json.dumps({
        "input": 1, "output": 1, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 2,
        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0},
    })
    code = f"""
import {{ recordUsage, setupUsageRecorder }} from "{recorder}";
const usage = {usage_json};
const calls = [];
const oldPi = {{}};  // v1.7.0：无 appendUsage 属性
if (setupUsageRecorder(oldPi).available !== false) throw new Error("probe wrong");
const s1 = recordUsage(oldPi, {{ usageKey: "k1", kind: "x", provider: "p", model: "m", usage }});
if (s1 !== "usage_recorder_unavailable") throw new Error("expected unavailable, got " + s1);
const s2 = recordUsage(oldPi, {{ usageKey: "k1", kind: "x", provider: "p", model: "m", usage }});
if (s2 !== "usage_recorder_unavailable") throw new Error("expected unavailable replay, got " + s2);

const newPi = {{ appendUsage: (r) => calls.push(r) }};
if (setupUsageRecorder(newPi).available !== true) throw new Error("probe wrong (new)");
const s3 = recordUsage(newPi, {{ usageKey: "k2", kind: "cache_warm", provider: "p", model: "m", usage }});
const s4 = recordUsage(newPi, {{ usageKey: "k2", kind: "cache_warm", provider: "p", model: "m", usage }});
if (s3 !== "usage_recorded" || s4 !== "usage_recorded") throw new Error("expected recorded");
if (calls.length !== 1) throw new Error("duplicate appendUsage: " + calls.length);
if (calls[0].kind !== "cache_warm" || calls[0].usage.totalTokens !== 2) throw new Error("bad shape");

// 畸形 usage 拒记（vendor 无校验，坏账宁可不入）
const s5 = recordUsage(newPi, {{ usageKey: "k3", kind: "x", provider: "p", model: "m",
  usage: {{ input: 1 }} }});
if (s5 !== "usage_unknown") throw new Error("expected unknown, got " + s5);
if (calls.length !== 1) throw new Error("malformed reached vendor");
// vendor 抛错（stale ctx）→ 降级不抛
const throwingPi = {{ appendUsage: () => {{ throw new Error("stale"); }} }};
const s6 = recordUsage(throwingPi, {{ usageKey: "k4", kind: "x", provider: "p", model: "m", usage }});
if (s6 !== "usage_recorder_unavailable") throw new Error("expected unavailable on throw");
console.log("OK");
"""
    assert usage_json  # usage 经 usage_json 注入 JS 作用域
    proc = _run_node(code)
    assert proc.returncode == 0, proc.stderr.decode()
    assert b"OK" in proc.stdout
