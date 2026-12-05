"""Cube live-window REST schemas（GOAL-20261129-05, ADR-0312）。

有界请求模型 —— 预算上限与既有 ``LabeledWindowRequest`` 同源收紧：
视口是高频面（pan/zoom），单请求默认 1M cells（既有窗口读 8M 闸仍为
服务层上界；本 schema 默认更紧，客户端分片取数）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class CubeViewportDescribeRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    ref: str = Field(min_length=1, max_length=256)


class CubeViewportDecimate(BaseModel):
    """声明式降采样（绝不静默 —— 回执永远带 decimated 证据）。"""

    method: str = Field(pattern="^(nearest|mean)$")
    out_size: int = Field(ge=16, le=2048)
    assume_continuous: bool = False


class CubeViewportOpenRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    ref: str = Field(min_length=1, max_length=256)
    # 请求 bbox（bbox_crs 坐标系；[minx, miny, maxx, maxy]）。
    bbox: List[float] = Field(min_items=4, max_items=4)
    bbox_crs: str = Field(default="EPSG:4326", max_length=64)
    # 时相选择器（标签精确匹配或索引区间；互斥）。
    time_labels: Optional[List[str]] = Field(default=None, max_items=64)
    time_index_range: Optional[List[int]] = Field(default=None, min_items=2, max_items=2)
    variables: Optional[List[str]] = Field(default=None, max_items=16)
    decimate: Optional[CubeViewportDecimate] = None
    max_cells: int = Field(default=1_000_000, ge=1, le=8_000_000)
    use_cache: bool = True
    extra: Optional[Dict[str, Any]] = Field(default=None, max_length=8)


class CubeCompareRequest(BaseModel):
    """跨时相定量比较（源分辨率；typed 对齐/单位/除零契约）。"""

    session_id: str = Field(min_length=1, max_length=128)
    ref: str = Field(min_length=1, max_length=256)
    time_a: str = Field(min_length=1, max_length=64)
    time_b: str = Field(min_length=1, max_length=64)
    bbox: List[float] = Field(min_items=4, max_items=4)
    bbox_crs: str = Field(default="EPSG:4326", max_length=64)
    variables: Optional[List[str]] = Field(default=None, max_items=4)
    operation: str = Field(default="difference", pattern="^(difference|relative_change|ratio)$")
    assume_compatible: bool = False
    max_cells: int = Field(default=1_000_000, ge=1, le=8_000_000)
    ref_b: Optional[str] = Field(default=None, max_length=256)


class CubeSeriesRequest(BaseModel):
    """锚点全时相序列（源像元最近邻；缺步 null）。"""

    session_id: str = Field(min_length=1, max_length=128)
    ref: str = Field(min_length=1, max_length=256)
    lon: float
    lat: float
    crs: str = Field(default="EPSG:4326", max_length=64)
    variables: Optional[List[str]] = Field(default=None, max_items=4)


class CubeFreezeRequest(BaseModel):
    """比较成果冻结：物化 numeric_raster ref + MapSpec 表达层（单事务）。"""

    session_id: str = Field(min_length=1, max_length=128)
    ref: str = Field(min_length=1, max_length=256)
    time_a: str = Field(min_length=1, max_length=64)
    time_b: str = Field(min_length=1, max_length=64)
    bbox: List[float] = Field(min_items=4, max_items=4)
    bbox_crs: str = Field(default="EPSG:4326", max_length=64)
    variables: Optional[List[str]] = Field(default=None, max_items=4)
    operation: str = Field(default="difference", pattern="^(difference|relative_change|ratio)$")
    assume_compatible: bool = False
    max_cells: int = Field(default=1_000_000, ge=1, le=8_000_000)
    layer_id: Optional[str] = Field(default=None, max_length=128)
    expected_revision: Optional[int] = Field(default=None, ge=0)
    mutation_id: Optional[str] = Field(default=None, max_length=128)
    colormap: str = Field(default="viridis", max_length=64)

class CubeViewportOpenReceipt(BaseModel):
    """POST /open 回执镜像（cube_json_response 原样 JSON 化；无信封）。

    data 为 ``{变量名: 嵌套 list}``（ndarray tolist），结构化载荷保持
    Dict[str, Any] 宽形态以保字节稳定。
    """

    model_config = ConfigDict(extra="allow")

    success: bool
    ref: str
    cube_schema_version: str
    labeled: Dict[str, Any] = Field(default_factory=dict)
    request: Dict[str, Any] = Field(default_factory=dict)
    grid: Dict[str, Any] = Field(default_factory=dict)
    variables: Dict[str, Any] = Field(default_factory=dict)
    selection: Dict[str, Any] = Field(default_factory=dict)
    warnings: List[Any] = Field(default_factory=list)
    cache: Dict[str, Any] = Field(default_factory=dict)
    data: Dict[str, Any] = Field(default_factory=dict)


class CubeCompareReceipt(BaseModel):
    """POST /compare 回执镜像（同上；时序对比算子回执）。"""

    model_config = ConfigDict(extra="allow")

    success: bool
    ref: str
    operation: str = ""
    request: Dict[str, Any] = Field(default_factory=dict)
    grid: Dict[str, Any] = Field(default_factory=dict)
    variables: Dict[str, Any] = Field(default_factory=dict)
    selection: Dict[str, Any] = Field(default_factory=dict)
    warnings: List[Any] = Field(default_factory=list)
    data: Dict[str, Any] = Field(default_factory=dict)


__all__ = [
    "CubeViewportOpenRequest",
    "CubeCompareRequest",
    "CubeViewportOpenReceipt",
    "CubeCompareReceipt",
]
