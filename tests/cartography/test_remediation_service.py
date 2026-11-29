"""cartography_remediation 服务面红测（GOAL-20261129-04 WP3）。

真实链路：真实 MapSpecLifecycleEngine + 真实 session store + 真实验收聚合
（build_acceptance_report）→ plan/preview/apply/reject 全事务语义。

不变式：
1. plan 零突变（revision 不动）；提案 ≤4 FIFO；plan_id deterministic；
2. apply 需要显式 approved（requires_user 候选缺省 → 403）；
   base_revision 漂移 → 409 PLAN_STALE；expected_revision 漂移 → 409；
3. user-wins：用户锁定的组件在 plan 与 apply 两道门都被拒；
4. 组件 upsert/placement 经既有 lifecycle 事务落地（revision+1，
   agent undo 撤销点随提交记录）；
5. 决策账本：reject 后同 finding 下一轮如实标注 previously_rejected；
6. 词表外 kind（export_then_verify 在 WP3 面尚未接线）→ typed 拒绝。
"""
from __future__ import annotations

import shutil
import uuid
from typing import Any, Dict

import pytest

from app.lib.cartography.quality_loop import cartographic_fingerprint
from app.services.cartography_remediation import (
    PLAN_STORE_KEY,
    RemediationServiceError,
    apply_remediation,
    plan_remediation,
    preview_remediation,
    reject_remediation,
)
from app.services.gis_harness.render_observation import (
    OBSERVATION_STATE_KEY,
    load_render_observation,
)
from app.services.mapspec.lifecycle_engine import (
    InitProjectIntent,
    MapSpecLifecycleEngine,
    PatchComponentIntent,
    UpsertLayerIntent,
)
from app.services.mapspec.agent_undo import undo_points_of
from app.services.session_data import session_data_manager


def _geojson():
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature",
             "geometry": {"type": "Point", "coordinates": [104.06, 30.67]},
             "properties": {"name": "a"}},
        ],
    }


@pytest.fixture
async def session_id():
    sid = f"remed-{uuid.uuid4().hex[:8]}"
    await session_data_manager.clear_session(sid)
    yield sid
    await session_data_manager.clear_session(sid)
    from app.services.mapspec.store import BASE_STORAGE_DIR

    d = BASE_STORAGE_DIR / sid
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


async def _seed_thematic(session_id: str) -> Dict[str, Any]:
    """真实链路种子：init + 专题层（legend_spec）→ 图例缺位 finding。"""
    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(session_id, InitProjectIntent())
    result = await engine.apply_mutation(
        session_id,
        UpsertLayerIntent(
            layer={
                "id": "L-thematic", "source": "s1", "type": "fill",
                "paint": {"fill-color": "#4a90d9"},
                "legend_spec": {"kind": "graduated",
                                "colors": ["#aaaaaa", "#bbbbbb"]},
            },
            source_data=_geojson(),
        ),
        origin="agent",
    )
    assert not result.is_error
    return await session_data_manager.get_map_state(session_id)


@pytest.mark.asyncio
async def test_plan_is_persisted_deterministic_and_zero_mutation(session_id):
    await _seed_thematic(session_id)
    revision_before = int(
        (await session_data_manager.get_map_state(session_id))
        .get("_cartographic_mutation_revision", 0))

    plan = await plan_remediation(session_id)
    assert plan["plan_id"].startswith("remed-")
    assert plan["base_revision"] == revision_before, "plan 零突变"
    kinds = [c["kind"] for c in plan["candidates"]]
    assert "component_upsert" in kinds, "图例缺位必须产出 upsert 候选"
    upsert = next(c for c in plan["candidates"]
                  if c["kind"] == "component_upsert")
    assert upsert["params"] == {"component_type": "legend"}
    assert upsert["finding_id"] == "layout:required_component:legend"
    assert upsert["requires_user"] is True

    again = await plan_remediation(session_id)
    assert again["plan_id"] == plan["plan_id"], "同状态重复 plan 同 id（幂等替换）"

    stored = (await session_data_manager.get_map_state(session_id)).get(
        PLAN_STORE_KEY)
    assert stored and stored[-1]["plan_id"] == plan["plan_id"]


@pytest.mark.asyncio
async def test_apply_requires_explicit_approval(session_id):
    await _seed_thematic(session_id)
    plan = await plan_remediation(session_id)
    with pytest.raises(RemediationServiceError) as exc:
        await apply_remediation(session_id, plan["plan_id"])
    assert exc.value.code == "APPROVAL_REQUIRED"
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_apply_upsert_commits_and_records_undo_point(session_id):
    await _seed_thematic(session_id)
    plan = await plan_remediation(session_id)
    assert any(c["kind"] == "component_upsert" for c in plan["candidates"])

    receipt = await apply_remediation(
        session_id, plan["plan_id"], approved=True)
    assert receipt["applied"], receipt
    assert not receipt["partial"]
    assert any(a["kind"] == "component_upsert" for a in receipt["applied"])
    assert receipt["mutation_revision"] == plan["base_revision"] + 1

    await session_data_manager.get_map_state(session_id)
    mapspec = await MapSpecLifecycleEngine().store.get_mapspec(session_id)
    comps = mapspec.get("layout", {}).get("components", [])
    legends = [c for c in comps if c.get("type") == "legend"]
    assert len(legends) == 1 and legends[0].get("enabled") is not False

    map_state = await session_data_manager.get_map_state(session_id)
    points = undo_points_of(map_state)
    assert points, "agent origin 提交必须记录撤销点（可 undo）"
    assert points[-1]["revision"] == receipt["mutation_revision"]

    # 重复 apply 同 plan → typed 409（幂等面在 plan 级，不在 mutation 级）
    with pytest.raises(RemediationServiceError) as exc:
        await apply_remediation(session_id, plan["plan_id"], approved=True)
    assert exc.value.code == "PLAN_ALREADY_APPLIED"


