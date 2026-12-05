"""发布 API 请求模型（04 线·交互式只读地图发布）。"""
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class PublicationPreviewRequest(BaseModel):
    """发布预览（纯规划；无公开副作用）。"""

    session_id: str = Field(min_length=8, max_length=128)
    selected_layer_ids: Optional[List[str]] = None
    field_whitelists: Optional[Dict[str, List[str]]] = None


class PublicationCreateRequest(PublicationPreviewRequest):
    """创建发布草稿（private；无链接签发）。"""

    title: str = Field(default="", max_length=300)
    purpose: str = Field(default="", max_length=600)
    attribution: str = Field(default="", max_length=300)
    license: str = Field(default="", max_length=120)
    missing_values_note: str = Field(default="", max_length=300)
    alt_text: str = Field(default="", max_length=400)
    palette: str = Field(default="", max_length=60)
    base_publication_id: Optional[str] = Field(default=None, max_length=64)


class PublicationPublishRequest(BaseModel):
    """发布（显式确认；confirm=false → typed 400）。"""

    confirm: bool = False


class PublicationLinkRequest(BaseModel):
    """签发可撤销只读链接。"""

    ttl_days: Optional[int] = Field(default=None, ge=1, le=30)




class GeoJSONFeatureCollectionResponse(BaseModel):
    """读者图层取数（GET .../layers/{layer_id}/data）的裸 GeoJSON FC 投影。

    端点直接返回定制 ``Response``（sha256 ETag + 304 语义）——
    response_model 仅进 OpenAPI，不参与序列化（字节零风险）。
    """

    model_config = ConfigDict(extra="allow")

    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: List[Dict[str, Any]] = Field(default_factory=list)
    bbox: Optional[List[float]] = None


__all__ = [
    "PublicationPreviewRequest",
    "PublicationCreateRequest",
    "PublicationPublishRequest",
    "PublicationLinkRequest",
    "GeoJSONFeatureCollectionResponse",
]
