"""独立审查 C（R1）缺陷的针对性复现与回归测试。

每条对应审查报告里的一个问题；修复后必须转绿，且不得靠改阈值/跳过用例。
"""
from __future__ import annotations

import copy

import pytest

from app.services.project_runtime.refresh.contracts import (
    ChangeEvidence,
    EvidenceLevel,
    FeatureIdKind,
    MAX_SNAPSHOT_FEATURES,
    SourceSnapshot,
)
from app.services.project_runtime.refresh.diff import compute_source_diff
from app.services.project_runtime.refresh.execution import (
    InMemoryMapSpecPort,
    verify_no_drift,
)
from app.services.project_runtime.refresh.impact import build_refresh_plan
from app.services.project_runtime.refresh.merge import three_way_merge
from app.services.project_runtime.refresh.records import RefreshProposal
from app.services.project_runtime.refresh.service import ProjectDataRefreshService
from app.services.project_runtime.refresh.sources import StaticPayloadProvider
from app.services.project_runtime.refresh.store import (
    RefreshStore,
    reset_refresh_store,
)

DAG = {
    "nodes": [{"node_id": n, "parameters": []} for n in (
        "data:schools", "data:population", "analysis:heat",
        "analysis:normalized", "output:legend", "output:map")],
    "edges": [
        {"from": "data:schools", "to": "analysis:heat"},
        {"from": "data:population", "to": "analysis:normalized"},
        {"from": "analysis:heat", "to": "output:map"},
        {"from": "analysis:normalized", "to": "output:map"},
    ],
}


def _snap(n: int, *, version: str = "c1", crs: str = "EPSG:4326",
          unit: str = "person") -> SourceSnapshot:
    return SourceSnapshot(
        logical_id="ds://schools", version_token=version,
        evidence=EvidenceLevel.CONTENT_EXACT,
        fingerprints={"content": version, "schema": f"schema:{unit}",
                      "metadata": "m0", "crs": crs},
        schema_fields={"students": f"int|{unit}"}, crs=crs,
        bbox=[103.9, 30.5, 104.2, 30.8],
        features={f"s{i}": {"properties": {"students": i},
                            "geometry": "POINT(1 1)"} for i in range(n)},
        feature_id_kind=FeatureIdKind.STABLE,
        analysis_roles=["data:schools"],
    )


# ── R1-P1-1：静默截断不得产生假精确 / silently unchanged ───────────

def test_r1_p1_1_truncation_is_flagged_and_never_fakes_exact_counts():
    base = _snap(MAX_SNAPSHOT_FEATURES + 44, version="c1")
    cur = _snap(MAX_SNAPSHOT_FEATURES + 44, version="c2")
    # Pydantic 有界截断必须自动置位
    assert len(base.features) == MAX_SNAPSHOT_FEATURES
    assert base.truncated is True and base.sampled is True
    assert len(cur.features) == MAX_SNAPSHOT_FEATURES
    assert cur.truncated is True

    diff = compute_source_diff(baseline=base, current=cur)
    assert diff.evidence is not ChangeEvidence.EXACT
    assert diff.exact_counts is None
    assert diff.truncated is True
    assert diff.seed_targets, "must never produce an empty seed set for a real change"

    plan = build_refresh_plan(diffs=[diff], dag=DAG)
    assert plan.conservative is True
    assert len(plan.recompute) == len(DAG["nodes"])
    assert plan.reuse == []


def test_r1_p1_1_small_exact_case_still_precise():
    base, cur = _snap(5, version="c1"), _snap(5, version="c2")
    cur.features["s5"] = {"properties": {"students": 5}, "geometry": "POINT(1 1)"}
    diff = compute_source_diff(baseline=base, current=cur)
    assert diff.evidence is ChangeEvidence.EXACT
    assert diff.exact_counts.added == 1
    assert diff.truncated is False


# ── R1-P1-2：客户端 style_only 不得跳过真实差异 ─────────────────────

def test_r1_p1_2_style_only_cannot_suppress_real_data_changes():
    base, cur = _snap(5, version="c1"), _snap(5, version="c2")
    cur.features["s5"] = {"properties": {"students": 5}, "geometry": "POINT(1 1)"}
    diff = compute_source_diff(baseline=base, current=cur)
    plan = build_refresh_plan(diffs=[diff], dag=DAG, style_only=True)
    assert plan.style_only is False
    assert plan.recompute, "real data change must still recompute"
    assert any("style_only request ignored" in w for w in plan.warnings)


