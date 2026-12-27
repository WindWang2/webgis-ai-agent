"""PublicationIR —— 出版页面级版面中间表示（C14，单一 Live/Export 版面模型）。

职责（ADR-0165 §4 多图版面 + ADR-0160 C2 IR v2 之上的**页面层**）：

- 把 MapSpec（单帧或多帧）+ 可选 atlas 策略确定性编译成 ``PublicationIR``：
  逐页纸张几何（mm）、范围（WSEN）、帧引用/特征过滤描述符、C2 组件 IR、
  页码/封面。**导出渲染（PNG/PDF/SVG）与页面规划消费同一份 IR** ——
  页面级版面不再存在第二套参数体系。
- 复用冻结契约，不重新发明几何：纸张 profile/帧几何 ``page_geometry``
  逐字提取自 publication_export（字节不变）；组件 IR 一律经
  ``atlas_layout.plan_atlas_pages``（C2 IR v2，``build_layout_ir``）装配。
- refs-only / 有界：IR 不携带要素载荷 —— 页面只引用帧下标或过滤描述符，
  重载荷留在原始文档单份持有；指纹 = canonical JSON sha256（plan_ir 同口径）。
- 诚实失败：非法策略/缺属性 → typed 拒绝（``MapSpecSchemaError``，路由映射
  400）；页数超 ``MAX_ATLAS_PAGES`` 截断并记 ``atlas_truncated``；要素扫描
  超 ``MAX_ATLAS_SCAN_FEATURES`` 停止并记 ``atlas_feature_scan_truncated``。
"""
from __future__ import annotations

import hashlib
import math
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field

from app.lib.cartography.atlas_layout import MAX_ATLAS_PAGES, plan_atlas_pages
from app.lib.cartography.render_scene import MAX_LEGEND_ITEMS_PER_BOX
from app.lib.cartography.layout_description import (
    build_layout_ir,
    export_bounds_for_frame,
)
from app.lib.cartography.mapspec_schema import MAX_SPEC_FRAMES, MapSpecSchemaError
from app.lib.cartography.plan_ir import digest_of

#: IR schema 版本（语义变更 = bump + 迁移说明；消费方按版本分派）。
PUBLICATION_IR_VERSION = "1.0.0"

#: 页面像素换算密度（px/mm）—— 与 publication_export 编译面同约定
#: （``width=int(page_w * 4)``）；改此值 = 全部导出几何变更。
PX_PER_MM = 4

#: 纸型 profile 预设（mm）。单一真相在本模块；publication_export 以别名
#: 再导出（历史导入面不变，数值与 mapspec_schema.PageProfile 词表对账锁定）。
PAGE_PROFILES: Dict[str, Tuple[float, float]] = {
    "a4_portrait": (210.0, 297.0),
    "a4_landscape": (297.0, 210.0),
    "a3_portrait": (297.0, 420.0),
    "a3_landscape": (420.0, 297.0),
    "a2_landscape": (594.0, 420.0),
    "a1_landscape": (841.0, 594.0),
    "a0_landscape": (1189.0, 841.0),
}

#: 页面尺寸上限（mm；与 publication_export.MAX_PAGE_MM 同值）。
MAX_PAGE_MM = 1200.0

#: 类别/特征扫描的要素数上界（一次性单遍扫描；超过即停 + 诚实披露，
#: 绝不为分页无限读原始表格）。
MAX_ATLAS_SCAN_FEATURES = 5000

#: 封面/目录页 id（保留字；场景 id 与其冲突时由 plan 前缀消歧）。
COVER_PAGE_ID = "cover"
#: P3：图集成员索引页保留 id（结构性插入页；与内容页 id 冲突时自动去重）。
INDEX_PAGE_ID = "index"

#: 页标题长度软上界（超过 → preflight 记 title_wrap_expected）。
_TITLE_WRAP_CHARS = 40


