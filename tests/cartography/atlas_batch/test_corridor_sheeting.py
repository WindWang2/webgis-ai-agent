"""``plan_corridor_sheets`` 走廊分幅纯函数测试（ADR-0330 / WP3）。

覆盖任务书 ≥8 用例：20 km / 2 km 宽合成中心线 → ≥5 幅且邻接闭合、重叠
率生效、三拒绝码（too_short / too_many / invalid_line）、确定性、互斥
400（REST 面）、走廊计划走 QA 第 6 门、页编译标注含方位角。
"""
from __future__ import annotations

import json

import pytest

from app.lib.cartography.mapspec_schema import MapSpecSchemaError
from app.services.atlas_batch.corridor_sheeting import (
    CorridorSheetingRequest,
    corridor_binding_view,
    plan_corridor_sheets,
)
from app.services.atlas_batch.grid_sheeting import (
    enabled_sheet_count,
    union_covers_request,
)
from app.services.atlas_batch.qa import AtlasQaReport, verify_sheet_grid

pytestmark = pytest.mark.cartography


def _request(**overrides) -> CorridorSheetingRequest:
    """合成中心线：成都纬线上 0.2°（≈19.2 km 测地）× 2 km 宽。

    1:15,000 / A4 横（可用 277×190 mm）→ 沿线幅长 4155 m、步距 3947 m
    → **5 幅**；横向幅面 2850 m ≥ 2000 m 走廊宽。
    """
    params = {
        "centerline": [(103.95, 30.50), (104.05, 30.50), (104.15, 30.50)],
        "width_m": 2000.0,
        "target_scale": 15000,
        "page_width_mm": 297.0,
        "page_height_mm": 210.0,
        "margin_mm": 10.0,
        "overlap_ratio": 0.05,
    }
    params.update(overrides)
    return CorridorSheetingRequest(**params)


class _B:
    """鸭子类型 binding（与既有门 6 测试同款）。"""

    def __init__(self, page_id, grid_sheet=None):
        self.page_id = page_id
        self.grid_sheet = grid_sheet
        self.cover = False
        self.index_members = None


def test_corridor_20km_2km_produces_five_adjacent_sheets():
    """20 km / 2 km 宽合成中心线 → ≥5 幅；前后幅邻接闭合（e/w 互指）。"""
    plan = plan_corridor_sheets(_request())
    assert plan.sheet_count >= 5
    assert plan.rows == 1
    assert [s.sheet_id for s in plan.sheets] == [
        f"S-{i + 1:03d}" for i in range(plan.sheet_count)]
    # 邻接闭合：n/s 恒 None（单排带状），e/w 前后互指、端幅外侧 None
    for i, s in enumerate(plan.sheets):
        assert s.neighbors["n"] is None and s.neighbors["s"] is None
        assert s.neighbors["w"] == (plan.sheets[i - 1].sheet_id if i > 0 else None)
        east = plan.sheets[i + 1].sheet_id if i + 1 < len(plan.sheets) else None
        assert s.neighbors["e"] == east
    # 邻接对称性：前幅的东邻 == 本幅；本幅的西邻 == 前幅
    for prev, cur in zip(plan.sheets, plan.sheets[1:]):
        assert prev.neighbors["e"] == cur.sheet_id
        assert cur.neighbors["w"] == prev.sheet_id
    # 方位角：东西向线 → 每幅轴线方位角 ≈ 90°（round 0.1°）
    assert all(s.bearing_deg is not None for s in plan.sheets)
    assert all(89.0 <= s.bearing_deg <= 91.0 for s in plan.sheets)
    assert plan.coverage_ok is True
    assert plan.total_length_m > 19000


def test_corridor_overlap_ratio_widens_coverage():
    """重叠率生效：overlap 0.2 比 0 幅间步距更密（沿线覆盖更长 / 幅数更多）。"""
    p0 = plan_corridor_sheets(_request(overlap_ratio=0.0))
    p2 = plan_corridor_sheets(_request(overlap_ratio=0.2))
    assert p2.sheet_count >= p0.sheet_count
    # 相邻幅沿线重叠：本幅起点里程 < 前幅终点里程（几何上表现为投影
    # 包络 x 向正重叠 —— 东西向线）
    for prev, cur in zip(p2.sheets, p2.sheets[1:]):
        assert cur.projected_bounds[0] < prev.projected_bounds[2] - 1.0


