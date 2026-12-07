"""G34 — 纸面版式作者模型（``print_layout.v1``）。

单一权威承载位 = ``MapSpec.layout.print_layout``（additive）。本模块只定义
**作者决定**（毫米纸面几何、受控字体、文本框、图例排版、模板、页册策划），
不定义第二套 MapSpec store / undo 栈 / frame 系统 / 证据库。

设计纪律（ADR-0290）：

* 关闭词表 + ``extra="forbid"``：未知字段/未知版本/未知 kind 一律拒绝，
  不把旧文档静默解释成新语义。
* 长度/数量/数值全部有界；组件上限沿用 C2 的 32，页上限沿用 atlas 既有帽。
* ``PrintComponent.id`` 复用 ``MapSpecComponent.id``；``PrintPage.page_id``
  复用 ``AtlasPageBinding.page_id``；``locked`` 只是
  ``mapspec.workbench.lockedComponentIds`` 的**只读投影**，不是第二锁位。
* 旧 spec 无 ``layout.print_layout`` → 所有既有导出路径与字节完全不变。

单位：纸张/框 = 毫米；字号/行距/字距 = pt；IR/浏览器设计面 = 逻辑 px
（``PX_PER_MM = 4``）；SVG viewBox / 采样 px = DPI 派生。换算单一事实在
``app/services/print_layout_authoring/units.py``（本模块不重复定义）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ── 版本与预算 ────────────────────────────────────────────────────────────

PRINT_LAYOUT_SCHEMA_VERSION = "print_layout.v1"
PRINT_RENDER_PATH = "publication_ir_svg_v1"

#: C2 LayoutIR v2 的组件帽（layout_description.validate_layout_ir: components ≤32）。
MAX_PRINT_COMPONENTS = 32
#: 与 publication_ir.MAX_PAGE_MM / atlas MAX_ATLAS_PAGES 同源；不抬高旧上限。
MAX_PAGE_MM = 1200.0
MAX_ATLAS_PAGES = 20
MAX_TEMPLATES = 8
MAX_TEXT_BYTES = 2048
MAX_TEMPLATE_BYTES = 16 * 1024
MAX_OVERRIDES_PER_PAGE = 32
MAX_SAFE_AREA_MM = 60.0
MAX_FONT_SIZE_PT = 96.0
MIN_FONT_SIZE_PT = 4.0
MAX_LEGEND_COLUMNS = 4
MAX_LEGEND_ENTRIES = 256
MAX_Z = 31

# 关闭词表：仅列部署中真实可加载、允许被引擎加载的字体资源 id。
# 真实文件/字形/weight 由 fonts.py 在运行时核验；缺席一律如实 unavailable。
FONT_IDS = Literal[
    "noto-sans-sc-embedded",   # vendored NotoSansSC-Regular-subset.ttf + @font-face
    "noto-sans-cjk-sc",        # 系统 Noto Sans CJK SC Regular
    "noto-serif-cjk-sc",       # 系统 Noto Serif CJK SC Regular
    "dejavu-sans",             # 系统 DejaVu Sans（拉丁基线）
]

COMPONENT_KINDS = Literal[
    "title", "subtitle", "legend", "scale_bar", "north_arrow",
    "attribution", "disclosure", "map_slot", "text_block",
    "page_number", "toc", "group",
    # G47 additive：受控示意图组件（Dorling 圆面积 cartogram 的纸面消费面）。
    # 场景是**冻结的示意坐标**，不是地理图层；渲染只走本域 adapter。
    "diagram",
]

TEXT_BINDINGS = Literal[
    "page_title", "page_number", "page_count", "data_time",
    "unit", "source_attribution", "map_title", "map_subtitle",
]

OVERFLOW_POLICIES = Literal["wrap", "expand", "continue", "block"]
WRAP_MODES = Literal["word", "char", "none"]
ALIGN_MODES = Literal["left", "center", "right"]
FONT_WEIGHTS = Literal["normal", "bold"]
FONT_STYLES = Literal["normal", "italic"]
MAP_FIT_MODES = Literal["contain", "crop"]
LEGEND_CONTINUATIONS = Literal["expand", "continue", "block"]
PAPER_PROFILES = Literal[
    "a4_portrait", "a4_landscape", "a3_portrait", "a3_landscape",
    "a2_landscape", "a1_landscape", "a0_landscape", "custom",
]


class _Closed(BaseModel):
    """关闭词表基类：未知键即拒绝（作者模型不接受「以后再说」的字段）。"""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)


def _finite(v: float) -> bool:
    import math

    return isinstance(v, (int, float)) and math.isfinite(float(v))


# ── 纸张 / 组件几何 ────────────────────────────────────────────────────────


class PrintPaperSpec(_Closed):
    """纸张毫米尺寸。profile 词表复用 publication_ir.PAGE_PROFILES。"""

    profile: PAPER_PROFILES = "a4_landscape"
    width_mm: float = Field(gt=10.0, le=MAX_PAGE_MM)
    height_mm: float = Field(gt=10.0, le=MAX_PAGE_MM)
    orientation: Literal["landscape", "portrait"] = "landscape"

    @model_validator(mode="after")
    def _profile_matches_size(self) -> "PrintPaperSpec":
        # 与 publication_ir.PAGE_PROFILES 同一事实源（惰性 import 避免
        # mapspec_schema → print_layout_schema → publication_ir 的环）。
        if self.profile == "custom":
            return self
        from app.lib.cartography.publication_ir import PAGE_PROFILES

        want = PAGE_PROFILES.get(self.profile)
        if want is None:
            raise ValueError(f"unknown paper profile: {self.profile}")
        if abs(float(want[0]) - self.width_mm) > 0.01 or abs(float(want[1]) - self.height_mm) > 0.01:
            raise ValueError(
                f"paper {self.profile} is {want[0]}x{want[1]}mm, "
                f"got {self.width_mm}x{self.height_mm}mm"
            )
        return self


class PrintSafeArea(_Closed):
    top: float = Field(default=5.0, ge=0.0, le=MAX_SAFE_AREA_MM)
    right: float = Field(default=5.0, ge=0.0, le=MAX_SAFE_AREA_MM)
    bottom: float = Field(default=5.0, ge=0.0, le=MAX_SAFE_AREA_MM)
    left: float = Field(default=5.0, ge=0.0, le=MAX_SAFE_AREA_MM)


class PrintFrameMm(_Closed):
    """组件框（毫米，纸面左上原点，y 向下）。"""

    x: float = Field(ge=0.0, le=MAX_PAGE_MM)
    y: float = Field(ge=0.0, le=MAX_PAGE_MM)
    width: float = Field(gt=0.0, le=MAX_PAGE_MM)
    height: float = Field(gt=0.0, le=MAX_PAGE_MM)

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height


class PrintTypography(_Closed):
    """受控文字排版。font_id 是关闭词表；weight/style 缺失由 fonts.py 如实报告。"""

    font_id: FONT_IDS = "noto-sans-sc-embedded"
    size_pt: float = Field(default=12.0, ge=MIN_FONT_SIZE_PT, le=MAX_FONT_SIZE_PT)
    line_height: float = Field(default=1.35, ge=1.0, le=3.0)
    weight: FONT_WEIGHTS = "normal"
    style: FONT_STYLES = "normal"
    align: ALIGN_MODES = "left"
    letter_spacing_pt: float = Field(default=0.0, ge=-2.0, le=6.0)
    color: str = Field(default="#1e293b", min_length=4, max_length=32)
    wrap_mode: WRAP_MODES = "word"
    overflow_policy: OVERFLOW_POLICIES = "expand"

    @field_validator("color")
    @classmethod
    def _color_is_hex(cls, v: str) -> str:
        s = v.strip()
        if not (s.startswith("#") and len(s) in (4, 7, 9)
                and all(c in "0123456789abcdefABCDEF" for c in s[1:])):
            raise ValueError("color must be a #rgb/#rrggbb/#rrggbbaa hex literal")
        return s


class PrintTextSpec(_Closed):
    """固定文字或受控绑定；缺值保持可见占位，不猜地名/年份/许可。"""

    mode: Literal["literal", "binding"] = "literal"
    value: str = Field(default="", max_length=MAX_TEXT_BYTES)
    binding: TEXT_BINDINGS = "page_title"
    #: 关闭格式化函数集——无 eval / HTML 注入 / SQL。
    format: Literal["plain", "upper", "lower", "padded2"] = "plain"
    missing_placeholder: str = Field(default="〔数据缺失〕", max_length=64)

    @model_validator(mode="after")
    def _bounded_bytes(self) -> "PrintTextSpec":
        if len(self.value.encode("utf-8")) > MAX_TEXT_BYTES:
            raise ValueError(f"text exceeds {MAX_TEXT_BYTES} bytes")
        return self


class PrintLegendLayout(_Closed):
    """图例**纸面**排版；G33 继续拥有条目/颜色/断点/单位的内容语义。"""

    columns: int = Field(default=1, ge=1, le=MAX_LEGEND_COLUMNS)
    column_gap_mm: float = Field(default=4.0, ge=0.0, le=40.0)
    row_gap_mm: float = Field(default=1.5, ge=0.0, le=20.0)
    swatch_mm: float = Field(default=4.0, gt=0.0, le=30.0)
    symbol_mm: float = Field(default=6.0, gt=0.0, le=30.0)
    group_by_layer: bool = False
    continuation: LEGEND_CONTINUATIONS = "expand"
    title_wrap: bool = True


class PrintDiagramCircle(_Closed):
    """示意图中的一个圆：示意坐标（非经纬度）+ 数量 + 半径。"""

    feature_id: str = Field(min_length=1, max_length=200)
    label: str = Field(default="", max_length=80)
    x: float
    y: float
    radius: float = Field(gt=0)
    value: float = Field(ge=0)


class PrintDiagramSpec(_Closed):
    """G47 受控 diagram 组件场景（纸面消费面）。

    只承载**已冻结**的示意布局：``layout_ref``/``layout_fingerprint`` 作溯源，
    ``circles`` 是渲染真源（真实矢量圆），``extent`` 是示意坐标画布边长。
    这里没有 CRS、没有地理范围字段 —— 示意图不会被当成地图槽消费。
    """

    layout_ref: Optional[str] = Field(default=None, max_length=200)
    layout_fingerprint: Optional[str] = Field(default=None, max_length=64)
    extent: float = Field(default=1000.0, gt=0, le=100000)
    fit: Literal["contain"] = "contain"
    circles: List[PrintDiagramCircle] = Field(default_factory=list, max_length=400)
    reference_paths: List[str] = Field(default_factory=list, max_length=600)
    legend_title: str = Field(default="", max_length=120)
    legend_unit: str = Field(default="", max_length=24)
    reference_circles: List[Dict[str, float]] = Field(default_factory=list, max_length=3)
    disclosures: List[str] = Field(default_factory=list, max_length=8)
    truncated: bool = False

    @model_validator(mode="after")
    def _bounded(self) -> "PrintDiagramSpec":
        for c in self.circles:
            if abs(c.x) > self.extent * 2 or abs(c.y) > self.extent * 2:
                raise ValueError("diagram circle outside the declared extent")
            if c.radius > self.extent:
                raise ValueError("diagram radius exceeds the declared extent")
        return self


class PrintMapSlot(_Closed):
    """纸面地图槽：只引用既有 frame/product 或整幅当前地图。

    ``fit`` 决定新长宽比下的有效范围；``effective_extent`` 由编译器回填，
    用户不可直接伪造地理范围（组件框移动绝不改变数据或地理范围）。
    """

    frame_id: Optional[str] = Field(default=None, max_length=128)
    frame_index: Optional[int] = Field(default=None, ge=0, le=49)
    fit: MAP_FIT_MODES = "contain"
    effective_extent: Optional[List[float]] = Field(default=None, max_length=4, min_length=4)

    @field_validator("effective_extent")
    @classmethod
    def _extent_finite(cls, v: Optional[List[float]]) -> Optional[List[float]]:
        if v is None:
            return None
        if len(v) != 4 or not all(_finite(x) for x in v):
            raise ValueError("effective_extent must be 4 finite numbers")
        return v


class PrintComponent(_Closed):
    """一个纸面组件。id 与 MapSpec.layout.components 里的 id 对齐（不新建身份）。"""

    id: str = Field(min_length=1, max_length=128)
    kind: COMPONENT_KINDS
    frame: PrintFrameMm
    z: int = Field(default=0, ge=0, le=MAX_Z)
    group_id: Optional[str] = Field(default=None, max_length=128)
    locked: bool = False          # 只读投影；唯一事实 = workbench.lockedComponentIds
    visible: bool = True
    typography: Optional[PrintTypography] = None
    text: Optional[PrintTextSpec] = None
    legend: Optional[PrintLegendLayout] = None
    map_slot: Optional[PrintMapSlot] = None
    diagram: Optional[PrintDiagramSpec] = None

    @model_validator(mode="after")
    def _kind_consistency(self) -> "PrintComponent":
        if self.kind == "map_slot" and self.map_slot is None:
            raise ValueError("map_slot component requires map_slot spec")
        if self.kind == "diagram" and self.diagram is None:
            raise ValueError("diagram component requires diagram spec")
        # legend 缺省时由 plan.legend_defaults 兜底（不在此处赋值，避免
        # validate_assignment 触发二次 model validator）。
        return self


class PrintSourceBinding(_Closed):
    """作者计划绑定的源修订（stale 检测；不复制整份 MapSpec）。"""

    mapspec_revision: int = Field(default=0, ge=0)
    style_revision: str = Field(default="", max_length=128)
    spec_fingerprint: str = Field(default="", max_length=256)


class PrintTemplate(_Closed):
    """有限版式配置模板：只含本领域版式参数 + 关闭占位符，不含脚本/临时路径。"""

    id: str = Field(min_length=3, max_length=128)
    version: int = Field(default=1, ge=1, le=9999)
    name: str = Field(default="", max_length=128)
    paper_profile: PAPER_PROFILES = "a4_landscape"
    safe_area: PrintSafeArea = Field(default_factory=PrintSafeArea)
    components: List[PrintComponent] = Field(default_factory=list, max_length=MAX_PRINT_COMPONENTS)
    legend_defaults: PrintLegendLayout = Field(default_factory=PrintLegendLayout)
    placeholders: List[str] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def _bounded(self) -> "PrintTemplate":
        import json

        raw = json.dumps(self.model_dump(mode="json"), ensure_ascii=False).encode("utf-8")
        if len(raw) > MAX_TEMPLATE_BYTES:
            raise ValueError(f"template exceeds {MAX_TEMPLATE_BYTES} bytes")
        return self


def _validated_override_patch(raw: Any, model: type[BaseModel], field: str) -> Any:
    """Validate an override patch without materializing omitted defaults.

    Full component models provide the closed vocabulary and value bounds. Only
    explicitly supplied keys are retained, so ``align=right`` does not silently
    reset an 18pt base title to the model's 12pt default after parse/model_dump.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{field} override must be an object")
    allowed = set(model.model_fields)
    if len(raw) > len(allowed) or set(raw) - allowed:
        raise ValueError(f"{field} override contains unknown fields")
    validated = model.model_validate(raw)
    return {key: getattr(validated, key) for key in raw}


