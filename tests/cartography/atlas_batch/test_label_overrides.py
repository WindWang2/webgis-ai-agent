"""P3 v3 ADR-0333 —— frame 级标注覆写（planner 应用 + QA 第 7 门 + 页编译
注入 + REST 放行）测试。

覆盖任务书 ≥5 用例：planner 应用与指纹轮换、规划期 typed 拒绝（未知图幅 /
禁用格 / 空标题 / 缺分幅请求）、QA 第 7 门正反例、页编译 title/subtitle/note
注入与缺省字节不变、REST 放行与形状 400。
"""
from __future__ import annotations

import pytest

fastapi_testclient = pytest.importorskip("fastapi.testclient")
pytest.importorskip("weasyprint")

from app.lib.cartography.atlas_job_spec import AtlasJobSpec  # noqa: E402
from app.lib.cartography.mapspec_schema import MapSpecSchemaError  # noqa: E402
from app.services.atlas_batch.grid_sheeting import (  # noqa: E402
    GridPlanEditOp,
    GridSheetingRequest,
    edit_grid_plan,
    plan_grid_sheets,
)
from app.services.atlas_batch.page_compiler import (  # noqa: E402
    inject_page_header,
)
from app.services.atlas_batch.planner import plan_atlas_binding  # noqa: E402
from app.services.atlas_batch.qa import (  # noqa: E402
    AtlasQaReport,
    verify_label_overrides,
)

pytestmark = pytest.mark.cartography

# api_env / spec_store 是 test_atlas_jobs_api 的模块级 fixture —— 经 import
# 挂载到本模块（与 tests/unit/atlas_batch/conftest.py 同款单一事实源模式）。
from tests.cartography.atlas_batch.test_atlas_jobs_api import (  # noqa: E402, F401
    api_env,
    spec_store,
)


def _grid_request() -> GridSheetingRequest:
    return GridSheetingRequest(
        bbox_wgs84=(103.9, 30.45, 104.3, 30.55),
        target_scale=50000, page_width_mm=297, page_height_mm=210,
        margin_mm=10)


_MIN_DOC = {"layers": [{"id": "l1", "source": "s1"}],
            "sources": {"s1": {"data": {"features": []}}}}


def _spec(**atlas_overrides) -> AtlasJobSpec:
    atlas = {"driver": "frames", "page_budget": 20,
             "grid_sheeting": {
                 "bbox_wgs84": [103.9, 30.45, 104.3, 30.55],
                 "target_scale": 50000, "page_width_mm": 297,
                 "page_height_mm": 210, "margin_mm": 10},
             "atlas_title": "覆写图册"}
    atlas.update(atlas_overrides)
    return AtlasJobSpec(
        spec_version="atlas_job.v1", session_id="s1", atlas=atlas,
        classification_scope="shared", target_dpi=150, title="")


# ── planner：应用 + 指纹轮换 ──────────────────────────────────────────


def test_planner_applies_overrides_and_rotates_fingerprint():
    """title/subtitle/note 覆写：binding title = 覆写值、label_override 在
    binding（指纹投影域）；title 或 subtitle 任一变化都轮换页指纹（页缓存
    正确性）；binding 数据身份（filter/digest 域）不受覆写影响。"""
    base = plan_atlas_binding(_spec(), _MIN_DOC)
    target = next(b for b in base.bindings if b.page_id == "A-01")
    assert target.label_override is None

    ov = {"A-01": {"title": "锦江区", "subtitle": "1:5 万分幅",
                   "note": "东至龙泉驿"}}
    plan = plan_atlas_binding(_spec(label_overrides=ov), _MIN_DOC)
    b1 = next(b for b in plan.bindings if b.page_id == "A-01")
    assert b1.title == "锦江区", "覆写 title 进页标题（页头/目录渲染源）"
    assert b1.label_override == {"title": "锦江区", "subtitle": "1:5 万分幅",
                                 "note": "东至龙泉驿"}
    assert b1.fingerprint != target.fingerprint, "覆写轮换页指纹"
    other = next(b for b in plan.bindings if b.page_id == "A-02")
    assert other.label_override is None
    assert other.title == next(
        b.title for b in base.bindings if b.page_id == "A-02"), \
        "未覆写页标题不变"
    # 指纹投影含 ir_fingerprint（PublicationIR 页题已变）→ 全册缓存键轮换
    # 是既定正确性语义（页头/目录内容确实变化；误命中旧页比多渲染更糟）。
    assert other.fingerprint != next(
        b.fingerprint for b in base.bindings if b.page_id == "A-02")
    # subtitle-only 变化同样轮换（同一 title 不同 subtitle）
    ov2 = {"A-01": {"title": "锦江区", "subtitle": "修订版"}}
    b2 = next(b for b in plan_atlas_binding(
        _spec(label_overrides=ov2), _MIN_DOC).bindings
        if b.page_id == "A-01")
    assert b2.fingerprint != b1.fingerprint, "subtitle 变化轮换指纹"
    # 数据身份域不变：data_digest / legend_digest 与基线一致
    assert b1.data_digest == target.data_digest
    assert b1.filter_layer_id == target.filter_layer_id


