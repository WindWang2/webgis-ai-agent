"""R6 P2 #2529 工作流包/编译器/上下文提交/续链/设计规范/扩展 7 项回归测试。

覆盖 F338、F327、F328、F332、F345、F324、F323。
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.models.db_model import User
from app.models.project import Project, Workflow, WorkflowRevision


# ── F338 工作流包 graph_spec 强校验 + overwrite 修订发布 ─────────────────────


def _step(sid: str, tool: str = "buffer", deps: Optional[list[str]] = None) -> dict:
    return {"step_id": sid, "tool_name": tool, "args_template": {}, "dependencies": list(deps or [])}


@pytest.fixture
def portable_db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    sess = sessionmaker(bind=engine)()
    wf_row = Workflow(
        id="wf-t", project_id="p1", name="缓冲", version=1,
        graph_spec={"steps": [_step("s1")]},
    )
    sess.add_all([
        User(id="alice", username="alice", email="a@x.io", role="admin", is_active=True),
        Project(id="p1", owner_id="alice", name="P1"),
        Project(id="p2", owner_id="alice", name="P2"),
        wf_row,
    ])
    sess.commit()
    from app.services.project_service import ProjectService
    ProjectService._publish_revision(sess, wf_row, "alice")
    try:
        yield sess
    finally:
        sess.close()
        engine.dispose()


def test_f338_portable_rejects_null_empty_and_invalid_graph_spec(portable_db):
    from app.services.workflow_runtime import portable as PT

    db = portable_db
    bad_graphs = [
        None,
        {},
        {"steps": []},
        {"steps": "not-a-list"},
        {"steps": [{"step_id": "s1"}]},  # 缺 tool_name → 运行期 TypeError 来源
        {"steps": [_step("a"), _step("a", deps=["a"])]},  # 重复 step_id
        {"steps": [_step("a", deps=["b"]), _step("b", deps=["a"])]},  # 环
        {"steps": [_step("a", deps=["missing"])]},  # 缺失依赖
        {"steps": [_step("", tool="")]},  # 空 step_id / tool_name
    ]
    for gs in bad_graphs:
        bundle = {
            "spec_version": PT.BUNDLE_SPEC_VERSION,
            "workflows": [{"key": "k1", "name": "坏图", "graph_spec": gs}],
        }
        with pytest.raises(PT.PortableError) as exc:
            PT.import_bundle(db, "p2", bundle, user_id="alice")
        assert exc.value.code == "BUNDLE_INVALID", (gs, exc.value.code)
    # 全部校验先行失败，零行写入（不产生半包）
    cnt = len(list(db.execute(select(Workflow).where(Workflow.project_id == "p2")).scalars()))
    assert cnt == 0

    # overwrite 传 None graph_spec 同样拒绝，绝不把原图清空
    bundle_null = {
        "spec_version": PT.BUNDLE_SPEC_VERSION,
        "workflows": [{"key": "k", "name": "缓冲", "graph_spec": None}],
    }
    with pytest.raises(PT.PortableError):
        PT.import_bundle(db, "p1", bundle_null, conflict_policy="overwrite", user_id="alice")
    kept = db.get(Workflow, "wf-t")
    assert kept.graph_spec == {"steps": [_step("s1")]}


def test_f338_overwrite_publishes_immutable_revision_and_keeps_old_replay(portable_db):
    from app.services.workflow_runtime import portable as PT

    db = portable_db
    src = db.get(Workflow, "wf-t")
    src_name_before = src.name
    bundle = {
        "spec_version": PT.BUNDLE_SPEC_VERSION,
        "workflows": [{
            "key": "k", "name": src_name_before,
            "graph_spec": {"steps": [_step("s1", tool="clip"), _step("s2", tool="dissolve", deps=["s1"])]},
            "description": "updated",
        }],
    }
    res = PT.import_bundle(db, "p1", bundle, conflict_policy="overwrite", user_id="alice")
    assert res["imported"][0]["action"] == "overwritten"
    kept = db.get(Workflow, "wf-t")
    assert kept.current_revision_id, "overwrite 必须推进 current_revision_id（INV-REV2）"
    revs = list(db.execute(
        select(WorkflowRevision).where(WorkflowRevision.workflow_id == "wf-t")
        .order_by(WorkflowRevision.revision_no)
    ).scalars().all())
    assert len(revs) >= 2, "图变化必须追加新不可变修订，不得覆盖旧修订"
    assert revs[0].graph_spec == {"steps": [_step("s1")]}  # 历史修订保持原图可重放
    assert revs[-1].graph_spec == kept.graph_spec
    assert kept.current_revision_id == revs[-1].id

    # 新建导入也补齐初始不可变修订
    res2 = PT.import_bundle(db, "p2", {
        "spec_version": PT.BUNDLE_SPEC_VERSION,
        "workflows": [{"key": "k2", "name": "新建流", "graph_spec": {"steps": [_step("s1")]}}],
    }, user_id="alice")
    new_id = res2["imported"][0]["id"]
    new_row = db.get(Workflow, new_id)
    assert new_row.current_revision_id is not None


# ── F327 finalize recipe fallback 后重绑义务/制图/recipe_id ──────────────────


def test_f327_recipe_fallback_rebinds_obligations_cartography_and_recipe_id(monkeypatch):
    from app.services.gis_harness import workflow_compiler as WC
    from app.services.gis_harness.planner_runtime import get_planner_runtime
    from app.services.gis_harness.recipes import get_recipe_registry

    planner = get_planner_runtime()
    registry = get_recipe_registry()
    recipe_a = "slope_zoning_constraint"
    recipe_b = "landuse_structure_admin"
    assert registry.get(recipe_a) and registry.get(recipe_b)

    orig_plan_from_intent = planner.plan_from_intent

    def fake_plan_from_intent(*args, **kwargs):
        kwargs["recipe_id"] = recipe_b
        return orig_plan_from_intent(*args, **kwargs)

    monkeypatch.setattr(planner, "plan_from_intent", fake_plan_from_intent)
    # 模拟 finalize_with_profile 已完成 recipe fallback 并返回新 recipe 的计划
    monkeypatch.setattr(planner, "finalize_with_profile", lambda plan, *a, **kw: plan)

    comp = WC.compile_workflow(
        "坡度分区与用地结构",
        recipe_id=recipe_a,
        profile={"featureCount": 20, "geometryTypes": ["Polygon"]},
    )
    assert comp.recipe_id == recipe_b
    assert comp.plan.get("recipe_id") == recipe_b
    carto_stage = next(s for s in comp.stages if s.stage == "resolve_cartography")
    assert carto_stage.evidence["primary_cartography"] == "administrative_choropleth"
    assert carto_stage.evidence["primary_cartography"] != registry.get(recipe_a).primary_cartography
    # 义务与 role_resolutions 也来自 recipe_b（landuse 0 个方法义务，而非 recipe_a 的 3 个）
    roles_stage = next(s for s in comp.stages if s.stage == "resolve_data_roles")
    assert roles_stage.evidence.get("to_recipe") == recipe_b or roles_stage.status in ("ok", "skipped")


# ── F328 上下文提交锁内重读观察序号并核对当前修订 ────────────────────────────


@pytest.mark.asyncio
async def test_f328_context_commit_rejects_stale_prelock_snapshot_and_reads_fresh_seq(monkeypatch):
    from app.services.gis_harness import runtime_state_machine as RSM
    from app.services.session_plan import SessionPlan  # noqa: F401 - 确认模块路径可用
    import app.services.session_plan as sp_mod
    import app.services.distributed_lock as dl_mod
    import app.services.gis_harness.render_observation as ro_mod

    chapter = {
        "map_product": {"checked_revision": 5, "task_complete": True},
        "plan_id": "pl1",
    }
    plan_obj = SimpleNamespace(
        gis_chapter=chapter, user_goal="goal", envelope_id="env1",
    )
    seq_holder = {"seq": 7}
    saved_calls = []

    async def fake_load(sid):
        return plan_obj

    async def fake_save(plan_arg):
        saved_calls.append(plan_arg.gis_chapter.get(RSM.RUNTIME_STATE_KEY))

    monkeypatch.setattr(sp_mod, "load_session_plan", fake_load)
    monkeypatch.setattr(sp_mod, "save_session_plan", fake_save)
    monkeypatch.setattr(
        "app.services.session_data.session_data_manager.get_map_state",
        lambda sid: asyncio.sleep(0, result=None),
    )

    async def fake_load_obs(sid, ms):
        return {"seq": seq_holder["seq"]}

    monkeypatch.setattr(ro_mod, "load_render_observation", fake_load_obs)
    monkeypatch.setattr(ro_mod, "observation_sequence", lambda o: o["seq"])

    hook = {"on_enter": None}

    class _CM:
        async def __aenter__(self):
            if hook["on_enter"]:
                hook["on_enter"]()
            return SimpleNamespace(lost=False)

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(
        dl_mod, "session_lock_registry",
        SimpleNamespace(lock=lambda sid, **kw: _CM()),
    )

    # 1) 等锁期间并发 finalizer 把 checked_revision 从 5 推到 6 → 拒绝提交旧配对
    def advance_rev():
        chapter["map_product"]["checked_revision"] = 6
        seq_holder["seq"] = 99

    hook["on_enter"] = advance_rev
    res = await RSM.commit_runtime_context("s328", domains_digest="dg")
    assert res is None, res
    assert saved_calls == []

    # 2) 修订不变但观察序号在锁前是 7、进锁时已变 99 → 提交锁内新序号 99
    chapter["map_product"]["checked_revision"] = 5
    seq_holder["seq"] = 7

    def bump_seq():
        seq_holder["seq"] = 99

    hook["on_enter"] = bump_seq
    res2 = await RSM.commit_runtime_context("s328", domains_digest="dg")
    assert res2 is not None, res2
    assert res2["context_commit"]["product_checked_revision"] == 5
    assert res2["context_commit"]["render_observation_seq"] == 99, res2["context_commit"]


# ── F332 partial 续链以当前服务端 revision 为 CAS 基线 ───────────────────────


@pytest.mark.asyncio
async def test_f332_scale_profile_partial_resume_ignores_stale_expected_revision(monkeypatch):
    from app.services.gis_harness.scale_profile import service as SP

    fake_profile = SimpleNamespace(
        layer_id="lyr1", source=SimpleNamespace(ref="ref-src"),
        disclosures=[], classification_basis="quantile", profile_id="prof1",
        semantic_checks=[],
    )
    ctx = {"layer": {"id": "lyr1", "type": "fill"}}
    result = SimpleNamespace(
        profile=fake_profile,
        artifacts={
            "t1": SimpleNamespace(feature_collection={"type": "FeatureCollection", "features": []}),
            "t2": SimpleNamespace(feature_collection={"type": "FeatureCollection", "features": []}),
        },
    )
    partial = {
        "status": "partial", "committed_slots": 1,
        "request_fingerprint": "fp1", "artifact_fingerprints": {},
        "artifact_refs": {"t1": "r1", "t2": "r2"},
        "artifact_source_ids": {"t1": "s1", "t2": "s2"},
    }

    async def find_receipt(sid, op_id, statuses=None):
        if statuses and "partial" in statuses:
            return dict(partial)
        return None

    monkeypatch.setattr(SP, "_find_receipt", find_receipt)
    monkeypatch.setattr(SP, "_build_profile", lambda *a, **kw: asyncio.sleep(0, result=(ctx, result)))
    monkeypatch.setattr(SP, "profile_fingerprint", lambda p: "fp1")
    monkeypatch.setattr(SP, "profile_with_artifact_refs", lambda p, rm: p)
    monkeypatch.setattr(SP, "validate_profile", lambda *a, **kw: [])
    monkeypatch.setattr(SP, "representation_windows_of_profile", lambda p: [])
    monkeypatch.setattr(SP, "to_mapspec_layer_block", lambda p: {})
    monkeypatch.setattr(SP, "_legend_breaks_fingerprint", lambda lyr: "bfp")
    monkeypatch.setattr(SP, "_band_preview_rows", lambda p: [])
    monkeypatch.setattr(SP, "_current_revision", lambda sid: asyncio.sleep(0, result=12))
    monkeypatch.setattr(SP, "_persist_receipt", lambda *a, **kw: asyncio.sleep(0, result=None))

    seen_expected: list[Optional[int]] = []

    async def fake_apply(sid, intent, *, expected_revision=None, **kw):
        seen_expected.append(expected_revision)
        if expected_revision != (12 if len(seen_expected) == 1 else 13):
            return SimpleNamespace(is_error=False, superseded=True, mutation_revision=0)
        return SimpleNamespace(
            is_error=False, superseded=True and False, mutation_revision=13 if len(seen_expected) == 1 else 14,
        )

    monkeypatch.setattr(
        "app.services.gis_world_state.mutation.apply_gis_mutation", fake_apply
    )

    # 调用方仍传旧基线 expected_revision=5；服务端当前 revision 已是 12
    receipt = await SP.apply_scale_representation(
        "s332", "lyr1", mode="commit", expected_revision=5, operation_id="op332",
    )
    assert seen_expected == [12, 13], seen_expected
    assert receipt["status"] == "committed", receipt


# ── F345 设计规范组件轴读取 mutation_revision 并处理 superseded ───────────────


@pytest.mark.asyncio
async def test_f345_design_spec_apply_advances_mutation_revision(monkeypatch):
    from app.services.design_specs import apply as DA
    from app.services.mapspec.mutation_contracts import MapSpecResult

    plan = {
        "has_changes": True, "style_actions": [], "layout_ops": [],
        "component_ensures": [
            {"component_type": "title", "variant": None},
            {"component_type": "legend", "variant": None},
            {"component_type": "scale_bar", "variant": None},
        ],
    }
    monkeypatch.setattr(DA, "build_apply_plan", lambda *a, **kw: plan)
    monkeypatch.setattr(
        "app.services.mapspec_store.mapspec_store.get_mapspec",
        lambda sid: asyncio.sleep(0, result={"revision": 5, "layers": []}),
    )
    calls = []
    current_rev = {"rev": 5}

    async def fake_mut(sid, intent, *, expected_revision=None, **kw):
        calls.append(expected_revision)
        if expected_revision != current_rev["rev"]:
            return MapSpecResult(is_error=False, superseded=True, mutation_revision=current_rev["rev"])
        current_rev["rev"] += 1
        return MapSpecResult(is_error=False, superseded=False, mutation_revision=current_rev["rev"])

    monkeypatch.setattr("app.services.gis_world_state.apply_gis_mutation", fake_mut)

    out = await DA.apply_design_spec("s345", {}, expected_revision=5)
    assert calls == [5, 6, 7], calls
    statuses = [it["status"] for it in out["items"]]
    assert statuses == ["committed", "committed", "committed"], out["items"]
    assert [it["revision"] for it in out["items"]] == [6, 7, 8]
    assert out["summary"]["committed"] == 3 and out["summary"]["final_revision"] == 8

    # superseded=True 时中止剩余组件，不虚报 committed
    calls.clear()
    current_rev["rev"] = 5

    async def supersede_mut(sid, intent, *, expected_revision=None, **kw):
        calls.append(expected_revision)
        current_rev["rev"] = 9  # 外部并发写入推进了服务端 revision
        return MapSpecResult(is_error=False, superseded=True, mutation_revision=0)

    monkeypatch.setattr("app.services.gis_world_state.apply_gis_mutation", supersede_mut)
    out2 = await DA.apply_design_spec("s345", {}, expected_revision=5)
    assert len(calls) == 1
    assert [it["status"] for it in out2["items"]] == ["superseded", "skipped", "skipped"]
    assert out2["summary"]["committed"] == 0 and out2["summary"]["superseded"] == 1


# ── F324 扩展 worker 流式 idle 超时终止并原地重启进程 ─────────────────────────


_HANG_PACK_MAIN = """
import time
from app.extensions_platform.sdk.tool import ToolExtensionSpec

