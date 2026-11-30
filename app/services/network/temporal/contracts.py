"""时变求解结果记录（WP2 冻结契约）。

有界摘要原则：legs/departure/arrival/wait/walk/transit 分解完整但有界
（leg 数与几何顶点数显式封顶）；完整几何由调用方按需取（工具层
Fetch-on-Demand），不让大 FeatureCollection 进入模型上下文。

时间口径沿用 models.py：一切 *_s 均为「服务日本地钟面秒」（可 >= 86400）。
"""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

#: 单条 journey 的 leg 数上限（超出即资格拒绝/截断警告，不无限展开）
MAX_JOURNEY_LEGS = 64
#: 装配几何的最大顶点数（超出按等距降采样并记 warning）
MAX_GEOMETRY_VERTICES = 2000


class TemporalRouteLeg(BaseModel):
    """一条 journey 内的同质行程段（road / walk / transit）。"""

    model_config = ConfigDict(extra="ignore")

    leg_type: Literal["road", "walk", "transit"]
    from_id: str
    to_id: str
    enter_s: float = Field(..., description="进入本段的钟面秒")
    exit_s: float = Field(..., description="离开本段的钟面秒")
    travel_time_s: float = Field(..., ge=0.0)
    length_m: float = Field(default=0.0, ge=0.0)
    #: transit 段专属
    trip_id: Optional[str] = None
    route_id: Optional[str] = None
    #: road 段合并的边链（沿图边 id）
    edge_ids: List[str] = Field(default_factory=list)
    #: 本段上车前的站台等待（transit；诚实分解用）
    wait_s: float = Field(default=0.0, ge=0.0)


class TemporalRouteResult(BaseModel):
    """时变 earliest-arrival 路径结果（道路/公交/多模式共用）。"""

    model_config = ConfigDict(extra="ignore")

    origin_id: str
    destination_id: str
    departure_s: float
    arrival_s: Optional[float] = Field(default=None, description="不可达时为 None")
    reachable: bool = True
    #: 不可达原因（typed 摘要，不隐瞒）
    unreachable_reason: Optional[str] = None
    legs: List[TemporalRouteLeg] = Field(default_factory=list)
    total_time_s: float = Field(default=0.0, ge=0.0)
    total_walk_s: float = Field(default=0.0, ge=0.0)
    total_transit_s: float = Field(default=0.0, ge=0.0)
    total_road_s: float = Field(default=0.0, ge=0.0)
    total_wait_s: float = Field(default=0.0, ge=0.0)
    transfers: int = Field(default=0, ge=0)
    path_edge_ids: List[str] = Field(default_factory=list)
    #: 装配后的 LineString（调用方可再降采样；None = 未装配/不可达）
    geometry: Optional[dict] = None
    geometry_vertices_total: int = 0
    warnings: List[str] = Field(default_factory=list)

    def bounded_summary(self) -> dict:
        """进 LLM 上下文的有界摘要（几何与长边链不进）。"""
        return {
            "origin_id": self.origin_id,
            "destination_id": self.destination_id,
            "departure_s": self.departure_s,
            "arrival_s": self.arrival_s,
            "reachable": self.reachable,
            "unreachable_reason": self.unreachable_reason,
            "leg_count": len(self.legs),
            "legs": [
                {
                    "leg_type": leg.leg_type,
                    "from_id": leg.from_id,
                    "to_id": leg.to_id,
                    "enter_s": leg.enter_s,
                    "exit_s": leg.exit_s,
                    "travel_time_s": leg.travel_time_s,
                    "wait_s": leg.wait_s,
                    "trip_id": leg.trip_id,
                    "route_id": leg.route_id,
                }
                for leg in self.legs
            ],
            "total_time_s": self.total_time_s,
            "total_walk_s": self.total_walk_s,
            "total_transit_s": self.total_transit_s,
            "total_road_s": self.total_road_s,
            "total_wait_s": self.total_wait_s,
            "transfers": self.transfers,
            "geometry_vertices_total": self.geometry_vertices_total,
            "warnings": list(self.warnings),
        }


class WindowMetrics(BaseModel):
    """单个 departure window 的可达性/供需聚合。

    指标分离纪律：coverage（服务覆盖，开放且容量>0）、opportunity
    （可达设施数，不看开放/容量）、facility_pressure（被达需求权重 /
    窗口容量，informational —— 不是容量分配结果）三组字段互不代入。
    """

    model_config = ConfigDict(extra="ignore")

    label: str
    departure_s: int
    cutoff_minutes: float
    mode: str
    total_demand: float
    served_demand: float
    unserved_demand: float
    coverage_percentage: Optional[float] = None
    served_demand_count: int = 0
    #: 服务旅行时间统计（仅被服务样本；样本数显式，不足不下结论）
    mean_travel_min: Optional[float] = None
    median_travel_min: Optional[float] = None
    travel_sample_count: int = 0
    #: 可达机会（地理口径，不看开放/容量）
    mean_opportunity: float = 0.0
    #: 供给压力（informational；capacity=0（不开放）时 pressure=None）
    facility_pressure: List[dict] = Field(default_factory=list)
    #: 分组覆盖差异（只输出数字，不自动生成公平性判语）
    zone_metrics: List[dict] = Field(default_factory=list)


class TemporalAccessibilityResult(BaseModel):
    """多窗口时段可达性/供需结果。"""

    model_config = ConfigDict(extra="ignore")

    analysis_id: str
    service_date: str
    timezone: str
    windows: List[WindowMetrics] = Field(default_factory=list)
    per_demand: List[dict] = Field(default_factory=list)
    demand_count: int = 0
    facility_count: int = 0
    reachable_pair_count: int = 0
    unreachable_pair_count: int = 0
    warnings: List[str] = Field(default_factory=list)
    algorithm_version: str = Field(default="temporal-net-v1")

    def bounded_summary(self) -> dict:
        """进 LLM 上下文的有界摘要（per_demand 明细不进）。"""
        return {
            "analysis_id": self.analysis_id,
            "service_date": self.service_date,
            "timezone": self.timezone,
            "demand_count": self.demand_count,
            "facility_count": self.facility_count,
            "reachable_pair_count": self.reachable_pair_count,
            "unreachable_pair_count": self.unreachable_pair_count,
            "windows": [w.model_dump() for w in self.windows],
            "per_demand_row_count": len(self.per_demand),
            "warnings": list(self.warnings),
        }
