"""地图制图/导出子系统契约模型（V9 契约基石，ADR-0138）。

从 `app/api/routes/map.py` 内联迁出；路由文件只 import。
二进制下发端点（GET /export/download/{filename}）不走 response_model，
理由见 tests/unit/api_contract/_contract_util.py EXCLUSIONS。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class AtlasRequestPolicy(BaseModel):
    """C14：atlas 分页策略（POST /export/vector-pdf 可选 ``atlas`` 字段）。

    drivers 封闭词表：frames（spec 显式多帧即页）/ category（属性去重值
    分页）/ feature（要素切片分页）。页数诚实封顶（≤20，超出截断并披露
    ``atlas_truncated``）；category 必填 ``categoryProperty``；category/
    feature 需要 spec 携带内联 geojson 源（服务端 typed 拒绝缺失面）。
    """

    model_config = ConfigDict(
        # review P3：拼错键（如 atlasTtle）→ 422 显式拒绝，不静默吞键
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "driver": "category",
                    "layerId": "zones",
                    "categoryProperty": "zone",
                    "pageBudget": 12,
                    "includeCover": True,
                    "atlasTitle": "流域图册",
                }
            ]
        }
    )

    driver: str = Field(default="frames")
    """frames | category | feature | product（G15 同页多画幅；非法值 → 400
    atlas_policy_invalid）。product 需要 MapSpec 已绑定启用的 frame_product。"""
    layerId: Optional[str] = Field(default=None, max_length=120)
    """类别/特征驱动目标图层 id；缺省自动定位首个内联 geojson 图层。"""
    categoryProperty: Optional[str] = Field(default=None, max_length=120)
    """category 驱动必填：要素属性名。"""
    featuresPerPage: Optional[int] = Field(default=None, ge=1, le=500)
    """feature 驱动：每页要素块大小（缺省 50）。"""
    pageBudget: Optional[int] = Field(default=None, ge=1, le=20)
    """页数预算（缺省/上限 20 = MAX_ATLAS_PAGES）。"""
    includeCover: bool = False
    """封面/目录页（确定性文本页，前置）。"""
    atlasTitle: Optional[str] = Field(default=None, max_length=160)


class VectorPdfRequest(BaseModel):
    """POST /export/vector-pdf 请求体（V6，ADR-0120 W8：publication 矢量 PDF）。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "mapspec": {"version": 2, "components": []},
                    "title": "流域专题图",
                    "target_dpi": 300,
                }
            ]
        }
    )

    mapspec: dict
    title: Optional[str] = None
    """PDF 文档元数据标题（图面标题由 spec 标题组件驱动 —— user-wins）。"""
    target_dpi: Optional[int] = None
    """渲染 DPI（V7 可选；72-600，越界钳制，生效值随响应披露；缺省 300
    = 既有输出不变）。"""
    session_id: Optional[str] = None
    """ADR-0211：导出血缘/回执记录目标会话（可选）。**绝不参与 ref 载体源
    水合** —— 源内联安全决策不变；会话属主校验失败 → 仅跳过 lineage。"""
    atlas: Optional[AtlasRequestPolicy] = None
    """C14：atlas 多页分页策略（可选；缺省 = 既有单页/显式多帧行为不变）。"""
    page_profile: Optional[str] = Field(default=None, max_length=32)
    """显式出版纸型（如 a4_landscape）。缺省不跑约束求解，PDF 字节不变。"""

    # 安全决策（R2-M3/M8）：不提供 sessionId 水合 —— ref 载体源由调用方
    # 内联后提交（前端 exporter 内存中已持有数据）；未内联 → 400 typed 拒绝。


class MixedMapExportRequest(BaseModel):
    """POST /export/mixed 请求体（G26：矢量+数值栅格混合地图统一导出）。

    从**会话权威 MapSpec** 冻结修订导出（不是调用方载荷）——栅格 ref 的
    owner 校验在服务端解析层执行；`expected_revision` 可选 CAS 基线。
    """

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "session_id": "sess-123",
                    "format": "pdf",
                    "expected_revision": 7,
                    "partial_policy": "blocking",
                    "target_dpi": 300,
                }
            ]
        }
    )

    session_id: str = Field(min_length=1, max_length=128)
    format: str = Field(pattern="^(png|svg|pdf)$")
    expected_revision: Optional[int] = Field(default=None, ge=0)
    """CAS 基线（可选）：冻结时修订不符 → 409（不混两个修订）。"""
    partial_policy: str = Field(default="blocking", pattern="^(blocking|allow_partial)$")
    """blocking（默认）：会遗漏图层时 typed 拒绝；allow_partial：显式选择并
    携带完整 omitted_layers 清单（请求「完整地图」不能带遗漏还报 complete）。"""
    target_dpi: Optional[int] = None
    """PDF 渲染 DPI（72-600 钳制；生效值随 manifest 披露；缺省 300）。"""
    title: Optional[str] = Field(default=None, max_length=200)


