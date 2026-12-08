"""P2 —— 图集网格分幅纯函数（grid sheeting）单元测试。

验收映射（GOAL-20261204-P2 Oracle，纯函数 ≥6）：

1. 行列数（rows×cols 随请求范围/比例尺/页面尺寸正确缩放）；
2. 重叠率（相邻图幅投影步距 = 幅×(1−overlap)，重叠带在场）；
3. 邻接闭合（四向 neighbors 与行列索引互逆，边界方向为 None）；
4. 并集覆盖（投影 + WGS84 双面 ⊇ 请求范围）；
5. 拒绝码（跨 180° 经线 / 极区 / 经度跨度 ≥180° / 超预算附建议比例尺）；
6. 确定性（两次调用 JSON 序列化逐字节相同；无 -0.0）。

另覆盖：grid_single_sheet 退化披露、grid_zone_edge_distortion、
page_budget 硬帽（planner 消费面）。确定性口径：同机同 PROJ 构建
（pyproj 3.8 / PROJ 9.8 实测跨进程逐位一致；跨平台不承诺末位 ulp）。
"""
from __future__ import annotations

import json
import math

import pytest

from app.lib.cartography.mapspec_schema import MapSpecSchemaError
from app.services.atlas_batch.grid_sheeting import (
    GridSheetingRequest,
    _polygon_cell_verdict,
    expected_neighbors,
    plan_grid_sheets,
    union_covers_request,
)

pytestmark = pytest.mark.cartography


def _request(**overrides) -> GridSheetingRequest:
    base = dict(
        bbox_wgs84=(103.9, 30.45, 104.3, 30.55),
        target_scale=50000,
        page_width_mm=297,
        page_height_mm=210,
        margin_mm=10,
    )
    base.update(overrides)
    return GridSheetingRequest(**base)


# ── ① 行列数：范围扩大 → 行列增加；比例尺缩小（分母增大）→ 单幅变大 ──


def test_rows_cols_scale_with_extent_and_scale():
    plan_small = plan_grid_sheets(_request())
    plan_big = plan_grid_sheets(
        _request(bbox_wgs84=(103.9, 30.35, 104.3, 30.55)))
    assert plan_big.rows * plan_big.cols > plan_small.rows * plan_small.cols, \
        "范围扩大 → 图幅数增加"
    zoomed_out = plan_grid_sheets(
        _request(bbox_wgs84=(103.9, 30.35, 104.3, 30.55), target_scale=200000))
    assert zoomed_out.rows * zoomed_out.cols < plan_big.rows * plan_big.cols, \
        "比例尺分母增大（更宏观）→ 单幅实地变大 → 图幅数减少"
    # 确定性行列：3×2（基准参数，页面 A4 横 1:5 万）
    assert (plan_small.rows, plan_small.cols) == (2, 3)
    assert plan_small.sheet_count == plan_small.rows * plan_small.cols


# ── ② 重叠率：步距 = 幅 × (1−overlap)；相邻幅投影范围重叠带在场 ──────


def test_overlap_step_and_shared_band():
    overlap = 0.10
    plan = plan_grid_sheets(_request(overlap_ratio=overlap))
    assert plan.cols >= 2, "基准参数 3 列（前置：重叠断言需要相邻幅）"
    sheet_w = (297.0 - 20.0) / 1000.0 * 50000
    step = sheet_w * (1.0 - overlap)
    first, second = plan.sheets[0], plan.sheets[1]
    measured_step = round(second.projected_bounds[0] - first.projected_bounds[0], 3)
    assert abs(measured_step - round(step, 3)) <= 0.001, \
        f"投影步距 = 幅宽×(1−重叠)：{measured_step} vs {step}"
    assert second.projected_bounds[0] < first.projected_bounds[2], \
        "相邻图幅存在重叠带（东幅西界 < 西幅东界）"
    # 0 重叠 → 步距 = 幅宽（相切不重叠）
    plan0 = plan_grid_sheets(_request(overlap_ratio=0.0))
    gap = plan0.sheets[1].projected_bounds[0] - plan0.sheets[0].projected_bounds[2]
    assert abs(gap) <= 0.001, "overlap=0 → 相邻幅投影相切"