class PrintComponentOverride(_Closed):
    """页级覆写：只覆盖本领域字段（frame/typography/text/legend/visible）。"""

    component_id: str = Field(min_length=1, max_length=128)
    frame: Optional[PrintFrameMm] = None
    typography: Optional[Dict[str, Any]] = None
    text: Optional[Dict[str, Any]] = None
    legend: Optional[Dict[str, Any]] = None
    visible: Optional[bool] = None

    @field_validator("typography", mode="before")
    @classmethod
    def _validate_typography_patch(cls, value: Any) -> Any:
        return _validated_override_patch(value, PrintTypography, "typography")

    @field_validator("text", mode="before")
    @classmethod
    def _validate_text_patch(cls, value: Any) -> Any:
        return _validated_override_patch(value, PrintTextSpec, "text")

    @field_validator("legend", mode="before")
    @classmethod
    def _validate_legend_patch(cls, value: Any) -> Any:
        return _validated_override_patch(value, PrintLegendLayout, "legend")


class PrintPage(_Closed):
    """图册页册策划。page_id 复用既有 AtlasPageBinding.page_id，排序不换数据。"""

    page_id: str = Field(min_length=1, max_length=128)
    enabled: bool = True
    order: int = Field(default=0, ge=0, le=999)
    title: str = Field(default="", max_length=MAX_TEXT_BYTES)
    #: 既有 planner 给出的原始页标题（只读）；复位只把 title 恢复到这里，
    #: 绝不触碰源图标题 / 人工标签 / 锁 / 图层可见性。
    original_title: str = Field(default="", max_length=MAX_TEXT_BYTES)
    paper_profile: Optional[PAPER_PROFILES] = None
    template_id: Optional[str] = Field(default=None, max_length=128)
    overrides: List[PrintComponentOverride] = Field(
        default_factory=list, max_length=MAX_OVERRIDES_PER_PAGE)
    #: 既有 planner 的绑定指纹（只读）；页标题不得指向另一份数据。
    binding_digest: str = Field(default="", max_length=256)
    #: P3 结构页标记（封面/图集索引页）：导航结构页，不计入
    #: MAX_ATLAS_PAGES 成员页口径（ADR-0322）；缺省 False = 旧计划零变化。
    structural: bool = False


