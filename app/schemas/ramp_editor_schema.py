"""色带与分级编辑器 schema（ADR-0346 WP3）—— classify / validate /
preview / templates 四面的请求响应模型。

边界纪律：值序列有界（防 OOM）；色带词表/分级数域与
``cartography_ramp_editor`` 服务闭集合一致；模板归属三元组
（project_id/session_id/owner_token）与服务面同纪律。
"""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, StrictStr

from app.services.cartography_ramp_editor.classify import (
    MAX_CLASSES,
    MIN_CLASSES,
)


class ClassifyRequest(BaseModel):
    """分级计算：值序列 + 方法 + 分级数（manual 另附 breaks）。"""

    values: List[float] = Field(default_factory=list, max_length=100_000)
    method: StrictStr = Field(min_length=1, max_length=32)
    k: int = Field(ge=MIN_CLASSES, le=MAX_CLASSES)
    manual_breaks: Optional[List[float]] = Field(
        default=None, max_length=MAX_CLASSES + 1)


class ClassificationResultModel(BaseModel):
    """分级结果：breaks + 各级计数 + 空级/越界/降采样披露。"""

    method: str
    k: int
    k_effective: int
    breaks: List[float]
    counts: List[int]
    empty_classes: List[int]
    finite_total: int
    out_of_range: int
    disclosures: List[str]


class ClassifyResponse(BaseModel):
    success: bool = True
    result: ClassificationResultModel


class RampIssueModel(BaseModel):
    """校验问题条目（error/warning 统一形状；code 闭词表）。"""

    code: str
    message: str
    index: Optional[int] = None
    min_delta_e: Optional[float] = None


class RampValidationModel(BaseModel):
    """色带校验面：valid=False 不抛错（错误列表是一等响应体）。"""

    valid: bool
    source: str
    palette: Optional[str] = None
    kind: str = "sequential"
    colorblind_safe: bool = False
    class_count: int
    colors: List[str] = Field(default_factory=list)
    interpolation: str = "none"
    errors: List[RampIssueModel] = Field(default_factory=list)
    warnings: List[RampIssueModel] = Field(default_factory=list)


class ValidateRequest(BaseModel):
    """色带校验：目录名或自定义色带恰给其一；分级数由 breaks/k 推导。"""

    palette: Optional[StrictStr] = Field(default=None, max_length=32)
    custom_colors: Optional[List[StrictStr]] = Field(
        default=None, min_length=2, max_length=17)
    k: Optional[int] = Field(default=None, ge=2, le=17)
    breaks: Optional[List[float]] = Field(
        default=None, min_length=2, max_length=17)


class ValidateResponse(BaseModel):
    success: bool = True
    validation: RampValidationModel


class PreviewRequest(BaseModel):
    """预览：layer 表达（field + breaks + 色带）+ 可选候选 MapSpec 文档。

    候选文档在场 → 经既有 MapSpec 解析 + SVG 编译链产出预览产物引用
    （零突变：候选文档不落会话存储）；缺席 → 仅图例投影（诚实披露
    compile 未执行）。"""

    layer_id: StrictStr = Field(min_length=1, max_length=128)
    field: StrictStr = Field(min_length=1, max_length=64)
    breaks: List[float] = Field(min_length=2, max_length=17)
    palette: Optional[StrictStr] = Field(default=None, max_length=32)
    custom_colors: Optional[List[StrictStr]] = Field(
        default=None, min_length=2, max_length=17)
    mapspec: Optional[Dict[str, Any]] = None
    width: int = Field(default=480, ge=160, le=1600)
    height: int = Field(default=320, ge=120, le=1600)


class RampEditorPreviewResponse(BaseModel):
    success: bool = True
    legend_spec: Dict[str, Any] = Field(default_factory=dict)
    colors: List[str] = Field(default_factory=list)
    validation: RampValidationModel
    preview: Dict[str, Any] = Field(default_factory=dict)
    zero_mutation: bool = True


class RampTemplateModel(BaseModel):
    """制图样式模板（色带 + 分级 + 断点一组一模板）。"""

    id: str
    name: str
    method: str
    class_count: int
    palette_name: Optional[str] = None
    custom_colors: Optional[List[str]] = None
    breaks: List[float]
    created_by: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""


class RampTemplateListResponse(BaseModel):
    success: bool = True
    templates: List[RampTemplateModel] = Field(default_factory=list)


class RampTemplateCreateRequest(BaseModel):
    """保存模板：色带（目录名或自定义色带）+ 分级方法 + breaks。"""

    name: StrictStr = Field(min_length=1, max_length=120)
    method: StrictStr = Field(min_length=1, max_length=32)
    breaks: List[float] = Field(min_length=2, max_length=17)
    palette: Optional[StrictStr] = Field(default=None, max_length=32)
    custom_colors: Optional[List[StrictStr]] = Field(
        default=None, min_length=2, max_length=17)


class RampTemplateCreateResponse(BaseModel):
    success: bool = True
    template: RampTemplateModel


class RampCatalogResponse(BaseModel):
    """内置色带目录（分族 + 色盲安全 + 颜色样例）。"""

    success: bool = True
    catalog: Dict[str, Any] = Field(default_factory=dict)