# ── ③ 邻接闭合：四向与行列索引互逆；边界方向 None ────────────────────


def test_neighbors_closed_by_index():
    plan = plan_grid_sheets(_request())
    rows, cols = plan.rows, plan.cols
    by_id = {s.sheet_id: s for s in plan.sheets}
    for s in plan.sheets:
        exp = expected_neighbors(s.row, s.col, rows, cols)
        assert s.neighbors == exp, f"{s.sheet_id} 邻接 = 行列索引封闭规则"
        for dkey, rid in s.neighbors.items():
            if rid is None:
                continue
            other = by_id[rid]
            back = {"n": "s", "s": "n", "e": "w", "w": "e"}[dkey]
            assert other.neighbors[back] == s.sheet_id, \
                f"邻接互逆：{s.sheet_id}.{dkey}={rid} ⇔ {rid}.{back}={s.sheet_id}"
            delta = {"n": (-1, 0), "s": (1, 0), "e": (0, 1), "w": (0, -1)}[dkey]
            assert (other.row, other.col) == (s.row + delta[0], s.col + delta[1])
    # 边界方向全 None
    assert plan.sheets[0].neighbors["n"] is None
    assert plan.sheets[0].neighbors["w"] is None
    assert plan.sheets[-1].neighbors["s"] is None
    assert plan.sheets[-1].neighbors["e"] is None


# ── ④ 并集覆盖：投影 + WGS84 双面 ⊇ 请求范围 ─────────────────────────


def test_union_covers_request_both_planes():
    plan = plan_grid_sheets(_request())
    assert plan.coverage_ok is True
    assert union_covers_request(plan) is True
    req = plan.request.bbox_wgs84
    wmin = min(s.bounds_wgs84[0] for s in plan.sheets)
    smin = min(s.bounds_wgs84[1] for s in plan.sheets)
    emax = max(s.bounds_wgs84[2] for s in plan.sheets)
    nmax = max(s.bounds_wgs84[3] for s in plan.sheets)
    assert wmin <= req[0] + 1e-6 and smin <= req[1] + 1e-6
    assert emax >= req[2] - 1e-6 and nmax >= req[3] - 1e-6
    # 投影面：网格总幅面 ≥ 请求投影面 ×0.999
    fwd_total = (plan.sheets[0].projected_bounds[2] - plan.sheets[0].projected_bounds[0])
    _ = fwd_total  # 覆盖判据由 union_covers_request 承载；此处锁 plan 级标志
    # 近 180° 经线的合法请求：反投影分支展开后并集仍 ⊇ 请求（审计 P0 回归）
    near_180 = plan_grid_sheets(
        _request(bbox_wgs84=(174.0, 54.0, 180.0, 56.0), target_scale=500000))
    assert union_covers_request(near_180) is True, \
        "近 180° 请求的展开语义：并集覆盖不被经线卷绕破坏"


# ── ⑤ 拒绝码（结构化；附建议比例尺）──────────────────────────────────


def test_rejection_codes():
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_grid_sheets(_request(bbox_wgs84=(170.0, 30.0, -170.0, 31.0)))
    assert ex.value.code == "grid_crosses_antimeridian"

    with pytest.raises(MapSpecSchemaError) as ex:
        plan_grid_sheets(_request(bbox_wgs84=(100.0, 86.0, 101.0, 87.0)))
    assert ex.value.code == "grid_polar_unsupported"

    # 经度跨度 ≥180°：横向墨卡托反经线折叠/inf（审计 P0 回归）
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_grid_sheets(_request(bbox_wgs84=(-180.0, -10.0, 180.0, 10.0)))
    assert ex.value.code == "grid_extent_invalid"

    # 超预算：grid_too_many_sheets，消息含建议比例尺（比例尺数字在场）
    try:
        plan_grid_sheets(_request(bbox_wgs84=(103.9, 30.45, 104.3, 30.55),
                                  target_scale=1000))
        raise AssertionError("超预算请求未被拒绝")
    except MapSpecSchemaError as ex:
        assert ex.code == "grid_too_many_sheets"
        assert "建议比例尺" in str(ex)
        assert str(22000) in str(ex), "建议比例尺 = 1000×ceil(√(9408/20))=22000"

    # page_budget 硬帽（D11：截断破坏并集覆盖 → 拒绝而非截断）
    plan6 = plan_grid_sheets(_request())  # 3×2 = 6
    assert plan6.sheet_count == 6
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_grid_sheets(_request(), max_sheets=5)
    assert ex.value.code == "grid_too_many_sheets"