def test_planner_typed_rejections():
    """规划期 typed 拒绝：未知图幅 / 禁用格 / 覆写后空标题 / 缺分幅请求。"""
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_atlas_binding(_spec(label_overrides={"Z-99": {"title": "t"}}),
                           _MIN_DOC)
    assert ex.value.code == "label_override_unknown_sheet"

    spec = _spec(grid_edits=[{"kind": "disable_cell", "id": "A-01"}],
                 label_overrides={"A-01": {"title": "禁用格覆写"}})
    with pytest.raises(MapSpecSchemaError) as ex:
        plan_atlas_binding(spec, _MIN_DOC)
    assert ex.value.code == "label_override_disabled_sheet"

    with pytest.raises(MapSpecSchemaError) as ex:
        plan_atlas_binding(_spec(label_overrides={"A-01": {"title": "   "}}),
                           _MIN_DOC)
    assert ex.value.code == "label_override_empty_title"

    # 缺分幅请求：覆写无作用域 → 语义校验拒绝（不是静默忽略）
    with pytest.raises(MapSpecSchemaError) as ex:
        AtlasJobSpec(
            spec_version="atlas_job.v1", session_id="s1",
            atlas={"driver": "frames", "page_budget": 20,
                   "label_overrides": {"A-01": {"title": "t"}}},
            classification_scope="shared", target_dpi=150, title=""
        ).validate_semantics()
    assert ex.value.code == "label_overrides_requires_sheeting"

    # 全空白条目归一化为「无覆写」（不是错误）
    plan = plan_atlas_binding(
        _spec(label_overrides={"A-01": {"note": "  "}}), _MIN_DOC)
    assert all(b.label_override is None for b in plan.bindings)


# ── QA 第 7 门：正反例 ────────────────────────────────────────────────


class _B:
    def __init__(self, page_id, grid_sheet=None):
        self.page_id = page_id
        self.grid_sheet = grid_sheet
        self.cover = False
        self.index_members = None


def test_qa_gate7_positive_and_negative():
    """门 7 正例：合法覆写 → label_overrides_consistent=True 且无违规；
    反例：未知图幅 / 禁用格 / 空标题逐条违规（码表闭合）。"""
    plan = plan_grid_sheets(_grid_request())
    ok = verify_label_overrides(
        AtlasQaReport(), [], label_overrides={"A-01": {"title": "x"}},
        grid_plan=plan)
    assert ok.label_overrides_consistent is True
    assert ok.violations == []

    none_gate = verify_label_overrides(
        AtlasQaReport(), [], label_overrides=None, grid_plan=plan)
    assert none_gate.label_overrides_consistent is None, "无覆写 → 门不适用"

    bad = verify_label_overrides(
        AtlasQaReport(), [],
        label_overrides={"Z-99": {"title": "x"},
                         "A-02": {"title": ""}},
        grid_plan=plan)
    assert bad.label_overrides_consistent is False
    codes = {v["code"] for v in bad.violations}
    assert "label_override_unknown_sheet" in codes
    assert "label_override_empty_title" in codes

    disabled_plan = edit_grid_plan(
        plan, GridPlanEditOp(kind="disable_cell", id="A-01"))
    dis = verify_label_overrides(
        AtlasQaReport(), [],
        label_overrides={"A-01": {"title": "t"}}, grid_plan=disabled_plan)
    assert dis.label_overrides_consistent is False
    assert any(v["code"] == "label_override_disabled_sheet"
               for v in dis.violations)


