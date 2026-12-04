"""P2 —— 网格分幅批次级（atlas batch）端到端测试。

验收映射（GOAL-20261204-P2 Oracle，批次级 ≥4 + 血缘 ≥1）：

- **3×2 网格 → 6 成员页 + 1 索引页，6 门 QA 全通过**（executor 全链真实
  执行：规划/编译/组装/QA/落盘；合成数据 simulated）；
- **邻接标注逐页一致**：每成员页 SVG 整饰块（图幅 id · 比例尺 · 四向
  邻接）与 ``grid_sheeting`` 输出逐页相等（QA 门 6 + SVG 文本双面锁）；
- **图幅数超预算拒绝**：``grid_too_many_sheets`` typed（提交 dry-run 与
  规划同词表）；
- **grid_sheeting=None 旧计划零变化**：plan.grid=None、binding.grid_sheet
  全 None、QA ``sheet_grid_complete``=None、manifest 无 grid 块；
- **血缘**：索引页进 result_summary.pages（generated_files producers 的
  acceptance.pages 数据源；FileProvenance(kind="atlas") 台账）+ manifest
  grid 披露块。
"""
from __future__ import annotations

import json

import pytest

weasyprint = pytest.importorskip("weasyprint")

from app.lib.cartography.atlas_job_spec import AtlasJobSpec, ClassificationScope
from app.lib.cartography.mapspec_schema import MapSpecSchemaError
from app.lib.cartography.publication_ir import AtlasPolicy
from app.services.atlas_batch.executor import execute_atlas_job
from app.services.atlas_batch.page_compiler import compile_atlas_page
from app.services.atlas_batch.planner import plan_atlas_binding
from app.services.atlas_batch.qa import (
    AtlasQaReport,
    verify_atlas_pages,
    verify_index_page,
    verify_sheet_grid,
)
from app.services.atlas_batch.submit import dry_run_plan
from app.services.jobs.lifecycle import JobKind
from app.services.jobs.store import DurableJobStore

from .fixtures import district_document, spec_params

pytestmark = pytest.mark.cartography

#: 基准网格请求（成都 0.4°×0.1° @ 1:50,000 A4 横 → 2 行 × 3 列）。
GRID_REQUEST = {
    "bbox_wgs84": [103.9, 30.45, 104.3, 30.55],
    "target_scale": 50000,
    "page_width_mm": 297,
    "page_height_mm": 210,
    "margin_mm": 10,
}


def _spec(atlas_overrides=None) -> AtlasJobSpec:
    atlas = {
        "driver": "category",
        "layer_id": "districts",
        "category_property": "district",
        "include_cover": True,
        "include_index": True,
        "atlas_title": "网格分幅图册",
    }
    atlas.update(atlas_overrides or {})
    return AtlasJobSpec(
        spec_version="atlas_job.v1", session_id="sess-atlas-test",
        atlas=AtlasPolicy(**atlas),
        classification_scope=ClassificationScope.shared,
        target_dpi=300, title="网格图册", simulated_data=True,
    )


def _make_job(sess, params) -> int:
    with sess() as db:
        job = DurableJobStore.create_sync(
            db,
            dispatch_spec={"task": "app.services.atlas_batch.tasks.run_atlas_export",
                           "args": [], "kwargs": {}},
            task_type="atlas_export",
            kind=JobKind.atlas_export,
            display_name="网格图册",
            parameters=params,
            session_id=params.get("session_id", "sess-atlas-test"),
            owner_id="atlas-test-user",
        )
        db.commit()
        return int(job.id)


def _grid_params() -> dict:
    return spec_params(atlas={**spec_params()["atlas"],
                              "include_index": True,
                              "atlas_title": "网格分幅图册",
                              "grid_sheeting": GRID_REQUEST})


# ── ① 3×2 网格 → 6 成员页 + 1 索引页，6 门 QA 全通过 ─────────────────