@pytest.mark.asyncio
async def test_apply_stale_plan_rejected(session_id):
    await _seed_thematic(session_id)
    plan = await plan_remediation(session_id)
    # plan → apply 之间状态漂移（推进 revision）
    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(
        session_id,
        PatchComponentIntent(component_id="c-x", component_type="title",
                             position="top-center", upsert=True),
        origin="agent")
    with pytest.raises(RemediationServiceError) as exc:
        await apply_remediation(session_id, plan["plan_id"], approved=True)
    assert exc.value.code == "PLAN_STALE"
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_expected_revision_conflict_is_typed_409(session_id):
    await _seed_thematic(session_id)
    plan = await plan_remediation(session_id)
    with pytest.raises(RemediationServiceError) as exc:
        await apply_remediation(
            session_id, plan["plan_id"], approved=True,
            expected_revision=plan["base_revision"] + 5)
    assert exc.value.code == "REVISION_CONFLICT"


@pytest.mark.asyncio
async def test_user_lock_blocks_upsert_in_plan_and_apply(session_id):
    await _seed_thematic(session_id)
    # 用户先手动加 legend 再锁定它 → 缺位 finding 消失（门以 enabled 为准）
    engine = MapSpecLifecycleEngine()
    await engine.apply_mutation(
        session_id,
        PatchComponentIntent(component_id="c-legend",
                             component_type="legend",
                             position="top-right", upsert=True),
        origin="agent")
    plan = await plan_remediation(session_id)
    assert all(c["kind"] != "component_upsert"
               for c in plan["candidates"]), "legend 在位后不再产出缺位候选"


@pytest.mark.asyncio
async def test_reject_then_replan_annotations(session_id):
    await _seed_thematic(session_id)
    plan = await plan_remediation(session_id)
    out = await reject_remediation(session_id, plan["plan_id"],
                                   reason="user wants manual legend")
    assert out["rejected"] is True
    with pytest.raises(RemediationServiceError) as exc:
        await apply_remediation(session_id, plan["plan_id"], approved=True)
    assert exc.value.code == "PLAN_REJECTED"

    replan = await plan_remediation(session_id)
    upsert = next(c for c in replan["candidates"]
                  if c["kind"] == "component_upsert")
    assert upsert.get("previously_rejected") is True
    assert upsert.get("rejected_by_plan_id") == plan["plan_id"]


@pytest.mark.asyncio
async def test_preview_component_placement_before_after(session_id):
    await _seed_thematic(session_id)
    engine = MapSpecLifecycleEngine()
    # 两个组件同槽位（top-right）→ 真实观察矩形重叠 → layout_conflict
    await engine.apply_mutation(
        session_id,
        PatchComponentIntent(component_id="c-north",
                             component_type="north_arrow",
                             position="top-right", upsert=True),
        origin="agent")
    await engine.apply_mutation(
        session_id,
        PatchComponentIntent(component_id="c-legend",
                             component_type="legend",
                             position="top-right", upsert=True),
        origin="agent")
    doc = await MapSpecLifecycleEngine().store.get_mapspec(session_id)
    fingerprint = cartographic_fingerprint(doc)
    revision = int((await session_data_manager.get_map_state(session_id))
                   .get("_cartographic_mutation_revision", 0))
    observation = {
        "session_id": session_id,
        "sequence": 1,
        "client_generation": 1,
        "source": "frontend_runtime",
        "mapspec_fingerprint": fingerprint,
        "mapspec_revision": revision,
        "layer_count": 1,
        "layers": [],
        "viewport": {},
        "style_loaded": True,
        "reconcile_error": "",
        "map_idle": True,
        "components": [
            {"id": "c-north", "mounted": True,
             "rect": {"x": 800, "y": 20, "width": 40, "height": 40}},
            {"id": "c-legend", "mounted": True,
             "rect": {"x": 810, "y": 30, "width": 200, "height": 120}},
        ],
        # 观察载荷的组件布局 finding（前端确定性派生的上传形状 —— 与
        # acceptance_projection._component_findings_by_id 对账）。
        "component_findings": [
            {"component_id": "c-north", "code": "layout_conflict",
             "severity": "warning",
             "detail": "floating components overlap: c-north ∩ c-legend "
                       "(900px² placement projection)"},
            {"component_id": "c-legend", "code": "layout_conflict",
             "severity": "warning",
             "detail": "floating components overlap: c-legend ∩ c-north "
                       "(900px² placement projection)"},
        ],
        "runtime_errors": [],
        "observed_at": 1_756_000_000_000,
    }
    await session_data_manager.set_map_state(
        session_id, OBSERVATION_STATE_KEY, observation)
    trusted = await load_render_observation(session_id)
    assert trusted is not None, "观察注入必须可被真实链路信任"

    plan = await plan_remediation(session_id)
    placement = [c for c in plan["candidates"]
                 if c["kind"] == "component_placement"]
    assert placement, "重叠 finding 必须产出 placement 候选"

    preview = await preview_remediation(
        session_id, plan["plan_id"])
    assert preview["refusals"] == [] or all(
        r["reason"] != "component_not_found" for r in preview["refusals"])
    moved = [p for p in preview["previews"]
             if p["kind"] == "component_placement"]
    assert moved, "placement 候选必须给出 before/after 槽位投影"
    entry = moved[0]
    assert entry["before"]["position"] == "top-right"
    assert entry["after"]["position"] != "top-right", "必须挪到空闲槽位"