def test_r1_p1_2_genuine_style_only_still_zero_recompute():
    plan = build_refresh_plan(diffs=[], dag=DAG, style_only=True)
    assert plan.style_only is True and plan.recompute == []
    assert plan.proposal_fingerprint.startswith("g10:")


# ── R1-P2：漂移检查空值 fail-closed ────────────────────────────────

def test_r1_p2_empty_owner_and_missing_fingerprint_fail_closed():
    prop = RefreshProposal(
        proposal_id="g10p-x", project_id="proj-x", owner_id="",
        mapspec_fingerprint="", mapspec_revision=3,
        proposal_fingerprint="g10:abc",
    )
    drift = verify_no_drift(
        proposal=prop, current_versions={}, current_revision=3,
        current_mapspec_fingerprint="fp", owner_id="intruder",
    )
    assert "owner_permission_changed" in drift
    assert any("mapspec" in d for d in drift)

    prop.owner_id = "owner"
    prop.mapspec_fingerprint = "fp"
    assert verify_no_drift(
        proposal=prop, current_versions={}, current_revision=3,
        current_mapspec_fingerprint="fp", owner_id="owner",
    ) == []


# ── R1-P2：候选正常删除图层不应一律阻断采纳 ────────────────────────

def test_r1_p2_normal_layer_removal_is_not_a_conflict():
    base = {"layers": [{"id": "L1", "paint": {"c": 1}},
                       {"id": "L2", "paint": {"c": 2}}],
            "components": [], "workbench": {}}
    current = copy.deepcopy(base)
    candidate = {"layers": [{"id": "L1", "paint": {"c": 1}}],
                 "components": [], "workbench": {}}
    result = three_way_merge(baseline=base, current=current, candidate=candidate)
    assert result.conflicts == []
    assert result.adoptable is True

    # 但用户给被删层挂了标注 → 必须显式冲突
    result2 = three_way_merge(baseline=base, current=current, candidate=candidate,
                              annotation_targets={"L2": "name"})
    assert any(c.kind == "deleted_annotation_target" for c in result2.conflicts)
    assert result2.adoptable is False


# ── R1-P1-3 / P2：硬语义错误、回退不覆盖用户后续编辑 ───────────────

@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path / "data"))
    reset_refresh_store()
    yield
    reset_refresh_store()


@pytest.fixture
def db():
    from app.core.database import Base, Engine, SessionLocal
    from app.models.project import Project, ProjectDataset

    Base.metadata.create_all(bind=Engine)
    with SessionLocal() as s:
        s.query(ProjectDataset).filter(ProjectDataset.id == "ds-r1").delete()
        s.query(Project).filter(Project.id == "proj-r1").delete()
        s.add(Project(id="proj-r1", name="r1", owner_id="u-r1", status="active"))
        s.add(ProjectDataset(id="ds-r1", project_id="proj-r1", name="schools",
                             source_type="upload", source_ref="ref-r1",
                             version_fingerprint="fp-v1", crs="EPSG:4326"))
        s.commit()
        try:
            yield s
        finally:
            # 清理本会话提交的行，避免同 worker 后续测试读到残留的 name="r1" 项目。
            s.rollback()
            s.query(ProjectDataset).filter(ProjectDataset.id == "ds-r1").delete()
            s.query(Project).filter(Project.id == "proj-r1").delete()
            s.commit()


def _payload(version: int, *, crs: str = "EPSG:4326", unit: str = "person") -> dict:
    return {"descriptor": {
        "content_hash": f"h{version}", "content_revision": version,
        "crs": crs, "bbox": [103.9, 30.5, 104.2, 30.8],
        "field_schema": {"name": {"type": "str"},
                         "students": {"type": "int", "unit": unit}},
        "field_schema_complete": True, "estimated_bytes": 1024,
        "feature_count": 3},
        "payload": {"type": "FeatureCollection", "features": [
            {"type": "Feature", "id": f"s{i}",
             "properties": {"name": f"s{i}", "students": i},
             "geometry": "POINT(1 1)"} for i in range(3)]}}


