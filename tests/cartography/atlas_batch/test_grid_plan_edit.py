"""``edit_grid_plan`` 计划编辑纯函数测试（ADR-0330 / GOAL-20261206-P3 WP2）。

覆盖任务书 ≥6 用例：合并相邻（不变量：范围并集不变 + QA 门 6 通过）、
拒绝非相邻、拆分（中心二分 + 帽）、重命名冲突、禁用（覆盖包络过滤 +
QA 披露）、确定性。惯例沿 ``test_grid_sheeting.py``（``pytestmark``、
``pytest.raises(MapSpecSchemaError)`` + ``ex.code``、字节级确定性）。
"""
from __future__ import annotations

import json

import pytest

from app.lib.cartography.mapspec_schema import MapSpecSchemaError
from app.services.atlas_batch.grid_sheeting import (
    GridPlanEditOp,
    GridSheetingRequest,
    edit_grid_plan,
    enabled_sheet_count,
    plan_grid_sheets,
    union_covers_request,
)
from app.services.atlas_batch.qa import verify_sheet_grid

pytestmark = pytest.mark.cartography


def _request(**overrides) -> GridSheetingRequest:
    """成都基准 bbox @ 1:50,000 A4 横 → 确定性 2×3（与既有测试同参）。"""
    params = {
        "bbox_wgs84": (103.9, 30.45, 104.3, 30.55),
        "target_scale": 50000,
        "page_width_mm": 297.0,
        "page_height_mm": 210.0,
        "margin_mm": 10.0,
        "overlap_ratio": 0.05,
    }
    params.update(overrides)
    return GridSheetingRequest(**params)


@pytest.fixture()
def plan() -> "object":
    return plan_grid_sheets(_request())


class _B:
    """鸭子类型 binding（与 test_grid_atlas_batch._P 同款惯例）。"""

    def __init__(self, page_id, grid_sheet=None, cover=False):
        self.page_id = page_id
        self.grid_sheet = grid_sheet
        self.cover = cover
        self.index_members = None


def _bindings_for(pl):
    return [
        _B(s.sheet_id, grid_sheet={
            "sheet_id": s.sheet_id, "row": s.row, "col": s.col,
            "neighbors": dict(s.neighbors)})
        for s in pl.sheets if not s.disabled
    ]


def _gate6(pl):
    """QA 第 6 门复算（与 executor 同一入口）；返回 (report, passed)。"""
    from app.services.atlas_batch.qa import AtlasQaReport

    report = AtlasQaReport()
    report = verify_sheet_grid(report, _bindings_for(pl), grid_plan=pl)
    return report


# ── 合并 ──────────────────────────────────────────────────────────────

def test_merge_adjacent_same_row_keeps_union_and_gate6(plan):
    """同行相邻合并：范围并集不变、包络覆盖仍通过、QA 门 6 绿。"""
    before_cov = union_covers_request(plan)
    assert before_cov is True
    merged = edit_grid_plan(
        plan, GridPlanEditOp(kind="merge_cells", ids=["A-01", "A-02"]))
    assert enabled_sheet_count(merged) == 5
    assert "grid_plan_edited" in merged.disclosures
    # 范围并集不变：合并格投影 bounds = 两员包络
    m = merged.sheet_by_id("A-01")
    a = plan.sheet_by_id("A-01")
    b = plan.sheet_by_id("A-02")
    assert m is not None and a is not None and b is not None
    assert m.projected_bounds[0] == a.projected_bounds[0]
    assert m.projected_bounds[2] == b.projected_bounds[2]
    assert m.projected_bounds[1] == a.projected_bounds[1]
    assert m.projected_bounds[3] == a.projected_bounds[3]
    # A-02 消失；被剔除成员 id 不再可查
    assert merged.sheet_by_id("A-02") is None
    # 覆盖与门 6（成员页 = 启用格数 5、邻接一致）
    assert union_covers_request(merged) is True
    report = _gate6(merged)
    assert report.sheet_grid_complete is True, report.violations
    assert report.disabled_sheet_count is None


