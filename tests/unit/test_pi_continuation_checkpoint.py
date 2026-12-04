"""GOAL-20261129-01 WP2 — 版本化续作检查点（continuation checkpoint）单测。

口径（与 goal §6 WP2 一致）：
- 在 turn journal / durable context / mission / MapSpec 既有权威之上做
  **版本化投影**——不另造 journal，不复制载荷；
- 冻结 settled turn 的：目标、未完步骤及原因、最近成功 MapSpec revision、
  关键数据 ref/版本/hash、工具结果 receipt、用户锁/决定、job id、预算范围；
- 确定性排序、大小上限、内容指纹、版本兼容；
- inspect 是只读投影：呈现已完成/待执行/需重新验证/无法恢复四态与候选
  下一步；绝不自动执行副作用；存储不可用 → typed blocked（fail closed）。
"""
from __future__ import annotations

import json

from app.services.chat.continuation_checkpoint import (
    CHECKPOINT_ALIAS,
    CHECKPOINT_SCHEMA,
    FORBIDDEN_PROJECTION_KEYS,
    build_continuation_checkpoint,
    inspect_continuation,
    load_continuation_checkpoint,
    refresh_after_settle,
    save_continuation_checkpoint,
)

SID = "sess-g01-wp2"

MAPSPEC = {
    "revision": 12,
    "layers": [{"id": "l-a", "layout": {"visibility": "visible"}}],
    "workbench": {"lockedLayerIds": ["l-a"], "lockedComponentIds": ["c-1"]},
    "sources": {"src-1": {"refId": "ref-live"}},
}


class _FakeStore:
    """session_data_manager 形状的内存替身（kernel checkpoint ring 同款接口）。"""

    def __init__(self):
        self.refs: dict[str, dict] = {}
        self.aliases: dict[str, str] = {}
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

    def has(self, sid: str, ref: str) -> bool:
        # WP4 再验证借用：本替身里 ref:live:* 视为存活。
        return ref.startswith("ref:live")


class _ExplodingStore(_FakeStore):
    async def resolve_alias(self, sid: str, alias: str) -> str:
        raise RuntimeError("store down")

    async def get(self, sid: str, ref: str):
        raise RuntimeError("store down")


def _plan(**kw):
    from app.services.session_plan import SessionPlan

    return SessionPlan(envelope_id=f"env-{SID}", session_id=SID, **kw)


def _patch_plan(monkeypatch, plan):
    async def _fake_load(session_id, store=None):
        return plan if session_id == SID else None

    monkeypatch.setattr(
        "app.services.chat.continuation_checkpoint._load_plan", _fake_load)


def _patch_mapspec(monkeypatch):
    from app.services.mapspec.store import mapspec_store_instance

    async def _fake_get(sid, state_hint=None):
        return MAPSPEC if sid == SID else None

    monkeypatch.setattr(mapspec_store_instance, "get_mapspec", _fake_get)


def _patch_has(monkeypatch, live_refs):
    from app.services.session_data import session_data_manager

    monkeypatch.setattr(
        session_data_manager, "has",
        lambda sid, ref: sid == SID and ref in live_refs,
        raising=False,
    )


# ── schema / bounds / fingerprint ─────────────────────────────────────────


async def test_checkpoint_schema_v1_shape_and_bounds(monkeypatch):
    """v1 形状：封闭字段、数组有界、goal 有界、无 forbidden 键。"""
    _patch_plan(monkeypatch, _plan(user_goal="分析成都小学分布并出密度图" * 60))
    _patch_mapspec(monkeypatch)
    cp = await build_continuation_checkpoint(SID)
    assert cp["schema"] == CHECKPOINT_SCHEMA
    assert cp["v"] == 1
    assert cp["session_id"] == SID
    assert cp["fingerprint"], "内容指纹必须存在"
    assert len(cp["task"]["goal_text"]) <= 480
    assert len(cp["completed"]) <= 16
    assert len(cp["pending"]) <= 16
    assert len(cp["refs"]) <= 16
    assert len(cp["receipts"]) <= 16
    assert len(cp["jobs"]) <= 8
    assert cp["mapspec"]["revision"] == 12
    assert cp["user_locks"]["locked_layers"] == ["l-a"]
    # 泄漏面：载荷类/凭据类键永不出现（固定词表构造）。
    for key in FORBIDDEN_PROJECTION_KEYS:
        assert key not in cp


