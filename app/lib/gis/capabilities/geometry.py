"""几何处理 能力包（ADR-0099 §34 domain packs）。

描述符逐字迁自 capability_registry._SEED_CAPS（2026-09 split）。
新能力在各自域模块注册，勿回填中央文件。
"""
from __future__ import annotations

from typing import List

from app.lib.gis.capability_registry import CapabilityDescriptor

CAPABILITIES: List[CapabilityDescriptor] = [
# 12-12 P1 WP8：planned 工具面能力（声明见各 register；无算法链 producer → 治理面 legal/metadata 通道）。
    CapabilityDescriptor(
        id="topology_workbench", name="拓扑规则工作台", category="analysis",
        domain="geometry",
        description=("topology_* 七工具 + inspect_edit_constraints + revalidate 声明：跨图层拓扑规则集作者面、durable 检查运行、分页问题面/证据 witness、修复预览与数据集编辑约束面（声明规则 + 基线违规）的只读复检。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="vector_feature_editing", name="矢量要素受控编辑", category="analysis",
        domain="geometry",
        description=("vector_dataset_provision / vector_feature_edit_preview / vector_feature_edit_commit / vector_feature_edit_history / vector_feature_lineage / get_impact 声明：typed 编辑目标供给、暂存预览（before/after diff + plan TTL）、会话锁 + 数据版本 CAS 提交、有界 journal 与分割/合并血缘及候选影响投影。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="vector_change_proposal", name="要素变更提案", category="analysis",
        domain="geometry",
        description=("vector_change_proposal_* 四工具声明：持久化待审变更提案的起草/列表/三方冲突 diff 与 rebase 预览（应用是所有者 REST 动作）。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),

        CapabilityDescriptor(
            id="geometry_buffer", name="几何缓冲", category="analysis",
            description="点/线/面缓冲几何。",
            input_artifact_types=["poi_feature_set", "point_feature_set", "line_feature_set", "polygon_feature_set"],
            output_artifact_types=["proximity_zone"],
            purpose_template="几何缓冲",
        ),

        CapabilityDescriptor(
            id="geometry_clip", name="几何裁剪", category="analysis",
            description="要素裁剪。",
            input_artifact_types=["poi_feature_set", "point_feature_set", "polygon_feature_set"],
            output_artifact_types=["polygon_feature_set"],
            purpose_template="几何裁剪",
        ),

        CapabilityDescriptor(
            id="geometry_dissolve", name="融合/溶解", category="analysis",
            description="同属性面融合。",
            input_artifact_types=["polygon_feature_set", "admin_boundary_set"],
            output_artifact_types=["polygon_feature_set"],
            purpose_template="融合溶解",
        ),

        CapabilityDescriptor(
            id="spatial_join", name="空间连接", category="analysis",
            description="按拓扑关系把右表属性挂到左表（区别于几何裁剪）。",
            input_artifact_types=["poi_feature_set", "polygon_feature_set"],
            output_artifact_types=["polygon_feature_set"],
            purpose_template="空间连接",
        ),

        # ── VNext：几何叠加/构造族能力（配套 algorithms/geometry.py 新描述符）──

        CapabilityDescriptor(
            id="geometry_overlay", name="几何叠加", category="analysis",
            description="GEOS 拓扑叠加（intersection/union/difference 等），纯拓扑不量度。",
            input_artifact_types=["polygon_feature_set", "line_feature_set",
                                  "point_feature_set", "poi_feature_set"],
            output_artifact_types=["polygon_feature_set", "line_feature_set", "point_feature_set"],
            purpose_template="几何叠加",
        ),

        CapabilityDescriptor(
            id="convex_hull", name="凸包", category="analysis",
            description="点/面要素集的最小凸包围合多边形。",
            input_artifact_types=["poi_feature_set", "point_feature_set", "polygon_feature_set"],
            output_artifact_types=["polygon_feature_set"],
            purpose_template="凸包围合",
        ),

        CapabilityDescriptor(
            id="voronoi_tessellation", name="Voronoi 剖分", category="analysis",
            description="点的 Voronoi/Thiessen 有限区域剖分（镜像外推 + 范围裁剪）。",
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_types=["polygon_feature_set"],
            geometry_requirements=["point"],
            purpose_template="Voronoi 服务区剖分",
        ),

        CapabilityDescriptor(
            id="multi_ring_buffer", name="多环缓冲", category="analysis",
            description="同心多距离环/环带（band 互斥、并集覆盖最大盘）。",
            input_artifact_types=["poi_feature_set", "point_feature_set",
                                  "line_feature_set", "polygon_feature_set"],
            output_artifact_types=["proximity_zone"],
            purpose_template="多环缓冲区",
        ),

        CapabilityDescriptor(
            id="geometry_centroid", name="几何中心统计", category="analysis",
            description="图层量纲摘要中的质心/平均中心（并集质心或显式 mean_center）。",
            input_artifact_types=["poi_feature_set", "point_feature_set",
                                  "line_feature_set", "polygon_feature_set"],
            output_artifact_types=["stats_table"],
            purpose_template="几何中心统计",
        ),
]
