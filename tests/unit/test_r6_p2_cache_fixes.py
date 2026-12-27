"""R6 P2 cache 批次（issue #2530：F317 / F340 / F346 / F358）后端回归测试。

前端条目（F363 / F358 面板 / F359）的回归在 colocated vitest：
- frontend/lib/temporal-map/linkage.r6.test.ts（F363）
- frontend/components/batch/batch-run-panel.r6.test.tsx（F358）
- frontend/lib/interaction/outbox.r6.test.ts（F359）
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

# ═══════════════════════════════ F317 ═════════════════════════════════════
# 公共 API 缓存键不含表示类型：先取文本再取 JSON 返回 {"_text": ...} 信封。
# ═════════════════════════════════════════════════════════════════════════


URL = "https://raw.githubusercontent.com/owid/energy-data/master/owid-energy-data.csv"


@pytest.fixture
def clean_cache(monkeypatch):
    """每个用例独占进程内缓存；缺省不落盘。"""
    from app.lib import public_api_cache

    monkeypatch.delenv("PUBLIC_API_CACHE_DIR", raising=False)
    public_api_cache.clear_memory_cache()
    yield public_api_cache
    public_api_cache.clear_memory_cache()


def _stub_upstream(monkeypatch, *, json_doc: Any, text: str) -> dict[str, list[str]]:
    """替换 cached_get_json / cached_get_text 依赖的两个上游，并记录回源次数。"""
    import app.services.provider_health as ph

    calls: dict[str, list[str]] = {"json": [], "text": []}

    async def _fake_json(provider, url, params=None, **kwargs):
        calls["json"].append(url)
        return json_doc

    async def _fake_text(provider, url, **kwargs):
        calls["text"].append(url)
        return text

    monkeypatch.setattr("app.lib.public_api_cache.tracked_provider_get", _fake_json)
    # cached_get_text 在函数体内惰性导入 → 打在源模块上。
    monkeypatch.setattr(ph, "tracked_provider_get_text", _fake_text)
    return calls


async def test_f317_text_then_json_same_url_never_returns_text_envelope(clean_cache, monkeypatch):
    """同一 TTL 内先 fetch_external_table 再 fetch_external_json 同一 URL：后者必须拿到 JSON。"""
    calls = _stub_upstream(monkeypatch, json_doc={"ok": True, "rows": [1, 2]}, text="a,b\n1,2\n")

    text = await clean_cache.cached_get_text("owid", URL)
    assert text == "a,b\n1,2\n"
    # 修复前：命中同键的 {"_text": "<raw>"} 并当作 JSON 数据返回（成功信封）。
    data = await clean_cache.cached_get_json("owid", URL)
    assert data == {"ok": True, "rows": [1, 2]}
    assert calls == {"json": [URL], "text": [URL]}
    # 两种表示各自命中，互不覆盖。
    assert await clean_cache.cached_get_text("owid", URL) == "a,b\n1,2\n"
    assert await clean_cache.cached_get_json("owid", URL) == {"ok": True, "rows": [1, 2]}
    assert calls == {"json": [URL], "text": [URL]}
    assert clean_cache.cache_stats()["entries"] == 2


async def test_f317_json_then_text_same_url_both_cached_independently(clean_cache, monkeypatch):
    calls = _stub_upstream(monkeypatch, json_doc=[{"id": 1}], text="x,y\n")

    assert await clean_cache.cached_get_json("owid", URL) == [{"id": 1}]
    # 修复前：文本路径撞上同键的 JSON 条目 → 不命中（每次回源），且互相驱逐。
    assert await clean_cache.cached_get_text("owid", URL) == "x,y\n"
    assert await clean_cache.cached_get_text("owid", URL) == "x,y\n"
    assert await clean_cache.cached_get_json("owid", URL) == [{"id": 1}]
    assert calls == {"json": [URL], "text": [URL]}


async def test_f317_legacy_text_envelope_under_json_key_is_not_a_hit(clean_cache, monkeypatch, tmp_path):
    """修复前的进程按 JSON 键落盘的文本信封：对 JSON 路径必须按未命中回源。"""
    monkeypatch.setenv("PUBLIC_API_CACHE_DIR", str(tmp_path))
    calls = _stub_upstream(monkeypatch, json_doc={"legacy": "re-fetched"}, text="a,b\n")
    now = time.time()
    legacy_key = clean_cache.cache_key("owid", URL)  # 修复前 cached_get_text 用的就是它
    disk_name = clean_cache._disk_file_name(legacy_key)
    (tmp_path / disk_name).write_text(json.dumps({
        "url": URL, "fetched_at": now, "expires_at": now + 3600, "ttl_s": 3600,
        "data": {"_text": "a,b\n"},
    }), encoding="utf-8")

    data = await clean_cache.cached_get_json("owid", URL)
    assert data == {"legacy": "re-fetched"}
    assert calls["json"] == [URL]
    # 回源结果以 JSON 身份覆写同一条目 → 第二次是真命中。
    assert await clean_cache.cached_get_json("owid", URL) == {"legacy": "re-fetched"}
    assert calls["json"] == [URL]
    assert clean_cache.cache_stats()["hits"] == 1


def test_f317_cache_key_namespaces_by_kind_and_json_key_stays_historical():
    from app.lib.public_api_cache import KIND_JSON, KIND_TEXT, cache_key

    historical = f"owid_{hashlib.sha256(URL.encode()).hexdigest()[:24]}"
    assert cache_key("owid", URL) == historical
    assert cache_key("owid", URL, kind=KIND_JSON) == historical
    text_key = cache_key("owid", URL, kind=KIND_TEXT)
    assert text_key != historical
    # 键形状不变（{safe provider}_{24 hex}）：既有解析 rsplit('_', 1) 的消费者不受影响。
    assert re.fullmatch(r"owid_[0-9a-f]{24}", text_key)
    assert cache_key("owid", URL, kind=KIND_TEXT) == text_key
    assert cache_key("osrm", URL, kind=KIND_TEXT) != text_key


# ═══════════════════════════════ F340 ═════════════════════════════════════
# OD 流产品新鲜度只比对 OD 源修订：节点表更新后旧产品仍被判新鲜并可应用。
# ═════════════════════════════════════════════════════════════════════════


def _od_rows():
    return {"type": "od_table", "rows": [
        {"origin_id": "A", "destination_id": "B", "origin_lng": 104.0,
         "origin_lat": 30.0, "destination_lng": 104.1, "destination_lat": 30.1, "trips": 8},
        {"origin_id": "B", "destination_id": "A", "origin_lng": 104.1,
         "origin_lat": 30.1, "destination_lng": 104.0, "destination_lat": 30.0, "trips": 3},
    ]}


def _node_rows(*, label_b: str = "Beta"):
    """显式节点表：坐标须与 OD 行内坐标一致（builder 对冲突坐标 typed 拒绝），
    节点表以 ``name`` 覆盖行内端点名称 —— 改名即可让旧产品的节点属性失真。"""
    return {"rows": [
        {"node_id": "A", "node_lng": 104.0, "node_lat": 30.0, "name": "Alpha"},
        {"node_id": "B", "node_lng": 104.1, "node_lat": 30.1, "name": label_b},
    ]}


async def _flow_session(*, with_nodes: bool = True):
    from app.services.session_data import session_data_manager

    sid = f"flow-f340-{uuid.uuid4().hex[:8]}"
    source_ref = await session_data_manager.store(sid, _od_rows(), prefix="bench")
    await session_data_manager.set_alias(sid, source_ref, "odt")
    node_ref = None
    if with_nodes:
        node_ref = await session_data_manager.store(sid, _node_rows(), prefix="flow-nodes")
        await session_data_manager.set_alias(sid, node_ref, "nodes")
    return sid, source_ref, node_ref


def _flow_config(**updates):
    from app.services.flow_product.contracts import FlowProductConfig

    values = {
        "od_table_ref": "odt", "weight_field": "trips", "weight_unit": "trips",
        "geometry": "curve", "top_n": 10,
    }
    values.update(updates)
    return FlowProductConfig(**values)


async def test_f340_product_persists_nodes_source_identity():
    from app.services.flow_product.service import preview, query_flow_product
    from app.services.session_data import session_data_manager

    sid, _source_ref, node_ref = await _flow_session()
    result = await preview(sid, _flow_config(node_table_ref="nodes"))
    product = await session_data_manager.get(sid, result["product_ref"])
    assert product["nodes_source_ref"] == node_ref
    assert product["nodes_source_revision"] == 1
    assert result["source_revision"] == 1

    # 无节点表的产品：无节点准据可比对，字段如实为空（既有 OD 检查不变）。
    plain_sid, _, _ = await _flow_session(with_nodes=False)
    plain = await preview(plain_sid, _flow_config())
    plain_product = await session_data_manager.get(plain_sid, plain["product_ref"])
    assert plain_product["nodes_source_ref"] is None
    assert not plain_product["nodes_source_revision"]  # 无节点表 → 0（falsy）
    # 向后兼容边界：修复前的旧产品 / 无节点表产品没有节点准据 → 查询照常可用。
    plain_product.pop("nodes_source_ref", None)
    plain_product.pop("nodes_source_revision", None)
    await session_data_manager.overwrite(plain_sid, plain["product_ref"], plain_product)
    assert (await query_flow_product(plain_sid, plain["product_ref"], kind="product"))["success"] is True
    await session_data_manager.clear_session(sid)
    await session_data_manager.clear_session(plain_sid)


async def test_f340_node_table_overwrite_stales_query_and_apply_of_old_product():
    """OD 表不变、节点表被覆盖：旧 product_ref 不得继续查询成功 / 被应用。"""
    from app.services.flow_product.service import (
        FlowServiceError, apply_flow_product_preview, preview, query_flow_product)
    from app.services.session_data import session_data_manager

    sid, source_ref, node_ref = await _flow_session()
    first = await preview(sid, _flow_config(node_table_ref="nodes"))
    assert first["cache_hit"] == "miss"
    assert first["can_apply"]

    await session_data_manager.overwrite(sid, node_ref, _node_rows(label_b="Beta renamed"))
    descriptor = await session_data_manager.get_ref_descriptor(sid, source_ref)
    assert int(descriptor["content_revision"]) == 1  # OD 源确实没变

    # 修复前：只比对 OD 修订 → 旧产品仍「新鲜」。
    with pytest.raises(FlowServiceError, match="Node table changed") as exc_info:
        await query_flow_product(sid, first["product_ref"], kind="product")
    assert exc_info.value.code == "FLOW_SOURCE_STALE"

    applied = await apply_flow_product_preview(
        sid, first["product_ref"], expected_revision=first["mapspec_revision"])
    assert applied["success"] is False
    assert applied["error_code"] == "FLOW_SOURCE_STALE"
    assert "node table" in applied["message"].lower()

    # 重新预览：按新节点表重算，新产品可查询、可应用。
    fresh = await preview(sid, _flow_config(node_table_ref="nodes"))
    assert fresh["cache_hit"] == "miss"
    assert fresh["product_ref"] != first["product_ref"]
    assert (await query_flow_product(sid, fresh["product_ref"], kind="product"))["success"] is True
    ok = await apply_flow_product_preview(
        sid, fresh["product_ref"], expected_revision=fresh["mapspec_revision"])
    assert ok["success"], ok.get("message")
    await session_data_manager.clear_session(sid)


async def test_f340_restyle_cache_path_carries_nodes_identity():
    """analysis 缓存复用（仅改样式）落的产品同样记录节点表准据身份。"""
    from app.services.flow_product.service import FlowServiceError, preview, query_flow_product
    from app.services.session_data import session_data_manager

    sid, _source_ref, node_ref = await _flow_session()
    await preview(sid, _flow_config(node_table_ref="nodes"))
    restyled = await preview(sid, _flow_config(
        node_table_ref="nodes", width_max_px=12, palette=["#000000", "#ffffff"]))
    assert restyled["cache_hit"] == "analysis"
    product = await session_data_manager.get(sid, restyled["product_ref"])
    assert product["nodes_source_ref"] == node_ref
    assert product["nodes_source_revision"] == 1

    await session_data_manager.overwrite(sid, node_ref, _node_rows(label_b="Beta renamed"))
    with pytest.raises(FlowServiceError, match="Node table changed"):
        await query_flow_product(sid, restyled["product_ref"], kind="product")
    await session_data_manager.clear_session(sid)


async def test_f340_node_revision_bump_stales_even_when_content_is_unchanged():
    """与 OD 源同语义：比对的是修订号（可覆盖 ref 的权威身份），不做内容豁免。"""
    from app.services.flow_product.service import FlowServiceError, preview, query_flow_product
    from app.services.session_data import session_data_manager

    sid, _source_ref, node_ref = await _flow_session()
    result = await preview(sid, _flow_config(node_table_ref="nodes"))
    await session_data_manager.overwrite(sid, node_ref, _node_rows())  # 同内容、新修订
    with pytest.raises(FlowServiceError) as exc_info:
        await query_flow_product(sid, result["product_ref"], kind="product")
    assert exc_info.value.code == "FLOW_SOURCE_STALE"
    await session_data_manager.clear_session(sid)


async def test_f340_node_table_deleted_apply_refuses_not_found():
    from app.services.flow_product.service import apply_flow_product_preview, preview
    from app.services.session_data import session_data_manager

    sid, _source_ref, node_ref = await _flow_session()
    result = await preview(sid, _flow_config(node_table_ref="nodes"))
    assert await session_data_manager.delete_ref(sid, node_ref) is True

    applied = await apply_flow_product_preview(
        sid, result["product_ref"], expected_revision=result["mapspec_revision"])
    assert applied["success"] is False
    assert applied["error_code"] == "FLOW_SOURCE_NOT_FOUND"
    await session_data_manager.clear_session(sid)


# ═══════════════════════════════ F346 ═════════════════════════════════════
# 拓扑运行复用指纹遗漏 CRS：仅改 CRS 元数据即复用旧坐标系下的拓扑结论。
# ═════════════════════════════════════════════════════════════════════════


_SQUARE = [{
    "type": "Feature",
    "properties": {"id": "p-1"},
    "geometry": {"type": "Polygon", "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]]},
}]


def _snapshot(crs):
    from app.services.topology_workbench.snapshots import RoleSnapshot

    return RoleSnapshot(
        role="coverage", kind="session_ref", ref="ref:parcels", features=_SQUARE,
        content_revision=1, fingerprint="content-fp", crs=crs,
    )


def test_f346_fingerprint_full_changes_with_crs_only():
    wgs84 = _snapshot("EPSG:4326").fingerprint_full()
    assert wgs84 == _snapshot("EPSG:4326").fingerprint_full()
    assert wgs84 != _snapshot("EPSG:3857").fingerprint_full()
    assert wgs84 != _snapshot("EPSG:32650").fingerprint_full()
    # 未声明 CRS = runner 按 EPSG:4326 处理 → 与显式 4326 同一身份（规范化的意义）。
    assert _snapshot(None).fingerprint_full() == wgs84
    assert _snapshot("epsg:4326").fingerprint_full() == wgs84


def test_f346_input_digest_binds_source_crs():
    from app.services.topology_workbench.runner import compute_input_digest

    base = {"coverage": "fp"}
    scopes = {"coverage": None}

    def refs(crs):
        return {"coverage": {"kind": "session_ref", "ref": "ref:parcels", "crs": crs}}

    d4326 = compute_input_digest("rules-digest", base, scopes, refs("EPSG:4326"))
    d3857 = compute_input_digest("rules-digest", base, scopes, refs("EPSG:3857"))
    assert d4326 == compute_input_digest("rules-digest", base, scopes, refs("EPSG:4326"))
    assert d4326 != d3857


class _StopBeforeReuse(Exception):
    pass


def _run_execute_digest(monkeypatch, crs):
    """跑 runner._execute 到复用查找前，捕获落库的 run.input_digest。"""
    from app.services.topology_workbench import runner

    async def _fake_resolve(role, binding, run):
        return _snapshot(crs)

    captured: dict[str, str] = {}

    def _fake_find(db, run):
        captured["input_digest"] = run.input_digest
        raise _StopBeforeReuse()

    monkeypatch.setattr(runner, "_resolve_binding_for_execution", _fake_resolve)
    monkeypatch.setattr(runner, "_find_reusable_run", _fake_find)

    run = SimpleNamespace(
        id="run-new", session_id="sess", created_by="u", ruleset_digest="rules-digest",
        rules_snapshot=[{"rule_id": "cov", "rule_type": "area_coverage", "enabled": True,
                         "severity": "error", "params": {}}],
    )
    bindings = {"coverage": {"binding": {"kind": "session_ref", "ref": "ref:parcels"},
                             "fingerprint": "content-fp"}}
    db = SimpleNamespace(commit=lambda: None)
    with pytest.raises(_StopBeforeReuse):
        asyncio.run(runner._execute(
            db, run, list(run.rules_snapshot), bindings,
            should_cancel=lambda: False, allow_source_refresh=False, recheck_of_run_id=None))
    return captured["input_digest"]


def test_f346_execute_run_digest_changes_when_only_crs_metadata_changes(monkeypatch):
    """同 ref / 同坐标 / 同规则 / 同 scope，仅 CRS 声明不同 → input_digest 不同 → 不复用旧结论。"""
    d4326 = _run_execute_digest(monkeypatch, "EPSG:4326")
    d3857 = _run_execute_digest(monkeypatch, "EPSG:3857")
    assert d4326 == _run_execute_digest(monkeypatch, "EPSG:4326")
    assert d4326 != d3857


# ═══════════════════════════════ F358 ═════════════════════════════════════
# 批量预览指纹与解析版本未绑定提交：confirm A execute B。
# ═════════════════════════════════════════════════════════════════════════


def _plan(version: str = "1.0.0", fingerprint: str = "a" * 32) -> dict:
    return {
        "fingerprint": fingerprint,
        "package": {"package_id": "umodel_m", "version": version, "fingerprint": "b" * 32,
                    "published": True},
        "counts": {"children": 1, "preview_truncated": False},
        "budget": {"max_concurrency": 2, "deadline_per_child_s": 60,
                   "failure_policy": "continue_independent"},
        "data_demand": [], "children_preview": [], "warnings": [],
        "summary_plan": {"fields": [], "region_disjoint": False, "cross_child_sum_allowed": False},
    }


def _body(**extra) -> dict:
    body = {
        "model_slug": "m", "project_id": "p", "source_session_id": "s",
        "children": [{"key": "k1", "param_values": {}, "input_bindings": {"n": "ref:x"}}],
    }
    body.update(extra)
    return body


def test_f358_request_accepts_binding_fields_and_they_do_not_enter_plan_fingerprint():
    from app.schemas.batch_production_schema import BatchRunRequest, batch_plan_fingerprint

    bound = BatchRunRequest(**_body(plan_fingerprint="f" * 32, package_version="1.0.0"))
    unbound = BatchRunRequest(**_body())
    kw = dict(package_id="umodel_m", version="1.0.0", package_fingerprint="p" * 32)
    assert batch_plan_fingerprint(bound, **kw) == batch_plan_fingerprint(unbound, **kw)
    # 形状门：指纹 ≤64、版本 ≤16。
    with pytest.raises(ValueError):
        BatchRunRequest(**_body(plan_fingerprint="f" * 65))
    with pytest.raises(ValueError):
        BatchRunRequest(**_body(package_version="1.0.0.0.0.0.0.0.0"))  # 17 chars


def test_f358_verify_plan_binding_rules():
    from app.schemas.batch_production_schema import BatchRunRequest
    from app.services.batch_production.planner import (
        PLAN_BINDING_CODES, BatchPlanError, verify_plan_binding)

    assert set(PLAN_BINDING_CODES) == {"PACKAGE_VERSION_CHANGED", "PLAN_FINGERPRINT_MISMATCH"}

    # 不携带 → 直接提交语义（向后兼容）。
    verify_plan_binding(BatchRunRequest(**_body()), _plan())
    verify_plan_binding(BatchRunRequest(**_body(plan_fingerprint="  ", package_version="")), _plan())
    # 一致 → 通过（空白容错）。
    verify_plan_binding(
        BatchRunRequest(**_body(plan_fingerprint=" a" + "a" * 31 + " ", package_version=" 1.0.0 ")),
        _plan())
    # 版本变了 → 版本码优先（可行动的原因），即便指纹也不一致。
    with pytest.raises(BatchPlanError) as exc:
        verify_plan_binding(
            BatchRunRequest(**_body(plan_fingerprint="a" * 32, package_version="0.9.0")),
            _plan(version="1.0.0", fingerprint="c" * 32))
    assert exc.value.code == "PACKAGE_VERSION_CHANGED"
    assert "0.9.0" in exc.value.detail and "1.0.0" in exc.value.detail
    # 版本相同、计划漂移（children / 输入 / 预算）→ 指纹码。
    with pytest.raises(BatchPlanError) as exc:
        verify_plan_binding(
            BatchRunRequest(**_body(plan_fingerprint="a" * 32, package_version="1.0.0")),
            _plan(version="1.0.0", fingerprint="c" * 32))
    assert exc.value.code == "PLAN_FINGERPRINT_MISMATCH"


@pytest.fixture
def batch_routes(monkeypatch):
    """轻量 REST 面：真实路由 + 替身 planner / submit（不打 DB）。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.routes import batch_runs as routes
    from app.core.auth import get_current_user_optional, get_owner_token
    from app.core.database import get_async_db

    state: dict[str, Any] = {"plan": _plan(), "plan_calls": [], "submit_calls": []}

    async def _fake_build_plan(self, request, *, owner_scope, org_id=None):
        state["plan_calls"].append(request.model_dump(mode="json"))
        return state["plan"]

    async def _fake_submit(**kwargs):
        state["submit_calls"].append(kwargs)
        return {"status": "queued", "job_id": "job-1", "idempotent_reuse": False}

    monkeypatch.setattr("app.services.batch_production.planner.BatchPlanner.build_plan",
                        _fake_build_plan)
    monkeypatch.setattr("app.services.batch_production.submit.submit_batch_run", _fake_submit)
    monkeypatch.setattr(routes, "_authoring_service", lambda: None)
    monkeypatch.setattr(routes, "_runtime_service", lambda: None)
    monkeypatch.setattr(routes, "_owner_scope", lambda user_id: "scope:test")
    monkeypatch.setattr(routes, "_org_id", lambda user: None)

    async def _fake_verify(db, session_id, *, user_id, owner_token, **kwargs):
        return {"session_id": session_id}

    monkeypatch.setattr(routes, "verify_session_owner", _fake_verify)

    test_app = FastAPI()
    test_app.include_router(routes.router, prefix="/api/v1")

    async def _fake_user():
        return {"user_id": "tester", "org_id": None}

    async def _fake_token() -> str:
        return "test-token"

    async def _fake_db():
        yield object()

    test_app.dependency_overrides[get_current_user_optional] = _fake_user
    test_app.dependency_overrides[get_owner_token] = _fake_token
    test_app.dependency_overrides[get_async_db] = _fake_db
    return TestClient(test_app), state