class PrintAtlasPlan(_Closed):
    #: 行帽 = MAX_ATLAS_PAGES（成员页）+ 封面 + 索引页（结构页豁免成员页
    #: 口径，见 ADR-0322；成员页本身仍 ≤ MAX_ATLAS_PAGES，由 sync_pages /
    #: operations 的非结构行数预算强制）。
    pages: List[PrintPage] = Field(
        default_factory=list, max_length=MAX_ATLAS_PAGES + 2)
    toc: bool = False
    page_number_start: int = Field(default=1, ge=1, le=9999)

    @model_validator(mode="after")
    def _unique_pages(self) -> "PrintAtlasPlan":
        ids = [p.page_id for p in self.pages]
        if len(ids) != len(set(ids)):
            raise ValueError("atlas page_id must be unique")
        return self


class PrintLayoutV1(_Closed):
    """作者计划根模型。未知版本必须被显式拒绝（见 validate_print_layout）。"""

    version: Literal["print_layout.v1"] = PRINT_LAYOUT_SCHEMA_VERSION
    paper: PrintPaperSpec = Field(default_factory=lambda: PrintPaperSpec(
        profile="a4_landscape", width_mm=297.0, height_mm=210.0))
    safe_area: PrintSafeArea = Field(default_factory=PrintSafeArea)
    source: PrintSourceBinding = Field(default_factory=PrintSourceBinding)
    font_asset_version: str = Field(default="", max_length=128)
    render_path: Literal["publication_ir_svg_v1"] = PRINT_RENDER_PATH
    template_id: Optional[str] = Field(default=None, max_length=128)
    template_version: int = Field(default=0, ge=0, le=9999)
    components: List[PrintComponent] = Field(default_factory=list, max_length=MAX_PRINT_COMPONENTS)
    legend_defaults: PrintLegendLayout = Field(default_factory=PrintLegendLayout)
    atlas: PrintAtlasPlan = Field(default_factory=PrintAtlasPlan)
    templates: List[PrintTemplate] = Field(default_factory=list, max_length=MAX_TEMPLATES)
    updated_at: str = Field(default="", max_length=64)

    @model_validator(mode="after")
    def _unique_component_ids(self) -> "PrintLayoutV1":
        ids = [c.id for c in self.components]
        if len(ids) != len(set(ids)):
            raise ValueError("print_layout component ids must be unique")
        return self

    @model_validator(mode="after")
    def _valid_page_override_ids(self) -> "PrintLayoutV1":
        known = {c.id for c in self.components}
        for page in self.atlas.pages:
            seen: set[str] = set()
            for override in page.overrides:
                cid = override.component_id
                if cid in seen:
                    raise ValueError(
                        f"duplicate override component_id {cid!r} on page {page.page_id!r}")
                seen.add(cid)
                if cid not in known:
                    raise ValueError(
                        f"orphan override component_id {cid!r} on page {page.page_id!r}")
        return self


