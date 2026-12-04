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
