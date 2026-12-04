"""P3 —— 图集成员索引页（atlas index page）端到端。

验收映射（GOAL-20261203-P3 Oracle）：
- 测试⑦：5 成员图集（include_index）→ 索引页存在、页码与
  print_layout_authoring.page_numbering（最终启用页序）一致；
- 测试⑧：2 成员图集 → 无索引页 + ``index_page_skipped_few_members`` 披露；
- 测试⑨：QA 第 5 门 —— 索引页缺席 / 页码集合不一致 / 少员出现索引页，
  各自违规；
- 测试⑩：索引页进 executor 产物证据（result_summary.pages 投影 =
  generated_files producers 的 ``acceptance.pages`` 数据源，血缘指向
  图集批次）。

管线全真实执行（规划/编译/WeasyPrint 组装/QA），synthetic 文档为
simulated 合成数据（fixtures 同纪律）。
"""
from __future__ import annotations

import pytest

weasyprint = pytest.importorskip("weasyprint")

from app.lib.cartography.atlas_job_spec import AtlasJobSpec, ClassificationScope
from app.lib.cartography.publication_ir import AtlasPolicy
from app.services.atlas_batch.executor import execute_atlas_job
from app.services.atlas_batch.planner import plan_atlas_binding
from app.services.atlas_batch.qa import (
    verify_atlas_pages,
    verify_index_page,
)
from app.services.jobs.lifecycle import JobKind
from app.services.jobs.store import DurableJobStore

from .fixtures import district_document, spec_params

pytestmark = pytest.mark.cartography


def _spec(params=None):
    p = spec_params(**(params or {}))
    return AtlasJobSpec(
        spec_version=p["spec_version"], session_id=p["session_id"],
        atlas=AtlasPolicy(**p["atlas"]),
        classification_scope=ClassificationScope(
            p.get("classification_scope", "shared")),
        target_dpi=p["target_dpi"], title=p["title"],
        simulated_data=p.get("simulated_data", False),
    )


# ── 测试⑦：5 成员图集 → 索引页存在、页码与 pages.py 一致 ─────────────────


def test_index_page_present_with_matching_numbers(atlas_job_db, atlas_spec_store):
    document = district_document(districts=5)
    atlas_spec_store["set_document"](document)
    spec = _spec({"atlas": {**spec_params()["atlas"], "include_index": True}})
    plan = plan_atlas_binding(spec, document)

    assert [b.cover for b in plan.bindings] == [True, False, False, False,
                                                False, False, False]
    index_bindings = [b for b in plan.bindings if b.index_members is not None]
    assert len(index_bindings) == 1
    index_binding = index_bindings[0]
    assert index_binding.page_number == 2, "索引页插在封面之后、成员页之前"

    members = [b for b in plan.bindings
               if not b.cover and b.index_members is None]
    member_numbers = {b.page_number for b in members}
    listed = {int(m["page_number"]) for m in index_binding.index_members}
    assert listed == member_numbers, "索引页页码集合 == 成员页页码集合"
    assert member_numbers == {3, 4, 5, 6, 7}, "成员页码 = 最终启用页序（封面1+索引2）"

    # 页码与 print_layout_authoring 同口径（最终启用页序）
    from app.services.print_layout_authoring.pages import (
        page_numbering,
        planner_pages,
        sync_pages,
    )

    real = planner_pages(document, spec.atlas)
    synced = sync_pages({"atlas": {"pages": []}}, document, spec.atlas)
    numbering = page_numbering(synced["plan"])
    by_page_id = numbering["by_page_id"]
    for m in index_binding.index_members:
        row = by_page_id.get(str(m["page_id"]))
        assert row is not None, f"索引成员 {m['page_id']} 必须在作者计划页序中"
        assert int(row["page_number"]) == int(m["page_number"]), \
            f"页码一致：plan={row['page_number']} index={m['page_number']}"
    assert [p["structural"] for p in real][:2] == [True, True], \
        "封面/索引页是结构页（成员页帽豁免口径）"


