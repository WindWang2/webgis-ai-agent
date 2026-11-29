"""空间查询视图 HTTP 契约（GOAL-20261129-02 WP4b）。

请求体显式边界（min_length/max_length/有界 JSON）；响应模型逐字段镜像
服务层回执形状（selection_handles_schema 同款 extra="allow" 纪律：
路由以 TypedDict/有界投影构造响应，response_model 声明 OpenAPI 契约 +
挂模门禁，不改变运行时序列化）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class QueryViewPreviewRequest(BaseModel):
    """临时查询预览（零持久化）。definition 是 JSON 字符串（有界 32KB）。"""

    definition: str = Field(..., min_length=2, max_length=32_768)
    param_values: Optional[Dict[str, Any]] = Field(default=None)
    limit: int = Field(20, ge=1, le=200)
    cursor: Optional[str] = Field(None, max_length=512)


class QueryViewTemplateBuildRequest(BaseModel):
    source_ref: str = Field(..., min_length=4, max_length=255)
    kwargs: Optional[Dict[str, Any]] = Field(
        default=None, description="模板具名参数（字段/类别/时间界/距离等）")


class QueryViewInspectRequest(BaseModel):
    source_ref: str = Field(..., min_length=4, max_length=255)


class QueryViewSaveRequest(BaseModel):
    definition: str = Field(..., min_length=2, max_length=32_768)
    title: str = Field("", max_length=200)
    param_values: Optional[Dict[str, Any]] = Field(default=None)


class QueryViewUpdateRequest(BaseModel):
    expected_revision: int = Field(..., ge=1)
    definition: Optional[str] = Field(None, min_length=2, max_length=32_768)
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    param_values: Optional[Dict[str, Any]] = Field(default=None)


class QueryViewStatusRequest(BaseModel):
    expected_revision: int = Field(..., ge=1)
    status: str = Field(..., pattern="^(draft|archived)$")


class QueryViewPreviewDiffRequest(BaseModel):
    param_values: Optional[Dict[str, Any]] = Field(default=None)


class QueryViewMaterializeRequest(BaseModel):
    param_values: Optional[Dict[str, Any]] = Field(default=None)
    confirm_stale: bool = Field(
        False,
        description="源已前进时必须 true（UI 显式确认差异后）",
    )


class QueryViewApplyLayerRequest(BaseModel):
    expected_mapspec_revision: int = Field(
        ..., ge=1, description="user 突变 CAS 纪律：当前 MapSpec revision")
    legend_field: Optional[str] = Field(None, min_length=1, max_length=64)


class QueryViewResponse(BaseModel):
    """命名视图行投影（无定义体积膨胀；include_definition 时带）。"""

    model_config = ConfigDict(extra="allow")

    view_id: str
    title: str = ""
    status: str = "draft"
    revision: int = 1
    definition_digest: str = ""
    fingerprint: str = ""
    source_ref: str = ""
    source_revision: int = 1
    snapshot: Optional[Dict[str, Any]] = None
    snapshot_digest: Optional[str] = None
    preview: Optional[Dict[str, Any]] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class QueryViewListResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    views: List[Dict[str, Any]] = Field(default_factory=list)
    count: int = 0


class QueryViewOpResponse(BaseModel):
    """preview/preview_diff/materialize/apply 的统一有界回执面。"""

    model_config = ConfigDict(extra="allow")

    success: bool = False
    error: Optional[str] = None
    message: Optional[str] = None
    correction_hint: Optional[str] = None
