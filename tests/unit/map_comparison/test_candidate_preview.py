"""候选只读预览投影测试（GOAL-20261201-06 WP06）。

真实 MapSpec 引擎 + 真实 whatif 分支（零 mock；同 scenario_harness journey 纪律）。
锁定：
- 预览返回分支当前 MapSpec，父会话 spec / revision / map_state 零突变，候选状态
  不被预览改写（含基准漂移后的 stale 判定 —— 只读纯函数，不写回）；
- 归属校验：跨会话、篡改分支会话、派生会话段注入一律拒绝且不泄露数据；
- 受约束 ref：只有被候选当前分支 spec 引用的 ref 可读；分支自有 ref 优先；
- 有界：超限 typed ``candidate_preview_too_large``（只下发层清单/来源表）。
"""

from __future__ import annotations

import copy
import uuid

import pytest

from app.services.gis_world_state import apply_gis_mutation
from app.services.map_comparison import candidate_preview as cp
from app.services.map_comparison.candidate_preview import (
    PreviewError,
    candidate_preview,
    resolve_candidate_ref,
)
from app.services.mapspec.intents import PatchLayerStyleIntent, UpsertLayerIntent
from app.services.mapspec.store import mapspec_store_instance
from app.services.scenario_harness.candidates import (
    apply_candidate_interventions,
    get_candidate,
    propose_candidate,
)
from app.services.scenario_harness.store import RegistryError, upsert_registry_entry
from app.services.session_data import session_data_manager


def _sid() -> str:
    return f"cmp-prev-{uuid.uuid4().hex[:8]}"


async def _seed_map(parent: str) -> None:
    zones_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "zone-1",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[104.02, 30.60], [104.06, 30.60], [104.06, 30.64], [104.02, 30.64], [104.02, 30.60]]],
                },
                "properties": {"id": "zone-1", "name": "武侯区"},
            },
        ],
    }
    schools_fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": f"sch-{i}",
                "geometry": {"type": "Point", "coordinates": [104.03 + i * 0.01, 30.61 + i * 0.005]},
                "properties": {"id": f"sch-{i}", "name": f"小学{i}", "students": 400 + i * 60},
            }
            for i in range(4)
        ],
    }
    for layer, geom, fc in (("zones", "fill", zones_fc), ("schools", "circle", schools_fc)):
        res = await apply_gis_mutation(
            parent,
            UpsertLayerIntent(
                layer={"id": layer, "type": geom, "source": layer},
                source_data={"type": "geojson", "inlineData": fc},
            ),
            origin="agent",
            actor="test",
        )
        assert not res.is_error, res.error_msg


async def _make_candidate(parent: str, *, apply: bool = True):
    cand = await propose_candidate(
        parent,
        title="B 方案：学校透明度",
        hypothesis="降低学校点透明度",
        intents=[PatchLayerStyleIntent(layer_id="schools", paint={"opacity": 0.85})],
        created_by="agent",
    )
    if apply:
        results = await apply_candidate_interventions(parent, cand.candidate_id)
        assert all(r.get("status") == "applied" for r in results), results
        cand = await get_candidate(parent, cand.candidate_id)
    return cand


async def _parent_snapshot(parent: str):
    return (
        await mapspec_store_instance.get_mapspec(parent),
        copy.deepcopy(await session_data_manager.get_map_state(parent)),
    )