# ── 显式校验入口（关闭版本 / 页边界 / 安全区 / 组件框）───────────────────


class PrintLayoutIssue(_Closed):
    code: str
    message: str
    component_id: str = ""
    severity: Literal["error", "warning"] = "error"


class PrintLayoutValidation(_Closed):
    ok: bool
    version: str = ""
    issues: List[PrintLayoutIssue] = Field(default_factory=list)


def _frame_geometry_issues(components: Any, width_mm: float, height_mm: float,
                           safe_area: PrintSafeArea, *,
                           page_id: str = "") -> List[PrintLayoutIssue]:
    """Base/page-effective frame bounds; page errors carry the page in text."""
    inner_w = width_mm - safe_area.left - safe_area.right
    inner_h = height_mm - safe_area.top - safe_area.bottom
    suffix = f" on page {page_id}" if page_id else ""
    issues: List[PrintLayoutIssue] = []
    for component in components or []:
        if isinstance(component, dict):
            frame = component.get("frame") or {}
            component_id = str(component.get("id") or "")
            x, y = float(frame.get("x") or 0.0), float(frame.get("y") or 0.0)
            width = float(frame.get("width") or 0.0)
            height = float(frame.get("height") or 0.0)
        else:
            frame = component.frame
            component_id = component.id
            x, y, width, height = frame.x, frame.y, frame.width, frame.height
        right, bottom = x + width, y + height
        if right > width_mm + 0.01 or bottom > height_mm + 0.01:
            issues.append(PrintLayoutIssue(
                code="PRINT_LAYOUT_FRAME_OUTSIDE_PAPER",
                message=(f"frame {x},{y},{width},{height} exceeds "
                         f"{width_mm}x{height_mm}mm{suffix}"),
                component_id=component_id))
        elif (x < safe_area.left - 0.01 or y < safe_area.top - 0.01
              or right > width_mm - safe_area.right + 0.01
              or bottom > height_mm - safe_area.bottom + 0.01):
            issues.append(PrintLayoutIssue(
                code="PRINT_LAYOUT_FRAME_OUTSIDE_SAFE_AREA",
                message=(f"frame breaches safe area (printable "
                         f"{inner_w}x{inner_h}mm){suffix}"),
                component_id=component_id, severity="warning"))
    return issues