def test_merge_non_adjacent_typed_rejected(plan):
    """非相邻（有缝/角接触）合并 → ``grid_edit_non_adjacent``。"""
    with pytest.raises(MapSpecSchemaError) as ex:
        edit_grid_plan(
            plan, GridPlanEditOp(kind="merge_cells", ids=["A-01", "A-03"]))
    assert ex.value.code == "grid_edit_non_adjacent"
    # 同行隔一格 = 有缝；L 形（A-01+B-01+A-02）= 非矩形铺贴，同码
    with pytest.raises(MapSpecSchemaError) as ex:
        edit_grid_plan(plan, GridPlanEditOp(
            kind="merge_cells", ids=["A-01", "B-01", "A-02"]))
    assert ex.value.code == "grid_edit_non_adjacent"
    with pytest.raises(MapSpecSchemaError) as ex:
        edit_grid_plan(
            plan, GridPlanEditOp(kind="merge_cells", ids=["A-01"]))
    assert ex.value.code == "grid_edit_invalid"


def test_merge_vertical_neighbors_geometric(plan):
    """竖向合并后几何邻接重算：A-02 的南邻是 B-02（不是合并格）。"""
    merged = edit_grid_plan(
        plan, GridPlanEditOp(kind="merge_cells", ids=["A-01", "B-01"]))
    a02 = merged.sheet_by_id("A-02")
    assert a02 is not None
    # 行列空间邻接会说谎（重排后 A-02 的索引南邻不是真实几何南邻）——
    # 几何邻接是唯一事实源：A-02 下方是 B-02。
    assert a02.neighbors["s"] == "B-02"
    assert a02.neighbors["w"] == "A-01"  # 合并格在 A-02 西侧（共享完整竖边）
    merged_b02 = merged.sheet_by_id("B-02")
    assert merged_b02 is not None
    assert merged_b02.neighbors["n"] == "A-02"


# ── 拆分 ──────────────────────────────────────────────────────────────

def test_split_cell_bisects_and_gate6(plan):
    """拆分（中心二分）：子格精确铺贴父格、格数 +1、门 6 绿。"""
    parent = plan.sheet_by_id("B-02")
    assert parent is not None
    split = edit_grid_plan(
        plan, GridPlanEditOp(kind="split_cell", id="B-02", direction="x"))
    assert enabled_sheet_count(split) == 7
    xmin, ymin, xmax, ymax = parent.projected_bounds
    mid = (xmin + xmax) / 2.0
    # 找到两个子格（西半保留父 id，东半新 id）
    west = split.sheet_by_id("B-02")
    assert west is not None
    assert west.projected_bounds == (xmin, ymin, round(mid, 3), ymax)
    east_ids = [s.sheet_id for s in split.sheets
                if s.sheet_id.startswith("B-02-")]
    assert len(east_ids) == 1
    east = split.sheet_by_id(east_ids[0])
    assert east is not None
    assert east.projected_bounds == (round(mid, 3), ymin, xmax, ymax)
    assert east.neighbors["w"] == "B-02" and west.neighbors["e"] == east_ids[0]
    assert union_covers_request(split) is True
    report = _gate6(split)
    assert report.sheet_grid_complete is True, report.violations


def test_split_cap_typed_rejected():
    """拆分超 MAX_ATLAS_PAGES 帽 → ``grid_too_many_sheets``（typed 预检，
    绝不让 pydantic 裸 ValidationError 逃逸）。"""
    req = _request(target_scale=28500)  # 3×6 = 18 幅
    full = plan_grid_sheets(req)
    assert len(full.sheets) == 18
    # 18 → 20（贴帽，允许）→ 21（超帽，typed 拒绝）
    p = edit_grid_plan(
        full, GridPlanEditOp(kind="split_cell", id="A-01", direction="x"))
    assert len(p.sheets) == 19
    p = edit_grid_plan(
        p, GridPlanEditOp(kind="split_cell", id="A-02", direction="x"))
    assert len(p.sheets) == 20
    with pytest.raises(MapSpecSchemaError) as ex:
        edit_grid_plan(
            p, GridPlanEditOp(kind="split_cell", id="A-03", direction="x"))
    assert ex.value.code == "grid_too_many_sheets"


# ── 重命名 ────────────────────────────────────────────────────────────

def test_rename_sheet_updates_references(plan):
    """重命名：邻接引用同步（B-01 → WEST 后，B-02 的西邻 = WEST）。"""
    renamed = edit_grid_plan(
        plan, GridPlanEditOp(kind="rename_sheet", id="B-01", new_id="WEST"))
    assert renamed.sheet_by_id("WEST") is not None
    assert renamed.sheet_by_id("B-01") is None
    b02 = renamed.sheet_by_id("B-02")
    assert b02 is not None
    assert b02.neighbors["w"] == "WEST"
    report = _gate6(renamed)
    assert report.sheet_grid_complete is True, report.violations