@pytest.mark.asyncio
async def test_preview_returns_branch_spec_and_leaves_parent_untouched():
    parent = _sid()
    await _seed_map(parent)
    cand = await _make_candidate(parent)
    assert cand.state == "comparable"

    spec_before, state_before = await _parent_snapshot(parent)
    branch_rev_before = (await session_data_manager.get_map_state(cand.branch_session_id)).get(
        "_cartographic_mutation_revision"
    )

    out = await candidate_preview(parent, cand.candidate_id)

    assert out["available"] is True and out["code"] == "ok"
    assert out["zero_mutation"] is True
    assert out["publishable"] is False and out["export_allowed"] is False
    assert out["candidate"]["candidate_id"] == cand.candidate_id
    assert out["candidate"]["state"] == "comparable"
    # 返回的是**分支**当前 MapSpec（候选样式真实生效），不是父会话的。
    branch_school = next(layer for layer in out["spec"]["layers"] if layer["id"] == "schools")
    parent_school = next(layer for layer in spec_before["layers"] if layer["id"] == "schools")
    assert branch_school["paint"]["opacity"] == 0.85
    assert parent_school.get("paint", {}).get("opacity") != 0.85
    assert out["impact"] == {"level": "current", "reasons": []}
    assert out["baseline_move"]["moved"] is False
    assert {row["resolution"] for row in out["sources"]} == {"inline"}
    assert set(out["layer_ids"]) == {"zones", "schools"}
    # 候选摘要不携带 delta payload / base_values（有界摘要纪律）。
    assert "payload" not in out["candidate"]["delta"][0]
    assert "base_values" not in out["candidate"]["delta"][0]

    # 零突变：父会话 spec / map_state、分支 revision、候选状态全部不变。
    assert await _parent_snapshot(parent) == (spec_before, state_before)
    assert (await session_data_manager.get_map_state(cand.branch_session_id)).get(
        "_cartographic_mutation_revision"
    ) == branch_rev_before
    assert (await get_candidate(parent, cand.candidate_id)).state == "comparable"


@pytest.mark.asyncio
async def test_preview_is_read_only_after_baseline_drift():
    parent = _sid()
    await _seed_map(parent)
    cand = await _make_candidate(parent)
    # 父会话漂移（真实 mutation 推进 revision）。
    res = await apply_gis_mutation(
        parent,
        PatchLayerStyleIntent(layer_id="zones", paint={"opacity": 0.5}),
        origin="agent",
        actor="test",
    )
    assert not res.is_error, res.error_msg
    state_before = copy.deepcopy(await session_data_manager.get_map_state(parent))

    out = await candidate_preview(parent, cand.candidate_id)

    assert out["available"] is True
    assert out["baseline_move"]["moved"] is True
    assert out["impact"]["level"] in {"recompute_required", "adopt_blocked", "unresolvable"}
    assert out["impact"]["reasons"], "漂移必须带机器可读归因"
    # 只读：预览不得把候选标 stale（那是 compare/classify 的写回职责）。
    assert (await get_candidate(parent, cand.candidate_id)).state == "comparable"
    assert await session_data_manager.get_map_state(parent) == state_before


@pytest.mark.asyncio
async def test_preview_rejects_foreign_and_malformed_candidates():
    owner, other = _sid(), _sid()
    await _seed_map(owner)
    cand = await _make_candidate(owner)

    # 跨会话：按不存在处理，不泄露候选存在性。
    with pytest.raises(RegistryError) as exc:
        await candidate_preview(other, cand.candidate_id)
    assert exc.value.code == "candidate_not_found"

    # 派生会话段 / 路径穿越 / 空白：登记表查无此条 → 拒绝。
    for bad in (f"{owner}__wif_{cand.branch_id}", "../../etc", "scn 1", ""):
        with pytest.raises(RegistryError):
            await candidate_preview(owner, bad)


@pytest.mark.asyncio
async def test_preview_rejects_tampered_branch_session_and_leaks_nothing():
    owner, victim = _sid(), _sid()
    await _seed_map(owner)
    await _seed_map(victim)
    cand = await _make_candidate(owner)
    victim_cand = await _make_candidate(victim)
    victim_branch_spec = await mapspec_store_instance.get_mapspec(victim_cand.branch_session_id)

    # 篡改注册表：把 owner 的候选指向 victim 的分支会话。
    tampered = cand.model_copy(update={"branch_session_id": victim_cand.branch_session_id})
    await upsert_registry_entry(owner, "_scenario_candidates", tampered)

    with pytest.raises(PreviewError) as exc:
        await candidate_preview(owner, cand.candidate_id)
    assert exc.value.code == "candidate_ownership_invalid"
    # victim 分支未被读取/改动。
    assert await mapspec_store_instance.get_mapspec(victim_cand.branch_session_id) == victim_branch_spec


@pytest.mark.asyncio
async def test_preview_too_large_is_typed_and_omits_payload(monkeypatch):
    parent = _sid()
    await _seed_map(parent)
    cand = await _make_candidate(parent)
    monkeypatch.setattr(cp, "MAX_PREVIEW_BYTES", 64)

    out = await candidate_preview(parent, cand.candidate_id)

    assert out["available"] is True
    assert out["code"] == "candidate_preview_too_large"
    assert out["spec"] is None
    assert out["layer_ids"] == ["zones", "schools"], "超限时仍下发有界层清单"
    assert out["branch"]["spec_bytes"] > 64


