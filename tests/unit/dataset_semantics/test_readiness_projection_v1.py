"""WP05/WP07 统一 readiness 投影测试（GOAL-20261201-02 · G1/G4）。

验收：
- 同一投影面覆盖 descriptor/角色/preflight（含**生产休眠判据**：
  analysis_kind=density 与 task_scope 显式下传后可达）；
- 证据不足 → unknown（绝不冒充 pass）；损坏/跨作用域 ref → 诚实披露；
- tier-2 有界抽样 opt-in（quality gate + evidence_tier 标注）；
- 确定性：同输入同输出；有界帽。
"""
from __future__ import annotations

import pytest

from app.lib.gis.dataset_profile import DatasetProfile
from app.services.dataset_semantics import derive_descriptor
from app.services.dataset_semantics.readiness_projection import (
    PROJECTION_VERSION,
    VERDICT_BLOCKED,
    VERDICT_GAPS,
    VERDICT_READY,
    VERDICT_UNKNOWN,
    project_dataset_readiness,
)


def _desc(key, *, crs="EPSG:4326", geom="Point", fields=None, count=30,
          bbox=None):
    fields = fields or {"name": "string"}
    p = DatasetProfile(
        source="ref_descriptor", feature_count=count,
        geometry_types=[geom], crs=crs, fields=fields,
        numeric_fields=[f for f, t in fields.items() if t == "number"],
        fields_status="explicit",
        bbox=bbox or ([104.0, 30.6, 104.3, 30.7] if geom == "Point"
                      else [104.0, 30.6, 104.1, 30.7]),
    )
    if geom == "Point":
        feats = [
            {"geometry": {"type": "Point", "coordinates": [104.0 + i * 0.01, 30.6]},
             "properties": {"name": f"p{i}"}}
            for i in range(count)
        ]
    else:
        feats = [
            {"geometry": {"type": "Polygon", "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.6]]]},
             "properties": {"name": f"区{i}"}}
            for i in range(count)
        ]
    return derive_descriptor(p, dataset_key=key, features=feats)


def _fc(n=30, null_value=False):
    feats = []
    for i in range(n):
        val = None if (null_value and i % 10 != 0) else i
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [104.0 + i * 1e-3, 30.6]},
            "properties": {"name": f"p{i}", "value": val},
        })
    return {
        "type": "FeatureCollection", "features": feats,
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
    }