# ── ⑥ 确定性：两次调用 JSON 序列化逐字节相同；无 -0.0 ────────────────


def test_deterministic_json_bytes_and_no_negative_zero():
    plan_a = plan_grid_sheets(_request())
    plan_b = plan_grid_sheets(_request())
    dump_a = json.dumps(plan_a.model_dump(mode="json"),
                        sort_keys=True, ensure_ascii=False)
    dump_b = json.dumps(plan_b.model_dump(mode="json"),
                        sort_keys=True, ensure_ascii=False)
    assert dump_a == dump_b, "两次调用输出逐字节相同"

    def _has_neg_zero(obj) -> bool:
        if isinstance(obj, dict):
            return any(_has_neg_zero(v) for v in obj.values())
        if isinstance(obj, list):
            return any(_has_neg_zero(v) for v in obj)
        return (isinstance(obj, (int, float)) and obj == 0
                and math.copysign(1.0, obj) < 0)

    assert not _has_neg_zero(plan_a.model_dump(mode="json")), "无 -0.0（符号位）"
    # 纯函数性：无隐藏可变默认/时钟输入 —— 换顺序调用仍稳定
    plan_c = plan_grid_sheets(_request(bbox_wgs84=(10.0, 62.0, 14.0, 64.0),
                                       target_scale=500000))
    dump_c1 = json.dumps(plan_c.model_dump(mode="json"), sort_keys=True)
    dump_c2 = json.dumps(plan_grid_sheets(
        _request(bbox_wgs84=(10.0, 62.0, 14.0, 64.0), target_scale=500000)
    ).model_dump(mode="json"), sort_keys=True)
    assert dump_c1 == dump_c2


# ── 补充：退化披露 / 带缘披露 / 投影选择边界 ─────────────────────────


def test_single_sheet_degrade_and_zone_edge_disclosure():
    # 1×1 退化 = 披露非拒绝
    plan = plan_grid_sheets(_request(target_scale=1000000))
    assert (plan.rows, plan.cols) == (1, 1)
    assert "grid_single_sheet" in plan.disclosures
    assert union_covers_request(plan) is True

    # UTM 带缘（角点距中央经线 >3°）→ 披露；带内不披露
    edge = plan_grid_sheets(
        _request(bbox_wgs84=(136.0, 45.0, 146.0, 46.0), target_scale=1000000))
    assert "grid_zone_edge_distortion" in edge.disclosures
    inband = plan_grid_sheets(
        _request(bbox_wgs84=(139.0, 45.0, 143.0, 46.0), target_scale=1000000))
    assert "grid_zone_edge_distortion" not in inband.disclosures

    # 投影选择：中纬 UTM / 高纬 aea
    assert "+proj=utm" in plan_grid_sheets(_request()).projection
    polarish = plan_grid_sheets(
        _request(bbox_wgs84=(10.0, 62.0, 14.0, 64.0), target_scale=500000))
    assert "+proj=aea" in polarish.projection
    # 南半球 UTM +south
    south = plan_grid_sheets(
        _request(bbox_wgs84=(103.9, -30.55, 104.3, -30.45), target_scale=50000))
    assert "+south" in south.projection


def test_request_model_bounds_and_closed_vocabulary():
    with pytest.raises(Exception):  # noqa: B017 — pydantic 校验面（extra=forbid）
        GridSheetingRequest(**{_request().__dict__ and "bbox_wgs84": (0, 0, 1, 1),
                               "unknown_key": 1})
    with pytest.raises(Exception):  # noqa: B017 — margin 吞掉可用幅面
        GridSheetingRequest(bbox_wgs84=(0, 0, 1, 1), target_scale=50000,
                            page_width_mm=30, page_height_mm=30, margin_mm=20)