def test_f358_submit_binds_preview_fingerprint_and_version(batch_routes):
    client, state = batch_routes
    ok = client.post("/api/v1/batch-runs/submit", json=_body(
        plan_fingerprint="a" * 32, package_version="1.0.0"))
    assert ok.status_code == 200, ok.text
    assert ok.json()["plan_fingerprint"] == "a" * 32
    assert len(state["submit_calls"]) == 1
    sent = state["submit_calls"][0]["request_dict"]
    assert sent["plan_fingerprint"] == "a" * 32 and sent["package_version"] == "1.0.0"


@pytest.mark.parametrize("binding,code", [
    ({"plan_fingerprint": "c" * 32, "package_version": "1.0.0"}, "PLAN_FINGERPRINT_MISMATCH"),
    ({"plan_fingerprint": "c" * 32, "package_version": "2.0.0"}, "PACKAGE_VERSION_CHANGED"),
    ({"package_version": "2.0.0"}, "PACKAGE_VERSION_CHANGED"),
    ({"plan_fingerprint": "c" * 32}, "PLAN_FINGERPRINT_MISMATCH"),
])
def test_f358_submit_rejects_drifted_plan_with_409(batch_routes, binding, code):
    """预览后模型包发新版 / 计划漂移：重算结果与确认的不一致 → 409，绝不执行。"""
    client, state = batch_routes
    resp = client.post("/api/v1/batch-runs/submit", json=_body(**binding))
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == code
    assert "re-run plan" in detail["message"]
    assert state["submit_calls"] == []