@pytest.fixture()
async def seeded(tmp_path, monkeypatch):
    """会话 'sess-rdy'：schools/boundary/population 三 ref 入库（descriptor+payload）。"""
    import app.services.dataset_semantics.store as store_mod
    import app.services.session_data as session_data_mod
    from app.services.dataset_semantics.store import (
        DatasetSemanticStore,
        reset_dataset_semantic_store,
    )
    from app.services.session_data import MemorySessionStore

    store = DatasetSemanticStore(base_dir=tmp_path)
    monkeypatch.setattr(store_mod, "_store", store)
    sdm = MemorySessionStore()
    monkeypatch.setattr(session_data_mod, "session_data_manager", sdm)
    sid = "sess-rdy"
    refs = {}
    refs["schools"] = await sdm.store(sid, _fc())
    refs["boundary"] = await sdm.store(
        sid, {**_fc(20), "features": [
            {"type": "Feature",
             "geometry": {"type": "Polygon", "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.6]]]},
             "properties": {"name": "区"}}] * 20})
    await store.put(sid, refs["schools"], _desc(refs["schools"]))
    await store.put(sid, refs["boundary"], _desc(
        refs["boundary"], geom="Polygon", fields={"name": "string"}))
    yield {"sid": sid, "refs": refs, "store": store, "sdm": sdm}
    reset_dataset_semantic_store()


@pytest.mark.asyncio
async def test_ready_session_projection(seeded):
    proj = await project_dataset_readiness(seeded["sid"])
    d = proj.to_bounded_dict()
    assert d["version"] == PROJECTION_VERSION
    assert d["verdict"] == VERDICT_READY
    assert d["preflight"]["verdict"] == "compatible"
    assert len(d["refs"]) == 2
    facts = {r["ref"]: r for r in d["refs"]}
    schools = facts[seeded["refs"]["schools"]]
    assert schools["read_status"] == "ok"
    assert schools["crs"] == "EPSG:4326"
    assert schools["feature_count"] == 30
    assert schools["descriptor_fingerprint"].startswith("dsd-v1:")
    assert d["evidence_tiers"]["descriptor"] == "metadata"


@pytest.mark.asyncio
async def test_density_check_reachable_through_projection(seeded):
    """基线发现：preflight 的 density 判据在唯一旧调用点休眠 —— 投影面必须可达。

    构造只有点数据（无面分母、无人口字段）的独立会话：密度语义无分母
    → PREFLIGHT_DENSITY_NEEDS_DENOMINATOR 必须出现。
    """
    sid = "sess-points-only"
    ref = await seeded["sdm"].store(sid, _fc())
    await seeded["store"].put(sid, ref, _desc(ref))
    proj = await project_dataset_readiness(sid, analysis_kind="density")
    d = proj.to_bounded_dict()
    assert "PREFLIGHT_DENSITY_NEEDS_DENOMINATOR" in d["reason_codes"]
    assert d["verdict"] == VERDICT_GAPS


@pytest.mark.asyncio
async def test_task_scope_check_reachable_through_projection(seeded):
    """task_scope 判据同样在旧调用点休眠 —— 投影面显式下传后可达。"""
    beijing = {"place": "北京", "bbox": [116.0, 39.5, 116.8, 40.2]}
    proj = await project_dataset_readiness(
        seeded["sid"], task_scope=beijing)
    d = proj.to_bounded_dict()
    assert "PREFLIGHT_SCOPE_MISMATCH" in d["reason_codes"]
    assert d["verdict"] == VERDICT_GAPS


@pytest.mark.asyncio
async def test_role_missing_through_projection(seeded):
    proj = await project_dataset_readiness(
        seeded["sid"], expected_roles=("subject", "denominator"))
    d = proj.to_bounded_dict()
    assert d["roles"] is not None
    assert "PREFLIGHT_ROLE_MISSING" in d["reason_codes"]
    assert d["verdict"] in (VERDICT_GAPS, VERDICT_UNKNOWN)


@pytest.mark.asyncio
async def test_out_of_scope_ref_honestly_disclosed(seeded):
    proj = await project_dataset_readiness(
        seeded["sid"], refs=("ref:other-session-secret",))
    d = proj.to_bounded_dict()
    statuses = {r["ref"]: r["read_status"] for r in d["refs"]}
    assert statuses["ref:other-session-secret"] == "not_in_session"
    # 显式 refs 请求：只回答被请求的 ref，不混入会话内其它数据。
    assert list(statuses) == ["ref:other-session-secret"]
    assert d["verdict"] == VERDICT_UNKNOWN  # 证据不全不得 ready


@pytest.mark.asyncio
async def test_bounded_sampling_tier_opt_in(seeded):
    # 无抽样：quality 不出现。
    proj = await project_dataset_readiness(seeded["sid"])
    assert all("quality" not in r for r in proj.to_bounded_dict()["refs"])
    assert proj.evidence_tiers["quality"] == "not_run"

    # opt-in：逐 ref gate 四态 + evidence_tier 标注。
    proj2 = await project_dataset_readiness(
        seeded["sid"], include_sampling=True)
    d2 = proj2.to_bounded_dict()
    assert d2["evidence_tiers"]["quality"] == "bounded_sample"
    q = [r["quality"] for r in d2["refs"] if "quality" in r]
    assert q and all(item["gate"] in ("ready", "degraded", "blocked", "unknown")
                     for item in q)
    assert all(item["profile_digest"].startswith("dqprof_") for item in q)


@pytest.mark.asyncio
async def test_sampling_detects_degraded_payload(seeded):
    dirty_ref = await seeded["sdm"].store(seeded["sid"], _fc(null_value=True))
    from app.lib.gis.dataset_profile import DatasetProfile as DP
    await seeded["store"].put(
        seeded["sid"], dirty_ref,
        derive_descriptor(
            DP(source="ref_descriptor", feature_count=30,
               geometry_types=["Point"], crs="EPSG:4326",
               fields={"value": "number", "name": "string"},
               numeric_fields=["value"], fields_status="explicit"),
            dataset_key=dirty_ref, features=_fc(null_value=True)["features"]))
    proj = await project_dataset_readiness(
        seeded["sid"], include_sampling=True)
    d = proj.to_bounded_dict()
    dirty = next(r for r in d["refs"] if r["ref"] == dirty_ref)
    assert dirty["quality"]["gate"] == "degraded"
    assert d["verdict"] in (VERDICT_GAPS, VERDICT_UNKNOWN, VERDICT_BLOCKED)


@pytest.mark.asyncio
async def test_evidence_unavailable_is_unknown_not_pass(seeded, monkeypatch):
    async def _boom(*a, **kw):
        raise RuntimeError("redis down")

    monkeypatch.setattr(seeded["sdm"], "list_refs", _boom)
    proj = await project_dataset_readiness(seeded["sid"])
    d = proj.to_bounded_dict()
    assert d["verdict"] == VERDICT_UNKNOWN
    assert d["error"] == "EVIDENCE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_empty_session_unknown(seeded):
    proj = await project_dataset_readiness("sess-empty")
    d = proj.to_bounded_dict()
    assert d["verdict"] == VERDICT_UNKNOWN
    assert "NO_SESSION_DATASETS" in d["reason_codes"]


@pytest.mark.asyncio
async def test_deterministic_projection(seeded):
    a = (await project_dataset_readiness(
        seeded["sid"], analysis_kind="density")).to_bounded_dict()
    b = (await project_dataset_readiness(
        seeded["sid"], analysis_kind="density")).to_bounded_dict()
    assert a == b


class TestPerformanceBudget:
    """WP11 性能预算：metadata 路径零扫描；抽样路径有界（1k 特征级）。"""

    @pytest.mark.asyncio
    async def test_metadata_projection_budget(self, seeded):
        import time

        start = time.perf_counter()
        for _ in range(10):
            await project_dataset_readiness(seeded["sid"])
        elapsed = (time.perf_counter() - start) / 10
        # 纯 store 读 + 元数据判据：单次 <250ms（宽松上限，CI 抖动安全）。
        assert elapsed < 0.25, f"metadata projection too slow: {elapsed:.3f}s"

    @pytest.mark.asyncio
    async def test_sampling_projection_budget_1k_features(self, seeded):
        import time

        big = _fc(n=1000)
        ref = await seeded["sdm"].store(seeded["sid"], big)
        from app.lib.gis.dataset_profile import DatasetProfile as DP
        await seeded["store"].put(
            seeded["sid"], ref,
            derive_descriptor(
                DP(source="ref_descriptor", feature_count=1000,
                   geometry_types=["Point"], crs="EPSG:4326",
                   fields={"value": "number", "name": "string"},
                   numeric_fields=["value"], fields_status="explicit",
                   bbox=[104.0, 30.6, 104.3, 30.7]),
                dataset_key=ref, features=big["features"]))
        start = time.perf_counter()
        proj = await project_dataset_readiness(
            seeded["sid"], include_sampling=True)
        elapsed = time.perf_counter() - start
        # 3 refs（含 1k 特征）有界抽样：单次 <10s（profile 是 O(n) 单趟）。
        assert elapsed < 10.0, f"sampling projection too slow: {elapsed:.2f}s"
        assert proj.evidence_tiers["quality"] == "bounded_sample"


class TestRoleAndTruncationConvergence:
    """R1 修复回归：角色状态参与收敛；显式 refs 不误报截断；抽样跳过降级。"""

    def test_converge_table_role_statuses(self):
        from app.services.dataset_semantics.readiness_projection import (
            VERDICT_GAPS,
            VERDICT_READY,
            VERDICT_UNKNOWN,
            ReadinessRef,
            _converge_verdict,
        )

        ok_ref = ReadinessRef(ref="ref:a", read_status="ok")
        assert _converge_verdict(
            refs=[ok_ref], preflight_verdict="compatible",
            role_statuses=["bound"]) == VERDICT_READY
        assert _converge_verdict(
            refs=[ok_ref], preflight_verdict="compatible",
            role_statuses=["stale"]) == VERDICT_UNKNOWN
        assert _converge_verdict(
            refs=[ok_ref], preflight_verdict="compatible",
            role_statuses=["partial"]) == VERDICT_UNKNOWN
        assert _converge_verdict(
            refs=[ok_ref], preflight_verdict="compatible",
            role_statuses=["ambiguous"]) == VERDICT_GAPS
        assert _converge_verdict(
            refs=[ok_ref], preflight_verdict="compatible",
            role_statuses=["not_found"]) == VERDICT_GAPS
        assert _converge_verdict(
            refs=[ok_ref], preflight_verdict="compatible",
            role_statuses=[], sampling_requested=True,
            sampling_skipped=2) == VERDICT_UNKNOWN
        assert _converge_verdict(
            refs=[ok_ref], preflight_verdict="compatible",
            role_statuses=[], truncated_refs=3) == VERDICT_UNKNOWN

    @pytest.mark.asyncio
    async def test_stale_role_binding_downgrades_ready(self, seeded, monkeypatch):
        """recorded 指纹 ≠ 当前 → 绑定 stale → verdict 不得 ready。"""
        import app.services.dataset_semantics.qualification_bridge as qb

        async def _stale_expected(_sid):
            return {seeded["refs"]["boundary"]: "dsd-v1:" + "0" * 64}

        monkeypatch.setattr(qb, "recorded_fingerprints", _stale_expected)
        proj = await project_dataset_readiness(
            seeded["sid"],
            expected_roles=({"role": "boundary",
                             "geometry_kinds": ["polygon"]},))
        d = proj.to_bounded_dict()
        statuses = {r.get("status") for r in (d["roles"] or [])}
        assert "stale" in statuses
        assert d["verdict"] != VERDICT_READY

    @pytest.mark.asyncio
    async def test_explicit_refs_not_counted_as_truncation(self, seeded):
        """20 个会话 refs + 显式请求 2 个 → truncation 不误报。"""
        extra_refs = []
        for i in range(18):
            ref = await seeded["sdm"].store(seeded["sid"], _fc())
            await seeded["store"].put(
                seeded["sid"], ref, _desc(ref))
            extra_refs.append(ref)
        requested = [seeded["refs"]["schools"], seeded["refs"]["boundary"]]
        proj = await project_dataset_readiness(
            seeded["sid"], refs=requested)
        d = proj.to_bounded_dict()
        assert d["truncated_refs"] == 0
        assert "REFS_TRUNCATED" not in d["reason_codes"]
        assert {r["ref"] for r in d["refs"]} == set(requested)
        assert d["verdict"] == VERDICT_READY

    @pytest.mark.asyncio
    async def test_sampling_skip_blocks_ready(self, seeded):
        ids = []
        for i in range(6):
            ref = await seeded["sdm"].store(seeded["sid"], _fc())
            await seeded["store"].put(seeded["sid"], ref, _desc(ref))
            ids.append(ref)
        proj = await project_dataset_readiness(
            seeded["sid"], include_sampling=True)
        d = proj.to_bounded_dict()
        assert d["sampling_skipped_refs"] > 0
        assert d["verdict"] != VERDICT_READY


class TestR2Fixes:
    @pytest.mark.asyncio
    async def test_role_binding_sees_requested_ref_beyond_cap(self, seeded):
        """R2-P2：>16 会话 refs 时，请求的 ref 必须优先进入角色证据集。"""
        extra_refs = []
        for i in range(18):
            ref = await seeded["sdm"].store(seeded["sid"], _fc())
            await seeded["store"].put(seeded["sid"], ref, _desc(ref))
            extra_refs.append(ref)
        # 选择字典序最靠后、且必然落在 16 之外的边界 ref。
        target = sorted(
            [seeded["refs"]["boundary"]] + extra_refs)[-1]
        if target != seeded["refs"]["boundary"]:
            # 把 boundary 描述符改放到最靠后的 ref 名下。
            await seeded["store"].put(
                seeded["sid"], target,
                _desc(target, geom="Polygon"))
        proj = await project_dataset_readiness(
            seeded["sid"], refs=[target],
            expected_roles=({"role": "boundary",
                             "geometry_kinds": ["polygon"]},))
        d = proj.to_bounded_dict()
        role = (d["roles"] or [{}])[0]
        assert role.get("status") in ("bound", "bound_by_ref"), role
        assert role.get("ref_id") == target

    @pytest.mark.asyncio
    async def test_explicit_refs_over_cap_reports_truncation(self, seeded):
        """R2-P3：内部直调 >16 refs → 如实截断披露（不是静默丢）。"""
        requested = [f"ref:missing-{i}" for i in range(20)]
        proj = await project_dataset_readiness(
            seeded["sid"], refs=requested)
        d = proj.to_bounded_dict()
        assert d["truncated_refs"] == 4
        assert "REFS_TRUNCATED" in d["reason_codes"]
        assert len(d["refs"]) <= 16
        assert d["verdict"] == VERDICT_UNKNOWN
