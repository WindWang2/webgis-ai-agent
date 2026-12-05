"""lakehouse schema 列表约束等价性（WP5，2026-12-04 pydantic 弃用告警归零）。

``app/schemas/lakehouse_schema.py`` 的 ``min_items``/``max_items`` 已按
pydantic v2 迁移指南改为 ``min_length``/``max_length``（PydanticDeprecated
Since20，contract 车道告警面）。本测试钉住语义等价：空列表 / 超限列表
仍被拒绝、合法列表仍放行 —— 只换参数名，不换校验语义。
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas.lakehouse_schema import (
    CubeBuildRequest,
    CubeRevisionRequest,
    CubeRevisionUpdate,
    CubeTimeSource,
    CubeWindowRequest,
    VectorScanRequest,
)


def _scan_payload(bbox: list[float]) -> dict:
    return {"session_id": "s1", "ref": "ref:x", "bbox": bbox}


def test_vector_scan_bbox_length_bounds_equivalent():
    VectorScanRequest(**_scan_payload([0.0, 0.0, 1.0, 1.0]))  # 合法 4 元放行
    with pytest.raises(ValidationError):
        VectorScanRequest(**_scan_payload([]))  # 空 → 拒
    with pytest.raises(ValidationError):
        VectorScanRequest(**_scan_payload([0.0, 0.0, 1.0]))  # 3 元 → 拒
    with pytest.raises(ValidationError):
        VectorScanRequest(**_scan_payload([0.0] * 5))  # 5 元 → 拒


def test_cube_build_time_sources_bounds_equivalent():
    src = {"time": "2026-01-01", "source": "ref:fabric-parquet/a"}
    CubeBuildRequest(session_id="s1", time_sources=[src])  # 1 条放行
    with pytest.raises(ValidationError):
        CubeBuildRequest(session_id="s1", time_sources=[])  # 空 → 拒
    with pytest.raises(ValidationError):
        CubeBuildRequest(session_id="s1", time_sources=[src] * 513)  # 512 上限外 → 拒
    ok = CubeBuildRequest(session_id="s1", time_sources=[src] * 512)  # 上限内放行
    assert len(ok.time_sources) == 512


def test_cube_window_optional_pair_bounds_equivalent():
    base = {"session_id": "s1", "ref": "ref:x"}
    CubeWindowRequest(**base)  # 全缺省放行（None 不受约束）
    CubeWindowRequest(**base, time=[0, 1], y=[2, 3], x=[4, 5])  # 二元组放行
    with pytest.raises(ValidationError):
        CubeWindowRequest(**base, time=[0])  # 单元 → 拒
    with pytest.raises(ValidationError):
        CubeWindowRequest(**base, x=[0, 1, 2])  # 三元 → 拒
    with pytest.raises(ValidationError):
        CubeWindowRequest(**base, y=[])  # 空 → 拒


def test_cube_revision_updates_bounds_equivalent():
    upd = CubeRevisionUpdate(band="b1", time_index=0, source="ref:f/a")
    payload = {"session_id": "s1", "ref": "ref:x", "updates": [upd]}
    CubeRevisionRequest(**payload)  # 1 条放行
    with pytest.raises(ValidationError):
        CubeRevisionRequest(**{**payload, "updates": []})  # 空 → 拒
    with pytest.raises(ValidationError):
        CubeRevisionRequest(**{**payload, "updates": [upd] * 65})  # 64 上限外 → 拒


def test_no_pydantic_deprecated_items_kwargs_remain():
    """源文件不再出现 min_items/max_items（弃用告警归零的静态面）。"""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "app" / "schemas" / "lakehouse_schema.py").read_text(encoding="utf-8")
    assert "min_items" not in src and "max_items" not in src


def test_time_source_field_constraints_unchanged():
    """非列表字段的既有约束不受迁移影响（抽查）。"""
    with pytest.raises(ValidationError):
        CubeTimeSource(time="", source="ref:a")  # min_length=1 语义保持
    with pytest.raises(ValidationError):
        CubeTimeSource(time="t", source="ref:" + "x" * 1024)  # max_length=1024 保持
    ok = CubeTimeSource(time="t", source="ref:" + "x" * 1020)  # 恰 1024 上限放行
    assert ok.source.startswith("ref:")
