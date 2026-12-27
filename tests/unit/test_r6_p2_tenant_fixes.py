"""R6 P2 跨会话/权限/锁/审批边界批次（#2526 剩余 7 项）回归测试。

F311 source_session_id 归属、F312 check_bindings 会话归属、F313 rollback 锁与确认/CAS、
F343 连字符层族谓词统一、F341 SpatialCatalog 按 owner 分桶、F339 调度创建者权限重核、
F337 提案 GC 按 owner 隔离并清理孤儿 baseline。
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace


from app.contracts.workbench_locks import LOCK_CONFLICT_CODE


# ── F343 (#2526) 连字符层族谓词与锁谓词一致 ─────────────────────────────────


def test_f343_layer_family_predicate_excludes_hyphen_prefix():
    from app.services.mapspec.store import _should_remove_layer

    assert _should_remove_layer({"id": "roads"}, "roads") is True
    assert _should_remove_layer({"id": "roads-label"}, "roads") is True
    assert _should_remove_layer({"id": "roads__fill"}, "roads") is True
    # 泛化 `-` 不再视为层族：操作 roads 绝不连带 roads-background / roads-xxx
    assert _should_remove_layer({"id": "roads-background"}, "roads") is False
    assert _should_remove_layer({"id": "roads-primary"}, "roads") is False


async def test_f343_agent_remove_roads_does_not_touch_locked_roads_background():
    from app.services.mapspec.intents import RemoveLayerIntent
    from app.services.mapspec.lifecycle_engine import MapSpecLifecycleEngine

    sid = f"r6f343-{uuid.uuid4().hex[:10]}"
    engine = MapSpecLifecycleEngine()
    layers = [
        {"id": "roads", "type": "line", "source": "s1", "paint": {}},
        {"id": "roads-label", "type": "symbol", "source": "s1", "layout": {}},
        {"id": "roads-background", "type": "line", "source": "s1", "paint": {"line-color": "#fff"}},
    ]
    await engine.store.save_mapspec(sid, {
        "version": "1.0", "layers": layers, "sources": {"s1": {"type": "geojson"}},
        "workbench": {"lockedLayerIds": ["roads-background"]},
    }, mutation_revision=1)

    res = await engine.apply_mutation(
        sid, RemoveLayerIntent(layer_id="roads"), origin="agent",
    )
    assert not res.is_error, f"agent remove roads must succeed: {getattr(res, 'error_msg', '')}"
    remaining = {lyr["id"]: lyr for lyr in (res.mapspec.get("layers") or [])}
    assert "roads" not in remaining
    assert "roads-background" in remaining, "locked roads-background must survive RemoveLayerIntent('roads')"
    assert remaining["roads-background"]["paint"] == {"line-color": "#fff"}

    # 对照：锁 `-label` 伴随层时，删除主层（handler 会连带删除 `-label`）必须被锁守卫拦截
    sid2 = f"r6f343b-{uuid.uuid4().hex[:10]}"
    await engine.store.save_mapspec(sid2, {
        "version": "1.0", "layers": layers, "sources": {"s1": {"type": "geojson"}},
        "workbench": {"lockedLayerIds": ["roads-label"]},
    }, mutation_revision=1)
    res2 = await engine.apply_mutation(
        sid2, RemoveLayerIntent(layer_id="roads"), origin="agent",
    )
    assert res2.is_error and res2.error_code == LOCK_CONFLICT_CODE, (
        f"locked -label companion must block parent removal: {res2.to_dict()}"
    )


# ── F313 (#2526) rollback 锁守卫、确认与 CAS ────────────────────────────────


async def test_f313_agent_rollback_cannot_bypass_locks_or_wipe_lock_list():
    from app.services.mapspec.intents import CheckpointIntent, RollbackIntent
    from app.services.mapspec.lifecycle_engine import MapSpecLifecycleEngine

    sid = f"r6f313-{uuid.uuid4().hex[:10]}"
    engine = MapSpecLifecycleEngine()
    spec_v1 = {
        "version": "1.0",
        "sources": {"s": {"type": "geojson"}},
        "layers": [
            {"id": "locked-layer", "type": "fill", "source": "s", "paint": {"fill-color": "#ff0000"}},
            {"id": "free-layer", "type": "fill", "source": "s", "paint": {"fill-color": "#00ff00"}},
        ],
        "workbench": {"lockedLayerIds": []},
    }
    await engine.store.save_mapspec(sid, spec_v1, mutation_revision=1)
    cp = await engine.apply_mutation(
        sid, CheckpointIntent(checkpoint_id="cp-early"), origin="user", expected_revision=1,
    )
    assert not cp.is_error, f"checkpoint failed: {cp.to_dict()}"

    cur = {
        **spec_v1,
        "layers": [
            {"id": "locked-layer", "type": "fill", "source": "s", "paint": {"fill-color": "#0000ff"}},
            spec_v1["layers"][1],
        ],
        "workbench": {"lockedLayerIds": ["locked-layer"]},
    }
    await engine.store.save_mapspec(sid, cur, mutation_revision=5)

    rb = await engine.apply_mutation(
        sid, RollbackIntent(checkpoint_id="cp-early"), origin="agent",
    )
    assert rb.is_error and rb.error_code == LOCK_CONFLICT_CODE, rb.to_dict()
    after = await engine.store.get_mapspec(sid)
    assert after["workbench"]["lockedLayerIds"] == ["locked-layer"]
    lmap = {lyr["id"]: lyr for lyr in after["layers"]}
    assert lmap["locked-layer"]["paint"]["fill-color"] == "#0000ff"


async def test_f313_agent_rollback_cas_and_only_unlocked_layers():
    from app.services.mapspec.intents import CheckpointIntent, RollbackIntent
    from app.services.mapspec.lifecycle_engine import MapSpecLifecycleEngine
    from app.services.mapspec_store import mapspec_store

    sid = f"r6f313ok-{uuid.uuid4().hex[:10]}"
    engine = MapSpecLifecycleEngine()
    base = {
        "version": "1.0", "sources": {"s": {"type": "geojson"}},
        "layers": [
            {"id": "locked-a", "type": "fill", "source": "s", "paint": {"fill-color": "#111111"}},
            {"id": "free-b", "type": "fill", "source": "s", "paint": {"fill-color": "#aaaaaa"}},
        ],
        "workbench": {"lockedLayerIds": ["locked-a"]},
    }
    await engine.store.save_mapspec(sid, base, mutation_revision=1)
    cp = await engine.apply_mutation(
        sid, CheckpointIntent(checkpoint_id="cp-base"), origin="user", expected_revision=1,
    )
    assert not cp.is_error, cp.to_dict()

    cur = {
        **base,
        "layers": [
            base["layers"][0],
            {"id": "free-b", "type": "fill", "source": "s", "paint": {"fill-color": "#bbbbbb"}},
        ],
        "workbench": {"lockedLayerIds": ["locked-a"]},
    }
    await engine.store.save_mapspec(sid, cur, mutation_revision=2)

    stale = await engine.apply_mutation(
        sid, RollbackIntent(checkpoint_id="cp-base"), origin="agent", expected_revision=0,
    )
    assert stale.is_error or getattr(stale, "superseded", False), stale.to_dict()

    ok = await engine.apply_mutation(
        sid, RollbackIntent(checkpoint_id="cp-base"), origin="agent", expected_revision=2,
    )
    assert not ok.is_error, ok.to_dict()
    lmap = {lyr["id"]: lyr for lyr in ok.mapspec["layers"]}
    assert lmap["free-b"]["paint"]["fill-color"] == "#aaaaaa"
    assert lmap["locked-a"]["paint"]["fill-color"] == "#111111"
    assert ok.mapspec["workbench"]["lockedLayerIds"] == ["locked-a"]

    # mapspec_store.rollback 包装层透传 expected_revision 且 superseded → success=False
    seen_kw = {}

    async def fake_apply(session_id, intent, **kw):
        seen_kw.update(kw)
        return SimpleNamespace(
            is_error=False, is_compiled=True, superseded=True, mapspec={}, warnings=[],
            checkpoint_id=None, error_msg="stale", correction_hint="", error_code="",
        )

    orig_apply = mapspec_store._apply
    mapspec_store._apply = fake_apply
    try:
        wrapped = await mapspec_store.rollback(sid, "cp-x", origin="agent", expected_revision=42)
    finally:
        mapspec_store._apply = orig_apply
    assert seen_kw.get("expected_revision") == 42
    assert wrapped["success"] is False and wrapped.get("superseded") is True


# ── F341 (#2526) SpatialCatalog 按 (owner, dataset_id) 分桶 ──────────────────


def test_f341_spatial_catalog_same_dataset_id_per_owner_isolated():
    from app.schemas.data_fabric_schema import DatasetDescriptor
    from app.services.data_fabric.spatial_catalog import SpatialCatalogService

    svc = SpatialCatalogService(max_entries=100)
    svc.register_dataset(
        DatasetDescriptor(id="roads", name="A roads", source_type="postgis"),
        profile_id="prof-A", tags=["a-tag"], owner="sess-A",
    )
    svc.register_dataset(
        DatasetDescriptor(id="roads", name="B roads", source_type="wfs"),
        profile_id="prof-B", tags=["b-tag"], owner="sess-B",
    )

    # A、B 各自的路由 profile 与描述符互不覆盖
    assert svc.get_profile_id("roads", owner="sess-A") == "prof-A"
    assert svc.get_profile_id("roads", owner="sess-B") == "prof-B"
    assert svc.get_dataset("roads", owner="sess-A").name == "A roads"
    assert svc.get_dataset("roads", owner="sess-B").name == "B roads"
    assert [d.id for d in svc.list_datasets(owner="sess-A")] == ["roads"]

    sa = svc.search(owner="sess-A")
    assert sa["total"] == 1 and sa["items"][0]["profile_id"] == "prof-A"
    assert sa["items"][0]["tags"] == ["a-tag"]

    # B 断连清理 B 的 profile 绝不误删 A 的同 id 条目
    assert svc.unregister_by_profile("prof-B", owner="sess-B") == 1
    assert svc.get_profile_id("roads", owner="sess-A") == "prof-A"
    assert svc.get_dataset("roads", owner="sess-A").name == "A roads"
    assert svc.get_dataset("roads", owner="sess-B") is None


# ── F337 (#2526) 项目提案 GC 按 (project, owner) 分桶 + 清孤儿 baseline ─────


async def test_f337_proposal_gc_per_owner_never_evicts_other_owner_and_cleans_baseline(
    tmp_path, monkeypatch,
):
    from app.services.project_runtime.refresh import store as store_mod
    from app.services.project_runtime.refresh.records import RefreshProposal

    base_dir = tmp_path / "proj-gc" / "data-refresh"
    base_dir.mkdir(parents=True)
    monkeypatch.setattr(store_mod, "_dir", lambda project_id: base_dir)
    monkeypatch.setattr(store_mod, "MAX_PROPOSALS_PER_PROJECT", 3)

    store = store_mod.RefreshStore()
    # A 创建 4 个（时间早），B 随后创建 4 个（时间晚，会把 A 挤爆若按全项目算）
    t = 1000.0
    for owner, tag in (("uA", "a"), ("uB", "b")):
        for i in range(4):
            pid = f"{tag}{i}"
            rec = RefreshProposal(
                proposal_id=pid, project_id="proj-gc", owner_id=owner,
                proposal_fingerprint=f"fp-{pid}",
            )
            # save_proposal 走 _dir(project_id)
            assert await store.save_proposal(rec) is True
            await store.save_doc("proj-gc", f"g10p-{pid}-baseline", {"owner": owner, "i": i})
            f_manifest = base_dir / f"g10p-{pid}.json"
            import os
            os.utime(f_manifest, (t, t))
            t += 10.0

    await store._enforce_cap("proj-gc")

    a_manifests = [f for f in base_dir.glob("g10p-a*.json") if not f.name.endswith(".doc.json")]
    b_manifests = [f for f in base_dir.glob("g10p-b*.json") if not f.name.endswith(".doc.json")]
    assert len(a_manifests) == 3 and len(b_manifests) == 3, (
        "owner B overflow must not evict owner A proposals; each owner capped at 3 independently"
    )
    # A 被回收的 a0 的 baseline 必须同步清理，存活 baseline 保留
    assert not (base_dir / "g10p-a0-baseline.doc.json").exists()
    assert not (base_dir / "g10p-b0-baseline.doc.json").exists()
    for kept in ("a1", "a2", "a3", "b1", "b2", "b3"):
        assert (base_dir / f"g10p-{kept}-baseline.doc.json").is_file()


# ── F339 (#2526) 定时调度触发前重核创建者 active + 写权限 ─────────────────────


def _schedule_db_factory():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.core.database import Base

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def test_f339_schedule_trigger_rechecks_creator_active_and_write_role(monkeypatch):
    from app.core.database import SessionLocal as _RealSL  # noqa: F401
    from app.models.db_model import Organization, User
    from app.models.project import Project, WorkflowSchedule
    from app.services.workflow_runtime import schedules as sched_mod

    fac = _schedule_db_factory()
    with fac() as db:
        org = Organization(name="org-sched", slug="org-sched")
        db.add(org)
        db.flush()
        db.add_all([
            User(id="u-creator", username="uc", email="uc@e.com", role="editor",
                 is_active=True, org_id=org.id),
            User(id="u-owner", username="uo", email="uo@e.com", role="admin",
                 is_active=True, org_id=org.id),
        ])
        db.add(Project(id="proj-s1", name="ps", owner_id="u-owner", org_id=org.id, status="active"))
        db.add(WorkflowSchedule(
            id="wsch-1", project_id="proj-s1", workflow_id="wf-1", kind="interval",
            expr="PT1H", timezone="UTC", misfire="skip", enabled=True, created_by="u-creator",
        ))
        db.commit()

    # org 成员默认 role=editor 但 project.org_id == org.id → editor 有写权限（见下）
    # 先把 u-creator 降为 viewer：get_project_for_write 对 viewer 非 owner 返回 None
    monkeypatch.setattr("app.core.database.SessionLocal", fac)

    called = []

    class FakeEngine:
        @staticmethod
        def execute_workflow_run(*args, **kwargs):
            called.append(kwargs.get("expected_project_id"))
            return _dummy_coro()

    async def _dummy_coro():
        return SimpleNamespace(id="run-xyz")

    def fake_run_sync(coro, *args, **kwargs):
        coro.close()
        return SimpleNamespace(id="run-xyz")

    monkeypatch.setattr("app.services.workflow_engine.WorkflowEngine", FakeEngine)
    monkeypatch.setattr("app.core.async_runner.run_sync", fake_run_sync)
    # _default_trigger 内部 from app.agent_pi_bridge import get_tool_registry
    monkeypatch.setattr("app.agent_pi_bridge.get_tool_registry", lambda: object())

    # 1) 创建者 active editor → 放行执行
    claim = {
        "schedule_id": "wsch-1", "workflow_id": "wf-1", "project_id": "proj-s1",
        "inputs_json": {}, "slot": "s1", "created_by": "u-creator",
    }
    out_ok = sched_mod._default_trigger(claim)
    assert out_ok == "run-xyz" and called == ["proj-s1"]

    # 2) 创建者被停用（is_active=False）→ 拒绝触发
    with fac() as db:
        u = db.get(User, "u-creator")
        u.is_active = False
        db.commit()
    called.clear()
    out_inactive = sched_mod._default_trigger(dict(claim, slot="s2"))
    assert out_inactive == "" and called == []

    # 3) 创建者恢复 active 但降为 viewer（非项目 owner）→ 拒绝触发
    with fac() as db:
        u = db.get(User, "u-creator")
        u.is_active = True
        u.role = "viewer"
        db.commit()
    out_viewer = sched_mod._default_trigger(dict(claim, slot="s3"))
    assert out_viewer == "" and called == []


# ── F311 / F312 (#2526) 批次 source_session_id 与设计绑定 session_id 归属 ────


def test_f311_batch_tools_reject_unowned_source_session_and_project(monkeypatch):
    from fastapi import HTTPException
    from app.services.jobs.context import JobOrigin, use_origin
    from app.tools import batch_production_tools as bpt
    from app.tools.batch_production_tools import register_batch_production_tools
    from app.tools.registry import ToolRegistry

    class FakeADB:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

    monkeypatch.setattr("app.core.database.AsyncSessionLocal", lambda: FakeADB())
    seen_verify = []

    async def fake_verify(db, sid, user_id=None, owner_token=None):
        seen_verify.append((sid, user_id))
        if sid in ("victim-sess", "proj-other"):
            raise HTTPException(status_code=404, detail="Session not found")
        return object()

    monkeypatch.setattr("app.services.auth_history_bridge.verify_session_owner", fake_verify)

    # project 写权限：get_project_for_write 对 proj-own 放行、proj-other 拒绝
    monkeypatch.setattr(
        "app.services.project_service.ProjectService.get_project_for_write",
        staticmethod(lambda db, pid, uid, org=None: object() if pid == "proj-own" else None),
    )
    class FakeSess:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

    monkeypatch.setattr("app.core.database.SessionLocal", lambda: FakeSess())

    origin = JobOrigin(session_id="sess-bound", owner_id="user-A", owner_token=None)
    registry = ToolRegistry()
    register_batch_production_tools(registry)

    with use_origin(origin):
        # source_session_id 为 LLM 指向的他人会话 → 本地拒绝，不进入 build_plan
        out_plan = registry.get("webgis_batch_plan")(
            project_id="proj-own", model_slug="m", source_session_id="victim-sess", children_json='[{"key":"k1","param_values":{},"input_bindings":{}}]',
        )
        assert out_plan["code"] == "session_forbidden", out_plan

        out_submit = registry.get("webgis_batch_submit")(
            project_id="proj-own", model_slug="m", source_session_id="victim-sess", children_json='[{"key":"k1","param_values":{},"input_bindings":{}}]', confirm=True,
        )
        assert out_submit["code"] == "session_forbidden", out_submit

        # 他人项目 → project_forbidden（即便 source_session_id 是本人绑定会话）
        out_proj = registry.get("webgis_batch_plan")(
            project_id="proj-other", model_slug="m", source_session_id="sess-bound", children_json='[{"key":"k1","param_values":{},"input_bindings":{}}]',
        )
        assert out_proj["code"] == "project_forbidden", out_proj

        # 归属通过的会话（DB verify_session_owner 放行）+ 自有项目可进入 build_plan（桩住 planner）
        async def fake_build_plan(self, request, **kw):
            return {
                "fingerprint": "a" * 32,
                "package": {"package_id": "p", "version": "1", "fingerprint": "b" * 32, "published": True},
                "counts": {"children": 1, "preview_truncated": False},
                "budget": {}, "data_demand": [], "children_preview": [],
                "warnings": [], "summary_plan": {},
            }

        monkeypatch.setattr(
            "app.services.batch_production.planner.BatchPlanner.build_plan", fake_build_plan,
        )
        monkeypatch.setattr(bpt, "_authoring", lambda: None, raising=False)
        monkeypatch.setattr(bpt, "_runtime", lambda: None, raising=False)
        ok = registry.get("webgis_batch_plan")(
            project_id="proj-own", model_slug="m", source_session_id="other-own-sess", children_json='[{"key":"k1","param_values":{},"input_bindings":{}}]',
        )
        assert ok.get("zero_write") is True, ok
        assert any(s == "other-own-sess" and u == "user-A" for s, u in seen_verify)


async def test_f312_check_bindings_never_reads_unauthorized_session_mapspec(monkeypatch):
    from app.lib.runtime.context import bind_runtime_context
    from app.tools.design_spec_tools import register_map_design_tools
    from app.tools.registry import ToolRegistry

    # 桩掉规范读取/可见性（本用例只验证绑定会话归属层）
    fake_spec = SimpleNamespace(payload={"data_roles": [{"name": "r", "value_type": "number"}]})
    monkeypatch.setattr("app.services.design_specs.versioning.get_spec", lambda db, sid: fake_spec)
    monkeypatch.setattr("app.services.design_specs.versioning.design_spec_visible", lambda s, o, org: True)
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: _FakeSyncCM())
    # AsyncSessionLocal 置 None → 除当前绑定会话外不做额外 DB 猜测（fail-closed）
    monkeypatch.setattr("app.core.database.AsyncSessionLocal", None)

    read_sids = []

    async def spy_get_mapspec(sid):
        read_sids.append(sid)
        if sid == "sess-own":
            return {
                "layers": [{
                    "id": "l1",
                    "source_profile": {"fields": {"f": {"type": "number", "min": 1, "max": 5}}},
                }],
            }
        return {"layers": [{"id": "secret", "source_profile": {"fields": {}}}]}

    monkeypatch.setattr("app.services.mapspec_store.mapspec_store.get_mapspec", spy_get_mapspec)

    registry = ToolRegistry()
    register_map_design_tools(registry)

    with bind_runtime_context(session_id="sess-own"):
        out = await registry.dispatch(
            "webgis_map_design_check_bindings",
            arguments={
                "spec_id": "spec-1",
                "bindings": [
                    {"role": "r", "session_id": "sess-own", "layer_id": "l1", "field": "f"},
                    {"role": "r", "session_id": "sess-victim", "layer_id": "secret", "field": "pop"},
                ],
            },
            session_id="sess-own",
        )
    assert "sess-victim" not in read_sids, f"unauthorized session MapSpec was read: {read_sids}"
    res = out["results"]
    assert len(res) == 2
    assert res[0]["session_id"] == "sess-own" and res[0]["status"] != "session_unavailable"
    assert res[1]["session_id"] == "sess-victim"
    assert res[1]["status"] == "session_unavailable" and res[1]["code"] == "session_unavailable"
    assert "sess-own" in read_sids and out["not_evaluated_count"] >= 1


class _FakeSyncCM:
    def __enter__(self):
        return SimpleNamespace()

    def __exit__(self, *a):
        return None