# ── 测试⑧：2 成员图集 → 无索引页 + skipped 披露 ──────────────────────────


def test_few_members_skip_index_with_disclosure(atlas_job_db, atlas_spec_store):
    document = district_document(districts=2)
    atlas_spec_store["set_document"](document)
    spec = _spec({"atlas": {**spec_params()["atlas"], "include_index": True}})
    plan = plan_atlas_binding(spec, document)
    assert not [b for b in plan.bindings if b.index_members is not None], \
        "成员页 <3 不生成索引页"

    report = verify_atlas_pages(
        plan.bindings, [b.page_id for b in plan.bindings],
        classification_scope=spec.classification_scope,
        classification_scope_disclosed=True)
    report = verify_index_page(report, plan.bindings, index_requested=True)
    assert report.passed is True, "少员披露不是失败"
    assert report.index_page_skipped_few_members is True
    assert report.index_page_present is None


# ── 测试⑨：QA 第 5 门（缺席 / 页码不一致 / 少员出现索引页）───────────────


class _B:
    """最小 binding 桩（test_page_compiler_and_qa 同模板 + index_members）。"""

    def __init__(self, page_id, page_number, cover=False, index_members=None):
        self.page_id = page_id
        self.page_number = page_number
        self.cover = cover
        self.index_members = index_members
        self.bounds = [0.0, 0.0, 1.0, 1.0]
        self.legend_digest = "d"


def _base_report(bindings):
    return verify_atlas_pages(
        bindings, [b.page_id for b in bindings],
        classification_scope="local",
        classification_scope_disclosed=True)


def test_qa_gate_fails_when_index_missing():
    members = [_B(f"m{i}", i + 2) for i in range(5)]
    report = verify_index_page(_base_report(members), members,
                               index_requested=True)
    assert report.passed is False
    assert report.index_page_present is False
    assert any(v["code"] == "atlas_index_page_missing"
               for v in report.violations)


def test_qa_gate_fails_on_member_number_mismatch():
    members = [_B(f"m{i}", i + 3) for i in range(5)]
    index = _B("index", 2, index_members=[
        {"page_id": "m0", "title": "", "page_number": 3},
        {"page_id": "m1", "title": "", "page_number": 4},
        # m2 页码写错（5 → 9）：缺员 + 多员同现
        {"page_id": "mx", "title": "", "page_number": 9},
    ])
    bindings = members[:1] + [index] + members[1:]
    report = verify_index_page(_base_report(bindings), bindings,
                               index_requested=True)
    assert report.passed is False
    assert report.index_page_present is True
    assert any(v["code"] == "atlas_index_members_mismatch"
               for v in report.violations)


def test_qa_gate_fails_when_index_unexpected_for_few_members():
    members = [_B(f"m{i}", i + 2) for i in range(2)]
    index = _B("index", 1, index_members=[
        {"page_id": "m0", "title": "", "page_number": 2},
        {"page_id": "m1", "title": "", "page_number": 3},
    ])
    bindings = [index] + members
    report = verify_index_page(_base_report(bindings), bindings,
                               index_requested=True)
    assert report.passed is False
    assert report.index_page_skipped_few_members is True
    assert any(v["code"] == "atlas_index_page_unexpected"
               for v in report.violations)


def test_qa_gate_not_applicable_without_request():
    members = [_B(f"m{i}", i + 1) for i in range(5)]
    report = verify_index_page(_base_report(members), members,
                               index_requested=False)
    assert report.passed is True
    assert report.index_page_present is None