def test_rename_conflict_typed_rejected(plan):
    """重命名到已存在 id → ``grid_edit_invalid``（重名拒绝）。"""
    with pytest.raises(MapSpecSchemaError) as ex:
        edit_grid_plan(
            plan, GridPlanEditOp(kind="rename_sheet", id="B-01", new_id="A-01"))
    assert ex.value.code == "grid_edit_invalid"
    with pytest.raises(MapSpecSchemaError) as ex:
        edit_grid_plan(
            plan, GridPlanEditOp(kind="rename_sheet", id="nope", new_id="X-9"))
    assert ex.value.code == "grid_edit_invalid"


# ── 禁用 ──────────────────────────────────────────────────────────────

def test_disable_interior_cell_keeps_coverage_and_discloses(plan):
    """内部格禁用：包络不变（覆盖仍通过）、门 6 按启用格数、披露计数。"""
    disabled = edit_grid_plan(
        plan, GridPlanEditOp(kind="disable_cell", id="B-02"))
    sheet = disabled.sheet_by_id("B-02")
    assert sheet is not None and sheet.disabled is True
    assert enabled_sheet_count(disabled) == 5
    # 几何保留在计划内（索引页灰显的事实源）
    assert sheet.projected_bounds == plan.sheet_by_id("B-02").projected_bounds
    assert union_covers_request(disabled) is True
    report = _gate6(disabled)
    assert report.sheet_grid_complete is True, report.violations
    assert report.disabled_sheet_count == 1


def test_disable_edge_band_fails_coverage(plan):
    """整条边列禁用 → 包络收缩 → 覆盖判据 fail-closed（不假绿）。"""
    disabled = edit_grid_plan(
        plan, GridPlanEditOp(kind="disable_cell", id="A-01"))
    disabled = edit_grid_plan(
        disabled, GridPlanEditOp(kind="disable_cell", id="B-01"))
    assert union_covers_request(disabled) is False


def test_disable_overlap_typed_rejected(plan):
    """对禁用格再编辑 → ``grid_edit_disabled_overlap``。"""
    disabled = edit_grid_plan(
        plan, GridPlanEditOp(kind="disable_cell", id="B-02"))
    for op in (
        GridPlanEditOp(kind="disable_cell", id="B-02"),
        GridPlanEditOp(kind="split_cell", id="B-02", direction="x"),
        GridPlanEditOp(kind="rename_sheet", id="B-02", new_id="NEW-1"),
        GridPlanEditOp(kind="merge_cells", ids=["B-02", "B-03"]),
    ):
        with pytest.raises(MapSpecSchemaError) as ex:
            edit_grid_plan(disabled, op)
        assert ex.value.code == "grid_edit_disabled_overlap", op


# ── 确定性与不变量 ────────────────────────────────────────────────────

def test_edit_deterministic_byte_identical(plan):
    """同一 (plan, op) 两次编辑 → JSON 序列化逐字节相同；无 -0.0。"""
    op = GridPlanEditOp(kind="merge_cells", ids=["A-01", "A-02"])
    a = edit_grid_plan(plan, op)
    b = edit_grid_plan(plan, op)
    dump_a = json.dumps(a.model_dump(mode="json"), sort_keys=True)
    dump_b = json.dumps(b.model_dump(mode="json"), sort_keys=True)
    assert dump_a == dump_b
    assert "-0.0" not in dump_a


def test_row_col_unique_after_all_edits(plan):
    """编辑后 (row,col) 恒唯一（门 6 查表与索引页格位前提）。"""
    p = edit_grid_plan(
        plan, GridPlanEditOp(kind="merge_cells", ids=["A-01", "A-02"]))
    p = edit_grid_plan(p, GridPlanEditOp(kind="split_cell", id="B-03", direction="y"))
    p = edit_grid_plan(p, GridPlanEditOp(kind="rename_sheet", id="A-03", new_id="NE"))
    p = edit_grid_plan(p, GridPlanEditOp(kind="disable_cell", id="B-01"))
    keys = [(s.row, s.col) for s in p.sheets]
    assert len(keys) == len(set(keys))
    report = _gate6(p)
    assert report.sheet_grid_complete is True, report.violations
    assert report.disabled_sheet_count == 1
