"""网络分析 域算法包（ADR-0099 §34 domain packs）。

描述符逐字迁自 algorithm_registry._SEED_ALGORITHMS（2026-09 split）；
中央 registry 只聚合与校验 —— 本模块是 network 域的唯一事实源，
新算法在各自的域模块注册，勿回填中央文件。

VNext（ADR-0099）：为网络族补齐科学元数据（方法出处 / CRS 类 / 假设 /
局限 / conformance 节点 / fallback 语义），并登记外部服务商网络服务
（plan_route / search_transit_route / get_traffic_status —— 诚实声明外部
依赖与不可复现性），新增 network_shortest_path / network_od_matrix /
network_service_area 参数契约（工具签名对齐 —— parity 门校验）。

距离语义（反目标「不得静默用欧氏替代路网」）：
- 本地路网族（shortest_path / od_matrix / service_area.multi /
  closest_facility）边权 = haversine 长度或其派生时间 → crs_class=GEODESIC；
- network.service_area.simple 是速度表×时间的**直线缓冲** —— 路网等时圈的
  接近性代理（proxy），非近似（approximation），fallback 语义如实声明；
- 外部路径规划（plan_route 等）是服务商语义，与本地路网族互为独立实现，
  不构成 fallback 关系。
"""
from __future__ import annotations

from typing import List

from app.lib.gis.algorithm_registry import (
    AlgorithmDescriptor,
    BackendVariant,
    NumericalTolerance,
    ResourceEnvelope,
)
from app.lib.gis.parameter_contracts import ParameterContract, ParameterSpec