class GeoJSONExportRequest(BaseModel):
    """POST /export/geojson 请求体。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "geojson": {
                        "type": "FeatureCollection",
                        "features": [],
                    },
                    "filename": "aoi_export",
                }
            ]
        }
    )

    geojson: Any
    filename: str = "export"


class ExportLineageInfo(BaseModel):
    """ADR-0211：导出血缘记录摘要（additive；缺席 = 未记录，如无 session）。

    F14 增补：``degradation_codes`` / ``component_coverage`` 回带结构化降级
    （词表码摘要 + 组件覆盖回执）；exclude_none 约定下缺席 = 未记录。"""

    ref: str
    artifact_recorded: bool = False
    receipt_recorded: bool = False
    format: str = ""
    degradation_codes: Optional[List[str]] = None
    component_coverage: Optional[Dict[str, Any]] = None


class MapExportResponse(BaseModel):
    """POST /export 返回（Canvas 合成图持久化结果）。"""

    model_config = ConfigDict(
        extra="allow",
        json_schema_extra={
            "examples": [
                {
                    "success": True,
                    "filename": "map_export_1757548800_ab12cd34ef56.png",
                    "url": "/api/v1/export/download/map_export_1757548800_ab12cd34ef56.png",
                    "message": "地图制品已成功保存",
                }
            ]
        },
    )

    success: bool
    filename: str
    url: str
    message: str
    render_diagnostics: Optional[dict[str, Any]] = None
    lineage: Optional[ExportLineageInfo] = None
    """ADR-0211：导出成品血缘（ref:export/*）与回执落章摘要。"""


class ExportDiagnosticsResponse(BaseModel):
    """GET /export/diagnostics/{filename} 返回（sidecar 内容透传）。"""

    model_config = ConfigDict(extra="allow")

    success: bool
    filename: str
    diagnostics: Optional[list[Any]] = None


class VectorPdfExportResponse(BaseModel):
    """POST /export/vector-pdf 返回。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "success": True,
                    "filename": "map_vector_1757548800_ab12cd34ef56.pdf",
                    "url": "/api/v1/export/download/map_vector_1757548800_ab12cd34ef56.pdf",
                    "format": "pdf",
                    "vector": True,
                    "pages": 1,
                    "frames_rendered": 1,
                    "frames_skipped": 0,
                    "target_dpi": 300,
                    "render_diagnostics": [],
                    "schema_disclosures": [],
                    "message": "矢量 PDF 已生成（文本可选中检索）",
                }
            ]
        }
    )

    success: bool
    filename: str
    url: str
    format: str
    vector: bool
    pages: int
    frames_rendered: int
    frames_skipped: int
    target_dpi: Optional[int] = None
    render_diagnostics: Optional[list[Any]] = None
    schema_disclosures: Optional[list[Any]] = None
    message: str
    lineage: Optional[ExportLineageInfo] = None
    """ADR-0211：导出成品血缘（ref:export/*）与回执落章摘要（additive）。"""
    layout_version: Optional[str] = None
    """C14：PublicationIR 版本（页面版面单一模型；回执可追溯面）。"""
    spec_fingerprint: Optional[str] = None
    """C14：导出载荷结构指纹（有界投影；与 lineage metadata 同源）。"""
    atlas: bool = False
    """C14：是否 atlas 多页导出。"""
    atlas_pages: Optional[List[Dict[str, Any]]] = None
    """C14：atlas 页摘要（page_id/title/page_number/cover/bounds；有界）。"""
    constraint_layout: Optional[Dict[str, Any]] = None
    """显式 page_profile 才为 evaluated；缺省 not_evaluated，不代表出版级成功。"""
    readiness_disclosure: Optional[Dict[str, Any]] = None
    """GOAL-20261201-02：出版就绪披露（publication-readiness.v1；
    fresh/stale/partial/not_evaluated —— stale 源不静默出版）。"""


class PdfExportResponse(BaseModel):
    """POST /export/pdf 返回（reportlab 栅格 PDF）。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "success": True,
                    "filename": "map_export_1757548800_ab12cd34ef56.pdf",
                    "url": "/api/v1/export/download/map_export_1757548800_ab12cd34ef56.pdf",
                    "format": "pdf",
                    "message": "专题底图 PDF 已成功生成",
                }
            ]
        }
    )

    success: bool
    filename: str
    url: str
    format: str
    message: str


class GeoJSONExportResponse(BaseModel):
    """POST /export/geojson 返回。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "filename": "aoi_export_ab12cd34ef56.geojson",
                    "url": "/api/v1/export/download/aoi_export_ab12cd34ef56.geojson",
                    "format": "geojson",
                    "message": "GeoJSON 导出成功 (2048 bytes)",
                }
            ]
        }
    )

    filename: str = Field(...)
    url: str
    format: str
    message: str


class MixedMapExportResponse(BaseModel):
    """POST /export/mixed 返回（G26：矢量+数值栅格统一编译交付回执）。

    逐字段镜像 ``export_map_as_mixed`` 的运行时形状；manifest 派生子文档
    （raster_layers/renderer/diagnostics）以 Dict/List 透传。extra="allow"：
    未知字段原样透传，保证挂模前后响应体逐字节一致。
    """

    model_config = ConfigDict(extra="allow")

    success: bool
    filename: str
    url: str
    manifest_url: str
    format: str
    media_type: str
    bytes: int
    mapspec_revision: Optional[int] = None
    partial: bool = False
    omitted_layers: List[Any] = Field(default_factory=list)
    raster_layers: List[Dict[str, Any]] = Field(default_factory=list)
    renderer: Dict[str, Any] = Field(default_factory=dict)
    checksum: Optional[str] = None
    render_diagnostics: List[Any] = Field(default_factory=list)
    message: str