def test_grid_3x2_six_members_plus_index_pass_all_gates(
    atlas_exports, atlas_job_db, atlas_spec_store,
):
    document = district_document(districts=5)
    atlas_spec_store["set_document"](document)
    job_id = _make_job(atlas_job_db, _grid_params())
    result = execute_atlas_job(job_id)

    # 封面 + 索引 + 6 图幅 = 8 页（PDF 实际页数一致 —— 门 2 复核）
    assert result["page_count_expected"] == 8
    assert result["page_count_pdf"] == 8
    qa = result["qa"]
    assert qa["passed"] is True
    # 门 1/2 由 executor 全链承载；门 3（shared 一致）/门 4（范围在场）：
    assert qa["classification_consistent"] is True
    # 门 5：索引页在场且页码集合一致
    assert qa["index_page_present"] is True
    # 门 6：网格分幅完备（图幅数 = rows×cols / 并集覆盖 / 邻接逐页一致）
    assert qa["sheet_grid_complete"] is True
    # 页面集合：A-01..A-03, B-01..B-03 + index
    page_ids = [p["page_id"] for p in result["pages"]]
    for sid in ("A-01", "A-02", "A-03", "B-01", "B-02", "B-03"):
        assert sid in page_ids, f"图幅成员页 {sid} 必须在场"
    assert any(pid.startswith("index") for pid in page_ids)
    assert "图幅 A-01" in json.dumps(result["pages"], ensure_ascii=False), \
        "标题含图幅 id"

    # manifest：grid 披露块 + qa.sheet_grid_complete
    manifest_path = atlas_exports / result["artifacts"]["manifest"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    grid_block = manifest["atlas"]["grid_sheeting"]
    assert grid_block["rows"] == 2 and grid_block["cols"] == 3
    assert grid_block["sheet_count"] == 6
    assert manifest["qa"]["sheet_grid_complete"] is True


# ── ② 邻接标注逐页一致（binding 事实源 + SVG 文本双面锁）──────────────


def test_grid_annotations_match_sheeting_plan_page_by_page(atlas_spec_store):
    document = district_document(districts=5)
    atlas_spec_store["set_document"](document)
    spec = _spec({"grid_sheeting": GRID_REQUEST})
    plan = plan_atlas_binding(spec, document)
    assert plan.grid is not None and plan.grid.rows == 2 and plan.grid.cols == 3


    for page, binding in zip(plan.ir.pages, plan.bindings):
        if binding.grid_sheet is None:
            continue
        outcome = compile_atlas_page(
            document, page, plan.ir,
            frames_lookup=[], target_dpi=300, max_labels=400,
            svg_budget_remaining=96 * 1024 * 1024, atlas_title="网格分幅图册",
            grid_sheet=binding.grid_sheet,
        )
        gs = binding.grid_sheet
        neighbors = gs["neighbors"]
        assert f"图幅 {gs['sheet_id']} · 1:{gs['scale']}" in outcome.svg, \
            f"页 {page.page_id} 图幅整饰（id + 比例尺）在场"
        for dkey, rid in neighbors.items():
            token = f"{dkey.upper()}:{rid or '—'}"
            assert token in outcome.svg, \
                f"页 {page.page_id} 邻接标注 {token} 必须在场"
        # 一致性核心：binding 注入源 == grid_sheeting 输出（同一事实源）
        sheet = plan.grid.sheet_by_id(gs["sheet_id"])
        assert sheet is not None
        assert gs["neighbors"] == dict(sheet.neighbors)
        assert [round(v, 9) for v in gs["bounds_wgs84"]] == \
            [round(v, 9) for v in sheet.bounds_wgs84]

    # QA 门 6 复算（真实 planner 输出喂真实门）
    report = verify_atlas_pages(
        plan.bindings, [b.page_id for b in plan.bindings],
        classification_scope=spec.classification_scope,
        classification_scope_disclosed=True)
    report = verify_index_page(report, plan.bindings, index_requested=True)
    report = verify_sheet_grid(report, plan.bindings, grid_plan=plan.grid)
    assert report.passed is True and report.sheet_grid_complete is True

    # 篡改邻接 → 门 6 违规（grid_annotation_mismatch；门 6 只消费
    # page_id/cover/index_members/grid_sheet，直接喂最小伪造集）
    tampered = [b for b in plan.bindings if b.grid_sheet is not None][0]
    bad = json.loads(json.dumps(tampered.grid_sheet))
    bad["neighbors"]["e"] = "Z-99"

    class _P:
        pass

    forged_bindings = []
    for b in plan.bindings:
        clone = _P()
        clone.page_id = b.page_id
        clone.cover = b.cover
        clone.index_members = b.index_members
        clone.grid_sheet = bad if b.page_id == tampered.page_id else b.grid_sheet
        forged_bindings.append(clone)
    r2 = verify_sheet_grid(AtlasQaReport(), forged_bindings, grid_plan=plan.grid)
    assert r2.sheet_grid_complete is False
    assert any(v["code"] == "grid_annotation_mismatch" for v in r2.violations)


# ── ③ 图幅数超预算 → grid_too_many_sheets typed 拒绝（提交期同词表）──


def test_grid_too_many_sheets_rejected_with_code(atlas_spec_store):
    document = district_document(districts=2)
    atlas_spec_store["set_document"](document)
    # 1:1000 → 9408 幅 >> 20：规划期 typed 拒绝
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_atlas_binding(
            _spec({"grid_sheeting": {**GRID_REQUEST, "target_scale": 1000}}),
            document)
    assert ex.value.code == "grid_too_many_sheets"
    assert "建议比例尺" in str(ex.value)
    # page_budget 硬帽：6 幅 > 预算 5 → 同码拒绝（截断破坏并集覆盖）
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_atlas_binding(
            _spec({"grid_sheeting": GRID_REQUEST, "page_budget": 5}), document)
    assert ex.value.code == "grid_too_many_sheets"
    # 提交 dry-run 同词表（提交期拒绝，job 不立项）
    spec = _spec({"grid_sheeting": {**GRID_REQUEST, "target_scale": 1000}})
    with pytest.raises(MapSpecSchemaError) as ex:
        dry_run_plan(spec, document)
    assert ex.value.code == "grid_too_many_sheets"


# ── ④ grid_sheeting=None → 旧计划零变化（回归锁定）──────────────────


def test_no_grid_request_zero_change(atlas_spec_store):
    document = district_document(districts=5)
    atlas_spec_store["set_document"](document)
    spec = _spec()
    plan = plan_atlas_binding(spec, document)
    assert plan.grid is None, "未请求网格 → plan.grid=None"
    assert all(b.grid_sheet is None for b in plan.bindings), \
        "未请求网格 → 全部 binding 无图幅身份"
    # 既有 category 分页语义原样（封面 + 索引 + 5 区 = 7 页；无网格页）
    assert len(plan.bindings) == 7
    assert [b.page_id for b in plan.bindings][:2] == ["cover", "index"]
    qa = verify_atlas_pages(
        plan.bindings, [b.page_id for b in plan.bindings],
        classification_scope=spec.classification_scope,
        classification_scope_disclosed=True)
    assert qa.sheet_grid_complete is None, "门 6 未请求网格 = None（不适用）"
    # AtlasPolicy 缺省键零变化：model_dump 恒 None 键 + extra=forbid 拒绝未知键
    policy = AtlasPolicy(driver="category")
    assert policy.grid_sheeting is None
    dumped = policy.model_dump()
    assert "grid_sheeting" in dumped and dumped["grid_sheeting"] is None
    from app.services.atlas_batch.manifest import build_atlas_manifest

    manifest = build_atlas_manifest(
        spec=spec, plan=plan, page_records=[], qa_report=qa,
        job_meta={"generated_at": "x", "job_id": 1, "attempt": 1},
        artifacts={"pdf": None, "manifest": None})
    assert manifest["atlas"]["grid_sheeting"] is None, \
        "未请求网格 → manifest 无 grid 块"


# ── ⑤ 血缘：索引页进 generated_files atlas 适配器数据源 ─────────────


def test_grid_index_lineage_into_generated_files_adapter(
    atlas_exports, atlas_job_db, atlas_spec_store,
):
    document = district_document(districts=5)
    atlas_spec_store["set_document"](document)
    job_id = _make_job(atlas_job_db, _grid_params())
    result = execute_atlas_job(job_id)

    # result_summary.pages（finish_job 原样持久化）= generated_files
    # producers 的 acceptance.pages 数据源（对 completed atlas job 只读
    # 投影，零网格特判）；血缘：FileProvenance(kind="atlas", job_id)。
    summary = result
    assert isinstance(summary.get("pages"), list)
    page_rows = {str(p.get("page_id")): p for p in summary["pages"]
                 if isinstance(p, dict)}
    index_rows = [pid for pid, p in page_rows.items() if pid.startswith("index")]
    assert index_rows, "网格索引页必须在 result_summary.pages 投影中"
    assert page_rows[index_rows[0]].get("status") == "rendered"
    acceptance_pages = [
        {k: p.get(k) for k in ("page_id", "title", "page_number",
                               "status", "error", "feature_count")}
        for p in summary["pages"] if isinstance(p, dict)
    ]
    assert any(str(p.get("page_id")) == index_rows[0] for p in acceptance_pages)
    # 产物台账：PDF + manifest（既有 ref:export 下载通道）
    assert set(result["artifacts"]) == {"pdf", "manifest"}
    assert (atlas_exports / result["artifacts"]["pdf"]).is_file()
    assert (atlas_exports / result["artifacts"]["manifest"]).is_file()


# ── ⑥ 索引页网格示意（rows×cols 格 + 图幅 id + 页码）────────────────


def test_grid_index_page_renders_sheet_grid(atlas_spec_store):
    document = district_document(districts=5)
    atlas_spec_store["set_document"](document)
    spec = _spec({"grid_sheeting": GRID_REQUEST})
    plan = plan_atlas_binding(spec, document)
    index_pages = [p for p in plan.ir.pages if p.index_members is not None]
    assert len(index_pages) == 1
    index_page = index_pages[0]
    grid_index = {
        "rows": plan.grid.rows,
        "cols": plan.grid.cols,
        "sheets": [
            {
                "sheet_id": b.grid_sheet["sheet_id"],
                "row": b.grid_sheet["row"],
                "col": b.grid_sheet["col"],
                "page_number": b.page_number,
                "bounds": b.bounds,
            }
            for b in plan.bindings if b.grid_sheet is not None
        ],
    }
    outcome = compile_atlas_page(
        document, index_page, plan.ir,
        frames_lookup=[], target_dpi=300, max_labels=400,
        svg_budget_remaining=96 * 1024 * 1024, atlas_title="网格分幅图册",
        grid_index=grid_index,
    )
    assert outcome.svg.startswith("<svg"), "网格索引页 = 自绘 SVG 页面体"
    for b in plan.bindings:
        if b.grid_sheet is None:
            continue
        label = f"{b.grid_sheet['sheet_id']} · p{b.page_number}"
        assert label in outcome.svg, f"索引页含网格标注 {label}"
    assert f"{plan.grid.rows}×{plan.grid.cols} sheets" in outcome.svg
    # 非网格索引页路径不受影响（无 grid_index → legacy 成员列表渲染）
    spec_plain = _spec()
    plan_plain = plan_atlas_binding(spec_plain, document)
    idx_plain = [p for p in plan_plain.ir.pages if p.index_members is not None]
    assert idx_plain, "5 成员 ≥3 → 非网格索引页照常生成"
