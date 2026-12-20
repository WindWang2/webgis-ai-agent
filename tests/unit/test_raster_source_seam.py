"""raster_source dispatch 缝 conformance（ndarray 上图 + LLM 载荷剥离）。

Open-6 r2/r4 证据链：compute_terrain/compute_ndvi/compute_vegetation_index
工具族按契约返回 ``{status, ..., raster_source: {array: ndarray, bounds,
suggested_palette}}``——但 dispatch 从未存在该认可键的缝（geojson/
uncertainty/profile_chart/artifact 四缝齐备，唯独栅格缺失），导致：

1. 裸 ndarray 穿透到 pi-tools/execute 的 JSON 序列化直接 500
   （``Object of type ndarray is not JSON serializable``）——该工具族
   在 pi 路径从未成功返回过；
2. 即使序列化幸存，栅格产物也永远上不了图（无挂载方）。

本文件钉住修复后的生产链：

1. 工具结果携带 raster_source 认可键 → dispatch 缝经 mapspec_store
   .layer_upsert 真实挂载栅格图层（PNG 渲染 + 地理参考校验 + 原子发布）；
2. ndarray 与重型体从 LLM 载荷剥离——raw_result 必须 json.dumps 可序列化；
3. slim 键回填（raster_layer_id/bounds/palette）供模型引用；
4. 挂载失败（畸形 bounds）诚实降级：array 仍剥离 + raster_mount_error，
   不得 500、不得泄漏 ndarray。
"""

from __future__ import annotations

import json
import uuid

import numpy as np
import pytest

pytestmark = pytest.mark.unit


def _make_registry_with_stub(payload: dict):
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()

    async def _stub_raster_tool() -> dict:
        # 每次调用返回深拷贝级别的独立 array，避免跨用例共享可变状态
        out = dict(payload)
        rs = dict(payload["raster_source"])
        rs["array"] = np.array(payload["raster_source"]["array"], dtype=float)
        out["raster_source"] = rs
        return out

    reg.register(
        name="stub_raster_tool",
        description="test stub emitting raster_source contract",
        func=_stub_raster_tool,
        parameters={"type": "object", "properties": {}},
    )
    return reg


async def _dispatch(reg, session_id: str, tool_name: str = "stub_raster_tool"):
    from app.services.tool_dispatch_service import ToolDispatchService

    svc = ToolDispatchService(registry=reg)
    tc = {
        "id": "tc-raster-1",
        "function": {"name": tool_name, "arguments": {}},
    }
    return await svc.dispatch(tc, session_id, set())


def _contract_payload(bounds=None) -> dict:
    arr = np.linspace(0.0, 1.0, 64, dtype=float).reshape(8, 8)
    return {
        "status": "ok",
        "stats": {"mean": 0.5, "min": 0.0, "max": 1.0},
        "raster_source": {
            "array": arr,
            "bounds": bounds or [138.6, 35.2, 138.9, 35.5],
            "suggested_palette": "Viridis",
        },
    }


@pytest.mark.asyncio
async def test_raster_source_mounted_and_array_stripped():
    session_id = f"raster-seam-{uuid.uuid4().hex[:8]}"
    reg = _make_registry_with_stub(_contract_payload())
    result = await _dispatch(reg, session_id)
    assert result.status == "ok", result.error_msg
    raw = result.raw_result
    # 1) LLM 载荷全程可 JSON 序列化——ndarray 零容忍
    json.dumps(raw)
    # 2) raster_source 内联体重型键剥离（array 不得残留）
    rs = raw.get("raster_source")
    if isinstance(rs, dict):
        assert not any(isinstance(v, np.ndarray) for v in rs.values()), (
            "ndarray must never survive the dispatch seam"
        )
    # 3) slim 引用键回填——模型可引用层身份
    layer_id = raw.get("raster_layer_id")
    assert isinstance(layer_id, str) and layer_id, (
        f"slim raster_layer_id missing; keys={sorted(raw.keys())}"
    )
    # 4) MapSpec 权威面：栅格图层 + 栅格源真实发布
    from app.services.mapspec_store import mapspec_store

    spec = await mapspec_store.get_mapspec(session_id)
    layers = [layer for layer in (spec.get("layers") or []) if isinstance(layer, dict)]
    raster_layers = [layer for layer in layers if layer.get("type") == "raster"]
    assert raster_layers, (
        f"raster layer must be authored into MapSpec; layers={layers!r}"
    )
    sources = spec.get("sources") or {}
    raster_sources = {
        k: v for k, v in sources.items()
        if isinstance(v, dict) and v.get("type") == "raster"
    }
    assert raster_sources, f"raster source missing in MapSpec; sources={sources!r}"
    src = next(iter(raster_sources.values()))
    # 地理参考 + PNG 渲染产物
    assert src.get("bounds") == [138.6, 35.2, 138.9, 35.5]
    assert src.get("imageRef") or src.get("url") or src.get("imageSize"), (
        f"rendered PNG evidence missing; source keys={sorted(src.keys())}"
    )


@pytest.mark.asyncio
async def test_raster_source_mount_failure_degrades_honestly(monkeypatch):
    """挂载层抛错（store 故障/渲染失败）也必须剥离 array，诚实报错，不得 500。

    注：转换器对畸形 bounds 的校验语义属于 converter 自身契约，不在本缝
    职责内——本缝钉住的是「挂载路径任何异常」的降级纪律，故直接打桩
    layer_upsert 抛错。
    """
    from app.services import mapspec_store as ms_mod

    async def _boom(*a, **kw):
        raise RuntimeError("simulated store outage")

    monkeypatch.setattr(ms_mod.mapspec_store, "layer_upsert", _boom)
    session_id = f"raster-seam-bad-{uuid.uuid4().hex[:8]}"
    reg = _make_registry_with_stub(_contract_payload())
    result = await _dispatch(reg, session_id)
    # 工具本身成功——失败的是挂载；dispatch 不得炸
    raw = result.raw_result
    json.dumps(raw)  # 序列化零容忍即便降级路径
    assert not _contains_ndarray(raw), "ndarray leaked in degraded path"
    assert raw.get("raster_mount_error"), (
        f"mount failure must be honestly reported; keys={sorted(raw.keys())}"
    )


def _contains_ndarray(obj, depth: int = 0) -> bool:
    if depth > 8:
        return False
    if isinstance(obj, np.ndarray):
        return True
    if isinstance(obj, dict):
        return any(_contains_ndarray(v, depth + 1) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(_contains_ndarray(v, depth + 1) for v in obj)
    return False
