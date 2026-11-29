"""Time-dependent network analysis (GOAL-20261129-03).

出发时间/服务时间决定网络通达性的时变层：时刻表（GTFS 最小支持）、
分时道路成本（piecewise FIFO travel-time）、精确 earliest-arrival 求解
（time-dependent Dijkstra + CSA）、分时可达性与供需。

时间口径（全子包统一，见 models.py 模块 docstring）：
- 一切时刻表代数使用「服务日本地钟面秒」（自当地午夜起算，可 >= 86400
  表达 GTFS 25:xx 跨午夜班次）；时区显式声明，内部不与 UTC 混算。
- 道路边成本是显式声明并经 FIFO 校验的分时函数；non-FIFO 输入被
  typed 拒绝（TemporalNetworkQualificationError 族），绝不静默近似。
"""
from app.services.network.temporal.errors import (
    GTFS_SCHEMA_VIOLATION,
    NON_FIFO_TRAVEL_TIME,
    TIME_WINDOW_INVALID,
    TemporalNetworkQualificationError,
)
from app.services.network.temporal.models import (
    EdgeTimeProfile,
    PiecewiseLinearTravelTime,
    SpeedWindow,
    TemporalDemandPeriod,
    TemporalFacilityHours,
    TemporalNetworkSpec,
    TemporalScheduleNetwork,
    TimetableRoute,
    TimetableStop,
    TimetableTrip,
    StopTime,
    ServiceCalendar,
    ServiceCalendarDate,
    TransitTransferPolicy,
    parse_gtfs_time,
    format_gtfs_time,
)
from app.services.network.temporal.gtfs_import import import_gtfs_zip

__all__ = [
    "GTFS_SCHEMA_VIOLATION",
    "NON_FIFO_TRAVEL_TIME",
    "TIME_WINDOW_INVALID",
    "TemporalNetworkQualificationError",
    "EdgeTimeProfile",
    "PiecewiseLinearTravelTime",
    "SpeedWindow",
    "TemporalDemandPeriod",
    "TemporalFacilityHours",
    "TemporalNetworkSpec",
    "TemporalScheduleNetwork",
    "TimetableRoute",
    "TimetableStop",
    "TimetableTrip",
    "StopTime",
    "ServiceCalendar",
    "ServiceCalendarDate",
    "TransitTransferPolicy",
    "parse_gtfs_time",
    "format_gtfs_time",
    "import_gtfs_zip",
]
