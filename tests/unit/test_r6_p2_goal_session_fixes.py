"""R6 P2 #2532 goal 包回归测试（F318 / F314 补充 / F329 / F330 / F333 / F334 / F335 / F336 / F353）。

每条 F 至少一个「修复前会失败、修复后通过」的用例；既有行为的向后兼容
边界各有显式断言。重 I/O 面（真实 DB / 真实 MapSpec 引擎）只在做
F335 / F353 的端到端语义时使用。
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import uuid
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

# ── 共享夹具 ─────────────────────────────────────────────────────────────

SESSION = "sess-r6-goal"
OWNER_TOKEN = "r6-goal-owner-token"


def _noop_async(*_args: Any, **_kwargs: Any) -> Any:
    async def _run(*_a: Any, **_k: Any) -> None:
        return None
    return _run


def _prediction_plan():
    from app.services.gis_harness.method_experiment.prediction import (
        PredictionGrid,
        PredictionPlan,
    )

    return PredictionPlan(
        session_id=SESSION,
        experiment_id="mexp-r6-goal",
        trial_id="t01",
        source_ref="ref:prediction-source",
        source_sha256="f" * 64,
        value_field="value",
        value_unit="value_unit",
        method="idw",
        method_id="interpolation.idw",
        tool_name="idw_interpolation",
        params={"method": "idw", "power": 2.0},
        grid=PredictionGrid(
            bbox=(0.0, 0.0, 2.0, 2.0), crs="EPSG:4326",
            width=2, height=2, max_cells=4,
        ),
        max_samples=100,
        experiment_plan_fingerprint="a" * 64,
        state_plan_fingerprint="a" * 16,
        trial_fingerprint="b" * 24,
        protocol_digest="c" * 16,
        algorithm_version="1.0",
        algorithm_contract_version=1,
        tool_version="1.0#test",
        adoption_received_at=1.0,
    )


# ── F318：预测图层发布 —— 色带预校验 + 回滚恢复既有伴随图层 ────────────────


def test_f318_invalid_colormap_is_refused_at_submit_before_any_job(monkeypatch):
    """非法色带在提交入口即拒绝：不创建 durable job，更不会写任何图层。"""
    import app.services.jobs.submit as submit_mod
    import app.services.gis_harness.method_experiment.prediction_jobs as jobs

    submitted: List[Dict[str, Any]] = []

    def fake_submit(**kwargs):
        submitted.append(kwargs)
        return {"job_id": 1}

    monkeypatch.setattr(submit_mod, "submit_durable_job", fake_submit)
    monkeypatch.setattr(jobs, "_require_session_owner", _noop_async())

    with pytest.raises(jobs.PredictionJobError) as excinfo:
        asyncio.run(jobs.submit_prediction_job(
            SESSION, _prediction_plan(), commit_layer=True,
            layer_id="prediction-layer", colormap="no-such-palette",
        ))
    assert excinfo.value.code == "PREDICTION_JOB_INVALID_COLORMAP"
    assert submitted == []


def test_f318_colormap_validation_accepts_known_names_and_aliases():
    from app.services.gis_harness.method_experiment.prediction_jobs import (
        _validate_colormap,
        PredictionJobError,
    )

    for name in ("viridis", "Viridis", "gray", "grey", "magma_r", ""):
        _validate_colormap(name)  # 不抛即通过（空串 = 默认 viridis）
    with pytest.raises(PredictionJobError):
        _validate_colormap("definitely-not-a-palette")


async def test_f318_execution_proves_every_palette_before_the_first_commit(monkeypatch):
    """执行期防御：即使任务 kwargs 绕过入口校验，也在首个伴随图层写入前失败。"""
    import app.services.gis_harness.method_experiment.prediction as prediction
    import app.services.gis_harness.method_experiment.prediction_jobs as jobs
    import app.services.raster_authoring.service as raster_service

    product = SimpleNamespace(
        prediction=SimpleNamespace(ref="ref:raster-prediction"),
        valid_domain=SimpleNamespace(ref="ref:raster-valid-domain"),
        variance=SimpleNamespace(ref="ref:raster-variance"),
    )

    async def execute(*_args, **_kwargs):
        return SimpleNamespace(product=product)

    commits: List[Any] = []

    async def commit_expression(*args, **kwargs):
        commits.append(args)
        return {"layer_id": args[2], "mapspec_revision": len(commits)}

    cleaned: List[Any] = []

    async def cleanup(_sid, prod):
        cleaned.append(prod)

    monkeypatch.setattr(prediction, "execute_prediction", execute)
    monkeypatch.setattr(raster_service, "commit_expression", commit_expression)
    monkeypatch.setattr(jobs, "_cleanup_product", cleanup)

    with pytest.raises(jobs.PredictionJobError) as excinfo:
        await jobs._execute_prediction_async(
            SESSION, _prediction_plan(), commit_layer=True,
            layer_id="prediction-layer", colormap="not-a-palette",
            cancel_token=SimpleNamespace(cancelled=False),
        )
    assert excinfo.value.code == "PREDICTION_JOB_INVALID_COLORMAP"
    assert commits == [] and cleaned == [product]


async def test_f318_rollback_restores_preexisting_companion_layers(monkeypatch):
    """主层提交失败时：本任务新建的伴随图层被移除，用户原有的同名图层
    （含 ``-label`` 子层）按快照恢复原定义，而不是被盲目 RemoveLayer。"""
    from app.services.gis_harness.method_experiment import prediction_jobs as jobs
    from app.services.mapspec.intents import RemoveLayerIntent, UpsertLayerIntent
    import app.services.gis_harness.method_experiment.prediction as prediction
    import app.services.gis_world_state.mutation as mutation
    import app.services.raster_authoring.service as raster_service

    old_layer = {
        "id": "prediction-layer-variance", "source": "raster-old-variance",
        "type": "raster", "raster_style": {"colormap": "magma"}, "visible": False,
    }
    old_label = {"id": "prediction-layer-variance-label", "source": "raster-old-variance",
                 "type": "symbol"}
    mapspec: Dict[str, Any] = {
        "layers": [{"id": "keep", "source": "src-keep", "type": "circle"},
                   dict(old_layer), dict(old_label)],
        "sources": {
            "raster-old-variance": {"type": "numeric_raster",
                                    "refId": "ref:old-variance", "dataRevision": 1},
            "src-keep": {"type": "geojson"},
        },
    }

    async def read_mapspec(_sid):
        return copy.deepcopy(mapspec)

    async def current_revision(_sid):
        return 1

    commit_calls = 0

    async def commit_expression(_sid, ref_id, layer_id, **_kwargs):
        nonlocal commit_calls
        commit_calls += 1
        if layer_id == "prediction-layer":
            raise RuntimeError("primary commit failed")
        # 模拟 upsert：整层替换 + 新 source 条目。
        mapspec["layers"] = [lyr for lyr in mapspec["layers"] if lyr["id"] != layer_id]
        mapspec["layers"].append({"id": layer_id, "source": f"raster-new-{layer_id}",
                                  "type": "raster"})
        mapspec["sources"][f"raster-new-{layer_id}"] = {
            "type": "numeric_raster", "refId": ref_id}
        return {"layer_id": layer_id, "source_id": f"raster-new-{layer_id}",
                "ref_id": ref_id, "mapspec_revision": commit_calls,
                "mapspec_fingerprint": "fp"}

    applied: List[Any] = []

    async def apply_gis_mutation(_sid, intent, **_kwargs):
        applied.append(intent)
        if isinstance(intent, RemoveLayerIntent):
            target = intent.layer_id
            mapspec["layers"] = [
                lyr for lyr in mapspec["layers"]
                if lyr["id"] != target and lyr["id"] != f"{target}-label"
                and not lyr["id"].startswith(f"{target}__")
            ]
        else:
            layer = copy.deepcopy(dict(intent.layer))
            mapspec["layers"] = [lyr for lyr in mapspec["layers"] if lyr["id"] != layer["id"]]
            mapspec["layers"].append(layer)
            if intent.source_data is not None:
                mapspec["sources"][layer["source"]] = copy.deepcopy(dict(intent.source_data))
        return SimpleNamespace(is_error=False, superseded=False, duplicate=False)

    async def execute(*_args, **_kwargs):
        return SimpleNamespace(product=SimpleNamespace(
            prediction=SimpleNamespace(ref="ref:raster-prediction", path=""),
            valid_domain=SimpleNamespace(ref="ref:raster-valid-domain", path=""),
            variance=SimpleNamespace(ref="ref:raster-variance", path=""),
        ))

    async def cleanup(_sid, _product):
        return None

    monkeypatch.setattr(raster_service, "_read_mapspec", read_mapspec)
    monkeypatch.setattr(raster_service, "current_revision", current_revision)
    monkeypatch.setattr(raster_service, "commit_expression", commit_expression)
    monkeypatch.setattr(mutation, "apply_gis_mutation", apply_gis_mutation)
    monkeypatch.setattr(prediction, "execute_prediction", execute)
    monkeypatch.setattr(jobs, "_cleanup_product", cleanup)

    with pytest.raises(RuntimeError, match="primary commit failed"):
        await jobs._execute_prediction_async(
            SESSION, _prediction_plan(), commit_layer=True,
            layer_id="prediction-layer", colormap="viridis",
            cancel_token=SimpleNamespace(cancelled=False),
        )

    assert commit_calls == 3
    ids = [lyr["id"] for lyr in mapspec["layers"]]
    # 任务新建的伴随图层：移除（既有语义）。
    assert "prediction-layer-valid-domain" not in ids
    # 用户原有同名图层与子层：原定义恢复。
    assert "prediction-layer-variance" in ids
    assert "prediction-layer-variance-label" in ids
    restored = next(lyr for lyr in mapspec["layers"]
                    if lyr["id"] == "prediction-layer-variance")
    assert restored["raster_style"] == {"colormap": "magma"} and restored["visible"] is False
    assert restored["source"] == "raster-old-variance"
    # 回滚顺序：valid_domain 先（新层 → Remove），variance 后（旧层 → Upsert）。
    assert isinstance(applied[0], RemoveLayerIntent)
    assert applied[0].layer_id == "prediction-layer-valid-domain"
    assert all(isinstance(i, UpsertLayerIntent) for i in applied[1:])
    assert [i.layer["id"] for i in applied[1:]] == [
        "prediction-layer-variance", "prediction-layer-variance-label"]
    assert applied[1].source_data == {"type": "numeric_raster",
                                      "refId": "ref:old-variance", "dataRevision": 1}


async def test_f318_real_engine_rollback_restores_overwritten_layer(tmp_path, monkeypatch):
    """真实 MapSpec 生命周期引擎：被发布覆盖的既有伴随图层按快照 upsert 恢复，
    任务新建的图层被移除。"""
    import numpy as np
    from rasterio.transform import from_origin

    import app.services.mapspec.store as mapspec_store
    import app.services.scoped_raster_paths as scoped
    import app.services.session_data_protocol as session_protocol
    from app.core.config import settings
    from app.services.gis_harness.method_experiment import prediction_jobs as jobs
    from app.services.raster_authoring.service import (
        _read_mapspec,
        commit_expression,
        current_revision,
    )
    from tests.unit.raster_authoring.helpers import register_raster_ref, write_tif

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(settings, "DATA_DIR", str(data_dir))
    monkeypatch.setattr(mapspec_store, "BASE_STORAGE_DIR", tmp_path / "mapspec", raising=False)
    monkeypatch.setattr(scoped, "scoped_raster_roots", lambda **_kw: [data_dir])
    monkeypatch.setattr(session_protocol, "_conversation_owner_kind", lambda _sid: "none")
    sid = f"f318-real-{uuid.uuid4().hex[:8]}"

    rows, cols = np.mgrid[0:8, 0:8]
    transform = from_origin(10.0, 25.0, 10.0 / 8, 10.0 / 8)

    async def _ref(name: str, offset: float) -> str:
        values = ((rows * 8 + cols) + offset).astype("float32")[None]
        tif = write_tif(data_dir / name, bands=1, width=8, height=8,
                        dtype="float32", values=values, crs="EPSG:4326",
                        transform=transform)
        return await register_raster_ref(sid, tif)

    old_ref = await _ref("old-variance.tif", 100.0)
    new_ref = await _ref("new-variance.tif", 200.0)

    async def _commit(ref: str, layer_id: str, colormap: str) -> None:
        for _ in range(3):
            try:
                await commit_expression(
                    sid, ref, layer_id,
                    {"bands": [1], "stretch": "auto", "colormap": colormap},
                    expected_revision=await current_revision(sid))
                return
            except Exception:  # noqa: BLE001 — 并行测试共享进程内 revision：CAS 重试
                continue
        raise AssertionError("commit_expression kept failing")

    # 用户已有的同名伴随图层（上一次预测留下的 variance 层，magma 色带）。
    await _commit(old_ref, "pred-variance", "magma")
    before = await _read_mapspec(sid)
    old_layer = next(lyr for lyr in before["layers"] if lyr["id"] == "pred-variance")
    assert old_layer["raster_style"]["colormap"] == "magma"
    snapshots = {"pred-variance": await jobs._snapshot_layer_family(sid, "pred-variance")}
    assert snapshots["pred-variance"]["layers"][0]["id"] == "pred-variance"

    # 本次发布：覆盖同名 variance 层，并新建 valid-domain 层；随后回滚。
    await _commit(new_ref, "pred-variance", "viridis")
    await _commit(new_ref, "pred-valid-domain", "gray")
    committed = {"variance": {"layer_id": "pred-variance"},
                 "valid_domain": {"layer_id": "pred-valid-domain"}}
    await jobs._rollback_committed_layers(sid, _prediction_plan(), committed, snapshots)

    after = await _read_mapspec(sid)
    ids = [lyr["id"] for lyr in after["layers"]]
    assert "pred-valid-domain" not in ids                 # 任务新建 → 移除
    restored = next(lyr for lyr in after["layers"] if lyr["id"] == "pred-variance")
    assert restored["raster_style"] == old_layer["raster_style"]   # 原定义恢复
    assert restored["source"] == old_layer["source"]
    assert after["sources"][restored["source"]]["refId"] == old_ref


# ── F314 补充：生产映射器不以 agent_end 作为轮次终态 ──────────────────────


def test_f314_mapper_agent_end_is_not_turn_final():
    from app.services.chat.pi_event_mapper import map_event_to_sse

    assert map_event_to_sse({"type": "agent_end", "willRetry": True, "messages": []}, "s") is None
    assert map_event_to_sse(
        {"type": "agent_end", "willRetry": False,
         "messages": [{"role": "assistant", "content": "partial"}]}, "s") is None
    settled = map_event_to_sse(
        {"type": "agent_settled"}, "s",
        turn_stats=lambda: {"tool_step_count": 1, "final_text": "done"})
    assert settled is not None and "task_complete" in settled


# ── F329：匿名会话目标补全交付 —— owner 凭证句柄 ───────────────────────────


def test_f329_dispatch_spec_persists_credential_handle_never_the_token(monkeypatch):
    import app.core.database as db_mod
    from app.services.gis_harness.goal_repair_execution import store as gr_store

    gr_store.clear_owner_credentials()

    class _Exec:
        def __init__(self, row):
            self._row = row

        def scalar_one_or_none(self):
            return self._row

    class _DB:
        def __init__(self):
            self.row = SimpleNamespace(dispatch_spec=None)

        def execute(self, _stmt):
            return _Exec(self.row)

        def commit(self):
            return None

        def close(self):
            return None

    db = _DB()
    monkeypatch.setattr(db_mod, "SessionLocal", lambda: db)

    token = "anon-owner-token-f329"
    gr_store._write_dispatch_spec(
        7, plan={}, bindings=[], prerequisites={},
        owner={"session_id": "sess-anon", "user_id": "", "owner_token": token},
        selected_action_ids=[], acknowledged_losses=[],
        owner_credential=gr_store.put_owner_credential(token),
    )
    spec = db.row.dispatch_spec
    assert "owner_token" not in spec["owner"]
    assert token not in json.dumps(spec)          # 原始 token 绝不落盘
    handle = spec["owner"]["owner_credential"]
    assert handle and handle != token
    # 同进程 runner 可据此取回；未知句柄 / 无 token 时诚实为空。
    assert gr_store.resolve_owner_credential(handle) == token
    assert gr_store.resolve_owner_credential("bogus-handle") is None
    assert gr_store.put_owner_credential(None) == ""
    gr_store.drop_owner_credential(handle)
    assert gr_store.resolve_owner_credential(handle) is None


async def test_f329_runner_rebuilds_anonymous_owner_token_for_delivery(monkeypatch):
    from app.services.gis_harness.goal_repair_execution import runner as gr_runner
    from app.services.gis_harness.goal_repair_execution import store as gr_store
    from app.services.gis_harness.goal_repair_execution.contracts import (
        DISPOSITION_NEEDS_ACK,
    )

    gr_store.clear_owner_credentials()
    token = "anon-runner-token-f329"
    spec = {
        "owner": {"session_id": "sess-anon", "user_id": "", "org_id": "",
                  "project_id": "", "turn_id": "", "tool_call_id": "",
                  "owner_credential": gr_store.put_owner_credential(token)},
        "prerequisites": {"goal_fingerprint": "fp", "mapspec_revision": 0,
                          "observation_seq": 0, "verdict_before": "partial"},
        "bindings": [{"action_id": "a1", "action": "run_delivery",
                      "requirement_id": "export:geojson",
                      "disposition": DISPOSITION_NEEDS_ACK, "budget_class": "repair",
                      "entry": "submit_data_delivery",
                      "params": {"format": "geojson", "source_ref": "ref:x"}}],
        "selected_action_ids": ["a1"], "acknowledged_losses": [],
    }
    monkeypatch.setattr(gr_store, "read_dispatch_spec", lambda _job_id: spec)

    seen: List[Any] = []

    async def fake_execute_delivery(ctx, _binding, **_kwargs):
        seen.append(ctx.owner_token)
        return {"action_id": "a1", "status": "succeeded"}

    async def fake_fingerprint_now(_sid):
        return "fp"

    async def load_plan(_sid):
        return None

    async def noop_finalize(*_a, **_k):
        return None

    import app.services.gis_harness.loop_budget as loop_budget
    import app.services.gis_harness.map_completion as map_completion
    import app.services.session_plan as session_plan

    monkeypatch.setattr(gr_runner, "execute_delivery", fake_execute_delivery)
    monkeypatch.setattr(gr_runner, "_goal_fingerprint_now", fake_fingerprint_now)
    monkeypatch.setattr(session_plan, "load_session_plan", load_plan)
    monkeypatch.setattr(map_completion, "maybe_finalize_map_product", noop_finalize)
    monkeypatch.setattr(loop_budget, "loop_charge", lambda *_a, **_k: None)  # 同步函数

    class _Handle:
        job_id = 7

        def checkpoint(self):
            return None

        async def progress(self, _pct, _msg):
            return None

    result = await gr_runner._execute_attempt(_Handle())
    assert seen == [token]            # 匿名 attempt 的交付动作拿到了真实凭据
    assert result["outcome"] == "completed"


async def test_f329_waiting_delivery_reconcile_uses_route_verified_token(monkeypatch):
    from app.services.gis_harness.goal_repair_execution import service as gr_service
    from app.services.gis_harness.goal_repair_execution import store as gr_store
    from app.services.gis_harness.goal_repair_execution.contracts import (
        ACTION_SUCCEEDED,
        ACTION_WAITING_DELIVERY,
    )

    gr_store.clear_owner_credentials()
    actions = [{"action_id": "a1", "status": ACTION_WAITING_DELIVERY,
                "job_id": "job-1", "detail": "waiting"}]
    spec = {"bindings": [{"action_id": "a1", "budget_class": "repair"}],
            "owner": {"session_id": "sess-anon", "user_id": "", "owner_credential": ""}}
    monkeypatch.setattr(gr_store, "read_summary", lambda _job_id: {"actions": list(actions)})
    monkeypatch.setattr(gr_store, "write_summary_patch", lambda *_a, **_k: True)
    monkeypatch.setattr(gr_store, "read_dispatch_spec", lambda _job_id: spec)

    async def no_conv_user(_sid):
        return None

    import app.services.data_delivery as data_delivery
    import app.services.gis_harness.loop_budget as loop_budget
    import app.services.gis_harness.map_completion as map_completion

    actors: List[Any] = []

    async def fake_get_job(_job_id, actor):
        actors.append(actor)
        return SimpleNamespace(status="completed",
                               receipt=SimpleNamespace(row_count=3, content_sha256="abc"))

    async def noop(*_a, **_k):
        return None

    monkeypatch.setattr(gr_service, "_conversation_user_id", no_conv_user)
    monkeypatch.setattr(data_delivery, "get_delivery_job", fake_get_job)
    monkeypatch.setattr(map_completion, "maybe_finalize_map_product", noop)
    monkeypatch.setattr(loop_budget, "loop_charge", lambda *_a, **_k: None)  # 同步函数

    view = {"attempt_id": "7", "session_id": "sess-anon", "active": False}
    # 无 user_id、无凭据句柄、路由也未传 token → 维持等待（既有诚实边界）。
    await gr_service._reconcile_waiting_delivery(view)
    assert actors == [] and actions[0]["status"] == ACTION_WAITING_DELIVERY
    # 路由已校验归属的 token → 匿名迟到交付可收口。
    await gr_service._reconcile_waiting_delivery(view, owner_token="route-verified-token")
    assert len(actors) == 1 and actors[0].owner_token == "route-verified-token"
    assert actions[0]["status"] == ACTION_SUCCEEDED


# ── F330：交付源选择 —— 唯一候选 / 需求指定，多候选拒绝静默选择 ─────────────


def test_f330_delivery_source_never_silently_picks_latest_among_many():
    from app.services.gis_harness.goal_repair_execution import bindings as gr_bindings

    chapter = {"analysis_steps": [
        {"capability": "buffer", "status": "done", "bound_ref": "ref:buffer-1"},
        {"capability": "hotspot", "status": "completed", "bound_ref": "ref:hotspot-1"},
    ]}
    # 多个不同完成结果 → 歧义：不选「最后完成」，披露候选。
    ref, candidates, code = gr_bindings.select_delivery_source(chapter)
    assert ref == "" and code == "ambiguous"
    assert candidates == ["ref:buffer-1", "ref:hotspot-1"]
    # 需求显式关联 capability → 只在该范围内选。
    assert gr_bindings.select_delivery_source(
        chapter, {"capability": "hotspot"})[0] == "ref:hotspot-1"
    assert gr_bindings.select_delivery_source(
        chapter, {"capability": "kernel"})[2] == "target_missing"
    assert gr_bindings.select_delivery_source(
        chapter, {"export_source_ref": "ref:buffer-1"})[2] == "explicit_ref"
    # 唯一候选（含同 ref 多行）→ 直接绑定；无分析行退回 map_layers。
    sole = {"analysis_steps": [
        {"capability": "buffer", "status": "done", "bound_ref": "ref:only"},
        {"capability": "buffer2", "status": "done", "bound_ref": "ref:only"},
    ]}
    assert gr_bindings.select_delivery_source(sole) == ("ref:only", ["ref:only"], "sole_ref")
    assert gr_bindings.select_delivery_source(
        {"analysis_steps": [], "map_layers": [
            {"status": "done", "bound_ref": "ref:layer"}]})[0] == "ref:layer"
    assert gr_bindings.select_delivery_source({}) == ("", [], "none")


def test_f330_ambiguous_multi_result_session_binds_needs_user_not_delivery():
    from app.services.gis_harness.goal_repair_execution import bindings as gr_bindings
    from app.services.gis_harness.goal_repair_execution.contracts import (
        DISPOSITION_NEEDS_ACK,
        DISPOSITION_NEEDS_USER,
    )

    plan = {"actions": [{"action": "run_delivery", "requirement_id": "export:geojson",
                         "rule": "delivery_receipt_absent", "side_effect": "write"}]}
    goal = {"requirements": [{"requirement_id": "export:geojson", "kind": "export",
                              "export_format": "geojson", "delivery_expected": True}]}
    chapter = {"analysis_steps": [
        {"capability": "buffer", "status": "done", "bound_ref": "ref:buffer-1"},
        {"capability": "hotspot", "status": "done", "bound_ref": "ref:hotspot-1"},
    ]}
    rows = gr_bindings.adjudicate_actions(plan, stored_goal=goal, chapter=chapter)
    assert rows[0]["disposition"] == DISPOSITION_NEEDS_USER
    assert rows[0]["entry"] == ""
    assert set(rows[0]["params"]["candidates"]) == {"ref:buffer-1", "ref:hotspot-1"}
    assert gr_bindings.executable_selection(rows) == []   # 默认可选集不含它
    # 需求指定 capability 时照常可执行，且绑定的是指定结果。
    goal_named = {"requirements": [{"requirement_id": "export:geojson", "kind": "export",
                                    "export_format": "geojson", "delivery_expected": True,
                                    "capability": "hotspot"}]}
    rows2 = gr_bindings.adjudicate_actions(plan, stored_goal=goal_named, chapter=chapter)
    assert rows2[0]["disposition"] == DISPOSITION_NEEDS_ACK
    assert rows2[0]["params"]["source_ref"] == "ref:hotspot-1"
    assert rows2[0]["params"]["source_selection"] == "capability"


# ── F333：地图操作回执环原子读改写 ────────────────────────────────────────


async def test_f333_concurrent_receipt_persist_never_loses_an_entry():
    from app.services.gis_harness.map_operations import service as mop
    from app.services.gis_harness.map_operations.contracts import RECEIPTS_KEY
    from app.services.session_data import session_data_manager

    lost: List[Any] = []
    for _ in range(8):
        sid = f"f333-{uuid.uuid4().hex[:10]}"
        await session_data_manager.set_map_state(sid, RECEIPTS_KEY, [])
        await asyncio.gather(
            mop._persist_receipt(sid, {"operation_id": "op-a", "status": "committed"}),
            mop._persist_receipt(sid, {"operation_id": "op-b", "status": "committed"}),
        )
        ring = (await session_data_manager.get_map_state(sid)).get(RECEIPTS_KEY) or []
        ids = {r.get("operation_id") for r in ring}
        if ids != {"op-a", "op-b"}:
            lost.append(ids)
    assert lost == []


async def test_f333_backend_without_atomic_mutate_falls_back_to_session_lock(monkeypatch):
    import app.services.session_data as session_data

    from app.services.gis_harness.map_operations import service as mop
    from app.services.gis_harness.map_operations.contracts import RECEIPTS_KEY

    class _SlowBackend:
        """无 mutate_map_state 的后端；读/写都让出执行权，复现读改写交错窗口。"""

        def __init__(self):
            self.state: Dict[str, Any] = {}

        async def get_map_state(self, sid):
            await asyncio.sleep(0)
            return copy.deepcopy(self.state.get(sid, {}))

        async def set_map_state(self, sid, key, value, seq=None):
            await asyncio.sleep(0)
            self.state.setdefault(sid, {})[key] = list(value)
            return True

    backend = _SlowBackend()
    monkeypatch.setattr(session_data, "session_data_manager", backend)
    await asyncio.gather(
        mop._persist_receipt("s", {"operation_id": "op-a", "status": "committed"}),
        mop._persist_receipt("s", {"operation_id": "op-b", "status": "committed"}),
        mop._persist_receipt("s", {"operation_id": "op-c", "status": "committed"}),
    )
    ring = backend.state["s"][RECEIPTS_KEY]
    assert {r["operation_id"] for r in ring} == {"op-a", "op-b", "op-c"}
    # 同 operation_id 重放去重 + drop_receipt 同口径。
    await mop._persist_receipt("s", {"operation_id": "op-a", "status": "committed", "n": 2})
    assert [r["operation_id"] for r in backend.state["s"][RECEIPTS_KEY]].count("op-a") == 1
    assert await mop.drop_receipt("s", "op-b") is True
    assert await mop.drop_receipt("s", "op-b") is False
    assert {r["operation_id"] for r in backend.state["s"][RECEIPTS_KEY]} == {"op-a", "op-c"}


# ── F334：OpenAI 兼容缓存 token 不重复计入 ───────────────────────────────


def test_f334_cached_tokens_are_split_out_of_prompt_tokens():
    from app.services.chat.model_runtime.usage_ledger import build_out_of_band_fact

    fact, status = build_out_of_band_fact(
        {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100,
         "prompt_tokens_details": {"cached_tokens": 800}},
        model="m-f334",
    )
    assert status == "usage_recorded"
    assert fact.usage["input"] == 200 and fact.usage["cacheRead"] == 800
    # 账本四分项之和 == provider 真实总量（此前 1000+800+100 = 1900）。
    assert sum(fact.usage[k] or 0 for k in ("input", "output", "cacheRead", "cacheWrite")) == 1100
    assert fact.usage["totalTokens"] == 1100


def test_f334_estimated_cost_counts_each_prompt_token_once(monkeypatch):
    from app.services.chat.model_runtime import usage_ledger

    monkeypatch.setattr(usage_ledger, "_price_table", lambda: {"m-f334": (2.0, 8.0)})
    fact, _status = usage_ledger.build_out_of_band_fact(
        {"prompt_tokens": 1000, "completion_tokens": 100,
         "prompt_tokens_details": {"cached_tokens": 800}}, model="m-f334")
    # (200 未命中 + 800 命中) × $2/1M + 100 × $8/1M = 2800 micro-USD。
    assert usage_ledger.estimate_cost_micro_usd(fact) == 2800


def test_f334_without_cache_dimension_usage_is_unchanged():
    from app.services.chat.model_runtime.usage_ledger import build_out_of_band_fact

    fact, status = build_out_of_band_fact(
        {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}, model="m")
    assert status == "usage_recorded"
    assert fact.usage["input"] == 100 and fact.usage["cacheRead"] is None
    # 异常 provider（cached > prompt）钳到 prompt，不产生负 input。
    odd, _ = build_out_of_band_fact(
        {"prompt_tokens": 50, "completion_tokens": 5,
         "prompt_tokens_details": {"cached_tokens": 120}}, model="m")
    assert odd.usage["input"] == 0 and odd.usage["cacheRead"] == 50


# ── F335：并发分叉在 source 会话锁内判重/建行/落索引 ──────────────────────


class _FakeSessionStore:
    def __init__(self):
        self._store: Dict[str, Dict[str, Any]] = {}
        self._aliases: Dict[str, Dict[str, str]] = {}

    async def resolve_alias(self, sid, ref_or_alias):
        return self._aliases.get(sid, {}).get(ref_or_alias, ref_or_alias)

    async def store(self, sid, data, prefix="data"):
        ref = f"ref:{prefix}-{uuid.uuid4().hex[:16]}"
        self._store.setdefault(sid, {})[ref] = data
        return ref

    async def set_alias(self, sid, ref_id, alias):
        self._aliases.setdefault(sid, {})[alias] = ref_id

    async def get(self, sid, ref_id_or_alias):
        ref = await self.resolve_alias(sid, ref_id_or_alias)
        return self._store.get(sid, {}).get(ref)


@pytest.fixture()
async def _fork_env(tmp_path, monkeypatch):
    import app.services.chat.continuation_checkpoint as cc
    import app.services.chat.decision_log as dl
    import app.services.session_data as sd
    from app.models.db_model import Base, ChatTurnRuntime, Conversation
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    store = _FakeSessionStore()
    monkeypatch.setattr(sd, "session_data_manager", store)
    monkeypatch.setattr(cc, "_default_store", lambda: store)
    monkeypatch.setattr(dl, "_LOG_PATH", tmp_path / "fork-decisions.jsonl")

    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'fork.db'}",
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    src = f"src-{uuid.uuid4().hex[:8]}"
    turn = "turn-f335-1"
    async with factory() as db:
        db.add(Conversation(id=src, user_id="u-f335", title="source"))
        db.add(ChatTurnRuntime(
            session_id=src, turn_id=turn, requested_model="m", effective_model="m",
            tokens_input=10, tokens_output=5, tokens_cache_read=0,
            tokens_cache_write=0, tokens_total=15, cost_total=None,
            cost_source="unknown", status="applied",
        ))
        await db.commit()
    yield factory, store, src, turn
    await engine.dispose()


async def test_f335_concurrent_forks_of_same_turn_create_one_fork(_fork_env, monkeypatch):
    import app.services.chat.session_fork as sf
    import app.services.distributed_lock as dl

    factory, store, src, turn = _fork_env
    lock_scopes: List[str] = []
    real_lock = dl.mutation_session_lock

    @contextlib.asynccontextmanager
    async def spy_lock(session_id, **kwargs):
        lock_scopes.append(session_id)
        async with real_lock(session_id, **kwargs) as lock:
            yield lock

    monkeypatch.setattr(dl, "mutation_session_lock", spy_lock)
    under_lock: List[bool] = []
    real_append = sf._append_fork_index

    async def spy_append(source_session_id, entry):
        under_lock.append(lock_scopes.count(source_session_id) > 0)
        return await real_append(source_session_id, entry)

    monkeypatch.setattr(sf, "_append_fork_index", spy_append)

    async def fork():
        async with factory() as db:
            return await sf.fork_session_from_turn(
                db, source_session_id=src, turn_id=turn,
                user_id="u-f335", owner_token=None,
            )

    first, second = await asyncio.gather(fork(), fork())
    # 判重/建行/索引更新全部在 source 的 mutation_session_lock 内。
    assert src in lock_scopes and under_lock and all(under_lock)
    # 幂等：同 (source, turn) 并发分叉只建一个会话，另一方复用。
    assert first["session_id"] == second["session_id"]
    assert sorted([first["idempotent"], second["idempotent"]]) == [False, True]
    index = await sf._load_fork_index(src)
    assert [e["turn_id"] for e in index] == [turn]


# ── F336：空闲驱逐不清零累计预算计数 ────────────────────────────────────


def _f336_ledger():
    from app.services.governor.contract import ResourceBudget
    from app.services.governor.session_budget import SessionBudgetLedger

    ledger = SessionBudgetLedger({"session": ResourceBudget(
        scope="session", scope_id="session",
        limits={_dim("OUTPUT_TOKENS"): 1000}, provisional=False)})
    ledger._MAX_SESSION_LEDGERS = 2
    ledger._EVICT_TO = 1
    ledger._KEEP_ARCHIVE_MULTIPLIER = 8
    return ledger


def _dim(name: str):
    from app.services.governor.contract import Dimension
    return Dimension[name]


def test_f336_evicted_session_keeps_cumulative_usage_for_hard_budget():
    from app.services.governor.contract import (
        Dimension,
        DimValue,
        ResourceClass,
        ResourceDemand,
        ResourceEstimate,
    )

    ledger = _f336_ledger()
    ledger.record_output_tokens("victim", "t1", 900)
    # 制造更多空闲会话把 victim 逐出账本（容量 2 → 回落到 1）。
    for i in range(3):
        ledger.record_output_tokens(f"other-{i}", f"to-{i}", 10)
    assert "victim" not in ledger._ledgers["session"]

    demand = ResourceDemand(
        session_id="victim",
        estimate=ResourceEstimate(
            resource_class=ResourceClass.LIGHT,
            dims={Dimension.OUTPUT_TOKENS: DimValue.known(200)}))
    violations = ledger.projection_violations(demand, {Dimension.OUTPUT_TOKENS: 200.0})
    assert violations and violations[0].scope == "session"
    assert violations[0].provisional is False        # 硬预算仍硬拒
    # 重新建账时累计回灌（900 + 50），snapshot 如实可见。
    ledger.record_output_tokens("victim", "t2", 50)
    assert ledger.snapshot("victim", "t2")["session"]["cumulative"]["output_tokens"] == 950


def test_f336_eviction_preserves_turn_cumulative_and_bounds_keep(caplog):
    from app.services.governor.session_budget import SessionBudgetLedger

    ledger = SessionBudgetLedger({})
    ledger._MAX_TRANSIENT_LEDGERS = 3
    ledger._EVICT_TRANSIENT_TO = 1
    ledger._KEEP_ARCHIVE_MULTIPLIER = 8
    ledger.record_output_tokens("s", "turn-a", 100)
    for i in range(6):
        ledger.record_output_tokens("s", f"turn-{i}", 10)
    assert "turn-a" not in ledger._ledgers["turn"]
    assert ledger.snapshot("s", "turn-a")["turn"]["cumulative"]["output_tokens"] == 100

    # 保留区也有界：溢出按最近活动淘汰最旧者并告警（真正的丢失点必须可见）。
    tight = SessionBudgetLedger({})
    tight._MAX_TRANSIENT_LEDGERS = 3
    tight._EVICT_TRANSIENT_TO = 1
    tight._KEEP_ARCHIVE_MULTIPLIER = 1        # cap = 3
    with caplog.at_level("WARNING"):
        tight.record_output_tokens("s", "turn-a", 100)
        for i in range(12):
            tight.record_output_tokens("s", f"turn-{i}", 10)
    assert len(tight._cumulative_keep["turn"]) <= tight._keep_cap_for("turn")
    assert any("cumulative budget keep overflow" in r.message for r in caplog.records)


# ── F353：>128 产物时 output_changed 与产品指纹同口径 ─────────────────────


def test_f353_output_change_beyond_128_detected_through_product_identity():
    from app.services.map_product_service import (
        MapProductService,
        compute_product_fingerprint,
    )

    base = [f"fp-{i:04d}" for i in range(130)]
    changed = list(base)
    changed[129] = "fp-9999"      # 排序后仍在截断窗口之外

    def row(fps):
        fp = compute_product_fingerprint(
            input_dataset_fingerprints={}, run_manifest={}, mapspec_fingerprint="mspec",
            artifact_fingerprints=fps)
        return SimpleNamespace(
            version_no=1, input_dataset_fingerprints={}, compute_plan=[],
            output_fingerprints=sorted(fps)[:128], mapspec_fingerprint="mspec",
            product_fingerprint=fp)

    prev, curr = row(base), row(changed)
    assert prev.output_fingerprints == curr.output_fingerprints     # 截断列表相等
    assert prev.product_fingerprint != curr.product_fingerprint     # 身份却变了

    def current(r):
        return {"input_dataset_fingerprints": {}, "run_manifest": {},
                "mapspec_fingerprint": "mspec",
                "artifact_fingerprints": list(r.output_fingerprints),
                "product_fingerprint": r.product_fingerprint}

    assert MapProductService.diff_versions(prev, current(curr))["output_changed"] is True
    # 同一完整集合（顺序不同）→ 不变；≤128 的既有口径不受影响。
    same = row(list(reversed(base)))
    assert MapProductService.diff_versions(prev, current(same))["output_changed"] is False
    small_prev = SimpleNamespace(version_no=1, input_dataset_fingerprints={}, compute_plan=[],
                                 output_fingerprints=["a", "b"], mapspec_fingerprint="m",
                                 product_fingerprint=None)
    assert MapProductService.diff_versions(
        small_prev, {"input_dataset_fingerprints": {}, "run_manifest": {},
                     "mapspec_fingerprint": "m", "artifact_fingerprints": ["a", "b"]}
    )["output_changed"] is False
    # pairwise 投影携带身份指纹（版本工作区 diff 走同一口径）。
    projected = MapProductService._stored_version_diff_input(curr)
    assert projected["product_fingerprint"] == curr.product_fingerprint


def test_f353_record_version_reports_change_only_at_artifact_129():
    from app.core.database import SessionLocal
    from app.services.map_product_service import MapProductService
    from tests.unit.test_map_product_lifecycle_v2 import make_lifecycle_project

    project_id, _versions = make_lifecycle_project()
    artifacts = [{"id": f"a{i}", "content_fingerprint": f"fp_{i:03d}"} for i in range(130)]
    with SessionLocal() as s:
        v_big = MapProductService.record_version(
            s, project_id, run_manifest={"steps": [], "artifacts": artifacts})
        assert len(v_big.output_fingerprints) == 128
        bumped = [dict(a) for a in artifacts]
        bumped[128]["content_fingerprint"] = "fp_999"
        v_next = MapProductService.record_version(
            s, project_id, run_manifest={"steps": [], "artifacts": bumped})
        assert v_next.output_fingerprints == v_big.output_fingerprints
        assert v_next.product_fingerprint != v_big.product_fingerprint
        assert v_next.diff_summary["output_changed"] is True
