"""
地图制图 FC 工具 - 提供样式设置和专题图制作能力
"""
import json
import logging
import math
from typing import TYPE_CHECKING, Any, List, Optional
from pydantic import BaseModel, Field

from app.tools.registry import ToolRegistry, tool
from app.tools._utils import std_error_response
from app.lib.geo_processor.core import unwrap_geojson_envelope

if TYPE_CHECKING:  # 仅类型检查面(运行时零依赖,函数内保持惰性 import)
    from app.lib.cartography.publication_constraint_layout import (
        ConstraintLayoutReport,
    )
from app.utils.best_effort import best_effort
from app.tools.strict_schema_types import (  # noqa: F401 —— strict 投影（ADR-0325 WP2）
    OptDictArg,
    OptDictListArg,
    OptStrListArg,
    StrDictArg,
)

logger = logging.getLogger(__name__)


def _finite_floats(values: list, cap: int = 4096) -> List[float]:
    """有界有限数值采样（NaN/Inf/bool 除外；≤cap，与 label_plan 样本同风格）。"""
    out: List[float] = []
    for v in values:
        if len(out) >= cap:
            break
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            f = float(v)
            if math.isfinite(f):
                out.append(f)
    return out


def _geometry_kind_of_features(features: list) -> str:
    """FeatureCollection → grammar 几何词表（point/multi_point/line/polygon）。

    有界扫描（≤200 要素）取首个可识别几何类型；全不可识别按 polygon
    缺省（与 create_thematic_map 的面专题主用途一致，确定性）。
    """
    for f in (features or [])[:200]:
        if not isinstance(f, dict):
            continue
        gtype = str(((f.get("geometry") or {}).get("type")) or "")
        if gtype in ("Polygon", "MultiPolygon"):
            return "polygon"
        if gtype in ("LineString", "MultiLineString"):
            return "line"
        if gtype == "MultiPoint":
            return "multi_point"
        if gtype == "Point":
            return "point"
    return "polygon"


async def _session_layout_components(session_id: object) -> list | None:
    """会话 MapSpec 的 layout.components（缺席/无会话 → None，不虚构）。

    G04（#1999）：打印档导出任务创建时读取**已提交**组件面做出版约束求解。
    """
    sid = str(session_id or "").strip()
    if not sid:
        return None
    from app.services.mapspec_store import mapspec_store

    spec = await mapspec_store.get_mapspec(sid) or {}
    layout = spec.get("layout") if isinstance(spec, dict) else None
    comps = layout.get("components") if isinstance(layout, dict) else None
    if not isinstance(comps, list):
        return None
    return comps


def _print_constraint_payload(
    components: list | None, page_profile: str,
) -> "tuple[ConstraintLayoutReport, dict]":
    """打印档求解 → (完整有界报告, 前端可消费子集)。

    无组件面（无会话/无 MapSpec）→ ``no_session_mapspec`` 诚实缺省，
    绝不把无参与者的求解冒充 evaluated。
    """
    from app.lib.cartography.publication_constraint_layout import (
        evaluate_constraint_layout,
        not_evaluated,
    )

    if components is None:
        report = not_evaluated(page_profile, "no_session_mapspec")
        return report, {}
    if not components:
        # review P2-3:空组件面不虚构 evaluated —— 零参与者求解没有
        # 挪位/抑制决策,如实 not_evaluated(不虚构求解原则)。
        report = not_evaluated(page_profile, "no_components")
        return report, {}
    report = evaluate_constraint_layout(components, page_profile=page_profile)
    fe_payload = {
        "constraint_layout": report["constraint_layout"],
        "page_profile": report.get("page_profile", page_profile),
        "placement_zones": report.get("placement_zones") or {},
        "suppressed_ids": report.get("suppressed_ids") or [],
        "key_component_ids": report.get("key_component_ids") or [],
    }
    return report, fe_payload


def _requirement_grammar_pins() -> dict:
    """ADR-0219 C3（grammar face）：读取 requirement 文档中用户显式 pin
    的表达面（palette / representation / channels）。

    本工具是 sync 函数（worker 线程执行，无事件循环）——读**进程内 pin
    快照**（turn 开始的 apply_pending_bindings / C4 投影在同进程异步
    接线点发布）。fail-open（缺席/故障/kill-switch → 空 dict，行为与
    接线前一致）；只含 user-owned pin（rule/llm 推断值绝不冒充用户偏好）。
    """
    # #1549：pin 面绝不阻断出图；fail-open（缺席/故障/kill-switch → 空 dict，
    # 行为与接线前一致）经 best_effort 可见降级。
    with best_effort(
        "requirement-grammar-pins",
        "tools-cartography-grammar-pins-best-effort",
    ):
        from app.services.gis_harness.representation_binding.flags import (
            requirement_binding_enabled,
        )

        if not requirement_binding_enabled():
            return {}
        from app.lib.runtime.context import current_runtime_context
        from app.services.gis_harness.representation_binding.requirement_to_mapspec import (
            pin_snapshot,
        )

        rt = current_runtime_context()
        session_id = str(getattr(rt, "session_id", "") or "") if rt else ""
        return pin_snapshot(session_id)
    return {}


def _safe_parse_geojson(geojson: Any) -> dict | None:
    """从输入解析 GeoJSON (支持 dict 或 str)"""
    if isinstance(geojson, dict):
        return unwrap_geojson_envelope(geojson)
    if not isinstance(geojson, str):
        return None
    try:
        return unwrap_geojson_envelope(json.loads(geojson))
    except (json.JSONDecodeError, ValueError, TypeError):
        return None


def _thematic_display_hints(data: dict) -> list:
    """FeatureCollection → 有界 display hints（ADR-0207 S5；有界采样）。"""
    try:
        from app.lib.gis.dataset_profile import DatasetProfile
        from app.lib.gis.scale_semantics import display_hints

        features = (data or {}).get("features") or []
        geom_types: list = []
        for f in features[:2000]:
            g = (f.get("geometry") or {}).get("type") if isinstance(f, dict) else None
            if g and g not in geom_types:
                geom_types.append(str(g))
        profile = DatasetProfile(
            source="synthetic",
            feature_count=len(features),
            geometry_types=geom_types[:8],
        )
        return list(display_hints(profile, feature_count=len(features)).get("hints") or [])
    except Exception as e:  # noqa: BLE001 — 提示绝不阻断出图
        logger.warning("[create_thematic_map] display_hints skipped: %s", e)
        return []


class ApplyStyleArgs(BaseModel):
    geojson: StrDictArg = Field(..., description="输入 GeoJSON 或数据引用(ref:xxx)")
    color: str = Field("#3b82f6", description="颜色 (Hex, 例如 #ff0000)")
    opacity: float = Field(0.7, ge=0, le=1, description="不透明度 (0~1)")
    stroke_width: float = Field(2.0, description="边框宽度")
    group: str = Field("analysis", description="图层组: analysis(分析), base(底图), reference(参考)")

