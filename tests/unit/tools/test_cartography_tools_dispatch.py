"""制图域工具族的行为化 dispatch 测试（Quality V2 TOOL_UNTESTED 清账）。

十个工具此前工具名零测试引用。图符/符号绑定模块在**注册期**就把服务函数
绑进闭包，所以接缝必须先于注册装上（``_Seam``）；纸面版式经模块对象在
调用期取属性，直接 monkeypatch 即可。

- 图符三件：inspect / plan / apply（``success`` 由服务 status 推导）；
- 纸面版式五件：capabilities 紧凑化 / inspect / pages（AtlasPolicy 入参）/
  propose / preview + ``_bounded`` 截断与 ``_err`` 错误映射；
- 符号资产两件：create（真实 SVG 清洗 + 身份门）/ layer_preview（绑定回执
  投影）。
"""

import base64
from types import SimpleNamespace

import pytest

from app.tools.cartographic_asset_tools import register_cartographic_asset_tools
from app.tools.diagram_symbol_tools import register_diagram_symbol_tools
from app.tools.print_layout_tools import register_print_layout_tools
from app.tools.registry import ToolRegistry


class _Seam:
    """注册期闭包绑定服务函数的模块：注册前装上，测试内再填实现。"""

    def __init__(self):
        self.impl = {}
        self.calls = []

    def __getattr__(self, name):
        async def _call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return await self.impl[name](*args, **kwargs)

        return _call


@pytest.fixture
def diagram_seam(monkeypatch):
    import app.services.diagram_symbol_authoring as mod

    seam = _Seam()
    for name in ("inspect_diagram_symbol", "plan_diagram_symbol",
                 "apply_diagram_symbol"):
        monkeypatch.setattr(mod, name, getattr(seam, name))
    return seam


@pytest.fixture
def binding_seam(monkeypatch):
    import app.services.cartographic_assets.binding as mod

    seam = _Seam()
    monkeypatch.setattr(mod, "preview_binding", seam.preview_binding)
    return seam


@pytest.fixture
def registry(diagram_seam, binding_seam):
    r = ToolRegistry()
    register_diagram_symbol_tools(r)
    register_print_layout_tools(r)
    register_cartographic_asset_tools(r)
    return r


# ── 图符三件 ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_diagram_symbol_inspect_maps_status_to_success(registry, diagram_seam):
    async def inspect(session_id, layer):
        assert (session_id, layer) == ("sess-ds", "lyr-roads")
        return {"status": "ok", "layer": "lyr-roads", "feature_count": 12,
                "fields": ["pop"], "block": None}

    diagram_seam.impl["inspect_diagram_symbol"] = inspect
    out = await registry.dispatch(
        "webgis_diagram_symbol_inspect", {"layer": "lyr-roads"}, session_id="sess-ds")
    assert out == {"success": True, "status": "ok", "layer": "lyr-roads",
                   "feature_count": 12, "fields": ["pop"], "block": None}


@pytest.mark.asyncio
async def test_diagram_symbol_inspect_ineligible_is_not_success(registry, diagram_seam):
    async def inspect(session_id, layer):
        return {"status": "ineligible", "reason": "vector_tile_source"}

    diagram_seam.impl["inspect_diagram_symbol"] = inspect
    out = await registry.dispatch(
        "webgis_diagram_symbol_inspect", {"layer": "lyr-tiles"}, session_id="sess-ds")
    assert out["success"] is False and out["status"] == "ineligible"


@pytest.mark.asyncio
async def test_diagram_symbol_inspect_tool_error_is_typed(registry, diagram_seam):
    async def boom(session_id, layer):
        raise RuntimeError("store down")

    diagram_seam.impl["inspect_diagram_symbol"] = boom
    out = await registry.dispatch(
        "webgis_diagram_symbol_inspect", {"layer": "lyr-x"}, session_id="sess-ds")
    assert out == {
        "success": False, "code": "DIAGRAM_TOOL_FAILED",
        "message": "diagram symbol operation failed",
        "correction_hint": "检查图层 id、块词表与 MapSpec revision",
    }