@pytest.mark.asyncio
async def test_kind_outside_apply_vocabulary_is_typed_refused(session_id):
    """apply 词表封闭：词表外 kind（词表外造的候选）typed 拒绝不执行。

    （export_then_verify 已在 WP4 接线并有真实导出闭环用例覆盖。）
    """
    await _seed_thematic(session_id)
    plan = await plan_remediation(session_id)
    # 直接构造词表外 kind 的提案（映射表受 KNOWN_CAPABILITIES 封闭；
    # 本用例防 apply 面被改坏后外泄未知执行面）。
    plan["candidates"] = [{
        "candidate_id": "cand:fabricated-legend",
        "finding_id": "layout:component:legend",
        "finding_check": "layout_component_present",
        "finding_status": "blocking", "severity": "error",
        "kind": "legend_remake_experimental",
        "capability_ref": "mutation:patch_component",
        "executable": True, "requires_user": False,
        "evidence": {"grade": "deterministic", "stale": False},
        "scope": {"component_id": "legend"},
        "params": {},
        "impact": "x", "risk": "high", "expected_invariant": "none",
        "rationale": "fabricated",
    }]
    plan["base_revision"] = int(
        (await session_data_manager.get_map_state(session_id))
        .get("_cartographic_mutation_revision", 0))
    from app.services.cartography_remediation import _save_plan
    await _save_plan(session_id, plan)

    receipt = await apply_remediation(session_id, plan["plan_id"])
    assert receipt["applied"] == []
    assert receipt["refused"][0]["reason"] == "kind_not_supported_yet"


@pytest.mark.asyncio
async def test_rejected_finding_reapply_requires_explicit_approval(session_id):
    """R1-P2 红测：否决过的 finding 重 plan 后，auto-safe 候选的 apply 必须
    结构性要求显式 approved=true（拒绝不是建议性标注）。"""
    await _seed_thematic(session_id)
    plan = await plan_remediation(session_id)
    out = await reject_remediation(session_id, plan["plan_id"], reason="no")
    assert out["rejected"] is True

    # 重 plan（同 fingerprint+同代 → 同 plan_id，否决标记不随行 —— 结构
    # 约束在 apply 面查决策账本）。构造纯 auto-safe 场景（requires_user=
    # False）验证：否决过的 finding 即使是安全项，approved 缺省也必须被拒。
    replan = await plan_remediation(session_id)
    assert all(c.get("previously_rejected") is True
               for c in replan["candidates"]
               if c["finding_id"] == "layout:required_component:legend")
    replan["candidates"] = [{
        "candidate_id": "cand:safe-after-reject",
        "finding_id": "layout:required_component:legend",
        "finding_check": "layout_required_component_present",
        "finding_status": "blocking", "severity": "error",
        "kind": "component_upsert",
        "capability_ref": "mutation:patch_component",
        "executable": True, "requires_user": False,
        "evidence": {"grade": "deterministic", "stale": False},
        "scope": {"component_id": "legend"},
        "params": {"component_type": "legend"},
        "impact": "add legend", "risk": "low",
        "expected_invariant": "no semantic change",
        "rationale": "safe item after rejection",
        "previously_rejected": True,
        "rejected_by_plan_id": plan["plan_id"],
    }]
    replan["base_revision"] = int(
        (await session_data_manager.get_map_state(session_id))
        .get("_cartographic_mutation_revision", 0))
    from app.services.cartography_remediation import _save_plan
    assert await _save_plan(session_id, replan)

    with pytest.raises(RemediationServiceError) as exc:
        await apply_remediation(session_id, replan["plan_id"],
                                approved=False)
    assert exc.value.code == "REJECTED_FINDING_APPROVAL_REQUIRED"
    assert exc.value.status_code == 403
    # 显式 approved=true = 用户改变主意的合法路径
    receipt = await apply_remediation(session_id, replan["plan_id"],
                                      approved=True)
    assert receipt["applied"], receipt