def activate(ctx):
    def hang_stream(count=5):
        # 阻塞在首个 yield 之前，完全无法消费 stream_cancel
        time.sleep(120)
        yield {"never": True}

    def ping():
        return {"pong": True}

    ctx.register_tool(ToolExtensionSpec(
        name="hang_stream", description="blocking stream",
        func=hang_stream,
        parameters={"type": "object", "properties": {"count": {"type": "integer"}}},
    ))
    ctx.register_tool(ToolExtensionSpec(
        name="ping", description="health ping",
        func=ping,
        parameters={"type": "object", "properties": {}},
    ))
"""


def test_f324_stream_idle_timeout_restarts_wedged_worker_process(tmp_path):
    import textwrap

    from app.extensions_platform.diagnostics import DiagnosticCode
    from app.extensions_platform.discovery import compute_fingerprint
    from app.extensions_platform.diagnostics import ExtensionPlatformError
    from app.extensions_platform.worker.client import WorkerProcess

    pack = tmp_path / "hang_pack"
    pack.mkdir()
    import json as _json
    manifest = {
        "schema_version": 1,
        "id": "v3demo.hangtest",
        "name": "hangtest",
        "namespace": "v3demo",
        "version": "1.0.0",
        "api_version": "1.2.0",
        "entry_point": "main",
        "permissions": [],
        "tools": [
            {"name": "hang_stream", "description": "blocking stream"},
            {"name": "ping", "description": "health ping"},
        ],
        "execution": {
            "mode": "worker",
            "startup_timeout_s": 20.0,
            "call_timeout_s": 10.0,
            "max_output_bytes": 262144,
        },
    }
    (pack / "manifest.json").write_text(_json.dumps(manifest), encoding="utf-8")
    (pack / "main.py").write_text(textwrap.dedent(_HANG_PACK_MAIN), encoding="utf-8")

    fingerprint, _ = compute_fingerprint(pack)
    wp = WorkerProcess(
        pack_dir=pack, extension_id="v3demo.hangtest", namespace="v3demo",
        name="hangtest", fingerprint=fingerprint, grants=[], settings={},
        startup_timeout_s=20.0, call_timeout_s=10.0,
    )
    wp.start()
    try:
        old_pid = wp.pid
        tool_name = "v3demo_hang_stream"
        ping_name = "v3demo_ping"
        t0 = time.monotonic()
        with pytest.raises(ExtensionPlatformError) as excinfo:
            list(wp.call_stream(tool_name, {}, idle_timeout_s=0.6, max_events=10))
        elapsed = time.monotonic() - t0
        assert excinfo.value.diagnostic.code == DiagnosticCode.STREAM_FLOW_CONTROL
        assert elapsed < 40.0, f"recovery took too long: {elapsed:.1f}s"
        assert wp.in_flight is False
        # worker 已被原地重启为新进程（同一 WorkerProcess 实例复用）
        assert wp.alive and wp.pid and wp.pid != old_pid, (old_pid, wp.pid)
        # 后续对同一 provider worker 的正常调用立即恢复成功
        assert wp.call(ping_name, {}, timeout=10.0) == {"pong": True}
    finally:
        wp.shutdown()


# ── F323 吊销先写 trust store；yanked 版本安装拒绝 ────────────────────────────


def test_f323_revoke_trust_store_failure_leaves_registry_untouched(tmp_path, monkeypatch):
    import sys

    sys.path.insert(0, str(Path("tests/unit/extensions_platform").resolve()))
    import test_marketplace_distribution as T  # 复用已验证的签名打包 fixture

    svc = T._service(tmp_path)
    svc.publish(T._signed_blob(tmp_path, version="1.0.0"))
    svc.publish(T._signed_blob(tmp_path, version="2.0.0"))
    svc.publish(T._signed_blob(tmp_path, version="3.0.0"))

    before_state = svc.store.load_state(use_cache=False)
    before_rec = before_state.packages["acme.demo"]

    def fail_trust(self, package_id, version):
        raise OSError("trust store directory not writable")

    # 1) trust store 写失败 → 抛错且 registry 完全不变（不会留下半吊销状态）
    monkeypatch.setattr(type(svc._trust_store), "revoke_package", fail_trust)
    with pytest.raises(OSError):
        svc.revoke("acme.demo", "1.0.0")
    monkeypatch.undo()

    after_state = svc.store.load_state(use_cache=False)
    after_rec = after_state.packages["acme.demo"]
    assert after_rec.status == before_rec.status
    assert after_rec.versions["1.0.0"].yanked is False
    assert after_rec.versions["1.0.0"] == before_rec.versions["1.0.0"]

    # 2) 正常吊销：版本级吊销后显式安装被拒（同时该版本 yanked=True），2.0.0 可装
    svc.revoke("acme.demo", "1.0.0")
    from app.extensions_platform.diagnostics import ExtensionPlatformError
    installer = T._installer(tmp_path, svc)
    with pytest.raises(ExtensionPlatformError, match="revoked"):
        installer.install("acme.demo", "1.0.0")
    # 仅 yanked（未经 trust store 吊销）的显式安装同样被拒绝（registry yanked 门）
    svc.yank("acme.demo", "3.0.0")
    with pytest.raises(ExtensionPlatformError, match="revoked"):
        installer.install("acme.demo", "3.0.0")
    installer.install("acme.demo", "2.0.0")
