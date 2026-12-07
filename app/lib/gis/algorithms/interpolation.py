"""插值 域算法包（ADR-0099 §34 domain packs）。

描述符逐字迁自 algorithm_registry._SEED_ALGORITHMS（2026-09 split）；
中央 registry 只聚合与校验 —— 本模块是 interpolation 域的唯一事实源，
新算法在各自的域模块注册，勿回填中央文件。

VNext（ADR-0099）：IDW / 克里金补齐科学元数据（出处 / CRS 类 / 不确定性 /
conformance 节点 / backend 变体）；新增 interpolation.rbf（scipy
RBFInterpolator）与 interpolation.universal_kriging（线性漂移 UK）。
实现位于 app/lib/geo_analysis/{interpolation,kriging,rbf_interpolation}.py，
工具层（app/tools/advanced_spatial.py）只做 validate → 调实现 → 挂证据块。

CRS 类核实记录：
- interpolation.idw / interpolation.rbf：实现内部经 estimate_utm_crs 自动
  投影到米制 CRS 后才算距离 —— 度数输入结果正确，crs_class=GEOGRAPHIC_OK；
  跨带自动 UTM 的投影失真记入 limitations。
- interpolation.kriging / interpolation.universal_kriging：方法的度量假设
  是投影坐标（driver 的声明 CRS 契约只接受 4326/4490/3857/UTM，度数输入
  在 driver 内强制重投影，不支持的 CRS 结构化拒绝），crs_class=
  PROJECTED_REQUIRED；EPSG:3857 被接受为工作 CRS 但含 Web Mercator 尺度
  畸变（非真实地面距离），记入 limitations。

（V3 备注：中央 kriging_interpolation 契约现已含 method 枚举
（ordinary/universal，见 parameter_contracts），本文件此前所称"中央契约
缺 method 参数"的缺口已消除。）

dasymetric 原生化（Wave 6）：新增 interpolation.dasymetric —— 面插值
（源统计面总量按控制要素面权重切分重分配，输出 source∩control 碎片面
要素集）。实现位于 app/lib/geo_analysis/dasymetric.py，工具层
（app/tools/dasymetric_tools.py）只做 validate → 调实现 → 挂证据/图例。
CRS 类核实：输入为面要素（度数即可），米制面积/相交在内部自动 UTM 工作
帧完成 —— crs_class=GEOGRAPHIC_OK（跨带投影失真记入 limitations）。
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
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(bytes_per_feature=24, hard_max_cells=1500000, notes="H3 单元硬顶（预估计+polyfill 双闸）+ 样本三元组字节"),
            cancellation_profile="coarse",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-9, policy="conformance"),
            id="interpolation.idw", name="IDW 插值", category="interpolation",
            backend_variants=[
                BackendVariant(
                    id="numpy_full_samples", backend="numpy", deterministic=True,
                    min_features=1, max_features=200000,
                    notes="20 万样本 / 400 万目标格点类型化拒绝（无抽样降级路径，超限诚实拒绝）；H3 目标格网 ≤150 万格"),
            ],
            capabilities=["spatial_interpolation"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", unit_requirements="meters",
            parameter_contract_ref="idw_interpolation", tool_candidates=["idw_interpolation"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            fallback_algorithms=["interpolation.kriging"], priority=10,
            complexity="O(n log n + m·k)（cKDTree 邻域 k=5）",
        # F3（science-v3 审计）：kriging 带 nugget 时非精确插值器、CRS 语义
        # 不同（PROJECTED_REQUIRED vs GEOGRAPHIC_OK）、min_features 8 vs 1——
        # "equivalent" 过强，诚实降级为 approximation。
        fallback_semantics={"interpolation.kriging": "approximation"},
        # ── VNext（ADR-0099）─────────────────────────────────────────────
        algorithm_family="deterministic_interpolation",
        method_references=["shepard1968"],
        assumptions=[
            "精确插值器（过样本点）；无理论方差——不确定性以 LOOCV 残差证据呈现",
            "米制距离：地理输入经 estimate_utm_crs 自动投影（极区用极方位立体投影）",
            "k=5 最近邻截断（与主路径一致）；重复坐标先按均值聚合（确定性）",
            "幂次守卫 0 < power ≤ 5（>5 时权重退化为最近邻）",
        ],
        limitations=[
            "跨带数据自动 UTM 有投影失真（单带处理，无跨带拆分）",
            "LOOCV 残差分位数是样本内证据，不外推为置信区间",
            "样本凸包外的外推由幂次主导，远端值趋向邻域均值",
        ],
        crs_class="GEOGRAPHIC_OK",
        uncertainty_outputs=["validation_metrics"],
        random_seed_policy="deterministic",
        numerical_tolerance="向量化解与标量参考一致（<1e-6）；精确命中阈值 1e-9 m",
        scientific_status="VALIDATED",
        conformance_tests=[
            "tests/unit/lib/test_idw_interpolation.py::test_idw_cell_centered_on_input_point_is_exact",
            "tests/unit/lib/test_idw_interpolation.py::test_idw_matches_independent_metric_reference",
            "tests/unit/lib/test_idw_interpolation.py::test_idw_uses_metric_not_degree_distance",
            "tests/unit/lib/test_interpolation_science_vnext.py::test_idw_exact_hit_at_samples",
            "tests/unit/lib/test_interpolation_science_vnext.py::test_idw_loocv_matches_independent_reference",
            "tests/unit/lib/test_interpolation_science_vnext.py::test_idw_tool_evidence_blocks",
        ],
        ),

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(max_pairs=200000, hard_max_features=500000, bytes_per_feature=24, notes="拟合抽稀 ≤2000 点、对预算 20 万；solve chunk 1024"),
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-9, policy="conformance_dual_run"),
            id="interpolation.kriging", name="普通克里金插值", category="interpolation",
            capabilities=["spatial_interpolation"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            # 与核心 MIN_SAMPLES 对齐（resolver 侧同值镜像；去重后 <8 点克里金无意义）
            min_features=8,
            parameter_contract_ref="kriging_interpolation",
            tool_candidates=["kriging_interpolation"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            fallback_algorithms=["interpolation.idw"], priority=20,
            fallback_semantics={"interpolation.idw": "approximation"},
            complexity="拟合 O(N_fit²)（N_fit≤2000）+ 预测 O(m·(k+1)³)（k≤24, chunk 1024）",
            approximation_class="exact",
        # ── VNext（ADR-0099）─────────────────────────────────────────────
        algorithm_family="geostatistical_interpolation",
        method_references=["matheron1963"],
        assumptions=[
            "二阶平稳性假设：变异函数从数据估计（加权 RSS 最低的模型胜出）",
            "规范半方差构造（Isaaks & Srivastava）：nugget 进所有 h>0 项与 γ₀，对角为零",
            "k 邻域（≤24）系统分批求解；高斯模型加 ridge 稳定化，退化逐格计数",
            "5 折 CV 确定性分折（索引取模，无 RNG），折内重拟合变异函数",
            "V2 opt-in：matern/wave/cubic 家族、几何各向异性、spatial_block CV、显式求解后端（默认=历史行为）",
        ],
        limitations=[
            "EPSG:3857 被接受为工作 CRS 但含 Web Mercator 尺度畸变（高纬非真实地面距离）",
            "趋势明显的场 OK 有系统偏差——改用 interpolation.universal_kriging",
            "变异函数拟合失败 / 滞后 bin 不足时结构化拒绝（不静默降级）",
            "驱动层 variogram_model 词表固定为 auto/3 族（生产一致性套件钉死）；matern/wave/cubic 经 fit_variogram 库级启用",
        ],
        crs_class="PROJECTED_REQUIRED",
        uncertainty_outputs=["raster_uncertainty", "validation_metrics"],
        random_seed_policy="deterministic",
        numerical_tolerance="批式求解 chunk 1024；ridge 1e-6·sill（gaussian 1e-2·sill）；预测钳制 ±3√sill",
        scientific_status="PRODUCTION",
        conformance_tests=[
            "tests/unit/lib/test_kriging_interpolation.py::test_ok_exact_interpolation_at_samples",
            "tests/unit/lib/test_kriging_interpolation.py::test_ok_accuracy_beats_naive_mean_on_stationary_field",
            "tests/unit/lib/test_kriging_interpolation.py::test_ok_survives_nugget_dominated_data",
            "tests/unit/gis_harness/test_kriging_vertical_slice.py::test_kriging_beats_or_matches_idw_on_stationary_field",
            "tests/unit/lib/test_interpolation_science_vnext.py::test_kriging_driver_deterministic_repeat",
            "tests/unit/lib/test_interpolation_science_vnext.py::test_kriging_tool_structured_validation_block",
        ],
        # Wave 8：declared uncertainty → producer test 机器可查闭环。
        uncertainty_producer_tests={
            "raster_uncertainty": "tests/unit/lib/test_kriging_interpolation.py::test_ok_uncertainty_grows_away_from_samples",
            "validation_metrics": "tests/unit/lib/test_interpolation_science_vnext.py::test_kriging_tool_structured_validation_block",
        },
        backend_variants=[
            BackendVariant(id="numpy_batched", backend="numpy", deterministic=True,
                           min_features=8, max_features=100_000,
                           approximation_class="exact",
                           notes="批式 np.linalg.solve（chunk 1024），中小规模主路径"),
            BackendVariant(id="scipy_linalg", backend="scipy", deterministic=True,
                           min_features=100_001, max_features=500_000,
                           approximation_class="exact",
                           notes="scipy cKDTree 邻域 + 逐行 LAPACK 退化路径（同一 conformance 套件；大规模窗口）"),
        ],
        ),

        # ── VNext 插值科学新算法 ─────────────────────────────────────────

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(hard_max_features=100000, bytes_per_feature=8, notes="核矩阵 O(n²)：8·n² 字节主导（RBF_HARD_CAP 类型化拒绝）"),
            cancellation_profile="none",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-9, policy="conformance"),
            id="interpolation.rbf", name="RBF 径向基插值", category="interpolation",
            backend_variants=[
                BackendVariant(
                    id="numpy_dense_exact_solve", backend="numpy", deterministic=True,
                    min_features=3, max_features=100000,
                    notes="RBF_HARD_CAP=10 万（稠密 O(N²) 系统类型化拒绝）；LOOCV 预算 500 点"),
            ],
            capabilities=["spatial_interpolation"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            # LOOCV 留一后仍需 ≥2 点求解，<3 点 RBF 系统无意义
            min_features=3,
            parameter_contract_ref="rbf_interpolation",
            tool_candidates=["rbf_interpolation"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            fallback_algorithms=["interpolation.idw"], priority=15,
        fallback_semantics={"interpolation.idw": "approximation"},
        complexity="O(n³) 系统分解 + O(m·n) 求值（RBF_HARD_CAP 类型化拒绝）",
        approximation_class="exact",
        algorithm_family="deterministic_interpolation",
        method_references=["duchon1977"],
        assumptions=[
            "scipy RBFInterpolator：核薄板样条默认，smoothing=0 时精确过样本点",
            "米制距离：地理输入经 estimate_utm_crs 自动投影（与 IDW 同一 CRS 政策）",
            "局部 RBF（neighbors ≤64）：超样本数时按 KdTree 最近邻截断",
            "无理论方差——不确定性以 LOOCV 残差证据呈现（与 IDW 同口径）",
        ],
        limitations=[
            "多二次/高斯类核在大数据集上病态（本实现未含 gaussian 核）",
            ">2 万点确定性行距抽稀（metadata.disclosures 披露），>10 万点拒绝",
            "外推区域行为由核多项式项主导，远端可能发散（无钳制）",
        ],
        crs_class="GEOGRAPHIC_OK",
        uncertainty_outputs=["validation_metrics"],
        random_seed_policy="deterministic",
        numerical_tolerance="smoothing=0 时节点精确复现（<1e-9 相对误差，conformance 固定）",
        scientific_status="VALIDATED",
        conformance_tests=[
            "tests/unit/lib/test_interpolation_science_vnext.py::test_rbf_exactness_at_nodes_smoothing_zero",
            "tests/unit/lib/test_interpolation_science_vnext.py::test_rbf_loocv_present_and_finite",
            "tests/unit/lib/test_interpolation_science_vnext.py::test_rbf_invalid_kernel_rejected",
            "tests/unit/lib/test_interpolation_science_vnext.py::test_rbf_driver_deterministic_repeat",
            "tests/unit/lib/test_interpolation_science_vnext.py::test_rbf_default_kernel_thin_plate_spline",
        ],
        ),

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(max_pairs=200000, hard_max_features=500000, bytes_per_feature=24, notes="与 OK 同底预算；趋势 OLS + 残差 solve chunk 1024"),
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-9, policy="conformance_dual_run"),
            id="interpolation.universal_kriging", name="泛克里金插值", category="interpolation",
            backend_variants=[
                BackendVariant(
                    id="numpy_kriging_with_trend", backend="numpy", deterministic=True,
                    min_features=12, max_features=500000,
                    notes="趋势项 + OK；MAX_FIT_POINTS=2000 分层抽稀拟合、MAX_PAIRS=20 万半变异对、邻域 k≤24"),
            ],
            capabilities=["spatial_interpolation"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            # 线性漂移 [1,x,y] 至少需要 12 点约束（与实现 UK_MIN_SAMPLES 对齐）
            min_features=12,
            parameter_contract_ref="kriging_interpolation",
            tool_candidates=["kriging_interpolation"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            complexity="OLS 趋势 O(n·d²) + 残差 OK（同 kriging 窗口）",
            approximation_class="exact",
            fallback_algorithms=["interpolation.kriging"], priority=21,
        fallback_semantics={"interpolation.kriging": "approximation"},
        algorithm_family="geostatistical_interpolation",
        method_references=["matheron1963"],
        assumptions=[
            "线性漂移 E[Z(x)]=b0+b1·x+b2·y；变异函数在 OLS 去趋势残差上拟合",
            "UK 系统带趋势约束 Lagrange 乘子；方差 = wᵗγ₀ + mᵗf0",
            "零残差退化（数据严格线性）→ 精确趋势预测、方差 0、披露 zero_residual_variance",
            "CV 每折重拟合趋势 + 残差变异函数（折间无泄漏）",
        ],
        limitations=[
            "漂移阶数固定为线性（二次及以上趋势未实现）",
            "EPSG:3857 被接受为工作 CRS 但含 Web Mercator 尺度畸变（与 OK 同）",
            "样本 <12 拒绝（InsufficientSamples）；普通克里金 ≥8 即可",
        ],
        crs_class="PROJECTED_REQUIRED",
        scientific_preconditions=["min_numeric_samples:12"],
        uncertainty_outputs=["raster_uncertainty", "validation_metrics"],
        random_seed_policy="deterministic",
        numerical_tolerance="与 OK 同（批式 chunk 1024；ridge 1e-6·sill；钳制 ±3√sill）；零残差退化方差精确为 0",
        scientific_status="VALIDATED",
        conformance_tests=[
            "tests/unit/lib/test_interpolation_science_vnext.py::test_universal_kriging_exact_plane_zero_residual_variance",
            "tests/unit/lib/test_interpolation_science_vnext.py::test_universal_kriging_insufficient_samples_typed",
            "tests/unit/lib/test_interpolation_science_vnext.py::test_ok_uk_loocv_on_trended_field",
        ],
        ),

        # ── Foundation V2 · A2（插值 V2 新算法）──────────────────────────

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(hard_max_features=200000, bytes_per_feature=32, notes="Qhull 单形内存有界（TIN_HARD_CAP 类型化拒绝）"),
            cancellation_profile="none",
            tolerance=NumericalTolerance(rtol=1e-9, atol=0.0, policy="conformance"),
            id="interpolation.tin", name="TIN 三角网插值", category="interpolation",
            capabilities=["triangulation_interpolation"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            # 三角剖分至少需要 3 个非共线点（LOOCV 留一后仍需 ≥3）
            min_features=3,
            parameter_contract_ref="tin_interpolation",
            tool_candidates=["tin_interpolation"],
            cpu_cost="medium", memory_cost="medium", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            complexity="Delaunay O(n log n) + 逐格重心定位（>20 万样本类型化拒绝）",
            approximation_class="exact",
            fallback_algorithms=["interpolation.idw"], priority=16,
            fallback_semantics={"interpolation.idw": "approximation"},
            algorithm_family="deterministic_interpolation",
            method_references=["watson1981", "clough_tocher1966"],
            assumptions=[
                "Delaunay 三角剖分上的分段插值：linear=C⁰ 重心插值，clough_tocher=C¹ 三次",
                "凸包外诚实空缺（fill_value=NaN）：TIN 不外推，格网外的缺失进 metadata",
                "米制坐标下剖分：地理输入经 estimate_utm_crs 自动投影（与 IDW 同 CRS 政策）",
                "精确插值器（过样本点）；无理论方差——不确定性以 LOOCV 残差证据呈现",
            ],
            limitations=[
                "样本共线/退化构型结构化拒绝（DegenerateData，附修正提示）",
                ">20 万样本拒绝（Qhull 内存有界但超限先抽稀）",
                "凸包外格网无值——需要全域覆盖时改用 IDW/趋势面（会外推）",
            ],
            # 与 IDW / RBF / natural_neighbor 同一 CRS 政策：实现内部把
            # 度数输入投影到米制 CRS 再剖分（见 L297 assumptions），故地理
            # 数据必须被放行——PROJECTED_REQUIRED 会把最常见的 WGS84 输入
            # 交给 resolver CRS 硬门拒掉，TIN 对之静默不可达。
            crs_class="GEOGRAPHIC_OK",
            uncertainty_outputs=["validation_metrics"],
            random_seed_policy="deterministic",
            numerical_tolerance="linear 在样本格心精确复现采样值（<1e-9，conformance 固定）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_tin_interpolation.py::test_tin_linear_exact_at_samples",
                "tests/unit/lib/test_tin_interpolation.py::test_tin_nan_outside_hull_no_extrapolation",
                "tests/unit/lib/test_tin_interpolation.py::test_tin_collinear_rejected_degenerate_data",
                "tests/unit/lib/test_tin_interpolation.py::test_tin_scale_guard_resource_mismatch",
                "tests/unit/lib/test_tin_interpolation.py::test_tin_loocv_bounded_and_finite",
                "tests/unit/lib/test_tin_interpolation.py::test_tin_driver_deterministic_repeat",
            ],
            ),

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(bytes_per_feature=64, notes="单位盒 OLS 设计矩阵（n×d float64）"),
            cancellation_profile="none",
            tolerance=NumericalTolerance(rtol=1e-9, atol=1e-12, policy="conformance"),
            id="interpolation.trend_surface", name="趋势面分析", category="interpolation",
            capabilities=["trend_surface"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            # order=1 的项增长守卫（order·(order+3)/2 ≤ n/3）需要 ≥6 点
            min_features=6,
            parameter_contract_ref="trend_surface_analysis",
            tool_candidates=["trend_surface"],
            cpu_cost="low", memory_cost="low", io_cost="low",
            preferred_execution_policy="INLINE", compatible_map_models=["raster_surface"],
            complexity="O(n·d²)（单位盒缩放 OLS，d=多项式项数）",
            approximation_class="approximate", approximate=True,
            fallback_algorithms=["interpolation.kriging"], priority=17,
            fallback_semantics={"interpolation.kriging": "approximation"},
            algorithm_family="global_polynomial_regression",
            method_references=["webster_oliver2007"],
            assumptions=[
                "全局多项式 OLS：z ~ u^i·v^j（i+j≤order），坐标缩放至单位盒（条件数稳定，已披露）",
                "OLS 残差方差 σ̂²=SS_res/(n−p) 是有效的模型方差证据（区别于克里金逐点方差）",
                "bbox 外评估照常输出但逐格标记 extrapolated（趋势模型本就全局外推）",
                "项增长守卫：order·(order+3)/2 > n/3 结构化拒绝（每项 ≥3 样本支撑）",
            ],
            limitations=[
                "全局多项式只能表达大尺度趋势——局地结构交给克里金/TIN/RBF",
                "高阶多项式边缘振荡（Runge 现象）：order≤3 硬限制",
                "坐标零跨度/设计矩阵不满秩结构化拒绝（DegenerateData）",
            ],
            crs_class="GEOGRAPHIC_OK",
            uncertainty_outputs=["validation_metrics"],
            random_seed_policy="deterministic",
            numerical_tolerance="单位盒缩放下平面场精确恢复（残差 ≤1e-9·量级，conformance 固定）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_trend_surface.py::test_trend_plane_recovered_exactly_order1",
                "tests/unit/lib/test_trend_surface.py::test_trend_extrapolation_flagged_outside_bbox",
                "tests/unit/lib/test_trend_surface.py::test_trend_order_guard_insufficient_samples",
                "tests/unit/lib/test_trend_surface.py::test_trend_order2_beats_order1_on_quadratic_field",
                "tests/unit/lib/test_trend_surface.py::test_trend_zero_span_degenerate",
            ],
            ),

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(max_pairs=200000, hard_max_features=500000, bytes_per_feature=24, notes="残差 OK 与 kriging 同底预算；LOOCV ≤200 点"),
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-9, policy="conformance"),
            id="interpolation.regression_kriging", name="回归克里金", category="interpolation",
            backend_variants=[
                BackendVariant(
                    id="numpy_reg_kriging", backend="numpy", deterministic=True,
                    min_features=8, max_features=500000,
                    notes="全管线 LOOCV 预算 RK_LOOCV_MAX_POINTS=200（逐点重拟合变异函数）；预测邻域 k≤24"),
            ],
            capabilities=["regression_kriging"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            # 与普通克里金同底（去重后 ≥8 点）+ ≥2 个协变量字段
            min_features=8,
            parameter_contract_ref="regression_kriging_analysis",
            tool_candidates=["regression_kriging"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            complexity="OLS 趋势 + 残差 OK + 协变量 IDW 近似（目标栅格通道）",
            approximation_class="approximate",
            fallback_algorithms=["interpolation.kriging"], priority=22,
            fallback_semantics={"interpolation.kriging": "approximation"},
            algorithm_family="hybrid_regression_kriging",
            method_references=["odeh1995", "matheron1963"],
            assumptions=[
                "RK = OLS 趋势（z ~ 协变量）+ 残差普通克里金（auto 变异函数）",
                "目标处协变量值由样本协变量经 IDW（k=5, power=2）近似——approximate 语义",
                "rk_variance 仅含残差克里金方差；趋势系数不确定性未传播（如实披露）",
                "零残差退化（z 严格线性于协变量）→ 精确趋势预测、方差 0、披露披露位",
            ],
            limitations=[
                "协变量场在目标处不可知——IDW 近似误差进入趋势项（approximate=True）",
                "常量协变量（零方差）结构化拒绝（DegenerateData）；至少 2 个协变量",
                "EPSG:3857 工作 CRS 的 Web Mercator 尺度畸变（与克里金同）",
            ],
            crs_class="PROJECTED_REQUIRED",
            approximate=True,
            scientific_preconditions=["min_numeric_samples:8", "nonzero_variance_required"],
            uncertainty_outputs=["raster_uncertainty", "validation_metrics"],
            random_seed_policy="deterministic",
            numerical_tolerance="平面协变量精确恢复（残差克里金方差精确为 0）；LOOCV 有界 200 点",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_regression_kriging.py::test_rk_plane_covariates_exact_zero_residual",
                "tests/unit/lib/test_regression_kriging.py::test_rk_variance_is_residual_kriging_variance_only",
                "tests/unit/lib/test_regression_kriging.py::test_rk_constant_covariate_rejected",
                "tests/unit/lib/test_regression_kriging.py::test_rk_requires_two_covariates",
                "tests/unit/lib/test_regression_kriging.py::test_rk_loocv_finite_and_deterministic",
                "tests/unit/lib/test_regression_kriging.py::test_rk_driver_deterministic_repeat",
            ],
            ),

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(bytes_per_feature=32, notes="CV 预算走查：有界方法数 × 样本数"),
            cancellation_profile="none",
            tolerance=NumericalTolerance(rtol=1e-9, atol=0.0, policy="conformance"),
            id="interpolation.model_compare", name="插值模型比较", category="interpolation",
            capabilities=["interpolation_model_selection"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="stats_table", runtime_status="native",
            # 所有方法的 CV 证据都不可得时推荐为空——仍输出诚实跳过表
            min_features=2,
            parameter_contract_ref="interpolation_model_compare",
            tool_candidates=["interpolation_model_compare"],
            cpu_cost="high", memory_cost="medium", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=[],
            complexity="Σ 方法 CV 预算走查（cv_budget 上限；固定确定性顺序）",
            fallback_algorithms=["interpolation.idw"], priority=18,
            fallback_semantics={"interpolation.idw": "approximation"},
            algorithm_family="model_selection",
            method_references=["shepard1968", "matheron1963"],
            assumptions=[
                "以各方法库级 LOOCV/CV 证据（RMSE）排名——方法选择基于证据而非惯例",
                "固定方法序 + 预算序贯走查：完全确定性（同输入必同表）",
                "样本下限：idw≥2/tin≥4/trend≥6/rbf≥3/kriging≥20（各方法 CV 下限）",
                "平局按方法名打破（确定性推荐）",
            ],
            limitations=[
                "CV 证据是样本内泛化估计——极端外推场景不外推结论",
                "cv_budget 预算走查按固定方法序跳过后续方法（跳过原因逐行披露）",
                "比较运行于样本（无表面输出）；最终表面仍需调用对应插值工具",
            ],
            crs_class="GEOGRAPHIC_OK",
            uncertainty_outputs=["validation_metrics"],
            random_seed_policy="deterministic",
            numerical_tolerance="同输入逐字节一致的比较表；各方法指标与其库级实现逐位一致",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_interpolation_compare.py::test_compare_deterministic_repeat",
                "tests/unit/lib/test_interpolation_compare.py::test_compare_recommendation_beats_idw_on_stationary_field",
                "tests/unit/lib/test_interpolation_compare.py::test_compare_sample_floor_skips_honest",
                "tests/unit/lib/test_interpolation_compare.py::test_compare_budget_cap_skips_disclosed",
                "tests/unit/lib/test_interpolation_compare.py::test_compare_rows_carry_validation_evidence",
            ],
            ),

        # ── Foundation V3（Geostatistics/Interpolation 批次）────────────

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(max_pairs=200000, hard_max_features=2000, notes="入口分层抽稀 ≤2000 + 行步幅对预算 20 万"),
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-9, atol=0.0, policy="conformance"),
            id="interpolation.directional_variogram", name="方向变异函数", category="interpolation",
            capabilities=["variogram_analysis"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="stats_table", runtime_status="native",
            # 单个滞后 bin 至少要有样本对支撑（≥8 点经验上才可读）
            min_features=8,
            parameter_contract_ref="directional_variogram_analysis",
            tool_candidates=["directional_variogram_analysis"],
            cpu_cost="medium", memory_cost="low", io_cost="low",
            preferred_execution_policy="INLINE", compatible_map_models=[],
            complexity="O(pair_budget)（入口确定性分层抽稀 ≤2000 + 行步幅 20 万对上限）",
            algorithm_family="variography",
            method_references=["webster_oliver2007", "isaaks_srivastava1989"],
            assumptions=[
                "轴向（双向）配对过滤：方位角 +180° 属同一条轴，曲线逐位一致",
                "方位角为数学约定：0°=东(+x)、逆时针（与 anisotropy_angle 一致，非罗盘）",
                "滞后 bin 与全向 empirical_variogram 同一 span/edges 约定（tolerance=90°、同输入 ≤2000 时两者逐位一致）",
                "配对行走沿用行步幅 max_pairs 预算（确定性）",
                "大 n 输入在入口按 ≤2000 确定性分层抽稀（stratified_subsample，与 fit_variogram 同一机器），"
                "meta 以 n_samples（实际使用）/ n_samples_input（原始）/ subsample_applied 披露",
            ],
            limitations=[
                "单轴单次调用：完整各向异性椭圆需多方位角扫描（本工具不自动拟合椭圆；"
                "库级 kriging.fit_anisotropy 提供多方位扫描自动拟合）",
                "带宽过滤为 GSLIB band 语义近似（配对中点到轴线垂距）",
                "统计表输出（无表面）：结果供变异函数建模与各向异性诊断使用",
            ],
            crs_class="GEOGRAPHIC_OK",
            unit_requirements="meters",
            random_seed_policy="deterministic",
            numerical_tolerance="tolerance=90° 且同输入（≤2000）时与全向 empirical_variogram 逐位一致（conformance 固定）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_geostat_v3.py::test_directional_variogram_anisotropy_discriminant",
                "tests/unit/lib/test_geostat_v3.py::test_directional_variogram_axis_bidirectional_and_omnidirectional_parity",
                "tests/unit/lib/test_geostat_v3.py::test_directional_variogram_input_guards",
                "tests/unit/lib/test_geostat_v3.py::test_directional_variogram_large_n_presubsampled_meta",
                "tests/unit/lib/test_geostat_v3.py::test_fit_anisotropy_recovers_known_angle_and_ratio",
                "tests/unit/lib/test_geostat_v3.py::test_fit_anisotropy_isotropic_no_false_positive",
                "tests/unit/lib/test_geostat_v3.py::test_fit_anisotropy_deterministic_and_convention_consistent",
            ],
            ),

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(max_pairs=200000, hard_max_features=2000, notes="6 家族 × 有界网格拟合（样本 ≤2000）"),
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-9, atol=0.0, policy="conformance"),
            id="interpolation.variogram_selection", name="变异函数模型选择", category="interpolation",
            capabilities=["variogram_analysis"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="stats_table", runtime_status="native",
            # ≥4 个有效滞后 bin 才能支撑 3 参数拟合的模型比较
            min_features=8,
            parameter_contract_ref="variogram_selection_analysis",
            tool_candidates=["variogram_model_selection"],
            cpu_cost="high", memory_cost="medium", io_cost="low",
            preferred_execution_policy="INLINE", compatible_map_models=[],
            complexity="6 家族 × 有界拟合 + AICc 排名（样本 ≤2000）",
            algorithm_family="model_selection",
            method_references=["webster_oliver2007", "matern1986", "cressie_hawkins1980"],
            assumptions=[
                "6 家族（spherical/exponential/gaussian/matern/wave/cubic）在同一经验变异函数上同台",
                "加权 RSS 即 fit_variogram 的拟合目标（样本对计数 σ-权重）——与 auto 选型同源",
                "AICc 自由度 k=3（sill/range/nugget）；matern k=4（固定平滑度 ν 计入，已披露）",
                "完全确定性：无随机重启，复用有界网格回退；平局按模型名打破",
                "robust=true 走 Cressie–Hawkins(1980) 稳健估计（opt-in）；默认 false 经典 Matheron 主路径逐位不变",
            ],
            limitations=[
                "AICc 基于加权残差而非严格极大似然（信息准则是近似的，已披露）",
                "滞后 bin 数 n ≤ k+2 时 AICc 诚实取 inf（不伪造小样本准则）",
                "统计表输出（无表面）；选中模型需再传入 kriging 工具出表面",
            ],
            crs_class="GEOGRAPHIC_OK",
            unit_requirements="meters",
            random_seed_policy="deterministic",
            numerical_tolerance="同输入排名逐字节一致；各家族 RSS 与 fit_variogram 显式拟合逐位一致",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_geostat_v3.py::test_variogram_selection_ranks_deterministic_and_complete",
                "tests/unit/lib/test_geostat_v3.py::test_variogram_selection_aicc_disclosure_and_matern_k4",
                "tests/unit/lib/test_geostat_v3.py::test_robust_variogram_outliers_improve_fit",
                "tests/unit/lib/test_geostat_v3.py::test_robust_variogram_clean_matches_classical_and_false_path_bitwise",
            ],
            ),

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(max_pairs=200000, hard_max_features=500000, bytes_per_feature=24, notes="概率面 T×H×W 线性放大（T≤20 类型化拒绝）"),
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-9, policy="conformance"),
            id="interpolation.indicator_kriging", name="指示克里金", category="interpolation",
            backend_variants=[
                BackendVariant(
                    id="numpy_per_threshold_ok", backend="numpy", deterministic=True,
                    min_features=8, max_features=500000,
                    notes="逐阈值普通克里金；目标 ≤_MAX_H3_CELLS=150 万格；概率面钳制 [0,1]（钳制计数披露）"),
            ],
            capabilities=["indicator_kriging"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            # 与普通克里金同底（去重后 ≥8 点）
            min_features=8,
            parameter_contract_ref="indicator_kriging_analysis",
            tool_candidates=["indicator_kriging_surface"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            complexity="T × OK（T=阈值数 ≤20；概率面 T×H×W 内存线性放大）",
            approximation_class="exact",
            fallback_algorithms=["interpolation.kriging"], priority=23,
            fallback_semantics={"interpolation.kriging": "approximation"},
            algorithm_family="indicator_geostatistics",
            method_references=["journel1983", "matheron1963"],
            assumptions=[
                "逐阈值指示变换 I=1[z≤t] → 各自经验变异函数 + 拟合 → 指示场普通克里金",
                "variogram_model=auto 时逐阈值在全部 6 家族里按加权 RSS 选型（逐阈值披露）",
                "概率钳制 [0,1]：被钳制格数逐格计数（绝不静默）",
                "p50 阈值=每格首个 p≥0.5 的阈值；E-type 为离散中值近似（类代表值=阈值，保守）",
            ],
            limitations=[
                "逐阈值独立克里金不保证概率面在阈值间单调（P(Z≤t) 单调性未强制，已披露）",
                "常量指示场（阈值在样本值域之外）输出常量概率（无变异函数拟合）",
                "E-type 类内分布未建模——不是分位数中值的精确期望",
            ],
            crs_class="PROJECTED_REQUIRED",
            scientific_preconditions=["min_numeric_samples:8"],
            uncertainty_outputs=["raster_uncertainty"],
            random_seed_policy="deterministic",
            numerical_tolerance="概率面 ∈ [0,1]（钳制计数披露）；同输入概率面逐位一致",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_geostat_v3.py::test_indicator_kriging_probability_bounds_and_p50_semantics",
                "tests/unit/lib/test_geostat_v3.py::test_indicator_kriging_constant_threshold_disclosed",
                "tests/unit/lib/test_geostat_v3.py::test_indicator_kriging_etype_and_guards",
            ],
            ),

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(max_pairs=200000, hard_max_features=500000, bytes_per_feature=24, notes="MM1 协同定位系统；solve chunk 1024"),
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-9, policy="conformance"),
            id="interpolation.cokriging", name="协同克里金", category="interpolation",
            backend_variants=[
                BackendVariant(
                    id="numpy_mm1_collocated", backend="numpy", deterministic=True,
                    min_features=8, max_features=500000,
                    notes="MM1 核化近似（次变量仅协同定位进入）；|ρ|<0.2 类型化拒绝；输入 ≤MAX_INPUT_POINTS=50 万"),
            ],
            capabilities=["cokriging"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            # 与普通克里金同底 ≥8 主变量样本 + ≥2 次变量样本（ρ 估计）
            min_features=8,
            parameter_contract_ref="cokriging_analysis",
            tool_candidates=["cokriging_surface"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            complexity="协同定位系统 O(m·(k+2)³)（MM1 近似）",
            approximation_class="approximate",
            fallback_algorithms=["interpolation.kriging"], priority=24,
            fallback_semantics={"interpolation.kriging": "approximation"},
            approximate=True,
            algorithm_family="geostatistical_interpolation",
            method_references=["journel_huijbregts1978", "matheron1963"],
            assumptions=[
                "Markov Model 1 近似核化：交叉协方差 C_sy(h)=ρ·C_pp(h)（全交叉协方差未建模）",
                "协同定位近似：次变量仅在目标格点以单一数值进入克里金系统",
                "次变量缺失时取最近次变量值（精确协同定位格数披露）；C_ss(0)=主变量先验方差（标准化假设）",
                "ρ 缺省按最近配对 Pearson 估计；|ρ|<0.2 类型化拒绝（弱相关不会优于 OK，不输出）",
            ],
            limitations=[
                "次变量自身变异函数未拟合（MM1 缩放假设）",
                "次变量须与主变量共享同一工作 CRS；非协同定位部分由最近邻补格（近似）",
                "近似语义（approximate=True）：协同克里金理论收益依赖 MM1 假设成立",
            ],
            crs_class="PROJECTED_REQUIRED",
            scientific_preconditions=["min_numeric_samples:8"],
            uncertainty_outputs=["raster_uncertainty"],
            random_seed_policy="deterministic",
            numerical_tolerance="系统批式求解（同 OK 稳定化策略）；方差钳 ≥0（负值计数披露）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_geostat_v3.py::test_cokriging_beats_ok_loocv_with_correlated_secondary",
                "tests/unit/lib/test_geostat_v3.py::test_cokriging_weak_correlation_typed_error",
            ],
            ),

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(hard_max_features=200000, hard_max_cells=4000000, bytes_per_cell=8, notes="NN_MAX_SAMPLES / NN_MAX_GRID_CELLS 类型化拒绝"),
            cancellation_profile="coarse",
            tolerance=NumericalTolerance(rtol=1e-12, atol=0.0, policy="conformance"),
            id="interpolation.nearest_neighbor", name="最近邻插值", category="interpolation",
            capabilities=["spatial_interpolation"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            min_features=1,
            parameter_contract_ref="nearest_neighbor_analysis",
            tool_candidates=["nearest_neighbor_surface"],
            cpu_cost="low", memory_cost="medium", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            complexity="O(n log n + m)（cKDTree k=1 分段常值场）",
            approximation_class="exact",
            fallback_algorithms=["interpolation.idw"], priority=11,
            fallback_semantics={"interpolation.idw": "approximation"},
            algorithm_family="deterministic_interpolation",
            method_references=["thiessen1911"],
            assumptions=[
                "每个格点取最近样本值（cKDTree k=1）：输出为样本的 Voronoi（泰森）分段常值场",
                "无平滑：表面在单元边界处不连续（跳变是方法语义，非缺陷）",
                "全域有值：凸包外为最近样本外推（已披露，无不确定性声明）",
                "米制距离：地理输入经 estimate_utm_crs 自动投影（与 IDW 同 CRS 政策）",
            ],
            limitations=[
                "无理论方差，无残差验证证据（跳变场 LOOCV 无意义）",
                ">20 万样本 / >400 万目标格点类型化拒绝（先拒绝不 OOM）",
                "需要连续平滑表面时改用 IDW / kriging / 自然邻域",
            ],
            crs_class="GEOGRAPHIC_OK",
            random_seed_policy="deterministic",
            numerical_tolerance="每格值精确等于其最近样本值（无近似）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_geostat_v3.py::test_nearest_neighbor_voronoi_semantics_exact",
                "tests/unit/lib/test_geostat_v3.py::test_nearest_neighbor_scale_guards_typed",
            ],
            ),

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(hard_max_features=200000, hard_max_cells=4000000, bytes_per_cell=8, notes="SIBSON_MAX_SAMPLES / SIBSON_MAX_GRID_CELLS 类型化拒绝"),
            cancellation_profile="none",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-9, policy="conformance"),
            id="interpolation.natural_neighbor", name="自然邻域插值", category="interpolation",
            capabilities=["triangulation_interpolation"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            # 三角剖分至少需要 3 个非共线点
            min_features=3,
            parameter_contract_ref="natural_neighbor_analysis",
            tool_candidates=["natural_neighbor_surface"],
            cpu_cost="high", memory_cost="medium", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            complexity="Delaunay O(n log n) + Sibson 面积裁剪/ Watson walk 逐格",
            approximation_class="exact",
            fallback_algorithms=["interpolation.tin"], priority=19,
            fallback_semantics={"interpolation.tin": "approximation"},
            algorithm_family="deterministic_interpolation",
            method_references=["sibson1981", "watson1981"],
            assumptions=[
                "Sibson (1981) 坐标：权重=插入点窃取的 Voronoi 面积比例（精确多边形裁剪面积）",
                "Watson (1981) 阶梯 walk：外接圆包含格点的单形集合 = 自然邻域（邻接 walk 收集）",
                "精确插值器：过样本点（重合格点直接返回样本值，float64 精确）",
                "精确再现线性函数（平面场内部复现 ≤1e-6，conformance 固定）",
            ],
            limitations=[
                "凸包外 NaN——不外推（需要全域覆盖时改用 IDW/趋势面）",
                "近共线构型下 Sibson 权重几何呈长条：外墙自适应外扩保证面积精度（次数披露）",
                ">20 万样本 / >400 万目标格点类型化拒绝；逐格点 Python 裁剪成本高",
            ],
            crs_class="GEOGRAPHIC_OK",
            scientific_preconditions=["min_numeric_samples:3"],
            uncertainty_outputs=["validation_metrics"],
            random_seed_policy="deterministic",
            numerical_tolerance="样本点精确复现（float64）；平面场内部复现 ≤1e-6（conformance 固定）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_geostat_v3.py::test_natural_neighbor_exact_at_samples",
                "tests/unit/lib/test_geostat_v3.py::test_natural_neighbor_plane_reproduction_and_nan_outside_hull",
                "tests/unit/lib/test_geostat_v3.py::test_natural_neighbor_scale_and_degenerate_guards",
            ],
            ),

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(max_pairs=200000, hard_max_features=500000, bytes_per_feature=24, notes="2×2 块离散化 ×4 子点系统（BLOCK_DISCRETIZATION）"),
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-3, atol=1e-9, policy="conformance"),
            id="interpolation.block_kriging", name="块克里金", category="interpolation",
            backend_variants=[
                BackendVariant(
                    id="numpy_block_discretized", backend="numpy", deterministic=True,
                    min_features=8, max_features=500000,
                    notes="MAX_INPUT_POINTS=50 万硬闸；2×2 子点离散化 + MAX_PAIRS=20 万半变异对 + MAX_FIT_POINTS=2000 抽稀拟合"),
            ],
            capabilities=["block_kriging"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            # 与普通克里金同底（去重后 ≥8 点）
            min_features=8,
            parameter_contract_ref="block_kriging_analysis",
            tool_candidates=["block_kriging_surface"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            complexity="块离散化 2×2 + OK 系统（−γ̄(B,B) 修正）",
            approximation_class="approximate",
            fallback_algorithms=["interpolation.kriging"], priority=25,
            fallback_semantics={"interpolation.kriging": "approximation"},
            approximate=True,
            algorithm_family="geostatistical_interpolation",
            method_references=["isaaks_srivastava1989", "matheron1963"],
            assumptions=[
                "2×2 子点离散化近似块均值协方差（Isaaks & Srivastava 1989 惯例，近似已披露）",
                "LHS 保持点支撑样本-样本 γ；块支撑经 RHS γ̄(x,B) 与方差修正 −γ̄(B,B) 进入",
                "块尺寸→0 时收敛到点克里金（rtol 1e-3，conformance 固定）",
                "block_size=0 时按 H3 分辨率平均六边形边长自动取值（全局平均近似）",
            ],
            limitations=[
                "块尺寸相对变程越大，2×2 离散化近似误差越大（更高密度离散化未实现）",
                "块边界取矩形（H3 单元为六边形——以等面积方形近似，已披露）",
                "块方差 ≤ 点方差仅在平均意义上成立（个别格点可反超）",
            ],
            crs_class="PROJECTED_REQUIRED",
            scientific_preconditions=["min_numeric_samples:8"],
            uncertainty_outputs=["raster_uncertainty"],
            random_seed_policy="deterministic",
            numerical_tolerance="小块（1e-9 m）与点克里金一致 rtol 1e-3；方差钳 ≥0（负值计数披露）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_geostat_v3.py::test_block_kriging_small_blocks_converge_to_point_kriging",
                "tests/unit/lib/test_geostat_v3.py::test_block_kriging_variance_not_larger_than_point",
            ],
            ),

        # ── Science V4（W4）：SK / KED ─────────────────────────────────

        AlgorithmDescriptor(
            id="interpolation.simple_kriging", name="简单克里金", category="interpolation",
            capabilities=["spatial_interpolation"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            min_features=8,
            parameter_contract_ref="kriging_interpolation",
            tool_candidates=["kriging_interpolation"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            fallback_algorithms=["interpolation.kriging"], priority=26,
            fallback_semantics={"interpolation.kriging": "approximation"},
            complexity="同 OK：拟合 O(N_fit²) + 预测 O(m·(k+1)³)（协方差形式，无约束行）",
            approximation_class="exact",
            algorithm_family="geostatistical_interpolation",
            method_references=["matheron1963"],
            assumptions=[
                "SK 协方差形式 C(h)=(nugget+sill)−γ(h)：pred=m+wᵗ(z−m)，var=C(0)−wᵗc₀",
                "先验均值是模型输入：mean 参数缺省时以样本均值估计并在 disclosures 披露",
                "nugget>0 时 SK 不是精确插值器（C(0)≠C(0⁺)，理论语义，非数值缺陷）",
                "批式求解/ridge/钳制/退化记账与 OK 同一机器；CV 不支持（诚实省略）",
            ],
            limitations=[
                "先验均值的可信度决定 SK 的优势——均值未知且样本均值有偏时改用 OK",
                "EPSG:3857 工作 CRS 的 Web Mercator 尺度畸变（与 OK 同）",
                "样本 <8 拒绝（与 OK 同底）",
            ],
            crs_class="PROJECTED_REQUIRED",
            scientific_preconditions=["min_numeric_samples:8"],
            uncertainty_outputs=["raster_uncertainty"],
            random_seed_policy="deterministic",
            numerical_tolerance="与 OK 同稳定化策略；同输入预测面逐位一致（conformance 固定）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_kriging_v4.py::test_simple_kriging_exact_at_samples_nugget_zero",
                "tests/unit/lib/test_kriging_v4.py::test_simple_kriging_known_mean_beats_ok_near_boundary",
                "tests/unit/lib/test_kriging_v4.py::test_driver_method_simple_end_to_end",
                "tests/unit/lib/test_kriging_v4.py::test_simple_kriging_variance_grows_away_from_samples",
            ],
            uncertainty_producer_tests={
                "raster_uncertainty": "tests/unit/lib/test_kriging_v4.py::test_simple_kriging_variance_grows_away_from_samples",
            },
            resource_envelope=ResourceEnvelope(max_pairs=200_000, hard_max_features=500_000, bytes_per_feature=24, notes="与 kriging 同底预算；solve chunk 1024"),
            backend_variants=[
                BackendVariant(id="numpy_batched", backend="numpy", deterministic=True,
                               min_features=8, max_features=500_000,
                               approximation_class="exact",
                               notes="与 kriging 同底预算（solve chunk 1024，max_pairs 20 万）；协方差形式无约束行"),
            ],
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-9, policy="conformance"),
            ),

        AlgorithmDescriptor(
            id="interpolation.external_drift_kriging", name="外部漂移克里金", category="interpolation",
            capabilities=["spatial_interpolation"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            min_features=8,
            parameter_contract_ref="kriging_interpolation",
            tool_candidates=["kriging_interpolation"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            fallback_algorithms=["interpolation.universal_kriging"], priority=27,
            fallback_semantics={"interpolation.universal_kriging": "approximation"},
            complexity="同 UK：拟合 O(N_fit²) + 预测 O(m·(k+3)³)（漂移约束 ×2 乘子）",
            approximation_class="exact",
            algorithm_family="geostatistical_interpolation",
            method_references=["matheron1963"],
            assumptions=[
                "KED：漂移场 d(x) 在样本与目标处都已知；系统带 [1, d] 两个约束乘子",
                "驱动层目标处漂移经 IDW(k=5,power=2) 近似——approximate 分量已披露",
                "漂移场常量（零方差）结构化拒绝（外部漂移不可识别）",
                "方差 = wᵗγ₀ + μ₁ + μ₂·d_t（钳 ≥0，负值计数披露）",
            ],
            limitations=[
                "目标处漂移的 IDW 近似误差进入趋势项（与 regression_kriging 同款近似语义）",
                "EPSG:3857 工作 CRS 的 Web Mercator 尺度畸变（与 OK 同）",
                "CV 不支持（诚实省略，不伪造 CV 指标）",
            ],
            crs_class="PROJECTED_REQUIRED",
            scientific_preconditions=["min_numeric_samples:8"],
            uncertainty_outputs=["raster_uncertainty"],
            random_seed_policy="deterministic",
            numerical_tolerance="与 OK 同稳定化策略；同输入预测面逐位一致（conformance 固定）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_kriging_v4.py::test_ked_recovers_drift_dominated_field_and_beats_ok",
                "tests/unit/lib/test_kriging_v4.py::test_ked_constant_drift_typed_reject",
                "tests/unit/lib/test_kriging_v4.py::test_driver_method_external_drift_end_to_end",
                "tests/unit/lib/test_kriging_v4.py::test_driver_ked_requires_drift_field",
            ],
            resource_envelope=ResourceEnvelope(max_pairs=200_000, hard_max_features=500_000, bytes_per_feature=32, notes="与 kriging 同底预算 + 漂移数组；solve chunk 1024"),
            backend_variants=[
                BackendVariant(id="numpy_batched_drift", backend="numpy", deterministic=True,
                               min_features=8, max_features=500_000,
                               approximation_class="exact",
                               notes="与 kriging 同底预算 + 漂移数组（solve chunk 1024，max_pairs 20 万）"),
            ],
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-9, policy="conformance"),
            ),

        # ── Science V4（W5）：SGS 条件高斯模拟 ─────────────────────

        AlgorithmDescriptor(
            id="interpolation.sgs", name="SGS 条件高斯模拟", category="interpolation",
            capabilities=["geostatistical_simulation"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            min_features=8,
            parameter_contract_ref="sgs_analysis",
            tool_candidates=["sgs_simulation"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            fallback_algorithms=["interpolation.kriging"], priority=28,
            fallback_semantics={"interpolation.kriging": "approximation"},
            complexity="O(R·N·k³)（R=实现数、N=格点、k≤24；R×N 预算硬顶 2000 万）",
            approximation_class="sampling",
            approximate=True,
            algorithm_family="geostatistical_simulation",
            method_references=["goovaerts1997"],
            assumptions=[
                "Goovaerts 1997 标准流程：normal-score 域沿随机路径逐节点条件 SK，"
                "条件集 = k 近邻原始样本 + k 近邻已模拟节点（节点间取真实互协方差）",
                "caller_seeded：单一 PCG64 流（路径+噪声同源），同 seed 逐位复现",
                "ensemble 统计（P10/P50/P90/std）来自真实多实现——非解析方差面",
                "条件树按 chunk 增量重建——模拟值可见性滞后 ≤1 chunk（近似语义）",
            ],
            limitations=[
                "蒙特卡洛近似：实现数有限时分位数有采样误差（R≥100 推荐用于分位数）",
                "高斯性假设经 normal-score 秩变换近似成立——非高斯依赖结构未建模",
                "病态邻域回退条件值经验抽样（与 OK 邻域均值回退同口径）",
                "batched 变体：P 组共享路径（组间路径方差回入 ensemble）+ chunk 批量"
                "求解——与 reference 的统计一致性由 differential oracle 钉死"
                "（RNG 消费不同，不逐位一致，如实披露）",
            ],
            crs_class="GEOGRAPHIC_OK",
            scientific_preconditions=["min_numeric_samples:8"],
            uncertainty_outputs=["monte_carlo_summary", "raster_uncertainty"],
            random_seed_policy="caller_seeded",
            numerical_tolerance="同 seed 双跑实现矩阵逐位一致（conformance 固定）；不同 seed 统计收敛随 R 增长",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_kriging_simulation_v4.py::test_sgs_same_seed_bitwise_reproducible",
                "tests/unit/lib/test_kriging_simulation_v4.py::test_sgs_ensemble_quantiles_ordered",
                "tests/unit/lib/test_kriging_simulation_v4.py::test_sgs_budget_typed_reject",
                "tests/unit/lib/test_kriging_simulation_v4.py::test_sgs_driver_end_to_end",
                "tests/unit/lib/test_sgs_batched_v5.py::TestSGSBatched::test_same_seed_bitwise_reproducible",
                "tests/unit/lib/test_sgs_batched_v5.py::TestSGSBatched::test_statistical_differential_vs_reference",
                "tests/unit/lib/test_sgs_batched_v5.py::TestReferenceConditioningFix::test_multichunk_conditioning_anchor_strengthens",
            ],
            uncertainty_producer_tests={
                "monte_carlo_summary": "tests/unit/lib/test_kriging_simulation_v4.py::test_sgs_ensemble_quantiles_ordered",
            },
            resource_envelope=ResourceEnvelope(hard_max_cells=20_000_000, hard_max_features=200_000, bytes_per_cell=8, notes="R×N ensemble 单元硬顶 2000 万；reference R≤2000、N≤20 万；batched N 动态上限=min(200万, 预算/R)"),
            backend_variants=[
                BackendVariant(id="numpy_batched", backend="numpy", deterministic=True,
                               min_features=8, max_features=2_000_000,
                               approximation_class="approximate",
                               notes="窗口单位 = 目标格点（ScaleProfile.raster_cells 触发）；P 组共享路径 + chunk 堆叠 solve（O(P·T/B) 次）；动态上限 min(200万, ensemble 预算/R)；O(R·T) 输出矩阵为必然内存"),
                BackendVariant(id="numpy_sequential", backend="numpy", deterministic=True,
                               min_features=8, max_features=200_000,
                               approximation_class="approximate",
                               notes="reference 逐节点条件循环；N≤20 万（纯 Python 可操作规模）；同 seed 逐位 oracle 锚定"),
            ],
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-9, atol=0.0, policy="seed_reproducibility"),
            ),

        # ── Science V4（W6）：LMC 全共克里金 ─────────────────────

        AlgorithmDescriptor(
            id="interpolation.cokriging_lmc", name="LMC 全共克里金", category="interpolation",
            capabilities=["cokriging"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            min_features=8,
            parameter_contract_ref="cokriging_lmc_analysis",
            tool_candidates=["cokriging_lmc_surface"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            fallback_algorithms=["interpolation.kriging"], priority=29,
            fallback_semantics={"interpolation.kriging": "approximation"},
            complexity="逐目标 (k1+k2+2)³ 系统求解 + LMC 拟合 O(N_fit²)",
            approximation_class="exact",
            algorithm_family="geostatistical_interpolation",
            method_references=["journel_huijbregts1978", "goovaerts1997"],
            assumptions=[
                "LMC：γ_ij(h)=Σ_u b_ij^u·g_u(h)，共享 2 结构（球状短程/指数长程）",
                "B^u = [[s1u, ρ√(s1u·s2u)],[…, s2u]] —— |ρ|≤1 ⇒ 逐结构半正定（按构造）",
                "全共克里金：主/次变量样本全部进入邻域（非仅目标协同定位）",
                "无偏条件 Σw1=1、Σw2=0；经验 |ρ|>1+1e-9 → NumericalInstability",
            ],
            limitations=[
                "结构 sill 按 35/65 固定比例分解（非完整 Goulard–Voltz 迭代拟合，近似已披露）",
                "完全复制的次变量（同点位同值）使系统近奇异，方差不可信——次变量须携带独立信息",
                "|ρ|<0.2 类型化拒绝（弱相关不会优于单变量克里金）",
            ],
            crs_class="GEOGRAPHIC_OK",
            scientific_preconditions=["min_numeric_samples:8"],
            uncertainty_outputs=["raster_uncertainty"],
            random_seed_policy="deterministic",
            numerical_tolerance="同输入预测/方差逐位一致（确定性求解，conformance 固定）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_cokriging_lmc_v4.py::test_lmc_structures_psd_by_construction",
                "tests/unit/lib/test_cokriging_lmc_v4.py::test_cokriging_beats_ok_with_correlated_secondary",
                "tests/unit/lib/test_cokriging_lmc_v4.py::test_cokriging_weak_correlation_typed_reject",
                "tests/unit/lib/test_cokriging_lmc_v4.py::test_cokriging_strong_secondary_reduces_variance",
                "tests/unit/lib/test_cokriging_lmc_v4.py::test_cokriging_deterministic",
                "tests/unit/lib/test_cokriging_lmc_batched_v5.py::test_bitwise_equal_well_conditioned",
                "tests/unit/lib/test_cokriging_lmc_batched_v5.py::test_exactly_singular_row_isolated_to_fallback",
            ],
            resource_envelope=ResourceEnvelope(hard_max_features=500_000, bytes_per_feature=32, notes="次变量 >2 万点确定性抽稀；LMC_MAX_SECONDARY=50 万硬顶"),
            backend_variants=[
                BackendVariant(id="numpy_batched", backend="numpy", deterministic=True,
                               min_features=8, max_features=500_000,
                               approximation_class="exact",
                               notes="窗口单位 = 目标数（ScaleProfile.raster_cells/features 等价——系统规模由主+次样本决定）；堆叠批量求解（隔离 = LinAlgError ∨ 非有限），与逐行解同环境逐位一致（differential oracle 钉死）"),
                BackendVariant(id="numpy_lmc_exact", backend="numpy", deterministic=True,
                               min_features=8, max_features=500_000,
                               approximation_class="exact",
                               notes="次变量 >2 万点确定性抽稀；LMC_MAX_SECONDARY=50 万硬顶；k1+k2+2 约束系统"),
            ],
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-9, atol=0.0, policy="conformance"),
            ),

        # ── Science V4（W7）：时空克里金 ──────────────────────────

        AlgorithmDescriptor(
            id="interpolation.st_kriging", name="时空克里金", category="interpolation",
            capabilities=["spatiotemporal_interpolation"],
            input_artifact_types=["poi_feature_set", "point_feature_set"],
            output_artifact_type="terrain_surface", runtime_status="native",
            min_features=12,
            parameter_contract_ref="st_kriging_analysis",
            tool_candidates=["st_kriging_surface"],
            cpu_cost="high", memory_cost="high", io_cost="low",
            preferred_execution_policy="CELERY", compatible_map_models=["raster_surface"],
            fallback_algorithms=["interpolation.kriging"], priority=30,
            fallback_semantics={"interpolation.kriging": "approximation"},
            complexity="逐目标 (k+1)³ 时空系统 + 空间 cKDTree × 时间窗邻域",
            approximation_class="exact",
            algorithm_family="spatiotemporal_geostatistics",
            method_references=["goovaerts1997", "cressie1999"],
            assumptions=[
                "时间单位秒（epoch/相对秒由调用方声明）；空间米制（自动投影）",
                "product_sum：双时间尺度可分离混合 s·ρ_s·[w·ρ_t(τ/r)+(1−w)·ρ_t(τ/3r)]"
                "——正组合按构造半正定（De Iaco product-sum 类）；"
                "separable：C=s·ρ_s·ρ_t 严格有效；τ=0 两模型都精确退化为空间协方差",
                "邻域 = 空间 k 近邻 × 时间窗过滤；窗内不足时放宽为纯空间 k 近邻（计数披露）",
                "时间维退化（全部同时刻）结构化拒绝（改用空间克里金）",
            ],
            limitations=[
                "时间相关为单参数指数形状（非参数时间变异函数未实现）",
                "时空交叉结构不可识别时 product-sum 退化为可分离的加权和（已披露）",
                "EPSG:3857 工作 CRS 的 Web Mercator 尺度畸变（与 OK 同）",
            ],
            crs_class="GEOGRAPHIC_OK",
            scientific_preconditions=["min_numeric_samples:12"],
            uncertainty_outputs=["raster_uncertainty"],
            random_seed_policy="deterministic",
            numerical_tolerance="同输入预测/方差逐位一致；τ=0 可分离模型退化为纯空间协方差（conformance 锚）",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_kriging_st_v4.py::test_product_sum_covariance_psd_and_origin",
                "tests/unit/lib/test_kriging_st_v4.py::test_separable_tau_zero_reduces_to_spatial",
                "tests/unit/lib/test_kriging_st_v4.py::test_st_kriging_deterministic_and_valid",
                "tests/unit/lib/test_kriging_st_v4.py::test_st_degenerate_time_typed_reject",
                "tests/unit/lib/test_kriging_st_v4.py::test_st_driver_end_to_end",
                "tests/unit/lib/test_st_kriging_batched_v5.py::TestSTBatchedDifferential::test_bitwise_equal_no_padding",
                "tests/unit/lib/test_st_kriging_batched_v5.py::TestSTBatchedDifferential::test_window_relax_matches_v4_semantics",
                "tests/unit/lib/test_st_kriging_batched_v5.py::TestSTCrossValidation::test_temporal_forward_no_future_leakage",
            ],
            resource_envelope=ResourceEnvelope(hard_max_features=300_000, bytes_per_feature=40, notes="时空三元组 + 时间窗邻域矩阵；ST_MAX_SAMPLES=30 万"),
            backend_variants=[
                BackendVariant(id="numpy_batched", backend="numpy", deterministic=True,
                               min_features=12, max_features=300_000,
                               approximation_class="exact",
                               notes="窗口单位 = 目标格点（ScaleProfile.raster_cells）；定长 k 填充批量系统（哨兵行/列清零含约束行列）；无填充行与逐目标解逐位一致、填充行数学等价（differential oracle 钉死）"),
                BackendVariant(id="numpy_st_windowed", backend="numpy", deterministic=True,
                               min_features=12, max_features=300_000,
                               approximation_class="exact",
                               notes="时空三元组 + 时间窗邻域矩阵；ST_MAX_SAMPLES=30 万硬顶"),
            ],
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-9, atol=0.0, policy="conformance"),
            ),

        # ── dasymetric 原生化（Wave 6）：面插值（areal interpolation）────

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(bytes_per_feature=128, notes="源∩控制碎片多边形坐标数组"),
            cancellation_profile="none",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-6, policy="conformance"),
            id="interpolation.dasymetric", name="分区密度重分配", category="interpolation",
            capabilities=["areal_interpolation"],
            input_artifact_types=["admin_aggregate_table", "admin_boundary_set",
                                  "polygon_feature_set"],
            output_artifact_type="polygon_feature_set",
            geometry_requirements=["polygon"],
            parameter_contract_ref="dasymetric_reallocation",
            tool_candidates=["dasymetric_reallocation"],
            cpu_cost="medium", memory_cost="medium", io_cost="low",
            preferred_execution_policy="THREAD",
            compatible_map_models=["dasymetric_map"],
            priority=12,
            algorithm_family="areal_interpolation",
            method_references=["wright1936"],
            assumptions=[
                "value_field 必须是总量语义（可加：人口/户数/建筑面积）；比率不可重分配",
                "碎片权重 = 控制密度 d_j=w_j/A_j × 碎片面积；控制面密度均质假设（Wright 1936）",
                "权重字段缺失/全零的源退化为纯面积权重插值（逐源计数披露，从不静默）",
                "总量守恒：Σ碎片值 = 源值（浮点舍入前精确）；负值钳 0 并计数",
            ],
            limitations=[
                "输出是 source∩control 碎片面 —— 源边界不再出现（渲染按碎片值分级）",
                "控制层未覆盖的源面整面保值（no_ancillary_coverage），不参与密度表达",
                "控制密度均质假设是方法上界：真实人口密度在控制分区内仍有亚片区差异",
                "跨带自动 UTM 有投影失真（单带处理）；面积比例在小范围内近似精确",
            ],
            crs_class="GEOGRAPHIC_OK",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            numerical_tolerance="同输入逐位一致（固定累加序：源输入序×控制索引序）；碎片值舍入 6 位",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/lib/test_dasymetric_reallocation.py::test_exact_proportional_split_on_square",
                "tests/unit/lib/test_dasymetric_reallocation.py::test_mass_conservation_and_fragment_count",
                "tests/unit/lib/test_dasymetric_reallocation.py::test_zero_weight_falls_back_to_area_proportional",
                "tests/unit/lib/test_dasymetric_reallocation.py::test_missing_value_field_rejected",
                "tests/unit/lib/test_dasymetric_reallocation.py::test_deterministic_repeat",
                "tests/unit/lib/test_dasymetric_reallocation.py::test_negative_values_clamped",
            ],
            ),

        # ── GOAL-20261128-02：统计支撑转换（面→面面积插值，WP1-WP5）──────

        AlgorithmDescriptor(
            # ── Science V4（契约 ratchet W1）：声明式资源/取消/容差 ──
            resource_envelope=ResourceEnvelope(
                bytes_per_feature=96, max_pairs=5_000_000,
                hard_max_features=20_000,
                notes="源/目标面数硬顶 2 万（先拒绝不 OOM）；sindex 候选对 "
                      "500 万分块计数超限拒绝"),
            cancellation_profile="chunk_boundary",
            tolerance=NumericalTolerance(rtol=1e-6, atol=1e-6, policy="conformance"),
            id="interpolation.support_transform",
            name="统计支撑转换（面→面面积插值）", category="interpolation",
            capabilities=["areal_interpolation"],
            input_artifact_types=["admin_aggregate_table", "admin_boundary_set",
                                  "polygon_feature_set"],
            output_artifact_type="polygon_feature_set",
            geometry_requirements=["polygon"],
            parameter_contract_ref="support_transform_execute",
            tool_candidates=["support_transform_execute",
                             "support_transform_inspect",
                             "support_transform_plan",
                             "support_transform_compare"],
            cpu_cost="medium", memory_cost="medium", io_cost="low",
            preferred_execution_policy="THREAD",
            compatible_map_models=["administrative_choropleth"],
            priority=13,
            algorithm_family="areal_interpolation",
            method_references=["tobler1979"],
            assumptions=[
                "目标层必须是互斥真分区：任一两两相交面积 > tolerance_m2 → "
                "overlap_target 结构化拒绝（边界接触面积≈0 不算重叠）",
                "权重 = ∩面积/源面积（Tobler 面积插值）：源面内部密度均质是"
                "方法上界，输出是估计而非观测（estimate=true 恒在 metadata）",
                "只作用于面积可加语义（extensive/count）；率 = 分子、分母各自"
                "面积转换后逐目标相除（绝不直接面积加权率值）",
                "分母 ≤ 0 或缺失 → 率=null（no_value：零分母不是零率，不冒充 0）",
                "整数计数 largest_remainder 舍入保整数总量（余数并列按 "
                "target_id 升序决胜）；float 估计值恒在场",
                "面积/相交在单一投影米制帧内完成（两层必须同帧）",
            ],
            limitations=[
                "v1 支撑范围：单 UTM 带（经度跨度 >6°）与极区（|lat|>84°）→ "
                "extent_unsupported 诚实拒绝，不做跨带/极区近似",
                "地理输入经 to_utm_gdf 自动投影后执行；跨带自动 UTM 的投影"
                "失真记入回执 lineage.area_crs 披露",
                "目标层未覆盖的源区域全部进残差账本（residual），绝不强行守恒；"
                "源未覆盖的目标标记 no_source_coverage",
                "intensive_mean/序数/名义字段不满足面积可加性 → 结构化拒绝，"
                "绝不静默面积加权",
                "比较协议（compare）只产描述性统计：不做跨尺度显著性检验、"
                "无概率设计绝不生成置信区间",
                "率字段（每万人学校数等）在 v1 工具面不合成 —— 由 "
                "spatial_aggregate + 字段计算承担；本工具只转换分子/分母总量",
            ],
            crs_class="PROJECTED_REQUIRED",
            uncertainty_outputs=[],
            random_seed_policy="deterministic",
            numerical_tolerance="同输入逐位一致（固定累加序：源输入序×行内 "
                                "target_id 升序）；守恒相对误差 ≤1e-9（full "
                                "coverage）；手算 oracle 钉住",
            scientific_status="VALIDATED",
            conformance_tests=[
                "tests/unit/support_transform/test_kernel_crosswalk.py"
                "::test_oracle_pop_allocation_and_conservation",
                "tests/unit/support_transform/test_kernel_crosswalk.py"
                "::test_oracle_households_largest_remainder",
                "tests/unit/support_transform/test_tools_e2e.py"
                "::test_j1_execute_matches_metric_oracle",
                "tests/unit/support_transform/test_tools_e2e.py"
                "::test_j2_compare_nested_grid_spearman_and_conservation",
                "tests/unit/support_transform/test_tools_e2e.py"
                "::test_j3_partial_coverage_residual_identity",
                "tests/unit/support_transform/test_tools_e2e.py"
                "::test_j4_structured_refusal_matrix",
            ],
            ),
]

# ── 参数契约（§12；工具签名与契约参数名一致 —— parity 门校验）────────
# rbf_interpolation 契约随域包聚合（iter_contract_packs）；idw/kriging 契约
# 仍在中央 _SEED_CONTRACTS（历史种子，对本包只读）。
# Foundation V2 · A2：tin/trend_surface/regression_kriging/model_compare 契约
# 随域包新增；中央 kriging 契约由 v2 → v3（可选项 matern_smoothness /
# anisotropy_angle / anisotropy_ratio / cv_scheme / solve_backend，全默认值
# 零破坏）。

PARAMETER_CONTRACTS: List[ParameterContract] = [
    ParameterContract(
        id="rbf_interpolation", version=1,
        description="径向基函数（RBF）插值：核 / 平滑 / 局部邻域 / H3 分辨率（米制投影下执行）。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="插值数值字段名",
            ),
            ParameterSpec(
                name="kernel", type="enum", default="thin_plate_spline",
                enum_values=["thin_plate_spline", "linear", "cubic",
                             "quintic"],
                description="RBF 核（薄板样条默认；无 gaussian 核——病态风险）",
            ),
            ParameterSpec(
                name="smoothing", type="number", default=0.0,
                minimum=0.0, maximum=10.0,
                description="平滑系数；0=精确过样本点（精确插值器）",
            ),
            ParameterSpec(
                name="neighbors", type="integer", default=32,
                minimum=1, maximum=64, unit="count",
                description="局部 RBF 邻域样本数（KdTree 最近邻截断）",
            ),
            ParameterSpec(
                name="resolution", type="integer", default=7,
                minimum=5, maximum=9,
                description="H3 分辨率",
            ),
        ],
    ),
    ParameterContract(
        id="tin_interpolation", version=1,
        description="TIN 三角网插值：Delaunay 剖分上的 linear（C⁰）/clough_tocher（C¹），凸包外不外推。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="插值数值字段名",
            ),
            ParameterSpec(
                name="method", type="enum", default="linear",
                enum_values=["linear", "clough_tocher"],
                description="三角网插值方法：linear=重心线性（C⁰）；clough_tocher=三次（C¹）",
            ),
            ParameterSpec(
                name="resolution", type="integer", default=7,
                minimum=5, maximum=9,
                description="H3 分辨率",
            ),
            ParameterSpec(
                name="cross_validate", type="boolean", default=True,
                description="是否计算 LOOCV 验证指标（有界 500 点）",
            ),
        ],
    ),
    ParameterContract(
        id="trend_surface_analysis", version=1,
        description="全局多项式趋势面：OLS 拟合（单位盒缩放），R²/残差方差证据，bbox 外逐格标记外推。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="插值数值字段名",
            ),
            ParameterSpec(
                name="order", type="enum", default="1",
                enum_values=["1", "2", "3"],
                description="趋势面多项式阶数（1=平面 / 2=二次 / 3=三次；项增长守卫 order·(order+3)/2 ≤ n/3）",
            ),
            ParameterSpec(
                name="resolution", type="integer", default=7,
                minimum=5, maximum=9,
                description="H3 分辨率",
            ),
            ParameterSpec(
                name="cross_validate", type="boolean", default=True,
                description="是否计算 LOOCV 验证指标（有界 500 点）",
            ),
        ],
    ),
    ParameterContract(
        id="regression_kriging_analysis", version=1,
        description="回归克里金：OLS 趋势（协变量）+ 残差普通克里金；目标协变量由 IDW 近似（approximate 语义）。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="插值数值字段名",
            ),
            ParameterSpec(
                name="explanatory_fields", type="string", required=True,
                description="协变量字段名（同一 FC 的属性；≥2 个，逗号分隔）",
            ),
            ParameterSpec(
                name="resolution", type="integer", default=7,
                minimum=5, maximum=9,
                description="H3 分辨率",
            ),
            ParameterSpec(
                name="variogram_model", type="enum", default="auto",
                enum_values=["auto", "spherical", "exponential", "gaussian", "matern"],
                data_dependent_default="variogram_least_rss",
                description="残差变异函数模型",
            ),
            ParameterSpec(
                name="neighbors", type="integer", default=12,
                minimum=1, maximum=24,
                description="残差克里金邻域样本数上限",
            ),
            ParameterSpec(
                name="cross_validate", type="boolean", default=True,
                description="是否计算全流程 LOOCV（有界 200 点）",
            ),
        ],
    ),
    ParameterContract(
        id="interpolation_model_compare", version=1,
        description="插值模型比较：各方法库级 LOOCV/CV 证据（RMSE 排名，确定性平局打破），跳过逐行披露。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="插值数值字段名",
            ),
            ParameterSpec(
                name="cv_budget", type="integer", default=2500,
                minimum=10, unit="count",
                description="总 CV 残差评估预算（超出按固定方法序跳过并披露）",
            ),
        ],
    ),
    # ── Foundation V3（Geostatistics/Interpolation 批次）────────────────
    ParameterContract(
        id="directional_variogram_analysis", version=1,
        description="方向变异函数：单轴（双向）角度过滤 + 可选带宽的经验半方差；方位角为数学约定（0°=东、逆时针）。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="数值字段名",
            ),
            ParameterSpec(
                name="azimuth_deg", type="number", default=0.0,
                unit="degrees",
                description="轴方位角（数学约定 0°=东(+x)、逆时针；轴向双向，+180° 同轴）",
            ),
            ParameterSpec(
                name="tolerance_deg", type="number", default=22.5,
                minimum=1.0, maximum=90.0, unit="degrees",
                description="轴向半角（90=全向退化）",
            ),
            ParameterSpec(
                name="band_width", type="number", default=0.0,
                minimum=0.0, unit="meters",
                description="带宽：配对中点到轴线垂距上限（米；0=不限）",
            ),
            ParameterSpec(
                name="n_lags", type="integer", default=12,
                minimum=4, maximum=64, unit="count",
                description="滞后 bin 数",
            ),
        ],
    ),
    ParameterContract(
        id="variogram_selection_analysis", version=1,
        description="变异函数模型选择：6 家族同台拟合，加权 RSS 排名 + AICc（k=3；matern k=4，已披露）。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="数值字段名",
            ),
            ParameterSpec(
                name="n_lags", type="integer", default=12,
                minimum=4, maximum=64, unit="count",
                description="滞后 bin 数",
            ),
            ParameterSpec(
                name="matern_smoothness", type="number", default=0.5,
                minimum=0.1, maximum=5.0, unit="ratio",
                description="Matérn 平滑度 ν（仅 matern 家族使用）",
            ),
            ParameterSpec(
                name="robust", type="boolean", default=False,
                description=(
                    "robust 估计 opt-in：true 走 Cressie–Hawkins(1980) 稳健半变异函数"
                    "（对离群对稳健）；false（默认）经典 Matheron 主路径逐位不变"
                ),
            ),
        ],
    ),
    ParameterContract(
        id="indicator_kriging_analysis", version=1,
        description="指示克里金：逐阈值指示变换 + 独立变异函数 + OK，输出 P(Z≤t) 概率面与 p50 阈值面。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="数值字段名",
            ),
            ParameterSpec(
                name="thresholds", type="string", required=True,
                description="阈值列表（逗号分隔，自动排序去重）",
            ),
            ParameterSpec(
                name="variogram_model", type="enum", default="auto",
                enum_values=["auto", "spherical", "exponential", "gaussian"],
                data_dependent_default="variogram_least_rss",
                description="指示变异函数模型（auto=逐阈值 6 家族加权 RSS 选型）",
            ),
            ParameterSpec(
                name="k_neighbors", type="integer", default=16,
                minimum=2, maximum=24, unit="count",
                description="指示克里金邻域样本数",
            ),
            ParameterSpec(
                name="n_lags", type="integer", default=12,
                minimum=4, maximum=64, unit="count",
                description="经验变异函数 bin 数",
            ),
            ParameterSpec(
                name="resolution", type="integer", default=7,
                minimum=5, maximum=9,
                description="H3 分辨率",
            ),
            ParameterSpec(
                name="etype", type="boolean", default=False,
                description="是否输出 E-type 估计（类代表值=阈值本身，保守离散近似）",
            ),
        ],
    ),
    ParameterContract(
        id="cokriging_analysis", version=1,
        description="协同定位协同克里金（MM1 近似）：交叉结构=ρ×主变量结构，次变量仅在目标协同定位点进入系统。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="主变量数值字段名",
            ),
            ParameterSpec(
                name="secondary_field", type="string", required=True,
                description="次变量数值字段名（次要素集的属性）",
            ),
            ParameterSpec(
                name="correlation_rho", type="number", default=0.0,
                minimum=-1.0, maximum=1.0,
                description="主/次相关系数 ρ；0=由最近配对 Pearson 自动估计（|ρ|<0.2 结构化拒绝）",
            ),
            ParameterSpec(
                name="neighbors", type="integer", default=12,
                minimum=2, maximum=24, unit="count",
                description="主变量克里金邻域样本数",
            ),
            ParameterSpec(
                name="variogram_model", type="enum", default="auto",
                enum_values=["auto", "spherical", "exponential", "gaussian"],
                data_dependent_default="variogram_least_rss",
                description="主变量变异函数模型",
            ),
            ParameterSpec(
                name="resolution", type="integer", default=7,
                minimum=5, maximum=9,
                description="H3 分辨率",
            ),
        ],
    ),
    ParameterContract(
        id="nearest_neighbor_analysis", version=1,
        description="最近邻插值：Voronoi（泰森）分段常值场，无平滑、不连续；全域有值（凸包外为最近样本外推）。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="数值字段名",
            ),
            ParameterSpec(
                name="resolution", type="integer", default=8,
                minimum=6, maximum=9,
                description="H3 分辨率",
            ),
        ],
    ),
    ParameterContract(
        id="natural_neighbor_analysis", version=1,
        description="自然邻域插值（Sibson 坐标）：权重=被窃取 Voronoi 面积比例；凸包外不外推。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="数值字段名",
            ),
            ParameterSpec(
                name="resolution", type="integer", default=7,
                minimum=5, maximum=9,
                description="H3 分辨率",
            ),
        ],
    ),
    ParameterContract(
        id="block_kriging_analysis", version=1,
        description="块克里金：2×2 块离散化（Isaaks & Srivastava 1989），RHS 点-块平均 γ + 方差块内修正。",
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="数值字段名",
            ),
            ParameterSpec(
                name="block_size", type="number", default=0.0,
                minimum=0.0, unit="meters",
                description="块尺寸（米）；0=按 H3 分辨率平均六边形边长自动取值",
            ),
            ParameterSpec(
                name="neighbors", type="integer", default=12,
                minimum=2, maximum=24, unit="count",
                description="克里金邻域样本数",
            ),
            ParameterSpec(
                name="variogram_model", type="enum", default="auto",
                enum_values=["auto", "spherical", "exponential", "gaussian"],
                data_dependent_default="variogram_least_rss",
                description="变异函数模型",
            ),
            ParameterSpec(
                name="resolution", type="integer", default=7,
                minimum=5, maximum=9,
                description="H3 分辨率",
            ),
        ],
    ),
    # ── dasymetric 原生化（Wave 6）────────────────────────────────────
    ParameterContract(
        id="dasymetric_reallocation", version=1,
        description="分区密度重分配：源统计面总量按控制要素面权重切分到 source∩control 碎片（总量守恒）。",
        parameters=[
            ParameterSpec(
                name="source_geojson", type="string", required=True,
                description="源统计面 GeoJSON FeatureCollection（或数据引用）",
            ),
            ParameterSpec(
                name="ancillary_geojson", type="string", required=True,
                description="控制要素面 GeoJSON FeatureCollection（或数据引用）",
            ),
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="源面总量字段名（可加语义；比率不可重分配）",
            ),
            ParameterSpec(
                name="weight_field", type="string", default="",
                description="控制面权重字段名（空 = 纯面积权重插值）",
            ),
        ],
    ),
    # ── GOAL-20261128-02：统计支撑转换（面→面面积插值）────────────────
    ParameterContract(
        id="support_transform_execute", version=1,
        description=(
            "统计支撑转换：源统计面可加总量按 ∩面积权重转换到真分区目标层"
            "（估计语义；率=分子分母分别转换；残差账本不强行守恒）。"
            "source/target 数据面在本契约之外（四个工具共有的 value 口径"
            "在此声明 —— §43 parity 门逐工具对账）"),
        parameters=[
            ParameterSpec(
                name="value_field", type="string", required=True,
                description="源面值字段名（面积可加语义）",
            ),
            ParameterSpec(
                name="value_semantics", type="enum", required=True,
                enum_values=["extensive", "count"],
                description="值语义：extensive=可加总量；count=整数计数"
                            "（rate 在 v1 工具面不暴露）",
            ),
            ParameterSpec(
                name="target_id_field", type="string", default="",
                description="目标 stable id 属性名（空=自动 id/name/code→行序）",
            ),
            ParameterSpec(
                name="rounding", type="enum", default="none",
                enum_values=["none", "largest_remainder"],
                description="count 语义舍入：none=只出 float 估计；"
                            "largest_remainder=最大余数法保整数总量",
            ),
            ParameterSpec(
                name="tolerance_m2", type="number", default=1e-6,
                minimum=1e-9, maximum=1000.0, unit="meters",
                description="退化相交面积下界（m²）：小于该值的相交按边界"
                            "接触丢弃",
            ),
            ParameterSpec(
                name="allow_negative", type="boolean", default=False,
                description="是否允许负值源（默认 False：负值结构化拒绝）",
            ),
            ParameterSpec(
                name="confirm", type="boolean", default=False,
                description="两段式执行确认：False=只回计划投影；True=真正"
                            "执行并产出目标面 FC",
            ),
        ],
    ),
]