class ThematicMapArgs(BaseModel):
    geojson: StrDictArg = Field(..., description="输入 GeoJSON 或数据引用(ref:xxx)")
    field: str = Field(..., description="用于分类的数值字段名")
    method: Optional[str] = Field(
        None,
        description=("分类方法: quantiles(分位数), equal_interval(等间距), natural_breaks(自然断裂点), "
                     "head_tail(头尾断裂,重尾计数数据), lisa(局部空间自相关)。"
                     "留空 = 由制图规划器按字段分布自动裁决（推荐）"),
    )
    k: Optional[int] = Field(
        None, ge=2, le=10,
        description="分类数量 (2-10)。留空 = 由自适应符号化引擎按数据形态/密度/"
                    "色带可分辨上限裁决（推荐，ADR-0152）；显式给定仍受 [3,7] "
                    "边界与可分辨性校正（校正一律在 rejected 留痕）"
    )
    palette: Optional[str] = Field(
        None,
        description="调色板: YlOrRd, Blues, Greens, Reds, Viridis, Magma…。"
                    "留空 = 引擎按数据类型×底图亮度×上下文（色盲安全/打印）裁决（推荐）")
    unit: Optional[str] = Field(
        None, max_length=24,
        description="专题字段的计量单位（如 '人', '%', 'km²'）。提供时图例直接使用"
                    "（user-wins）；留空 = 从语义画像/名称证据自动推导（ADR-0207）")
    semantic_profile: OptDictArg = Field(
        None,
        description="可选语义画像（profile_dataset_semantics 的输出）。提供时用于"
                    "量纲判定（category→定性色带、signed_change→diverging、"
                    "unit 自动填充）；缺省时从有界值样本+字段名弱证据推导")
    group: str = Field("analysis", description="图层组: analysis(分析), base(底图), reference(参考)")
    label_template: Optional[str] = Field(
        None, max_length=200,
        description="可选：在各要素中心标注组合文本（[NEW_FEATURE] 名称+数值注记）。"
                    "形如 '{dt_name}：{school_count} 所' —— {字段名} 占位引用要素属性，"
                    "必须真实存在（缺失即拒绝并列出可用字段）。文本派生为 label_text 属性，"
                    "随层 label 下发到地图/导出；不需要标注时留空")

class ExportMapArgs(BaseModel):
    title: str = Field(..., description="制图主标题 (如: '2026年朝阳区绿地分布监测图')")
    subtitle: str = Field(default="", description="制图副标题")
    include_legend: bool = Field(default=True, description="是否在导出图中附带图例")
    include_compass: bool = Field(default=True, description="是否在导出图中绘制指北针")
    include_scale: bool = Field(default=True, description="是否在导出图中绘制比例尺")
    dark_mode: bool = Field(default=True, description="强制使用暗色现代高斯模糊底纹")
    format: str = Field(default="png", description="导出格式: png (位图) / pdf (位图画布 + 矢量/栅格化文本层) / svg (真矢量：数据层矢量要素 + 整饰层，不含栅格底图)")
    paper_size: str = Field(default="screen", description="纸张尺寸: screen (按当前屏幕宽高比) / A4 / A3")
    orientation: str = Field(default="landscape", description="方向: landscape (横向) / portrait (纵向)，仅 paper_size=A4/A3 时生效")
    dpi: int = Field(default=96, ge=72, le=600, description="导出 DPI，96 为屏幕级，300 为印刷级；>300 文件会很大")
    # ADR-0157 P4/P5：所见即所得 + 出版档（此前只在前端 ExportRequest 上，
    # LLM 工具路径不可达 —— P5 出版档 cmyk + 裁切线从对话无法触达）。
    fit_to_frame: bool = Field(
        default=True,
        description=(
            "纸张档（A4/A3）出图前把相机 fit 到图框纵横比的导出范围（⊇ 当前视口，"
            "零内容裁切）；screen 档不干预相机。false = 保持现状视口裁切语义。"
        ),
    )
    color_mode: str = Field(
        default="srgb",
        description=(
            "色彩模式: srgb (默认) / cmyk (出版档 —— PDF 页面外扩 3mm 出血 + 四角裁切线；"
            "栅格件色彩为 sRGB 近似，会附 cmyk_approximate_raster 披露)。"
        ),
    )
    # V5（ADR-0118 D8）：多帧导出（atlas 分页 / small-multiple 拼板）。
    frames: OptDictListArg = Field(
        default=None,
        description=(
            "多帧序列（≤50，atlas/small-multiple）：{title?,where?:{layerId,field,equal},"
            "extent?:[w,s,e,n]}；where等值过滤（含label子层），extent定位视野，"
            "皆空用当前相机；pdf逐帧分页，png网格拼板"
        ),
    )


class ExportBatchMapsArgs(BaseModel):
    titles: list[str] = Field(..., description="要批量导出的多个地图标题；每个标题对应一次导出任务，按顺序排队执行")
    views: OptDictListArg = Field(
        default=None,
        description=(
            "#725 每张导出的独立视图（与 titles 一一对应，可省略）。"
            "每项 {center: [lng,lat], zoom: number, bearing?: number, pitch?: number}；"
            "省略该项则沿用当前相机。例如『总览/北部/南部』三张图给三个不同 view。"
        ),
    )
    subtitle: str = Field(default="", description="共用的副标题，所有图都用它；不需要就留空")
    include_legend: bool = Field(default=True, description="是否附带图例")
    include_compass: bool = Field(default=True, description="是否绘制指北针")
    include_scale: bool = Field(default=True, description="是否绘制比例尺")
    format: str = Field(default="png", description="导出格式: png / pdf / svg")
    paper_size: str = Field(default="screen", description="纸张尺寸: screen / A4 / A3")
    orientation: str = Field(default="landscape", description="方向: landscape / portrait")
    dpi: int = Field(default=96, ge=72, le=600, description="导出 DPI")


class ControlFloatingChartArgs(BaseModel):
    component_id: str = Field(..., description="目标图表面板组件 id（chart_panel 实例）")
    operation: str = Field(
        ...,
        description=(
            "操作：move / resize / pin / collapse / expand / close / restore / "
            "switch_chart_type / set_state / highlight"
        ),
    )
    state: str | None = Field(default=None, description="set_state 的目标状态（hidden/visible/collapsed/expanded/floating/docked/anchored）")
    x: float | None = Field(default=None, description="move 的像素 x（floating）")
    y: float | None = Field(default=None, description="move 的像素 y（floating）")
    anchor: str | None = Field(default=None, description="move 的锚点槽位（top-left 等，与 x/y 二选一）")
    width: float | None = Field(default=None, description="resize 的宽度")
    height: float | None = Field(default=None, description="resize 的高度")
    chart_type: str | None = Field(default=None, description="switch_chart_type 的图表 kind（bar/line/pie/donut/radar/rose/heat_matrix/…）")
    categories: OptStrListArg = Field(default=None, description="highlight 的联动高亮类别名列表")


