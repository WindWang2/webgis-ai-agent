"""网络分析 能力包（ADR-0099 §34 domain packs）。

描述符逐字迁自 capability_registry._SEED_CAPS（2026-09 split）。
新能力在各自域模块注册，勿回填中央文件。
"""
from __future__ import annotations

from typing import List

from app.lib.gis.capability_registry import CapabilityDescriptor

CAPABILITIES: List[CapabilityDescriptor] = [

        CapabilityDescriptor(
            id="proximity_buffer", name="邻近缓冲", category="analysis",
            description="距离缓冲区生成。",
            input_artifact_types=["poi_feature_set", "point_feature_set",
                                  "line_feature_set", "polygon_feature_set"],
            output_artifact_types=["proximity_zone"],
            compatible_map_models=["proximity_overlay"],
            purpose_template="邻近缓冲",
        ),

        CapabilityDescriptor(
            id="service_area", name="网络服务区", category="network",
            domain="network",
            description="等时圈/网络可达服务区。",
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            # G13：+stats_table —— 多方案覆盖一致性（network.service_coverage
            # .consistency）的产物是覆盖边集 Jaccard/差异统计表，不是服务区面；
            # 能力层承认该输出（additive），算法层仍按 capability 声明校验。
            output_artifact_types=["service_area", "stats_table"],
            compatible_map_models=["proximity_overlay"],
            purpose_template="网络服务区",
        ),

        CapabilityDescriptor(
            id="shortest_path", name="最短路径", category="network",
            domain="network", description="网络最短路径。",
            output_artifact_types=["line_feature_set"],
            purpose_template="最短路径",
        ),

        CapabilityDescriptor(
            id="closest_facility", name="最近设施", category="network",
            domain="network", description="从需求点到设施集合的 top-K 最近路径。",
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_types=["line_feature_set"],
            purpose_template="最近设施分析",
        ),

        CapabilityDescriptor(
            id="accessibility", name="网络可达性", category="network",
            domain="network", description="需求点对设施集合的可达性指标计算（15 分钟生活圈等）。",
            input_artifact_types=["point_feature_set"],
            output_artifact_types=["service_area", "stats_table"],
            compatible_map_models=["proximity_overlay"],
            purpose_template="网络可达性分析",
        ),

        CapabilityDescriptor(
            id="od_matrix", name="OD 成本矩阵", category="network",
            domain="network", description="多起点×终点网络成本矩阵。",
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_types=["od_matrix"],
            compatible_map_models=["flow_od_arc"],
            purpose_template="起讫点（OD）矩阵",
        ),

        CapabilityDescriptor(
            # ADR-0092 D：OD 边 → 带权流向线要素（flow_od_arc 渲染输入）。
            id="od_flow_mapping", name="OD 流向图", category="network",
            domain="network", description="把 OD 对（坐标+权重）构建为有界流向线要素层。",
            input_artifact_types=["od_table", "line_feature_set"],
            output_artifact_types=["line_feature_set"],
            compatible_map_models=["flow_od_arc"],
            purpose_template="OD 流向表达",
        ),

        CapabilityDescriptor(
            id="location_allocation", name="区位配置", category="network",
            domain="network", description="设施选址-分配优化（tier-3 门控）。",
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_types=["point_feature_set", "stats_table"],
            purpose_template="区位配置优化",
        ),

        CapabilityDescriptor(
            id="route_optimization", name="路线优化", category="network",
            domain="network", description="多站点访问顺序优化（VRP，tier-3 门控）。",
            input_artifact_types=["point_feature_set"],
            output_artifact_types=["line_feature_set"],
            purpose_template="访问路线优化",
        ),

        # ── Foundation V2 (A4)：引力可达性 / 空间相互作用 / 网络中心性 ──
        CapabilityDescriptor(
            id="gravity_accessibility", name="引力可达性", category="network",
            domain="network",
            description="Hansen 势能模型 A_i=Σ S_j^α/d_ij^β：以路网 OD 成本为距离，"
                        "输出逐需求点可达性得分与 top-3 设施贡献份额。",
            input_artifact_types=["point_feature_set"],
            output_artifact_types=["stats_table"],
            purpose_template="引力可达性分析",
        ),

        CapabilityDescriptor(
            id="spatial_interaction", name="空间相互作用", category="network",
            domain="network",
            description="Huff 概率模型 P_ij：需求点选择各设施的概率、市场份额、"
                        "专属（captive）份额与份额熵。",
            input_artifact_types=["point_feature_set"],
            output_artifact_types=["stats_table"],
            purpose_template="空间相互作用分析",
        ),

        CapabilityDescriptor(
            id="network_centrality", name="网络中心性", category="network",
            domain="network",
            description="路网节点中心性（度/接近/介数/边介数）：精确 Brandes 与"
                        "固定种子采样两种实现变体，规模护栏先行。",
            input_artifact_types=[],
            output_artifact_types=["stats_table"],
            purpose_template="网络中心性分析",
        ),

        # ── VNext（ADR-0099）：外部服务商网络服务绑定（消除 network_tool_orphan）──
        # 这三个能力是外部 API 客户端语义（高德/百度），不是本地路网分析：
        # deterministic=False（服务商侧实时数据，逐次调用不可复现），
        # 外部依赖（API Key / 配额）在算法 limitations 中披露。
        CapabilityDescriptor(
            id="external_route_planning", name="外部路径规划", category="network",
            domain="network",
            description="经外部服务商（高德/百度）API 的点对点路径规划（驾车/步行/骑行/公交），"
                        "返回距离、耗时与路线坐标；依赖服务商 API Key。",
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_types=["line_feature_set"],
            deterministic=False,
            purpose_template="外部路径规划",
        ),

        CapabilityDescriptor(
            id="transit_routing", name="公交路径规划", category="network",
            domain="network",
            description="起终点间公交/地铁换乘方案查询（步行段+乘车段，含换乘次数、总耗时、票价；"
                        "外部服务商 API，当前仅高德）。",
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_types=["line_feature_set"],
            deterministic=False,
            purpose_template="公交换乘方案查询",
        ),

        CapabilityDescriptor(
            id="traffic_status", name="实时路况", category="network",
            domain="network",
            description="指定矩形/圆形范围内的实时道路拥堵状态查询（拥堵等级+路段长度；"
                        "外部服务商 API，实时语义、结果不缓存）。",
            output_artifact_types=["stats_table"],
            deterministic=False,
            purpose_template="实时路况查询",
        ),

        # ── GOAL-20261129-03：时变交通网络域（时间表/FIFO 分时成本）────
        CapabilityDescriptor(
            id="temporal_network_inspection", name="时变网络体检", category="network",
            domain="network",
            description="时刻表结构/服务日/跨午夜班次/分时窗口覆盖的资格预览"
                        "（只读口径检查，不产生分析结果）。",
            input_artifact_types=["line_feature_set"],
            output_artifact_types=["stats_table"],
            purpose_template="时变网络资格检查",
        ),

        CapabilityDescriptor(
            id="temporal_route", name="时变最早到达路径", category="network",
            domain="network",
            description="给定出发时刻的多模式 earliest-arrival 路径：步行网接驳"
                        "+ 时刻表公交（候车/换乘/接驳显式分解，FIFO 保证早出发不晚到）。",
            input_artifact_types=["line_feature_set", "point_feature_set"],
            output_artifact_types=["line_feature_set"],
            purpose_template="时变路径规划",
        ),

        CapabilityDescriptor(
            id="temporal_accessibility", name="时段可达性与供需", category="network",
            domain="network",
            description="多 departure window 的服务覆盖/可达机会/供给压力与分区"
                        "差异（时间表驱动，容量与开放时段显式入模）。",
            input_artifact_types=["line_feature_set", "point_feature_set"],
            output_artifact_types=["stats_table"],
            purpose_template="时段可达性分析",
        ),
]
