"""GOAL-20261129-01 WP4 — 安全续作与地理世界状态再验证单测。

口径（goal §6 WP4）：
- 每次续作前再校验：ref 版本/指纹、MapSpec revision（用户改图层）、
  durable job 终态、用户锁存续；词表
  ``unchanged / rebind_required / stale / revoked / unknown``
  （revoked 为保留词：无权威生产者时不发明，见模块文档）。
- 从已提交检查点生成**下一步计划**（typed：resumable / requires_replan /
  requires_receipt_check / blocked）——计划不是执行；副作用唯一入口仍是
  ToolDispatchService；崩溃悬挂的 mutation 步骤按 resume.py 分类给
  「同 mutation_id 幂等重放」建议，绝不自动重跑。
- verify-not-assume：无证据只判 unknown，绝不判 live/unchanged。
"""
from __future__ import annotations


from app.services.chat.continuation_checkpoint import (
    CHECKPOINT_SCHEMA,
    build_continuation_checkpoint,
    continue_plan,
    revalidate_continuation,
    save_continuation_checkpoint,
)
from app.services.data_ingest.pipeline import compute_payload_fingerprint

SID = "sess-g01-wp4"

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
    """session store + alias 替身；content 按 ref 可变以驱动指纹漂移。"""

    def __init__(self):
        self.content: dict[str, object] = {}
        self.checkpoints: dict = {}
        self.aliases: dict = {}
        self.writes = 0
        self.fail_has = False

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
        if self.fail_has:
            raise RuntimeError("liveness backend down")
        return ref in self.content


def _patch_plan(monkeypatch, plan):
    async def _fake_load(session_id, store=None):
        return plan if session_id == SID else None

    monkeypatch.setattr(
        "app.services.chat.continuation_checkpoint._load_plan", _fake_load)


def _patch_mapspec(monkeypatch, mapspec):
    from app.services.mapspec.store import mapspec_store_instance

    async def _fake_get(sid, state_hint=None):
        return mapspec if sid == SID else None

    monkeypatch.setattr(mapspec_store_instance, "get_mapspec", _fake_get)


def _patch_summary(monkeypatch, jobs):
    """recovery_summary 的 durable jobs 查询替身（fresh 终态再校验面）。"""
    import app.services.chat.continuation_checkpoint as cc

    async def _fake_summary(session_id):
        return {
            "invalid_source_refs": [],
            "durable_jobs": jobs,
            "user_constraints": {},
        }

    monkeypatch.setattr(cc, "_summary_facts", _fake_summary)


def _patch_session_data(monkeypatch, store):
    """session_data_manager 的 has/get 替身 → 委托 fake store 内容面。"""
    from app.services.session_data import session_data_manager

    def _has(sid, ref):
        return sid == SID and store.has(sid, ref)

    async def _get(sid, ref):
        if sid != SID:
            return None
        return await store.get(sid, ref)

    monkeypatch.setattr(session_data_manager, "has", _has, raising=False)
    monkeypatch.setattr(session_data_manager, "get", _get, raising=False)


def _plan(**kw):
    from app.services.session_plan import SessionPlan

    return SessionPlan(envelope_id=f"env-{SID}", session_id=SID, **kw)


async def _seed_checkpoint(monkeypatch, store, *, refs, steps=(),
                           mapspec=MAPSPEC_REV_12, jobs=()):
    plan = _plan(user_goal="密度图", steps=list(steps))
    _patch_plan(monkeypatch, plan)
    _patch_mapspec(monkeypatch, mapspec)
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
    cp = await build_continuation_checkpoint(SID, store=store)
    assert cp["schema"] == CHECKPOINT_SCHEMA
    await save_continuation_checkpoint(SID, cp, store=store)
    return cp