@pytest.mark.asyncio
async def test_preview_source_count_limit_is_typed_not_silently_truncated(monkeypatch):
    parent = _sid()
    await _seed_map(parent)
    cand = await _make_candidate(parent)
    monkeypatch.setattr(cp, "MAX_SOURCE_ROWS", 1)

    out = await candidate_preview(parent, cand.candidate_id)

    assert out["available"] is True
    assert out["code"] == "candidate_preview_too_large"
    assert out["sources_truncated"] is True
    assert out["spec"] is None


@pytest.mark.asyncio
async def test_resolve_candidate_ref_requires_membership_and_prefers_branch_store():
    parent = _sid()
    await _seed_map(parent)
    cand = await _make_candidate(parent)
    branch = cand.branch_session_id

    parent_fc = {"type": "FeatureCollection", "features": []}
    branch_fc = {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": None, "properties": {"k": 1}}]}
    parent_ref = await session_data_manager.store(parent, parent_fc, prefix="cmp")
    branch_ref = await session_data_manager.store(branch, branch_fc, prefix="cmp")
    orphan_ref = await session_data_manager.store(branch, {"type": "FeatureCollection", "features": []}, prefix="orphan")

    # 分支 spec 引用：一个父会话 ref + 一个分支自有 ref（直接写分支权威 spec）。
    branch_spec = await mapspec_store_instance.get_mapspec(branch)
    branch_spec = copy.deepcopy(branch_spec)
    branch_spec.setdefault("sources", {})
    branch_spec["sources"]["cmp-parent"] = {"type": "geojson", "ref": parent_ref}
    branch_spec["sources"]["cmp-branch"] = {"type": "geojson", "ref_id": branch_ref}
    saved = await mapspec_store_instance.save_mapspec(branch, branch_spec, mutation_revision=99)
    assert saved.get("mapspec"), saved

    preview = await candidate_preview(parent, cand.candidate_id)
    resolutions = {row["source_id"]: row["resolution"] for row in preview["sources"]}
    assert resolutions["cmp-parent"] == "parent"
    assert resolutions["cmp-branch"] == "branch"

    data, resolution = await resolve_candidate_ref(parent, cand.candidate_id, parent_ref)
    assert data == parent_fc and resolution == "parent"
    data, resolution = await resolve_candidate_ref(parent, cand.candidate_id, branch_ref)
    assert data == branch_fc and resolution == "branch"

    # 未被当前分支 spec 引用的 ref（即便存在于分支 store）→ 拒绝，不泄露存在性。
    with pytest.raises(PreviewError) as exc:
        await resolve_candidate_ref(parent, cand.candidate_id, orphan_ref)
    assert exc.value.code == "ref_not_referenced"
    # 跨会话 / 非法 ref_id。
    with pytest.raises(RegistryError):
        await resolve_candidate_ref(_sid(), cand.candidate_id, branch_ref)
    with pytest.raises(PreviewError) as exc:
        await resolve_candidate_ref(parent, cand.candidate_id, "has space")
    assert exc.value.code == "ref_id_invalid"


@pytest.mark.asyncio
async def test_resolve_ref_rechecks_membership_against_current_branch_spec():
    """ref 被引用不是一次性授权：分支 spec 移除该源后立即拒绝。"""
    parent = _sid()
    await _seed_map(parent)
    cand = await _make_candidate(parent)
    branch = cand.branch_session_id
    ref = await session_data_manager.store(branch, {"type": "FeatureCollection", "features": []}, prefix="cmp")
    spec = copy.deepcopy(await mapspec_store_instance.get_mapspec(branch))
    spec.setdefault("sources", {})["cmp-x"] = {"type": "geojson", "ref": ref}
    await mapspec_store_instance.save_mapspec(branch, spec, mutation_revision=5)
    assert (await resolve_candidate_ref(parent, cand.candidate_id, ref))[1] == "branch"

    spec["sources"].pop("cmp-x")
    await mapspec_store_instance.save_mapspec(branch, spec, mutation_revision=6)
    with pytest.raises(PreviewError) as exc:
        await resolve_candidate_ref(parent, cand.candidate_id, ref)
    assert exc.value.code == "ref_not_referenced"