def _svc(payload: dict) -> ProjectDataRefreshService:
    return ProjectDataRefreshService(
        store=RefreshStore(),
        port=InMemoryMapSpecPort(
            {"title": "t", "layers": [{"id": "L1", "source": "ref://schools"}],
             "components": [], "workbench": {}}, revision=3),
        payload_provider=StaticPayloadProvider({"ref-r1": payload}),
    )


@pytest.mark.asyncio
async def test_r1_p1_3_single_unit_change_blocks_adoption(db):
    svc = _svc(_payload(1))
    await svc.check_updates(db, project_id="proj-r1", session_id="sess-r1",
                            user_id="u-r1")
    # 仅单位变化（CRS 不变）
    svc.payload_provider = StaticPayloadProvider(
        {"ref-r1": _payload(2, unit="thousand_person")})
    proposal = await svc.preview(db, project_id="proj-r1", session_id="sess-r1",
                                 user_id="u-r1", dag=DAG)
    result = await svc.execute(db, project_id="proj-r1",
                               proposal_id=proposal.proposal_id, user_id="u-r1")
    candidate = result["candidate"]
    assert candidate.hard_semantic_errors, "single unit change must be a hard error"
    assert candidate.adoptable is False


@pytest.mark.asyncio
async def test_r1_p2_rollback_refuses_to_overwrite_post_adoption_user_edits(db):
    svc = _svc(_payload(1))
    await svc.check_updates(db, project_id="proj-r1", session_id="sess-r1",
                            user_id="u-r1")
    p2 = _payload(2)
    p2["payload"]["features"].append(
        {"type": "Feature", "id": "s3", "properties": {"name": "s3", "students": 3},
         "geometry": "POINT(1 1)"})
    svc.payload_provider = StaticPayloadProvider({"ref-r1": p2})
    proposal = await svc.preview(db, project_id="proj-r1", session_id="sess-r1",
                                 user_id="u-r1", dag=DAG)
    await svc.execute(db, project_id="proj-r1",
                      proposal_id=proposal.proposal_id, user_id="u-r1")
    adopted = await svc.adopt(db, project_id="proj-r1",
                              proposal_id=proposal.proposal_id, user_id="u-r1")
    assert adopted.status == "adopted"

    # 采纳之后用户又编辑了 MapSpec
    await svc.port.commit("sess-r1", {"title": "user edit after adoption",
                                      "layers": [], "components": [],
                                      "workbench": {}},
                          expected_revision=adopted.revision_after,
                          mutation_id="user-edit")
    rollback = await svc.rollback(project_id="proj-r1",
                                  proposal_id=proposal.proposal_id, user_id="u-r1")
    assert rollback.status == "blocked"
    assert any("user edits after adoption" in w for w in rollback.warnings)
    assert rollback.version_adoption == "unchanged"


# ── R1-P2：路径白名单 / 生产 MapSpec CAS 真实覆盖 ──────────────────

def test_r1_p2_store_rejects_path_traversal_ids():
    store = RefreshStore()
    assert store.load_proposal("proj-r1", "../../etc/passwd") is None
    assert store.load_candidate_doc("proj-r1", "../x") is None
    assert store.load_doc("proj-r1", "a/b") is None
    ok, holder = store.acquire_lease("proj-r1", "../../escape")
    assert ok is False and "invalid lease key" in str(holder)


@pytest.mark.asyncio
async def test_r1_p2_production_mapspec_port_cas_and_revision_monotonic():
    """真实 SessionMapSpecPort + MapSpecStore.save_mapspec（非内存端口）。"""
    from app.services.mapspec.store import mapspec_store_instance
    from app.services.project_runtime.refresh.execution import SessionMapSpecPort

    sid = "sess-g10-prod-cas"
    await mapspec_store_instance.save_mapspec(
        sid, {"title": "base", "layers": []}, mutation_revision=1)
    port = SessionMapSpecPort()
    _doc, rev = await port.read(sid)
    assert rev == 1

    first = await port.commit(
        sid, {"title": "candidate", "layers": [{"id": "L1"}]},
        expected_revision=1, mutation_id="g10-cas-1")
    assert first["status"] == "committed", first
    assert first["revision_after"] == 2
    assert first["revision_before"] == 1

    stale = await port.commit(
        sid, {"title": "stale", "layers": []},
        expected_revision=1, mutation_id="g10-cas-2")
    assert stale["status"] == "superseded"
    doc, rev = await port.read(sid)
    assert rev == 2 and doc.get("title") == "candidate"