def validate_print_layout(raw: Any) -> PrintLayoutValidation:
    """校验作者计划；未知版本/未知字段/越界返回 typed issues，绝不静默接受。

    页级 paper_profile 会改变物理纸面；因此除基础组件外，还逐个校验
    启用页的 override 生效组件。只校验 plan.components 会让“基础 A4
    合法、A4 纵向页被截断”的页面通过预览/导出。
    """
    if not isinstance(raw, dict):
        return PrintLayoutValidation(ok=False, issues=[
            PrintLayoutIssue(code="PRINT_LAYOUT_NOT_OBJECT", message="print_layout must be an object")])
    ver = raw.get("version")
    if ver != PRINT_LAYOUT_SCHEMA_VERSION:
        return PrintLayoutValidation(ok=False, version=str(ver or ""), issues=[
            PrintLayoutIssue(
                code="UNKNOWN_PRINT_LAYOUT_VERSION",
                message=f"unsupported print_layout version {ver!r}; expected {PRINT_LAYOUT_SCHEMA_VERSION}",
            )])
    try:
        plan = PrintLayoutV1.model_validate(raw)
    except Exception as ex:  # noqa: BLE001 - pydantic ValidationError + ValueError
        return PrintLayoutValidation(ok=False, version=str(ver), issues=[
            PrintLayoutIssue(code="PRINT_LAYOUT_INVALID", message=str(ex)[:512])])

    from app.lib.cartography.publication_ir import PAGE_PROFILES
    # ADR-0216：lib 层禁止依赖 services —— 页级覆写纯计算已下沉契约 kernel。
    from app.contracts.print_layout_pages import apply_page_overrides

    issues: List[PrintLayoutIssue] = []
    w, h = plan.paper.width_mm, plan.paper.height_mm
    sa = plan.safe_area
    inner_w, inner_h = w - sa.left - sa.right, h - sa.top - sa.bottom
    if inner_w <= 0 or inner_h <= 0:
        issues.append(PrintLayoutIssue(
            code="PRINT_LAYOUT_SAFE_AREA_EXCEEDS_PAPER",
            message="safe area leaves no printable area"))
    issues.extend(_frame_geometry_issues(plan.components, w, h, sa))

    # model_dump 只用于本地校验，不回写 raw：存量计划字节保持原样。
    plan_dict = plan.model_dump(mode="json", exclude_none=True)
    pages_by_id = {str(p.get("page_id") or ""): p
                   for p in plan_dict["atlas"]["pages"]}
    for page in plan.atlas.pages:
        if page.enabled is False:
            continue
        page_w, page_h = w, h
        profile = str(page.paper_profile or "")
        if profile and profile != "custom":
            wanted = PAGE_PROFILES.get(profile)
            if wanted is not None:
                page_w, page_h = float(wanted[0]), float(wanted[1])
        page_inner_w = page_w - sa.left - sa.right
        page_inner_h = page_h - sa.top - sa.bottom
        if page_inner_w <= 0 or page_inner_h <= 0:
            issues.append(PrintLayoutIssue(
                code="PRINT_LAYOUT_SAFE_AREA_EXCEEDS_PAPER",
                message=(f"safe area leaves no printable area on page {page.page_id} "
                         f"({page_w}x{page_h}mm)")))
        effective = apply_page_overrides(
            plan_dict.get("components") or [], pages_by_id[str(page.page_id)])
        issues.extend(_frame_geometry_issues(
            effective, page_w, page_h, sa, page_id=page.page_id))

    if len(plan.components) == 0:
        issues.append(PrintLayoutIssue(
            code="PRINT_LAYOUT_NO_COMPONENTS",
            message="authoring plan has no components; nothing would be authored",
            severity="warning"))
    if len([c for c in plan.components if c.kind == "map_slot"]) > 1:
        issues.append(PrintLayoutIssue(
            code="PRINT_LAYOUT_MULTIPLE_MAP_SLOTS",
            message="only one paper map slot is supported per page"))
    return PrintLayoutValidation(
        ok=not any(i.severity == "error" for i in issues),
        version=plan.version, issues=issues)