async def test_revalidate_ref_fingerprint_verdicts(monkeypatch):
    """unchanged（指纹一致）/ rebind_required（内容变）/ stale（消失）/ unknown。"""
    fp42 = compute_payload_fingerprint({"rows": 42})
    fp999 = compute_payload_fingerprint({"rows": 999})
    store = _FakeStore()
    store.content["ref-ok"] = {"rows": 42}
    store.content["ref-drift"] = {"rows": 1}
    store.content["ref-nofp"] = {"rows": 5}  # 在场但检查点无指纹 → unknown
    store.content["ref-refidhash"] = {"rows": 7}
    store.content["ref-full"] = {"rows": 42}
    refs = [
        # 生产形状：32-hex 截断（ingest pipeline `[:32]` → context_bridge）
        {"ref": "ref-ok", "fingerprint": fp42[:32]},
        {"ref": "ref-drift", "fingerprint": fp999[:32]},
        {"ref": "ref-gone", "fingerprint": "deadbeef"},
        {"ref": "ref-nofp", "fingerprint": ""},
        # mapspec 生产形状：ref id 哈希（非载荷指纹）→ 无法验证漂移 → unknown
        {"ref": "ref-refidhash", "fingerprint": "ref-sha256:" + "a" * 64},
        # 64-hex 全量（前缀匹配语义同样成立）
        {"ref": "ref-full", "fingerprint": fp42},
    ]
    await _seed_checkpoint(monkeypatch, store, refs=refs)
    store.content["ref-drift"] = {"rows": 2}  # 检查点之后内容被改写

    _patch_session_data(monkeypatch, store)
    out = await revalidate_continuation(SID, store=store)
    verdicts = out["ref_verdicts"]
    assert verdicts["ref-ok"] == "unchanged"
    assert verdicts["ref-drift"] == "rebind_required"
    assert verdicts["ref-gone"] == "stale"
    assert verdicts["ref-nofp"] == "unknown"
    assert verdicts["ref-refidhash"] == "unknown"
    assert verdicts["ref-full"] == "unchanged"
    assert "revoked" in out["verdict_vocabulary"]  # 保留词如实声明


async def test_map_revision_drift_blocks_completed_write_replay(monkeypatch):
    """用户改图层（revision 12→13）：已完成写操作永不进入重执行计划。"""
    from app.services.harness_kernel.models import PlanStep

    steps = [
        PlanStep(id="s-done", goal="区县统计", status="succeeded"),
        PlanStep(id="s-next", goal="密度图", status="pending"),
    ]
    store = _FakeStore()
    store.content["ref-live"] = {"rows": 7}
    refs = [{"ref": "ref-live",
             "fingerprint": compute_payload_fingerprint({"rows": 7})[:32]}]
    await _seed_checkpoint(monkeypatch, store, refs=refs, steps=steps)
    # 检查点之后用户加了图层 → revision 13。
    _patch_mapspec(monkeypatch, MAPSPEC_REV_13)

    _patch_session_data(monkeypatch, store)
    out = await revalidate_continuation(SID, store=store)
    assert out["map_verdict"] == "rebind_required"
    assert out["map_verdict_reason"]
    plan = out["plan"]
    # 已完成步骤绝不进任何「待执行」桶。
    all_planned_ids = (
        [s["step_id"] for s in plan["resumable"]]
        + [s["step_id"] for s in plan["requires_replan"]]
        + [s["step_id"] for s in plan.get("requires_receipt_check", [])]
    )
    assert "s-done" not in all_planned_ids
    assert "s-next" in [s["step_id"] for s in plan["requires_replan"]]
    assert plan["resumable"] == []  # 有漂移 → 无条件重规划（保守）


async def test_no_drift_pending_steps_are_resumable(monkeypatch):
    """无漂移：pending 步骤可续作（typed 计划，仍不自动执行）。"""
    from app.services.harness_kernel.models import PlanStep

    steps = [PlanStep(id="s2", goal="密度图", status="pending")]
    store = _FakeStore()
    store.content["ref-live"] = {"rows": 7}
    refs = [{"ref": "ref-live",
             "fingerprint": compute_payload_fingerprint({"rows": 7})[:32]}]
    await _seed_checkpoint(monkeypatch, store, refs=refs, steps=steps)

    _patch_session_data(monkeypatch, store)
    plan = await continue_plan(SID, store=store)
    assert [s["step_id"] for s in plan["resumable"]] == ["s2"]
    assert plan["requires_replan"] == []


async def test_job_terminal_state_revalidates(monkeypatch):
    """检查点里的非终态 job → 现取终态再校验（terminal_now + status_now）。"""
    store = _FakeStore()
    refs = []
    cp = await _seed_checkpoint(
        monkeypatch, store, refs=refs, jobs=[{"id": "4242", "status": "running"}])
    assert cp["jobs"] == [{"id": "4242", "status": "running"}]
    # 检查点冻结后 job 现取已终态。
    _patch_summary(monkeypatch, jobs=[{"id": "4242", "status": "completed"}])
    _patch_session_data(monkeypatch, store)
    out = await revalidate_continuation(SID, store=store)
    jobs_now = {j["id"]: j for j in out["job_verdicts"]}
    assert jobs_now["4242"]["status_now"] == "completed"
    assert jobs_now["4242"]["verdict"] == "terminal_now"


