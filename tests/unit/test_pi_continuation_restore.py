"""ADR-0335 WP3 — 会话 fork/tree 恢复加载 Checkpoint 接缝单测。

CONTEXT.md:533「A future Pi fork/tree restore loads a Checkpoint」的宿主侧
接缝（``restore_continuation``）：恢复时若存在续作 Checkpoint → 加载并
revalidate（unchanged → resumed / rebind_required → requires_replan 披露 /
stale 按既有口径）；store 故障与未知版本 → blocked + reason_code 透传；
vendor 协议侧 tree 恢复不可用是**事实披露**
（``tree_restore_unsupported``，锚点 = worker spawn ``--no-session``，
pi_rpc_client.VENDOR_RPC_BASE_FLAGS —— RPC 协议有 fork/get_tree 命令面但
vendor 无可恢复会话态，不得伪造恢复）。

所有权纪律：target 不静默继承 source 的 alias（``alias_inherited=False``）
—— 恢复后 target 检查点缺席，首次 settle 由 refresh_after_settle 从
sequence=1 重建（对照 recovery_ledger「恢复不重获完整预算」先例）。
"""
from __future__ import annotations

import pytest

from app.services.chat.continuation_checkpoint import (
    CHECKPOINT_ALIAS,
    CHECKPOINT_SCHEMA,
    RESTORE_OUTCOMES,
    TREE_RESTORE_UNSUPPORTED,
    build_continuation_checkpoint,
    continuation_restore_residuals,
    load_continuation_checkpoint,
    restore_continuation,
    save_continuation_checkpoint,
)
from app.services.data_ingest.pipeline import compute_payload_fingerprint

SOURCE = "sess-src"
TARGET = "sess-target"

MAPSPEC_REV_12 = {
    "revision": 12,
    "layers": [{"id": "l-a", "layout": {"visibility": "visible"}}],
    "workbench": {"lockedLayerIds": ["l-a"]},
    "sources": {"src-1": {"refId": "ref-live"}},
}
MAPSPEC_REV_13 = {
    "revision": 13,
    "layers": [
        {"id": "l-a", "layout": {"visibility": "visible"}},
        {"id": "l-user-added", "layout": {"visibility": "visible"}},
    ],
    "workbench": {"lockedLayerIds": ["l-a"]},
    "sources": {"src-1": {"refId": "ref-live"}},
}


class _FakeStore:
    """session store + alias 替身（同 test_pi_continuation_revalidation 口径）。"""

    def __init__(self):
        self.content: dict[str, object] = {}
        self.checkpoints: dict = {}
        self.aliases: dict = {}
        self.writes = 0

    async def resolve_alias(self, sid, alias):
        return self.aliases.get((sid, alias), alias)

    async def store(self, sid, payload, prefix=""):
        self.writes += 1
        ref = f"ref:cp:{self.writes}"
        self.checkpoints[(sid, ref)] = payload
        return ref

    async def set_alias(self, sid, ref, alias):
        self.aliases[(sid, alias)] = ref

    async def get(self, sid, ref):
        if ref.startswith("ref:cp:"):
            return self.checkpoints.get((sid, ref))
        return self.content.get(ref)

    async def overwrite(self, sid, ref, payload, **kw):
        if (sid, ref) not in self.checkpoints:
            return False
        self.checkpoints[(sid, ref)] = payload
        return True

    def has(self, sid, ref):
        return ref in self.content


class _ExplodingStore(_FakeStore):
    """get 即抛的 store 替身（store 故障 → blocked/store_unavailable）。"""

    async def get(self, sid, ref):
        raise RuntimeError("session store down")


def _patch_plan(monkeypatch, plan):
    async def _fake_load(session_id, store=None):
        return plan if session_id == SOURCE else None

    monkeypatch.setattr(
        "app.services.chat.continuation_checkpoint._load_plan", _fake_load)


def _patch_mapspec(monkeypatch, mapspec):
    from app.services.mapspec.store import mapspec_store_instance

    async def _fake_get(sid, state_hint=None):
        return mapspec if sid == SOURCE else None

    monkeypatch.setattr(mapspec_store_instance, "get_mapspec", _fake_get)


def _patch_facts(monkeypatch, *, refs=(), jobs=()):
    import app.services.chat.continuation_checkpoint as cc

    async def _fake_durable(session_id, refs_arg=None):
        return {"refs": list(refs), "budget": {}}

    async def _fake_summary(session_id):
        return {
            "invalid_source_refs": [],
            "durable_jobs": list(jobs),
            "user_constraints": {},
        }

    monkeypatch.setattr(cc, "_durable_facts", _fake_durable)
    monkeypatch.setattr(cc, "_summary_facts", _fake_summary)


