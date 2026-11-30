"""批次计划器单测（WP1）：请求 → 有界 BatchPlan，零写。

真实 compile/registry/draft 链（轻依赖：无 driver 执行、无 matplotlib）；
session ref 走真实 session_data_manager（测试内 Memory store）。
"""
from __future__ import annotations

import asyncio
import os
import tempfile

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.schemas.batch_production_schema import BatchRunRequest


def _factory():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = create_engine(
        f"sqlite:///{path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _model_doc_params() -> dict:
    """三参数模型：缓冲距离 + 类别字段 + 输出标题（覆盖 number/field/string）。"""
    return {
        "schema_version": "1",
        "name": "设施缓冲分类统计",
        "description": "批次计划测试模型",
        "source": {"kind": "manual", "ref": ""},
        "params": [
            {"name": "buf_m", "kind": "number", "label": "缓冲距离(米)",
             "required": False, "default": {"value": 50},
             "minimum": 1, "maximum": 10000, "unit": "m"},
            {"name": "title", "kind": "string", "label": "标题",
             "required": False, "default": {"value": "batch"}},
        ],
        "nodes": [
            {"node_id": "facilities", "kind": "data_input", "role": "subject",
             "title": "设施点"},
            {"node_id": "buffered", "kind": "transform",
             "transform_op": "buffer",
             "params": {"values": {"distance": {"value": "$param:buf_m"},
                                   "unit": {"value": "m"}}}},
            {"node_id": "by_category", "kind": "analysis",
             "capability": "category_breakdown",
             "params": {"values": {"field": {"value": "category"}}}},
            {"node_id": "stats_out", "kind": "output"},
        ],
        "edges": [
            {"from_node": "facilities", "from_port": "subject",
             "to_node": "buffered", "to_port": "in"},
            {"from_node": "buffered", "from_port": "out",
             "to_node": "by_category", "to_port": "in"},
            {"from_node": "by_category", "from_port": "out",
             "to_node": "stats_out", "to_port": "in"},
        ],
        "output_node_ids": ["stats_out"],
    }


def _publish(svc, slug: str = "batch_plan_model", project_id: str = "proj-1"):
    from app.schemas.model_authoring_schema import ModelDocument

    doc = ModelDocument.model_validate(_model_doc_params())
    created = asyncio.run(svc.create_draft(
        project_id=project_id, model_slug=slug, document=doc,
        created_by="tester"))
    pub = asyncio.run(svc.publish_model(
        project_id=project_id, model_slug=slug, owner_scope="u:abc",
        change="major"))
    return created, pub


def _store_ref(session_id: str = "src-sess", payload: dict | None = None) -> str:
    from app.services.session_data import session_data_manager

    fc = payload or {"type": "FeatureCollection", "features": [
        {"type": "Feature",
         "geometry": {"type": "Point", "coordinates": [116.4, 39.9]},
         "properties": {"category": "a", "id": 1}}]}
    return asyncio.run(session_data_manager.store(session_id, fc))


@pytest.fixture
def env():
    fac = _factory()
    from app.services.workflow_runtime import service as SV
    from app.services.workflow_runtime.registry import PackageRegistry
    from app.services.workflow_runtime.reuse import ReuseIndex
    from app.services.workflow_runtime.store import InstanceStore
    from app.services.model_authoring.service import ModelAuthoringService
    from app.services.model_authoring.store import ModelDraftStore
    from app.services.batch_production import planner as PL

    runtime = SV.WorkflowRuntimeService(
        store=InstanceStore(factory=fac),
        registry=PackageRegistry(factory=fac),
        reuse_index=ReuseIndex(factory=fac))
    svc = ModelAuthoringService(
        store=ModelDraftStore(session_factory=fac), runtime=runtime)
    planner = PL.BatchPlanner(
        authoring=svc, runtime=runtime,
        max_children=PL.MAX_PLAN_CHILDREN_DEFAULT)
    return svc, runtime, planner, fac


def _request(**over) -> dict:
    base = {
        "model_slug": "batch_plan_model",
        "project_id": "proj-1",
        "source_session_id": "src-sess",
        "children": [
            {"key": "d_a", "param_values": {"buf_m": 500, "title": "A区"},
             "input_bindings": {"facilities": "ref:will-be-created"},
             "labels": {"region": "A"}},
            {"key": "d_b", "param_values": {"buf_m": 1000, "title": "B区"},
             "input_bindings": {"facilities": "ref:will-be-created"},
             "labels": {"region": "B"}},
        ],
    }
    base.update(over)
    return base


class TestBatchPlannerHappyPath:
    def test_plan_ok(self, env) -> None:
        svc, runtime, planner, fac = env
        _publish(svc)
        ref = _store_ref()
        req = BatchRunRequest(**_request(
            children=[{"key": "d_a", "param_values": {"buf_m": 500},
                       "input_bindings": {"facilities": ref},
                       "labels": {"region": "A"}},
                      {"key": "d_b", "param_values": {"buf_m": 1000},
                       "input_bindings": {"facilities": ref},
                       "labels": {"region": "B"}}]))
        plan = asyncio.run(planner.build_plan(req, owner_scope="u:abc"))

        assert plan["fingerprint"], "32-hex"
        assert len(plan["fingerprint"]) == 32
        assert plan["package"]["package_id"] == "umodel_batch_plan_model"
        assert plan["package"]["published"] is True
        assert plan["counts"]["children"] == 2
        # 数据需求：facilities 角色 satisfied（ref 在源会话可读）
        demand = {d["node_id"]: d for d in plan["data_demand"]}
        assert demand["facilities"]["state"] == "satisfied"
        assert demand["facilities"]["satisfied_children"] == 2
        # 预览含逐 child 明细（≤ PREVIEW_DETAIL_LIMIT）
        assert len(plan["children_preview"]) == 2
        assert plan["children_preview"][0]["status"] == "planned"
        # 预算回显
        assert plan["budget"]["max_concurrency"] == 2
        assert plan["budget"]["deadline_per_child_s"] == 300

    def test_plan_zero_writes_instances(self, env) -> None:
        svc, runtime, planner, fac = env
        _publish(svc)
        ref = _store_ref()
        req = BatchRunRequest(**_request(
            children=[{"key": "d_a", "param_values": {"buf_m": 500},
                       "input_bindings": {"facilities": ref}}]))
        asyncio.run(planner.build_plan(req, owner_scope="u:abc"))
        # 零写：无实例行产生
        rows = runtime.store.list_owner_instances("u:abc")
        assert rows == []

    def test_axes_plan_expands(self, env) -> None:
        svc, runtime, planner, fac = env
        _publish(svc)
        _store_ref()  # axes 展开未绑定 ref —— 预期数据需求 not_searched
        req = BatchRunRequest(**_request(
            children=None,
            axes=[{"name": "buf_m", "values": [500, 1000, 2000]}],
            expand_mode="cartesian"))
        plan = asyncio.run(planner.build_plan(req, owner_scope="u:abc"))
        assert plan["counts"]["children"] == 3
        assert plan["children_preview"][0]["key"] == "buf_m=500"
        # 展开的 child 未声明 input_bindings → 数据需求 not_searched
        demand = {d["node_id"]: d for d in plan["data_demand"]}
        assert demand["facilities"]["state"] == "not_searched"


class TestBatchPlannerTypedRejects:
    def test_unpublished_model(self, env) -> None:
        svc, runtime, planner, fac = env
        req = BatchRunRequest(**_request(
            model_slug="never_published"))
        from app.services.batch_production.planner import BatchPlanError
        with pytest.raises(BatchPlanError) as ei:
            asyncio.run(planner.build_plan(req, owner_scope="u:abc"))
        assert ei.value.code == "MODEL_NOT_PUBLISHED"

    def test_unknown_param_typed(self, env) -> None:
        svc, runtime, planner, fac = env
        _publish(svc)
        ref = _store_ref()
        req = BatchRunRequest(**_request(
            children=[{"key": "bad", "param_values": {"nope": 1},
                       "input_bindings": {"facilities": ref}}]))
        from app.services.batch_production.planner import BatchPlanError
        with pytest.raises(BatchPlanError) as ei:
            asyncio.run(planner.build_plan(req, owner_scope="u:abc"))
        assert ei.value.code == "PARAM_INVALID"
        assert "nope" in ei.value.detail

    def test_required_param_missing(self, env) -> None:
        svc, runtime, planner, fac = env
        # 发布一个必填参数模型
        doc = _model_doc_params()
        doc["params"][0]["required"] = True
        doc["params"][0].pop("default")
        from app.schemas.model_authoring_schema import ModelDocument
        asyncio.run(svc.create_draft(
            project_id="proj-1", model_slug="req_param_model",
            document=ModelDocument.model_validate(doc), created_by="t"))
        asyncio.run(svc.publish_model(
            project_id="proj-1", model_slug="req_param_model",
            owner_scope="u:abc", change="major"))
        req = BatchRunRequest(**_request(model_slug="req_param_model",
                                         children=[
            {"key": "x", "param_values": {},
             "input_bindings": {"facilities": "ref:x"}}]))
        from app.services.batch_production.planner import BatchPlanError
        with pytest.raises(BatchPlanError) as ei:
            asyncio.run(planner.build_plan(req, owner_scope="u:abc"))
        assert ei.value.code == "PARAM_INVALID"
        assert "REQUIRED_PARAM_MISSING" in ei.value.detail

    def test_ref_not_readable_in_source_session(self, env) -> None:
        svc, runtime, planner, fac = env
        _publish(svc)
        req = BatchRunRequest(**_request(
            children=[{"key": "d_a", "param_values": {"buf_m": 500},
                       "input_bindings": {"facilities": "ref:missing"}}]))
        from app.services.batch_production.planner import BatchPlanError
        with pytest.raises(BatchPlanError) as ei:
            asyncio.run(planner.build_plan(req, owner_scope="u:abc"))
        assert ei.value.code == "REF_NOT_AVAILABLE"

    def test_draft_deleted_with_params_unresolvable(self, env) -> None:
        svc, runtime, planner, fac = env
        _publish(svc)
        draft = asyncio.run(svc.get_draft("proj-1", "batch_plan_model"))
        asyncio.run(svc.delete_draft(
            project_id="proj-1", model_slug="batch_plan_model",
            expected_revision=draft["revision_no"]))
        ref = _store_ref()
        req = BatchRunRequest(**_request(
            children=[{"key": "d_a", "param_values": {"buf_m": 500},
                       "input_bindings": {"facilities": ref}}]))
        from app.services.batch_production.planner import BatchPlanError
        with pytest.raises(BatchPlanError) as ei:
            asyncio.run(planner.build_plan(req, owner_scope="u:abc"))
        assert ei.value.code == "PARAMS_UNRESOLVABLE"


class TestBatchPlannerBoundedPreview:
    def test_preview_truncated_beyond_detail_limit(self, env) -> None:
        svc, runtime, planner, fac = env
        _publish(svc)
        ref = _store_ref()
        kids = [{"key": f"k{i:03d}", "param_values": {"buf_m": 100 + i},
                 "input_bindings": {"facilities": ref}}
                for i in range(40)]
        req = BatchRunRequest(**_request(children=kids))
        plan = asyncio.run(planner.build_plan(req, owner_scope="u:abc"))
        from app.schemas.batch_production_schema import PREVIEW_DETAIL_LIMIT
        assert len(plan["children_preview"]) == PREVIEW_DETAIL_LIMIT
        assert plan["counts"]["children"] == 40
        assert plan["counts"]["preview_truncated"] is True

    def test_duplicate_combo_warning(self, env) -> None:
        svc, runtime, planner, fac = env
        _publish(svc)
        ref = _store_ref()
        req = BatchRunRequest(**_request(
            children=[{"key": "same1", "param_values": {"buf_m": 500},
                       "input_bindings": {"facilities": ref}},
                      {"key": "same2", "param_values": {"buf_m": 500},
                       "input_bindings": {"facilities": ref}}]))
        plan = asyncio.run(planner.build_plan(req, owner_scope="u:abc"))
        assert any("identical" in w for w in plan["warnings"]), plan["warnings"]

    def test_region_disjoint_false_blocks_sum(self, env) -> None:
        svc, runtime, planner, fac = env
        _publish(svc)
        ref = _store_ref()
        ref = _store_ref()
        ref = _store_ref()
        req = BatchRunRequest(**_request(children=[
            {"key": "d_a", "param_values": {"buf_m": 500},
             "input_bindings": {"facilities": ref}},
            {"key": "d_b", "param_values": {"buf_m": 1000},
             "input_bindings": {"facilities": ref}}]))
        plan = asyncio.run(planner.build_plan(req, owner_scope="u:abc"))
        assert plan["summary_plan"]["region_disjoint"] is False
        assert plan["summary_plan"]["cross_child_sum_allowed"] is False
