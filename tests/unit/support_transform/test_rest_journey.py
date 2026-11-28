"""统计支撑转换 REST journey（GOAL-20261128-02 WP5）—— HTTP 面 → service
全链（UI 与 Pi 工具同实现零分叉）。

验收（任务书 §6 HTTP 投影）：

- inspect → plan → execute（两段式）全链：confirm=False 只回计划投影，
  confirm=True 回 ref + 回执投影 + ≤8 行有界预览，响应**不含 features**；
- oracle 数值：REST 与内核 conformance 同源（EPSG:32648 绑定值）；
- typed 拒绝 → HTTP 状态：rate 语义 422、跨会话 ref 422 missing_data、
  输入漂移 plan_id 409 version_drift；
- 未授权 session（无归属）→ 守卫拒绝（生产语义 404 Session not found，
  S31/S32 跨租户掩蔽 —— 不泄露会话存在性）。
"""
from __future__ import annotations

import math
import uuid
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.services.session_data import session_data_manager
from tests.unit.support_transform.test_kernel_crosswalk import (
    CRS,
    _fc,
    _sq,
)

# 本文件 oracle（S2 = 无洞方块 2,000,000 m²，与内核 conformance 的带洞
# fixture 数字不同 —— 在此绑定，不许改）：
# T1 = 900 + 1200×500000/2000000 = 1200；T2 = 1200×1000000/2000000 = 600；
# T3 = 1200×500000/2000000 + 0 = 300；Σ = 2100。
POP_T1 = 1200.0
POP_T2 = 600.0
POP_T3 = 300.0


@pytest.fixture
def app():
    from app.api.routes import support_transform as routes

    a = FastAPI()
    a.include_router(routes.router, prefix="/api/v1")
    return a