def _patch_session_data(monkeypatch, store):
    """session_data_manager 的 has/get 替身 → 委托 fake store 内容面
    （ref liveness 判定面；缺席则真实 manager 判 unknown = 漂移）。"""
    from app.services.session_data import session_data_manager

    def _has(sid, ref):
        return sid == SOURCE and store.has(sid, ref)

    async def _get(sid, ref):
        if sid != SOURCE:
            return None
        return await store.get(sid, ref)

    monkeypatch.setattr(session_data_manager, "has", _has, raising=False)
    monkeypatch.setattr(session_data_manager, "get", _get, raising=False)


async def _seed_checkpoint(monkeypatch, store, *, steps=(),
                           mapspec=MAPSPEC_REV_12, refs=()):
    from app.services.session_plan import SessionPlan

    plan = SessionPlan(envelope_id=f"env-{SOURCE}", session_id=SOURCE,
                       user_goal="密度图", steps=list(steps))
    _patch_plan(monkeypatch, plan)
    _patch_mapspec(monkeypatch, mapspec)
    _patch_facts(monkeypatch, refs=refs)
    cp = await build_continuation_checkpoint(SOURCE, store=store)
    assert cp["schema"] == CHECKPOINT_SCHEMA
    await save_continuation_checkpoint(SOURCE, cp, store=store)
    return cp


@pytest.mark.asyncio
async def test_restore_without_checkpoint_is_honest_absent(monkeypatch):
    """用例 1：source 无检查点 → typed ``absent``（恢复照走、如实空位、
    不伪造计划；vendor_tree 事实披露仍在场）。"""
    store = _FakeStore()
    _patch_plan(monkeypatch, None)
    _patch_mapspec(monkeypatch, MAPSPEC_REV_12)
    _patch_facts(monkeypatch)
    out = await restore_continuation(TARGET, SOURCE, store=store)
    assert out["restore"] == "absent"
    assert out["checkpoint_found"] is False
    assert out["vendor_tree"]["supported"] is False
    assert out["vendor_tree"]["reason_code"] == TREE_RESTORE_UNSUPPORTED
    # ADR-0337 WP3：三入口接线后 wired 翻转（entries 单一事实源披露）。
    assert out["host_fork_entry"]["wired"] is True
    assert len(out["host_fork_entry"]["entries"]) == 3
    assert out["restore"] in RESTORE_OUTCOMES


@pytest.mark.asyncio
async def test_restore_unchanged_resumes(monkeypatch):
    """用例 2：无漂移 → ``resumed``（verdict=unchanged、plan.resumable 即
    续作建议；alias 不继承 —— target 侧检查点缺席）。"""
    store = _FakeStore()
    fp = compute_payload_fingerprint({"rows": 42})
    store.content["ref-ok"] = {"rows": 42}
    await _seed_checkpoint(monkeypatch, store,
                           steps=({"id": "s-2", "kind": "analysis"},),
                           refs=[{"ref": "ref-ok", "fingerprint": fp[:32]}])
    _patch_session_data(monkeypatch, store)
    out = await restore_continuation(TARGET, SOURCE, store=store)
    assert out["restore"] == "resumed"
    assert out["checkpoint_found"] is True
    assert out["verdict"] == "unchanged"
    assert out["map_verdict"] == "unchanged"
    assert out["ref_verdicts"]["ref-ok"] == "unchanged"
    assert out["plan"]["resumable"], out["plan"]
    assert out["alias_inherited"] is False and out["alias_note"]
    # 所有权纪律：target 侧 alias 未被写入 —— target 检查点缺席。
    assert await load_continuation_checkpoint(TARGET, store=store) is None


@pytest.mark.asyncio
async def test_restore_map_drift_requires_replan(monkeypatch):
    """用例 3：mapspec revision 漂移（12→13）→ ``requires_replan`` 披露
    （map_verdict=rebind_required、plan.requires_replan 全量 pending）。"""
    store = _FakeStore()
    await _seed_checkpoint(monkeypatch, store,
                           steps=({"id": "s-3", "kind": "analysis"},),
                           mapspec=MAPSPEC_REV_12)
    # 检查点之后用户加了图层（revision 漂移）。
    _patch_mapspec(monkeypatch, MAPSPEC_REV_13)
    _patch_session_data(monkeypatch, store)
    out = await restore_continuation(TARGET, SOURCE, store=store)
    assert out["restore"] == "requires_replan"
    assert out["map_verdict"] == "rebind_required"
    assert "revision drifted" in str(out["map_verdict_reason"])
    assert out["plan"]["resumable"] == []
    assert [p["step_id"] for p in out["plan"]["requires_replan"]] == ["s-3"]


