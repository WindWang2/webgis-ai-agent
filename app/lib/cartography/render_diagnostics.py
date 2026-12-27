"""Render Diagnostics Contract V5 (ADR-0118 D1).

唯一权威的渲染/导出降级诊断词表。任何 renderer / exporter 在产物
无法忠实表达 spec 语义时，必须发出结构化诊断而不是静默降级或伪成功。

三层消费（同一词表，不另造第二词表）：
1. 后端导出孪生（mapspec_to_svg / report 链）编译期诊断；
2. 前端 exporter（ExportDegradation，经 component-catalog.generated.json
   的 ``renderDiagnostics`` 段对齐 —— registry-parity 测试锁定子集关系）；
3. ``POST /api/v1/export`` sidecar 持久化（导出证据锚点）。

本模块是**词表与载荷形状**的唯一真相；不承载渲染逻辑。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

#: 诊断严重级（封闭词表）。error = 产物与 spec 语义明显不符；
#: warning = 有损降级；info = 忠实但需要读者知晓的披露。
DIAGNOSTIC_SEVERITIES = ("info", "warning", "error")

#: 单次导出诊断条目上限（防诊断本身变成 DoS 载荷）。
MAX_DIAGNOSTICS_PER_EXPORT = 64
#: detail 文本上限（与前端 ExportDegradation.detail ≤200 对齐）。
MAX_DETAIL_CHARS = 200
#: layer_id / component_id 文本上限（外部提交的标识符同样有界入库）。
MAX_ID_CHARS = 200


@dataclass(frozen=True)
class RenderDiagnosticSpec:
    """单个诊断码的权威元数据。"""

    code: str
    severity: str
    #: 中文用户可读模板（{detail} 为可选插值位）。
    message: str


#: 权威词表。新增码必须： severity 恰当、message 中文、并被对应渲染/导出
#: 路径真实发射（禁止无发射器的死码 —— 死码由测试锁定为空）。
RENDER_DIAGNOSTICS: Dict[str, RenderDiagnosticSpec] = {
    spec.code: spec
    for spec in (
        # —— 前端既有词表（ExportDegradation）升为权威 ——
        RenderDiagnosticSpec(
            "chart_ref_unavailable", "warning",
            "图表组件引用的数据在导出时不可用，图表未进入导出件",
        ),
        RenderDiagnosticSpec(
            "table_ref_unavailable", "warning",
            "表格组件引用的数据在导出时不可用，表格未进入导出件",
        ),
        RenderDiagnosticSpec(
            "chart_kind_unsupported_export", "warning",
            "该图表类型暂不支持导出，已以占位披露",
        ),
        RenderDiagnosticSpec(
            "component_skipped_invalid", "warning",
            "组件配置无效，已跳过渲染",
        ),
        RenderDiagnosticSpec(
            "label_expression_unsupported", "warning",
            "标注表达式暂不支持，已跳过该文本，避免输出错误标注",
        ),
        RenderDiagnosticSpec(
            "layer_coordinates_invalid", "warning",
            "图层包含超出经纬度合法范围的坐标，已跳过无效几何",
        ),
        RenderDiagnosticSpec(
            "layer_render_failed", "error",
            "图层渲染异常，该图层未进入导出件（{detail}）",
        ),
        # —— G40：符号资产绑定链（缺资产/预算 —— 不画不伪装）——
        RenderDiagnosticSpec(
            "symbol_asset_unavailable", "warning",
            "图层符号资产不可用（scope 外/版本退役/摘要不符），该层资产图元未绘制",
        ),
        RenderDiagnosticSpec(
            "symbol_asset_def_budget", "warning",
            "符号资产 defs 超出导出预算上限，超出部分未绘制",
        ),
        # —— label engine V5（长文本不再静默溢出）——
        # review-r1：移除 label_suppressed_too_long —— 词表内唯一无发射器的
        # 死码（孪生编译器只截断不省略，fit_label_text 无"放不下"路径；
        # solve_labels 生产零接线）。ADR-0118 D1 死码禁止：待放置求解器
        # 真实接入导出链时再随发射器一并回归词表。
        RenderDiagnosticSpec(
            "label_truncated", "warning",
            "标注文本过长，已截断显示（{detail}）",
        ),
        # —— 图例 / 内容截断 ——
        RenderDiagnosticSpec(
            "legend_entries_truncated", "info",
            # review-r2 修复：原文案「导出件仅绘制前 {detail} 条」与事实相反
            # —— live 图例仅示前 8 条（legends.tsx entries.slice(0, 8) +
            # 「…+N」指示），导出件（drawChromeLegend / svg marginalia 图例）
            # 画全集。本码披露的是这一 live↔导出差异，不是导出侧截断。
            "图例条目较多：live 界面仅显示前 8 条，导出件绘制全部条目",
        ),
        RenderDiagnosticSpec(
            "features_truncated", "warning",
            "要素数量超出导出预算，已截断至 {detail} 条",
        ),
        # —— 导出过程完整性 ——
        RenderDiagnosticSpec(
            "export_timeout_partial", "error",
            "导出超时，产物可能不完整（{detail}）",
        ),
        RenderDiagnosticSpec("flow_source_unavailable", "error", "OD 流图源数据不可用（{detail}）"),
        RenderDiagnosticSpec("flow_edge_count_mismatch", "error", "OD 流图声明边数与实际边数不一致（{detail}）"),
        RenderDiagnosticSpec("flow_direction_missing", "error", "有向 OD 流图缺少方向标记图层（{detail}）"),
        RenderDiagnosticSpec("flow_direction_unexpected", "error", "无向合计 OD 流图不应包含方向标记（{detail}）"),
        RenderDiagnosticSpec("flow_direction_invalid", "error", "OD 方向标记未与边路径保持同一几何解释（{detail}）"),
        RenderDiagnosticSpec("flow_legend_stale", "error", "OD 流图图例与方向/单位/编码口径不一致（{detail}）"),
        RenderDiagnosticSpec("flow_direction_render_failed", "error", "OD 方向标记未进入实际导出件（{detail}）"),
        # —— 语义缩放（方向 5 / C6）：导出 = 固定 zoom 的一次裁决 ——
        RenderDiagnosticSpec(
            "layer_gated_by_zoom", "info",
            "图层 zoom 门不含导出比例尺，未进入导出件（{detail}）",
        ),
        RenderDiagnosticSpec(
            "layer_representation_hidden", "info",
            "图层在导出比例尺处的表达窗口为 hidden，未进入导出件（{detail}）",
        ),
        RenderDiagnosticSpec(
            "vector_svg_fallback_raster", "warning",
            "矢量 SVG 合成失败，已回退位图包装（{detail}）",
        ),
        # —— 真矢量 SVG 披露 ——
        RenderDiagnosticSpec(
            "basemap_omitted_vector_svg", "info",
            "矢量 SVG 不含栅格底图瓦片（仅数据层与图面要素）",
        ),
        # —— PDF 披露 ——
        RenderDiagnosticSpec(
            "pdf_text_rasterized_cjk", "info",
            "PDF 含中文文本，以位图形式嵌入（未内嵌 CJK 字体）",
        ),
        # —— 对比 / 多视图 ——
        RenderDiagnosticSpec(
            "comparison_second_view_not_exported", "warning",
            "对比模式第二视图未进入导出件（静态导出为单幅主图）",
        ),
        RenderDiagnosticSpec(
            "comparison_export_composed", "info",
            "对比模式导出为显式左右组合（分界位于 {detail}）",
        ),
        RenderDiagnosticSpec(
            "comparison_review_only_not_exported", "warning",
            "对比窗格含未采纳候选或历史审阅来源，未纳入正式导出（{detail}）",
        ),
        RenderDiagnosticSpec(
            "comparison_export_metadata", "info",
            "对比导出附窗格身份、来源、时相与版本披露（{detail}）",
        ),
        RenderDiagnosticSpec(
            "layer_filter_unsupported", "warning",
            "图层过滤表达式不受矢量导出支持，已跳过该图层（{detail}）",
        ),
        # —— 多画幅运行时诚实降级 ——
        RenderDiagnosticSpec(
            "cartogram_unsupported", "warning",
            "面域变形 cartogram 投影未获支持，按未变形几何导出"
            "（圆面积 / Dorling 变形走 cartogram 作者链路，不经该投影）",
        ),
        RenderDiagnosticSpec(
            "small_multiple_panel_skipped", "warning",
            "小倍数面板帧渲染失败，已跳过（{detail}）",
        ),
        RenderDiagnosticSpec(
            "atlas_page_skipped", "warning",
            "atlas 页面渲染失败，已跳过（{detail}）",
        ),
        RenderDiagnosticSpec(
            # C14：PublicationIR 页面规划诚实封顶（页预算截断；detail 记
            # 「类别/块/帧数 → 实际页数」或预算值）。
            "atlas_truncated", "warning",
            "atlas 页数超出预算，已截断（{detail}）",
        ),
        RenderDiagnosticSpec(
            # C14：类别/特征扫描上界（MAX_ATLAS_SCAN_FEATURES）停止 ——
            # 超出部分的类别/要素未参与分页（诚实披露，不无限读原始表格）。
            "atlas_feature_scan_truncated", "warning",
            "atlas 要素扫描达上界已停止，超出部分未参与分页（{detail}）",
        ),
        RenderDiagnosticSpec(
            # C14：publication preflight 确定性布局检查（attribution 缺席 /
            # 长标题断行预期 / 图例溢出截断）—— 显式 warning，不 silent crop。
            "publication_preflight", "warning",
            "出版完整性检查：{detail}",
        ),
        RenderDiagnosticSpec(
            "atlas_page_limit_truncated", "warning",
            # review-r1 修复：发射端 detail 是「请求→实际上限」箭头对（如
            # 55→50），原模板「仅渲染前 {detail} 页」会插值成病句
            # 「仅渲染前 55→50 页」。模板改为对 detail 做原样括注。
            "atlas 页数超出上限（{detail}），仅保留上限内页面",
        ),
        # —— 地形 / 3D 披露 ——
        RenderDiagnosticSpec(
            "terrain_3d_scale_caveat", "info",
            "3D 地形/倾斜视角下比例尺按平面口径计算，可能与视觉距离不符",
        ),
        # —— ADR-0199 场景协议披露 ——
        RenderDiagnosticSpec(
            "scene_extrusion_no_height_evidence", "info",
            "3D 场景下该面图层缺少已核实的高度字段证据，未做立体挤出（不虚构高度）",
        ),
        RenderDiagnosticSpec(
            "scene_terrain_unavailable", "warning",
            "场景声明了地形但高程源不可用，已按无地形平面呈现（{detail}）",
        ),
        # —— G3D01 底图/地形源治理披露 ——
        RenderDiagnosticSpec(
            "scene_basemap_unavailable", "warning",
            "底图瓦片源加载失败（网络/401/403/429），底图可能缺失；"
            "可切换其他可用底图或配置本地底图（{detail}）",
        ),
        # —— G3D05（ADR-0275）：三维制图产品导出诚实 ——
        RenderDiagnosticSpec(
            "scale_unreliable_perspective", "warning",
            "透视视角（pitch>{detail}°）下屏幕比例尺被透视压缩失真，"
            "导出件比例尺仅供参考；场景披露卡应随图注明",
        ),
        RenderDiagnosticSpec(
            "svg_3d_perspective_degrade", "info",
            "矢量导出无法保留三维透视模型，已降级为 2D 平面投影表达"
            "（scene.mode={detail}）—— 不是可编辑的 3D 矢量",
        ),
        RenderDiagnosticSpec(
            "scene_terrain_no_source_air_gapped", "warning",
            "离线(air_gapped)部署且未绑定会话 DEM 源，3D 地形已显式禁用"
            "（绝不回退外网兜底；{detail}）",
        ),
        # —— V6（ADR-0120）多帧聚合元披露 ——
        RenderDiagnosticSpec(
            "diagnostics_truncated", "warning",
            "诊断条目超出导出预算，超出部分未进入产物披露（上限 {detail} 条）",
        ),
        # —— V6（ADR-0120 W6）确定性标签碰撞 ——
        RenderDiagnosticSpec(
            "label_collision_relaxed", "info",
            "标签碰撞求解：部分标签位移或省略（{detail}）",
        ),
        RenderDiagnosticSpec(
            "label_budget_exceeded", "warning",
            "标签数量超出导出预算（{detail}），超出部分未渲染",
        ),
        # —— W2.2（ADR-0283 D3）显式标注字段缺失守卫（双端孪生发射）——
        RenderDiagnosticSpec(
            "label_field_missing", "warning",
            "层声明的标注字段不在源字段集，标注按回退链渲染或缺失"
            "（{detail}）",
        ),
        # —— G16（v2.1）要素级标注 authoring 披露 ──────────────────────
        RenderDiagnosticSpec(
            "label_authoring_applied", "info",
            "要素级标注覆写已应用（{detail}）",
        ),
        RenderDiagnosticSpec(
            "label_authoring_orphan", "warning",
            "覆写目标要素在当前数据不存在，该覆写未应用（不漂移到其他要素；{detail}）",
        ),
        RenderDiagnosticSpec(
            "label_authoring_stale", "warning",
            "覆写绑定的数据 revision 与当前不一致，覆写照常应用并标记待复核（{detail}）",
        ),
        RenderDiagnosticSpec(
            "label_pinned_conflict", "warning",
            "用户固定标签与已放置标签/障碍/视口冲突：保留用户决定并报告（{detail}）",
        ),
        RenderDiagnosticSpec(
            "label_obstacles_budget", "info",
            "图元障碍预算截断（公平交错分配；{detail}）",
        ),
        # —— 高 DPI 渲染策略（ADR-0157 P1）——
        RenderDiagnosticSpec(
            "highdpi_rerender_timeout_degraded", "warning",
            "高 DPI 重渲染等待超时，已降级为当前分辨率画布导出（{detail}）",
        ),
        RenderDiagnosticSpec(
            "raster_tile_detail_limited_highdpi", "info",
            "高 DPI 导出下栅格瓦片源仍按原 zoom 取图，瓦片细节不随分辨率提升（{detail}）",
        ),
        RenderDiagnosticSpec(
            "extent_overflow_data", "warning",
            "数据范围超出出图范围，超界部分以背景呈现（{detail}）",
        ),
        RenderDiagnosticSpec(
            "extent_fit_timeout_degraded", "warning",
            "出图范围相机适配未在截止内完成，已回退视口裁切语义（{detail}）",
        ),
        RenderDiagnosticSpec(
            "cmyk_approximate_raster", "info",
            "栅格导出件无法承载真 CMYK 分色，出版档仅提供出血/裁切几何与近似色彩标记",
        ),
        RenderDiagnosticSpec(
            "pdf_cjk_font_embedded", "info",
            "PDF 文本层嵌入 Noto Sans SC 子集字体，中文可选取/可检索",
        ),
        # —— V6（ADR-0120 W8）矢量 PDF publication ——
        RenderDiagnosticSpec(
            "raster_layer_unavailable_vector_pdf", "warning",
            "栅格/瓦片图层无法以矢量形式进入 PDF，已在导出件中省略（layer: {detail}）",
        ),
        RenderDiagnosticSpec(
            "pdf_font_fallback", "info",
            "PDF 文本使用回退字体渲染（未找到首选 CJK 字体）",
        ),
        # —— G04（#1999）画布打印档约束求解回执 ——
        RenderDiagnosticSpec(
            "constraint_layout_evaluated", "info",
            "打印档已按 solve_layout_v5 求解约束版面（page_profile: {detail}）",
        ),
        # —— AC-06（ADR-0155）SVG 孪生表达力披露 ——
        RenderDiagnosticSpec(
            "hillshade_not_vectorizable", "warning",
            "山体阴影图层无法以矢量形式表达，已在导出件中省略（layer: {detail}）",
        ),
        # —— H02（任务书 §D）SVG 矢量链 ref 水合披露 ——
        RenderDiagnosticSpec(
            "layer_ref_unavailable", "warning",
            "图层引用的数据在矢量导出时不可用（未水合 inline 数据），"
            "该层未进入导出件（layer: {detail}）",
        ),
        # —— GOAL 04（M6）多尺度同合同：artifact 窗源覆盖披露（双端发射）
        RenderDiagnosticSpec(
            "layer_generalized_artifact", "info",
            "图层在导出 zoom 处使用预计算综合工件源（非原始数据面；"
            "统计/图例口径仍为 original_source）（layer: {detail}）",
        ),
        # —— H02（任务书 §C）版面文本确定性截断披露 ——
        RenderDiagnosticSpec(
            "title_truncated", "warning",
            "标题/副标题超出确定性上限已截断（{detail}）",
        ),
        # —— ADR-0283 D2 关键文本 wrap-not-clip 折行披露（内容未减少，
        # 版面以行数承载；发射器 exporter.ts / vector-svg-export.ts）——
        RenderDiagnosticSpec(
            "key_text_wrapped", "info",
            "关键文本超限折行（wrap-not-clip，内容完整）（{detail}）",
        ),
        # —— ADR-0283 D3 缺瓦片有界披露（per-source 计数 + 首 5 样本）——
        RenderDiagnosticSpec(
            "basemap_tiles_missing", "warning",
            "底图瓦片缺失（{detail}；计数+样本有界，非全量清单）",
        ),
        # —— GOAL-20261128-03 WP2：真实浏览器观测族（runtime error 环的
        # typed 归类；发射器 = acceptance_projection 分类器，服务端消费
        # render_observation 的 runtime_errors 后落入验收投影）——
        RenderDiagnosticSpec(
            "tile_load_failed", "warning",
            "图层瓦片加载失败，该范围可能渲染不全（{detail}）",
        ),
        RenderDiagnosticSpec(
            "glyph_or_sprite_missing", "warning",
            "符号/雪碧图资源缺失，部分标注或图标未绘制（{detail}）",
        ),
        RenderDiagnosticSpec(
            "invalid_metrics", "error",
            "标注排版度量无效，该标注已抑制（{detail}）",
        ),
        RenderDiagnosticSpec(
            "font_load_failed", "warning",
            "字体加载失败，文本以回退字体渲染（{detail}）",
        ),
        RenderDiagnosticSpec(
            "network_resource_failed", "warning",
            "网络资源加载失败（超时/中断），相关内容未进入渲染（{detail}）",
        ),
        RenderDiagnosticSpec(
            "webgl_context_problem", "error",
            "WebGL 上下文异常（丢失/创建失败），地图渲染中断（{detail}）",
        ),
        RenderDiagnosticSpec(
            "runtime_error_unclassified", "warning",
            "浏览器报告未归类运行时错误，已如实降级不虚构原因（{detail}）",
        ),
        RenderDiagnosticSpec(
            "empty_layer_data", "error",
            "可见图层数据为空（0 要素），该层无内容可渲染",
        ),
        RenderDiagnosticSpec(
            "runtime_entry_missing", "warning",
            "apply 已确认但同代观察中该条目缺席（挂载失败，{detail}）",
        ),
        RenderDiagnosticSpec(
            "vector_pdf_unavailable", "warning",
            "服务端矢量 PDF 引擎不可用，已回退栅格导出",
        ),
        # —— F14（ADR-0211 增补）publication 矢量链组件覆盖回执 ——
        RenderDiagnosticSpec(
            "publication_component_omitted", "warning",
            "出版矢量链暂不支持该组件，已省略（{detail}）",
        ),
        RenderDiagnosticSpec(
            "publication_layout_truncated", "warning",
            "出版版面容量限制，{detail}",
        ),
        # —— G26 数值栅格出版窗口嵌入（同一冻结表达；地理对齐/有界）——
        RenderDiagnosticSpec(
            "raster_window_embedded", "info",
            "数值栅格层按冻结表达以地理对齐窗口嵌入导出件（{detail}）",
        ),
        RenderDiagnosticSpec(
            "raster_window_no_overlap", "warning",
            "数值栅格层与画幅范围无交集，透明省略（未读取边缘像元）（{detail}）",
        ),
        RenderDiagnosticSpec(
            "raster_window_degraded", "warning",
            "数值栅格层窗口渲染存在有界近似（{detail}）",
        ),
        # —— P3 出版链地形晕渲嵌入（冻结栅格窗口；与 G26 同管线）——
        RenderDiagnosticSpec(
            "hillshade_embedded_frozen_window", "info",
            "山体阴影层按预渲染 Horn 晕渲以冻结栅格窗口地理对齐嵌入导出件（{detail}）",
        ),
        RenderDiagnosticSpec(
            "hillshade_dem_missing", "warning",
            "山体阴影层的 DEM 源不可解析，晕渲无法嵌入（layer: {detail}）",
        ),
    )
}


@dataclass
class RenderDiagnostic:
    """一条渲染/导出诊断（可序列化载荷）。"""

    code: str
    severity: str
    message: str
    detail: str = ""
    layer_id: Optional[str] = None
    component_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
        }
        if self.detail:
            out["detail"] = self.detail
        if self.layer_id:
            out["layer_id"] = self.layer_id
        if self.component_id:
            out["component_id"] = self.component_id
        return out


def diagnostic(
    code: str,
    detail: str = "",
    layer_id: Optional[str] = None,
    component_id: Optional[str] = None,
) -> Optional[RenderDiagnostic]:
    """按权威词表构造诊断；未知码返回 None（调用方不得自造码）。"""
    spec = RENDER_DIAGNOSTICS.get(code)
    if spec is None:
        return None
    # review-r2 修复：detail 先截断再插值 —— message 与 detail 同界，防止
    # 超长 detail 经 message 模板进入持久化载荷/sidecar（有界披露不变式）。
    detail = (detail or "")[:MAX_DETAIL_CHARS]
    message = spec.message.format(detail=detail) if detail else spec.message
    return RenderDiagnostic(
        code=code,
        severity=spec.severity,
        message=message,
        detail=detail,
        layer_id=layer_id[:MAX_ID_CHARS] if layer_id else None,
        component_id=component_id[:MAX_ID_CHARS] if component_id else None,
    )


def catalog_section() -> List[Dict[str, str]]:
    """component-catalog.generated.json 的 ``renderDiagnostics`` 段。"""
    return [
        {"code": s.code, "severity": s.severity, "message": s.message}
        for s in (
            RENDER_DIAGNOSTICS[k] for k in sorted(RENDER_DIAGNOSTICS)
        )
    ]


#: V6（ADR-0120 W1）死码门：code → 真实发射点清单。
#: 后端条目为可导入模块路径（测试断言该模块源码含此码）；前端条目以
#: ``frontend/`` 前缀标记（测试断言文件存在且源码含此码）。
#: 新增诊断码必须同时登记 ≥1 个真实发射点，否则契约测试红灯
#: （ADR-0118 D1 死码禁止的自动化收口，取代仅注释级约束）。
EMITTER_REGISTRY: Dict[str, Tuple[str, ...]] = {
    "label_expression_unsupported": ("app.services.mapspec_to_svg",),
    # G21（v1.10）OD flow 产品导出裁决（后端 flow_product/export + SVG 链发射；
    # 前端孪生发射点在 lib/flow/flow-export.ts）。
    "flow_source_unavailable": ("app.services.flow_product.export",),
    "flow_edge_count_mismatch": ("app.services.flow_product.export",),
    "flow_direction_missing": ("app.services.flow_product.export",),
    "flow_direction_unexpected": ("app.services.flow_product.export",),
    "flow_direction_invalid": ("app.services.flow_product.export",),
    "flow_legend_stale": ("app.services.flow_product.export",),
    "flow_direction_render_failed": (
        "app.services.flow_product.export",
        "frontend/lib/flow/flow-export.ts",
    ),
    # G16（v2.1）要素级标注 authoring 披露（后端导出链发射）。
    "label_authoring_applied": ("app.services.mapspec_to_svg",),
    "label_authoring_orphan": ("app.services.mapspec_to_svg",),
    "label_authoring_stale": ("app.services.mapspec_to_svg",),
    "label_pinned_conflict": ("app.services.mapspec_to_svg",),
    "label_obstacles_budget": ("app.services.mapspec_to_svg",),
    "layer_coordinates_invalid": ("app.services.mapspec_to_svg",),
    "layer_render_failed": ("app.services.mapspec_to_svg",),
    # G40：符号资产绑定链（Python 导出 + TS 孪生双发射点）。
    "symbol_asset_unavailable": (
        "app.services.mapspec_to_svg",
        "frontend/lib/mapspec-compiler/mapspec-to-svg.ts",
    ),
    "symbol_asset_def_budget": (
        "app.services.mapspec_to_svg",
        "frontend/lib/mapspec-compiler/mapspec-to-svg.ts",
    ),
    "chart_ref_unavailable": ("frontend/lib/map-kit/export-chrome.ts",),
    "table_ref_unavailable": ("frontend/lib/map-kit/export-chrome.ts",),
    "chart_kind_unsupported_export": ("frontend/lib/map-kit/export-chrome.ts",),
    "component_skipped_invalid": ("frontend/lib/map-kit/export-chrome.ts",),
    "label_truncated": (
        "app.services.mapspec_to_svg",
        "frontend/lib/map-kit/export-chrome.ts",
        "frontend/lib/map-kit/vector-svg-export.ts",
    ),
    "legend_entries_truncated": ("frontend/lib/map-kit/export-chrome.ts",),
    "features_truncated": (
        "app.services.mapspec_to_svg",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "export_timeout_partial": (
        "app.services.mapspec_to_svg",
        "app.services.report_service",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "layer_gated_by_zoom": (
        "app.services.mapspec_to_svg",
        "frontend/lib/mapspec-compiler/mapspec-to-svg.ts",
    ),
    "layer_representation_hidden": (
        "app.services.mapspec_to_svg",
        "frontend/lib/mapspec-compiler/mapspec-to-svg.ts",
    ),
    "vector_svg_fallback_raster": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/export-chrome.ts",
        "frontend/lib/map-kit/vector-svg-export.ts",
    ),
    "basemap_omitted_vector_svg": (
        "frontend/lib/map-kit/export-chrome.ts",
        "frontend/lib/map-kit/vector-svg-export.ts",
    ),
    "pdf_text_rasterized_cjk": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "comparison_second_view_not_exported": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "comparison_export_composed": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "comparison_review_only_not_exported": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "comparison_export_metadata": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "cartogram_unsupported": (
        "frontend/lib/map-kit/frame-composer.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "small_multiple_panel_skipped": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/frame-composer.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "atlas_page_skipped": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/frame-composer.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "atlas_page_limit_truncated": (
        "frontend/lib/map-kit/frame-composer.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "atlas_truncated": (
        "app.services.publication_export",
        "app.lib.cartography.publication_ir",
    ),
    "atlas_feature_scan_truncated": (
        "app.lib.cartography.publication_ir",
    ),
    "publication_preflight": (
        "app.services.publication_export",
        "app.lib.cartography.publication_ir",
    ),
    "terrain_3d_scale_caveat": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    # ADR-0199 场景协议 —— 发射器在 mapspec-runtime/adapter.ts（挤出证据
    # 门控）与 mapspec-runtime/runtime.ts（terrain 源不可用降级）；
    # export-chrome.ts 持有前端词表联合类型（同一字面量）。
    "scene_extrusion_no_height_evidence": (
        "frontend/lib/mapspec-runtime/adapter.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "scene_terrain_unavailable": (
        "frontend/lib/mapspec-runtime/runtime.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    # G3D01 底图/地形源治理披露 ——
    "scene_basemap_unavailable": (
        "frontend/lib/mapspec-runtime/runtime.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "scene_terrain_no_source_air_gapped": (
        "frontend/lib/map-kit/terrain-governance.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    # G3D05（ADR-0275）：矢量孪生编译期发射（scene.mode!=2d 必发）；
    # 前端 canvas 投影链的透视比例尺披露发射器随 scene-export-disclosure
    # 模块在同一 PR 内登记（frontend/lib/map-kit/scene-export-disclosure.ts
    # + export-chrome.ts —— 见 EMITTER_REGISTRY 前端段）。
    "svg_3d_perspective_degrade": ("app.services.mapspec_to_svg",),
    "scale_unreliable_perspective": (
        "frontend/lib/map-kit/scene-export-disclosure.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    # ADR-0157 P1：高 DPI 渲染策略 —— 发射器在 lib/export/highdpi.ts 单源；
    # export-chrome.ts 持有前端词表联合类型（同一字面量）。
    "highdpi_rerender_timeout_degraded": (
        "frontend/lib/export/highdpi.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "raster_tile_detail_limited_highdpi": (
        "frontend/lib/export/highdpi.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    # ADR-0157 P4：所见即所得范围契约 —— 版面描述中间层装配器发射。
    "extent_overflow_data": (
        "frontend/lib/export/layout-description.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "extent_fit_timeout_degraded": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "cmyk_approximate_raster": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/export-chrome.ts",
    ),
    "pdf_cjk_font_embedded": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/export-chrome.ts",
        # F14：publication 链无系统 CJK 字体时内嵌 vendored 子集（@font-face）
        "app.services.publication_export",
    ),
    # diagnostics_truncated 的发射器是本模块 DiagnosticSink（publication
    # 多帧聚合路径的真实消费方，见 render_publication_pdf / vector-pdf 链）。
    "diagnostics_truncated": ("app.lib.cartography.render_diagnostics",),
    "label_collision_relaxed": (
        "app.services.mapspec_to_svg",
        "frontend/lib/mapspec-compiler/mapspec-to-svg.ts",
    ),
    "label_budget_exceeded": (
        "app.services.mapspec_to_svg",
        "frontend/lib/mapspec-compiler/mapspec-to-svg.ts",
    ),
    # W2.2（ADR-0283 D3）：显式标注字段缺失守卫（双端孪生发射；
    # 词表镜像 frontend/lib/map-kit/export-chrome.ts）。
    "label_field_missing": (
        "app.services.mapspec_to_svg",
        "frontend/lib/mapspec-compiler/mapspec-to-svg.ts",
    ),
    "raster_layer_unavailable_vector_pdf": ("app.services.publication_export",),
    "pdf_font_fallback": ("app.services.publication_export",),
    # G26：数值栅格出版窗口嵌入（发射点 = SVG 编译器 raster 分支）
    "raster_window_embedded": ("app.services.mapspec_to_svg",),
    "raster_window_no_overlap": ("app.services.mapspec_to_svg",),
    "raster_window_degraded": ("app.services.mapspec_to_svg",),
    # P3：出版链地形晕渲嵌入（服务端专有码，同 raster_window_* 先例——
    # 冻结绑定/DEM 解析只存在于服务端导出面，前端孪生无对应发射点）
    "hillshade_embedded_frozen_window": ("app.services.mapspec_to_svg",),
    # dem_missing 诊断由编译面经哨兵绑定发射；mixed 冻结面持有裁决语义
    # （omission reason 映射）——双发射点登记。
    "hillshade_dem_missing": (
        "app.services.mapspec_to_svg",
        "app.services.mixed_map_export",
    ),
    # G04（#1999）：画布打印档求解回执的发射器（exporter 应用 zones 并上报）
    "constraint_layout_evaluated": ("frontend/lib/map-kit/exporter.ts",),
    # vector_pdf_unavailable 的发射器是导出路由（503 结构化错误回退提示）
    "vector_pdf_unavailable": ("app.api.routes.map",),
    # F14：publication 覆盖回执的发射器（chrome 装配覆盖回执 → 诊断流）
    "publication_component_omitted": ("app.services.mapspec_to_svg",),
    "publication_layout_truncated": ("app.services.mapspec_to_svg",),
    # AC-06（ADR-0155）：SVG 导出孪生的 hillshade 表达力披露（双端发射）
    "hillshade_not_vectorizable": (
        "app.services.mapspec_to_svg",
        "frontend/lib/mapspec-compiler/mapspec-to-svg.ts",
    ),
    # H02（任务书 §D）：SVG 矢量链 ref 未水合的层省略披露（双端孪生发射）
    "layer_filter_unsupported": (
        "app.services.mapspec_to_svg",
        "frontend/lib/mapspec-compiler/mapspec-to-svg.ts",
    ),
    "layer_ref_unavailable": (
        "app.services.mapspec_to_svg",
        "frontend/lib/mapspec-compiler/mapspec-to-svg.ts",
    ),
    # GOAL 04（M6）：artifact 窗源覆盖披露（双端孪生发射）
    "layer_generalized_artifact": (
        "app.services.mapspec_to_svg",
        "frontend/lib/mapspec-compiler/mapspec-to-svg.ts",
    ),
    # H02（任务书 §C）：版面文本截断披露（exporter/vector-svg-export 发射；
    # layout-description 置 truncated 标记为单源决策点）
    "title_truncated": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/vector-svg-export.ts",
    ),
    # ADR-0283 D2：关键文本折行披露（exporter/vector-svg-export 发射；
    # layout-description 置 wrapped 标记为单源决策点）
    "key_text_wrapped": (
        "frontend/lib/map-kit/exporter.ts",
        "frontend/lib/map-kit/vector-svg-export.ts",
    ),
    # ADR-0283 D3：缺瓦片有界披露（码发射方 = exporter 汇入；记账链
    # runtime.ts handler → adapter 账目是数据源非码发射点 —— 死码门要求
    # 发射点文件引用码串，故只登记 exporter）
    "basemap_tiles_missing": (
        "frontend/lib/map-kit/exporter.ts",
    ),
    # GOAL-20261128-03 WP2：真实浏览器观测族（发射器 =
    # acceptance_projection 的 runtime error 分类器与数据面判空 ——
    # 服务端消费 render_observation.runtime_errors 后落 typed 码）。
    "tile_load_failed": ("app.lib.cartography.acceptance_projection",),
    "glyph_or_sprite_missing": ("app.lib.cartography.acceptance_projection",),
    "invalid_metrics": ("app.services.mapspec_to_svg",),
    "font_load_failed": ("app.lib.cartography.acceptance_projection",),
    "network_resource_failed": ("app.lib.cartography.acceptance_projection",),
    "webgl_context_problem": ("app.lib.cartography.acceptance_projection",),
    "runtime_error_unclassified": (
        "app.lib.cartography.acceptance_projection",
    ),
    "empty_layer_data": ("app.lib.cartography.acceptance_projection",),
    "runtime_entry_missing": ("app.lib.cartography.acceptance_projection",),
}


#: 多帧聚合时单帧诊断子上限（publication 路径逐帧编译的披露预算）。
#: 设计约束（R1-M3）：全局 64 条封顶下，50 帧的高频逐帧披露可能把失败类
#: 诊断挤出预算 —— 聚合器因此按帧划分子配额并在溢出时显式发
#: diagnostics_truncated 元披露，而不是静默丢弃。
MAX_DIAGNOSTICS_PER_FRAME = 8


class DiagnosticSink:
    """多帧/多阶段导出的诊断聚合器（全局封顶 + 溢出显式披露）。

    - ``add``：超全局封顶后停止接收，置 ``truncated`` 并（首次溢出时）
      追加一条 ``diagnostics_truncated`` 元诊断；不静默吞。
    - ``extend_frame``：单帧子配额入口（``MAX_DIAGNOSTICS_PER_FRAME``），
      帧级溢出同样计入 truncation 披露（publication render_publication_pdf
      逐帧消费 —— R1-M3 接线）。
    """

    def __init__(self, max_total: int = MAX_DIAGNOSTICS_PER_EXPORT) -> None:
        self._items: List[RenderDiagnostic] = []
        self._max_total = max_total
        self.truncated: bool = False

    def add(self, item: Optional[RenderDiagnostic]) -> bool:
        """接收一条诊断；返回是否被接收（None/超限返回 False）。"""
        if item is None:
            return False
        if len(self._items) >= self._max_total:
            self._mark_truncated()
            return False
        self._items.append(item)
        return True

    def extend_frame(self, frame_items: List[RenderDiagnostic]) -> int:
        """接收单帧诊断清单（受帧级子配额约束），返回实际接收条数。"""
        accepted = 0
        for item in frame_items[:MAX_DIAGNOSTICS_PER_FRAME]:
            if not self.add(item):
                break
            accepted += 1
        if len(frame_items) > MAX_DIAGNOSTICS_PER_FRAME:
            self._mark_truncated()
        return accepted

    def _mark_truncated(self) -> None:
        if self.truncated:
            return
        self.truncated = True
        meta = diagnostic(
            "diagnostics_truncated",
            detail=str(MAX_DIAGNOSTICS_PER_EXPORT),
        )
        # 元披露不受全局封顶约束（cap+1）：溢出本身必须可观测，
        # 否则静默丢弃恰好吞掉最关键的失败披露（R1-M3）。
        if meta is not None:
            self._items.append(meta)

    def items(self) -> List[RenderDiagnostic]:
        return list(self._items)

    def to_payload(self) -> List[Dict[str, Any]]:
        return [item.to_dict() for item in self._items]


def normalize_render_diagnostics(
    payload: Any,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """校验/规整外部提交的诊断载荷（export sidecar 入口用）。

    返回 ``(accepted, rejected_reasons)``：未知码、缺码、非 dict、超限
    条目一律拒绝并记录原因，绝不静默改写。
    """
    accepted: List[Dict[str, Any]] = []
    rejected: List[str] = []
    if not isinstance(payload, list):
        return accepted, ["payload must be a list"]
    for i, item in enumerate(payload):
        if len(accepted) >= MAX_DIAGNOSTICS_PER_EXPORT:
            rejected.append(f"item {i}: exceeds max {MAX_DIAGNOSTICS_PER_EXPORT}")
            break
        if not isinstance(item, dict):
            rejected.append(f"item {i}: not an object")
            continue
        code = item.get("code")
        if not isinstance(code, str) or code not in RENDER_DIAGNOSTICS:
            rejected.append(f"item {i}: unknown code {code!r}")
            continue
        spec = RENDER_DIAGNOSTICS[code]
        detail = item.get("detail", "")
        if not isinstance(detail, str):
            detail = str(detail)
        # review-r2 修复：与 diagnostic() 同口径 —— 先截断再插值 message，
        # 标识符同界；外部载荷无论如何形状，入库的每一段都有界。
        detail = detail[:MAX_DETAIL_CHARS]
        layer_id = item.get("layer_id")
        layer_id = layer_id[:MAX_ID_CHARS] if isinstance(layer_id, str) and layer_id else None
        component_id = item.get("component_id")
        component_id = (
            component_id[:MAX_ID_CHARS]
            if isinstance(component_id, str) and component_id
            else None
        )
        entry = RenderDiagnostic(
            code=code,
            severity=spec.severity,
            message=spec.message.format(detail=detail) if detail else spec.message,
            detail=detail,
            layer_id=layer_id,
            component_id=component_id,
        )
        accepted.append(entry.to_dict())
    return accepted, rejected