ALGORITHMS: List[AlgorithmDescriptor] = [

        AlgorithmDescriptor(
            id="network.isochrone", name="网络等时圈",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_isochrone_typed_validation",
                "tests/unit/gis/test_algo_conformance_v2.py::test_isochrone_unconfigured_provider_typed_error",
            ],
            capabilities=["service_area"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="service_area",
            tool_candidates=["isochrone_analysis"],
            cpu_cost="high", memory_cost="medium", io_cost="high",
            deterministic=False, random_seed_policy="none",
        preferred_execution_policy="ASYNC",
            compatible_map_models=["proximity_overlay"],
            priority=10,
            algorithm_family="isochrone",
            assumptions=[
                "外部高德路径规划 API 沿路网采样近似等时圈",
                "mode 速度表：walking 80 / cycling 250 / driving 667 / transit 417 m/min",
            ],
            limitations=[
                "依赖外部 AMAP_API_KEY 与服务商可用性（结果含 fetched_at 戳）；"
                "本地路网等时圈用 network.service_area.multi（network_service_area / isochrone_network）",
                "等时圈形态由服务商语义决定，与本地路网构图结果可不同",
            ],
            crs_class="GEOGRAPHIC_OK",
            uncertainty_outputs=[],
            # m6（契约评审）：外部 API 语义依赖服务商（结果含 fetched_at），
            # 诚实声明非确定性 —— 与同族 external 工具一致。
            scientific_status="EXPERIMENTAL",
        ),

        AlgorithmDescriptor(
            id="network.service_area.simple", name="简化服务区（速度表缓冲）",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_service_area_simple_travel_time_radius_oracle",
            ],
            capabilities=["service_area"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="service_area",
            approximate=True,
            tool_candidates=["service_area_simple"],
            cpu_cost="medium", memory_cost="low", io_cost="low",
            preferred_execution_policy="ASYNC",
            compatible_map_models=["proximity_overlay"],
            fallback_algorithms=["network.isochrone"],
            priority=20,
            algorithm_family="proximity_proxy",
            assumptions=[
                "距离 = 速度表[mode] × travel_time_min 的直线（欧氏）缓冲：walking 5 / cycling 15 / driving 40 km/h",
                "不做路网构图、不解析拓扑 —— 输出是设施点的等距圆，非沿路可达范围",
            ],
            limitations=[
                "接近性代理（proxy）：速度表×时间的直线（欧氏）缓冲，忽略路网拓扑/单行线/障碍/河流分隔，实际路网可达范围可显著小于缓冲圈",
                "跨水系/高架隔断的区域会严重高估覆盖（用 network.isochrone / network.service_area.multi 做真实路网等时圈）",
                "速度为模式级常数，不含拥堵与路况",
            ],
            crs_class="GEOGRAPHIC_OK",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            scientific_status="EXPERIMENTAL",
        fallback_semantics={"network.isochrone": "proxy"},
        ),

        AlgorithmDescriptor(
            id="network.shortest_path", name="最短路径", category="network_analysis",
            capabilities=["shortest_path"],
            output_artifact_type="line_feature_set", tool_candidates=["network_shortest_path"],
            cpu_cost="high", memory_cost="medium", io_cost="high",
            preferred_execution_policy="ASYNC", priority=10,
            algorithm_family="shortest_path",
            method_references=["dijkstra1959"],
            assumptions=[
                "边权 = length_m（haversine 测段长）或 travel_time_s（长度/属性速度），Dijkstra/A* 在有向图上最优",
                "A* 启发式 = haversine直线距 × 图内最小每米成本（对任意阻抗可采，#447）",
                "坐标端点自动捕捉到最近边并插入虚拟节点（GIS-01），路线真正起止于捕捉点",
                "转向惩罚（travel_time_s 阻抗 + penalty>0）经边状态搜索只在实际转向处计（#455）",
            ],
            limitations=[
                "端点捕捉容差默认 500 m：超容差捕捉 confidence=0 并在结果警告中披露（不拒绝请求）",
                "图不连通时返回 total_cost=inf 的空路线（origin/destination 保留），不静默以欧氏距离替代路网距离",
                "边长为 haversine（测地）近似，无高程/坡度阻抗",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_issue447_astar_optimal.py::TestAStarAdmissibleHeuristic::test_astar_matches_dijkstra_on_express_detour",
                "tests/unit/test_network_issue447_astar_optimal.py::TestAStarDifferentialProperty::test_astar_cost_equals_dijkstra_cost_randomized",
                "tests/unit/test_network_issue455_turn_penalty.py::TestPenaltyChargedOnlyAtActualTurns::test_single_90_degree_turn_accrues_one_penalty",
                "tests/unit/test_network_analyst.py::TestNetworkRoutingService::test_shortest_path_dijkstra",
                "tests/unit/test_network_science_vnext.py::test_shortest_path_six_node_chain_exact_cost",
            ],
            parameter_contract_ref="network_shortest_path",
        ),

        AlgorithmDescriptor(
            id="network.closest_facility", name="最近设施", category="network_analysis",
            capabilities=["closest_facility"],
            output_artifact_type="line_feature_set",
            tool_candidates=["network_closest_facility"],
            cpu_cost="high", memory_cost="medium", io_cost="high",
            preferred_execution_policy="ASYNC", priority=10,
            algorithm_family="closest_facility",
            method_references=["dijkstra1959"],
            assumptions=[
                "所有 需求×设施 对的代价来自同一棵逐起点 Dijkstra 最短路树（#489），选 K 近仅在代价上排序",
                "travel_direction 决定方向性：incident_to_facility（需求→设施）或 facility_to_incident",
                "零代价匹配（需求点恰在设施处）是合法匹配（#456）",
            ],
            limitations=[
                "网络不连通/超出 cutoff 的需求点不产路线，逐一点列入 summary.unmatched_demand_ids（不静默丢弃）",
                "OD 树代价不含转向惩罚（树无路径上下文，#455 跨工具语义）",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_analyst.py::TestNetworkClosestFacilityService::test_closest_facility",
                "tests/unit/test_network_issue453_od_snapping_consistency.py::TestClosestFacilityConsistency::test_closest_facility_cost_matches_routing",
                "tests/unit/test_network_issue456_zero_distance_facility.py::TestZeroDistanceMatch::test_zero_distance_wins_over_nonzero_competitor",
                "tests/unit/test_network_issue540_perf_fixes.py::test_closest_facility_selection_matches_naive_all_pairs",
            ],
            fallback_algorithms=["network.shortest_path"],
        fallback_semantics={"network.shortest_path": "approximation"},
        ),

        AlgorithmDescriptor(
            id="network.od_matrix", name="OD 成本矩阵", category="network_analysis",
            capabilities=["od_matrix"],
            output_artifact_type="od_matrix",
            tool_candidates=["network_od_matrix", "distance_matrix_cn"],
            cpu_cost="high", memory_cost="medium", io_cost="high",
            preferred_execution_policy="ASYNC",
            compatible_map_models=["flow_od_arc"], priority=10,
            algorithm_family="od_matrix",
            method_references=["dijkstra1959"],
            assumptions=[
                "每个唯一起点一趟累积式 Dijkstra（#449），距离/时间沿同一最短路树累积（GIS-19）",
                "cutoff_s 以活动阻抗为单位（秒/米）；超出预算的对以 reachable=False + inf 返回，绝不静默缺行",
                "有向图语义：单行路网下 OD(A→B) ≠ OD(B→A)",
            ],
            limitations=[
                "OD 树代价不含转向惩罚（树无路径上下文，#455 跨工具语义）",
                "起点/终点捕捉在 500 m 容差内静默吸附最近边；捕捉距离在结果 snap_evidence 中逐端点披露",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_od_matrix_correctness.py::test_od_matrix_matches_direct_dijkstra_lengths",
                "tests/unit/test_od_matrix_correctness.py::test_od_matrix_dist_time_consistent_with_path",
                "tests/unit/test_network_issue449_od_cutoff.py::TestCutoffPlumbing::test_cutoff_never_returns_cells_beyond_it",
                "tests/unit/test_network_issue449_od_cutoff.py::TestAdversarial::test_disconnected_graph_unreachable",
            ],
            parameter_contract_ref="network_od_matrix",
        ),

        AlgorithmDescriptor(
            # ADR-0092 D：OD 边 → 有界带权流向线要素（flow_od_arc 渲染输入）。
            id="flow.od_arc_build", name="OD 流向构建", category="flow_analysis",
            capabilities=["od_flow_mapping"],
            input_artifact_types=["od_table"],
            output_artifact_type="line_feature_set",
            tool_candidates=["od_flow_edges"],
            cpu_cost="medium", memory_cost="medium", io_cost="medium",
            preferred_execution_policy="ASYNC",
            algorithm_family="flow_mapping",
            assumptions=["OD 对 → 有界带权流向线（宽度映射显式参数，ADR-0092 D）"],
            limitations=["线宽是渲染量（非线性量纲）——地图模型 flow_od_arc 消费"],
            crs_class="CRS_AGNOSTIC",
            random_seed_policy="deterministic",
            scientific_status="VALIDATED",
            conformance_tests=[
                            "tests/unit/test_knowledge_registries_audit_fixes.py::test_flow_od_arc_model_geometry_and_artifact_parity",
                        ],
            compatible_map_models=["flow_od_arc"], priority=10,
        ),

        AlgorithmDescriptor(
            id="network.service_area.multi", name="多断点服务区", category="network_analysis",
            capabilities=["service_area"],
            output_artifact_type="service_area", tool_candidates=["network_service_area"],
            cpu_cost="high", memory_cost="medium", io_cost="high",
            preferred_execution_policy="ASYNC",
            compatible_map_models=["proximity_overlay"], priority=25,
            algorithm_family="isochrone",
            method_references=["dijkstra1959"],
            assumptions=[
                "有向图 Dijkstra 可达集（respect 单行线/障碍），逐 break 分类可达边并按剩余预算截断部分边（#618-20）",
                "工具契约 break 单位为分钟（工具 schema 未暴露 break_unit）；底层 engine 另支持 meters/seconds/km（km 按千米值换算为米）",
                "边界多边形 = 可达边在局部 UTM 的固定米半径缓冲并集（GIS-08/09，不桥接不可达缝隙）",
            ],
            limitations=[
                "等时圈多边形是可达路网的 150 m 平滑缓冲包络，不是精确步行/车行边界",
                "设施捕捉节点不在图内时该设施不产出服务区，id 在结果 summary.unreachable_facility_ids 中披露",
                "无投影（极区）退化为纬度校正的点缓冲 fallback（GIS-08）",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_service_area_correctness.py::test_isochrone_polygon_is_valid_and_geojson",
                "tests/unit/test_service_area_correctness.py::test_isochrone_does_not_bridge_disconnected_gap",
                "tests/unit/test_network_issue540_perf_fixes.py::test_service_area_one_copy_when_mid_edge_and_same_result",
            ],
            parameter_contract_ref="network_service_area",
        ),

        AlgorithmDescriptor(
            # VNext（scientific-honesty pack）：isochrone_network（app/tools/
            # advanced_spatial.py → calculate_isochrones）是「输入路网线要素 →
            # 本地构图 → Dijkstra 可达集」的真路网等时圈，此前注册在
            # ToolRegistry 却无 capability/算法绑定（network_tool_orphan）。
            # 独立成 descriptor 而非并入既有 service_area 算法：两处的
            # tool_candidates 为 legacy 精确契约（tests/unit/gis
            # test_network_family_registered_native / 顺序契约），不可扩展。
            # priority=30 落在 service_area.multi（25）之后，保持解析顺序。
            id="network.isochrone.local", name="本地路网等时圈", category="network_analysis",
            capabilities=["service_area"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="service_area",
            tool_candidates=["isochrone_network"],
            cpu_cost="high", memory_cost="medium", io_cost="high",
            preferred_execution_policy="ASYNC",
            compatible_map_models=["proximity_overlay"], priority=30,
            algorithm_family="isochrone",
            assumptions=[
                "输入路网线要素（调用方提供）建无向 MultiGraph，按 mode 速度×时间预算做 Dijkstra 可达集",
                "边长在局部 UTM 度量（to_utm_gdf 自动投影，GIS-02 同源语义）；设施投影到最近边后从两端点种子",
                "mode 速度表：walking 80 / cycling 250 / driving 667 / transit 417 m/min",
            ],
            limitations=[
                "无向图语义：单行线/转向限制不生效（需有向语义用 network.service_area.multi）",
                "单一时间断点（travel_time），不支持多 break 嵌套输出",
                "路网数据需调用方提供；空路网返回结构化失败（不静默空圈）",
            ],
            crs_class="GEOGRAPHIC_OK",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            numerical_tolerance="可达边计数与逐边全扫描参考一致（isochrone_443 等价测试）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_geo_analysis_isochrone_443.py::TestIsochroneEquivalence::test_reachable_counts_match_reference_scan",
                "tests/unit/test_geo_analysis_isochrone_443.py::TestIsochroneEquivalence::test_larger_cutoff_reaches_strictly_more",
                "tests/unit/test_geo_analysis_isochrone_443.py::TestAdversarialTopologies::test_disconnected_graph_stays_within_own_component",
                "tests/test_gis_audit_fixes.py::test_P3_4_multilinestring_edges_are_not_dropped",
            ],
        ),

        AlgorithmDescriptor(
            id="network.accessibility", name="网络可达性", category="network_analysis",
            capabilities=["accessibility"],
            output_artifact_type="service_area", tool_candidates=["network_accessibility"],
            cpu_cost="high", memory_cost="medium", io_cost="high",
            preferred_execution_policy="ASYNC",
            compatible_map_models=["proximity_overlay"], priority=10,
            algorithm_family="accessibility",
            # science-v3 审计 R1（F2）：2SFCA 源头 Luo & Wang 2003 与增强版
            # Luo & Qi 2009（E2SFCA）并列登记 —— 方法谱系完整可审计。
            method_references=["luo_wang2003", "luo_qi2009"],
            assumptions=[
                "2SFCA: 供给/需求两步浮动捕获 —— 第一步 R_j=容量_j/catchment 内需求权重和，第二步 A_i=Σ(cutoff 内 R_j)（Luo & Wang 2003）",
                "E2SFCA（Foundation V2 A4，Luo & Qi 2009）：cutoff 等分 decay_zones 带，带中点高斯权 w_r=exp(−0.5·(r+0.5)²)",
                "15min_circle 法：需求点在 cutoff 内可达任一设施即计入 served（0/1 覆盖，非 2SFCA）",
                "可达性以路网行程时间（分钟）度量，cutoff_minutes 为浮动捕获半径",
            ],
            limitations=[
                "容量/需求比值代理；2SFCA cutoff 内等权，E2SFCA 按等分带高斯衰减（decay_zones 1-10，缺省 3）——方法即精度权衡",
                "容量缺省 1.0：未提供 capacity 字段时 R_j 退化为供需计数比",
                "供需完全不可达的需求点计入 unserved（显式），score=0 的解释依赖供需总量披露",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_science_vnext.py::test_2sfca_single_facility_hand_computed_ratio",
                "tests/unit/test_network_science_vnext.py::test_2sfca_island_facility_ratio_and_unreachable_demand",
                # E2SFCA（A4）金标准节点列在 tests/unit/test_network_accessibility_v2.py
                # （test_e2sfca_three_node_hand_computed_golden /
                # test_e2sfca_nearer_demand_scores_higher）—— 本列表受既有
                # 契约测试锁定为 vnext 节点，不混列。
            ],
            parameter_contract_ref="network_accessibility_analysis",
        ),

        AlgorithmDescriptor(
            id="network.route_optimization", name="路线优化", category="network_analysis",
            capabilities=["route_optimization"],
            output_artifact_type="line_feature_set", tool_candidates=["optimize_route"],
            cpu_cost="high", memory_cost="medium", io_cost="high",
            preferred_execution_policy="ASYNC", priority=10,
            algorithm_family="route_optimization",
            assumptions=[
                "最近邻初始巡游 + 2-opt 局部搜索改进（有向代价矩阵，方向翻转计价 #540）",
                "leg 代价 = 活动阻抗下的路网最短路（OD 树重建，无逐 leg 重复寻路）",
            ],
            limitations=[
                "NN+2-opt 启发式非精确 TSP：解无最优性保证（迭代上限 100）",
                "不可达 leg 计 1e9 代价（巡游仍连贯，总代价如实累加 inf leg）",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_issue540_perf_fixes.py::test_two_opt_delta_matches_naive",
                "tests/unit/test_network_issue540_perf_fixes.py::test_two_opt_ladder_matches_naive",
                "tests/unit/test_network_issue540_perf_fixes.py::test_vrp_optimize_route_still_correct_end_to_end",
                "tests/unit/test_network_analyst.py::TestNetworkRouteOptimizationService::test_optimize_route_tsp",
            ],
        ),

        AlgorithmDescriptor(
            id="network.location_allocation", name="区位配置", category="network_analysis",
            capabilities=["location_allocation"],
            output_artifact_type="point_feature_set",
            tool_candidates=["location_allocation"],
            cpu_cost="high", memory_cost="medium", io_cost="medium",
            preferred_execution_policy="ASYNC", priority=30,
            algorithm_family="location_allocation",
            method_references=["teitz_bart1968", "hakimi1964"],
            assumptions=[
                "p_median 目标 = 最小化 Σ w_i·min_{j∈S} C_ij；max_coverage = 最大化 cutoff 内覆盖需求权重",
                "p_center（Foundation V2 A4，Hakimi 1964 max-min）= 最小化可达需求的最大服务成本（打平按总加权成本次级判据）",
                "代价矩阵 = 路网 OD 行程时间（不可达 = inf，参与目标时按 1e9 惩罚）",
            ],
            limitations=[
                "启发式 >20k 组合；exact ≤20k —— C(m,p) 枚举在预算内给出精确最优，超出切 Teitz-Bart 顶点替换 / 贪婪覆盖 / p-center 贪婪+顶点替换（≤10 轮）",
                "max_coverage 贪婪覆盖是次模函数的经典贪婪：有 (1−1/e)≈0.632 近似保证（无数据相关最坏界更差），非精确最优 —— 精确路径走 solver=exact_milp（network.mclp_exact）",
                "不可达需求点列入 summary.unassigned_ids（不参与选址目标）",
                "Teitz-Bart / p-center 启发式收敛依赖初始化（前 p 个候选），无多起点重启（summary.solver 披露 exact|heuristic）",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_allocation_scaling.py::test_small_exact_still_exact",
                "tests/unit/test_allocation_scaling.py::test_heuristic_selects_reasonable_sites",
                "tests/unit/test_allocation_scaling.py::test_large_p_median_uses_heuristic_and_terminates",
                "tests/unit/test_quality_dedup.py::test_allocation_unassigned",
                "tests/unit/test_p_center.py::test_p_center_exact_one_facility_golden",
                "tests/unit/test_p_center.py::test_p_center_heuristic_within_11pct_of_exact",
                "tests/unit/test_p_center.py::test_p_center_unreachable_demand_excluded_and_disclosed",
            ],
            parameter_contract_ref="location_allocation_analysis",
        ),

        # ── Foundation V3：p-median / p-center 精确 MILP（HiGHS）──────────
        # 与启发式描述符共享 location_allocation 能力与工具 —— exact/heuristic
        # 的分野是求解后端 + 独立算法 id，不另立能力（不拆语义凑数）。
        AlgorithmDescriptor(
            id="network.pmedian_exact", name="p-中位精确求解（MILP）", category="network_analysis",
            capabilities=["location_allocation"],
            output_artifact_type="point_feature_set", tool_candidates=["location_allocation"],
            cpu_cost="high", memory_cost="high", io_cost="medium",
            preferred_execution_policy="ASYNC", priority=31,
            deterministic=True, random_seed_policy="deterministic",
            algorithm_family="location_allocation",
            # science-v3 审计 R0（F1）：p-median MILP 的出处是 ReVelle &
            # Swain 1970（首次整数规划式）+ Hakimi 1964；church_revelle1974
            # 是 MCLP 文献，归还给 network.mclp_exact。
            method_references=["revelle_swain1970", "hakimi1964"],
            assumptions=[
                "0/1 MILP 精确式：min Σ w_i·c_if·x_if；Σ_f x_if=1 ∀可指派需求；x_if≤y_f；Σ_f y_f=p",
                "求解后端 scipy.optimize.milp（HiGHS 分支定界）：固定输入确定性复现",
                "代价矩阵 = 路网 OD 行程时间；不可达对从模型剔除（不引入 1e9 惩罚近似）",
            ],
            limitations=[
                "规模闸：需求×候选 ≤ 25000 且候选 ≤ 500 —— 超限抛 ResourceScaleMismatch 指向启发式路径（不静默回退）",
                "全程不可达需求点进 summary.unassigned_ids（不参与目标，与启发式语义一致）",
                "最优解不唯一时由 HiGHS 确定性给出其一；最优目标值不受影响",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            numerical_tolerance="小实例 MILP 目标与 C(m,p) 枚举最优一致（±1e-6）；两次运行逐位一致",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_v3.py::TestPMedianExactMILP::test_pmedian_exact_matches_enumeration_optimum",
                "tests/unit/test_network_v3.py::TestPMedianExactMILP::test_pmedian_exact_respects_demand_weights",
                "tests/unit/test_network_v3.py::TestPMedianExactMILP::test_pmedian_heuristic_within_20pct_of_exact",
                "tests/unit/test_network_v3.py::TestPMedianExactMILP::test_exact_milp_scale_guard_refusal_is_typed",
                "tests/unit/test_network_v3.py::TestPMedianExactMILP::test_pmedian_exact_service_discloses_highs_solver",
                "tests/unit/test_network_v3.py::TestExactMILPDeterminism::test_exact_milp_deterministic_same_result_twice",
            ],
            parameter_contract_ref="location_allocation_analysis",
            fallback_algorithms=["network.location_allocation"],
            fallback_semantics={"network.location_allocation": "approximation"},
            backend_variants=[
                BackendVariant(
                    id="milp_highs", backend="scipy", tool="location_allocation",
                    max_features=25000,
                    notes="HiGHS MILP；max_features 按需求×候选乘积语义（另有候选≤500 闸），超限诚实拒绝",
                ),
            ],
        ),

        AlgorithmDescriptor(
            id="network.pcenter_exact", name="p-中心精确求解（MILP）", category="network_analysis",
            capabilities=["location_allocation"],
            output_artifact_type="point_feature_set", tool_candidates=["location_allocation"],
            cpu_cost="high", memory_cost="high", io_cost="medium",
            preferred_execution_policy="ASYNC", priority=31,
            deterministic=True, random_seed_policy="deterministic",
            algorithm_family="location_allocation",
            method_references=["hakimi1964"],
            assumptions=[
                "Big-M 0/1 MILP：min z；z ≥ c_if·x_if − BigM(1−x_if)；Σ_f x_if=1；x_if≤y_f；Σ_f y_f=p（BigM=最大有限代价）",
                "Hakimi 1964 max-min 目标：最小化可指派需求的最大服务成本",
                "不可达需求不参与 max 目标（inf 不是服务成本）、进 summary.unassigned_ids —— 与既有 p-center 语义一致",
            ],
            limitations=[
                "规模闸：需求×候选 ≤ 25000 且候选 ≤ 500 —— 超限抛 ResourceScaleMismatch 指向启发式路径（不静默回退）",
                "MILP 主目标仅 z（max 服务成本）；打平时的次级总加权成本仅作披露，不进入最优化",
                "最优解不唯一时由 HiGHS 确定性给出其一；最优目标值不受影响",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            numerical_tolerance="小实例 MILP 目标与 C(m,p) 枚举最优一致（±1e-6）；两次运行逐位一致",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_v3.py::TestPCenterExactMILP::test_pcenter_exact_matches_enumeration_optimum",
                "tests/unit/test_network_v3.py::TestPCenterExactMILP::test_pcenter_exact_unreachable_demand_disclosed",
                "tests/unit/test_network_v3.py::TestExactMILPDeterminism::test_exact_milp_deterministic_same_result_twice",
                "tests/unit/test_network_v3.py::TestPMedianExactMILP::test_exact_milp_scale_guard_refusal_is_typed",
            ],
            parameter_contract_ref="location_allocation_analysis",
            fallback_algorithms=["network.location_allocation"],
            fallback_semantics={"network.location_allocation": "approximation"},
            backend_variants=[
                BackendVariant(
                    id="milp_highs", backend="scipy", tool="location_allocation",
                    max_features=25000,
                    notes="HiGHS MILP；max_features 按需求×候选乘积语义（另有候选≤500 闸），超限诚实拒绝",
                ),
            ],
        ),

        # ── science-v3（审计 04 域 R2/F8）：MCLP 精确 MILP（HiGHS）──────
        # 三目标（p-median/p-center/max_coverage）中最后补齐的 exact 路径：
        # max Σ w_i·z_i；z_i ≤ Σ_{j∈N_i} y_j；Σ_f y_f = p（N_i = 覆盖 i 的
        # 候选集，c_ij ≤ cutoff）。出处 church_revelle1974（MCLP 原始文献，
        # R0 之后从 pmedian_exact 归还到此）。
        AlgorithmDescriptor(
            id="network.mclp_exact", name="最大覆盖精确求解（MILP）", category="network_analysis",
            capabilities=["location_allocation"],
            output_artifact_type="point_feature_set", tool_candidates=["location_allocation"],
            cpu_cost="high", memory_cost="high", io_cost="medium",
            preferred_execution_policy="ASYNC", priority=32,
            deterministic=True, random_seed_policy="deterministic",
            approximate=False,
            complexity="NP-hard（MILP 分支定界，最坏指数）；模型 O(n+m) 变量、O(n+Σ|N_i|) 约束，规模由需求×候选乘积闸约束",
            algorithm_family="location_allocation",
            method_references=["church_revelle1974"],
            assumptions=[
                "0/1 MILP 精确式（Church & ReVelle 1974 MCLP）：max Σ w_i·z_i；z_i ≤ Σ_{j∈N_i} y_j；Σ_f y_f=p；N_i={j: c_ij ≤ cutoff}",
                "覆盖半径 cutoff 以活动阻抗为单位（默认行程时间秒，缺省 900s=15min，与启发式路径同缺省）",
                "求解后端 scipy.optimize.milp（HiGHS 分支定界）：固定输入确定性复现",
                "代价矩阵 = 路网 OD 行程时间；cutoff 外/不可达候选不进覆盖集（不引入软覆盖）",
            ],
            limitations=[
                "规模闸：需求×候选 ≤ 25000 且候选 ≤ 500 —— 超限抛 ResourceScaleMismatch 指向启发式路径（不静默回退）",
                "无候选落入 cutoff 的需求点不可能被覆盖：不进模型、进 summary.unassigned_ids（与枚举/启发式语义一致）",
                "最优解不唯一时由 HiGHS 确定性给出其一；最优覆盖权重不受影响",
                "贪婪启发式（network.location_allocation）保持 (1−1/e) 近似披露，绝不冒充精确",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            numerical_tolerance="小实例 MILP 覆盖目标与 C(m,p) 枚举最优一致（±1e-6）；两次运行逐位一致",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_mclp.py::TestMCLPExactMILP::test_mclp_exact_matches_enumeration_optimum",
                "tests/unit/test_network_mclp.py::TestMCLPExactMILP::test_mclp_exact_respects_demand_weights_and_cutoff_boundary",
                "tests/unit/test_network_mclp.py::TestMCLPExactMILP::test_mclp_exact_uncappable_demand_disclosed",
                "tests/unit/test_network_mclp.py::TestMCLPExactMILP::test_mclp_scale_guard_refusal_is_typed",
                "tests/unit/test_network_mclp.py::TestMCLPExactMILP::test_mclp_exact_service_discloses_highs_solver",
                "tests/unit/test_network_mclp.py::TestMCLPDeterminism::test_mclp_exact_deterministic_same_result_twice",
            ],
            parameter_contract_ref="location_allocation_analysis",
            fallback_algorithms=["network.location_allocation"],
            fallback_semantics={"network.location_allocation": "approximation"},
            backend_variants=[
                BackendVariant(
                    id="milp_highs", backend="scipy", tool="location_allocation",
                    max_features=25000,
                    notes="HiGHS MILP；max_features 按需求×候选乘积语义（另有候选≤500 闸），超限诚实拒绝",
                ),
            ],
        ),

        AlgorithmDescriptor(
            id="network.optimize_route", name="路线优化（VRP）", category="network_analysis",
            capabilities=["route_optimization"],
            output_artifact_type="line_feature_set",
            tool_candidates=["optimize_route"],
            cpu_cost="high", memory_cost="low", io_cost="medium",
            preferred_execution_policy="ASYNC", priority=30,
            algorithm_family="route_optimization",
            assumptions=[
                "最近邻初始巡游 + 2-opt 局部搜索改进（有向代价矩阵，方向翻转计价 #540）",
                "leg 代价 = 活动阻抗下的路网最短路（OD 树重建）",
            ],
            limitations=[
                "NN+2-opt 启发式非精确 TSP：解无最优性保证（迭代上限 100）",
                "stops 上限 200（工具层显式拒绝超限，2-opt 超线性）",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_issue540_perf_fixes.py::test_two_opt_delta_matches_naive",
                "tests/unit/test_network_issue540_perf_fixes.py::test_vrp_optimize_route_still_correct_end_to_end",
            ],
        ),

        # ── Foundation V2 (A4)：引力可达性 / Huff 相互作用 / 网络中心性 ──
        AlgorithmDescriptor(
            id="network.gravity_access", name="引力可达性", category="network_analysis",
            capabilities=["gravity_accessibility"],
            input_artifact_types=["point_feature_set"],
            output_artifact_type="stats_table",
            tool_candidates=["network_gravity_access"],
            cpu_cost="high", memory_cost="medium", io_cost="medium",
            preferred_execution_policy="ASYNC", priority=20,
            algorithm_family="gravity_model",
            method_references=["hansen1959", "zipf1946"],
            assumptions=[
                "A_i=Σ_j S_j^α/d_ij^β（Hansen 1959 势能/Zipf 1946 引力），S_j=设施容量（α∈[0,3]）",
                "d_ij=路网 OD 成本（活动阻抗，默认行程时间秒）；β∈[0.5,4] —— β 对成本单位敏感，跨阻抗不可比",
                "零成本对（需求与设施捕捉到同点）以 ε=1e-6 下限截断（不丢弃最可达对，除零防护）",
            ],
            limitations=[
                "不可达对跳过并计数披露（reachable/unreachable_pair_count）；无 cutoff 且全对不可达抛 DisconnectedNetwork",
                "top-3 设施贡献份额为展示截断（仅前 3 项，非全部供给分解）",
                "score 无量纲：只可用于相对排序与截断对比，不做绝对福利解释",
            ],
            crs_class="GEODESIC",
            scientific_preconditions=["point_support_required"],
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            numerical_tolerance="单对 A=S^α/d^β 闭式手算精确（±1e-9 相对）；确定性两次运行逐位一致",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_interaction.py::test_gravity_single_pair_hand_computed",
                "tests/unit/test_network_interaction.py::test_gravity_mass_exponent_acts_on_capacity",
                "tests/unit/test_network_interaction.py::test_gravity_nearer_demand_scores_higher",
                "tests/unit/test_network_interaction.py::test_gravity_unreachable_pairs_disclosed",
                "tests/unit/test_network_interaction.py::test_gravity_parameter_bounds_rejected",
                "tests/unit/test_network_interaction.py::test_interaction_tool_evidence_and_backend_diagnostic",
            ],
            parameter_contract_ref="gravity_accessibility_analysis",
        ),

        AlgorithmDescriptor(
            id="network.huff_interaction", name="Huff 空间相互作用", category="network_analysis",
            capabilities=["spatial_interaction"],
            input_artifact_types=["point_feature_set"],
            output_artifact_type="stats_table",
            tool_candidates=["network_huff_interaction"],
            cpu_cost="high", memory_cost="medium", io_cost="medium",
            preferred_execution_policy="ASYNC", priority=20,
            algorithm_family="spatial_interaction",
            method_references=["huff1964"],
            assumptions=[
                "P_ij=A_j·d_ij^−β/Σ_k A_k·d_ik^−β（Huff 1964），A_j=设施容量（吸引力，缺省 1.0）",
                "d_ij=路网 OD 成本（活动阻抗，默认秒）；候选集 = cutoff（活动阻抗单位）内可达设施",
                "熵为自然对数 Shannon 熵（按全部候选份额）；captive=候选集恰为单设施 {j} 的需求权重占比",
            ],
            limitations=[
                "零成本对以 ε=1e-6 截断；容量 0 的设施吸引力为 0（合法——份额为 0，非错误）",
                "候选集为空的需求点列入 unassigned_demand_ids（不虚构份额，不出现在分母）",
                "概率即期望客流占比的假设模型：不做随机效用离散选择估计/参数标定",
            ],
            crs_class="GEODESIC",
            scientific_preconditions=["point_support_required"],
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            numerical_tolerance="单设施 P=1（熵 0）与双等设施 P=0.5（熵 ln2）手算金标准（±1e-9）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_interaction.py::test_huff_single_facility_probability_one_entropy_zero",
                "tests/unit/test_network_interaction.py::test_huff_two_equal_facilities_split_half",
                "tests/unit/test_network_interaction.py::test_huff_market_and_captive_shares",
                "tests/unit/test_network_interaction.py::test_huff_cutoff_unassigned_disclosed",
                "tests/unit/test_network_interaction.py::test_huff_and_gravity_contracts_converge",
                "tests/unit/test_network_interaction.py::test_interaction_tool_evidence_and_backend_diagnostic",
            ],
            parameter_contract_ref="huff_interaction_analysis",
        ),

        AlgorithmDescriptor(
            id="network.centrality", name="网络中心性", category="network_analysis",
            capabilities=["network_centrality"],
            output_artifact_type="stats_table", tool_candidates=["network_centrality"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="ASYNC", priority=20,
            algorithm_family="network_centrality",
            method_references=["brandes2001"],
            assumptions=[
                "度数 = 入度+出度（DiGraph 语义：单行路段计数不对称，如实呈现）",
                "接近/介数以边权为距离最小化（travel_time_s 秒 / length_m 米），非跳数",
                "介数 Brandes 精确 n≤2000；n>2000 切 k=500 固定种子 42 采样（betweenness_mode 披露）",
                "edge_betweenness 节点级输出 = 关联边边介数之和（networkx 逐边精确 Brandes 聚合）",
                "DiGraph 接近中心性为入向语义（networkx reverse）：度量被其它节点到达的容易程度；按可达占比缩放",
            ],
            limitations=[
                "节点上限 20000（计算前 ResourceScaleMismatch 显式拒绝，不 OOM）",
                "edge_betweenness 仅边数≤1500 精确；超出诚实拒绝（不做假采样）",
                "逐节点输出上限 5000 行（按主指标降序裁剪，output_rows_trimmed 披露）",
                "采样介数为估计值：k=500 的排序噪声未给置信区间",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            random_seed_policy="fixed_seed",
            numerical_tolerance="星形/有向路径手算金标准（度/接近/介数逐点精确匹配）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_centrality.py::test_star_graph_degree_closeness_betweenness_golden",
                "tests/unit/test_network_centrality.py::test_directed_path_betweenness_and_closeness_golden",
                "tests/unit/test_network_centrality.py::test_closeness_uses_weight_not_topology_hops",
                "tests/unit/test_network_centrality.py::test_betweenness_switches_to_sampled_beyond_threshold",
                "tests/unit/test_network_centrality.py::test_edge_betweenness_scale_guard_refuses",
                "tests/unit/test_network_centrality.py::test_node_cap_guard_fires_before_compute",
                "tests/unit/test_network_centrality.py::test_output_row_cap_trims_with_disclosure",
                "tests/unit/test_network_centrality.py::test_invalid_metric_or_weight_raises_unsupported",
            ],
            parameter_contract_ref="network_centrality_analysis",
            backend_variants=[
                BackendVariant(
                    id="exact_brandes", backend="networkx", max_features=2000,
                    tool="network_centrality",
                    notes="n≤2000：Brandes 精确介数（带权，normalized）",
                ),
                BackendVariant(
                    id="sampled_brandes", backend="networkx", min_features=2001,
                    tool="network_centrality",
                    notes="n>2000：k=500（seed=42）采样介数，其余指标仍精确",
                ),
            ],
        ),

        # ── Foundation V3：特征向量中心性（Bonacich 1972，幂迭代）─────────
        # 与 network.centrality 共享 network_centrality 能力与工具；metrics
        # 枚举 additive 扩展（opt-in，不加进 all）→ 契约 version 1→2。
        AlgorithmDescriptor(
            id="network.eigenvector_centrality", name="特征向量中心性", category="network_analysis",
            capabilities=["network_centrality"],
            output_artifact_type="stats_table", tool_candidates=["network_centrality"],
            cpu_cost="medium", memory_cost="low", io_cost="low",
            preferred_execution_policy="ASYNC", priority=21,
            deterministic=True, random_seed_policy="deterministic",
            algorithm_family="network_centrality",
            method_references=["bonacich1972"],
            assumptions=[
                "Bonacich 1972 主特征向量中心性：A·x=λx，稀疏幂迭代（scipy CSR matvec）+ L2 归一",
                "收敛判据 L1 增量 < tol（缺省 1e-10）；实际迭代数/达成增量在 meta/summary 披露",
                "DiGraph 取左特征向量（入边语义，与 networkx 一致）：度量被高分层节点指向的程度",
                "无向/加权图与 networkx.eigenvector_centrality(weight=…) 逐点一致（rtol 1e-6）",
            ],
            limitations=[
                "负边权拒绝（UnsupportedMethod）：幂迭代依赖 Perron-Frobenius 非负前提，不做移位/取绝对值变通",
                "不连通图照常迭代：得分反映谱半径最大（主导）分量，谱半径并列时为主导向量混合 —— meta 显式披露",
                "max_iter 内未收敛不报错：converged=False + 实际迭代数/达成增量披露；孤立节点恒 0",
                "metrics=all 不含 eigenvector（历史 all 契约语义不变，需显式指定 metrics=eigenvector）",
            ],
            crs_class="GEODESIC",
            uncertainty_outputs=[],
            numerical_tolerance="与 networkx.eigenvector_centrality 一致（rtol 1e-6）；两次运行逐位一致",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/test_network_v3.py::TestEigenvectorCentrality::test_eigenvector_matches_networkx_weighted",
                "tests/unit/test_network_v3.py::TestEigenvectorCentrality::test_eigenvector_deterministic_reports_iterations",
                "tests/unit/test_network_v3.py::TestEigenvectorCentrality::test_eigenvector_negative_weight_rejected",
                "tests/unit/test_network_v3.py::TestEigenvectorCentrality::test_eigenvector_isolated_and_disconnected_disclosure",
            ],
            parameter_contract_ref="network_centrality_analysis",
        ),

        # ── VNext（ADR-0099）：外部服务商网络服务（消除 network_tool_orphan）──
        # 诚实登记：这些工具是高德/百度/OSRM API 的薄客户端，不是本地路网分析。
        # deterministic=False（服务商实时数据）；外部依赖进 limitations。
        AlgorithmDescriptor(
            id="network.route_external_api", name="外部路径规划（高德/百度/OSRM）",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_plan_route_unconfigured_typed_error",
                "tests/unit/test_osrm_routing.py::test_osrm_route_registered",
                "tests/unit/test_trip_planning.py::test_route_with_poi_authors_three_layers_and_camera",
            ],
            category="network_analysis",
            capabilities=["external_route_planning"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="line_feature_set",
            tool_candidates=["plan_route", "osrm_route", "route_with_poi"],
            cpu_cost="low", memory_cost="low", io_cost="high",
            preferred_execution_policy="ASYNC", priority=40,
            algorithm_family="external_routing",
            assumptions=[
                "路线/距离由服务商（高德、百度或 OSRM）路径规划 API 给出，本地不做路网构图",
                "输入为 WGS84 [lng,lat]，由服务商做坐标与路况语义解释",
                "route_with_poi 另经 Overpass 取路线 buffer 内真实 POI；耗时按出行方式口径披露",
            ],
            limitations=[
                "外部依赖：高德/百度需 API Key；OSRM / Overpass 免 Key 但有配额与可达性限制",
                "结果含 fetched_at 戳或会话缓存：实时路况敏感，逐次调用不可复现（deterministic=False）",
                "公共 OSRM 的 foot/cycling profile 可能是驾车口径；组合工具保留原值并单独估算 / 披露",
                "与服务商计费口径一致的路线不与本地路网分析（network.shortest_path）互相 fallback",
            ],
            crs_class="GEOGRAPHIC_OK",
            uncertainty_outputs=[],
            random_seed_policy="none",
            deterministic=False,
            scientific_status="EXPERIMENTAL",
        ),

        AlgorithmDescriptor(
            id="network.transit_route_external", name="公交路径规划（高德）",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_transit_route_typed_validation_and_unconfigured",
            ],
            category="network_analysis",
            capabilities=["transit_routing"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="line_feature_set",
            tool_candidates=["search_transit_route"],
            cpu_cost="low", memory_cost="low", io_cost="high",
            preferred_execution_policy="ASYNC", priority=40,
            algorithm_family="external_routing",
            assumptions=[
                "公交/地铁换乘方案（步行段+乘车段、换乘次数、总耗时、票价）完全由高德 API 给出",
                "city（起点城市）必填；跨城公交需 city_d",
            ],
            limitations=[
                "外部依赖：仅支持高德（需 AMAP_API_KEY）；策略 0=最快捷/1=最经济/2=最少换乘/3=最少步行/5=不乘地铁",
                "结果含 fetched_at 戳：班次时刻敏感，逐次调用不可复现（deterministic=False）",
            ],
            crs_class="GEOGRAPHIC_OK",
            uncertainty_outputs=[],
            random_seed_policy="none",
            deterministic=False,
            scientific_status="EXPERIMENTAL",
        ),

        AlgorithmDescriptor(
            id="network.traffic_status_external", name="实时路况（高德）",
            conformance_tests=[
                "tests/unit/gis/test_algo_conformance_v2.py::test_traffic_status_typed_validation_and_unconfigured",
            ],
            category="network_analysis",
            capabilities=["traffic_status"],
            output_artifact_type="stats_table",
            tool_candidates=["get_traffic_status"],
            cpu_cost="low", memory_cost="low", io_cost="high",
            preferred_execution_policy="ASYNC", priority=40,
            algorithm_family="traffic_status",
            assumptions=[
                "道路名+拥堵等级+路段长度由高德实时路况 API 给出；矩形或圆形查询范围",
                "拥堵等级：1=畅通 2=缓行 3=拥堵 4=严重拥堵（0=全部）",
            ],
            limitations=[
                "外部依赖：仅支持高德（需 AMAP_API_KEY）；采样时刻的路况，查询即过期",
                "实时语义显式不缓存（#702）——缓存即错误信息；逐次调用不可复现（deterministic=False）",
            ],
            crs_class="GEOGRAPHIC_OK",
            uncertainty_outputs=[],
            random_seed_policy="none",
            deterministic=False,
            scientific_status="EXPERIMENTAL",
        ),
    # ── GOAL-20261129-03：时变网络算法 ─────────────────────────────
    AlgorithmDescriptor(
        # science_v4 契约 ratchet：heavy（memory_cost=high）必须三声明。
        resource_envelope=ResourceEnvelope(
            bytes_per_feature=64.0,
            notes="每网络节点标签（到达时间/前驱/标志位）主数组；边扫描不复制",
        ),
        cancellation_profile="none",
        tolerance=NumericalTolerance(rtol=1e-9, atol=1e-9, policy="conformance"),
        id="network.temporal_route", name="时变最早到达路径", category="network_analysis",
        capabilities=["temporal_route"],
        output_artifact_type="line_feature_set", tool_candidates=["network_temporal_route"],
        # heavy（memory_cost=high）的规模窗口：取工具面活守卫
        # temporal_network_tools.TOOL_MAX_STOPS_ROUTE（先拒绝后求解）。
        backend_variants=[
            BackendVariant(
                id="nx_walk_td_dijkstra_csa", backend="networkx",
                tool="network_temporal_route",
                min_features=1, max_features=400,
                notes="max_features 按步行图节点数：工具面 ≤400（TOOL_MAX_STOPS_ROUTE），超限 typed 拒绝；TD-Dijkstra + CSA",
            ),
        ],
        cpu_cost="medium", memory_cost="high", io_cost="medium",
        preferred_execution_policy="ASYNC", priority=10,
        algorithm_family="time_dependent_shortest_path",
        method_references=["dijkstra1959", "delling2009time"],
        assumptions=[
            "边到达函数满足 FIFO（分段常速窗口构造期成立；τ 曲线构造期已证 1+dτ/dt>=0）",
            "封闭窗口按 FIFO-with-waiting：入口等待至窗口结束再通行",
            "步行接驳沿步行网（静态 travel_time），不用直线距离冒充路网时间",
        ],
        limitations=[
            "步行速度当日恒定（显式边界）；无实时交通/晚点模型",
            "transit 段为计划时刻表（CSA earliest arrival），错过班车如实反映",
        ],
        crs_class="GEODESIC",
        uncertainty_outputs=[],
        random_seed_policy="deterministic",
        scientific_status="VALIDATED",
        conformance_tests=[
            "tests/unit/test_temporal_td_dijkstra.py",
            "tests/unit/test_temporal_csa.py",
            "tests/unit/test_temporal_multimodal.py",
        ],
    ),
    AlgorithmDescriptor(
        # science_v4 契约 ratchet：heavy（cpu/memory=high）必须三声明。
        resource_envelope=ResourceEnvelope(
            bytes_per_feature=96.0,
            notes="每需求点/设施窗口累计数组（E2SFCA 分段）；窗口数显式、规模闸先拒绝后物化",
        ),
        cancellation_profile="none",
        tolerance=NumericalTolerance(rtol=1e-9, atol=1e-9, policy="conformance"),
        id="network.temporal_accessibility", name="时段可达性与供需", category="network_analysis",
        capabilities=["temporal_accessibility"],
        output_artifact_type="stats_table", tool_candidates=["network_temporal_accessibility"],
        # heavy（cpu/memory=high）的规模窗口：取工具面活守卫
        # TOOL_MAX_DEMANDS/TOOL_MAX_FACILITIES/TOOL_MAX_WINDOWS；窗格
        # （demands×facilities×windows）超 INLINE_MAX_CELL 转 durable 任务，
        # 同一算法、同一 conformance 套件。
        backend_variants=[
            BackendVariant(
                id="nx_e2sfca_windowed", backend="networkx",
                tool="network_temporal_accessibility",
                min_features=1, max_features=200,
                notes="max_features 按需求点数；另有设施≤100、窗口≤6 工具面闸；窗格>2000 转 durable 任务（同一算法）",
            ),
        ],
        cpu_cost="high", memory_cost="high", io_cost="medium",
        preferred_execution_policy="ASYNC", priority=10,
        algorithm_family="time_windowed_accessibility",
        method_references=["luo2009e2sfca"],
        assumptions=[
            "每窗口独立求解（departure/cutoff/mode 显式）；步行 OD 当日恒定跨窗口复用",
            "服务覆盖只计开放且容量>0 的设施；可达机会只看地理可达；两者分离输出",
        ],
        limitations=[
            "供给压力是被达需求权重/容量（informational），不是容量分配（allocation 域 MILP）",
            "transit 模式每需求点每窗口一次 CSA 全站扫描；规模闸先拒绝后物化",
        ],
        crs_class="GEODESIC",
        uncertainty_outputs=[],
        random_seed_policy="deterministic",
        scientific_status="VALIDATED",
        conformance_tests=[
            "tests/unit/test_temporal_accessibility.py",
        ],
    ),
    AlgorithmDescriptor(
        id="network.temporal_inspect", name="时变网络体检", category="network_analysis",
        capabilities=["temporal_network_inspection"],
        output_artifact_type="stats_table", tool_candidates=["network_temporal_inspect"],
        cpu_cost="low", memory_cost="medium", io_cost="medium",
        preferred_execution_policy="ASYNC", priority=20,
        algorithm_family="qualification_preview",
        method_references=[],
        assumptions=[
            "只读资格预览：时刻表结构/服务日/跨午夜/无障碍 unknown 计数",
        ],
        limitations=[
            "不产生分析结果；GTFS 超出最小支持子集（插值时刻等）typed 拒绝",
        ],
        crs_class="GEODESIC",
        uncertainty_outputs=[],
        random_seed_policy="deterministic",
        scientific_status="VALIDATED",
        conformance_tests=[
            "tests/unit/test_temporal_gtfs_import.py",
        ],
    ),
]


