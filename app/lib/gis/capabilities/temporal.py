"""时序分析 能力包（ADR-0099 §34 domain packs）。

描述符逐字迁自 capability_registry._SEED_CAPS（2026-09 split）。
新能力在各自域模块注册，勿回填中央文件。
"""
from __future__ import annotations

from typing import List

from app.lib.gis.capability_registry import CapabilityDescriptor

CAPABILITIES: List[CapabilityDescriptor] = [
# 12-12 P1 WP8：planned 工具面能力（声明见各 register；无算法链 producer → 治理面 legal/metadata 通道）。
    CapabilityDescriptor(
        id="temporal_media_delivery", name="时序媒体交付", category="platform",
        domain="temporal",
        description=("webgis_temporal_media_* 六工具声明：时序地图动画（G35）的能力探测、冻结计划预览、提交渲染编码核验发布、阶段状态、结果读取与协作取消。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),

        # ── GOAL 03：时态视图控制面（planned —— 工具面真实存在，非分析
        # producer；resolver 不派发为分析，仅作能力图节点/工具绑定契约）。
        CapabilityDescriptor(
            id="temporal_bind", name="时序视图绑定",
            category="platform", status="planned",
            description=(
                "把会话图层绑定为时序视图：探测时间字段/表示/粒度，真实帧"
                "写入 MapSpec temporal 契约（temporal_view_bind/unbind）。"),
        ),
        CapabilityDescriptor(
            id="temporal_control", name="时序播放控制",
            category="platform", status="planned",
            description=(
                "时序视图播放控制：seek/step/play/pause/rate/unpin"
                "（temporal_view_control/status）。"),
        ),
        CapabilityDescriptor(
            id="temporal_compare", name="时序两期对照",
            category="platform", status="planned",
            description=(
                "两期对照与跨帧共享固定分级（temporal_view_compare）。"),
        ),

        CapabilityDescriptor(
            id="temporal_profile", name="时间画像", category="statistics",
            description="时间字段/跨度/粒度画像（元数据，不产新数据）。",
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_types=["stats_table"],
            purpose_template="时间维度画像",
        ),

        CapabilityDescriptor(
            id="temporal_aggregate", name="时间聚合", category="statistics",
            description="按时间窗重采样汇总。",
            input_artifact_types=["point_feature_set", "poi_feature_set"],
            output_artifact_types=["stats_table"],
            purpose_template="时间聚合统计",
        ),

        CapabilityDescriptor(
            id="temporal_trend", name="时序趋势", category="analysis",
            domain="statistics", description="时间维度的趋势/聚合/时空热点分析。",
            input_artifact_types=["poi_feature_set", "raster_surface", "stats_table"],
            output_artifact_types=["stats_table", "raster_surface"],
            purpose_template="时序趋势",
        ),

        CapabilityDescriptor(
            id="change_detection", name="时序要素变化检测", category="analysis",
            description="矢量要素的双时相对比变化集（栅格图像变化用 raster_change_detection）。",
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_types=["change_set"],
            purpose_template="时序变化检测",
        ),

        # ── VNext（ADR-0099）：CUSUM 均值变点 ─────────────────────────
        CapabilityDescriptor(
            id="temporal_change_point", name="时序均值变点", category="analysis",
            description="CUSUM 单均值漂移定位 + 固定种子 bootstrap 显著性（多变点不在模型内）。",
            input_artifact_types=["stats_table"],
            output_artifact_types=["stats_table"],
            purpose_template="时序均值变点检测",
        ),

        CapabilityDescriptor(
            id="temporal_smoothing", name="时序平滑与缺口填补",
            category="analysis",
            description=(
                "时间序列预处理：Savitzky-Golay / 滑动均值平滑与线性/"
                "最近邻缺口填补（填补位置显式标记）；NDVI/EVI 时序、"
                "SAR 时序等连续观测序列的标准化预处理。"),
            input_artifact_types=["stats_table", "raster_surface"],
            output_artifact_types=["stats_table"],
            purpose_template="时序平滑与缺口填补",
        ),
]
