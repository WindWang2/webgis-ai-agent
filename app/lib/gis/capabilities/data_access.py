"""数据获取 能力包（ADR-0099 §34 domain packs）。

描述符逐字迁自 capability_registry._SEED_CAPS（2026-09 split）。
新能力在各自域模块注册，勿回填中央文件。
"""
from __future__ import annotations

from typing import List

from app.lib.gis.capability_registry import CapabilityDescriptor

CAPABILITIES: List[CapabilityDescriptor] = [
# 12-12 P1 WP8：planned 工具面能力（声明见各 register；无算法链 producer → 治理面 legal/metadata 通道）。
    CapabilityDescriptor(
        id="data_delivery", name="数据交付通道", category="data_access",
        domain="data_access",
        description=("delivery_capabilities / preview_data_delivery / submit_data_delivery / get_data_delivery / check_batch_collection 声明：交付格式能力真实探测、提交前有界预览（损失清单 requires_ack）、多格式交付提交与任务回执/批量收取资格校验。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="generated_files_registry", name="生成文件登记面", category="data_access",
        domain="data_access",
        description=("get_generated_file / list_generated_files 声明：会话已生成文件（地图/报告/交付/配准/简报）的目录与单文件权威详情（refs-only，不含下载票据）。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="dataset_materialization", name="远程数据受控物化", category="data_access",
        domain="data_access",
        description=("materialize_dataset / materialize_remote_raster_asset / read_coverage_subset 声明：远程查询/COG 资产/OGC Coverage 的显式预算窗口读取与本地 ref 物化（SSRF 门 + 可取消 + 请求记账）。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="field_contract_authoring", name="业务字段合同", category="data_access",
        domain="data_access",
        description=("webgis_field_contract_* 四工具声明：数据集业务字段合同（类型/必填/取值域/唯一性/条件规则）的草稿、检视、幂等评估作业与激活证据收据。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),

        CapabilityDescriptor(
            id="poi_query", name="POI 要素获取", category="data_access",
            description="按范围/类别获取点要素（本地优先，在线兜底）。",
            output_artifact_types=["poi_feature_set"],
            geometry_requirements=["point"],
            preferred_execution="local_first",
            compatible_map_models=["visual_heatmap", "point_overlay", "simple_point_map",
                                   "proportional_symbol", "categorical_thematic"],
            purpose_template="{subject} 要素获取",
            version="1.0",
        ),

        CapabilityDescriptor(
            id="admin_boundary_query", name="行政区边界获取", category="data_access",
            description="获取行政区边界面（本地 SHP 优先）。",
            # V3：算法面 admin.boundary_lookup（buffer/裁剪变体）输出一般
            # 多边形要素集，与 admin_boundary_set 并列为合法输出。
            output_artifact_types=["admin_boundary_set", "polygon_feature_set"],
            geometry_requirements=["polygon"],
            compatible_map_models=["administrative_aggregation"],
            purpose_template="行政边界/区划面获取",
        ),

        # ── 数据控制平面（Data Control Plane V4 / GeoCompute V5）──────────
        # 会话数据资产摄取/目录/联邦查询/工作空间快照能力面（工具直连，
        # 算法面无对应实现者 —— 与 poi_query 同为数据获取类能力）。

        CapabilityDescriptor(
            id="dataset_ingest", name="数据集摄入", category="data_access",
            description="内联 GeoJSON FeatureCollection 摄入会话：指纹去重、"
                        "有界画像、质量诊断、产物登记（有界返回，不含数据本体）。",
            output_artifact_types=["feature_collection"],
            preferred_execution="async",
            purpose_template="{subject} 数据集摄入",
        ),

        CapabilityDescriptor(
            id="linked_exploration", name="多图联合筛选与持久探索视图", category="data_access",
            description="围绕单一授权矢量源的多图联合探索：分类/数值区间条件"
                        "组合求值（条件间 AND、同控件内 typed 值 OR）、facet 口径"
                        "统计、服务端完整集合句柄、命名持久视图（源锚校验/CAS）"
                        "与三格式冻结导出（Pi 与 UI 同一服务面）。",
            output_artifact_types=["stats_table"],
            preferred_execution="local_first",
            deterministic=True,
            purpose_template="{subject} 联合筛选探索",
        ),
        CapabilityDescriptor(
            id="coordinate_operations", name="可审阅坐标操作与派生重投影", category="data_access",
            description="已确认源 CRS 矢量的坐标操作作者面：服务器签发候选"
                        "（含不可执行项与格网原因）、锁定冻结操作与环境证据、"
                        "有界预览、durable 全量派生重投影（all-or-nothing）产出"
                        "带 target CRS 的完整成果与独立 WGS84 显示副本。",
            output_artifact_types=["feature_collection"],
            preferred_execution="local_first",
            deterministic=True,
            purpose_template="{subject} 坐标操作重投影",
            version="1.0",
        ),

        CapabilityDescriptor(
            id="data_join_authoring", name="数据关联与空间富集", category="data_access",
            description="两源关联作者面：属性键/空间点面关联计划（键变换、"
                        "基数与空值政策、字段映射、聚合），全量键/基数/未匹配"
                        "诊断，durable 执行产出完整派生表/富集图层（GeoJSON/行集"
                        "+ DataObject 收据）。",
            # durable 产物有两形：属性键关联保留左几何 → 富化 GeoJSON 图层
            # （feature_collection），纯行集模式 → stats_table。只声明
            # stats_table（几何族 table）会把富化图层误判成纯表，地图模型
            # 路由拿不到要素层。
            output_artifact_types=["stats_table", "feature_collection"],
            preferred_execution="local_first",
            deterministic=True,
            purpose_template="{subject} 数据关联",
            version="1.0",
        ),
        CapabilityDescriptor(
            id="data_fusion_authoring", name="多源实体融合", category="data_access",
            description="多来源同一地理实体的可证明融合作者面：来源资格卡、"
                        "融合预览（只读不合并）、ID/空间/名称三通道 blocking "
                        "匹配与证据评分、歧义保护、字段/几何冲突审阅（CAS "
                        "决定+人工锁定）、受权 commit 产出不可变融合数据集"
                        "版本（provenance/质量报告/许可署名随附）、来源刷新"
                        "影响面与锁定继承。",
            output_artifact_types=["feature_collection"],
            status="planned",  # 工具面真实在场（0854e1326），native 算法未落地——platform.py 同口径
            preferred_execution="local_first",
            deterministic=True,
            purpose_template="{subject} 实体融合",
            version="1.0",
        ),
        CapabilityDescriptor(
            id="federated_dataset_query", name="联邦数据集查询", category="data_access",
            description="N 源（2..4）有界左深链式联邦查询：属性/空间连接与"
                        "聚合逐跳串联，成本排序、最小投影、半连接约减、"
                        "逐跳预算 fail-fast。",
            output_artifact_types=["stats_table"],
            preferred_execution="celery",
            purpose_template="{subject} 联邦查询",
        ),

        CapabilityDescriptor(
            id="workspace_state_inspection", name="工作空间状态检视",
            category="data_access",
            description="只读检视会话工作空间（产物账本、图层引用、快照清单）。",
            preferred_execution="local_first",
            deterministic=True,
            purpose_template="{subject} 工作空间检视",
        ),

        CapabilityDescriptor(
            id="workspace_snapshot", name="工作空间快照", category="data_access",
            description="工作空间快照保存/恢复：产物账本 + 图层引用 + 视图设置，"
                        "可选物化存活载荷到持久内容库。",
            preferred_execution="async",
            deterministic=False,
            purpose_template="{subject} 工作空间快照",
        ),

        # ── 数据准备（sdo #1868）：inspect→propose→prepare→bind 工具面 ───
        # prepare_dataset 等工具声明 capabilities=["data_preparation"]，
        # 未注册即 manifest fatal（app 严格模式启动失败）。工具直连类
        # 与 poi_query 同格，算法绑定由 algorithms/data_access.py 登记。
        CapabilityDescriptor(
            id="data_preparation", name="数据集准备", category="data_access",
            description="多源空间数据自动准备：字段提案/计划执行/语义绑定"
                        "（inspect→propose→validate→prepare→bind，只读检视+受控写入）。",
            preferred_execution="async",
            deterministic=False,
            purpose_template="{subject} 数据准备",
            version="1.0",
        ),

        # ── Track B（M14）：图层浏览/聚合只读读面 ────────────────────────
        # 会话 ref 的有界分页浏览（order/where typed AST/bbox/fields）、
        # 分组聚合（count/sum/mean/min/max 全扫口径）与单要素详情 —— 工具
        # 直连（webgis_layer_features_page / webgis_layer_aggregate /
        # webgis_layer_feature_detail），每个操作在 algorithms/data_access.py 单独绑定
        # （与 poi_query 同为数据获取类能力）。
        CapabilityDescriptor(
            id="layer_browse", name="图层要素浏览", category="data_access",
            description="会话图层要素的有界分页浏览与窗口聚合：排序/typed 谓词/"
                        "bbox 窗口/字段投影、分组计数与单要素详情（只读，不整包拉取）。",
            preferred_execution="local_first",
            deterministic=True,
            supports_large_data=True,
            purpose_template="{subject} 图层浏览",
            version="1.0",
        ),

        # ── GOAL 01：空间语义契约检视只读面 ────────────────────────────
        # inspect_spatial_semantics 工具直连（按分析/数据域载入）：数据 → typed
        # SpatialSemanticContract 投影（CRS 来源四态/坐标结构/轴序嫌疑/
        # 计算空间推荐/尺度精度/偏移帧风险）。检视类能力（与 layer_browse
        # 同为只读取面），preflight 判定真相在
        # app/services/gis_harness/spatial_semantics/。
        CapabilityDescriptor(
            id="spatial_semantics", name="空间语义契约检视",
            category="data_access",
            description="数据的空间语义只读检视：CRS 声明来源（declared/"
                        "rfc7946_default/assumed/unknown）、坐标结构/轴序嫌疑/"
                        "偏移帧归一链、计算空间推荐（UTM/极区/测地）与尺度精度"
                        "—— 度量敏感工具执行前的 typed 判定（未知不猜）。",
            preferred_execution="local_first",
            deterministic=True,
            purpose_template="{subject} 空间语义检视",
            version="1.0",
        ),

        # ── GOAL-20261129-02：可复用空间查询视图 ────────────────────────
        # 属性+精确空间谓词的持久查询定义：inspect/plan/preview（只读）+
        # save/preview_diff/materialize/apply/delete（持久化与物化面）。
        # 工具直连（webgis_query_view_*），算法绑定见
        # algorithms/data_access.py（spatial_query_view.query / .persist）。
        CapabilityDescriptor(
            id="spatial_query_views", name="空间查询视图",
            category="data_access",
            description="把临时筛选提升为可复用的空间查询视图：typed 属性+空间"
                        "谓词（within/intersects/touches/distance_within 米/"
                        "显式 CRS）、参数化与 canonical fingerprint、持久化与"
                        "源锚 stale 语义、物化为派生 ref 并上图（源永不改写）。",
            preferred_execution="local_first",
            deterministic=True,
            supports_large_data=True,
            purpose_template="{subject} 空间查询视图",
            version="1.0",
        ),
]