def test_f358_submit_without_binding_keeps_direct_submit_semantics(batch_routes):
    client, state = batch_routes
    resp = client.post("/api/v1/batch-runs/submit", json=_body())
    assert resp.status_code == 200, resp.text
    assert len(state["submit_calls"]) == 1


def test_f358_other_plan_errors_stay_400(batch_routes, monkeypatch):
    """绑定码之外的 BatchPlanError 仍映射 400（不改既有 typed 契约）。"""
    client, _state = batch_routes
    from app.services.batch_production.planner import BatchPlanError

    async def _boom(self, request, *, owner_scope, org_id=None):
        raise BatchPlanError("MODEL_NOT_PUBLISHED", "no published version")

    monkeypatch.setattr("app.services.batch_production.planner.BatchPlanner.build_plan", _boom)
    resp = client.post("/api/v1/batch-runs/submit", json=_body(plan_fingerprint="a" * 32))
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "MODEL_NOT_PUBLISHED"


def test_f358_tool_submit_binds_plan_fingerprint(monkeypatch):
    """工具面同款：webgis_batch_submit 携带预览指纹时，重算漂移即 typed 拒绝。"""
    import app.tools.batch_production_tools as bpt
    from app.tools.registry import ToolRegistry

    registry = ToolRegistry()
    bpt.register_batch_production_tools(registry)
    submit = registry.get("webgis_batch_submit")

    monkeypatch.setattr(bpt, "_verify_source_session_owner", lambda sid: True)
    monkeypatch.setattr(bpt, "_verify_project_write_access", lambda pid: True)
    monkeypatch.setattr(bpt, "_owner_required",
                        lambda: {"owner_id": "tester", "owner_token": "tok"})
    submitted: list[dict] = []

    async def _fake_submit(**kwargs):
        submitted.append(kwargs)
        return {"status": "queued", "job_id": "job-tool"}

    monkeypatch.setattr("app.services.batch_production.submit.submit_batch_run", _fake_submit)
    monkeypatch.setattr(bpt, "_authoring", lambda: None)
    monkeypatch.setattr(bpt, "_runtime", lambda: None)
    monkeypatch.setattr(bpt, "_origin_owner_scope", lambda: "scope:test")
    monkeypatch.setattr(bpt, "_origin_org", lambda: None)
    # 重算得到的计划（指纹 "a"*32 / 版本 1.0.0）—— 与预览时的 "c"*32 不同。
    async def _fake_build_plan(self, request, *, owner_scope, org_id=None):
        return _plan()

    monkeypatch.setattr("app.services.batch_production.planner.BatchPlanner.build_plan",
                        _fake_build_plan)
    args = dict(
        project_id="p", model_slug="m", source_session_id="s", confirm=True,
        children_json=json.dumps([{"key": "k1", "param_values": {},
                                   "input_bindings": {"n": "ref:x"}}]),
    )

    # 修复前：工具面没有指纹参数，重算结果直接执行（确认 A 执行 B）。
    drifted = submit(**args, plan_fingerprint="c" * 32)
    assert drifted["code"] == "PLAN_FINGERPRINT_MISMATCH"
    assert submitted == []

    # 指纹一致 → 正常提交。
    ok = submit(**args, plan_fingerprint="a" * 32)
    assert ok["job_id"] == "job-tool" and ok["plan_fingerprint"] == "a" * 32
    assert len(submitted) == 1

    # 不携带指纹 → 旧语义（直接提交）。
    legacy = submit(**args)
    assert legacy["job_id"] == "job-tool"
    assert len(submitted) == 2