# ── review 清偿回归：空 sheets fail-closed / lib 层对称守卫 ────────────


def test_union_covers_request_empty_sheets_fail_closed():
    plan = plan_grid_sheets(_request())
    empty = plan.model_copy(update={"sheets": []})
    assert union_covers_request(empty) is False, \
        "空 sheets → 覆盖判据 False（fail-closed，不抛裸异常）"


def test_grid_sheets_without_request_block_typed_rejected():
    # 对称守卫：sheets 在场而 AtlasPolicy.grid_sheeting 缺席 → typed 拒绝
    # （纸张会落到缺省尺寸、与分幅计划脱钩 —— 禁止静默半一致计划）。
    from app.lib.cartography.publication_ir import AtlasPolicy, plan_publication_pages

    plan = plan_grid_sheets(_request())
    sheets = [s.model_dump() for s in plan.sheets]
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_publication_pages(
            {"layers": [], "sources": {}},
            atlas=AtlasPolicy(driver="category"), grid_sheets=sheets)
    assert ex.value.code == "grid_sheeting_requires_request"


# ── P3 v3 ADR-0333：多边形范围裁剪（polygon_wgs84）────────────────────
#
# 基准网格 = 2 行 × 3 列（_request() 参数；格 ≈13.85×9.5km，id 词表
# A-01…B-03）。投影收敛使纬线在投影面倾斜 —— 测试多边形一律在**投影
# 坐标系**构造（包络直边线性插值取凹口角点），反投影回 WGS84 顶点；
# 断言全部基于轴对齐矩形的精确算术（凹口边线 = 投影水平/垂直线）。


def _full_plan():
    return plan_grid_sheets(_request())


def _east_notch_polygon(full, dy_above_row0_bottom: float) -> list:
    """东缘凹口多边形：凹口 = {投影 x > A-03西缘−2km, y > A行底缘+dy}。

    顶点环：西北角 → 北缘上 x=X 点 → (X, Y) → 东缘上 y=Y 点 → 东南角 →
    西南角。包络 = bbox（四角精确取角点）；凹口边界是投影面水平/垂直
    线 —— 逐格 ∩比 = 纯矩形算术（无倾斜项）。
    """
    from pyproj import Transformer

    inv = Transformer.from_crs(full.projection, "EPSG:4326", always_xy=True)
    fwd = Transformer.from_crs("EPSG:4326", full.projection, always_xy=True)
    w, s, e, n = full.request.bbox_wgs84
    nw = fwd.transform(w, n)
    ne = fwd.transform(e, n)
    se = fwd.transform(e, s)
    a03 = full.sheets[2]
    x_cut = a03.projected_bounds[0] - 2000.0
    y_cut = a03.projected_bounds[1] + dy_above_row0_bottom
    t_north = (x_cut - nw[0]) / (ne[0] - nw[0])
    y_north_at_cut = nw[1] + t_north * (ne[1] - nw[1])
    t_east = (ne[1] - y_cut) / (ne[1] - se[1])
    x_east_at_cut = ne[0] + t_east * (se[0] - ne[0])

    def _ll(x: float, y: float):
        lon, lat = inv.transform(x, y)
        return (round(lon, 12), round(lat, 12))

    return [(w, n), _ll(x_cut, y_north_at_cut), _ll(x_cut, y_cut),
            _ll(x_east_at_cut, y_cut), (e, s), (w, s)]


def _poly_request(full, verts, **overrides) -> GridSheetingRequest:
    # bbox = 顶点包络（投影直边反投影后经纬度面有 ~1e-7° 级外凸膨出，
    # 包络契约按实测包络构造；厘米级网格平移不影响任何 km 级断言）。
    envelope = (
        min(v[0] for v in verts), min(v[1] for v in verts),
        max(v[0] for v in verts), max(v[1] for v in verts))
    return GridSheetingRequest(
        bbox_wgs84=envelope, polygon_wgs84=[
            (round(v[0], 12), round(v[1], 12)) for v in verts],
        target_scale=50000, page_width_mm=297, page_height_mm=210,
        margin_mm=10, **overrides)


