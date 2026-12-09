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


def test_corridor_wide_band_multi_rows_layout():
    """宽走廊（5000 m > 单排横向 2850 m）→ 2 排带（ADR-0333）：
    id 词表 S-<排>-<seq>、排 1 = +v（北）侧、排间零重叠相贴、同 seq 同
    方位角、邻接 e/w 排内闭合 + n/s 同 seq 相邻排。"""
    plan = plan_corridor_sheets(_request(width_m=5000.0))
    assert plan.rows == 2
    assert plan.cols >= 5
    assert plan.sheet_count == plan.rows * plan.cols
    assert "corridor_multi_row" in plan.disclosures
    ids = [s.sheet_id for s in plan.sheets]
    assert ids[:plan.cols] == [f"S-1-{j + 1:03d}" for j in range(plan.cols)]
    assert ids[plan.cols:] == [f"S-2-{j + 1:03d}" for j in range(plan.cols)]
    by_id = {s.sheet_id: s for s in plan.sheets}
    # 排 1 = +v（北）侧：北缘高于排 2
    assert by_id["S-1-001"].projected_bounds[3] > by_id["S-2-001"].projected_bounds[3]
    # (row,col) 唯一（QA 门 6 查表域）
    assert len({(s.row, s.col) for s in plan.sheets}) == plan.sheet_count
    # 排间零重叠相贴：两排中心沿法向 v 的距离 = across（旋转矩形 bbox 的
    # y 域因轴向倾斜天然重叠 ~2hl×|uy|，相贴判据必须在 (u,v) 标架 ——
    # 东西向线 ux≈1 → 包络中心 y 差 ≈ across，1m 容差）。
    for j in range(plan.cols):
        r1 = by_id[f"S-1-{j + 1:03d}"].projected_bounds
        r2 = by_id[f"S-2-{j + 1:03d}"].projected_bounds
        cy1 = (r1[1] + r1[3]) / 2.0
        cy2 = (r2[1] + r2[3]) / 2.0
        assert abs((cy1 - cy2) - across_of(plan)) <= 1.0, \
            f"排 1/2 中心法向距 = across（相贴，seq {j + 1}）"
        assert abs((r1[2] - r1[0]) - (r2[2] - r2[0])) <= 2e-3, \
            "同 seq 两排包络同宽（共享里程锚点）"
    # 同 seq 同里程 → 同方位角
    assert by_id["S-1-001"].bearing_deg == by_id["S-2-001"].bearing_deg
    # 邻接：排内 e/w 闭合；排间 n/s 同 seq 互指；边界方向 None
    s11 = by_id["S-1-001"]
    assert s11.neighbors["w"] is None and s11.neighbors["n"] is None
    assert s11.neighbors["e"] == "S-1-002"
    assert s11.neighbors["s"] == "S-2-001"
    assert by_id["S-2-001"].neighbors["n"] == "S-1-001"
    assert by_id["S-2-001"].neighbors["s"] is None
    last = by_id[f"S-1-{plan.cols:03d}"]
    assert last.neighbors["e"] is None


def across_of(plan) -> float:
    """单幅横向幅面（投影米）= 可用页高 × 比例尺（基准 190mm×15000）。"""
    return (plan.request.page_height_mm - 2 * plan.request.margin_mm) \
        / 1000.0 * plan.request.target_scale


def test_corridor_single_row_output_unchanged():
    """窄走廊（既有域）零行为变化：rows=1、S-001 词表、n/s=None、无
    multi_row 披露、id/邻接词表与 ADR-0330 逐字段一致。"""
    plan = plan_corridor_sheets(_request())
    assert plan.rows == 1
    assert "corridor_multi_row" not in plan.disclosures
    assert [s.sheet_id for s in plan.sheets] == [
        f"S-{i + 1:03d}" for i in range(plan.sheet_count)]
    assert all(s.neighbors["n"] is None and s.neighbors["s"] is None
               for s in plan.sheets)
    assert all(s.row == 0 and s.col == i
               for i, s in enumerate(plan.sheets))


def test_corridor_band_budget_counts_rows_times_cols():
    """预算帽按 排×每排 复判：2 排 × 5 幅 = 10，帽 9 → typed 拒绝；帽 10 → 放行。"""
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_corridor_sheets(_request(width_m=5000.0), max_sheets=9)
    assert ex.value.code == "corridor_too_many_sheets"
    assert "2 排" in str(ex.value), "拒绝消息含排数（预算口径 = 排×每排）"
    ok = plan_corridor_sheets(_request(width_m=5000.0), max_sheets=10)
    assert ok.rows == 2 and ok.sheet_count == 10


def test_corridor_band_passes_qa_gate6_and_coverage():
    """多排带走同一条 QA 第 6 门：enabled 数/覆盖/邻接一致全过；构造期
    覆盖判据（含横向边缘采样）成立。"""
    plan = plan_corridor_sheets(_request(width_m=5000.0))
    assert enabled_sheet_count(plan) == plan.sheet_count
    assert plan.coverage_ok is True
    assert union_covers_request(plan) is True
    bindings = [
        _B(s.sheet_id, grid_sheet=corridor_binding_view(s))
        for s in plan.sheets
    ]
    report = verify_sheet_grid(AtlasQaReport(), bindings, grid_plan=plan)
    assert report.sheet_grid_complete is True, report.violations


