"""
Pydantic Schemas for Geospatial Data Fabric Contract
"""
import json
import time
from typing import Dict, Any, List, Optional, Union
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ConnectionProfile(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: Optional[str] = "profile_default"
    source_type: Optional[str] = "generic"
    provider_type: Optional[str] = "generic"
    name: Optional[str] = "default"
    url: Optional[str] = ""
    endpoint: Optional[str] = ""
    endpoint_url: Optional[str] = ""
    host: Optional[str] = None
    port: Optional[int] = None
    database: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    access_key: Optional[str] = None
    secret_key: Optional[str] = None
    region: Optional[str] = None
    credentials: Dict[str, Any] = Field(default_factory=dict)
    options: Dict[str, Any] = Field(default_factory=dict)
    allow_private: bool = False

    def model_post_init(self, __context: Any) -> None:
        eff_url = self.url or self.endpoint_url or self.endpoint or ""
        if not self.url:
            self.url = eff_url
        if not self.endpoint:
            self.endpoint = eff_url
        if not self.endpoint_url:
            self.endpoint_url = eff_url
        # 审计 C2 配套（V2）：只配 DSN 的 profile 必须把 DSN 解析进结构化
        # 字段——否则 adapter 只能拿到 None 并静默回退 localhost 空密码默认
        # 值，把配置错误伪装成连接失败/空数据。显式传入的结构化字段优先，
        # 绝不覆盖。
        if eff_url.startswith(("postgresql://", "postgres://")) and self.host is None:
            from urllib.parse import urlparse, unquote
            u = urlparse(eff_url)
            if u.hostname:
                self.host = u.hostname
                if self.port is None:
                    self.port = u.port or 5432
                db = u.path.lstrip("/")
                if db and not self.database:
                    self.database = db
                if u.username and not self.username:
                    self.username = unquote(u.username)
                if u.password is not None and not self.password:
                    self.password = unquote(u.password)


class CatalogItemModel(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str
    source_id: str = "src_1"
    name: str = ""
    title: str = ""
    geometry_type: str = "Polygon"
    feature_type: str = "vector"
    crs: str = "EPSG:4326"
    bbox: Optional[List[float]] = Field(default_factory=lambda: [-180.0, -90.0, 180.0, 90.0])
    tags: List[str] = Field(default_factory=list)


class DatasetDescriptor(BaseModel):
    """Dataset metadata contract (ADR-0094)。

    诚实默认（V2 / 审计 C2 修复）：``srs``/``crs``/``bbox``/``feature_count``
    默认 None = 未知，绝不伪造 EPSG:4326 / 全球 extent / 0 行。消费方必须
    将 None 渲染为 "unknown" 并在 planner 中按未知处理。
    """

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str
    source_type: str = "generic"
    source_id: Optional[str] = None
    title: Optional[str] = ""
    name: Optional[str] = ""
    description: Optional[str] = ""
    geometry_type: Optional[str] = "Unknown"
    feature_type: Optional[str] = "vector"
    data_type: Optional[str] = "vector"
    srs: Optional[str] = None
    crs: Optional[str] = None
    bbox: Optional[List[float]] = None
    feature_count: Optional[int] = None
    fields: List[Dict[str, Any]] = Field(default_factory=list)
    schema_fields: Dict[str, str] = Field(default_factory=dict)
    query_capabilities: List[str] = Field(default_factory=list)
    style_hints: Dict[str, Any] = Field(default_factory=dict)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @property
    def dataset_id(self) -> str:
        return self.id


class QuerySpec(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    bbox: Optional[List[float]] = None
    columns: Optional[List[str]] = None
    fields: Optional[List[str]] = None
    limit: int = 100
    offset: int = 0
    filter_expr: Optional[Dict[str, Any]] = None
    where: Optional[Union[str, Dict[str, Any]]] = None
    datetime_range: Optional[List[str]] = None
    zoom: Optional[int] = None
    tile_coords: Optional[Dict[str, int]] = None

    def model_post_init(self, __context: Any) -> None:
        if self.fields and not self.columns:
            self.columns = self.fields
        elif self.columns and not self.fields:
            self.fields = self.columns


class QueryResult(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    dataset_id: str
    query_spec: Optional[QuerySpec] = None
    features: List[Dict[str, Any]] = Field(default_factory=list)
    data: Any = None
    ref_id: Optional[str] = None
    total_count: Optional[int] = 0
    # ADR-0352 WP2（ADR-0343 §1 词表的 schema 落地）：默认值治理 —— 缺省
    # 语义是「未知」（None），绝不 0 占位；``0`` 只表示可证零命中。所有
    # 适配器路径必须显式赋值（构造点守卫测试强制），默认值仅为向后兼容
    # 的诚实未知，不再是「未赋值 = 0 命中」的谎报通道。
    total_matching: Optional[int] = None
    returned_count: int = 0
    truncated: bool = False
    is_pushed_down: bool = True
    payload_type: str = "geojson"
    execution_time_seconds: float = 0.0
    schema_info: Dict[str, Any] = Field(default_factory=dict)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    # ── V2 (ADR-0094) additive fields ─────────────────────────────────────
    next_cursor: Optional[str] = None
    has_more: bool = False
    # ADR-0352 WP1：cursor 分页截断披露原因码（如 cursor_unavailable）——
    # 「本端点不可继续翻页且数据未取全」时的机器可读原因；正常续页/末页为 None。
    truncation_reason: Optional[str] = None
    result_mode: Optional[str] = None       # descriptor|statistics|sample|features|materialize|vector_tile
    is_demo: bool = False
    # 分组聚合的组窗口完整性：``True`` = 源侧已证明取到全部组；
    # ``False`` = 组数超过页上限被截断（消费方必须失败或披露，
    # 不得把 ``len(data) == limit`` 当作完整）。``None`` = 非分组
    # 聚合/源不提供该事实（单组 COUNT 等无从截断）。
    group_window_complete: Optional[bool] = None


class CatalogFeaturesPageResponse(BaseModel):
    """目录条目小批 features 分页响应（W12 浏览半边）。

    ``next_cursor`` 为不透明 keyset 游标（adapter 生成）；``None`` 且
    ``has_more=False`` 表示该源不支持分页或已到末页 —— 诚实降级，绝不
    伪造游标。``fingerprint`` 供客户端检测翻页中途数据被 sync 改版。
    """

    success: bool = True
    dataset_id: str
    features: List[Dict[str, Any]] = Field(default_factory=list)
    returned_count: int = 0
    next_cursor: Optional[str] = None
    has_more: bool = False
    fingerprint: Optional[str] = None
    total_matching: Optional[int] = None
    truncated: bool = False
    # ADR-0352 WP1：cursor 分页截断披露原因码。不变量「has_more=True ⇒
    # next_cursor 非空」由 manager 层强制；适配器不能产游标 → has_more=False
    # + truncated=True + truncation_reason="cursor_unavailable"（诚实降级）。
    truncation_reason: Optional[str] = None


class DataFabricHealth(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    status: str = "healthy"
    source_type: Optional[str] = "generic"
    adapter: Optional[str] = ""
    latency_ms: float = 0.0
    message: Optional[str] = None
    reachable: bool = True
    auth_status: str = "ok"
    capability_status: str = "healthy"
    last_checked: float = Field(default_factory=time.time)
    details: Dict[str, Any] = Field(default_factory=dict)


# ── 路由契约模型（V9 契约基石，ADR-0138）────────────────────────────────
# 请求模型从 app/api/routes/data_fabric.py 内联迁出；响应对应
# data_fabric 服务投影 —— 开放对象（extra="allow"）+ 锚定键。

#: options 自由结构（适配器协议配置，落 connection_profile JSON 列）的
#: 序列化字节帽 —— 与 chat_schema 画布 meta 8KB 帽同纪律（#1648）：拒绝式，
#: 不静默截断。连接配置语义上远小于此限，超限即滥用。
_MAX_OPTIONS_BYTES = 64 * 1024


class CreateDataSourceRequest(BaseModel):
    """POST /data-fabric/sources 请求体。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "name": "城市 poi 库",
                    "source_type": "postgis",
                    "endpoint_url": "postgresql://host/db",
                    "options": {},
                }
            ]
        }
    )

    name: str = Field(..., max_length=255, description="Data source display name")
    source_type: str = Field(
        ...,
        max_length=64,
        description="Source adapter type (postgis, ogc_api, wfs, wms, wmts, arcgis)",
    )
    endpoint_url: str = Field(
        ..., max_length=2048, description="Endpoint URL or database connection string"
    )
    options: Dict[str, Any] = Field(
        default_factory=dict, description="Additional protocol options"
    )

    @model_validator(mode="after")
    def _cap_options_size(self) -> "CreateDataSourceRequest":
        # #1648：options 为调用方可控自由结构，64KB 序列化帽（落库前拒绝）。
        # 孤立代理字符（\ud800 类）无法 UTF-8 编码，同样在此拒绝 —— 该类
        # 载荷本就不能进 JSONB 列（UnicodeEncodeError 是 ValueError 子类，
        # pydantic 收敛为 422，不会 500）。
        blob = json.dumps(self.options, ensure_ascii=False, default=str).encode("utf-8")
        if len(blob) > _MAX_OPTIONS_BYTES:
            raise ValueError(f"options exceeds {_MAX_OPTIONS_BYTES} bytes")
        return self


class MaterializeRequest(BaseModel):
    """POST /data-fabric/materialize 请求体。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "session_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
                    "catalog_item_id": "cat-1",
                    "query_spec": None,
                }
            ]
        }
    )

    session_id: str = Field(..., max_length=128, description="Session identifier UUID")
    catalog_item_id: str = Field(..., max_length=128, description="Catalog item identifier")
    query_spec: Optional[QuerySpec] = Field(
        None, description="Optional query pushdown specification"
    )


class _Open(BaseModel):
    model_config = ConfigDict(extra="allow")


class SourceCreateResponse(_Open):
    """POST /data-fabric/sources 响应。"""

    success: Optional[bool] = None
    data_source: Optional[Dict[str, Any]] = None


class SourceListResponse(_Open):
    """GET /data-fabric/sources 响应。"""

    sources: List[Dict[str, Any]] = []


class SourceDetailResponse(_Open):
    """GET /data-fabric/sources/{source_id} 响应。"""

    id: Optional[str] = None
    name: Optional[str] = None
    source_type: Optional[str] = None
    status: Optional[str] = None


class SourceDeleteResponse(_Open):
    """DELETE /data-fabric/sources/{source_id} 响应。"""

    success: Optional[bool] = None
    message: Optional[str] = None


class SourceProbeResponse(_Open):
    """POST /data-fabric/sources/{source_id}/probe 响应。"""


class SourceSyncResponse(_Open):
    """POST /data-fabric/sources/{source_id}/sync 响应。"""


class CatalogListResponse(_Open):
    """GET /data-fabric/catalog 响应。"""


class CatalogItemResponse(_Open):
    """GET /data-fabric/catalog/{item_id} 响应。"""


class CatalogDescriptorResponse(_Open):
    """GET /data-fabric/catalog/{item_id}/descriptor 响应。"""


class CatalogPreviewResponse(_Open):
    """GET /data-fabric/catalog/{item_id}/preview 响应（有界预览载荷）。"""


class CatalogExplainResponse(_Open):
    """POST /data-fabric/catalog/{item_id}/explain 响应（查询计划解释）。"""


class CatalogQueryResponse(_Open):
    """POST /data-fabric/catalog/{item_id}/query 响应（下推查询结果）。"""


class MaterializeResponse(_Open):
    """POST /data-fabric/materialize 响应。"""