def test_polygon_clip_keeps_by_center_and_ratio():
    """浅凹口（凹口底 = A行底缘+3.5km）：A-03 格心在凹口内（包外）、∩比 =
    3500/9500 × 东伸条修正 0.939 ≈ 0.346 ≥0.3 → 裁剪保留（clipped 披露）；
    其余格心在包内全保；覆盖判据成立（poly ⊆ 全格并集 → 1.0）。"""
    full = _full_plan()
    assert (full.rows, full.cols) == (2, 3)
    plan = plan_grid_sheets(
        _poly_request(full, _east_notch_polygon(full, +3500.0)))
    assert plan.sheet_count == 6, "A-03 跨界 ∩比 0.316 ≥0.3 → 保留（无剔除）"
    assert "grid_cells_clipped" in plan.disclosures, "A-03 按阈值保留 → 披露"
    by_id = {s.sheet_id: s for s in plan.sheets}
    assert by_id["A-03"].neighbors["e"] is None
    assert by_id["A-02"].neighbors["e"] == "A-03"
    assert by_id["B-03"].neighbors["n"] == "A-03"
    assert plan.coverage_ok is True
    assert union_covers_request(plan) is True


def test_polygon_deep_notch_drops_cells_and_honest_neighbors():
    """深凹口（凹口底 = A行底缘−1km）：A-03 全落凹口（∩=0）→ 剔除；
    邻接只指向在册格（被剔方向 None）；覆盖判据成立。"""
    full = _full_plan()
    plan = plan_grid_sheets(
        _poly_request(full, _east_notch_polygon(full, -1000.0)))
    assert {s.sheet_id for s in plan.sheets} == {
        "A-01", "A-02", "B-01", "B-02", "B-03"}, "A-03 全落凹口 → 剔除"
    assert "grid_cells_clipped" not in plan.disclosures, \
        "其余格全部格心在包内（verdict 1）→ 无裁剪披露"
    by_id = {s.sheet_id: s for s in plan.sheets}
    assert by_id["A-02"].neighbors["e"] is None, "A-03 被剔除 → 东邻 None"
    assert by_id["B-03"].neighbors["n"] is None, "北邻 A-03 被剔除 → None"
    assert by_id["A-01"].neighbors["e"] == "A-02"
    assert by_id["B-02"].neighbors["e"] == "B-03"
    assert plan.coverage_ok is True
    assert union_covers_request(plan) is True


def test_polygon_cell_verdict_threshold_unit():
    """判定阈值单元（合成轴对齐形状，无投影项）：∩比 0.35→裁剪保留、
    0.25→剔除、格心在内→保留、恰在 0.3 边界的 ±eps 行为锁定。"""
    from shapely.geometry import box

    poly = box(0.0, 0.0, 35.0, 100.0)   # 左 35% 带
    assert _polygon_cell_verdict(poly, (0.0, 0.0, 100.0, 100.0)) == 2
    poly_low = box(0.0, 0.0, 25.0, 100.0)  # 左 25% 带
    assert _polygon_cell_verdict(poly_low, (0.0, 0.0, 100.0, 100.0)) == 0
    poly_full = box(0.0, 0.0, 60.0, 100.0)  # 盖格心 (50,50)
    assert _polygon_cell_verdict(poly_full, (0.0, 0.0, 100.0, 100.0)) == 1
    # 阈值边界：0.3−5e-9 → 剔除；0.3+5e-9 → 保留（eps 带语义）
    band = box(0.0, 0.0, 30.0 - 5e-7, 100.0)
    assert _polygon_cell_verdict(band, (0.0, 0.0, 100.0, 100.0)) == 0
    band_ok = box(0.0, 0.0, 30.0 + 5e-7, 100.0)
    assert _polygon_cell_verdict(band_ok, (0.0, 0.0, 100.0, 100.0)) == 2


def test_polygon_full_envelope_is_noop_for_sheet_output():
    """多边形 = 整包络矩形：sheets/disclosures 与 bbox 模式逐字节一致
    （裁剪层对「无裁剪」零行为变化的契约）。"""
    full = _full_plan()
    w, s, e, n = full.request.bbox_wgs84
    rect = plan_grid_sheets(_poly_request(
        full, [(w, n), (e, n), (e, s), (w, s)]))
    assert [s.model_dump() for s in rect.sheets] == \
        [s.model_dump() for s in full.sheets]
    assert rect.disclosures == full.disclosures
    assert rect.coverage_ok is True and union_covers_request(rect) is True