# ── R2 二审：cap 配额 / 实例重验证 / 短尾绑定 ─────────────────────

@pytest.mark.asyncio
async def test_r2_p2_cap_counts_only_manifests_and_keeps_baseline_docs(monkeypatch):
    from app.services.project_runtime.refresh import store as store_mod

    monkeypatch.setattr(store_mod, "MAX_PROPOSALS_PER_PROJECT", 3)
    store = RefreshStore()
    for i in range(5):
        pid = f"g10p-r2p{i:03d}"
        await store.save_proposal(RefreshProposal(
            proposal_id=pid, project_id="proj-r1", owner_id="u-r1",
            proposal_fingerprint="g10:abc"))
        await store.save_doc("proj-r1", f"g10p-{pid}-baseline", {"n": i})
    manifests = [f for f in store_mod._dir("proj-r1").glob("g10p-*.json")
                 if not f.name.endswith(".doc.json")]
    docs = list(store_mod._dir("proj-r1").glob("*.doc.json"))
    assert len(manifests) == 3, [f.name for f in manifests]
    # F337：未被 GC 回收的存活提案的 baseline 文档保留（不被误删）；被回收提案
    # 的孤儿 baseline 同步清理（旧断言 len(docs)==5 恰是 F337 报告的孤儿残留）。
    docs_names = sorted(d.name for d in docs)
    assert len(docs) == 3, f"surviving baselines kept, evicted baselines cleaned: {docs_names}"
    for i in (2, 3, 4):
        assert f"g10p-g10p-r2p{i:03d}-baseline.doc.json" in docs_names


def test_r2_p2_revalidate_instance_reapplies_truncation():
    s = _snap(5)
    s.features = {f"x{i}": {"properties": {"n": i}, "geometry": "POINT(1 1)"}
                  for i in range(MAX_SNAPSHOT_FEATURES + 10)}
    s.truncated = False
    s.sampled = False
    s2 = SourceSnapshot.model_validate(s)
    assert len(s2.features) == MAX_SNAPSHOT_FEATURES
    assert s2.truncated is True and s2.sampled is True


def test_r2_p2_rebind_short_logical_ids_have_no_substring_collision():
    from app.services.project_runtime.refresh.contracts import SourceDiff
    from app.services.project_runtime.refresh.service import _rebind_sources

    diffs = [
        SourceDiff(logical_id="dataset:a", change_class="content"),
        SourceDiff(logical_id="dataset:b", change_class="content"),
    ]
    versions = {"dataset:a": "vA", "dataset:b": "vB"}
    doc = {
        "sources": {"dataset-b": {"ref": "ref://dataset-b"}},
        "layers": [{"id": "L1", "source": "ref://dataset-b"}],
    }
    out = _rebind_sources(doc, diffs=diffs, source_versions=versions)
    assert out["sources"]["dataset-b"]["content_revision"] == "vB"
    assert out["layers"][0]["data_binding"]["logical_id"] == "dataset:b"

    listed = {
        "sources": [{"id": "dataset-b", "ref": "ref://dataset-b"}],
        "layers": [{"id": "L1", "source": "ref://dataset-b"}],
    }
    out2 = _rebind_sources(listed, diffs=diffs, source_versions=versions)
    assert out2["sources"][0]["content_revision"] == "vB"