async def test_user_lock_lost_is_visible(monkeypatch):
    """用户锁失效必须可见（锁定层从 workbench 消失）。"""
    store = _FakeStore()
    refs = []
    await _seed_checkpoint(monkeypatch, store, refs=refs)
    lost = {
        "revision": 12,
        "layers": [{"id": "l-a", "layout": {"visibility": "visible"}}],
        "workbench": {"lockedLayerIds": []},  # 用户锁被释放
        "sources": {},
    }
    _patch_mapspec(monkeypatch, lost)
    _patch_session_data(monkeypatch, store)
    out = await revalidate_continuation(SID, store=store)
    assert out["user_lock_verdict"]["lost_layers"] == ["l-a"]


async def test_liveness_backend_down_is_unknown_not_stale(monkeypatch):
    """liveness 面异常 → unknown（不把后端故障当对象消失）。"""
    store = _FakeStore()
    store.content["ref-live"] = {"rows": 1}
    refs = [{"ref": "ref-live", "fingerprint": "abc"}]
    await _seed_checkpoint(monkeypatch, store, refs=refs)
    store.fail_has = True
    _patch_session_data(monkeypatch, store)
    out = await revalidate_continuation(SID, store=store)
    assert out["ref_verdicts"]["ref-live"] == "unknown"


async def test_settled_receipt_suggestion_is_no_action(monkeypatch):
    """R1 P3-6：回执已落账 = 已生效——建议是 no_action 而非幂等重放。"""
    import app.services.chat.continuation_checkpoint as cc

    store = _FakeStore()

    async def _journal(session_id, turn_id=""):
        return {"receipts": [], "unsettled": [
            {"step_id": "h1", "tool": "webgis_map_product",
             "classification": "settled_receipt_present", "reason": "journaled"},
            {"step_id": "h2", "tool": "add_layer",
             "classification": "needs_receipt_check", "reason": "hanging"},
        ]}

    async def _no_plan(session_id, store=None):
        return None

    async def _mapspec(sid, state_hint=None):
        return MAPSPEC_REV_12 if sid == SID else None

    async def _durable(session_id, refs_arg=None):
        return {"refs": [], "budget": {}}

    async def _summary(session_id):
        return {"invalid_source_refs": [], "durable_jobs": [],
                "user_constraints": {}}

    monkeypatch.setattr(cc, "_load_plan", _no_plan)
    monkeypatch.setattr(cc, "_mapspec_facts", _mapspec)
    monkeypatch.setattr(cc, "_durable_facts", _durable)
    monkeypatch.setattr(cc, "_summary_facts", _summary)
    monkeypatch.setattr(cc, "_journal_facts", _journal)
    monkeypatch.setattr(cc, "_default_store", lambda: store)
    cp = await build_continuation_checkpoint(SID, store=store)
    await save_continuation_checkpoint(SID, cp, store=store)
    plan = await continue_plan(SID, store=store)
    by_id = {u["step_id"]: u for u in plan["requires_receipt_check"]}
    assert by_id["h1"]["suggestion"] == "no_action"
    assert by_id["h2"]["suggestion"] == "replay_with_same_mutation_id"


async def test_revalidate_absent_checkpoint_typed(monkeypatch):
    store = _FakeStore()
    out = await revalidate_continuation(SID, store=store)
    assert out["status"] == "absent"


async def test_revalidate_readonly_and_no_execution_surface(monkeypatch):
    """再验证只读：零写入、零执行指令面（计划是建议，不是调用）。"""
    from app.services.harness_kernel.models import PlanStep

    steps = [PlanStep(id="s2", goal="密度图", status="pending")]
    store = _FakeStore()
    store.content["ref-live"] = {"rows": 1}
    refs = [{"ref": "ref-live", "fingerprint": "abc"}]
    await _seed_checkpoint(monkeypatch, store, refs=refs, steps=steps)
    _patch_session_data(monkeypatch, store)
    writes = store.writes
    out = await revalidate_continuation(SID, store=store)
    assert store.writes == writes
    import json

    blob = json.dumps(out, ensure_ascii=False)
    for forbidden in ("tool_call", "dispatch", "execute_now", "auto_run"):
        assert forbidden not in blob