def test_polygon_invalid_typed_rejections():
    """拒绝码 grid_polygon_invalid：顶点数/越域/自交/零面积 逐条 typed。"""
    base = dict(target_scale=50000, page_width_mm=297,
                page_height_mm=210, margin_mm=10)
    # <3 顶点
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_grid_sheets(GridSheetingRequest(
            bbox_wgs84=(103.9, 30.45, 104.3, 30.55),
            polygon_wgs84=[(103.9, 30.45), (104.3, 30.55)], **base))
    assert ex.value.code == "grid_polygon_invalid"
    # 顶点越经纬值域
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_grid_sheets(GridSheetingRequest(
            bbox_wgs84=(0.0, 0.0, 2.0, 2.0),
            polygon_wgs84=[(0.0, 0.0), (2.0, 0.0), (1.0, 95.0)], **base))
    assert ex.value.code == "grid_polygon_invalid"
    # 自交（bowtie；包络恰 = bbox）
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_grid_sheets(GridSheetingRequest(
            bbox_wgs84=(0.0, 0.0, 2.0, 2.0),
            polygon_wgs84=[(0.0, 0.0), (2.0, 0.0), (0.0, 2.0), (2.0, 2.0)],
            **base))
    assert ex.value.code == "grid_polygon_invalid"
    # 零面积（三点共线；包络 = bbox 但退化）
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_grid_sheets(GridSheetingRequest(
            bbox_wgs84=(0.0, 0.0, 2.0, 2.0),
            polygon_wgs84=[(0.0, 0.0), (2.0, 0.0), (2.0, 0.0)], **base))
    assert ex.value.code == "grid_polygon_invalid"


def test_polygon_envelope_must_equal_bbox():
    """bbox ≠ 多边形包络（bbox 套小圈）→ grid_polygon_invalid（契约锁定）。"""
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_grid_sheets(GridSheetingRequest(
            bbox_wgs84=(0.0, 0.0, 10.0, 10.0),
            polygon_wgs84=[(1.0, 1.0), (9.0, 1.0), (9.0, 9.0), (1.0, 9.0)],
            target_scale=50000, page_width_mm=297, page_height_mm=210,
            margin_mm=10))
    assert ex.value.code == "grid_polygon_invalid"
    assert "包络" in str(ex.value)


def test_polygon_too_small_typed_rejected():
    """裁剪后 0 格：对角细条（包络 = bbox，避开全部格心、逐格 ∩ <0.3）
    → grid_polygon_too_small。"""
    full = _full_plan()
    w, s, e, n = full.request.bbox_wgs84
    sliver = [(w, n), (e, s), (e, round(s + 0.002, 12))]  # 东南角微抬的细三角
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_grid_sheets(_poly_request(full, sliver))
    assert ex.value.code == "grid_polygon_too_small"