def test_structural_index_page_exempt_from_bounds_and_classification_gates():
    """索引页无 bounds / 无 legend_digest —— 门 3/4 豁免（结构页口径）。"""
    members = [_B(f"m{i}", i + 3) for i in range(4)]
    index = _B("index", 2, index_members=[
        {"page_id": b.page_id, "title": "", "page_number": b.page_number}
        for b in members
    ])
    index.bounds = None
    index.legend_digest = None
    bindings = [index] + members
    report = _base_report(bindings)
    assert report.passed is True, "结构页不得触发范围/分类门"
    report = verify_index_page(report, bindings, index_requested=True)
    assert report.passed is True and report.index_page_present is True


# ── 测试⑩：索引页进产物证据（generated_files 投影数据源）─────────────────


def _make_job(sess, params=None):
    with sess() as db:
        job = DurableJobStore.create_sync(
            db,
            dispatch_spec={"task": "app.services.atlas_batch.tasks.run_atlas_export",
                           "args": [], "kwargs": {}},
            task_type="atlas_export",
            kind=JobKind.atlas_export,
            display_name="索引页测试图册",
            parameters=spec_params(**(params or {})),
            session_id=(params or {}).get("session_id", "sess-atlas-test"),
            owner_id="atlas-test-user",
        )
        db.commit()
        return int(job.id)


def test_index_page_in_job_artifacts_and_lineage(atlas_exports, atlas_job_db,
                                                 atlas_spec_store):
    atlas_spec_store["set_document"](district_document(districts=5))
    job_id = _make_job(atlas_job_db, {
        "atlas": {**spec_params()["atlas"], "include_index": True}})
    result = execute_atlas_job(job_id)

    # 封面 + 索引 + 5 成员 = 7 页（PDF 实际页数一致 —— 门 2 复核）
    assert result["page_count_expected"] == 7
    assert result["page_count_pdf"] == 7
    assert result["qa"]["passed"] is True
    assert result["qa"]["index_page_present"] is True
    assert result["qa"]["index_page_skipped_few_members"] is False

    # result["pages"]（finish_job 原样持久化为 result_summary）=
    # generated_files producers 的 acceptance.pages 数据源
    # （producers.py 对 completed atlas job 只读投影，零索引特判），
    # 血缘：FileProvenance(kind="atlas", authority_id=job_id)。
    summary = result
    assert isinstance(summary.get("pages"), list)
    page_rows = {str(p.get("page_id")): p for p in summary["pages"]
                 if isinstance(p, dict)}
    index_rows = [pid for pid, p in page_rows.items()
                  if pid.startswith("index")]
    assert index_rows, "索引页必须在 result_summary.pages 投影中（目录可见）"
    index_row = page_rows[index_rows[0]]
    assert int(index_row["page_number"]) == 2
    assert index_row.get("status") == "rendered"
    # generated_files acceptance.pages 投影（producers.py 同键集）含索引页
    acceptance_pages = [
        {k: p.get(k) for k in ("page_id", "title", "page_number",
                               "status", "error", "feature_count")}
        for p in summary["pages"] if isinstance(p, dict)
    ]
    assert any(str(p.get("page_id")) == index_rows[0]
               for p in acceptance_pages)
    # 血缘指向图集批次：artifacts 走既有 ref:export 台账 + manifest 成员
    assert set(result["artifacts"]) == {"pdf", "manifest"}


# ── review C 清偿：P0-1 no-cover 页序 / P2-3 门健壮性 / P2-2 投影 ─────────


