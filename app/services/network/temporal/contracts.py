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
