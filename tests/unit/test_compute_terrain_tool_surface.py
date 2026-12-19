"""compute_terrain 工具面序列化回归（Open-6 r2 证据）。

r2 stepError：`TypeError: Object of type RasterAnalysisResult is not JSON
serializable` → POST /pi-tools/execute 500 —— 工具直接把引擎域对象透传给
dispatch 的 JSON 序列化（成功/失败两路都炸），该工具在工具面从未成功过。
修复：工具层按 compute_ndvi 同款形状转 dict（error 路 / status+raster_source 路）。
"""
from __future__ import annotations

import asyncio
import json

import numpy as np

from app.services.rs.band_math import RasterAnalysisResult


def _registry():
    from app.tools.registry import ToolRegistry
    from app.tools import terrain_analysis as ta

    registry = ToolRegistry()
    ta.register_terrain_tools(registry)
    return registry


def _make_result(is_error: bool) -> RasterAnalysisResult:
    if is_error:
        return RasterAnalysisResult(
            index_type="dem", is_error=True,
            error_msg="指定区域无高程数据", correction_hint="检查 bbox",
        )
    arr = np.arange(100, dtype=np.float32).reshape(10, 10)
    return RasterAnalysisResult(
        index_type="slope", array=arr,
        bounds=[138.6, 35.2, 138.9, 35.5],
        stats={"mean": 12.5, "terrain_product": "slope"},
        product_arrays={"slope": arr},
    )


def _patch_engine(monkeypatch, result):
    # 注意：app.services.rs.__init__ 把引擎实例以模块同名再导出 ——
    # 工具模块 `from ...spectral_engine import spectral_engine` 拿到的是
    # 同一个 SpectralRasterEngine 实例，直接在实例上补丁即真实接线。
    from app.services.rs.spectral_engine import spectral_engine as engine

    async def _fake_compute(bbox, products=None, dem_type="cop-dem-glo-30"):
        return result

    monkeypatch.setattr(engine, "compute_terrain", _fake_compute)


def _invoke(registry, args):
    tool = registry.get("compute_terrain")

    async def run():
        return await tool(**args)

    return asyncio.run(run())


def test_success_path_returns_json_serializable_status_dict(monkeypatch):
    _patch_engine(monkeypatch, _make_result(False))
    out = _invoke(_registry(), {"bbox": "138.6,35.2,138.9,35.5"})
    # 关键断言 1：不含错误；2：np 数组外的部分 JSON 可序列化（array 由 dispatch 提取）
    assert "error" not in out
    assert out.get("status") == "ok"
    raster = out.get("raster_source") or {}
    assert isinstance(raster.get("array"), np.ndarray)
    assert raster.get("bounds") == [138.6, 35.2, 138.9, 35.5]
    serializable = {k: v for k, v in out.items() if k != "raster_source"}
    json.dumps(serializable)  # 不抛即过


def test_engine_error_path_returns_honest_error_dict(monkeypatch):
    _patch_engine(monkeypatch, _make_result(True))
    out = _invoke(_registry(), {"bbox": "138.6,35.2,138.9,35.5"})
    json.dumps(out)
    assert "error" in out
    assert "无高程数据" in out["error"]
    assert out.get("correction_hint") == "检查 bbox"
