"""平台能力包（Quality W2b）—— GIS 分析域之外的工具面能力。

背景：capability 词表此前只覆盖 GIS 分析域（buffer/kriging/hotspot…）
与少数 data-access 域；地图视口、图层显示、制图导出、地理编码、
计划编排等 **平台工具面** 在能力语义上无归位 —— 62 个工具的
capabilities 只能留空。

本包把这些域登记为 **status="planned"** 的能力：工具面真实存在
（每个能力的 tool 候选都是已注册工具，绑定契约由 conformance 测试
钉住），但算法级 producer 契约（parameter_contract / 科学元数据 /
分析语义）尚未建立 —— planned 诚实反映这一中间态，且规划/解析器
（resolver 对非 native 能力一律 unavailable）不会把 planned 能力当
可执行分析派发。

新能力在各自域模块注册，勿回填中央文件。
"""
from __future__ import annotations

from typing import List

from app.lib.gis.capability_registry import CapabilityDescriptor


def _cap(cap_id: str, name: str, description: str, *,
         deterministic: bool = True) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        id=cap_id, name=name, category="platform", domain="platform",
        description=description, status="planned", deterministic=deterministic,
    )


CAPABILITIES: List[CapabilityDescriptor] = [
# 12-12 P1 WP8：planned 工具面能力（声明见各 register；无算法链 producer → 治理面 legal/metadata 通道）。
    CapabilityDescriptor(
        id="map_print_layout", name="纸面版式工作台", category="platform",
        domain="platform",
        description=("webgis_print_layout_* 七工具声明：纸面版式的只读检视/能力矩阵/页清单/有界 dry-run/原子提交（与 UI 同一服务、锁与撤销栈）与真实 PDF/SVG/PNG 导出。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="map_series_authoring", name="系列地图计划与出版生产", category="platform",
        domain="platform",
        description=("webgis_map_series_* 七工具 + webgis_series_production_submit 声明：系列计划的 CRUD/一致性检查/传播预览与逐成员受控应用，以及以冻结计划为输入的逐成员真实渲染出版作业。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="map_symbol_library", name="制图符号资产库", category="platform",
        domain="platform",
        description=("webgis_symbol_asset_* / webgis_symbol_layer_* 六工具声明：受控 SVG 符号/纹理资产的导入与清单、图层绑定资格检视、零突变预览、钉版本单笔 CAS 绑定与解绑恢复。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="cartography_acceptance_qa", name="成图验收与修复证据链", category="platform",
        domain="platform",
        description=("webgis_map_acceptance_inspect / webgis_map_remediation_plan / webgis_map_remediation_apply / webgis_visual_evidence_read 声明：分层四态成图验收、finding→修复候选编译、用户同意后的顺序 CAS 修复执行，与已授权视觉证据的权威读取。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="map_selection_introspection", name="地图选择集检视", category="platform",
        domain="platform",
        description=("webgis_selection_scope / webgis_selection_inspect 声明：用户框选/条件选择的权威全集句柄检视与可作为分析输入的 scope 验证投影。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="session_governance", name="会话运行治理面", category="platform",
        domain="platform",
        description=("webgis_session_budget_status / webgis_session_model_status / webgis_model_catalog / webgis_turn_context_receipt / webgis_user_decision / webgis_goal_repair_* 声明：会话预算与模型运行状态投影、模型目录、turn 资料回执、有界用户问答与目标补全修复的检视/取消。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="mixed_map_export", name="混合地图导出", category="platform",
        domain="platform",
        description=("webgis_map_export 声明：把冻结 MapSpec 修订编译为矢量边界 + 数值栅格 + 标注 + 图例/标题/比例尺统一的出版链 PDF 或栅格成品。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="project_exchange", name="工程包交换", category="platform",
        domain="platform",
        description=("project_exchange_* 六工具声明：.wgproject 工程包的闭包检视、导出/导入计划、受控导入（隔离项目 + ID 重映射 + 单事务回滚）与导出提交（保真回执 + 受保护下载链）。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    _cap(
        "map_viewport_control", "地图视口控制",
        "地图相机/视口控制：坐标飞行定位、bbox/图层缩放适配、zoom/pitch/bearing "
        "调整与全国视图复位（含 MapSpec 视图参数）。",
    ),
    _cap(
        "layer_display_control", "图层显示控制",
        "会话图层的显示生命周期：显隐/置顶排序/别名/清单盘点、基础图切换、"
        "外观样式提示、按属性条件动态过滤与收尾显示收口。",
    ),
    _cap(
        "map_annotation_measurement", "地图标注与量测",
        "地图交互标注与量测：pin 标注增删、球面距离/面积量算（Haversine/球面多边形公式）、"
        "坐标位置要素探查。",
    ),
    _cap(
        "cartography_scale_portrayal_inspect", "多尺度表达检查（只读）",
        "G27 尺度表达策略的只读检查面：图层当前有效尺度/档位/隐藏原因/用户覆盖"
        "与 typed 诊断披露（inspect，不写 MapSpec）。",
    ),
    _cap(
        "cartography_scale_portrayal_apply", "多尺度表达策略应用",
        "G27 尺度表达策略的受控写入面：经预览确认的 scale portrayal 策略局部"
        "应用（apply，走既有 MapSpec CAS/undo 写路径）。",
    ),
    _cap(
        "thematic_cartography", "专题制图与样式",
        "专题制图工具面：分层设色/3D 挤出专题图、单色样式注入、制图模板套用与组合、"
        "MapSpec 图层/版面/组件的编写与局部突变、浮动图表控制。",
    ),
    _cap(
        "map_export_publishing", "地图导出发布",
        "制图产出：PNG/PDF/SVG 单张与批量导出、MapSpec 编译为 style.json/index.html、"
        "编译前规范校验、headless 运行时验收与 desired↔runtime 收敛状态查询。",
    ),
    _cap(
        "geocoding", "地理编码",
        "地址/地名 ↔ 坐标互转：在线地理编码与逆地理编码（Nominatim / 高德 / 百度 / 天地图），"
        "单点与批量形态。",
        deterministic=False,
    ),
    _cap(
        "local_data_query", "本地数据目录与查询",
        "本地化数据资产的目录检视与要素/统计查询：本地 OSM 主题要素（道路/建筑/水系等）、"
        "统计年鉴与县域面板指标、高德 POI 库可用性总览。",
    ),
    _cap(
        "data_source_pipeline", "数据源管道",
        "外部数据源连接与查询管道：连接注册（SSRF 防护）、健康诊断、目录检索、"
        "下推查询/聚合、查询计划 explain、物化入会话、元数据刷新与分析资产维护。",
    ),
    _cap(
        "plan_workflow_orchestration", "计划与工作流编排",
        "多步分析计划与持久工作流的编排面：计划提议/执行/状态查询、执行计划校验与"
        "波次执行 run 管理（取消/证据查询）、计划固化与工作流重跑。",
    ),
    _cap(
        "scenario_simulation", "情景推演",
        "基于真实空间数据与规则库的情景推演面：what-if 指标影响模拟、数据驱动的空间决策"
        "评估与多方案对比、规划规则的可解释推理。",
        deterministic=False,
    ),
    _cap(
        "meta_tool_surface", "元工具面",
        "Agent 自省与扩展面：工具清单查询、子代理委派、技能脚本开发部署与注册表刷新、"
        "外部数据深度探索、公网检索。",
        deterministic=False,
    ),
    _cap(
        "report_charting", "报告与图表",
        "会话产出的报告与可视化：统计图表生成（可附着地图浮动面板）、PDF/HTML/Markdown "
        "分析报告、自然资源监测标准化报告。",
    ),
    _cap(
        "evidence_map_brief", "证据化地图简报",
        "会话分析产出的证据化简报面：从真实产物生成可编辑草稿（每个数值绑定来源/字段/"
        "口径）、指标证据核对、块级编辑与锁定、发布预检、不可变冻结版本与私有离线交付"
        "（G11/ADR-0298）。",
    ),
    _cap(
        "dataset_profiling_quality", "数据画像与质量",
        "会话数据的画像与质量面：行数/几何/字段画像、字段语义角色推断、质量审计与"
        "安全修复（非破坏、新 ref 落账）、分析模式匹配与前置条件建议。",
    ),
    _cap(
        "crs_transformation", "坐标系转换",
        "几何坐标系转换：通用 EPSG 重投影（GeoJSON 图层）与中国坐标偏移互转"
        "（WGS84↔GCJ-02↔BD-09）。",
    ),
    _cap(
        "temporal_filtering", "时间筛选",
        "按时间点/区间/相对窗口（如『最近 7 天』）对 GIS 数据做精准时间筛选"
        "（过滤，非聚合/趋势）。",
    ),
    _cap(
        # ADR-0215（f05）：webgis_context_revalidate / webgis_context_bind_mission
        # 两个工具声明的 capability —— 不登记则 runtime manifest 严格门
        # capability_id_dangling 直接 fail-fast。
        "gis_context_revalidation", "情境重验证与 mission 续接",
        "证据驱动的会话工作上下文治理：stale 结论的证据重验证与恢复"
        "（restored/rejected 回执）、跨会话 mission 绑定与上下文续接。",
    ),
    _cap(
        "directional_distribution_analysis", "方向分布分析",
        "探索性空间统计的方向分布度量：标准离差椭圆（SDE）刻画要素集合的"
        "中心趋势、离散度与方向性（旋转角/长短轴/扁率）。",
    ),
    # GOAL-20261129-01 基线根因修复：#2274/#2275/#2287 三条已合并线的工具面
    # 声明了 capability 但未登记能力词表（git log --all -S 无任何提交）→
    # runtime manifest 严格门 capability_id_dangling ×14，master 默认启动
    # fail-fast。按本包既定口径登记 status="planned"（工具面真实存在；
    # 算法级 producer 契约未建立，resolver 不当可执行分析派发）。
    _cap(
        "cartography_paper_scale_inspect", "纸面比例尺综合证据检视",
        "webgis_inspect_paper_scale_generalization 声明：目标尺度证据面 —— "
        "等效 zoom、Mercator 纬度变化披露、几何族支持、重要性证据与策略提示"
        "（inspect，只读）。",
    ),
    _cap(
        "cartography_paper_scale_preview", "纸面比例尺综合编译预览",
        "webgis_preview_paper_scale_generalization 声明：零突变完整编译预览"
        "（管线 + 工件统计 + QA 审计，不落 ref、不改 MapSpec）。",
    ),
    _cap(
        "cartography_paper_scale_apply", "纸面比例尺综合受控落笔",
        "webgis_apply_paper_scale_generalization 声明：preview/commit 受控写 —— "
        "QA fail-closed 门 → 工件存新 ref（源数据不动）→ MapSpec 顺序 CAS → "
        "回执环幂等。",
    ),
    _cap(
        "map_design", "地理锚定统计图符设计",
        "webgis_diagram_symbol_inspect/plan/apply 三工具声明：统计图符"
        "（饼/环/条/分段比例）的只读检视、零突变计划与受控落笔，与"
        " thematic_cartography 三分法同构（UI 面板经同一 service 同一 CAS 链）。",
    ),
    _cap(
        "gis_scenario_harness", "情境化多方案候选治理",
        "webgis_scenario_inspect/propose/execute/compare/adopt/abandon/lock "
        "七工具声明：隔离分支候选的只读检视、提议、干预、结构化对比、选择性"
        "采纳（user-wins 守卫）、归档与用户显式锁定登记。",
    ),
    _cap(
        "gis_map_comparison", "情境化多地图对比与跨视图联动",
        "webgis_comparison_inspect/open/configure/close 四工具声明：有身份窗格绑定、"
        "候选/历史只读审阅、五维相机/时相联动、选择归属、CAS 场景同步与命名现场恢复。",
    ),
    CapabilityDescriptor(
        id="python_code_execution", name="会话隔离 Python 代码执行与工作区",
        category="platform", domain="platform",
        description=(
            "execute_python / python_workspace 两工具声明：会话隔离沙箱中的 Python "
            "脚本执行、数据处理与统计分析、图表/文件导出及工作区文件管理。"
        ),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
]