@pytest.mark.asyncio
async def test_restore_ref_drift_rebind_disclosure(monkeypatch):
    """用例 4：ref 指纹漂移 → ref_verdicts 披露 rebind_required，整体
    requires_replan；未漂移 ref 保持 unchanged（逐项 verdict 可核）。"""
    store = _FakeStore()
    fp_ok = compute_payload_fingerprint({"rows": 1})
    fp_drift = compute_payload_fingerprint({"rows": 999})
    store.content["ref-ok"] = {"rows": 1}
    store.content["ref-drift"] = {"rows": 1}
    await _seed_checkpoint(monkeypatch, store, refs=[
        {"ref": "ref-ok", "fingerprint": fp_ok[:32]},
        {"ref": "ref-drift", "fingerprint": fp_drift[:32]},
    ])
    store.content["ref-drift"] = {"rows": 2}  # 检查点之后内容被改写
    _patch_session_data(monkeypatch, store)
    out = await restore_continuation(TARGET, SOURCE, store=store)
    assert out["restore"] == "requires_replan"
    assert out["ref_verdicts"]["ref-ok"] == "unchanged"
    assert out["ref_verdicts"]["ref-drift"] == "rebind_required"


@pytest.mark.asyncio
async def test_restore_store_failure_blocks_with_reason(monkeypatch):
    """用例 5：store 故障 → ``blocked`` + ``store_unavailable``（never-raise，
    不伪造恢复、不吞异常栈 —— reason_code 透传）。"""
    store = _ExplodingStore()
    # alias 指向真实 ref 才会触达 get（alias 未设时 load 走「未设 = absent」快道）。
    store.aliases[(SOURCE, CHECKPOINT_ALIAS)] = "ref:cp:1"
    out = await restore_continuation(TARGET, SOURCE, store=store)
    assert out["restore"] == "blocked"
    assert out["reason_code"] == "store_unavailable"
    assert out["checkpoint_found"] is True


@pytest.mark.asyncio
async def test_restore_unknown_checkpoint_version_blocks(monkeypatch):
    """用例 6：未来 schema 版本 → ``blocked`` + ``unknown_checkpoint_version``
    （诚实拒绝读不懂的检查点）。"""
    store = _FakeStore()
    store.checkpoints[(SOURCE, "ref:cp:1")] = {
        "schema": "gis.continuation_checkpoint.v999", "payload": {},
    }
    store.aliases[(SOURCE, "continuation-checkpoint:latest")] = "ref:cp:1"
    out = await restore_continuation(TARGET, SOURCE, store=store)
    assert out["restore"] == "blocked"
    assert out["reason_code"] == "unknown_checkpoint_version"


def test_vendor_tree_disclosure_follows_spawn_fact(monkeypatch):
    """用例 7：vendor_tree 披露随 spawn 事实翻转（不写死结论）——生产
    ``--no-session`` → supported=False + tree_restore_unsupported；未来旗标
    移除 → supported=True + reason_code 退场。"""
    from app.services.chat import pi_rpc_client

    assert "--no-session" in pi_rpc_client.VENDOR_RPC_BASE_FLAGS
    assert pi_rpc_client.vendor_persisted_sessions_enabled() is False
    monkeypatch.setattr(pi_rpc_client, "VENDOR_RPC_BASE_FLAGS",
                        ("--mode", "rpc", "--no-builtin-tools"))
    assert pi_rpc_client.vendor_persisted_sessions_enabled() is True


@pytest.mark.asyncio
async def test_restore_never_raises(monkeypatch):
    """用例 8：意外异常 → typed blocked（restore_failed）—— 恢复面绝不
    打断主流程（never-raise 纪律）。"""
    import app.services.chat.continuation_checkpoint as cc

    async def _boom(*a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(cc, "load_continuation_checkpoint", _boom)
    out = await restore_continuation(TARGET, SOURCE, store=_FakeStore())
    assert out["restore"] == "blocked"
    assert out["reason_code"] == "restore_failed"


def test_continuation_restore_residuals_disclose_wired_entries():
    """ADR-0337 WP3: residual probe must stay honest about wiring (wired).

    ADR-0335 的 ``host_fork_unwired`` residual 由三入口接线清偿（工具动作 /
    runtime ``?restore=1`` / ContinuationPanel）——快照如实披露 wired=True +
    入口清单；vendor tree 能力仍是事实披露（探针判定，不伪造）。
    """
    snap = continuation_restore_residuals()
    assert snap["restore_continuation_defined"] is True
    assert snap["host_fork_entry_wired"] is True
    assert snap["host_fork_residual"] is None
    assert len(snap["host_fork_entries"]) == 3
    assert snap["vendor_tree_supported"] is False
    assert snap["vendor_tree_reason_code"] == TREE_RESTORE_UNSUPPORTED
    assert "note" in snap and snap["note"]