class _Bounded(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# ── atlas 策略（构造期封闭校验）──────────────────────────────────────────


class AtlasPolicy(_Bounded):
    """atlas 分页策略（drivers 封闭词表；字段全部有界）。

    - ``frames``：spec 显式多帧即页（用户定义页序，封顶 ``page_budget``）。
    - ``category``：按 ``category_property`` 的去重值分页（每页一值，
      页范围 = 该值要素 bbox 拟合纸张纵横比；页文档 = 值过滤后的要素）。
    - ``feature``：按 ``features_per_page`` 分块分页（每页一块 bbox）。
    - ``time``（GOAL 03）：按 ``temporal`` 契约的真实时间帧分页（每帧一
      页；页文档 = 帧窗口过滤 + 页帧 cursor 盖章 —— SVG 时间注记随页）。
    - ``product``（G15）：``frame_product`` 契约的**同页并置**单页 —— 页
      拥有 N 个画幅内容矩形（frame_slots），不是逐帧分页。旧 frames 驱动
      语义零变化；product 页是显式选择（需要已启用的 frame_product）。
    """

    driver: Literal["frames", "category", "feature", "time", "product"] = "frames"
    layer_id: str = Field(default="", max_length=120)
    """类别/特征驱动的目标 layer id；空 = 自动定位首个内联 geojson 图层。"""
    category_property: str = Field(default="", max_length=120)
    """category 驱动必填：要素属性名（去重值 = 页）。"""
    features_per_page: int = Field(default=50, ge=1, le=500)
    """feature 驱动：每页要素块大小。"""
    page_budget: int = Field(default=MAX_ATLAS_PAGES, ge=1, le=MAX_ATLAS_PAGES)
    include_cover: bool = False
    """封面/目录页（确定性文本页，前置）。"""
    include_index: bool = False
    """P3 图集成员索引页（首页之后、成员页之前；结构性插入页，非分页
    驱动）。成员页 ≥3 时自动产出（缩略范围框 + 范围框 + 页码）；<3 不
    生成（QA 披露 ``index_page_skipped_few_members``）。缺省 False =
    既有图集零行为变化（IR golden / 页码面字节稳）；索引页不计入
    ``MAX_ATLAS_PAGES`` 口径（沿封面豁免先例，见 ADR-0322）。"""
    grid_sheeting: Optional[Dict[str, Any]] = None
    """P2 网格分幅请求块（ADR-0323；与 ``include_index`` 同级的加性请求）。

    形状 = ``atlas_batch.grid_sheeting.GridSheetingRequest`` 的 dict 投影
    （bbox_wgs84/target_scale/page_width_mm/page_height_mm/margin_mm/
    overlap_ratio；闭合词表在**规划期**由 planner typed 校验 —— lib 层
    不反向依赖 services）。非 None 时成员页来源 = 网格图幅（调用方必须经
    ``plan_grid_sheets`` 产出 sheets 并经 ``grid_sheets`` 参数传入，缺席
    即 ``grid_sheeting_requires_plan`` typed 拒绝）；None = 既有 driver
    分页零变化。
    """
    grid_edits: Optional[List[Dict[str, Any]]] = None
    """P3 ADR-0330：网格计划编辑操作序列（``edit_grid_plan`` 的 op dict
    投影；仅 ``grid_sheeting`` 在场时有意义，规划期依序重放）。

    形状 = ``[{kind: merge_cells|split_cell|rename_sheet|disable_cell, ids?,
    id?, direction?, new_id?}]``；planner 逐条应用纯函数并重跑覆盖校验，
    拒绝码（``grid_edit_non_adjacent`` / ``grid_edit_disabled_overlap`` /
    ``grid_edit_invalid``）typed 透传。None = 无编辑（既有提交零变化）。"""
    corridor_sheeting: Optional[Dict[str, Any]] = None
    """P3 ADR-0330：走廊分幅请求块（strip map；与 ``grid_sheeting`` 互斥 ——
    二者同时在场 typed 400 ``atlas_sheeting_conflict``）。

    形状 = ``atlas_batch.corridor_sheeting.CorridorSheetingRequest`` 的
    dict 投影（coordinates/width_m/target_scale/page_width_mm/
    page_height_mm/margin_mm/overlap_ratio）；产出计划与网格同构
    （``CorridorSheetingPlan``，row=0 / col=里程序号 / bearing_deg 轴线
    方位角），成员页来源替换与 ``grid_sheeting`` 同一条
    ``plan_publication_pages(grid_sheets=…)`` 通道。None = 既有零变化。"""
    label_overrides: Optional[Dict[str, Dict[str, str]]] = None
    """P3 v3 ADR-0333：frame 级标注覆写（计划级；键 = 图幅 id，值 =
    ``{title?, subtitle?, note?}``，闭合键表）。

    **不进入 binding 数据身份**（filter/载荷/binding digest 域不变 ——
    覆写是纸面标注语义）；title/subtitle/note 全部进页指纹投影（页头/
    注记渲染变化必须换缓存键）。形状校验在 REST/agent 输入面（闭合键表
    与值域）；语义校验（引用图幅存在/禁用格禁改/覆写后标题非空）在
    planner 规划期与 QA 第 7 门 ``label_overrides_consistent`` 双面。
    仅对分幅计划（grid/corridor）有意义 —— 无分幅请求时非空 = typed
    ``label_overrides_requires_sheeting``。None = 无覆写（既有零变化）。"""
    atlas_title: str = Field(default="", max_length=160)


class PagePaper(_Bounded):
    """单页纸张几何（mm；profile 词表 = PAGE_PROFILES 键或裸尺寸时为空）。"""

    width_mm: float = Field(gt=0, le=MAX_PAGE_MM)
    height_mm: float = Field(gt=0, le=MAX_PAGE_MM)
    profile: str = Field(default="", max_length=32)
    orientation: Literal["landscape", "portrait"] = "landscape"

    @property
    def width_px(self) -> int:
        return int(self.width_mm * PX_PER_MM)

    @property
    def height_px(self) -> int:
        return int(self.height_mm * PX_PER_MM)


class FrameSlotIR(_Bounded):
    """产品页内一个画幅的内容矩形（G15；归一化 0..1 页面坐标）。

    rect 为页面坐标系（含标题带）内该画幅的地图区矩形；标题带由导出
    面在 slot 上方渲染（rect.y 之上）。bounds = 该画幅有效范围
    （resolve_effective_bounds；None = 用主文档 view）。
    """

    frame_id: str = Field(min_length=1, max_length=64)
    title: str = Field(default="", max_length=200)
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    w: float = Field(gt=0.0, le=1.0)
    h: float = Field(gt=0.0, le=1.0)
    bounds: Optional[List[float]] = None
    legend: str = Field(default="shared", max_length=24)
    """shared | independent | shared_plus_frame（产品槽图例策略）。"""


class PageLayoutIR(_Bounded):
    """单页版面（决策面；无要素载荷 —— 引用帧下标或过滤描述符）。"""

    page_id: str = Field(min_length=1, max_length=120)
    title: str = Field(default="", max_length=200)
    page_number: int = Field(ge=1)
    """1 起页码（含封面时封面 = 1）。"""
    page_count: int = Field(ge=1)
    paper: PagePaper
    bounds: Optional[List[float]] = None
    """页面地图范围 WSEN（封面 = None）。"""
    frame_index: Optional[int] = None
    """frames 驱动：对应 enabled ``layout.frames`` 下标；None = 单帧整幅或过滤页。"""
    frame_slots: Optional[List[FrameSlotIR]] = None
    """G15 product 驱动：本页拥有的画幅内容矩形（None = 既有单帧语义；
    消费方按 presence 分派，不改旧路径）。"""
    filter_layer_id: str = Field(default="", max_length=120)
    """category/feature 驱动：被过滤图层 id。"""
    filter_property: str = Field(default="", max_length=120)
    filter_value: str = Field(default="", max_length=160)
    """category 驱动：本页属性值。"""
    feature_offset: Optional[int] = Field(default=None, ge=0)
    feature_limit: Optional[int] = Field(default=None, ge=1)
    """feature 驱动：本页要素切片 [offset, offset+limit)。"""
    cover: bool = False
    #: P3 图集索引页：本页承载的成员索引条目（page_id/title/page_number/
    #: bounds）；None = 非索引页（既有页语义零变化）。
    #: ``exclude=True``：编译面全走属性访问（getattr），IR dump / 指纹不
    #: 携带该键 —— 既有 IR golden（全量 model_dump 对拍）字节不变。
    index_members: Optional[List[Dict[str, Any]]] = Field(
        default=None, exclude=True)
    #: time 驱动（GOAL 03）：本页时间窗（frame_id/label/start/end/
    #: time_field/time_representation/granularity/layer_id）。
    time_window: Optional[Dict[str, Any]] = None
    component_ir: Dict[str, Any] = Field(default_factory=dict)
    """C2 组件 IR v2（``build_layout_ir`` 产物；封面为文本页 IR）。

    有界诚实声明：atlas 页与 ≤20 帧的帧路径必有 IR（场景数 ≤ C2 规划帽）；
    非 atlas 帧路径超出 20 帧 时超界页为空 dict（C2 规划场景帽 20）——
    导出渲染循环不消费本字段（渲染面走 MapSpec 编译链），空缺不影响成品。
    """
    print_layout: Dict[str, Any] = Field(default_factory=dict)
    """G34 纸面作者计划（``print_layout.v1``；从 MapSpec
    ``layout.print_layout`` 透传）。与 ``component_ir`` 不同，**本字段被
    ``publication_export.compile_publication_page`` 真实消费**并下传到
    ``compile_mapspec_to_svg_detailed(print_layout=...)`` →
    ``_render_authored_chrome`` / ``project()`` → 真实 SVG/PDF/PNG 几何。
    空 dict = 未启用作者计划（旧路径逐字节不变）。
    """


class PublicationIR(_Bounded):
    """出版页面模型根文档（versioned / content-addressed / refs-only）。"""

    ir_version: str = PUBLICATION_IR_VERSION
    atlas_title: str = Field(default="", max_length=160)
    pages: List[PageLayoutIR] = Field(max_length=MAX_SPEC_FRAMES + 1)
    """封面（可选）+ 内容页。上界 = 帧驱动既有帽（MAX_SPEC_FRAMES）+ 封面；
    atlas 驱动的 20 页诚实封顶在 plan 层由 ``page_budget`` 强制（构造期
    截断 + ``atlas_truncated`` 披露），本模型界只承载帧路径的既有语义。"""
    degradations: List[Dict[str, str]] = Field(
        default_factory=list, max_length=MAX_ATLAS_PAGES)
    atlas: bool = False
    """是否 atlas 分页（False = 单页/显式多帧的常规 publication 链）。"""

    def ir_fingerprint(self) -> str:
        return "pubir-sha256:" + digest_of(self.model_dump())[:40]


# ── 帧几何（publication_export._frame_geometry 的逐字提取；单一真相移入 lib）


def page_geometry(frame: Optional[dict[str, object]]) -> Tuple[float, float, Optional[List[float]]]:
    """帧 → (页宽mm, 页高mm, bounds)。缺省 A4 landscape 297×210。

    逐字提取自 publication_export（含 profile 预设、裸尺寸钳制、extent/view
    两表达、zoom 夹取）—— 提取不改任何数值语义（导出字节不变）。
    """
    page_w, page_h = 297.0, 210.0
    bounds: Optional[List[float]] = None
    if isinstance(frame, dict):
        size = frame.get("pageSize")
        if isinstance(size, dict):
            # F14：profile 优先（整体纸型预设），裸宽高兜底
            profile = size.get("profile")
            preset = PAGE_PROFILES.get(profile) if isinstance(profile, str) else None
            if preset is not None:
                page_w, page_h = preset
            else:
                try:
                    w = float(size.get("width") or 0)  # type: ignore[arg-type]
                    h = float(size.get("height") or 0)  # type: ignore[arg-type]
                    if 10.0 < w <= MAX_PAGE_MM and 10.0 < h <= MAX_PAGE_MM:
                        page_w, page_h = w, h
                except (TypeError, ValueError):
                    pass
        extent = frame.get("extent")
        if isinstance(extent, list) and len(extent) == 4:
            try:
                vals = [float(v) for v in extent]
                if all(v == v for v in vals):
                    bounds = vals
            except (TypeError, ValueError):
                pass
        elif isinstance(frame.get("view"), dict):
            # view（center/zoom）的地面范围由 zoom 换算：zoom z 下 360°/2^z
            view = frame["view"]
            try:
                center = view.get("center")
                zoom = float(view.get("zoom", 10.0))
                # R2-M2：zoom 夹取（-1075 下溢除零 / 巨幅 zoom 病态范围）
                zoom = max(-2.0, min(zoom, 22.0))
                if isinstance(center, list) and len(center) >= 2:
                    lng, lat = float(center[0]), float(center[1])
                    span = 360.0 / (2.0 ** zoom)
                    bounds = [lng - span / 2, max(min(lat - span / 4, 85.0), -85.0),
                              lng + span / 2, max(min(lat + span / 4, 85.0), -85.0)]
            except (TypeError, ValueError, ZeroDivisionError, OverflowError):
                bounds = None
    return (page_w, page_h, bounds)


def resolve_effective_bounds(frame: Optional[dict[str, object]]) -> Optional[List[float]]:
    """画幅 → WSEN 有效范围（extent 优先；view → zoom 换算，与 page_geometry
    同口径 —— lib 层单一事实；frame_products resolver 消费本函数）。"""
    if not isinstance(frame, dict):
        return None
    extent = frame.get("extent")
    if isinstance(extent, list) and len(extent) == 4:
        try:
            vals = [float(v) for v in extent]
            if all(v == v for v in vals) and vals[0] < vals[2] and vals[1] < vals[3]:
                return vals
        except (TypeError, ValueError):
            return None
        return None
    view = frame.get("view")
    if isinstance(view, dict) and isinstance(view.get("center"), list) \
            and len(view["center"]) >= 2:
        try:
            lng, lat = float(view["center"][0]), float(view["center"][1])
            zoom = max(-2.0, min(float(view.get("zoom", 10.0)), 22.0))
            span = 360.0 / (2.0 ** zoom)

            def _clamp(v: float) -> float:
                return max(min(v, 85.0), -85.0)

            return [lng - span / 2, _clamp(lat - span / 4),
                    lng + span / 2, _clamp(lat + span / 4)]
        except (TypeError, ValueError, ZeroDivisionError, OverflowError):
            return None
    return None


def _paper_of(page_w: float, page_h: float, frame: Optional[dict[str, object]]) -> PagePaper:
    profile = ""
    size = frame.get("pageSize") if isinstance(frame, dict) else None
    if isinstance(size, dict) and isinstance(size.get("profile"), str):
        profile = size["profile"][:32]
    return PagePaper(
        width_mm=page_w, height_mm=page_h, profile=profile,
        orientation="portrait" if page_h > page_w else "landscape",
    )


# ── 文档面提取（有界；与 publication_export 帧循环同口径）────────────────


def enabled_frames(document: dict[str, object], *, cap: int) -> Tuple[List[Any], bool]:
    """``layout.frames`` → (enabled 帧, 是否截断)。过滤后再封顶（同序）。"""
    layout_raw = document.get("layout")
    layout = layout_raw if isinstance(layout_raw, dict) else {}
    frames_raw = layout.get("frames")
    if not (isinstance(frames_raw, list) and frames_raw):
        return [], False
    frames = [f for f in frames_raw if isinstance(f, dict) and f.get("enabled") is not False]
    truncated = len(frames) > cap
    return frames[:cap], truncated


def _inline_feature_collection(
    document: dict[str, object], layers: List[Any], layer_id: str,
) -> Tuple[str, List[dict[str, object]], bool]:
    """定位内联 geojson 图层 → (layer_id, features 引用列表, 是否截断读)。

    layer.source 是 spec.sources 键引用；geojson 载荷在 ``inlineData``/``data``
    （与 publication_export 未水合检测同键口径）。列表按引用返回（计划面
    只读，不拷贝）。扫描有界（``MAX_ATLAS_SCAN_FEATURES``，超出截断）。
    """
    sources_raw = document.get("sources")
    sources = sources_raw if isinstance(sources_raw, dict) else {}
    target_layer: Optional[dict[str, object]] = None
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        if layer_id:
            if layer.get("id") == layer_id:
                target_layer = layer
                break
            continue
        sid = layer.get("source")
        src = sources.get(sid) if isinstance(sid, str) else None
        if isinstance(src, dict) and src.get("type") == "geojson" and next(_iter_source_features(src), None) is not None:
            target_layer = layer
            break
    if target_layer is None:
        return "", [], False
    sid = target_layer.get("source")
    src_raw = sources.get(sid) if isinstance(sid, str) else None
    src = src_raw if isinstance(src_raw, dict) else {}
    # F356：islice 惰性扫描至 cap+1 即停 —— 不再先对数百万要素建全量中间 list 再切片。
    from itertools import islice

    feats = list(islice(_iter_source_features(src), MAX_ATLAS_SCAN_FEATURES + 1))
    if len(feats) > MAX_ATLAS_SCAN_FEATURES:
        return str(target_layer.get("id") or ""), feats[:MAX_ATLAS_SCAN_FEATURES], True
    return str(target_layer.get("id") or ""), feats, False


def _iter_source_features(src: dict[str, object]):
    """惰性迭代内联 FeatureCollection 的 dict 要素（只读、不建中间列表）。"""
    payload = src.get("inlineData")
    if not isinstance(payload, dict):
        data_raw = src.get("data")
        payload = data_raw if isinstance(data_raw, dict) else {}
    raw = payload.get("features")
    if not isinstance(raw, list):
        return
    for f in raw:
        if isinstance(f, dict):
            yield f


def _source_features(src: dict[str, object]) -> List[dict[str, object]]:
    """geojson 源 → 内联 features 列表（保留兼容；atlas 路径已走 islice 有界扫描）。"""
    from itertools import islice

    return list(islice(_iter_source_features(src), MAX_ATLAS_SCAN_FEATURES))


def _feature_bbox(feats: List[dict[str, object]]) -> Optional[List[float]]:
    """要素集合 → WSEN bbox（坐标面有界遍历；非有限值/退化跳过）。"""
    w = s = math.inf
    e = n = -math.inf
    count = 0

    def _walk(coords: Any) -> None:
        nonlocal w, s, e, n, count
        if count > MAX_ATLAS_SCAN_FEATURES * 64:  # 坐标点数硬上界（病态几何防线）
            return
        if isinstance(coords, (list, tuple)) and coords:
            if isinstance(coords[0], (int, float)):
                count += 1
                if len(coords) >= 2:
                    x, y = float(coords[0]), float(coords[1])
                    if math.isfinite(x) and math.isfinite(y):
                        w, e = min(w, x), max(e, x)
                        s, n = min(s, y), max(n, y)
                return
            for c in coords:
                _walk(c)

    for f in feats:
        geom_raw = f.get("geometry")
        geom = geom_raw if isinstance(geom_raw, dict) else {}
        _walk(geom.get("coordinates"))
    # 单点/共线要素（零面积 bbox）合法 —— 页范围由 _fit_bounds 外扩拟合；
    # 只有零有效坐标才判无几何。
    if count == 0 or not math.isfinite(w) or not math.isfinite(s):
        return None
    return [w, s, e, n]


def _fit_bounds(bbox: List[float], aspect_wh: float) -> List[float]:
    """bbox → 纸张纵横比拟合范围（复用冻结 Mercator 数学；退化 → 轻微外扩）。"""
    fitted = export_bounds_for_frame(mask=(bbox[0], bbox[1], bbox[2], bbox[3]),
                                     aspect_wh=aspect_wh)
    if fitted is not None:
        return list(fitted)
    w, s, e, n = bbox
    pad_lng = max((e - w) * 0.5, 1e-4)
    pad_lat = max((n - s) * 0.5, 1e-4)
    padded = [w - pad_lng, s - pad_lat, e + pad_lng, n + pad_lat]
    fitted = export_bounds_for_frame(mask=(padded[0], padded[1], padded[2], padded[3]),
                                     aspect_wh=aspect_wh)
    return list(fitted) if fitted is not None else padded


# ── 计划主入口 ───────────────────────────────────────────────────────────


def _cover_ir(page_ids: List[str], page_titles: List[str], paper: PagePaper) -> dict[str, object]:
    """封面/目录页 C2 IR（确定性文本页版面；title + 逐页 text_note，有界）。

    build_layout_ir 冻结契约只承载几何/排版决策（不携带文本载荷）—— 目录
    文本由 PublicationIR 自身字段派生（``atlas_title`` + 页序/页题），与
    导出面 ``_render_toc_svg``、live 渲染器同一事实源。内容页场景
    ≤ MAX_ATLAS_PAGES，组件数 ≤ 1 + 20 < build_layout_ir 的 32 上界。
    """
    components: List[dict[str, object]] = [{
        "id": "cover__title", "kind": "title", "role": "secondary",
        "frame": {"x": 0.04, "y": 0.03, "width": 0.92, "height": 0.08,
                  "anchor": "top_left", "z": 10},
        "typography": {"fontFamily": "system-ui", "fontSizePx": 28,
                       "fontWeight": 700, "lineHeightPx": 36,
                       "align": "left", "wrapMode": "cjk_char"},
    }]
    row_h = min(0.04, 0.8 / max(len(page_ids), 1))
    for i in range(len(page_ids)):
        components.append({
            "id": f"cover__toc_{i}", "kind": "text_note", "role": "decorative",
            "frame": {"x": 0.06, "y": 0.14 + i * row_h, "width": 0.88,
                      "height": row_h, "anchor": "top_left", "z": 5},
            "typography": {"fontFamily": "system-ui", "fontSizePx": 14,
                           "fontWeight": 400, "lineHeightPx": 20,
                           "align": "left", "wrapMode": "cjk_char"},
        })
    return build_layout_ir(canvas={"widthPx": paper.width_px,
                                   "heightPx": paper.height_px},
                           components=components)


def plan_publication_pages(
    document: dict[str, object],
    *,
    atlas: Optional[AtlasPolicy] = None,
    frames_cap: int = MAX_SPEC_FRAMES,
    grid_sheets: Optional[List[dict[str, object]]] = None,
) -> PublicationIR:
    """MapSpec 文档 → PublicationIR（确定性、有界、typed 失败）。

    无 ``atlas``：frames 驱动（与既有 publication 帧循环 1:1 同序同帽 ——
    ``frames_cap`` 透传调用方帧预算，缺省 MAX_SPEC_FRAMES）。``atlas`` 在场：
    frames/category/feature 驱动分页，封面可选，页数诚实封顶。
    ``grid_sheets`` 在场（P2 ADR-0323）：成员页 = 网格图幅（bounds 驱动
    视口裁剪；driver 分支被取代）—— 封面/索引插入/去重/编号/G34 覆写/
    component_ir 装配全部复用既有机制。
    """
    if not isinstance(document, dict):
        raise MapSpecSchemaError("atlas_policy_invalid", "MapSpec 文档必须为对象")
    policy = atlas or AtlasPolicy()
    layers_raw = document.get("layers")
    layers = layers_raw if isinstance(layers_raw, list) else []

    degradations: List[Dict[str, str]] = []
    page_specs: List[dict[str, object]] = []  # 中间描述符（paper 为 PagePaper）

    # ── P2 ADR-0323：网格分幅计划源（成员页 = 图幅；driver 分支被取代）──
    # 请求块在 atlas 策略上、sheets 由调用方经 ``plan_grid_sheets`` 产出后
    # 传入：lib 层不反向依赖 services（几何纯函数在 atlas_batch 域）。
    if grid_sheets is not None and not atlas:
        raise MapSpecSchemaError(
            "grid_sheeting_requires_atlas",
            "grid_sheets 仅在 atlas 规划中可用（缺 atlas 策略）")
    if atlas and policy.grid_sheeting is not None and grid_sheets is None:
        raise MapSpecSchemaError(
            "grid_sheeting_requires_plan",
            "atlas.grid_sheeting 请求在场但未提供 grid_sheets："
            "请经 atlas_batch.grid_sheeting.plan_grid_sheets 产出图幅后传入"
            "（禁止绕过分幅规划静默拿到 driver 页）")
    if atlas and policy.grid_sheeting is None \
            and getattr(policy, "corridor_sheeting", None) is None \
            and grid_sheets is not None:
        # 对称守卫（review P2-4）：sheets 在场而请求块缺席 → 纸张会落到
        # 缺省尺寸、与分幅计划脱钩 —— typed 拒绝而非静默半一致计划。
        # （P3 ADR-0330：corridor_sheeting 在场同样成对合法。）
        raise MapSpecSchemaError(
            "grid_sheeting_requires_request",
            "提供了 grid_sheets 但 atlas.grid_sheeting / corridor_sheeting "
            "请求块缺席：页面尺寸/分幅参数无法核验，请成对传入")
    if grid_sheets is not None:
        page_specs, degradations = _grid_sheet_pages(
            grid_sheets, policy, degradations)
    elif not atlas or policy.driver == "frames":
        cap = (policy.page_budget if atlas
               else min(max(1, int(frames_cap)), MAX_SPEC_FRAMES))
        frames, truncated = enabled_frames(document, cap=cap)
        layout_raw = document.get("layout")
        layout = layout_raw if isinstance(layout_raw, dict) else {}
        frames_present = isinstance(layout.get("frames"), list) and bool(layout.get("frames"))
        if not frames:
            if frames_present and not atlas:
                # 既有链同语义：frames 在场但全 disabled → typed 拒绝
                # （不回退整幅 —— 用户显式关闭了所有帧）。
                raise MapSpecSchemaError(
                    "publication_no_pages", "layout.frames 存在但无 enabled 帧")
            if atlas:
                # C14 review P3：显式 atlas 请求 + 无帧 → 诚实 typed 拒绝
                # （不静默退化为整幅单页）。
                raise MapSpecSchemaError(
                    "atlas_no_pages",
                    "atlas frames 驱动需要 layout.frames（spec 无帧）")
            # 单帧 = 整幅（与既有链同语义：frames 缺席 → [None]）
            page_w, page_h, bounds = page_geometry(None)
            page_specs.append({
                "page_id": "main", "title": "", "frame_index": None,
                "paper": _paper_of(page_w, page_h, None), "bounds": bounds,
            })
        else:
            if truncated:
                degradations.append({
                    "code": "atlas_truncated",
                    "detail": f"帧数超上界 {cap}，已截断",
                })
            for i, frame in enumerate(frames):
                page_w, page_h, bounds = page_geometry(frame)
                fid = str(frame.get("id") or f"frame{i + 1}")[:120]
                page_specs.append({
                    "page_id": fid, "title": str(frame.get("title") or "")[:200],
                    "frame_index": i,
                    "paper": _paper_of(page_w, page_h, frame), "bounds": bounds,
                })
    elif policy.driver == "category":
        page_specs, degradations = _category_pages(
            document, layers, policy, degradations)
    elif policy.driver == "time":
        page_specs, degradations = _time_pages(document, policy, degradations)
    elif policy.driver == "product":
        page_specs, degradations = _product_page(document, degradations)
    else:
        page_specs, degradations = _feature_pages(
            document, layers, policy, degradations)

    if not page_specs:
        raise MapSpecSchemaError(
            "atlas_no_pages", "atlas 策略未产出任何页面（检查图层/属性/要素）")

    # C14 review P2：页 id 确定性去重（重复帧 id / 截断类别键碰撞 / 与保留
    # 封面 id 冲突 → 后缀 -2、-3…），杜绝 component_ir 按 page_id 映射串页。
    # 去重必须**先于** G34 页级覆写/纸张查找：否则重复 id 的第二页会拿到
    # 第一页的覆写（改名发生在查找之后）。
    _reserve_cover = bool(atlas and policy.include_cover)
    _used: set = {"cover"} if _reserve_cover else set()
    for sp in page_specs:
        pid = str(sp["page_id"])
        base, n = pid, 2
        while pid in _used:
            pid = f"{base[:112]}-{n}"
            n += 1
        _used.add(pid)
        sp["page_id"] = pid

    # ── G34：纸面作者计划透传 + 纸张毫米尺寸裁决 ──────────────────────
    # 只有 layout.print_layout 在场时介入；旧文档零行为变化。
    _g34_layout = document.get("layout") if isinstance(document, dict) else None
    _g34_raw = (_g34_layout or {}).get("print_layout") \
        if isinstance(_g34_layout, dict) else None
    _g34_plan: dict[str, object] = _g34_raw if isinstance(_g34_raw, dict) else {}
    if _g34_plan:
        from app.lib.cartography.print_layout_schema import validate_print_layout

        _g34_verdict = validate_print_layout(_g34_plan)
        if not _g34_verdict.ok:
            raise MapSpecSchemaError(
                "print_layout_invalid",
                ",".join(i.code for i in _g34_verdict.issues if i.severity == "error"))
        _g34_paper = _g34_plan.get("paper") or {}
        _g34_w = float(_g34_paper.get("width_mm") or 297.0)
        _g34_h = float(_g34_paper.get("height_mm") or 210.0)
        _g34_profile = str(_g34_paper.get("profile") or "")[:32]
        _g34_pages = {
            str(p.get("page_id")): p
            for p in ((_g34_plan.get("atlas") or {}).get("pages") or [])
            if isinstance(p, dict)
        }
        for sp in page_specs:
            _pp = _g34_pages.get(str(sp["page_id"])) or {}
            _w, _h, _prof = _g34_w, _g34_h, _g34_profile
            _pprof = _pp.get("paper_profile")
            if isinstance(_pprof, str) and _pprof and _pprof != "custom":
                _sizes = PAGE_PROFILES.get(_pprof)
                if _sizes:
                    _w, _h, _prof = float(_sizes[0]), float(_sizes[1]), _pprof[:32]
            sp["paper"] = PagePaper(
                width_mm=_w, height_mm=_h, profile=_prof,
                orientation="portrait" if _h > _w else "landscape",
            )
            sp["print_layout"] = _g34_plan

    cover_spec: Optional[dict[str, object]] = None
    if _reserve_cover:
        cover_spec = {
            "page_id": COVER_PAGE_ID, "title": policy.atlas_title,
            "cover": True, "frame_index": None,
            "paper": page_specs[0]["paper"], "bounds": None,
        }

    # 场景 → C2 组件 IR（plan_atlas_pages 生产接线点）。场景 = 内容页
    # （≤ page_budget ≤ MAX_ATLAS_PAGES，封面 IR 单独装配）—— plan_atlas_pages
    # 的内部截断因此永不触发，不丢任何页的组件 IR。
    first_paper: PagePaper = page_specs[0]["paper"]
    canvas = {"widthPx": first_paper.width_px, "heightPx": first_paper.height_px}
    scenarios = [
        {"id": str(sp["page_id"]), "title": str(sp.get("title") or ""),
         "map_kind": "default"}
        for sp in page_specs
    ]
    planned = plan_atlas_pages(scenarios, canvas=canvas,
                               atlas_title=policy.atlas_title if atlas else "")
    ir_by_page = {p["page_id"]: p["ir"] for p in planned.get("pages", [])}

    if cover_spec is not None:
        cover_spec["component_ir"] = _cover_ir(
            [sp["page_id"] for sp in page_specs],
            [str(sp.get("title") or "") for sp in page_specs],
            first_paper,
        )
        page_specs.insert(0, cover_spec)

    # ── P3：图集成员索引页（首页之后、成员页之前；结构性插入页，非分页
    # 驱动）── 成员页 ≥3 才生成；页码预记录最终启用页序（下方统一编号
    # page_number = idx+1，与 print_layout_authoring.page_numbering 同
    # 「最终启用页序」口径）。
    index_spec: Optional[dict[str, object]] = None
    _member_specs_all = page_specs[1:] if cover_spec is not None else page_specs
    if atlas and policy.include_index and len(_member_specs_all) >= 3:
        _idx_pid = INDEX_PAGE_ID
        _idx_n = 2
        _idx_taken = {str(sp["page_id"]) for sp in page_specs}
        while _idx_pid in _idx_taken:
            _idx_pid = f"{INDEX_PAGE_ID[:112]}-{_idx_n}"
            _idx_n += 1
        # 插入位 = 封面之后（有封面）或**最前**（无封面 —— 否则索引页会
        # 插到首个成员之后，「首页之后、成员页之前」语义破裂，且首个成员
        # 页码错位 +1：review C P0-1）。
        _idx_pos = 1 if cover_spec is not None else 0
        # 成员页码 = 插入后列表中的最终位置 + 1（下方统一编号同式）：
        # 有封面 [cover, index, m0…] → m0=3；无封面 [index, m0…] → m0=2。
        _idx_offset = 2 if cover_spec is not None else 1
        _members: List[dict[str, object]] = []
        for _mi, _msp in enumerate(_member_specs_all):
            _mb = _msp.get("bounds")
            _members.append({
                "page_id": str(_msp["page_id"])[:120],
                "title": str(_msp.get("title") or "")[:200],
                "page_number": _idx_offset + 1 + _mi,
                "bounds": (
                    [round(float(v), 6) for v in _mb]
                    if isinstance(_mb, (list, tuple)) and len(_mb) == 4 else None),
            })
        index_spec = {
            "page_id": _idx_pid, "title": "Index",
            "cover": False, "frame_index": None,
            "paper": page_specs[0]["paper"], "bounds": None,
            "index_members": _members,
        }
        page_specs.insert(_idx_pos, index_spec)

    total = len(page_specs)
    pages: List[PageLayoutIR] = []
    for idx, sp in enumerate(page_specs):
        pages.append(PageLayoutIR(
            page_id=str(sp["page_id"]),
            title=str(sp.get("title") or ""),
            page_number=idx + 1,
            page_count=total,
            paper=sp["paper"],
            bounds=sp.get("bounds"),
            frame_index=sp.get("frame_index"),
            frame_slots=sp.get("frame_slots"),
            filter_layer_id=str(sp.get("filter_layer_id") or ""),
            filter_property=str(sp.get("filter_property") or ""),
            filter_value=str(sp.get("filter_value") or ""),
            feature_offset=sp.get("feature_offset"),
            feature_limit=sp.get("feature_limit"),
            cover=bool(sp.get("cover")),
            index_members=sp.get("index_members"),
            time_window=sp.get("time_window"),
            component_ir=sp.get("component_ir")
            or ir_by_page.get(str(sp["page_id"]), {}),
            print_layout=sp.get("print_layout") or {},
        ))

    return PublicationIR(
        atlas_title=policy.atlas_title,
        pages=pages,
        degradations=degradations,
        atlas=bool(atlas),
    )


def _grid_sheet_pages(
    grid_sheets: List[dict[str, object]],
    policy: AtlasPolicy,
    degradations: List[Dict[str, str]],
) -> Tuple[List[dict[str, object]], List[Dict[str, str]]]:
    """P2 ADR-0323：网格图幅 → 成员页描述符（bounds 驱动视口裁剪）。

    纸张 = 请求块 page_width_mm/page_height_mm（与 PAGE_PROFILES 精确匹配
    时用 profile 名，否则 custom —— 确定性）；页无 filter/frame_index：
    渲染整文档、视口由 ``bounds``（图幅 WGS84 bbox）裁剪。页面来源校验
    （sheets 必经 ``plan_grid_sheets``）在调用方 planner —— 这里只做
    形状防御（sheet_id 缺失 typed 拒绝，绝不静默产页）。
    """
    req = policy.grid_sheeting if isinstance(policy.grid_sheeting, dict) else {}
    if not req and isinstance(policy.corridor_sheeting, dict):
        # P3 ADR-0330：走廊成员页纸张取走廊请求块（页面尺寸语义与网格
        # 一致；与 PAGE_PROFILES 精确匹配时用 profile 名）。
        req = policy.corridor_sheeting
    try:
        pw = float(req.get("page_width_mm") or 297.0)
        ph = float(req.get("page_height_mm") or 210.0)
    except (TypeError, ValueError) as ex:
        raise MapSpecSchemaError(
            "grid_sheeting_invalid",
            f"grid_sheeting 请求块页面尺寸不可解析: {ex}") from ex
    profile = "custom"
    for name, size in PAGE_PROFILES.items():
        if abs(float(size[0]) - pw) <= 0.01 and abs(float(size[1]) - ph) <= 0.01:
            profile = name
            break
    paper = PagePaper(
        width_mm=pw, height_mm=ph, profile=profile,
        orientation="portrait" if ph > pw else "landscape",
    )
    specs: List[dict[str, object]] = []
    for sh in grid_sheets:
        if not isinstance(sh, dict):
            raise MapSpecSchemaError(
                "grid_sheet_invalid", "网格图幅必须为对象（plan_grid_sheets 产物）")
        sid = str(sh.get("sheet_id") or "").strip()
        if not sid:
            raise MapSpecSchemaError(
                "grid_sheet_invalid", "网格图幅缺 sheet_id（plan_grid_sheets 产物）")
        bounds = sh.get("bounds_wgs84")
        specs.append({
            "page_id": sid[:120],
            "title": f"图幅 {sid}"[:200],
            "frame_index": None,
            "paper": paper,
            "bounds": (
                [float(v) for v in bounds]
                if isinstance(bounds, (list, tuple)) and len(bounds) == 4 else None),
        })
    return specs, degradations


def _time_pages(
    document: dict[str, object],
    policy: AtlasPolicy,
    degradations: List[Dict[str, str]],
) -> Tuple[List[dict[str, object]], List[Dict[str, str]]]:
    """time 驱动（GOAL 03）：temporal 真实帧 → 逐页。

    无 temporal / 未启用 / 帧数 < 2 → typed 拒绝（与 bind 同款诚实：单期
    数据不做假图册）；帧数超 page_budget → 截断 + 降级披露（不静默丢页）。
    """
    temporal = document.get("temporal")
    if not isinstance(temporal, dict) or not temporal.get("enabled"):
        raise MapSpecSchemaError(
            "atlas_time_no_temporal",
            "time 驱动需要已启用的 temporal 契约（先 temporal_view_bind）")
    frames = [f for f in (temporal.get("frames") or []) if isinstance(f, dict)]
    if len(frames) < 2:
        raise MapSpecSchemaError(
            "atlas_time_no_temporal",
            "temporal 帧数 < 2 —— 单期数据不做时序图册（诚实拒绝）")
    bound_layer = ""
    layer_bindings = temporal.get("layers") or []
    if layer_bindings and isinstance(layer_bindings[0], dict):
        bound_layer = str(layer_bindings[0].get("layer_id") or "")
    if len(frames) > policy.page_budget:
        degradations.append({
            "code": "atlas_truncated",
            "detail": f"时间帧 {len(frames)} 超页预算 {policy.page_budget}，已截断",
        })
        frames = frames[:policy.page_budget]
    page_specs: List[dict[str, object]] = []
    first_layer = None
    layers_raw = document.get("layers")
    if isinstance(layers_raw, list) and layers_raw:
        first_layer = layers_raw[0].get("id") if isinstance(layers_raw[0], dict) else None
    for frame in frames:
        page_w, page_h, bounds = page_geometry(None)
        target_layer = bound_layer or str(first_layer or "")
        page_specs.append({
            "page_id": f"t-{frame.get('id')}"[:120],
            "title": str(frame.get("label") or frame.get("id") or "")[:200],
            "frame_index": None,
            "paper": _paper_of(page_w, page_h, None),
            "bounds": bounds,
            "filter_layer_id": target_layer,
            "time_window": {
                "frame_id": str(frame.get("id") or ""),
                "label": str(frame.get("label") or ""),
                "start": str(frame.get("start") or ""),
                "end": str(frame.get("end") or ""),
                "time_field": str(temporal.get("time_field") or ""),
                "time_representation": str(temporal.get("time_representation") or ""),
                "granularity": str(temporal.get("granularity") or ""),
                "timezone": str(temporal.get("timezone") or "UTC"),
                "time_format_hint": str(temporal.get("time_format_hint") or ""),
                "layer_id": target_layer,
            },
        })
    return page_specs, degradations


def _product_page(
    document: dict[str, object],
    degradations: List[Dict[str, str]],
) -> Tuple[List[dict[str, object]], List[Dict[str, str]]]:
    """product 驱动（G15）：frame_product 契约 → 单页 N 画幅内容矩形。

    网格 = product.grid.columns（1..3）× ceil(N/C) 行；内容区页边 6%、
    槽间缝 2%、槽标题带 8%（导出面渲染）。共享图例带（shared_expression
    存在且 computed）占页面底部 12%（shared/shared_plus_frame 槽共享同一
    图例；independent 槽各自携带图例 —— 由导出面按 slot.legend 分派）。
    缺 frame_product / 未启用 → typed 拒绝（产品页是显式选择）。
    """
    product_raw = document.get("frame_product")
    product = product_raw if isinstance(product_raw, dict) else None
    if not isinstance(product, dict) or not product.get("enabled"):
        raise MapSpecSchemaError(
            "product_page_no_frame_product",
            "product 驱动需要已启用的 frame_product 契约（先 frame_product_bind）",
        )
    slots = [s for s in (product.get("frames") or []) if isinstance(s, dict)]
    if len(slots) < 2:
        raise MapSpecSchemaError(
            "product_page_frames_insufficient",
            "frame_product 画幅不足 2 个 —— 产品页是并置语义，不是单幅",
        )
    grid = product.get("grid") if isinstance(product.get("grid"), dict) else {}
    columns = int(grid.get("columns") or 3)
    columns = max(1, min(columns, 3))
    rows = -(-len(slots) // columns)  # ceil

    # 内容区（归一化）：页边 6%；共享图例带（存在时）底部 12%。
    shared = product.get("shared_expression")
    has_shared_band = (
        isinstance(shared, dict)
        and isinstance(shared.get("breaks"), list)
        and len(shared["breaks"]) >= 2
        and any(s.get("legend") in (None, "shared", "shared_plus_frame")
                for s in slots)
    )
    margin = 0.06
    gap = 0.02
    title_band = 0.08
    legend_band = 0.12 if has_shared_band else 0.0
    content_w = 1.0 - 2 * margin
    content_h = 1.0 - 2 * margin - legend_band
    slot_w = (content_w - (columns - 1) * gap) / columns
    slot_h = (content_h - (rows - 1) * gap) / rows
    if slot_w <= 0 or slot_h <= 0:
        # 裸网格口径放不下（仅可能在未经 schema 的原始文档上出现）：
        # typed 拒绝，而不是让 FrameSlotIR 的 gt=0 抛裸 ValidationError。
        raise MapSpecSchemaError(
            "product_page_grid_overflow",
            f"frame_product 网格无法容纳 {len(slots)} 个画幅"
            f"（columns={columns}, rows={rows}）")

    layout_frames_raw = (document.get("layout") or {}).get("frames") \
        if isinstance(document.get("layout"), dict) else None
    layout_frames = {
        str(f.get("id")): f
        for f in (layout_frames_raw or [])
        if isinstance(f, dict) and f.get("id")
    }

    frame_slots: List[FrameSlotIR] = []
    for i, slot in enumerate(slots):
        fid_raw = slot.get("frame_id")
        if not isinstance(fid_raw, str) or not 1 <= len(fid_raw) <= 64:
            # 与 ProductFrameSlot.frame_id(StrictStr, 1..64) 同口径的 typed
            # 拒绝（原始文档绕过 schema 时不得漏成裸 ValidationError）。
            raise MapSpecSchemaError(
                "product_page_frame_id_invalid",
                f"frame_product.frames[{i}].frame_id 必须为 1..64 字符")
        fid = fid_raw
        col = i % columns
        row = i // columns
        x = margin + col * (slot_w + gap)
        y = margin + row * (slot_h + gap)
        # 槽标题带在槽内顶部（导出面渲染标题文本；地图区 = 槽高 - 标题带）。
        map_rect = {"x": x, "y": y + title_band * slot_h,
                    "w": slot_w, "h": slot_h * (1.0 - title_band)}
        frame = layout_frames.get(fid)
        bounds = resolve_effective_bounds(frame)
        # 标题优先级：产品槽显式标题 > 画幅登记标题（MapSpecFrame.title）> id。
        layout_title = str(frame.get("title") or "") if isinstance(frame, dict) else ""
        frame_slots.append(FrameSlotIR(
            frame_id=fid,
            title=str(slot.get("title") or layout_title or fid)[:200],
            x=round(map_rect["x"], 6), y=round(map_rect["y"], 6),
            w=round(map_rect["w"], 6), h=round(map_rect["h"], 6),
            bounds=bounds,
            legend=str(slot.get("legend") or "shared")[:24],
        ))

    page_w, page_h = 420.0, 297.0  # A3 landscape（并置多幅的默认版面）
    title = str((product.get("grid") or {}).get("title") or "")[:200]
    return [{
        "page_id": "product",
        "title": title,
        "frame_index": None,
        "frame_slots": frame_slots,
        "paper": PagePaper(width_mm=page_w, height_mm=page_h, profile="a3_landscape",
                           orientation="landscape"),
        "bounds": None,
        "has_shared_band": has_shared_band,
    }], degradations


#: category 驱动分组键 / 页 ``filter_value`` 的长度上限（= ``AtlasPageSpec.filter_value`` max_length）。
ATLAS_CATEGORY_KEY_MAX = 160
_ATLAS_CATEGORY_KEY_DIGEST = 12


def atlas_category_key(value: object) -> str:
    """category 驱动的分组键，同时是页的过滤值（F411）。

    ≤ ``ATLAS_CATEGORY_KEY_MAX`` 字符的类别值原样作键；更长的值取
    「前缀 + ``…`` + 全值 sha1 前 12 位」。此前直接截到 160 字符再分组与过滤，
    共享长前缀的不同类别被并成一页、两类要素同页（类别隔离、页数与标题语义
    全被破坏）。哈希后缀保证不同全值的键互异，长度恰为上限，下游契约不变。
    """
    text = str(value)
    if len(text) <= ATLAS_CATEGORY_KEY_MAX:
        return text
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:_ATLAS_CATEGORY_KEY_DIGEST]
    head = ATLAS_CATEGORY_KEY_MAX - _ATLAS_CATEGORY_KEY_DIGEST - 1
    return text[:head] + "…" + digest


def atlas_category_matches(value: object, filter_value: str) -> bool:
    """导出侧按页过滤值选要素——与 :func:`atlas_category_key` 同一判据。

    兼容 F411 之前规划出的页面：其 ``filter_value`` 是裸 160 字符前缀，仍按
    原语义匹配，升级不至于让既有页变空。
    """
    if atlas_category_key(value) == filter_value:
        return True
    return (
        len(filter_value) == ATLAS_CATEGORY_KEY_MAX
        and str(value)[:ATLAS_CATEGORY_KEY_MAX] == filter_value
    )


def _category_pages(
    document: dict[str, object],
    layers: List[Any],
    policy: AtlasPolicy,
    degradations: List[Dict[str, str]],
) -> Tuple[List[dict[str, object]], List[Dict[str, str]]]:
    """category 驱动：属性去重值 → 逐页（bbox 拟合 + 值过滤描述符）。"""
    prop = policy.category_property
    if not prop:
        raise MapSpecSchemaError(
            "atlas_category_property_missing",
            "category 驱动需要 category_property（要素属性名）")
    fid, feats, scan_truncated = _inline_feature_collection(
        document, layers, policy.layer_id)
    if not fid or not feats:
        raise MapSpecSchemaError(
            "atlas_source_unavailable",
            "category 驱动需要内联 geojson 图层"
            + (f"（layer {policy.layer_id!r} 不存在或无内联数据）" if policy.layer_id else
               "（未找到携带内联 FeatureCollection 的图层）"))
    if scan_truncated:
        degradations.append({
            "code": "atlas_feature_scan_truncated",
            "detail": f"要素扫描停在上界 {MAX_ATLAS_SCAN_FEATURES}，超出的类别未参与分页",
        })
    groups: Dict[str, List[dict[str, object]]] = {}
    for f in feats:
        props_raw = f.get("properties")
        props = props_raw if isinstance(props_raw, dict) else {}
        val = props.get(prop)
        if val is None or isinstance(val, (dict, list, bool)):
            continue
        # F411：按完整类别值分组（超长值带哈希后缀），不因 160 字符前缀相同而并类。
        key = atlas_category_key(val)
        groups.setdefault(key, []).append(f)
    if not groups:
        raise MapSpecSchemaError(
            "atlas_category_empty",
            f"属性 {prop!r} 在内联要素中无合法值（检查 category_property）")
    ordered = sorted(groups.keys())
    truncated = len(ordered) > policy.page_budget
    if truncated:
        degradations.append({
            "code": "atlas_truncated",
            "detail": f"类别数 {len(ordered)} 超页预算 {policy.page_budget}，已截断",
        })
        ordered = ordered[:policy.page_budget]

    paper = _atlas_paper(document)
    page_specs: List[dict[str, object]] = []
    for key in ordered:
        bbox = _feature_bbox(groups[key])
        if bbox is None:
            continue
        # page_id 上限 120：长键（带哈希后缀）截断会丢掉后缀而撞 id，改用键的摘要作 id。
        raw_id = f"cat_{key}"
        page_id = (
            raw_id if len(raw_id) <= 120
            else "cat_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:32]
        )
        page_specs.append({
            "page_id": page_id, "title": key,
            "frame_index": None,
            "filter_layer_id": fid, "filter_property": prop, "filter_value": key,
            "paper": paper,
            "bounds": _fit_bounds(bbox, paper.width_mm / paper.height_mm),
        })
    if not page_specs:
        raise MapSpecSchemaError(
            "atlas_category_empty", f"属性 {prop!r} 的要素均无有效几何")
    return page_specs, degradations


def _feature_pages(
    document: dict[str, object],
    layers: List[Any],
    policy: AtlasPolicy,
    degradations: List[Dict[str, str]],
) -> Tuple[List[dict[str, object]], List[Dict[str, str]]]:
    """feature 驱动：要素切片分块 → 逐页（块 bbox 拟合 + 切片描述符）。"""
    fid, feats, scan_truncated = _inline_feature_collection(
        document, layers, policy.layer_id)
    if not fid or not feats:
        raise MapSpecSchemaError(
            "atlas_source_unavailable",
            "feature 驱动需要内联 geojson 图层"
            + (f"（layer {policy.layer_id!r} 不存在或无内联数据）" if policy.layer_id else
               "（未找到携带内联 FeatureCollection 的图层）"))
    if scan_truncated:
        degradations.append({
            "code": "atlas_feature_scan_truncated",
            "detail": f"要素扫描停在上界 {MAX_ATLAS_SCAN_FEATURES}，超出的要素未参与分页",
        })
    per_page = policy.features_per_page
    chunks = [feats[i:i + per_page] for i in range(0, len(feats), per_page)]
    truncated = len(chunks) > policy.page_budget
    if truncated:
        degradations.append({
            "code": "atlas_truncated",
            "detail": f"分块数 {len(chunks)} 超页预算 {policy.page_budget}，已截断",
        })
        chunks = chunks[:policy.page_budget]

    paper = _atlas_paper(document)
    page_specs: List[dict[str, object]] = []
    for idx, chunk in enumerate(chunks):
        bbox = _feature_bbox(chunk)
        if bbox is None:
            continue
        page_specs.append({
            "page_id": f"feat_{idx + 1}",
            "title": f"{idx * per_page + 1}-{idx * per_page + len(chunk)}",
            "frame_index": None,
            "filter_layer_id": fid,
            "feature_offset": idx * per_page, "feature_limit": per_page,
            "paper": paper,
            "bounds": _fit_bounds(bbox, paper.width_mm / paper.height_mm),
        })
    if not page_specs:
        raise MapSpecSchemaError("atlas_no_pages", "feature 驱动未产出有效页面")
    return page_specs, degradations


def _atlas_paper(document: dict[str, object]) -> PagePaper:
    """atlas 页纸张：继承 spec 级 pageSize 表达（帧 0 profile 优先，
    裸尺寸兜底），保证纸型 user-wins；缺省 A4 landscape。"""
    layout_raw = document.get("layout")
    layout = layout_raw if isinstance(layout_raw, dict) else {}
    frames_raw = layout.get("frames")
    size: Optional[dict[str, object]] = None
    if isinstance(frames_raw, list) and frames_raw and isinstance(frames_raw[0], dict):
        candidate = frames_raw[0].get("pageSize")
        if isinstance(candidate, dict):
            size = candidate
    page_w, page_h, _ = page_geometry({"pageSize": size} if size else None)
    return _paper_of(page_w, page_h, {"pageSize": size} if size else None)


# ── preflight（确定性布局检查；溢出/缺席 → 显式 warning，不 silent crop）──


def publication_preflight(ir: PublicationIR, document: dict[str, object]) -> List[Dict[str, str]]:
    """导出前确定性检查（有界 warning 列表；不改版面，只披露）。

    - ``attribution_missing``：spec 无非空 attribution 组件；
    - ``title_wrap_expected``：页标题超软上界（导出面将断行 —— 预期行为披露）；
    - ``legend_overflow``：图例条目超单盒上限（导出面截断 + truncation 披露）。
    """
    warnings: List[Dict[str, str]] = []
    layers_raw = document.get("layers")
    layers = layers_raw if isinstance(layers_raw, list) else []
    layout_raw = document.get("layout")
    layout = layout_raw if isinstance(layout_raw, dict) else {}
    comps_raw = layout.get("components")
    comps = comps_raw if isinstance(comps_raw, list) else []

    has_attribution = any(
        isinstance(c, dict) and c.get("type") == "attribution"
        # options 为非 dict（list/str）时不得 .get —— 坏文档应得到 warning，
        # 而不是让 preflight 自己崩（导出规划 500）。
        and isinstance(c.get("options"), dict)
        and str(c["options"].get("text") or "").strip()
        for c in comps
    )
    if not has_attribution:
        warnings.append({
            "code": "attribution_missing",
            "detail": "spec 无非空 attribution 组件（出版 completeness 检查）",
        })

    for page in ir.pages[:MAX_ATLAS_PAGES]:
        if page.cover:
            continue
        if len(page.title) > _TITLE_WRAP_CHARS:
            warnings.append({
                "code": "title_wrap_expected",
                "detail": f"页 {page.page_number} 标题长度 {len(page.title)} 超软上界 "
                          f"{_TITLE_WRAP_CHARS}，导出面将按 wrapMode 断行",
            })

    from app.lib.cartography.render_scene import derive_legend_items

    legend_warned = False
    for layer in layers:
        if not isinstance(layer, dict) or not isinstance(layer.get("legend_spec"), dict):
            continue
        model = derive_legend_items(layer["legend_spec"])
        n = len((model or {}).get("entries") or [])
        if n > MAX_LEGEND_ITEMS_PER_BOX and not legend_warned:
            warnings.append({
                "code": "legend_overflow",
                "detail": f"图层 {str(layer.get('id') or '')[:64]} 图例 {n} 条超单盒上限 "
                          f"{MAX_LEGEND_ITEMS_PER_BOX}，导出面截断并披露",
            })
            legend_warned = True
    return warnings[:MAX_ATLAS_PAGES]


# ── G27（P5）：出版等价视窗 —— 加性解析入口，不改既有 IR 模型 ───────────


class PublicationScaleContext(_Bounded):
    """单页出版等价视窗（refs-only / 有界 / 不参与可见层裁决）。

    - ``frame_extent``：该页实际 WSEN（``page_geometry`` /
      ``resolve_effective_bounds`` 已解析）；
    - ``logical_viewport_px``：逻辑视口（缺省取该页纸张 px 几何）；
    - ``target_dpi``：**只**用于输出采样与物理尺寸，绝不参与可见层或
      表达裁决（A15 —— 不能单凭 300DPI 把地图当成放大数级）；
    - ``semantic_zoom`` 恒取 ``spec.view.zoom``（authored）；
    - 非 Web Mercator / 缺有效纬度 → ``scale_denominator=None`` +
      ``assumptions`` 披露，不对所有 CRS 套同一公式（A16）。
    """

    page_id: str = Field(min_length=1, max_length=120)
    frame_extent: Optional[List[float]] = None
    crs: str = Field(default="EPSG:3857", max_length=32)
    logical_viewport_px: List[int] = Field(
        default_factory=lambda: [0, 0], max_length=2)
    target_dpi: float = 300.0
    semantic_zoom: Optional[float] = None
    scale_denominator: Optional[int] = None
    assumptions: List[str] = Field(default_factory=list, max_length=8)
    visibility_semantics: str = "live_export_shared"


def plan_scale_contexts(
    ir: PublicationIR,
    document: dict[str, object],
    *,
    crs: str = "EPSG:3857",
    target_dpi: float = 300.0,
    logical_viewport_px: Optional[Sequence[int]] = None,
) -> List[PublicationScaleContext]:
    """逐页出版等价视窗（G27 的 scale resolver seam）。

    live 与 export 的可见层裁决共用 ``representation.export_adjudicate_layer``
    与前端 ``visibility.ts``；本函数只产出**解释与物理口径**，不改任何
    可见层、分类、图例或字号相对关系。多 frame 各自消费自己的 bounds 与
    viewport（A21）。旧项目零变化：IR 模型/指纹不改，调用为 opt-in。
    """
    from app.lib.cartography.representation import (
        export_adjudicate_layer,
        export_zoom_of_mapspec,
    )
    from app.lib.cartography.scale_portrayal import physical_scale_context

    semantic_zoom = export_zoom_of_mapspec(
        document if isinstance(document, dict) else {})
    # review F4/F10：visibility_semantics 由**真实裁决结果**填充，而不是
    # 硬编码常量。若有人把 DPI 误接进 zoom 门，本摘要会随 DPI 变化，
    # 使 A15 的「三种 DPI 裁决一致」成为可证伪断言。
    layers = ([lyr for lyr in (document.get("layers") or [])
               if isinstance(lyr, dict)][:16]
              if isinstance(document, dict) else [])
    verdicts = sorted({str(export_adjudicate_layer(lyr, semantic_zoom))
                       for lyr in layers})
    visibility_semantics = (
        "live_export_shared:" + ("|".join(verdicts) or "no_layers"))[:80]
    doc_crs = (crs or "EPSG:3857")[:32]
    dpi = (float(target_dpi)
           if isinstance(target_dpi, (int, float)) and target_dpi > 0
           else 300.0)
    viewport = [
        int(v) for v in (logical_viewport_px or [])[:2]
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    ]
    out: List[PublicationScaleContext] = []
    for page in ir.pages[:MAX_SPEC_FRAMES + 1]:
        bounds = (list(page.bounds)
                  if isinstance(page.bounds, list) and len(page.bounds) == 4
                  else None)
        vp = ([viewport[0], viewport[1]] if len(viewport) == 2
              else [page.paper.width_px, page.paper.height_px])
        physical = physical_scale_context(
            zoom=semantic_zoom,
            frame={"extent": bounds} if bounds else None,
            crs=doc_crs,
            target_dpi=dpi,
        )
        assumptions = list(physical.get("assumptions") or [])
        assumptions.append(
            "输出 DPI 只影响采样与物理尺寸；可见层/分类/图例/字号相对关系"
            "由 live 与 export 共用同一裁决 seam，不因 DPI 改变")
        assumptions.append(
            "frame extent / CRS / 逻辑 viewport 显式传入；屏幕 zoom→物理比例尺"
            "依赖纬度与投影假设，非 Web Mercator 不套固定公式")
        out.append(PublicationScaleContext(
            page_id=page.page_id,
            frame_extent=bounds,
            crs=doc_crs,
            logical_viewport_px=vp,
            target_dpi=dpi,
            semantic_zoom=semantic_zoom,
            scale_denominator=physical.get("scale_denominator"),
            assumptions=assumptions[:8],
            visibility_semantics=visibility_semantics,
        ))
    return out


__all__ = [
    "PUBLICATION_IR_VERSION",
    "PX_PER_MM",
    "PAGE_PROFILES",
    "MAX_PAGE_MM",
    "MAX_ATLAS_SCAN_FEATURES",
    "COVER_PAGE_ID",
    "INDEX_PAGE_ID",
    "AtlasPolicy",
    "PagePaper",
    "PageLayoutIR",
    "PublicationIR",
    "PublicationScaleContext",
    "page_geometry",
    "enabled_frames",
    "plan_publication_pages",
    "plan_scale_contexts",
    "publication_preflight",
]