# ── 参数契约（§12；参数名与工具签名逐字对齐 —— parity 门校验）────────
# 只为工具签名里真实存在的参数立契约（不虚构）：
# - network_shortest_path 没有 snap_tolerance / algorithm 参数（捕捉容差固定
#   500 m 并经 snap_evidence 披露；算法由实现内部按惩罚/阻抗选择）→ 不立；
# - network_od_matrix 没有 snap_tolerance 参数（固定 1e-5 度节点合并 +
#   500 m 端点捕捉，均经 snap_evidence 披露）→ 只立 cutoff_s；
# - network_service_area 的模式参数名是 profile（无 travel_mode）；
#   breaks 是 JSON 数组（契约类型词表无 array，按 terrain.extract_contours
#   的 levels 先例以 string+JSON 语义声明）。
# origin/destination 是多态输入（坐标数组/GeoJSON/地址串，schema 层 Any），
# 契约类型词表无对应类型：以 string + 描述声明其 required 语义（parity 门
# 只校验 required 名），运行时 apply_contract 不对它们做类型收敛（多态由
# 引擎 _parse_point 负责）—— 与 moran_i 契约外直传 distance_band 同款先例。

PARAMETER_CONTRACTS: List[ParameterContract] = [
    ParameterContract(
        # 评审 B1 修复：origin/destination 是多态输入（数组/GeoJSON/串），
        # apply_contract 的标量类型收敛无法处理 —— 必填语义由工具 schema
        # （NetworkShortestPathArgs）承载；契约只覆盖算法参数。
        id="network_shortest_path", version=2,
        description="网络最短路径：阻抗/模式枚举；起终点必填语义在工具 schema；捕捉容差与警告在结果证据中披露。",
        parameters=[
            ParameterSpec(
                name="impedance", type="enum", default="travel_time_s",
                enum_values=["length_m", "travel_time_s"],
                description="阻抗字段：行程时间（秒）或长度（米）",
            ),
            ParameterSpec(
                name="profile", type="enum", default="driving",
                enum_values=["walking", "driving", "cycling", "custom"],
                description="出行模式（决定默认速度与单行严格性）",
            ),
        ],
    ),
    ParameterContract(
        id="network_od_matrix", version=1,
        description="OD 成本矩阵：cutoff 上限（活动阻抗单位）；超预算的对以 reachable=False 显式返回。",
        parameters=[
            ParameterSpec(
                name="cutoff_s", type="number", minimum=0, unit="seconds",
                description="行程时间上限（秒）；None=不设限。超出预算的 OD 对返回 reachable=False + inf，绝不静默缺行",
            ),
        ],
    ),
    ParameterContract(
        id="network_service_area", version=1,
        description="多断点服务区：breaks 断点列表 + 出行模式；本工具契约断点单位为分钟（工具签名缺省 [5,10,15]；meters/seconds 仅底层 engine 可表达）。",
        parameters=[
            ParameterSpec(
                name="breaks", type="string",
                description="服务区断点（JSON 数组语义，如 [5,10,15]；工具 schema 为 array<number>，缺省 [5,10,15]）",
            ),
            ParameterSpec(
                name="profile", type="enum", default="driving",
                enum_values=["walking", "driving", "cycling", "custom"],
                description="出行模式（决定默认速度）",
            ),
        ],
    ),
    # ── Foundation V2 (A4)：可达性 V2 / 引力 / Huff / 中心性 ────────────
    ParameterContract(
        # 参数名与 NetworkAccessibilityArgs 工具 schema 逐字对齐（parity 门）：
        # method/decay_zones 为 A4 additive 参数，cutoff_minutes 原有。
        id="network_accessibility_analysis", version=1,
        description="网络可达性：方法（0/1 覆盖、2SFCA 等权、E2SFCA 高斯衰减）、cutoff 与衰减带数。",
        parameters=[
            ParameterSpec(
                name="method", type="enum", default="15min_circle",
                enum_values=["15min_circle", "2sfca", "e2sfca"],
                description="可达性方法：15min_circle=0/1 覆盖；2sfca=cutoff 内等权；e2sfca=带中点高斯衰减",
            ),
            ParameterSpec(
                name="cutoff_minutes", type="number", default=15.0, minimum=0.01,
                description="浮动捕获半径（分钟，路网行程时间）",
            ),
            ParameterSpec(
                name="decay_zones", type="integer", default=3, minimum=1, maximum=10,
                unit="count",
                description="E2SFCA 衰减带数（cutoff 等分，带中点取权）；仅 e2sfca 使用",
            ),
        ],
    ),
    ParameterContract(
        id="gravity_accessibility_analysis", version=1,
        description="引力可达性：容量指数 α、成本衰减 β 与可选成本上限（吸引子=设施容量）。",
        parameters=[
            ParameterSpec(
                name="mass_exponent", type="number", default=1.0, minimum=0.0, maximum=3.0,
                unit="ratio",
                description="设施容量指数 α（S_j^α）",
            ),
            ParameterSpec(
                name="distance_decay", type="number", default=2.0, minimum=0.5, maximum=4.0,
                unit="ratio",
                description="路网成本衰减 β（d_ij^−β；成本单位敏感，默认秒）",
            ),
            ParameterSpec(
                name="cutoff_cost", type="number", minimum=0, unit="seconds",
                description="成本上限（活动阻抗单位，默认秒）；None=不设限",
            ),
        ],
    ),
    ParameterContract(
        id="huff_interaction_analysis", version=1,
        description="Huff 概率模型：成本衰减 β 与候选设施成本截断（吸引子=设施容量）。",
        parameters=[
            ParameterSpec(
                name="distance_decay", type="number", default=2.0, minimum=0.5, maximum=4.0,
                unit="ratio",
                description="路网成本衰减 β（d^−β；成本单位敏感，默认秒）",
            ),
            ParameterSpec(
                name="cutoff_cost", type="number", minimum=0, unit="seconds",
                description="候选设施成本上限（活动阻抗单位，默认秒）；None=不设限",
            ),
        ],
    ),
    ParameterContract(
        # v2（Foundation V3 additive）：metrics 枚举扩展 "eigenvector"
        #（Bonacich 1972 幂迭代，opt-in —— 不并入 all，历史语义不变）；
        # version 提升使指纹反映契约面变化。
        id="network_centrality_analysis", version=2,
        description="网络中心性：指标集合与边权字段（度/接近/介数/边介数/特征向量）。",
        parameters=[
            ParameterSpec(
                name="metrics", type="enum", default="all",
                enum_values=["degree", "closeness", "betweenness", "edge_betweenness",
                             "eigenvector", "all"],
                description="中心性指标；all=度/接近/介数/边介数（edge_betweenness 受 1500 边精确上限约束，"
                            "超出诚实拒绝）；eigenvector=V3 opt-in 幂迭代（Bonacich 1972），不在 all 内",
            ),
            ParameterSpec(
                name="weight", type="enum", default="travel_time",
                enum_values=["travel_time", "length"],
                description="边权字段：行程时间（秒）或长度（米）；度数不用权重",
            ),
        ],
    ),
    ParameterContract(
        # science-v3：solver=exact_milp 的覆盖面扩到三目标（R2 新增
        # network.mclp_exact）—— 枚举值不变、语义面变化 → version 1→2。
        # 超规模闸（需求×候选≤25000 且候选≤500）诚实拒绝不变。
        id="location_allocation_analysis", version=2,
        description="区位配置：选址目标与求解路径（枚举/启发式/HiGHS 精确 MILP）。",
        parameters=[
            ParameterSpec(
                name="objective", type="enum", default="minimize_cost",
                enum_values=["minimize_cost", "maximize_coverage", "minimize_max_cost"],
                description="选址目标：minimize_cost=p-中位；maximize_coverage=MCLP；minimize_max_cost=p-中心",
            ),
            ParameterSpec(
                name="solver", type="enum", default="auto",
                enum_values=["auto", "heuristic", "exact_milp"],
                description="求解路径：auto=小实例枚举/大实例启发式（历史行为）；heuristic=强制 "
                            "Teitz-Bart/贪婪；exact_milp=强制 HiGHS 精确式（p_median/max_coverage/"
                            "p_center 三目标，需求×候选≤25000 且候选≤500，超限诚实拒绝）",
            ),
        ],
    ),
]