@pytest.mark.asyncio
async def test_diagram_symbol_plan_passes_block_and_layout_policy(registry, diagram_seam):
    block = {"kind": "composition_pie", "categories": ["a", "b"], "fields": ["f1", "f2"]}
    policy = {"max_glyphs": 40}

    async def plan(session_id, layer, blk, layout_policy=None):
        assert (session_id, layer) == ("sess-ds", "lyr-roads")
        assert blk == block and layout_policy == policy
        return {"status": "plan", "legend": [{"label": "a"}], "omitted": 0}

    diagram_seam.impl["plan_diagram_symbol"] = plan
    out = await registry.dispatch(
        "webgis_diagram_symbol_plan",
        {"layer": "lyr-roads", "block": block, "layout_policy": policy},
        session_id="sess-ds")
    assert out["success"] is True and out["status"] == "plan"
    assert out["legend"] == [{"label": "a"}]


@pytest.mark.asyncio
async def test_diagram_symbol_plan_omitted_layout_policy_becomes_none(registry, diagram_seam):
    async def plan(session_id, layer, blk, layout_policy=None):
        assert layout_policy is None, "空布局预算必须回落确定性默认（None）"
        return {"status": "plan"}

    diagram_seam.impl["plan_diagram_symbol"] = plan
    out = await registry.dispatch(
        "webgis_diagram_symbol_plan",
        {"layer": "lyr-roads", "block": {"kind": "series_bars"}},
        session_id="sess-ds")
    assert out["success"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "block,expected_block",
    [({"kind": "series_bars"}, {"kind": "series_bars"}), ({}, None)],
)
async def test_diagram_symbol_apply_origin_and_empty_block_unbinds(
    registry, diagram_seam, block, expected_block,
):
    async def apply(session_id, layer, blk, **kwargs):
        assert (session_id, layer) == ("sess-ds", "lyr-roads")
        assert blk == expected_block
        assert kwargs == {"mode": "commit", "expected_revision": 9, "note": "n",
                          "origin": "agent", "actor": "webgis_diagram_symbol_apply"}
        return {"status": "committed", "revision": 10, "can_undo": True}

    diagram_seam.impl["apply_diagram_symbol"] = apply
    out = await registry.dispatch(
        "webgis_diagram_symbol_apply",
        {"layer": "lyr-roads", "block": block, "mode": "commit",
         "expected_revision": 9, "note": "n"},
        session_id="sess-ds")
    assert out["success"] is True and out["revision"] == 10 and out["can_undo"] is True


@pytest.mark.asyncio
async def test_diagram_symbol_apply_superseded_is_rejection(registry, diagram_seam):
    async def apply(session_id, layer, blk, **kwargs):
        return {"status": "superseded", "current_revision": 11}

    diagram_seam.impl["apply_diagram_symbol"] = apply
    out = await registry.dispatch(
        "webgis_diagram_symbol_apply",
        {"layer": "lyr-roads", "block": {"kind": "series_bars"}, "mode": "commit"},
        session_id="sess-ds")
    assert out["success"] is False
    assert out["status"] == "superseded" and out["current_revision"] == 11


@pytest.mark.asyncio
async def test_diagram_symbol_tools_require_server_session(registry):
    out = await registry.dispatch("webgis_diagram_symbol_inspect", {"layer": "lyr"})
    assert out["code"] == "VALIDATION_ERROR"


# ── 纸面版式五件 ─────────────────────────────────────────────────────────


@pytest.fixture
def layout(monkeypatch):
    import app.services.print_layout_authoring.service as mod

    calls = SimpleNamespace(module=mod, seen={})

    def install(name, func):
        async def wrapper(*args, **kwargs):
            calls.seen[name] = (args, kwargs)
            return await func(*args, **kwargs)

        monkeypatch.setattr(mod, name, wrapper)
        return calls

    return install


@pytest.mark.asyncio
async def test_print_layout_capabilities_compacts_corpus(registry, layout):
    async def capabilities():
        return {"fonts": [{"family": "Noto"}],
                "units": {"rows": [{"k": "mm"}, {"k": "m"}, {"k": "pt"}, {"k": "in"}],
                          "corpus": "x" * 50},
                "default_plan": {"page": "A4"}}

    layout("capabilities", capabilities)
    out = await registry.dispatch("webgis_print_layout_capabilities", {})
    assert out["fonts"] == [{"family": "Noto"}]
    # 工具面只给常量 + 两个采样行；默认计划由 REST / golden parity 消费。
    assert out["units"]["rows"] == [{"k": "mm"}, {"k": "m"}]
    assert out["units"]["corpus"] == "x" * 50
    assert "default_plan" not in out


@pytest.mark.asyncio
async def test_print_layout_inspect_forwards_sync_planner_flag(registry, layout):
    async def inspect(session_id, sync_planner=False):
        assert session_id == "sess-pl"
        return {"status": "configured", "sync_planner": sync_planner}

    layout("inspect", inspect)
    out = await registry.dispatch(
        "webgis_print_layout_inspect", {"sync_planner": True}, session_id="sess-pl")
    assert out == {"status": "configured", "sync_planner": True}