def test_index_page_without_cover_numbering(atlas_job_db, atlas_spec_store):
    """P0-1 回归：include_cover=False + include_index=True → 索引页在最前
    （[index, m0…]），成员页码 == 最终启用页序（缺此测试即为假绿面）。"""
    document = district_document(districts=4)
    atlas_spec_store["set_document"](document)
    spec = _spec({"atlas": {**spec_params()["atlas"], "include_cover": False,
                            "include_index": True}})
    plan = plan_atlas_binding(spec, document)
    assert [b.cover for b in plan.bindings] == [False] * 5
    index_bindings = [b for b in plan.bindings if b.index_members is not None]
    assert len(index_bindings) == 1
    assert index_bindings[0].page_number == 1, "无封面 → 索引页就是首页"
    members = [b for b in plan.bindings if b.index_members is None]
    assert {b.page_number for b in members} == {2, 3, 4, 5}
    assert {int(m["page_number"]) for m in index_bindings[0].index_members} \
        == {2, 3, 4, 5}, "成员页码集合 == 最终启用页序（review C P0-1）"

    # QA 门同配置通过（真实 planner 输出喂真实门）
    report = verify_atlas_pages(
        plan.bindings, [b.page_id for b in plan.bindings],
        classification_scope=spec.classification_scope,
        classification_scope_disclosed=True)
    report = verify_index_page(report, plan.bindings, index_requested=True)
    assert report.passed is True and report.index_page_present is True

    # 与 print_layout_authoring 页码口径一致
    from app.services.print_layout_authoring.pages import (
        page_numbering, sync_pages,
    )

    synced = sync_pages({"atlas": {"pages": []}}, document, spec.atlas)
    numbering = page_numbering(synced["plan"])
    for m in index_bindings[0].index_members:
        row = numbering["by_page_id"].get(str(m["page_id"]))
        assert row is not None and int(row["page_number"]) == int(m["page_number"])


def test_qa_gate_duplicate_index_pages():
    members = [_B(f"m{i}", i + 2) for i in range(4)]
    dup1 = _B("index", 1, index_members=[
        {"page_id": b.page_id, "title": "", "page_number": b.page_number}
        for b in members])
    dup2 = _B("index-2", 2, index_members=list(dup1.index_members))
    bindings = [dup1, dup2] + members
    report = verify_index_page(_base_report(bindings), bindings,
                               index_requested=True)
    assert report.passed is False
    assert any(v["code"] == "atlas_index_page_duplicate"
               for v in report.violations), "重复索引页独立违规码（review C P2-3）"


def test_qa_gate_tolerates_non_integer_member_numbers():
    members = [_B(f"m{i}", i + 2) for i in range(4)]
    index = _B("index", 1, index_members=[
        {"page_id": "m0", "title": "", "page_number": 2},
        {"page_id": "m1", "title": "", "page_number": "not-a-number"},
        {"page_id": "m2", "title": "", "page_number": None},
        {"page_id": "m3", "title": "", "page_number": 5},
    ])
    bindings = [index] + members
    report = verify_index_page(_base_report(bindings), bindings,
                               index_requested=True)
    assert report.passed is False, "非法页码 → QA 违规而非 executor 500"
    assert any(v["code"] == "atlas_index_members_mismatch"
               for v in report.violations)


def test_verification_hillshade_disclosure_projection():
    """P2-2：观察回执 diagnostics → 帧行 hillshade_disclosure 投影
    （闭合词表过滤 + 词表外码丢弃）。"""
    from app.services.gis_harness.frame_products.verification import (
        verify_frame_product,
    )

    doc = {"frame_product": {"enabled": True, "frames": [
        {"frame_id": "f1"}, {"frame_id": "f2"}]}}
    observed = {
        "f1": {"revision": 1, "mode": "export_verified",
               "diagnostics": ["hillshade_embedded_frozen_window",
                               "some_unregistered_code"]},
        "f2": {"revision": 1, "mode": "export_verified",
               "diagnostics": ["hillshade_dem_missing"]},
    }
    out = verify_frame_product(doc, observed, mapspec_revision=1)
    rows = {r["frame_id"]: r for r in out["frames"]}
    assert rows["f1"]["hillshade_disclosure"] == "hillshade_embedded_frozen_window"
    assert rows["f2"]["hillshade_disclosure"] == "hillshade_dem_missing"
    # 词表外码不投影
    assert "some_unregistered_code" not in str(rows["f1"])
    out2 = verify_frame_product(doc, {
        "f1": {"revision": 1, "mode": "export_verified"}}, mapspec_revision=1)
    assert "hillshade_disclosure" not in out2["frames"][0]
