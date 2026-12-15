"""registry 游标命名约定：只能承载引用 ID 的 ref / *_ref(s) / ref_id(s) 参数按引用直传。

透明解引用把整份载荷塞进 str 字段 → 校验必然失败，工具永远收不到它文档里
写的 ref（视觉闭环 QA Case 5 r7：``repair_spatial_dataset.source_ref`` 连错 3 次
耗尽回合预算；全量扫描 15 个工具同病）。
"""
from typing import List, Optional

import pytest

from app.services.session_data import session_data_manager
from app.tools.registry import ToolRegistry, _is_cursor_typed

SID = "test-cursor-named-refs"
FC = {"type": "FeatureCollection", "features": [
    {"type": "Feature", "geometry": {"type": "Point", "coordinates": [104.0, 30.6]},
     "properties": {"name": "a"}}]}
# > _ESTIMATE_SIZE_LIMIT：让解引用后的 args 走 Pydantic 旁路（裸 TypeAdapter 校验）
BIG_FC = {"type": "FeatureCollection", "features": [
    {"type": "Feature", "geometry": {"type": "Point", "coordinates": [104.0 + i * 1e-5, 30.6]},
     "properties": {"name": f"school-name-{i:05d}", "poi_id": f"p{i:05d}", "adcode": "510100"}}
    for i in range(4000)]}


@pytest.fixture
async def refs():
    await session_data_manager.clear_session(SID)
    small = await session_data_manager.store(SID, FC, prefix="geojson")
    big = await session_data_manager.store(SID, BIG_FC, prefix="geojson")
    yield small, big
    await session_data_manager.clear_session(SID)


@pytest.fixture
def registry():
    reg = ToolRegistry()
    seen: dict = {}

    async def probe(source_ref: Optional[str] = None, baseline_data_ref: str = "",
                    ref_ids: Optional[List[str]] = None, data: object = None,
                    payload: Optional[str] = None, name: str = ""):
        seen.update(source_ref=source_ref, baseline_data_ref=baseline_data_ref,
                    ref_ids=ref_ids, data=data, payload=payload, name=name)
        return {"ok": True}

    reg.register(name="_probe_cursor_refs", description="probe", func=probe)
    reg.probe_seen = seen
    return reg


def test_cursor_typed_annotation_is_str_or_list_of_str():
    assert _is_cursor_typed(str)
    assert _is_cursor_typed(Optional[str])
    assert _is_cursor_typed(List[str])
    assert _is_cursor_typed(Optional[List[str]])
    # 联合载体（既收 ref 又收内联载荷）与其它类型不在此列
    assert not _is_cursor_typed(object)
    assert not _is_cursor_typed(Optional[dict])
    assert not _is_cursor_typed(List[dict])
    assert not _is_cursor_typed(int)


@pytest.mark.asyncio
async def test_cursor_named_string_params_keep_the_ref_cursor(registry, refs):
    small, big = refs
    model = registry._models["_probe_cursor_refs"]
    assert registry._cursor_named_string_keys(model) == {
        "source_ref", "baseline_data_ref", "ref_ids"}

    result = await registry.dispatch(
        "_probe_cursor_refs",
        {"source_ref": small, "baseline_data_ref": big, "ref_ids": [small],
         "data": small},
        session_id=SID,
    )
    assert result == {"ok": True}
    seen = registry.probe_seen
    # 游标按引用 ID 直传
    assert seen["source_ref"] == small
    assert seen["baseline_data_ref"] == big
    assert seen["ref_ids"] == [small]
    # 数据载体照常解引用（Any 字段）
    assert seen["data"] == FC


@pytest.mark.asyncio
async def test_plain_string_data_param_is_still_dereferenced(registry, refs):
    """规则按命名生效：非游标命名的 str 参数收到 ref 时仍走解引用（既有语义）。"""
    small, _ = refs
    result = await registry.dispatch(
        "_probe_cursor_refs", {"name": small}, session_id=SID)
    assert result["success"] is False
    assert "参数 'name' 校验失败" in result["message"]


@pytest.mark.asyncio
async def test_bypass_validation_error_names_the_field(registry, refs):
    """Pydantic 旁路（裸 TypeAdapter）的校验错误必须带字段名 —— 此前只回
    「参数 '' 校验失败」，模型无从改参。"""
    _, big = refs
    result = await registry.dispatch(
        "_probe_cursor_refs", {"payload": big}, session_id=SID)
    assert result["success"] is False
    assert result["code"] == "VALIDATION_ERROR"
    assert "参数 'payload' 校验失败: Input should be a valid string" in result["message"]


def test_real_registry_covers_cursor_named_params():
    from app.tools import init_tools

    reg = ToolRegistry()
    init_tools(reg)
    for tool_name, expected in (
        ("repair_spatial_dataset", {"source_ref"}),
        ("what_if_simulate", {"baseline_data_ref"}),
        ("create_3d_extrusion_map", {"elevation_ref"}),
        ("webgis_view_restore", {"view_ref"}),
        ("webgis_analysis_workflow_plan", {"role_refs"}),
    ):
        assert expected <= reg._cursor_named_string_keys(reg._models[tool_name]), tool_name
    # 既有豁免语义不变：声明式 ref_cursor 仍被识别；既收 ref 又收内联载荷的
    # 载体字段（clip_layer 的 mask/target）不在游标命名约定之内。
    map_product = reg._models["webgis_map_product"]
    assert {"primary_ref", "overlay_refs"} & (
        reg._declared_ref_cursor_keys(map_product) | reg._cursor_named_string_keys(map_product))
    clip = reg._models["clip_layer"].model_fields
    for field in ("target_layer", "mask_layer"):
        assert field not in reg._cursor_named_string_keys(reg._models["clip_layer"])
        assert not _is_cursor_typed(clip[field].annotation)