async def test_checkpoint_fingerprint_deterministic_and_content_sensitive(monkeypatch):
    """同事实 → 同指纹；任一事实变化 → 指纹变化（created_at 不参与）。"""
    _patch_plan(monkeypatch, _plan(user_goal="区县统计"))
    _patch_mapspec(monkeypatch)
    cp1 = await build_continuation_checkpoint(SID)
    cp2 = await build_continuation_checkpoint(SID)
    assert cp1["fingerprint"] == cp2["fingerprint"]

    _patch_mapspec(monkeypatch)
    from app.services.mapspec.store import mapspec_store_instance

    async def _rev13(sid, state_hint=None):
        return {**MAPSPEC, "revision": 13}

    monkeypatch.setattr(mapspec_store_instance, "get_mapspec", _rev13)
    cp3 = await build_continuation_checkpoint(SID)
    assert cp3["fingerprint"] != cp1["fingerprint"]


async def test_checkpoint_steps_project_completed_and_pending(monkeypatch):
    """plan 步骤 → completed（含证据 ref）与 pending（含状态原因）。"""
    from app.services.harness_kernel.models import PlanStep, StepEvidence

    steps = [
        PlanStep(id="s1", goal="区县统计", status="succeeded",
                 evidence=[StepEvidence(tool="t", ref="ref:live:agg", summary="ok")]),
        PlanStep(id="s2", goal="密度图", status="pending"),
        PlanStep(id="s3", goal="图例锁定", status="failed"),
    ]
    _patch_plan(monkeypatch, _plan(user_goal="密度图", steps=steps))
    _patch_mapspec(monkeypatch)
    cp = await build_continuation_checkpoint(SID)
    completed_ids = [s["step_id"] for s in cp["completed"]]
    pending_ids = [s["step_id"] for s in cp["pending"]]
    assert completed_ids == ["s1"]
    assert pending_ids == ["s2", "s3"]
    assert cp["completed"][0]["evidence_ref"] == "ref:live:agg"
    pending_by_id = {p["step_id"]: p for p in cp["pending"]}
    assert pending_by_id["s3"]["status"] == "failed"
    assert pending_by_id["s2"]["reason"]  # 未完原因必须非空


# ── 持久化 / 版本兼容 / fail closed ───────────────────────────────────────


async def test_save_load_roundtrip_and_sequence(monkeypatch):
    """alias 存取回环；sequence 单调；fingerprint 稳定。"""
    _patch_plan(monkeypatch, _plan(user_goal="密度图"))
    _patch_mapspec(monkeypatch)
    store = _FakeStore()
    cp1 = await build_continuation_checkpoint(SID)
    assert await save_continuation_checkpoint(SID, cp1, store=store) is True
    loaded = await load_continuation_checkpoint(SID, store=store)
    assert loaded is not None
    assert loaded["schema"] == CHECKPOINT_SCHEMA
    assert loaded["checkpoint_id"] == cp1["checkpoint_id"]
    assert loaded["fingerprint"] == cp1["fingerprint"]
    # 第二次保存 sequence 递增（sequence 单调性按同一 store 记账）。
    cp2 = await build_continuation_checkpoint(SID, store=store)
    assert await save_continuation_checkpoint(SID, cp2, store=store) is True
    loaded2 = await load_continuation_checkpoint(SID, store=store)
    assert loaded2["sequence"] == loaded["sequence"] + 1


async def test_unknown_future_version_is_typed_not_guessed(monkeypatch):
    """未来版本 → typed `_unknown_version`，绝不按 v1 猜着解析。

    save 对非 v1 schema fail-closed 拒绝（本二进制只写 v1）；未来版本
    载荷直接写入底层 store 来验证 load 的 typed 分支。
    """
    _patch_plan(monkeypatch, _plan(user_goal="x"))
    _patch_mapspec(monkeypatch)
    store = _FakeStore()
    ref = await store.store(SID, {"v": 2, "schema": "gis.continuation_checkpoint.v2"},
                            prefix="continuation")
    await store.set_alias(SID, ref, CHECKPOINT_ALIAS)
    loaded = await load_continuation_checkpoint(SID, store=store)
    assert loaded is not None
    assert loaded.get("_unknown_version") is True
    assert loaded.get("schema") == "gis.continuation_checkpoint.v2"
    # save 对未来版本诚实拒绝。
    assert await save_continuation_checkpoint(
        SID, {"v": 2, "schema": "gis.continuation_checkpoint.v2"}, store=store) is False