@pytest.fixture
async def client(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture(autouse=True)
def _auth(app):
    from app.services.auth_history_bridge import require_owned_session

    app.dependency_overrides[require_owned_session] = lambda: MagicMock()


def sid() -> str:
    return f"sess-st-{uuid.uuid4().hex[:8]}"


def _oracle_source_fc() -> dict:
    return _fc([
        {"id": "S1", "properties": {"pop": 900.0},
         "geometry": _sq(0, 0, 1000, 1000)},
        {"id": "S2", "properties": {"pop": 1200.0},
         "geometry": _sq(1000, 0, 3000, 1000)},
        {"id": "S3", "properties": {"pop": 0.0},
         "geometry": _sq(3000, 0, 3200, 1000)},
    ])


def _oracle_target_fc() -> dict:
    return _fc([
        {"id": "T1", "properties": {}, "geometry": _sq(0, 0, 1500, 1000)},
        {"id": "T2", "properties": {}, "geometry": _sq(1500, 0, 2500, 1000)},
        {"id": "T3", "properties": {}, "geometry": _sq(2500, 0, 3300, 1000)},
    ])


def _slot(fc_or_ref) -> dict:
    if isinstance(fc_or_ref, str):
        return {"ref": fc_or_ref}
    return {"fc": fc_or_ref}


def _plan_body(source, target, **extra) -> dict:
    body = {
        "source": _slot(source), "target": _slot(target),
        "value_field": "pop", "value_semantics": "extensive",
        "value_unit": "persons",
    }
    body.update(extra)
    return body


async def test_full_chain_inspect_plan_execute_two_phase(client):
    """inspect → plan → execute（两段式）全链；FC 本体不进响应。"""
    s = sid()
    src_ref = await session_data_manager.store(
        s, _oracle_source_fc(), prefix="geojson")
    tgt_ref = await session_data_manager.store(
        s, _oracle_target_fc(), prefix="geojson")

    # ── inspect：资格通过（语义未声明 → 显式 refusal 草案，不暗推）───────
    resp = await client.post(
        f"/api/v1/support-transform/sessions/{s}/inspect",
        json={"source": _slot(src_ref), "target": _slot(tgt_ref),
              "value_field": "pop"})
    assert resp.status_code == 200, resp.text
    report = resp.json()
    assert report["readonly"] is True
    assert report["eligibility"]["passed"] is True
    assert any(r["code"] == "semantics_undeclared"
               for r in report["refusals"])
    assert report["eligibility"]["source_fingerprint"]
    assert report["eligibility"]["target_fingerprint"]

    # ── plan：可执行计划 + 内容 hash plan_id（零写入）────────────────────
    resp = await client.post(
        f"/api/v1/support-transform/sessions/{s}/plan",
        json=_plan_body(src_ref, tgt_ref))
    assert resp.status_code == 200, resp.text
    plan = resp.json()["plan"]
    assert plan["executable"] is True
    assert plan["preview_only"] is True
    assert plan["refusals"] == []
    assert plan["summary"]["estimated_crosswalk_rows_max"] > 0
    assert "weights" not in plan and "crosswalk" not in plan  # 无权重表本体
    plan_id = plan["plan_id"]

    # ── execute 两段式：confirm=False → requires_confirm（零写入）────────
    resp = await client.post(
        f"/api/v1/support-transform/sessions/{s}/execute",
        json=_plan_body(src_ref, tgt_ref, plan_id=plan_id, confirm=False))
    assert resp.status_code == 200, resp.text
    gate = resp.json()
    assert gate["plan"]["requires_confirm"] is True
    assert "result_ref" not in gate

    # ── plan_id 复核：换数据后旧 plan_id → 409 version_drift ─────────────
    drift_ref = await session_data_manager.store(
        s, _oracle_target_fc(), prefix="geojson")
    resp = await client.post(
        f"/api/v1/support-transform/sessions/{s}/execute",
        json=_plan_body(src_ref, drift_ref, plan_id=plan_id, confirm=True))
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["reason_code"] == "version_drift"

    # ── execute confirm=True → ref + 回执投影 + 有界预览（无 features）───
    resp = await client.post(
        f"/api/v1/support-transform/sessions/{s}/execute",
        json=_plan_body(src_ref, tgt_ref, plan_id=plan_id, confirm=True))
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["estimate"] is True
    assert out["result_ref"].startswith("ref:")
    assert "features" not in out, "FC 本体绝不进 JSON 响应"
    assert len(out["preview"]) == 3
    assert out["preview"][0]["method"] == "area_weighted"
    assert out["ledger"]["source_total"] == pytest.approx(2100.0, abs=1e-6)
    assert out["lineage"]["area_crs"] == CRS
    values = {row["target_id"]: row["value"] for row in out["preview"]}
    assert values["T1"] == pytest.approx(POP_T1, abs=1e-6)
    assert values["T2"] == pytest.approx(POP_T2, abs=1e-6)
    assert values["T3"] == pytest.approx(POP_T3, abs=1e-6)

    # ref 可回读：产物 FC 在 session store（估计语义恒在场）
    stored = await session_data_manager.get(s, out["result_ref"])
    assert stored is not None
    assert stored["metadata"]["estimate"] is True


async def test_compare_descriptive_receipt_no_features(client):
    """compare：回执 + 每变体 ref + ≤8 行预览；无显著性检验/区间字段。"""
    s = sid()
    src_ref = await session_data_manager.store(
        s, _oracle_source_fc(), prefix="geojson")
    tgt_ref = await session_data_manager.store(
        s, _oracle_target_fc(), prefix="geojson")

    def _grid(n: int) -> dict:
        feats = []
        cell_x = 3300 / n
        for i in range(n):
            for j in range(2):
                y0 = j * 500
                feats.append({
                    "id": f"g{n}_{i}_{j}", "properties": {},
                    "geometry": _sq(i * cell_x, y0,
                                    (i + 1) * cell_x, y0 + 500)})
        return _fc(feats)

    g_ref = await session_data_manager.store(s, _grid(6), prefix="geojson")
    resp = await client.post(
        f"/api/v1/support-transform/sessions/{s}/compare",
        json={"source": _slot(src_ref),
              "targets": [{"name": "zones", "data": _slot(tgt_ref)},
                          {"name": "grid", "data": _slot(g_ref)}],
              "value_field": "pop", "value_semantics": "extensive",
              "value_unit": "persons"})
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["descriptive_only"] is True
    receipt = out["receipt"]
    assert "features" not in out
    text = str(receipt).lower()
    assert "confidence" not in text and "ci95" not in text
    assert len(out["variant_layers"]) == 2
    for layer in out["variant_layers"]:
        assert layer["ref"].startswith("ref:")
        assert len(layer["preview"]) <= 8
    for v in receipt["variants"]:
        assert v["executed"] is True
        assert v["conservation_abs_error"] == pytest.approx(0.0, abs=1e-6)


async def test_rate_semantics_rejected_422(client):
    s = sid()
    src_ref = await session_data_manager.store(
        s, _oracle_source_fc(), prefix="geojson")
    tgt_ref = await session_data_manager.store(
        s, _oracle_target_fc(), prefix="geojson")
    resp = await client.post(
        f"/api/v1/support-transform/sessions/{s}/plan",
        json=_plan_body(src_ref, tgt_ref, value_semantics="rate"))
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["reason_code"] == "not_areally_additive"
    assert detail["correction_hint"]


async def test_cross_session_ref_is_missing_data(client):
    """跨会话 ref：store 按会话作用域隔离 → 422 missing_data（不猜）。"""
    s_a, s_b = sid(), sid()
    src_ref_a = await session_data_manager.store(
        s_a, _oracle_source_fc(), prefix="geojson")
    tgt_ref_b = await session_data_manager.store(
        s_b, _oracle_target_fc(), prefix="geojson")
    resp = await client.post(
        f"/api/v1/support-transform/sessions/{s_b}/plan",
        json=_plan_body(src_ref_a, tgt_ref_b))
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["reason_code"] == "missing_data"


async def test_unowned_session_guard_rejects(app, client, monkeypatch):
    """无归属 session → 守卫拒绝。生产语义：verify_session_owner 统一
    404 Session not found（S31/S32 跨租户掩蔽，不泄露存在性）。"""
    import app.services.auth_history_bridge as bridge

    async def _deny(*_a, **_k):
        from fastapi import HTTPException
        from starlette.status import HTTP_404_NOT_FOUND

        raise HTTPException(status_code=HTTP_404_NOT_FOUND,
                            detail="Session not found")

    monkeypatch.setattr(bridge, "verify_session_owner", _deny)
    app.dependency_overrides.pop(
        __import__("app.services.auth_history_bridge",
                   fromlist=["require_owned_session"]).require_owned_session,
        None)
    resp = await client.post(
        f"/api/v1/support-transform/sessions/{sid()}/inspect",
        json={"source": _slot(_oracle_source_fc()),
              "target": _slot(_oracle_target_fc())})
    assert resp.status_code == 404, resp.text


async def test_execute_two_runs_new_refs_immutability(client):
    """同 session 两次 execute → 两次 ref 不同、旧产物仍可读（幂等账本）。"""
    s = sid()
    src_ref = await session_data_manager.store(
        s, _oracle_source_fc(), prefix="geojson")
    tgt_ref = await session_data_manager.store(
        s, _oracle_target_fc(), prefix="geojson")
    refs = []
    for _ in range(2):
        resp = await client.post(
            f"/api/v1/support-transform/sessions/{s}/execute",
            json=_plan_body(src_ref, tgt_ref, confirm=True))
        assert resp.status_code == 200, resp.text
        refs.append(resp.json()["result_ref"])
    assert refs[0] != refs[1]
    first = await session_data_manager.get(s, refs[0])
    second = await session_data_manager.get(s, refs[1])
    assert first is not None and second is not None
    v1 = {f["properties"]["target_id"]: f["properties"]["pop"]
          for f in first["features"]}
    v2 = {f["properties"]["target_id"]: f["properties"]["pop"]
          for f in second["features"]}
    assert math.isclose(v1["T1"], v2["T1"], abs_tol=1e-12)  # 确定性
    assert v1["T1"] == pytest.approx(POP_T1, abs=1e-6)