def test_r1_p1_rebind_multi_source_never_writes_foreign_token_to_unmatched_layer():
    from app.services.project_runtime.refresh.contracts import SourceDiff
    from app.services.project_runtime.refresh.service import _rebind_sources

    diffs = [
        SourceDiff(logical_id="dataset:a", change_class="content"),
        SourceDiff(logical_id="dataset:b", change_class="content"),
    ]
    versions = {"dataset:a": "vA", "dataset:b": "vB"}
    doc = {
        "sources": {"dataset:a": {"ref": "ref://a"},
                    "dataset:b": {"ref": "ref://b"}},
        "layers": [
            # 精确命中 dataset:b
            {"id": "L-b", "source": "ref://b"},
            # 绑到未变化的 dataset:z，source 也不含任何变化源 → 必须原样保留
            {"id": "L-z", "source": "ref://z",
             "data_binding": {"logical_id": "dataset:z", "version_token": "vZ"}},
        ],
    }
    out = _rebind_sources(doc, diffs=diffs, source_versions=versions)
    assert out["layers"][0]["data_binding"] == {"logical_id": "dataset:b",
                                               "version_token": "vB"}
    # 匹配不到的 layer 不得被回退写成「首个」变化源的 logical_id/token
    assert out["layers"][1]["data_binding"] == {"logical_id": "dataset:z",
                                                "version_token": "vZ"}

    # 单一变化源时仍回退到唯一来源（既有行为不变）
    single = _rebind_sources(
        {"layers": [{"id": "L1", "source": "ref://schools-v1"}]},
        diffs=[SourceDiff(logical_id="dataset:only", change_class="content")],
        source_versions={"dataset:only": "vOnly"},
    )
    assert single["layers"][0]["data_binding"] == {"logical_id": "dataset:only",
                                                   "version_token": "vOnly"}


# ── P3 修复回归（本波 7 条发现中的行为性缺陷） ──────────────────────

@pytest.mark.asyncio
async def test_p3_candidate_without_fingerprint_is_blocked():
    """execution.py:188 —— 未设 candidate_fingerprint 必须 fail-closed。"""
    from app.lib.data.fingerprints import canonical_fingerprint
    from app.services.project_runtime.refresh.contracts import CandidateStatus
    from app.services.project_runtime.refresh.execution import commit_candidate
    from app.services.project_runtime.refresh.records import RefreshCandidate

    current_doc = {"title": "base", "layers": []}
    prop = RefreshProposal(
        proposal_id="g10p-p3fp", project_id="proj-x", session_id="sess-x",
        owner_id="owner", mapspec_revision=3,
        mapspec_fingerprint=canonical_fingerprint(current_doc),
        proposal_fingerprint="g10:abc",
    )
    port = InMemoryMapSpecPort(copy.deepcopy(current_doc), revision=3)
    candidate = RefreshCandidate(
        candidate_id="g10c-g10p-p3fp", proposal_id="g10p-p3fp",
        project_id="proj-x", status=CandidateStatus.PARTIAL,
        candidate_fingerprint="", adoptable=True,
    )
    receipt, _before = await commit_candidate(
        port=port, proposal=prop, candidate=candidate,
        candidate_doc={"title": "candidate", "layers": [{"id": "L1"}]},
        current_versions={}, owner_id="owner",
    )
    assert receipt.status == "blocked"
    assert port.commits == []


def test_p3_plan_truncation_disclosed_and_consistent():
    """impact.py:224 —— >64 节点时计划列表/裁决/预算必须一致且披露。"""
    from app.services.project_runtime.refresh.contracts import SourceDiff

    dag = {"nodes": [{"node_id": f"n{i}", "parameters": []} for i in range(100)],
           "edges": []}
    diff = SourceDiff(logical_id="ds://schools", change_class="unknown",
                      evidence=ChangeEvidence.UNKNOWN,
                      seed_targets=["recipe"])
    plan = build_refresh_plan(diffs=[diff], dag=dag)
    assert plan.conservative is True
    assert len(plan.recompute) == 64
    assert plan.estimated_budget["recompute_nodes"] == 64
    assert plan.estimated_budget["estimated_tool_calls"] == 64
    assert set(plan.decisions) == set(plan.recompute)
    assert any("truncated to 64" in w for w in plan.warnings)


def test_p3_duplicate_feature_ids_disable_exact_alignment():
    """sources.py:114 —— 重复稳定 ID 不得后写胜/静默丢行。"""
    from types import SimpleNamespace

    from app.services.project_runtime.refresh.sources import (
        _extract_features,
        build_snapshot,
    )

    payload = {"type": "FeatureCollection", "features": [
        {"id": "dup", "properties": {"v": 1}, "geometry": "POINT(1 1)"},
        {"id": "dup", "properties": {"v": 2}, "geometry": "POINT(1 1)"},
    ]}
    features, kind, truncated = _extract_features(payload)
    assert features == {}
    assert kind is FeatureIdKind.NONE
    assert truncated is True

    row = SimpleNamespace(id="ds-x", name="x", version_fingerprint="fp",
                          source_type="upload", crs="", quality_status="")
    snap = build_snapshot(logical_id="dataset:ds-x", row=row, descriptor={},
                          payload=payload)
    assert snap.features == {}
    assert snap.truncated is True


