"""
Network Accessibility Service Component.
Implements spatial accessibility metrics including 15-minute life circle coverage analysis,
served/unserved population calculation, 2SFCA (Two-Step Floating Catchment Area) and
E2SFCA (Enhanced 2SFCA with Gaussian decay bands, Luo & Qi 2009).
"""
from __future__ import annotations
import math
from typing import Any, Dict, List, Optional, Tuple

import networkx as nx

from app.services.network.models import (
    NetworkDataset,
    TravelProfile,
    Facility,
    DemandPoint,
    AccessibilityResult,
)
from app.services.network.scale_guard import od_matrix_scale_guard
from app.services.network.snapping import PointSnappingService
from app.services.network.routing import NetworkRoutingService
from app.services.network.od_matrix import NetworkODMatrixService


class NetworkAccessibilityService:
    """
    Service for calculating spatial accessibility, 15-minute life circle metrics,
    2SFCA and E2SFCA scores.
    """

    # E2SFCA（Foundation V2 A4）：cutoff 等分 decay_zones 个带，带中点高斯权
    # w_r = exp(−0.5·((r+0.5))²)（d_mid = (r+0.5)·带宽，带宽 = cutoff/zones，
    # 即 Luo & Qi 2009 的 d0 = cutoff/3 在 zones=3 时的推广）。带数是有界
    # 参数（1-10）：0 或负带退化数学，>10 带是伪精度。
    _E2SFCA_MIN_ZONES = 1
    _E2SFCA_MAX_ZONES = 10

    def __init__(self, snapper: Optional[PointSnappingService] = None):
        self.snapper = snapper or PointSnappingService()
        self.router = NetworkRoutingService(snapper=self.snapper)
        self.od_service = NetworkODMatrixService(snapper=self.snapper)

    @classmethod
    def _e2sfca_zone_weights(cls, cutoff_minutes: float, decay_zones: int) -> List[float]:
        """Per-band Gaussian weights w_r at band midpoints (deterministic)."""
        if not math.isfinite(cutoff_minutes) or cutoff_minutes <= 0:
            # band_width = cutoff/zones; cutoff<=0 makes the band index
            # 0.0//0.0 (ZeroDivisionError) for a co-located pair — reject the
            # mathematically undefined decay instead.
            raise ValueError(
                f"e2sfca cutoff_minutes 必须为有限正数（收到 {cutoff_minutes}）："
                "band_width = cutoff_minutes / decay_zones"
            )
        if not cls._E2SFCA_MIN_ZONES <= int(decay_zones) <= cls._E2SFCA_MAX_ZONES:
            raise ValueError(
                f"decay_zones 必须在 {cls._E2SFCA_MIN_ZONES}-{cls._E2SFCA_MAX_ZONES} 之间"
                f"（收到 {decay_zones}）：0/负带退化数学，>10 带为伪精度"
            )
        zones = int(decay_zones)
        # 带宽 d0 = cutoff/zones；带 r 的中点 d_mid = (r+0.5)·d0，
        # w_r = exp(−0.5·(d_mid/d0)²) = exp(−0.5·(r+0.5)²)。
        return [math.exp(-0.5 * ((r + 0.5) ** 2)) for r in range(zones)]

    @staticmethod
    def _band_index(travel_time_min: float, cutoff_minutes: float, zones: int) -> int:
        """Band index r for a travel time within (0, cutoff]; edge t==cutoff → last band."""
        band_width = cutoff_minutes / zones
        band = int(travel_time_min // band_width)
        return min(band, zones - 1)

    def network_accessibility(
        self,
        demand_points: List[DemandPoint],
        facilities: List[Facility],
        graph: nx.DiGraph,
        network_dataset: NetworkDataset,
        cutoff_minutes: float = 15.0,
        method: str = "15min_circle",
        profile: Optional[TravelProfile] = None,
        decay_zones: int = 3,
    ) -> AccessibilityResult:
        """
        Calculates network accessibility metrics for demand points and facilities.

        Args:
            demand_points: List of DemandPoint objects.
            facilities: List of Facility objects.
            graph: NetworkX DiGraph.
            network_dataset: NetworkDataset model.
            cutoff_minutes: Time threshold in minutes (e.g. 15.0).
            method: '15min_circle', '2sfca' or 'e2sfca' (Gaussian decay bands).
            profile: TravelProfile.
            decay_zones: E2SFCA equal-width decay bands in (0, cutoff] (1-10, default 3).

        Returns:
            AccessibilityResult object.
        """
        method_norm = method.lower()
        if method_norm not in ("15min_circle", "2sfca", "e2sfca"):
            raise ValueError(
                f"未知可达性方法 {method!r}（合法：15min_circle | 2sfca | e2sfca）"
            )

        if not facilities:
            # #814 symmetry: an empty facility parse must not be wrapped as a
            # successful 0%-coverage analysis (the demand side already raises
            # in the engine).
            raise ValueError(
                "network_accessibility requires at least one facility — refusing "
                "to report a fabricated 0% coverage result (audit #814)."
            )
        if not demand_points:
            return AccessibilityResult(
                analysis_id="acc_empty",
                mode=profile.name if profile else "driving",
                cutoff_minutes=cutoff_minutes,
                total_demand=0.0,
                served_demand=0.0,
                unserved_demand=0.0,
                coverage_percentage=0.0,
                average_travel_time_min=0.0,
            )

        # science-v3 R3：n×m OD 代价矩阵统一规模闸 —— time_matrix 按
        # 需求×设施全量物化，超闸先拒绝（不 OOM、不静默截断）。
        od_matrix_scale_guard(
            len(demand_points), len(facilities), context="network_accessibility"
        )

        # Build OD matrix
        orig_coords = [(d.geometry["coordinates"][0], d.geometry["coordinates"][1]) for d in demand_points]
        dest_coords = [(f.geometry["coordinates"][0], f.geometry["coordinates"][1]) for f in facilities]

        # R4 F197：把 cutoff_minutes 传成 OD 引擎的 cutoff_s —— 此前每个起点都
        # 遍历整个可达图。只在**不改变任何下游结果**的前提下转发：
        # - 2sfca / e2sfca：每个消费者判据都是 `t <= cutoff_minutes`，cutoff 之外
        #   的配对本来就按 inf 处理 → 剪枝后的结果逐位一致；
        # - 15min_circle：per_zone 的 min_travel_time_min 对“未服务但可达”的
        #   需求点披露真实最近时间（> cutoff）—— 需要 cutoff 之外的值，不剪枝；
        # - cutoff_s 的单位是**当前激活阻抗**：仅当阻抗是 travel_time_s 时才是秒。
        cutoff_s: Optional[float] = None
        if (
            method_norm in ("2sfca", "e2sfca")
            and math.isfinite(cutoff_minutes)
            and cutoff_minutes > 0
            and (profile is None or profile.impedance_field == "travel_time_s")
        ):
            # ODPair.travel_time_s 四舍五入到 0.01 s：留一个舍入单元的余量，保证
            # “round(t, 2) / 60 <= cutoff_minutes” 的配对都落在搜索范围内 ——
            # 被剪枝的配对恰好就是消费者本来不会采用的那部分。
            cutoff_s = cutoff_minutes * 60.0 + 0.01

        od_pairs = self.od_service.network_od_matrix(
            origins=orig_coords,
            destinations=dest_coords,
            graph=graph,
            network_dataset=network_dataset,
            profile=profile,
            cutoff_s=cutoff_s,
        )

        # Map travel times by (demand_idx, facility_idx)
        time_matrix: Dict[Tuple[int, int], float] = {}
        for idx_d, d in enumerate(demand_points):
            for idx_f, f in enumerate(facilities):
                pair_idx = idx_d * len(facilities) + idx_f
                if pair_idx < len(od_pairs) and od_pairs[pair_idx].reachable:
                    # Convert travel_time_s to minutes
                    time_min = od_pairs[pair_idx].travel_time_s / 60.0
                    time_matrix[(idx_d, idx_f)] = time_min
                else:
                    time_matrix[(idx_d, idx_f)] = float("inf")

        total_demand = sum(d.weight for d in demand_points)
        served_demand = 0.0
        unserved_demand = 0.0
        weighted_travel_time_sum = 0.0

        per_zone_metrics: List[Dict[str, Any]] = []

        if method_norm == "2sfca":
            # Step 1: Facility ratios R_j = Capacity_j / Sum(Demand_k in cutoff)
            facility_ratios: Dict[int, float] = {}
            for idx_f, fac in enumerate(facilities):
                catchment_demand = 0.0
                for idx_d, dem in enumerate(demand_points):
                    if time_matrix.get((idx_d, idx_f), float("inf")) <= cutoff_minutes:
                        catchment_demand += dem.weight
                cap = getattr(fac, "capacity", 1.0)
                facility_ratios[idx_f] = cap / catchment_demand if catchment_demand > 0 else 0.0

            # Step 2: Demand accessibility A_i = Sum(R_j for j in cutoff)
            for idx_d, dem in enumerate(demand_points):
                score = 0.0
                min_t = float("inf")
                for idx_f in range(len(facilities)):
                    t = time_matrix.get((idx_d, idx_f), float("inf"))
                    if t <= cutoff_minutes:
                        score += facility_ratios[idx_f]
                        min_t = min(min_t, t)

                if score > 0:
                    served_demand += dem.weight
                    weighted_travel_time_sum += min_t * dem.weight
                else:
                    unserved_demand += dem.weight

                per_zone_metrics.append({
                    "demand_id": dem.demand_id,
                    "weight": dem.weight,
                    "accessibility_score": round(score, 4),
                    "min_travel_time_min": round(min_t, 2) if min_t < float("inf") else None,
                    "is_served": score > 0,
                })

        elif method_norm == "e2sfca":
            # E2SFCA（Luo & Qi 2009）：cutoff 等分 decay_zones 个带宽为
            # d0=cutoff/zones 的带，带 r 的权重取带中点高斯
            # w_r = exp(−0.5·(d_mid/d0)²)（d_mid=(r+0.5)·d0）。
            zone_weights = self._e2sfca_zone_weights(cutoff_minutes, decay_zones)
            zones = len(zone_weights)

            def _w_of(t: float) -> float:
                return zone_weights[self._band_index(t, cutoff_minutes, zones)]

            # Step 1: R_j = S_j / Σ_{d∈cutoff} w(d_jd)·P_d（衰减加权需求）
            facility_ratios_e2: Dict[int, float] = {}
            for idx_f, fac in enumerate(facilities):
                weighted_catchment = 0.0
                for idx_d, dem in enumerate(demand_points):
                    t = time_matrix.get((idx_d, idx_f), float("inf"))
                    if t <= cutoff_minutes:
                        weighted_catchment += _w_of(t) * dem.weight
                cap = getattr(fac, "capacity", 1.0)
                facility_ratios_e2[idx_f] = cap / weighted_catchment if weighted_catchment > 0 else 0.0

            # Step 2: A_i = Σ_{j∈cutoff} w(d_ij)·R_j（同一套带权）
            for idx_d, dem in enumerate(demand_points):
                score = 0.0
                min_t = float("inf")
                for idx_f in range(len(facilities)):
                    t = time_matrix.get((idx_d, idx_f), float("inf"))
                    if t <= cutoff_minutes:
                        score += _w_of(t) * facility_ratios_e2[idx_f]
                        min_t = min(min_t, t)

                if score > 0:
                    served_demand += dem.weight
                    weighted_travel_time_sum += min_t * dem.weight
                else:
                    unserved_demand += dem.weight

                per_zone_metrics.append({
                    "demand_id": dem.demand_id,
                    "weight": dem.weight,
                    "accessibility_score": round(score, 4),
                    "min_travel_time_min": round(min_t, 2) if min_t < float("inf") else None,
                    "is_served": score > 0,
                })

        else:
            # Standard 15-minute life circle accessibility
            for idx_d, dem in enumerate(demand_points):
                min_t = min(
                    (time_matrix.get((idx_d, idx_f), float("inf")) for idx_f in range(len(facilities))),
                    default=float("inf"),
                )

                is_served = min_t <= cutoff_minutes
                if is_served:
                    served_demand += dem.weight
                    weighted_travel_time_sum += min_t * dem.weight
                else:
                    unserved_demand += dem.weight

                per_zone_metrics.append({
                    "demand_id": dem.demand_id,
                    "weight": dem.weight,
                    "min_travel_time_min": round(min_t, 2) if min_t < float("inf") else None,
                    "is_served": is_served,
                })

        coverage_percentage = (served_demand / total_demand * 100.0) if total_demand > 0 else None
        avg_travel_time = (weighted_travel_time_sum / served_demand) if served_demand > 0 else 0.0

        return AccessibilityResult(
            analysis_id=f"acc_{method_norm}_{int(cutoff_minutes)}m",
            mode=profile.name if profile else "driving",
            cutoff_minutes=cutoff_minutes,
            total_demand=round(total_demand, 2),
            served_demand=round(served_demand, 2),
            unserved_demand=round(unserved_demand, 2),
            coverage_percentage=round(coverage_percentage, 2) if coverage_percentage is not None else None,
            warnings=["zero total demand; coverage percentage is undefined"] if total_demand <= 0 else [],
            average_travel_time_min=round(avg_travel_time, 2),
            per_zone_metrics=per_zone_metrics,
        )