def test_polygon_coverage_gate_concave_and_gate_semantics():
    """凹多边形（NW 角凹进 A-01 矩形内，无格剔除）覆盖判据恒成立；
    disable 一格后 union_covers_request False（门 6 语义：启用格复算）。"""
    from pyproj import Transformer

    full = _full_plan()
    inv = Transformer.from_crs(full.projection, "EPSG:4326", always_xy=True)
    fwd = Transformer.from_crs("EPSG:4326", full.projection, always_xy=True)
    w, s, e, n = full.request.bbox_wgs84
    a01 = full.sheets[0]
    x_nw, y_nw = fwd.transform(w, n)
    x_e, y_e = fwd.transform(e, n)
    x_mid, y_mid = fwd.transform((w + e) / 2, (s + n) / 2)
    notch_e_x = a01.projected_bounds[0] + 2000.0   # 凹口东缘（格心 400.5k 之西）
    notch_s_y = a01.projected_bounds[1] + 3000.0   # 凹口南缘（A-01 矩形内）
    t = (notch_e_x - x_nw) / (x_e - x_nw)
    y_north_at_notch = y_nw + t * (y_e - y_nw)

    def _ll(x, y):
        lon, lat = inv.transform(x, y)
        return (round(lon, 12), round(lat, 12))

    verts = [_ll(notch_e_x, y_north_at_notch), (e, n), (e, s), (w, s),
             _ll(x_mid, notch_s_y), _ll(notch_e_x, notch_s_y)]
    plan = plan_grid_sheets(_poly_request(full, verts))
    assert plan.sheet_count == 6, "凹口全部落在 A-01 矩形内 → 无格剔除"
    assert "grid_cells_clipped" not in plan.disclosures
    assert plan.coverage_ok is True, "poly ⊆ 全格并集 → 覆盖 1.0"
    assert union_covers_request(plan) is True
    # 门语义：disable 一格（enabled 过滤域）→ 复算 False（非复述标志）
    severed = plan.model_copy(update={"sheets": [
        s.model_copy(update={"disabled": True}) if s.sheet_id == "B-01" else s
        for s in plan.sheets]})
    assert union_covers_request(severed) is False, \
        "disable 后启用格并集∩多边形 < 99.9% → 门 6 打回（fail-closed）"


def test_polygon_mode_deterministic_bytes():
    """多边形模式确定性：两次调用 JSON 逐字节相同、无 -0.0。"""
    full = _full_plan()
    req = _poly_request(full, _east_notch_polygon(full, -1000.0))
    dump_a = json.dumps(plan_grid_sheets(req).model_dump(mode="json"),
                        sort_keys=True, ensure_ascii=False)
    dump_b = json.dumps(plan_grid_sheets(req).model_dump(mode="json"),
                        sort_keys=True, ensure_ascii=False)
    assert dump_a == dump_b, "两次调用输出逐字节相同"

    def _has_neg_zero(obj) -> bool:
        if isinstance(obj, dict):
            return any(_has_neg_zero(v) for v in obj.values())
        if isinstance(obj, list):
            return any(_has_neg_zero(v) for v in obj)
        return (isinstance(obj, (int, float)) and obj == 0
                and math.copysign(1.0, obj) < 0)

    assert not _has_neg_zero(plan_grid_sheets(req).model_dump(mode="json"))


def test_polygon_plan_planner_integration_and_budget_after_clip():
    """planner 集成：多边形计划的成员页 = 保留格（QA 门 6 页数判据域）；
    预算帽按裁剪后保留数复判（rows×cols 超帽但保留 ≤ 帽 → 合法）。"""
    from app.lib.cartography.atlas_job_spec import AtlasJobSpec
    from app.services.atlas_batch.planner import plan_atlas_binding

    full = _full_plan()
    verts = _east_notch_polygon(full, -1000.0)
    envelope = (
        min(v[0] for v in verts), min(v[1] for v in verts),
        max(v[0] for v in verts), max(v[1] for v in verts))
    gs = {"bbox_wgs84": list(envelope),
          "polygon_wgs84": [list(v) for v in verts],
          "target_scale": 50000, "page_width_mm": 297,
          "page_height_mm": 210, "margin_mm": 10}
    spec = AtlasJobSpec(
        spec_version="atlas_job.v1", session_id="s1",
        atlas={"driver": "frames", "page_budget": 20, "grid_sheeting": gs,
               "atlas_title": "poly"},
        classification_scope="shared", target_dpi=150, title="")
    doc = {"layers": [{"id": "l1", "source": "s1"}],
           "sources": {"s1": {"data": {"features": []}}}}
    plan = plan_atlas_binding(spec, doc)
    members = [b for b in plan.bindings if b.grid_sheet is not None]
    assert len(members) == 5, "成员页 = 保留格数（A-03 剔除）"
    # 裁剪后预算复判：帽 4 < 保留 5 → 拒绝；帽 5 → 放行
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_grid_sheets(_poly_request(full, verts), max_sheets=4)
    assert ex.value.code == "grid_too_many_sheets"
    ok_cap = plan_grid_sheets(_poly_request(full, verts), max_sheets=5)
    assert ok_cap.sheet_count == 5