@pytest.mark.asyncio
async def test_print_layout_pages_builds_atlas_policy(registry, layout):
    async def prepare_pages(session_id, atlas):
        assert session_id == "sess-pl"
        assert atlas.driver == "feature" and atlas.page_budget == 7
        return {"status": "ok", "pages": [{"page_id": "p1"}], "page_count": 1}

    layout("prepare_pages", prepare_pages)
    out = await registry.dispatch(
        "webgis_print_layout_pages", {"driver": "feature", "page_budget": 7},
        session_id="sess-pl")
    assert out["page_count"] == 1 and out["pages"] == [{"page_id": "p1"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("kwargs", [
    {"driver": "tiles"}, {"driver": "frames", "page_budget": 21},
])
async def test_print_layout_pages_rejects_out_of_vocabulary(registry, kwargs):
    """驱动词表与 MAX_ATLAS_PAGES=20 上限在参数模型层守住，不抬高。"""
    out = await registry.dispatch(
        "webgis_print_layout_pages", kwargs, session_id="sess-pl")
    assert out["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_print_layout_propose_dry_run_payload(registry, layout):
    ops = [{"op": "set_frame", "frame": "main", "rect_mm": [10, 10, 190, 277]}]

    async def propose(session_id, payload):
        assert session_id == "sess-pl"
        assert payload == {"operations": ops, "initialize": True, "dpi": 150}
        return {"status": "valid", "issues": [], "revision": 3}

    layout("propose", propose)
    out = await registry.dispatch(
        "webgis_print_layout_propose",
        {"operations": ops, "initialize": True, "dpi": 150}, session_id="sess-pl")
    assert out == {"status": "valid", "issues": [], "revision": 3}


@pytest.mark.asyncio
async def test_print_layout_preview_omits_svg(registry, layout):
    async def preview(session_id, *, page_id="", dpi=300, include_svg=True,
                      plan_override=None):
        assert (session_id, page_id, dpi, include_svg) == ("sess-pl", "p2", 96, False)
        # 不带草稿计划：plan_override 必须是 None（committed 预览路径）。
        assert plan_override is None
        return {"status": "ok", "png_b64": "AAAA", "svg": "<svg/>"}

    layout("preview", preview)
    out = await registry.dispatch(
        "webgis_print_layout_preview", {"page_id": "p2", "dpi": 96}, session_id="sess-pl")
    assert out["status"] == "ok"


@pytest.mark.asyncio
async def test_print_layout_preview_passes_draft_plan_as_override(registry, layout):
    """``PreviewArgs.plan``（WP3 只读草稿预览）必须到达服务的 ``plan_override``
    —— 参数模型有此字段而函数不收时，工具每次调用都是参数不匹配。"""
    draft = {"schema": "print_layout.v1", "page": {"size": "A4"}}

    async def preview(session_id, *, page_id="", dpi=300, include_svg=True,
                      plan_override=None):
        assert plan_override == draft
        return {"status": "ok", "plan_source": "draft"}

    layout("preview", preview)
    out = await registry.dispatch(
        "webgis_print_layout_preview", {"page_id": "p2", "plan": draft},
        session_id="sess-pl")
    assert out == {"status": "ok", "plan_source": "draft"}


@pytest.mark.asyncio
async def test_print_layout_preview_truncates_oversized_receipt(registry, layout):
    async def preview(session_id, *, page_id="", dpi=300, include_svg=False,
                      plan_override=None):
        return {"success": True, "status": "ok", "png_b64": "A" * 9000,
                "receipt": {"width_px": 10, "height_px": 10}}

    layout("preview", preview)
    out = await registry.dispatch(
        "webgis_print_layout_preview", {"page_id": "p"}, session_id="sess-pl")
    # 有界回执：整页像素绝不进模型上下文，只留状态 + 小回执。
    assert out["truncated"] is True and out["success"] is True
    assert out["receipt"] == {"width_px": 10, "height_px": 10}
    assert "png_b64" not in out
    assert len(out["hint"]) < 200


@pytest.mark.asyncio
async def test_print_layout_tools_map_service_error(registry, layout):
    class LayoutError(Exception):
        code = "LOCKED_COMPONENT"
        message = "frame locked by user"

    async def propose(session_id, payload):
        raise LayoutError("frame locked by user")

    layout("propose", propose)
    out = await registry.dispatch(
        "webgis_print_layout_propose", {"operations": []}, session_id="sess-pl")
    assert out["success"] is False and out["code"] == "LOCKED_COMPONENT"
    assert out["message"] == "frame locked by user"
    assert "webgis_print_layout_capabilities" in out["correction_hint"]


@pytest.mark.asyncio
async def test_print_layout_untyped_error_names_exception_type(registry, layout):
    async def inspect(session_id, sync_planner=False):
        raise RuntimeError("boom")

    layout("inspect", inspect)
    out = await registry.dispatch(
        "webgis_print_layout_inspect", {}, session_id="sess-pl")
    assert out["success"] is False and out["code"] == "RuntimeError"


# ── 符号资产两件 ─────────────────────────────────────────────────────────

SVG_OK = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'>"
          "<path d='M2 2h12v12H2z' fill='#ff0000'/></svg>")
SVG_SCRIPT = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'>"
              "<script>alert(1)</script></svg>")


def _b64(svg):
    return base64.b64encode(svg.encode()).decode()


class _FakeSession:
    def __init__(self, log):
        self._log = log

    def commit(self):
        self._log.append("commit")

    def rollback(self):
        self._log.append("rollback")

    def close(self):
        self._log.append("close")


@pytest.mark.asyncio
async def test_symbol_asset_create_requires_caller_identity(registry):
    # 匿名调用方（无工具执行上下文）：不得创建库资产。
    out = await registry.dispatch(
        "webgis_symbol_asset_create",
        {"kind": "point_symbol", "name": "n", "svg_base64": _b64(SVG_OK)})
    assert out == {"success": False, "code": "ASSET_FORBIDDEN",
                   "message": "工具上下文无用户身份 —— 不能创建库资产（可用内置资产）"}


@pytest.mark.asyncio
async def test_symbol_asset_create_rejects_active_content(registry):
    from app.services.provenance.context import (
        ToolExecutionContext,
        reset_tool_execution_context,
        set_tool_execution_context,
    )

    token = set_tool_execution_context(
        ToolExecutionContext(user_id="u1", org_id=3))
    try:
        out = await registry.dispatch(
            "webgis_symbol_asset_create",
            {"kind": "point_symbol", "name": "n", "svg_base64": _b64(SVG_SCRIPT)})
    finally:
        reset_tool_execution_context(token)
    assert out["success"] is False
    assert out["code"].startswith("SVG_")
    assert len(out["message"]) <= 300


@pytest.mark.asyncio
async def test_symbol_asset_create_rejects_non_svg_bytes(registry):
    from app.services.provenance.context import (
        ToolExecutionContext,
        reset_tool_execution_context,
        set_tool_execution_context,
    )

    token = set_tool_execution_context(
        ToolExecutionContext(user_id="u1", org_id=3))
    try:
        out = await registry.dispatch(
            "webgis_symbol_asset_create",
            {"kind": "point_symbol", "name": "n",
             "svg_base64": base64.b64encode(b"<html>not svg</html>").decode()})
    finally:
        reset_tool_execution_context(token)
    assert out["success"] is False


@pytest.mark.asyncio
async def test_symbol_asset_create_persists_pinned_version(registry, monkeypatch):
    import app.core.database as db_mod
    import app.services.cartographic_assets.catalog as catalog

    from app.services.provenance.context import (
        ToolExecutionContext,
        reset_tool_execution_context,
        set_tool_execution_context,
    )

    log = []
    seen = {}

    def fake_create_asset(db, *, document, creator_id, org_id, publish):
        seen["args"] = (creator_id, org_id, publish, document)
        return (SimpleNamespace(id="cartoasset.a1", kind="point_symbol", name="mark"),
                SimpleNamespace(revision=2, content_digest="sha256:deadbeef"))

    monkeypatch.setattr(catalog, "create_asset", fake_create_asset)
    monkeypatch.setattr(db_mod, "SessionLocal", lambda: _FakeSession(log))
    token = set_tool_execution_context(
        ToolExecutionContext(user_id="u1", org_id=3))
    try:
        out = await registry.dispatch(
            "webgis_symbol_asset_create",
            {"kind": "point_symbol", "name": "mark", "svg_base64": _b64(SVG_OK),
             "license_note": "CC0", "publish": False})
    finally:
        reset_tool_execution_context(token)
    assert out == {"success": True, "asset_id": "cartoasset.a1", "revision": 2,
                   "content_digest": "sha256:deadbeef", "kind": "point_symbol",
                   "name": "mark"}
    # 身份来自服务端执行上下文；发布标志原样进目录服务。
    assert seen["args"][:3] == ("u1", 3, False)
    assert log == ["commit", "close"], "成功路径必须提交并关闭会话"


@pytest.mark.asyncio
async def test_symbol_asset_create_catalog_error_rolls_back(registry, monkeypatch):
    import app.core.database as db_mod
    import app.services.cartographic_assets.catalog as catalog

    from app.services.provenance.context import (
        ToolExecutionContext,
        reset_tool_execution_context,
        set_tool_execution_context,
    )

    log = []

    def quota_exceeded(db, **kwargs):
        raise catalog.CartographicAssetError(
            "quota_exceeded", "library asset quota exceeded")

    monkeypatch.setattr(catalog, "create_asset", quota_exceeded)
    monkeypatch.setattr(db_mod, "SessionLocal", lambda: _FakeSession(log))
    token = set_tool_execution_context(
        ToolExecutionContext(user_id="u1", org_id=3))
    try:
        out = await registry.dispatch(
            "webgis_symbol_asset_create",
            {"kind": "point_symbol", "name": "mark", "svg_base64": _b64(SVG_OK)})
    finally:
        reset_tool_execution_context(token)
    # 目录错误 → typed 回执（code = reason 大写；message 带原因前缀）+ 回滚。
    assert out == {"success": False, "code": "QUOTA_EXCEEDED",
                   "message": "quota_exceeded: library asset quota exceeded"}
    assert log[0] == "rollback"


@pytest.mark.asyncio
async def test_symbol_layer_preview_projects_bounded_receipt(registry, binding_seam):
    plan = {"schema_version": 1, "asset_id": "cartoasset.a1", "revision": 2,
            "params": {"size_px": 12}}

    async def preview_binding(session_id, layer_id, pl, user_id=None, org_id=None):
        assert (session_id, layer_id) == ("sess-sa", "lyr-poi")
        assert pl == plan and user_id is None and org_id is None
        return {"success": True, "layer_id": "lyr-poi", "committed": False,
                "revision": 4,
                "preview": {"swatch": {"asset_id": "cartoasset.a1", "revision": 2,
                                       "content_digest": "sha256:deadbeef",
                                       "png_b64": "A" * 5000},
                            "fingerprint": "fp"},
                "disclosures": [f"d{i}" for i in range(12)],
                "internal": "drop"}

    binding_seam.impl["preview_binding"] = preview_binding
    out = await registry.dispatch(
        "webgis_symbol_layer_preview", {"layer_id": "lyr-poi", "plan": plan},
        session_id="sess-sa")
    assert out["success"] is True and out["committed"] is False
    assert out["layer_id"] == "lyr-poi" and out["revision"] == 4
    # swatch 只留钉版本三元组（不回传像素字节）；披露 ≤8 条。
    assert out["preview"]["swatch"] == {
        "asset_id": "cartoasset.a1", "revision": 2, "content_digest": "sha256:deadbeef"}
    assert out["preview"]["fingerprint"] == "fp"
    assert len(out["disclosures"]) == 8
    assert "internal" not in out


@pytest.mark.asyncio
async def test_symbol_layer_preview_binding_error_payload(registry, binding_seam):
    from app.services.cartographic_assets.binding import SymbolBindingError

    async def preview_binding(session_id, layer_id, pl, user_id=None, org_id=None):
        raise SymbolBindingError(
            "ASSET_NOT_VISIBLE", "asset not visible", correction_hint="pick another")

    binding_seam.impl["preview_binding"] = preview_binding
    out = await registry.dispatch(
        "webgis_symbol_layer_preview",
        {"layer_id": "lyr-poi", "plan": {"schema_version": 1}},
        session_id="sess-sa")
    # typed 错误回执必须带原因穿出投影（此前被 _bound_receipt 吞成裸
    # ``success=False``，调用方无从得知为何被拒）。
    assert out == {"success": False, "layer_id": None, "committed": False,
                   "code": "ASSET_NOT_VISIBLE", "message": "asset not visible",
                   "correction_hint": "pick another"}


@pytest.mark.asyncio
async def test_symbol_layer_preview_requires_session(registry):
    out = await registry.dispatch(
        "webgis_symbol_layer_preview", {"layer_id": "lyr-poi", "plan": {}})
    assert out == {"success": False, "code": "SOURCE_UNAVAILABLE",
                   "message": "session_id required"}