async def test_store_failure_is_typed_unavailable(monkeypatch):
    """存储不可用 → typed unavailable（inspect 呈 blocked），绝不抛出冒充。"""
    _patch_plan(monkeypatch, _plan(user_goal="x"))
    _patch_mapspec(monkeypatch)
    exploding = _ExplodingStore()
    loaded = await load_continuation_checkpoint(SID, store=exploding)
    assert loaded is not None and loaded.get("_unavailable") is True
    view = await inspect_continuation(SID, store=exploding)
    assert view["status"] == "blocked"
    assert view["reason_code"] == "store_unavailable"


async def test_absent_checkpoint_reports_absent(monkeypatch):
    """从未保存过 → status=absent（诚实缺席，不伪造检查点）。"""
    store = _FakeStore()
    view = await inspect_continuation(SID, store=store)
    assert view["status"] == "absent"


# ── 四态任务位置（inspect 只读） ──────────────────────────────────────────


async def test_inspect_four_state_positions_and_candidates(monkeypatch):
    """已完成/待执行/需重新验证/无法恢复 + 候选下一步；只读零写入。"""
    from app.services.harness_kernel.models import PlanStep

    steps = [
        PlanStep(id="s1", goal="区县统计", status="succeeded"),
        PlanStep(id="s2", goal="密度图", status="pending"),
    ]
    _patch_plan(monkeypatch, _plan(user_goal="密度图", steps=steps))
    _patch_mapspec(monkeypatch)
    _patch_has(monkeypatch, set())  # 所有 ref 均失效 → needs_revalidation
    store = _FakeStore()
    cp = await build_continuation_checkpoint(SID, refs=[{"ref": "ref:live:agg",
                                                        "fingerprint": "f1"}])
    assert await save_continuation_checkpoint(SID, cp, store=store) is True

    view = await inspect_continuation(SID, store=store)
    assert view["status"] == "ok"
    pos = view["task_position"]
    assert [s["step_id"] for s in pos["completed"]] == ["s1"]
    assert [s["step_id"] for s in pos["pending"]] == ["s2"]
    # 存活核对失败的 ref → needs_revalidation（不是 stale 冒充）。
    assert pos["needs_revalidation"], "失效 ref 应呈需重新验证"
    assert view["next_step_candidates"], "候选下一步必须呈现"
    assert store.writes == 1, "inspect 只读——不得产生新写入"


async def test_inspect_unrecoverable_when_authority_gone(monkeypatch):
    """计划权威消失 → 不可恢复态如实（unknown/unrecoverable 不猜）。"""
    _patch_plan(monkeypatch, None)
    store = _FakeStore()
    cp = await build_continuation_checkpoint(SID)
    assert await save_continuation_checkpoint(SID, cp, store=store) is True
    view = await inspect_continuation(SID, store=store)
    assert view["status"] == "ok"
    assert view["task_position"]["unrecoverable"], "计划缺席应呈不可恢复"


async def test_inspect_never_executes_side_effects(monkeypatch):
    """inspect 全程只读：零存储写入、视图不含任何执行指令面。"""
    _patch_plan(monkeypatch, _plan(user_goal="密度图"))
    _patch_mapspec(monkeypatch)
    store = _FakeStore()
    cp = await build_continuation_checkpoint(SID)
    await save_continuation_checkpoint(SID, cp, store=store)
    writes_after_save = store.writes
    view = await inspect_continuation(SID, store=store)
    assert view["status"] == "ok"
    assert store.writes == writes_after_save, "inspect 不得产生写入"
    blob = json.dumps(view, ensure_ascii=False)
    for forbidden in ("tool_call", "dispatch", "execute", "mutation_id"):
        assert forbidden not in blob


# ── 生产点包装（settle seam / compaction 挂点） ───────────────────────────


async def test_refresh_after_settle_never_raises_and_saves(monkeypatch):
    """生产点包装：build/save 抛错被吞；成功路径带 settle 来源保存。"""
    import app.services.chat.continuation_checkpoint as cc

    async def _boom(*a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(cc, "build_continuation_checkpoint", _boom)
    await refresh_after_settle(SID, "t1")  # 必须不抛

    captured: dict = {}

    async def _fake_build(session_id, **kw):
        captured.update(kw)
        return {"schema": CHECKPOINT_SCHEMA, "session_id": session_id,
                "checkpoint_id": "cc-x", "sequence": 1, "fingerprint": "f"}

    async def _fake_save(session_id, checkpoint, store=None):
        captured["saved_for"] = session_id
        return True

    monkeypatch.setattr(cc, "build_continuation_checkpoint", _fake_build)
    monkeypatch.setattr(cc, "save_continuation_checkpoint", _fake_save)
    await refresh_after_settle(SID, "t2")
    assert captured.get("source") == "settle"
    assert captured.get("turn_id") == "t2"
    assert captured.get("saved_for") == SID