def register_cartography_tools(registry: ToolRegistry):
    """注册制图工具"""

    @tool(registry, name="apply_layer_style",
    capabilities=['thematic_cartography'],
           description=(
               "为图层注入统一显示样式 (单色 / 描边 / 透明度) 并返回带样式 hint 的 GeoJSON。"
               "\n何时用：分析输出后给图层定型 (一次性单色覆盖整个图层)；"
               "区分主分析结果 vs 辅助底图 (用 group 字段)。"
               "\n何时不用：(1) 按属性值分级着色 (主题图) — 用 create_thematic_map；"
               "(2) 想做交互过滤 — 用 apply_layer_filter。"
               "\n关键约束：color 必须是 hex (#RRGGBB)；opacity 0-1；样式写入图层 paint（不改要素属性）。"
           ),
           args_model=ApplyStyleArgs,
           side_effect="state_mutation",
           network=False,
           deterministic=True,
           latency_class="fast",
           memory_class="medium",
           scale_class="medium",
           tags=("样式", "单色", "透明度", "描边", "style", "图层配色"),
           output_semantic_type="geojson_fc",
           result_size_policy="ref_offload",
           required_context=("map_state",),
           map_mutations=("style_layer",),
           failure_modes=("invalid_args",))
    def apply_layer_style(geojson: StrDictArg, color: str, opacity: float = 0.7, stroke_width: float = 2.0, group: str = "analysis") -> dict:
        try:
            data = _safe_parse_geojson(geojson)
            if not data:
                return {"error": "Invalid GeoJSON input"}
            
            # PR-C：样式是图层级意图，不再逐要素写 properties.fill_color。
            # 旧实现把颜色烙进每个要素：committed MapSpec 层的 paint 读不到它
            # （编译器只认 paint.color，层显示成转换器默认色），HUD-only 层的
            # coalesce(fill_color, style.color) 又让烙进去的要素色永远压过用户
            # 在样式面板里改的颜色。现在只返回 style_applied，由 dispatcher
            # 授权进 MapSpec 层 paint；用户 patch_layer_style 合并其上（user wins）。
            return {
                "geojson": data,
                "group": group,
                "style_applied": {
                    "color": color,
                    "opacity": opacity,
                    "stroke_width": stroke_width
                }
            }
        except (ValueError, TypeError, KeyError) as e:
            return {"error": str(e)}

    @tool(registry, name="create_thematic_map",
           tier=2,
           domains=["cartography", "mapspec"],
    capabilities=['thematic_cartography'],
           description=(
               "根据指定字段制作分层设色专题图 (Choropleth Map)，自动计算颜色级别。"
               "需要在各区/要素中心标注名称与数值（如区县名+数量）时，用 label_template "
               "参数（如 '{dt_name}：{school_count} 所'）—— 占位字段必须是要素属性里真实存在的字段。"
           ),
           args_model=ThematicMapArgs,
           side_effect="state_mutation",
           network=False,
           deterministic=True,
           latency_class="medium",
           memory_class="medium",
           scale_class="medium",
           tags=("专题图", "choropleth", "分层设色", "自然断裂", "分级", "调色板", "图例"),
           output_semantic_type="map_product",
           result_size_policy="ref_offload",
           required_context=("map_state",),
           map_mutations=("add_layer", "style_layer"),
           failure_modes=("invalid_args", "missing_data"))
    def create_thematic_map(geojson: StrDictArg, field: str, method: Optional[str] = None, k: Optional[int] = None, palette: Optional[str] = None, unit: Optional[str] = None, semantic_profile: OptDictArg = None, group: str = "analysis", label_template: Optional[str] = None) -> dict:
        try:
            data = _safe_parse_geojson(geojson)
            if not data:
                return {"error": "Invalid GeoJSON input"}

            # [NEW_FEATURE]（视觉闭环 QA Case 2 缺口 G）：组合文本注记 ——
            # 先派生 label_text 再出图；非法模板在改动任何状态之前结构化拒绝。
            label_spec = None
            if label_template is not None:
                from app.lib.cartography.label_template import apply_label_template

                label_spec, label_error = apply_label_template(data, label_template)
                if label_error is not None:
                    return label_error

            from app.services.cartography_service import CartographyService
            from app.lib.cartography.thematic_spec import build_graduated_spec

            # ADR-0207 量纲语义（additive）：目标字段的量纲判定来自语义画像
            # （可选）+ 有界值样本 + 字段名弱证据；GeoJSON 按 RFC 7946 §4
            # 默认 WGS84 地理坐标 —— 度级值冒充米制单位会得到
            # DEGREE_LIKE_METRIC 证据码。判定失败不阻断出图（fail-soft），
            # 证据码随 layer_meta 下发。
            #
            # F10（语义统一推导，design D1）：#1488 画像在此派生一次，随后
            # 与值/名称证据一并进入 `derive_semantic_inputs` 单一入口——
            # 此前 #1480/#1488 两引擎并发且互不协调的面成为历史。
            measurement_checks: list = []
            legend_unit = unit
            if legend_unit is not None:
                legend_unit = str(legend_unit)[:24]
            fs = None
            raw_values = [
                (f.get("properties") or {}).get(field)
                for f in (data.get("features") or [])
                if isinstance(f, dict)
            ]
            # GOAL 01（M5/G12）：量纲判定的 CRS 事实取数据真实声明
            # （geo_processor.extract_declared_crs 单一真相）；未声明按
            # RFC 7946 §4 规范缺省 WGS84 —— 此前硬编码 4326 使投影数据的
            # DEGREE_LIKE_METRIC 检查口径失真。
            try:
                from app.lib.geo_processor.core import extract_declared_crs
                from app.lib.gis.crs_safety import classify_crs

                _declared = extract_declared_crs(data) or ""
                # measurement 的 DEGREE_LIKE_METRIC 白名单是精确串匹配
                # （EPSG:4326/CRS84/…）—— URN 形态（urn:ogc:def:crs:EPSG::
                # 4326）会静默跳过该检查。地理 CRS（classify_crs 权威判定）
                # 一律用白名单代表值 4326 参检，投影 CRS 原样（不参检）。
                _data_crs = ("EPSG:4326" if classify_crs(_declared) == "geographic"
                             else (_declared or "EPSG:4326"))
            except Exception:  # noqa: BLE001 — CRS 提取失败按规范缺省
                _data_crs = "EPSG:4326"
            try:
                from app.lib.gis.measurement import (
                    CANONICAL_UNITS,
                    derive_field_semantics,
                    legend_unit_display,
                )
                from app.lib.gis.semantic_profile import SemanticDatasetProfile

                sem = None
                if isinstance(semantic_profile, dict):
                    try:
                        sem = SemanticDatasetProfile.model_validate(semantic_profile)
                    except Exception:  # noqa: BLE001 — 画像形状不符按缺省（弱证据兜底）
                        logger.warning(
                            "[create_thematic_map] semantic_profile 形状不符，忽略")
                roles: list = []
                has_temporal = False
                if sem is not None:
                    for a in sem.field_roles:
                        if a.field == field:
                            roles = list(a.roles or [])
                    has_temporal = any(
                        "temporal_dimension" in (a.roles or [])
                        for a in sem.field_roles
                    )
                fs = derive_field_semantics(
                    field, roles,
                    value_samples=raw_values,
                    has_temporal=has_temporal,
                    crs=_data_crs,
                    unit_override=(
                        unit if unit and str(unit) in CANONICAL_UNITS else ""
                    ),
                )
                measurement_checks.extend(dict(c) for c in fs.checks)
                # 图例单位：显式 unit（user-wins）> 派生 canonical 显示单位。
                if legend_unit is None and fs.unit:
                    legend_unit = legend_unit_display(fs.unit)
            except Exception as e:  # noqa: BLE001 — 语义推导绝不阻断出图
                logger.warning("[create_thematic_map] measurement derive skipped: %s", e)

            # F10 统一 adapter：dataset contract（fs）优先 + 值/名称证据补残
            # → grammar 词表投影 + data_kind 单点（grammar/resolver 共同消费；
            # 异常保守降级，绝不阻断出图）。披露/checks 并入 measurement_checks
            # 随 layer_meta 下发（no silent misleading map）。
            sem_inputs = None
            values = raw_values
            finite_values = [
                v for v in values if isinstance(v, (int, float))
                and not isinstance(v, bool)
            ]
            _dtype = (
                "int"
                if finite_values
                and all(float(v).is_integer() for v in finite_values)
                else "float"
            )
            try:
                from app.lib.cartography.semantic_inputs import derive_semantic_inputs

                sem_inputs = derive_semantic_inputs(
                    field,
                    value_samples=raw_values,
                    dtype=_dtype,
                    profile_semantics=fs,
                )
                for _d in sem_inputs.disclosures:
                    measurement_checks.append({
                        "code": "GRAMMAR_SEMANTIC_DISCLOSURE", "detail": _d,
                    })
                _seen_codes = {str(c.get("code")) for c in measurement_checks}
                for _c in sem_inputs.checks:
                    if str(_c.get("code")) not in _seen_codes:
                        measurement_checks.append(dict(_c))
                        _seen_codes.add(str(_c.get("code")))
            except Exception as exc:  # noqa: BLE001 - 规划失败不阻断出图
                # 保守降级必须披露（no silent misleading map）：推导失败的
                # 图按缺省 sequential 呈现，证据面如实记录失败（review P2-2）。
                logger.warning(
                    "[cartography] semantic inputs 推导失败（保守降级）: %s", exc)
                measurement_checks.append({
                    "code": "SEMANTIC_DERIVATION_FAILED",
                    "detail": (
                        "语义统一推导失败——保守按缺省 sequential 呈现"
                        f"（{type(exc).__name__}）；证据不足不虚构语义"),
                })

            # AC-03（ADR-0152，取代 ADR-0073 C3 的单点接线）：method/k/
            # palette/clip 全部由 resolve_symbology 唯一裁决（重尾→head_tail、
            # 近均匀→equal_interval、模板/显式偏好受尊重但受无障碍硬约束），
            # 裁决工件随结果下发（classification_plan 向后兼容保留）。
            # ADR-0207：量纲语义作为裁决证据（语义定族——category→定性、
            # signed_change→diverging center 0；显式 method 恒优先）。
            classification_plan = None
            decision = None
            grammar_decision_payload = None
            # ADR-0219 C3（grammar face 接线）：requirement 用户 pin 的
            # palette 在**两个 method 路径**合并（resolve 路径与显式
            # method 路径共用 palette 变量）——user pin（结构化用户真相）
            # 优先于工具参数（agent 转述），冲突只披露不静默（review P1#4：
            # 不能只在 method 缺省分支合并）。
            _rb_pins = _requirement_grammar_pins()
            _rb_pin_palette = _rb_pins.get("pinned_palette")
            if _rb_pin_palette and _rb_pin_palette != palette:
                measurement_checks.append({
                    "code": "requirement_palette_pin_applied",
                    "detail": (
                        f"requirement pin {_rb_pin_palette!r} 覆盖工具参数 "
                        f"{palette!r}（user-wins）"),
                })
                palette = _rb_pin_palette
            if method is None or method == "":
                from app.lib.cartography.model_library import CLASSIFICATION_METHODS
                from app.lib.cartography.symbology import (
                    symbology_decision_from_values,
                )

                # F10：data_kind / measurement_kind 从统一语义工件取出（此前
                # 是 #1480 infer 与 #1488 画像各推各的）。推导异常时退回
                # sequential（行为与现状一致，等效回滚开关）；最终 method/k/
                # palette 仍由 resolve_symbology 唯一裁决，grammar 只提供输入。
                data_kind = "sequential"
                if sem_inputs is not None and sem_inputs.data_kind:
                    data_kind = sem_inputs.data_kind
                _user_palette = palette  # 用户显式偏好（pin 已在上游合并）
                decision = symbology_decision_from_values(
                    finite_values,
                    requested_method=None,
                    requested_k=k,
                    requested_palette=_user_palette,
                    data_kind=data_kind,
                    measurement_kind=(
                        (sem_inputs.contract_measurement_kind or None)
                        if sem_inputs is not None else None
                    ),
                )
                method = decision.method
                k = decision.k
                palette = decision.palette or palette
                classification_plan = {
                    "method": decision.method,
                    "k": decision.k,
                    "reasons": decision.reasons,
                    "rejected": decision.rejected,
                    "authority": (
                        CLASSIFICATION_METHODS[decision.method].authority
                        if decision.method in CLASSIFICATION_METHODS else ""
                    ),
                    "source": decision.source,
                    "confidence": decision.confidence,
                    "clip_policy": decision.clip_policy,
                    "data_kind": data_kind,
                    # 兼容面（#1480 契约键形不变，含 rejected 落选者）+
                    # 新工件（semantic_inputs 全量证据，bounded）。
                    "grammar": {
                        "field": field,
                        "kind": (
                            sem_inputs.measurement_kind
                            if sem_inputs is not None else ""
                        ),
                        "source": (
                            sem_inputs.source if sem_inputs is not None else "fallback"
                        ),
                        "data_kind": data_kind,
                        "reasons": (
                            list(sem_inputs.evidence[:6])
                            if sem_inputs is not None else []
                        ),
                        "rejected": (
                            [dict(r) for r in sem_inputs.rejected_evidence[:4]]
                            if sem_inputs is not None else []
                        ),
                        "reason_codes": (
                            list(sem_inputs.reason_codes[:12])
                            if sem_inputs is not None else []
                        ),
                    },
                    "semantic_inputs": (
                        sem_inputs.to_bounded_dict()
                        if sem_inputs is not None else None
                    ),
                }
                # F10（M3）：完整 GrammarDecision 工件——表达/通道/图例/尺度
                # 一次求解，随结果下发；经 layer 兄弟键进入 review 对账。
                try:
                    from app.lib.cartography.grammar_propagation import (
                        decision_payload,
                    )
                    from app.lib.cartography.grammar_solver import (
                        FieldEvidence,
                        GrammarRequest,
                        solve_grammar,
                    )

                    _sample = _finite_floats(finite_values, cap=4096)
                    grammar_decision_payload = decision_payload(solve_grammar(
                        GrammarRequest(
                            geometry=_geometry_kind_of_features(
                                data.get("features") or []),
                            feature_count=len(data.get("features") or []),
                            fields=[FieldEvidence(
                                name=str(field),
                                dtype=_dtype,
                                values=_sample,
                                unique_count=(
                                    len(set(_sample)) if _sample else None
                                ),
                                derived_measurement=(
                                    sem_inputs.measurement_kind or None
                                ) if sem_inputs is not None else None,
                            )],
                            # ADR-0219 C3：requirement pin 经 grammar face
                            # 进入求解（表达/通道 pin + palette 同源）。
                            pinned_representation=(
                                _rb_pins.get("pinned_representation")),
                            pinned_channels=dict(
                                _rb_pins.get("pinned_channels") or {}),
                            pinned_palette=(
                                _user_palette
                                if isinstance(_user_palette, str) and _user_palette
                                else None
                            ),
                        )
                    ))
                except Exception as exc:  # noqa: BLE001 - 决策工件不阻断出图
                    logger.warning(
                        "[cartography] grammar decision solve skipped: %s", exc)

            # ADR-0078: legend_spec is the canonical thematic style — the single
            # source both the live MapSpec paint and the <ThematicLegend> overlay
            # derive from. Built through ONE classification (CartographyService
            # stays the engine; the canonical builder delegates to classify, then
            # resolves palette + filters finite values once). For non-lisa we
            # classify exactly once via build_graduated_spec and synthesize the
            # legacy `style_def` view from it (no double Jenks pass).
            legend_spec = None
            style_def = None
            if method == "lisa":
                style_def = CartographyService.build_thematic_style(
                    geojson=data, field=field, method="lisa", k=k, palette=palette
                )
                legend_spec = CartographyService.build_legend_spec(style_def, palette=palette)
                if legend_spec is not None and legend_unit:
                    # LISA 用制图学固定语义色，但专题字段单位仍随图例下发
                    # （review P3：unit 参数在 lisa 路径不得静默失效）。
                    legend_spec.setdefault("unit", legend_unit)
            elif (
                decision is not None
                and decision.diverging_center is not None
            ):
                # ADR-0207：带符号变化 → divergent 表达（中心 0）。值样本
                # 跨 0 时才切换（全正/全负的"变化率"没有符号结构可编码，
                # 留在 graduated；切换只在无显式 method 时可达——上方裁决块
                # 才会产出 diverging_center）。
                from app.lib.cartography.thematic_spec import (
                    build_divergent_spec,
                    finite_numbers,
                )

                div_values = [
                    (f.get("properties") or {}).get(field)
                    for f in (data.get("features") or [])
                    if isinstance(f, dict)
                ]
                nums = finite_numbers(div_values)
                if nums and min(nums) < 0 < max(nums):
                    legend_spec = build_divergent_spec(
                        nums, field=field,
                        center=float(decision.diverging_center),
                        palette=palette or "RdBu",
                        unit=legend_unit,
                    )
                if legend_spec is None:
                    # 值域无符号结构：回落 graduated（同 master 行为；
                    # decision 置空避免「决策 diverging / 实图 graduated」
                    # 的证据不一致）。
                    decision = None
                    method = None
                    k = None
                    # F10（review P2-1）：同证据一致性纪律适用于 grammar
                    # 决策工件——diverging 前提不成立即撤回，不留下与实图
                    # 矛盾的 layer 级证据（统一语义后此路径对 auto 分支
                    # 结构性不可达：contract/值证据的 signed_change 都要求
                    # 值域跨 0；此处为防御性保留）。
                    grammar_decision_payload = None
                    measurement_checks.append({
                        "code": "GRAMMAR_SEMANTIC_DISCLOSURE",
                        "detail": "值域无符号结构，diverging 前提不成立——"
                                  "回落 graduated（grammar 决策工件撤回）",
                    })
                    legend_spec = build_graduated_spec(
                        data, field=field, method=None, k=None,
                        palette=palette, unit=legend_unit,
                    )
                else:
                    style_def = {
                        "type": "divergent",
                        "field": field,
                        "min": legend_spec.get("min"),
                        "max": legend_spec.get("max"),
                        "center": legend_spec.get("center"),
                        "colors": legend_spec.get("palette_colors", []),
                    }
            else:
                # method 在上方裁决块必然已定（含证据不足的 equal_interval
                # 保守默认）——无硬编码兜底。
                legend_spec = build_graduated_spec(
                    data, field=field, method=method, k=k, palette=palette,
                    decision=decision, unit=legend_unit,
                )
                if legend_spec is not None:
                    style_def = {
                        "type": "choropleth",
                        "field": field,
                        "breaks": legend_spec.get("breaks", []),
                        "colors": legend_spec.get("palette_colors", []),
                        "legend_labels": legend_spec.get("labels", []),
                    }

            return_dict = {
                "geojson": data,  # 原始要素不变；仅 label_template 派生 label_text 属性
                "group": group,
                "style": style_def,
            }
            if label_spec is not None:
                return_dict["label"] = label_spec
            if classification_plan is not None:
                if legend_spec is not None and legend_spec.get("type") == "divergent":
                    # 证据一致性（review P2）：实图走 divergent 表达时在
                    # classification_plan 显式标注，避免「plan 写分级法 /
                    # 实图 diverging」的各说各话。
                    classification_plan = dict(classification_plan)
                    classification_plan["expression"] = "divergent"
                return_dict["classification_plan"] = classification_plan
            if legend_spec is not None:
                return_dict["legend_spec"] = legend_spec
                return_dict["layer_meta"] = {
                    "title": f"{field} 专题图",
                    "display_hints": _thematic_display_hints(data),
                }
                # F10（M9）：grammar 尺度带的渲染建议随 layer_meta 下发
                # （advisory——渲染端按现状落地，非阻断契约）。
                if grammar_decision_payload is not None:
                    _scale = grammar_decision_payload.get("scale") or {}
                    _vh = _scale.get("visibility_hints")
                    if isinstance(_vh, dict) and _vh:
                        return_dict["layer_meta"]["scale_visibility_hints"] = dict(_vh)
                        return_dict["layer_meta"]["scale_tier"] = _scale.get("tier")
                if measurement_checks:
                    return_dict["layer_meta"]["measurement_checks"] = measurement_checks
            if decision is not None:
                # SymbologyDecision 一等工件：随结果下发（QA 反查/项目记忆/
                # 09 线自愈的 rejected[] 动作清单）。
                return_dict["symbology_decision"] = decision.to_dict()
            if grammar_decision_payload is not None:
                # F10（M3）：「为何这样画」的语法决策一等工件（版本化+指纹），
                # 供 layer 兄弟键存续与 review 对账（grammar_propagation）。
                return_dict["grammar_decision"] = grammar_decision_payload
            return return_dict
        except (ValueError, TypeError, KeyError) as e:
            logger.error(f"Error creating thematic map: {e}")
            return {"error": str(e)}

    @tool(registry, name="bivariate_choropleth",
           tier=2,
           domains=["cartography", "mapspec"],
    capabilities=['thematic_cartography'],
           description=(
               "制作 3×3 双变量分级设色专题图（Bivariate Choropleth）：两个数值字段各自三分位（低/中/高）联合落格，"
               "映射标准双变量色阵（如 BiPurpleOrange 橙-紫混阵），图面角落出双轴箭头 3×3 矩阵图例。"
               "✅ 用于：双指标联合分布制图（如人均 GDP × 预期寿命、城镇化率 × 受教育年限）。"
               "输出自带 bivariate_choropleth 显示契约——落图即正确着色与矩阵图例，图例色块支持点击过滤联动。"
               "\n❌ 不要用于：单指标分级 — 用 create_thematic_map；连续场 — 用 idw_contours。"
               "\n关键约束：两字段必须不同且为数值；缺失任一指标的要素自动中性降级（不计入分类）。"
           ),
           param_descriptions={
               "geojson": "面要素集 GeoJSON 或引用(ref:xxx)，须含两个数值属性字段",
               "field_x": "X 轴数值字段（矩阵横向，如人均 GDP 字段名）",
               "field_y": "Y 轴数值字段（矩阵纵向，如预期寿命字段名）",
               "label_x": "X 轴显示名（缺省用字段名）",
               "label_y": "Y 轴显示名（缺省用字段名）",
               "n": "每轴分位类数（默认 3，即 3×3 矩阵）",
               "matrix": "色阵名（默认 BiPurpleOrange——地图学标准橙紫双变量阵）",
           },
           side_effect="deterministic_compute",
           network=False,
           deterministic=True,
           latency_class="medium",
           memory_class="medium",
           scale_class="medium",
           tags=("双变量", "bivariate", "choropleth", "分级设色", "矩阵图例", "3x3"),
           output_semantic_type="geojson_fc",
           result_size_policy="ref_offload",
           failure_modes=("invalid_args", "missing_data"))
    def bivariate_choropleth(geojson: StrDictArg, field_x: str, field_y: str, label_x: str = "", label_y: str = "", n: int = 3, matrix: str = "BiPurpleOrange") -> dict:
        try:
            data = _safe_parse_geojson(geojson)
            if not data:
                return {"error": "Invalid GeoJSON input"}
            from app.lib.geo_analysis.bivariate_choropleth import bivariate_choropleth_product
            res = bivariate_choropleth_product(
                data, field_x=str(field_x), field_y=str(field_y),
                label_x=str(label_x or ""), label_y=str(label_y or ""),
                n=int(n or 3), matrix=str(matrix or "BiPurpleOrange"),
            )
            if not res.success:
                return std_error_response(
                    res.summary, code="VALIDATION_ERROR",
                    error_type=res.error_type or "ValueError",
                    correction_hint=res.correction_hint,
                )
            return res.data
        except (ValueError, TypeError, KeyError) as e:
            logger.error(f"Error creating bivariate choropleth: {e}")
            return {"error": str(e)}

    @tool(registry, name="create_3d_extrusion_map",
    capabilities=['thematic_cartography'],
           description=(
               "制作 3D 挤出立体多边形专题图（extrusion_3d）。"
               "\n✅ 用于：以高度（米）直观表达要素的数值大小（如各区人口总量、GDP总量、建筑高度等），"
               "辅以专题设色与 3D 相机视角推荐。"
               "\n支持高度与颜色独立双通道（例如：高度=GDP总量，颜色=人均GDP）。"
           ),
           tier=2, domains=["report"],
           param_descriptions={
               "geojson": "多边形面要素 GeoJSON 或引用 (ref:xxx)",
               "height_field": "用于驱动挤出高度的数值属性字段",
               "color_field": "可选：用于专题填色的属性字段（缺省与 height_field 相同）",
               "height_unit": "高度物理/统计单位（如 '人', '亿元', 'm'），默认 'm'",
               "transform": "高度归一化数学变换：'linear', 'sqrt', 'log1p'，默认 'linear'",
               "min_visual_height_m": "最小可视高度（米），默认 10.0",
               "max_visual_height_m": "最大可视高度（米），默认 5000.0",
               "palette": "色板名称，留空 = 引擎按数据类型×上下文裁决（默认 Oranges 语义由引擎按可分辨性保底）",
               "k": "颜色分级数，留空 = 引擎按 n/密度/色带可分辨上限裁决（3-7）",
               "method": "颜色分类方法：'natural_breaks', 'equal_interval', 'quantiles' 等；留空 = 引擎按分布裁决",
               "group": "图层分组，默认 'analysis'",
               "elevation_ref": "可选：高度字段来源数据的证据 ref（ref:xxx），用于垂直证据溯源；留空 = 属性字段自证",
           },
           side_effect="state_mutation",
           network=False,
           deterministic=True,
           latency_class="medium",
           memory_class="medium",
           scale_class="medium",
           tags=("3d", "挤出", "立体", "extrusion", "高度", "专题图"),
           output_semantic_type="map_product",
           result_size_policy="ref_offload",
           crs_semantics="wgs84",
           required_context=("map_state",),
           map_mutations=("add_layer", "style_layer"),
           failure_modes=("invalid_args", "missing_data"))
    def create_3d_extrusion_map(
        geojson: StrDictArg,
        height_field: str,
        color_field: Optional[str] = None,
        height_unit: str = "m",
        transform: str = "linear",
        min_visual_height_m: float = 10.0,
        max_visual_height_m: float = 5000.0,
        palette: Optional[str] = "Oranges",
        k: Optional[int] = 5,
        method: Optional[str] = None,
        group: str = "analysis",
        elevation_ref: Optional[str] = None,
    ) -> dict:
        try:
            data = _safe_parse_geojson(geojson)
            if not data:
                return {"error": "Invalid GeoJSON input"}

            features = data.get("features") or []
            if not features:
                return {"error": "GeoJSON contains no features"}

            # Validate geometry category
            from app.services.analysis_cartography_converter import _infer_geometry_category
            geom_cat, _ = _infer_geometry_category(data)
            if geom_cat != "polygon":
                return {"error": f"3D 挤出图层需要多边形面要素 (Polygon)，当前几何类型为 {geom_cat or 'unknown'}"}

            c_field = color_field or height_field

            from app.lib.cartography.extrusion_model import (
                analyze_height_field_distribution,
            )
            from app.lib.cartography.thematic_spec import build_graduated_spec

            height_values = [
                f.get("properties", {}).get(height_field)
                for f in features
                if isinstance(f, dict)
            ]
            ext_stats = analyze_height_field_distribution(height_values)
            if not ext_stats.get("valid"):
                return {"error": f"高度字段 '{height_field}' 不存在或无有效数值"}

            # AC-03：method 缺省由 resolve_symbology 裁决（原 natural_breaks
            # 硬编码销项）；palette 缺省同由引擎按上下文/色盲安全裁决。
            m = method
            color_values = [
                f.get("properties", {}).get(c_field)
                for f in features
                if isinstance(f, dict)
            ]
            # F10（M1 调用点迁移）：颜色通道语义统一推导——signed_change →
            # diverging 族、category → qualitative；异常保守降级 sequential，
            # 绝不阻断出图。显式 method/palette 仍由用户优先。
            _sem_inputs = None
            try:
                from app.lib.cartography.semantic_inputs import derive_semantic_inputs
                _sem_inputs = derive_semantic_inputs(
                    str(c_field), value_samples=color_values)
            except Exception as exc:  # noqa: BLE001 - 语义推导不阻断出图
                logger.warning(
                    "[create_extrusion_layer] semantic inputs 推导失败: %s", exc)
            _dec = None
            if m is None or palette is None:
                from app.lib.cartography.symbology import symbology_decision_from_values
                _dec = symbology_decision_from_values(
                    [v for v in color_values if isinstance(v, (int, float))
                     and not isinstance(v, bool)],
                    requested_method=m,
                    requested_k=k,
                    requested_palette=palette,
                    data_kind=(
                        _sem_inputs.data_kind
                        if _sem_inputs is not None and _sem_inputs.data_kind
                        else "sequential"
                    ),
                    measurement_kind=(
                        (_sem_inputs.contract_measurement_kind or None)
                        if _sem_inputs is not None else None
                    ),
                )
                if m is None:
                    m = _dec.method
            legend_spec = build_graduated_spec(
                data, field=c_field, method=m, k=k, palette=palette,
                decision=_dec,
            )

            # ADR-0095 Decision 2.3: When height and color channels differ, emit height scale legend
            height_legend = None
            if c_field != height_field:
                min_v = float(ext_stats.get("min", 0.0))
                max_v = float(ext_stats.get("max", 1.0))
                min_h = float(min_visual_height_m)
                max_h = float(max_visual_height_m)
                span = max(max_v - min_v, 0.0)

                quantiles = [0.0, 0.25, 0.50, 0.75, 1.0]
                stops = []
                for q in quantiles:
                    if transform == "log1p":
                        domain_val = min_v + ((1.0 + span) ** q - 1.0)
                    elif transform == "sqrt":
                        domain_val = min_v + (q ** 2) * span
                    else:
                        domain_val = min_v + q * span
                    vis_h = round(min_h + q * (max_h - min_h), 1)
                    stops.append({
                        "value": round(domain_val, 2),
                        "height_m": vis_h,
                        "label": f"{domain_val:g} {height_unit} → {vis_h:g}m".strip(),
                    })

                height_legend = {
                    "type": "height_scale",
                    "field": height_field,
                    "unit": height_unit,
                    "min_value": min_v,
                    "max_value": max_v,
                    "min_height_m": min_h,
                    "max_height_m": max_h,
                    "transform": transform,
                    "title": f"{height_field} 高度标尺",
                    "stops": stops,
                }

            style_def = {
                "type": "fill-extrusion",
                "field": c_field,
                "height_field": height_field,
                "breaks": legend_spec.get("breaks", []) if legend_spec else [],
                "colors": legend_spec.get("palette_colors", []) if legend_spec else [],
                "legend_labels": legend_spec.get("labels", []) if legend_spec else [],
            }

            title_str = (
                f"{height_field} 3D 挤出立体图"
                if c_field == height_field
                else f"{height_field} (高度) × {c_field} (颜色) 3D 挤出图"
            )

            extrusion_meta = {
                "height_field": height_field,
                "color_field": c_field,
                "height_unit": height_unit,
                "transform": transform,
                "min_visual_height_m": min_visual_height_m,
                "max_visual_height_m": max_visual_height_m,
                "stats": ext_stats,
            }
            # ADR-0199：垂直证据溯源 ref（高度字段来源数据）—— 挤出证据门控
            # 与质量门据此区分"有证据挤出"与"无证据挤出"。
            if elevation_ref:
                extrusion_meta["elevation_ref"] = str(elevation_ref)
            if height_legend is not None:
                extrusion_meta["height_legend"] = height_legend

            return_dict = {
                "geojson": data,
                "type_hint": "extrusion_3d",
                "group": group,
                "style": style_def,
                "metadata": {
                    "extrusion": extrusion_meta,
                },
                "recommended_view": {
                    "pitch": 45.0,
                    "bearing": -15.0,
                },
                "layer_meta": {
                    "title": title_str,
                },
            }
            if legend_spec is not None:
                return_dict["legend_spec"] = legend_spec
            if height_legend is not None:
                return_dict["height_legend"] = height_legend

            return return_dict
        except (ValueError, TypeError, KeyError) as e:
            logger.error(f"Error creating 3D extrusion map: {e}")
            return {"error": str(e)}

    @tool(registry, tier=2, domains=["report"], name="export_thematic_map",
    anti_examples=("工作区状态快照存档（用 save_workspace_snapshot）",),
    capabilities=['map_export_publishing'],
           description=(
               "当用户请求导出精美地图、制图排版、保存当前地图视图为图片或 PDF 时调用。"
               "该工具会指挥前端抽取当前地图画面，叠加指北针、比例尺、图例，并合成带标题的高质量图件。"
               "支持 PNG / PDF / SVG 三种格式，可指定 A4/A3 纸张方向和高 DPI（300 即印刷级）。"
               "\n何时用：用户说『导出』『保存地图』『出一张高清图』『打印用的 A4』。"
               "\n何时不用：要批量导出多张图 — 用 export_batch_maps。"
               "\n关键约束：dpi>300 文件会非常大；svg 是把 PNG 嵌入 SVG 容器（兼容 Illustrator/Inkscape）。"
           ),
           args_model=ExportMapArgs,
           side_effect="artifact_creation",
           network=False,
           deterministic=True,
           latency_class="fast",
           memory_class="light",
           scale_class="medium",
           tags=("导出", "出图", "打印", "pdf", "png", "svg", "制图排版", "高清"),
           output_semantic_type="map_product",
           result_size_policy="inline_small",
           required_context=("map_state",),
           map_mutations=("map_product",),
           data_mutations=("artifact_write",),
           failure_modes=("invalid_args",))
    async def export_thematic_map(
        title: str,
        subtitle: str = "",
        include_legend: bool = True,
        include_compass: bool = True,
        include_scale: bool = True,
        dark_mode: bool = True,
        format: str = "png",
        paper_size: str = "screen",
        orientation: str = "landscape",
        dpi: int = 96,
        fit_to_frame: bool = True,
        color_mode: str = "srgb",
        frames: OptDictListArg = None,
        session_id: str = "",
    ) -> dict:
        fmt = (format or "png").lower().strip()
        if fmt not in ("png", "pdf", "svg"):
            fmt = "png"
        # ADR-0157 P5：出版档色彩模式归一 —— 非法值回 srgb（不静默改语义，
        # 前端对 'srgb'|'cmyk' 之外的颜色同样按默认处理，这里先归一口径）。
        cm = (color_mode or "srgb").lower().strip()
        if cm not in ("srgb", "cmyk"):
            cm = "srgb"
        # V5（ADR-0118 D8）：frames 归一/确定性拒绝 —— 非法帧 fail-loud，
        # 不静默丢帧；上限 50 与前端 frame-composer 对齐。
        norm_frames: list[dict] | None = None
        if frames:
            if not isinstance(frames, list) or len(frames) > 50:
                return {"success": False, "error": "frames 必须是 ≤50 的列表",
                        "correction_hint": "每帧 {title?, where?: {layerId, field, equal}, extent?: [w,s,e,n]}"}
            norm_frames = []
            for i, fr in enumerate(frames):
                if not isinstance(fr, dict):
                    return {"success": False, "error": f"frames[{i}] 不是对象"}
                allowed = {"title", "where", "extent", "projection"}
                unknown = set(fr) - allowed
                if unknown:
                    return {"success": False,
                            "error": f"frames[{i}] 含未支持字段: {sorted(unknown)}",
                            "correction_hint": f"允许字段: {sorted(allowed)}；projection=cartogram 将诚实降级（未实现变形）"}
                where = fr.get("where")
                if where is not None and not (
                    isinstance(where, dict)
                    and isinstance(where.get("layerId"), str)
                    and isinstance(where.get("field"), str)
                ):
                    return {"success": False,
                            "error": f"frames[{i}].where 需要 {{layerId, field, equal}}"}
                extent = fr.get("extent")
                if extent is not None and not (
                    isinstance(extent, list) and len(extent) == 4
                    and all(isinstance(v, (int, float)) for v in extent)
                ):
                    return {"success": False,
                            "error": f"frames[{i}].extent 需要 [w,s,e,n] 四数"}
                norm_frames.append({k: v for k, v in fr.items() if v is not None})
        ps = (paper_size or "screen").lower().strip()
        if ps not in ("screen", "a4", "a3"):
            ps = "screen"
        # 前端 ExportOptions.paperSize 类型是 'screen' | 'A4' | 'A3'，标准化大小写
        ps_frontend = {"a4": "A4", "a3": "A3"}.get(ps, "screen")
        ori = (orientation or "landscape").lower().strip()
        if ori not in ("landscape", "portrait"):
            ori = "landscape"

        from app.lib.cartography.publication_constraint_layout import (
            BROWSER_EXPORT_CONSTRAINT_NOTE,
        )

        # G04（#1999）：显式打印档（A4/A3）在任务创建时对会话 MapSpec 组件
        # 真实求解（solve_layout_v5 唯一求解器），结果随任务下发前端画布链
        # 应用；屏幕档保持诚实 not_evaluated。
        fe_constraint: dict = {}
        if ps in ("a4", "a3"):
            page_profile = f"{ps}_{ori}"
            components = await _session_layout_components(session_id)
            constraint_report, fe_constraint = _print_constraint_payload(
                components, page_profile,
            )
            constraint_status: str = constraint_report["constraint_layout"]
            if constraint_status == "evaluated":
                note = (
                    f"constraint_layout=evaluated（page_profile={page_profile}，"
                    "solve_layout_v5 已在任务创建时对会话组件求解；"
                    "前端导出副本按 zones 应用，用户锁优先）。"
                )
            else:
                note = (
                    f"constraint_layout=not_evaluated（{constraint_report.get('reason')}）："
                    "本次打印档未运行出版约束求解，不能称为出版级约束版面成功。"
                )
        else:
            constraint_status = "not_evaluated"
            constraint_report = {
                "constraint_layout": "not_evaluated",
                "reason": "page_profile_absent",
            }
            note = BROWSER_EXPORT_CONSTRAINT_NOTE

        return {
            "status": "export_task_created",
            "command": "export_map",
            "constraint_layout": constraint_status,
            "constraint_layout_report": constraint_report,
            "publication_note": note,
            "params": {
                "title": title,
                "subtitle": subtitle,
                "include_legend": include_legend,
                "include_compass": include_compass,
                "include_scale": include_scale,
                "dark_mode": dark_mode,
                "format": fmt,
                "paperSize": ps_frontend,
                "orientation": ori,
                "dpi": dpi,
                "fit_to_frame": bool(fit_to_frame),
                "color_mode": cm,
                **({"page_profile": page_profile} if ps in ("a4", "a3") else {}),
                **({"constraint_layout": fe_constraint} if fe_constraint else {}),
                **({"frames": norm_frames} if norm_frames else {}),
            },
            "system_message": (
                f"已将 {fmt.upper()} 导出任务发送至前端 (paper={ps_frontend}, orientation={ori}, dpi={dpi}"
                + (f", {len(norm_frames)} 帧" if norm_frames else "")
                + (", 出版档 cmyk：出血+裁切线" if cm == "cmyk" else "") + ")！"
                "前端合成排版（含指北针、比例尺、图例）需要两到三秒时间，"
                "合成完成后将自动通过 `[系统通知]` 回传带有下载安全链接的高清成果。"
                "请直接告知用户你正在制图排版合成..."
                + note
            ),
        }

    @tool(registry, tier=2, domains=["report"], name="export_batch_maps",
    capabilities=['map_export_publishing'],
           description=(
               "批量导出多张地图：按 titles 顺序依次触发导出，每张都用同样的排版/纸张/DPI 设置。"
               "\n何时用：『把当前结果做成 3 张图：总览、北部、南部』『按图层各导一张』。"
               "\n何时不用：只需要一张图 — 用 export_thematic_map。"
               "\n关键约束：批量导出会按队列依次执行，每张约 2-3 秒；前端会自动等前一张完成才开始下一张。"
               "如需每张不同视角（『总览/北部/南部』），传 views 参数（与 titles 一一对应），"
               "导出之间会自动 fly_to 到对应视图；不需要切视图就不用传。"
           ),
           args_model=ExportBatchMapsArgs,
           side_effect="artifact_creation",
           network=False,
           deterministic=True,
           latency_class="fast",
           memory_class="light",
           scale_class="medium",
           tags=("批量导出", "多张图", "导出队列", "出图", "批量制图"),
           output_semantic_type="map_product",
           result_size_policy="inline_small",
           required_context=("map_state",),
           map_mutations=("map_product", "camera"),
           data_mutations=("artifact_write",),
           failure_modes=("invalid_args", "partial_coverage"))
    async def export_batch_maps(
        titles: list[str],
        views: OptDictListArg = None,
        subtitle: str = "",
        include_legend: bool = True,
        include_compass: bool = True,
        include_scale: bool = True,
        format: str = "png",
        paper_size: str = "screen",
        orientation: str = "landscape",
        dpi: int = 96,
        session_id: str = "",
    ) -> dict:
        if not titles:
            return {"error": "titles 不能为空"}
        fmt = (format or "png").lower().strip()
        if fmt not in ("png", "pdf", "svg"):
            fmt = "png"
        ps = (paper_size or "screen").lower().strip()
        if ps not in ("screen", "a4", "a3"):
            ps = "screen"
        ps_frontend = {"a4": "A4", "a3": "A3"}.get(ps, "screen")
        ori = (orientation or "landscape").lower().strip()
        if ori not in ("landscape", "portrait"):
            ori = "landscape"

        # G04（#1999）：批量打印档同单张口径 —— 任务创建时真实求解一次，
        # 逐张任务共享同一份 zones（同一会话组件面）。
        fe_constraint: dict = {}
        if ps in ("a4", "a3"):
            page_profile = f"{ps}_{ori}"
            components = await _session_layout_components(session_id)
            constraint_report, fe_constraint = _print_constraint_payload(
                components, page_profile,
            )
            constraint_status: str = constraint_report["constraint_layout"]
            note = (
                f"constraint_layout={constraint_status}"
                + (f"（page_profile={page_profile}）" if constraint_status == "evaluated"
                   else f"（{constraint_report.get('reason')}）")
                + "。"
            )
        else:
            constraint_status = "not_evaluated"
            constraint_report = {
                "constraint_layout": "not_evaluated",
                "reason": "page_profile_absent",
            }
            note = ""

        commands = []
        # #725: per-export views emit an interleaved fly_to before each
        # export — the advertised 『总览/北部/南部』 scenario previously
        # produced N identical maps (title-only variation).
        normalized_views: list[dict | None] = list(views or [])
        if len(normalized_views) == 1 and len(titles) > 1:
            normalized_views = normalized_views * len(titles)
        if views and len(normalized_views) != len(titles):
            return {"error": f"views 数量 ({len(normalized_views)}) 必须与 titles 数量 ({len(titles)}) 一一对应或省略"}
        for idx, title in enumerate(titles):
            view = normalized_views[idx] if idx < len(normalized_views) else None
            if isinstance(view, dict) and isinstance(view.get("center"), (list, tuple)) \
                    and len(view["center"]) >= 2 and isinstance(view.get("zoom"), (int, float)):
                commands.append({
                    "command": "fly_to",
                    "params": {
                        key: view[key]
                        for key in ("center", "zoom", "bearing", "pitch") if key in view
                    },
                })
            commands.append({
                "command": "export_map",
                "params": {
                    "title": title,
                    "subtitle": subtitle,
                    "include_legend": include_legend,
                    "include_compass": include_compass,
                    "include_scale": include_scale,
                    "dark_mode": True,
                    "format": fmt,
                    "paperSize": ps_frontend,
                    "orientation": ori,
                    "dpi": dpi,
                    **({"page_profile": page_profile} if ps in ("a4", "a3") else {}),
                    **({"constraint_layout": fe_constraint} if fe_constraint else {}),
                },
            })

        from app.lib.cartography.publication_constraint_layout import (
            BROWSER_EXPORT_CONSTRAINT_NOTE,
        )

        return {
            "status": "export_batch_task_created",
            "constraint_layout": constraint_status,
            "constraint_layout_report": constraint_report,
            "publication_note": note or BROWSER_EXPORT_CONSTRAINT_NOTE,
            "commands": commands,
            # count = 导出张数（fly_to 视图切换指令不计入）
            "count": sum(1 for c in commands if c["command"] == "export_map"),
            "system_message": (
                f"已将 {sum(1 for c in commands if c['command'] == 'export_map')} 张地图的批量导出任务发送至前端，将按顺序合成。"
                "每张完成后都会通过 `[系统通知]` 回传一条带下载链接的提示。"
                "请告知用户『批量制图开始，预计耗时约 N 秒』并耐心等待结果。"
                + (note or BROWSER_EXPORT_CONSTRAINT_NOTE)
            ),
        }

    @tool(registry, tier=2, domains=["report"], name="control_floating_chart",
    capabilities=['thematic_cartography'],
    side_effect="state_mutation",
    tags=('浮动图表', '图表控制', 'chart_panel', '面板'),
           args_model=ControlFloatingChartArgs,
           description=(
               "控制地图上已存在的浮动统计图表面板（chart_panel）：移动/缩放/折叠/关闭/"
               "恢复/切换图表类型/联动高亮地图要素。与用户手动拖拽完全等价"
               "（同一份组件状态），用户随时可以覆盖你的调整。"
               "\n何时用：用户说『把图表挪到右下角』『把柱状图换成饼图』『关掉那个图』"
               "『图表挡住图例了』『高亮图表里的北区』。"
               "\n何时不用：要新建图表 —— 用 generate_chart；要调整图层 —— 用 layer 工具。"
               "\n关键约束：hidden 态只能先 restore 回 visible；非法状态迁移会被拒绝。"
           ))
    def control_floating_chart(
        component_id: str,
        operation: str,
        state: str | None = None,
        x: float | None = None,
        y: float | None = None,
        anchor: str | None = None,
        width: float | None = None,
        height: float | None = None,
        chart_type: str | None = None,
        categories: OptStrListArg = None,
    ) -> dict:
        op = (operation or "").strip().lower()
        params: dict = {"componentId": component_id}

        # 服务端合法性预检（词表与状态机真值在 chart_kinds 单一权威）
        if op == "set_state":
            st = (state or "").strip().lower()
            from app.lib.cartography.chart_kinds import CHART_STATES
            if st not in CHART_STATES:
                return {"error": f"未知图表状态 '{state}'，可选：{', '.join(sorted(CHART_STATES))}"}
            params["state"] = st
            command = "chart_set_state"
        elif op == "collapse":
            params["state"] = "collapsed"
            command = "chart_set_state"
        elif op == "expand":
            params["state"] = "expanded"
            command = "chart_set_state"
        elif op == "close":
            command = "chart_close"
        elif op == "restore":
            command = "chart_restore"
        elif op == "pin":
            params["state"] = "floating"
            command = "chart_set_state"
        elif op == "move":
            if x is None and anchor is None:
                return {"error": "move 需要 x/y（自由定位）或 anchor（槽位）之一"}
            if x is not None:
                params["x"] = x
                params["y"] = y if y is not None else 0
            if anchor is not None:
                params["anchor"] = anchor
            command = "chart_move"
        elif op == "resize":
            if width is None:
                return {"error": "resize 需要 width"}
            params["width"] = width
            if height is not None:
                params["height"] = height
            command = "chart_resize"
        elif op == "switch_chart_type":
            ct = (chart_type or "").strip().lower()
            from app.lib.cartography.chart_kinds import resolve_chart_kind, CHART_KINDS
            resolved = resolve_chart_kind(ct)
            if resolved is None:
                return {"error": f"未知图表类型 '{chart_type}'"}
            native_ids = {k.id for k in CHART_KINDS if k.live_engine != "planned"}
            if resolved.id not in native_ids:
                return {"error": f"图表类型 '{resolved.id}' 尚未实现（planned）—— 请改用 box_plot 或 histogram"}
            params["chartType"] = resolved.id
            command = "chart_switch_type"
        elif op == "highlight":
            if not categories:
                return {"error": "highlight 需要 categories（类别名列表）"}
            params["categories"] = [str(c)[:64] for c in categories][:20]
            command = "chart_highlight"
        else:
            return {"error": f"未知操作 '{operation}'（可选：move/resize/pin/collapse/expand/close/restore/switch_chart_type/set_state/highlight）"}

        return {
            "status": "chart_command_created",
            "command": command,
            "params": params,
            "system_message": (
                f"已发送图表控制指令（{op}）至前端，将作用于组件 {component_id}。"
                "用户手动的拖拽/折叠始终优先 —— 若用户随后调整，以用户为准。"
            ),
        }