# ── 页编译：title/subtitle/note 注入与缺省字节不变 ────────────────────


def test_page_header_override_injection_and_default_bytes():
    """覆写注入：title 替换、subtitle 次行、note 右下角；全缺省 = 与
    旧签名输出逐字节一致（既有路径零变化）。"""
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="1188" '
           'height="840"><rect width="1188" height="840"/></svg>')
    plain = inject_page_header(
        svg, page_number=2, page_count=6, page_title="图幅 A-01",
        width_px=1188, height_px=840, atlas_title="图册")
    with_ov = inject_page_header(
        svg, page_number=2, page_count=6, page_title="锦江区",
        width_px=1188, height_px=840, atlas_title="图册",
        subtitle="1:5 万分幅", note="东至龙泉驿")
    assert "锦江区" in with_ov and "1:5 万分幅" in with_ov \
        and "东至龙泉驿" in with_ov
    assert "图幅 A-01" not in with_ov, "覆写 title 替换页题"
    # 缺省（空 subtitle/note）输出与不传参一致
    default_eq = inject_page_header(
        svg, page_number=2, page_count=6, page_title="图幅 A-01",
        width_px=1188, height_px=840, atlas_title="图册",
        subtitle="", note="")
    assert default_eq == plain, "缺省覆写 = 既有输出字节不变"
    assert "<text" in plain and plain.count("<text") == 2


# ── REST：放行与形状 400 ──────────────────────────────────────────────


def _rest_body(**atlas_overrides) -> dict:
    return {
        "session_id": "rest-label-ov",
        "atlas": {"driver": "frames", "pageBudget": 20,
                  "grid_sheeting": {
                      "bbox_wgs84": [103.9, 30.45, 104.3, 30.55],
                      "target_scale": 50000, "page_width_mm": 297,
                      "page_height_mm": 210, "margin_mm": 10},
                  **atlas_overrides},
        "classification_scope": "shared", "target_dpi": 150,
        "title": "", "simulated_data": True,
    }


def test_rest_label_overrides_pass_and_shape_400(api_env, spec_store):
    """REST：合法覆写随提交放行（dry-run 规划通过）；未知键 / 超长 /
    缺分幅请求 → 400 逐码（闭合词表）。"""
    from tests.cartography.atlas_batch.test_atlas_jobs_api import SESSION

    body = {
        "session_id": SESSION,
        "atlas": {"driver": "frames", "pageBudget": 20,
                  "grid_sheeting": {
                      "bbox_wgs84": [103.9, 30.45, 104.3, 30.55],
                      "target_scale": 50000, "page_width_mm": 297,
                      "page_height_mm": 210, "margin_mm": 10},
                  "label_overrides": {"A-01": {"title": "锦江区"}}},
        "classification_scope": "shared", "target_dpi": 150,
        "title": "", "simulated_data": True,
    }
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body)
    assert resp.status_code == 200, resp.text

    def _data(r):
        return r.json().get("data") or r.json()

    body_bad = {**body, "atlas": {
        **body["atlas"],
        "label_overrides": {"A-01": {"rogue": "x"}}}}
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body_bad)
    assert resp.status_code == 400
    assert _data(resp).get("code") == "label_overrides_invalid"

    body_long = {**body, "atlas": {
        **body["atlas"],
        "label_overrides": {"A-01": {"title": "x" * 201}}}}
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body_long)
    assert resp.status_code == 400
    assert _data(resp).get("code") == "label_overrides_invalid"

    body_no_sheeting = {**body, "atlas": {
        "driver": "frames", "pageBudget": 20,
        "label_overrides": {"A-01": {"title": "t"}}}}
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body_no_sheeting)
    assert resp.status_code == 400
    assert _data(resp).get("code") == "label_overrides_requires_sheeting"

    body_unknown_sheet = {**body, "atlas": {
        **body["atlas"],
        "label_overrides": {"Z-99": {"title": "t"}}}}
    resp = api_env["client"].post("/api/v1/atlas/jobs", json=body_unknown_sheet)
    assert resp.status_code == 400
    assert _data(resp).get("code") == "label_override_unknown_sheet", \
        "未知图幅在 dry-run 规划期 typed 400（提交即知）"