def test_p3_release_lease_keeps_token_file_for_inode_safety():
    """F398（覆盖旧 R5 P3 断言）：release 只 LOCK_UN + close，锁文件常驻不 unlink。

    unlink 后再 close 会让第三方在旧 inode 仍持锁/等待锁时对同名路径 open(O_CREAT)
    建新 inode 并加锁成功 → 双持有租约。锁已释放的正确判据是「可重新 acquire」。
    """
    from app.services.project_runtime.refresh import store as store_mod

    store = RefreshStore()
    ok, _holder = store.acquire_lease("proj-r1", "g10p-x-exec")
    assert ok
    lease = store_mod._dir("proj-r1") / "g10p-x-exec.lease"
    assert lease.is_file()
    store.release_lease("proj-r1", "g10p-x-exec")
    assert lease.exists(), "F398: lease inode must remain on disk after release"
    ok2, _ = store.acquire_lease("proj-r1", "g10p-x-exec")
    assert ok2, "released lease must be re-acquirable"
    store.release_lease("proj-r1", "g10p-x-exec")


@pytest.mark.asyncio
async def test_p3_cap_sweep_hands_only_stale_leases_to_safe_reclaim(monkeypatch):
    """F398 follow-up：release 仍绝不 unlink lease，但 lease 不能只增不减——cap 只把
    「超过 1h」的 lease 交给 inode 安全的回收（回收方自己按 flock 拒绝持有中的）；
    新鲜 lease 与非 lease 文件绝不触碰。回收本体（持锁核对 inode 再 unlink）见
    tests/unit/test_r6_p3_conc_followup_fixes.py。"""
    import os
    import time

    from app.services.project_runtime.refresh import store as store_mod

    store = RefreshStore()
    d = store_mod._dir("proj-r1")
    d.mkdir(parents=True, exist_ok=True)
    stale = d / "g10p-old-exec.lease"
    stale.write_text("{}", encoding="utf-8")
    held_stale = d / "g10p-held-exec.lease"
    held_stale.write_text("{}", encoding="utf-8")
    fresh = d / "g10p-new-exec.lease"
    fresh.write_text("{}", encoding="utf-8")
    manifest = d / "g10p-new-exec.json"
    manifest.write_text("{}", encoding="utf-8")
    old = time.time() - 7200
    os.utime(stale, (old, old))
    os.utime(held_stale, (old, old))
    handed: list[str] = []

    def _reclaim(path: str) -> bool:
        name = os.path.basename(path)
        handed.append(name)
        if path != str(held_stale):
            os.unlink(path)  # 空闲且陈旧：回收成功
            return True
        return False  # 仍被持有：真实回收方在此 flock(LOCK_EX|LOCK_NB) 失败

    monkeypatch.setattr(store_mod, "reclaim_lease_file", _reclaim)

    await store._enforce_cap("proj-r1")

    assert sorted(handed) == ["g10p-held-exec.lease", "g10p-old-exec.lease"], handed
    assert not stale.exists(), "过期且空闲的 lease 必须被回收"
    assert held_stale.exists(), "持有中的 lease 不得被回收"
    assert fresh.exists() and manifest.exists(), "新鲜 lease / 非 lease 文件不得触碰"


@pytest.mark.asyncio
async def test_p3_status_does_not_scan_all_proposals():
    """service.py:441 —— status() 不得为死循环全量 glob/解析 proposal。"""
    store = RefreshStore()
    prop = RefreshProposal(proposal_id="g10p-status", project_id="proj-r1",
                           owner_id="u-r1", proposal_fingerprint="g10:abc")
    assert await store.save_proposal(prop)

    async def _forbidden(project_id):
        raise AssertionError("status() must not list all proposals")

    store.list_proposals = _forbidden  # type: ignore[assignment]
    svc = ProjectDataRefreshService(
        store=store, port=InMemoryMapSpecPort({}, revision=0))
    data = await svc.status(project_id="proj-r1", proposal_id="g10p-status",
                            user_id="u-r1")
    assert data["proposal_status"] == "preview"
    assert data["candidate_status"] == "not_started"