def test_corridor_band_deterministic_bytes():
    """多排带确定性：同一请求两次规划 JSON 逐字节相同。"""
    a = plan_corridor_sheets(_request(width_m=5000.0))
    b = plan_corridor_sheets(_request(width_m=5000.0))
    assert json.dumps(a.model_dump(mode="json"), sort_keys=True) == \
        json.dumps(b.model_dump(mode="json"), sort_keys=True)


def test_corridor_band_annotation_label_in_page_compile():
    """页编译「排 r/n」标注：多排带注入 ``排 1/2``、单排/网格不注入
    （既有输出字节不变）。"""
    from app.services.atlas_batch.page_compiler import inject_grid_annotations

    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
           '<rect width="100" height="100"/></svg>')
    with_band = inject_grid_annotations(
        svg, sheet_id="S-1-001", scale=15000,
        neighbors={"n": None, "s": "S-2-001", "e": "S-1-002", "w": None},
        width_px=1188, height_px=840, bearing_deg=90.0, band_label="排 1/2")
    assert "排 1/2" in with_band
    without = inject_grid_annotations(
        svg, sheet_id="S-001", scale=15000,
        neighbors={"n": None, "s": None, "e": "S-002", "w": None},
        width_px=1188, height_px=840, bearing_deg=90.0)
    assert "排" not in without
    assert "方位角 90.0°" in without


def test_corridor_width_exceeds_page_rows_overflow_only():
    """``corridor_width_exceeds_page`` 词表收窄为排数溢出（排数 >
    MAX_ATLAS_PAGES 时才拒绝；宽度超幅面 → 多排带，不再是拒绝场景）。"""
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_corridor_sheets(_request(
            centerline=[(104.0, 30.0), (104.0, 30.4)],  # ≈44 km > 20 km 宽
            width_m=20_000.0, target_scale=100))  # across=19 m → 排 1053 > 20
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


# ── #2391 G-M2：QA 门 6 走廊覆盖复算与构造期 _corridor_coverage_ok 同口径 ──


def _shift_sheets_north(plan, sheets_to_shift, dy_m):
    """把指定图幅在投影面沿 +y 平移 dy_m（同步更新 WGS84 包络）。"""
    from app.services.atlas_batch.grid_sheeting import _transformers

    _fwd, inv = _transformers(plan.projection)
    moved = []
    for s in plan.sheets:
        if s.sheet_id not in sheets_to_shift:
            moved.append(s)
            continue
        pb = s.projected_bounds
        bw = s.bounds_wgs84
        lat0 = inv.transform(pb[0], pb[1])[1]
        lat1 = inv.transform(pb[0], pb[1] + dy_m)[1]
        dlat = lat1 - lat0
        moved.append(s.model_copy(update={
            "projected_bounds": (pb[0], pb[1] + dy_m, pb[2], pb[3] + dy_m),
            "bounds_wgs84": (bw[0], bw[1] + dlat, bw[2], bw[3] + dlat),
        }))
    return plan.model_copy(update={"sheets": moved})


def test_gm2_gate6_detects_collapsed_multi_row_lateral_coverage():
    """多排带：把第 2 排整体北移到与第 1 排重叠 → 南侧横向边缘漏盖。

    中心线包络仍被图幅并集盖住（旧门 6 只看中心线 bbox → 假绿）；
    构造期 ``_corridor_coverage_ok`` 的横向边缘采样判 False —— QA 门 6
    必须同口径判 ``sheet_grid_complete=False``。
    """
    from app.services.atlas_batch.corridor_sheeting import _corridor_coverage_ok
    from app.services.atlas_batch.grid_sheeting import _transformers

    plan = plan_corridor_sheets(_request(width_m=5000.0), max_sheets=20)
    assert plan.rows == 2
    across = across_of(plan)
    row2_ids = {s.sheet_id for s in plan.sheets if s.row == 1}
    collapsed = _shift_sheets_north(plan, row2_ids, across)

    fwd, inv = _transformers(plan.projection)
    assert _corridor_coverage_ok(
        plan.request, collapsed.sheets, fwd_t=fwd, inv_t=inv,
        n_rows=plan.rows, across_m=across) is False, "构造期口径：横向漏盖"
    assert union_covers_request(collapsed) is False, \
        "QA 门 6 复算须与构造期同口径（旧实现只看中心线包络 → True）"

    bindings = [
        _B(s.sheet_id, grid_sheet=corridor_binding_view(s))
        for s in collapsed.sheets
    ]
    report = verify_sheet_grid(AtlasQaReport(), bindings, grid_plan=collapsed)
    assert report.sheet_grid_complete is False
    assert any(v["code"] == "grid_coverage_insufficient"
               for v in report.violations)


def test_gm2_unedited_corridor_plans_still_pass_gate6():
    """未编辑的单排 / 多排走廊计划：新口径不误杀。"""
    for width in (2000.0, 5000.0):
        plan = plan_corridor_sheets(_request(width_m=width), max_sheets=20)
        assert plan.coverage_ok is True
        assert union_covers_request(plan) is True