def test_corridor_too_short_typed_rejected():
    """测地长 < 走廊宽 → ``corridor_too_short``（退化非走廊）。"""
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_corridor_sheets(_request(width_m=30000.0))  # 19.2 km < 30 km
    assert ex.value.code == "corridor_too_short"


def test_corridor_too_many_sheets_typed_rejected_with_suggestion():
    """超预算（1:2,000 / 窄走廊 → 远超 20 幅）→ ``corridor_too_many_sheets``
    附建议比例尺。"""
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_corridor_sheets(_request(target_scale=2000, width_m=300.0))
    assert ex.value.code == "corridor_too_many_sheets"
    assert "建议比例尺" in str(ex.value)
    # 预算帽透传：pageBudget=2 的提交面帽（planner 同参复判在 planner 测试）
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_corridor_sheets(_request(), max_sheets=2)
    assert ex.value.code == "corridor_too_many_sheets"


def test_corridor_invalid_line_typed_rejected():
    """非法线：点数 <2 / 坐标越域 / 零长 / 自交 → ``corridor_invalid_line``。"""
    for bad in (
        [(200.0, 30.5), (201.0, 30.6)],
        [(103.95, 30.50), (103.95, 30.50)],  # 零长
        [(103.95, 30.50), (103.95, 30.50), (104.15, 30.50)],  # 相邻重复点（零长段）
        [(103.95, 30.50), (104.35, 30.70), (103.95, 30.70),
         (104.35, 30.50)],  # X 交叉（seg1 × seg3）
        [(170.0, 30.0), (-170.0, 30.2)],  # 跨 180° 经线（段跳变 340°）
    ):
        with pytest.raises(MapSpecSchemaError) as ex:
            plan_corridor_sheets(_request(centerline=bad))
        assert ex.value.code == "corridor_invalid_line", bad


def test_corridor_width_exceeds_page_typed_rejected():
    """横向幅面 < 走廊宽 → ``corridor_width_exceeds_page``（typed，非 500）。"""
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_corridor_sheets(_request(width_m=5000.0))  # 横向幅面 2850 m < 5000 m
    assert ex.value.code == "corridor_width_exceeds_page"


def test_corridor_deterministic_byte_identical():
    """同一请求两次规划 → JSON 序列化逐字节相同；无 -0.0。"""
    a = plan_corridor_sheets(_request())
    b = plan_corridor_sheets(_request())
    dump_a = json.dumps(a.model_dump(mode="json"), sort_keys=True)
    dump_b = json.dumps(b.model_dump(mode="json"), sort_keys=True)
    assert dump_a == dump_b
    assert "-0.0" not in dump_a


def test_corridor_plan_passes_qa_gate6():
    """走廊计划走同一条 QA 第 6 门（鸭子类型：enabled 数/覆盖/邻接一致）。"""
    plan = plan_corridor_sheets(_request())
    assert enabled_sheet_count(plan) == plan.sheet_count
    assert union_covers_request(plan) is True
    bindings = [
        _B(s.sheet_id, grid_sheet=corridor_binding_view(s))
        for s in plan.sheets
    ]
    report = verify_sheet_grid(AtlasQaReport(), bindings, grid_plan=plan)
    assert report.sheet_grid_complete is True, report.violations
    assert report.disabled_sheet_count is None


def test_corridor_qa_gate6_detects_annotation_tamper():
    """邻接标注篡改 → ``grid_annotation_mismatch``（门对走廊计划同样有效）。"""
    plan = plan_corridor_sheets(_request())
    bindings = [
        _B(s.sheet_id, grid_sheet=corridor_binding_view(s))
        for s in plan.sheets
    ]
    bindings[1].grid_sheet["neighbors"] = {
        **bindings[1].grid_sheet["neighbors"], "w": "S-099"}
    report = verify_sheet_grid(AtlasQaReport(), bindings, grid_plan=plan)
    assert report.sheet_grid_complete is False
    assert any(v["code"] == "grid_annotation_mismatch"
               for v in report.violations)