def parse_print_layout(raw: Any, *, strict: bool = True) -> Optional[PrintLayoutV1]:
    """生产入口：严格模式下未知/非法计划抛 ValueError；宽松模式返回 None。"""
    verdict = validate_print_layout(raw)
    if not verdict.ok:
        if strict:
            codes = ",".join(i.code for i in verdict.issues if i.severity == "error")
            raise ValueError(f"invalid print_layout: {codes}")
        return None
    return PrintLayoutV1.model_validate(raw)


def empty_print_layout(paper_profile: str = "a4_landscape") -> Dict[str, Any]:
    """生成一个最小可用 A4 计划（供 UI 初始化 / 测试 fixture）。"""
    from app.lib.cartography.publication_ir import PAGE_PROFILES

    width, height = PAGE_PROFILES.get(paper_profile, PAGE_PROFILES["a4_landscape"])
    portrait = height > width
    content_width = width - 30.0 if portrait else 180.0
    if portrait:
        map_frame = PrintFrameMm(x=10.0, y=34.0, width=width - 20.0, height=height - 100.0)
        legend_y = height - 60.0
        legend_frame = PrintFrameMm(x=15.0, y=legend_y, width=width - 110.0, height=36.0)
        scale_frame = PrintFrameMm(x=width - 87.0, y=legend_y, width=72.0, height=12.0)
        attribution_y = height - 15.0
    else:
        map_frame = PrintFrameMm(x=10.0, y=34.0, width=277.0, height=110.0)
        legend_frame = PrintFrameMm(x=15.0, y=150.0, width=110.0, height=36.0)
        scale_frame = PrintFrameMm(x=210.0, y=186.0, width=72.0, height=12.0)
        attribution_y = 198.0
    plan = PrintLayoutV1(
        paper=PrintPaperSpec(profile=paper_profile, width_mm=width, height_mm=height),
        components=[
            PrintComponent(id="title", kind="title",
                           frame=PrintFrameMm(x=15.0, y=10.0, width=content_width, height=18.0),
                           typography=PrintTypography(size_pt=18.0, weight="normal", align="center"),
                           text=PrintTextSpec(mode="binding", binding="map_title")),
            PrintComponent(id="map", kind="map_slot",
                           frame=map_frame,
                           map_slot=PrintMapSlot(fit="contain")),
            PrintComponent(id="legend", kind="legend",
                           frame=legend_frame,
                           legend=PrintLegendLayout(columns=2)),
            PrintComponent(id="scale", kind="scale_bar",
                           frame=scale_frame),
            PrintComponent(id="attribution", kind="attribution",
                           frame=PrintFrameMm(x=15.0, y=attribution_y,
                                              width=content_width, height=5.0),
                           typography=PrintTypography(size_pt=7.0),
                           text=PrintTextSpec(mode="binding", binding="source_attribution")),
        ],
    )
    return plan.model_dump(mode="json", exclude_none=True)
