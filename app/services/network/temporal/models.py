"""时变网络域模型（GOAL-20261129-03 WP1 冻结契约）。

时间口径（全子包统一）：

- **钟面秒代数**：一切时刻表比较使用「服务日本地钟面秒」——自服务日
  当地午夜起算的整数秒，``>= 86400`` 表示跨入次日钟面（GTFS 25:xx 即
  90000 秒）。跨午夜 trip 天然落在此轴上，无需 UTC 折算。
- **时区显式**：每个时刻表必须声明 IANA 时区；DST 转换日由
  ``ServiceDayResolver`` 显式标注（warning），代数本身不隐式吸收。
- **道路边成本显式 FIFO**：分时成本只接受两种可证明 FIFO 的参数化
  （分段常速窗口 / 分段线性 travel-time 控制点），non-FIFO 输入在
  构造期 typed 拒绝（``NonFIFOTravelTime``），求解层不做二次猜测。
- **冻结内容**：网络/站点/班次/服务日、时区、边 ID 与方向、速度/
  通行窗口、等待/换乘规则、设施开放区间与容量、需求时段、图版本与
  来源许可（``TemporalNetworkSpec.source_license`` 必填，合成数据显式
  标 ``synthetic``）。

与静态层的关系：本模块只新增契约，不修改 ``app/services/network/
models.py`` 既有模型；静态 ``TravelProfile`` / ``NetworkDataset`` 语义
保持不变。
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from zoneinfo import ZoneInfo

from app.services.network.temporal.errors import (
    GTFSSchemaViolation,
    NonFIFOTravelTime,
    TimeWindowInvalid,
)

#: 一天的钟面秒数；>= 此值的时刻表时刻表示跨入次日（GTFS 25:xx）。
SECONDS_PER_DAY = 86400

#: GTFS 时刻上限（48:00:00）：防手滑把日期串成时刻；超出即 schema 违例。
MAX_GTFS_TIME_S = 48 * 3600

#: IANA 时区名合法性与 ZoneInfo 加载在此统一；加载失败视为 schema 违例。
WEEKDAY_KEYS: Tuple[str, ...] = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)


def parse_gtfs_time(raw: str) -> int:
    """解析 GTFS ``HH:MM:SS``（小时可为 2 位以上，25:43 → 92590 秒）。

    Raises:
        GTFSSchemaViolation: 格式非法、负值或超出 48:00:00 上限。
    """
    if not isinstance(raw, str):
        raise GTFSSchemaViolation(f"GTFS 时刻必须是字符串，得到 {type(raw).__name__}: {raw!r}")
    parts = raw.strip().split(":")
    if len(parts) != 3:
        raise GTFSSchemaViolation(
            f"GTFS 时刻必须是 HH:MM:SS 三段格式，得到 {raw!r}",
            guidance=("补全 arrival_time/departure_time 列或剔除该行",),
        )
    try:
        hours = int(parts[0])
        minutes = int(parts[1])
        seconds = int(parts[2])
    except ValueError as exc:
        raise GTFSSchemaViolation(f"GTFS 时刻含非数字段: {raw!r}") from exc
    if hours < 0 or not (0 <= minutes <= 59) or not (0 <= seconds <= 59):
        raise GTFSSchemaViolation(f"GTFS 时刻字段越界: {raw!r}")
    total = hours * 3600 + minutes * 60 + seconds
    if total > MAX_GTFS_TIME_S:
        raise GTFSSchemaViolation(
            f"GTFS 时刻 {raw!r} 超出 48:00:00 上限（疑似把日期写进时刻列）"
        )
    return total


def format_gtfs_time(total_seconds: int) -> str:
    """把钟面秒格式化回 GTFS ``HH:MM:SS``（>=86400 输出 25:xx 形式）。"""
    if total_seconds < 0:
        raise ValueError(f"钟面秒不能为负: {total_seconds}")
    hours, rem = divmod(int(total_seconds), 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _validate_timezone(name: str) -> str:
    try:
        ZoneInfo(name)
    except Exception as exc:  # noqa: BLE001 — ZoneInfoError 族统一转 schema 违例
        raise GTFSSchemaViolation(f"未知 IANA 时区 {name!r}: {exc}") from exc
    return name


class TimezoneSpec(BaseModel):
    """时刻表/窗口共用的时间基准。"""

    model_config = ConfigDict(extra="ignore")

    timezone: str = Field(..., description="IANA 时区名，如 Asia/Shanghai")
    dst_note: str = Field(
        default="",
        description="服务日含 DST 转换时的显式标注（空 = 无转换或未探测）",
    )

    @model_validator(mode="after")
    def _check_zone(self) -> "TimezoneSpec":
        _validate_timezone(self.timezone)
        return self


class ServiceCalendar(BaseModel):
    """GTFS calendar.txt 一行：weekly 常规服务。"""

    model_config = ConfigDict(extra="ignore")

    service_id: str
    start_date: date
    end_date: date
    monday: bool = False
    tuesday: bool = False
    wednesday: bool = False
    thursday: bool = False
    friday: bool = False
    saturday: bool = False
    sunday: bool = False

    @model_validator(mode="after")
    def _check_range(self) -> "ServiceCalendar":
        if self.end_date < self.start_date:
            raise GTFSSchemaViolation(
                f"service_id={self.service_id} 的 calendar 结束日期早于开始日期"
                f"（{self.end_date} < {self.start_date}）"
            )
        return self

    def runs_on(self, day: date) -> bool:
        if not (self.start_date <= day <= self.end_date):
            return False
        flags = {
            0: self.monday,
            1: self.tuesday,
            2: self.wednesday,
            3: self.thursday,
            4: self.friday,
            5: self.saturday,
            6: self.sunday,
        }
        return bool(flags[day.weekday()])


class ServiceCalendarDate(BaseModel):
    """GTFS calendar_dates.txt 一行：按日加/减班。"""

    model_config = ConfigDict(extra="ignore")

    service_id: str
    date: date
    exception_type: int = Field(..., description="1 = 当日加开；2 = 当日停运")

    @model_validator(mode="after")
    def _check_type(self) -> "ServiceCalendarDate":
        if self.exception_type not in (1, 2):
            raise GTFSSchemaViolation(
                f"service_id={self.service_id} 的 calendar_dates exception_type "
                f"必须是 1（加开）或 2（停运），得到 {self.exception_type}"
            )
        return self


class TimetableStop(BaseModel):
    """GTFS stops.txt 一行（最小支持子集）。"""

    model_config = ConfigDict(extra="ignore")

    stop_id: str
    stop_name: str = ""
    stop_lat: float = Field(..., description="WGS84 纬度")
    stop_lon: float = Field(..., description="WGS84 经度")
    location_type: int = Field(default=0, description="0 = 停靠点；1 = 站")
    parent_station: Optional[str] = None
    wheelchair_boarding: Optional[int] = Field(
        default=None,
        description="0/1/2 为 GTFS 值；缺列或空值保持 None（unknown，不猜测）",
    )

    @model_validator(mode="after")
    def _check_coords(self) -> "TimetableStop":
        if not (-90.0 <= self.stop_lat <= 90.0):
            raise GTFSSchemaViolation(f"stop_id={self.stop_id} 纬度越界: {self.stop_lat}")
        if not (-180.0 <= self.stop_lon <= 180.0):
            raise GTFSSchemaViolation(f"stop_id={self.stop_id} 经度越界: {self.stop_lon}")
        if self.wheelchair_boarding is not None and self.wheelchair_boarding not in (0, 1, 2):
            raise GTFSSchemaViolation(
                f"stop_id={self.stop_id} wheelchair_boarding 非法: "
                f"{self.wheelchair_boarding}（合法 0/1/2；缺列请保持空，导入层记 unknown）"
            )
        return self


class TimetableRoute(BaseModel):
    """GTFS routes.txt 一行（最小支持子集）。"""

    model_config = ConfigDict(extra="ignore")

    route_id: str
    route_short_name: str = ""
    route_long_name: str = ""
    route_type: int = Field(..., description="GTFS route_type：0 电车 1 地铁 2 城铁 3 公交 …")


class TimetableTrip(BaseModel):
    """GTFS trips.txt 一行（最小支持子集）。"""

    model_config = ConfigDict(extra="ignore")

    trip_id: str
    route_id: str
    service_id: str
    direction_id: Optional[int] = Field(default=None, description="0/1；缺列保持 None")
    trip_headsign: str = ""

    @model_validator(mode="after")
    def _check_direction(self) -> "TimetableTrip":
        if self.direction_id is not None and self.direction_id not in (0, 1):
            raise GTFSSchemaViolation(
                f"trip_id={self.trip_id} direction_id 非法: {self.direction_id}"
            )
        return self


class StopTime(BaseModel):
    """GTFS stop_times.txt 一行（最小支持子集）。

    最小支持子集**不**含插值时刻（空白 arrival/departure + timepoint=0）：
    该行是合法 GTFS 但超出本实现的可证明范围，导入层 typed 拒绝并给出
    guidance，不做插值填充（插值会把等待时间静默吞掉）。
    """

    model_config = ConfigDict(extra="ignore")

    trip_id: str
    stop_id: str
    stop_sequence: int = Field(..., ge=0)
    arrival_s: int = Field(..., ge=0, description="钟面秒，可 >= 86400（25:xx）")
    departure_s: int = Field(..., ge=0, description="钟面秒，可 >= 86400（25:xx）")
    timepoint: bool = Field(default=True)

    @model_validator(mode="after")
    def _check_order(self) -> "StopTime":
        if self.departure_s < self.arrival_s:
            raise GTFSSchemaViolation(
                f"trip_id={self.trip_id} stop_sequence={self.stop_sequence} 的 "
                f"departure 早于 arrival（{format_gtfs_time(self.departure_s)} < "
                f"{format_gtfs_time(self.arrival_s)}）"
            )
        if self.arrival_s > MAX_GTFS_TIME_S or self.departure_s > MAX_GTFS_TIME_S:
            raise GTFSSchemaViolation(
                f"trip_id={self.trip_id} 时刻超出 48:00:00 上限"
            )
        return self


class SpeedWindow(BaseModel):
    """分段常速窗口：``[start_s, end_s)`` 内该边以 ``speed_kmh`` 通行。

    ``speed_kmh == 0`` 表示**封闭窗口**：入口等待至窗口结束再通行
    （FIFO-with-waiting 语义，可证明单调）；除此之外必须 > 0。
    """

    model_config = ConfigDict(extra="ignore")

    start_s: int = Field(..., ge=0, description="当日钟面秒（含）")
    end_s: int = Field(..., gt=0, le=SECONDS_PER_DAY, description="当日钟面秒（不含）")
    speed_kmh: float = Field(..., ge=0.0)

    @model_validator(mode="after")
    def _check_bounds(self) -> "SpeedWindow":
        if self.start_s >= self.end_s:
            raise TimeWindowInvalid(
                f"速度窗口边界倒置: [{self.start_s}, {self.end_s})",
                guidance=("窗口按当日钟面秒表达，start 必须严格小于 end",),
            )
        return self


class EdgeTimeProfile(BaseModel):
    """单条道路边的分时速度窗口（当日循环，逐日复用）。

    覆盖缺口回落到显式声明的 ``fallback_speed_kmh``（不猜测、不默认
    全天 40 km/h）；窗口互不重叠且按 start 升序。
    """

    model_config = ConfigDict(extra="ignore")

    edge_id: str
    windows: List[SpeedWindow] = Field(default_factory=list)
    fallback_speed_kmh: float = Field(..., gt=0.0, description="窗口未覆盖时段的速度")

    @model_validator(mode="after")
    def _check_no_overlap(self) -> "EdgeTimeProfile":
        ordered = sorted(self.windows, key=lambda w: (w.start_s, w.end_s))
        for prev, cur in zip(ordered, ordered[1:]):
            if cur.start_s < prev.end_s:
                raise TimeWindowInvalid(
                    f"edge_id={self.edge_id} 速度窗口重叠: "
                    f"[{prev.start_s},{prev.end_s}) 与 [{cur.start_s},{cur.end_s})"
                )
        self.windows = ordered
        return self

    def speed_at(self, second_of_day: int) -> float:
        """窗口命中速度；未覆盖时段回落 fallback；``0`` 表示封闭。"""
        sec = second_of_day % SECONDS_PER_DAY
        for w in self.windows:
            if w.start_s <= sec < w.end_s:
                return w.speed_kmh
        return self.fallback_speed_kmh


class PiecewiseLinearTravelTime(BaseModel):
    """显式分段线性 travel-time 函数 τ(t)（当日循环）。

    FIFO 资格在构造期证明：每个分段上 arrival 斜率 1 + dτ/dt >= 0
    （否则存在早出发晚到），控制点必须覆盖 [0, 86400] 全日。
    """

    model_config = ConfigDict(extra="ignore")

    edge_id: str
    #: 控制点 (departure_s, travel_time_s)；departure 必须从 0 起、到 86400 止。
    points: List[Tuple[int, float]] = Field(..., min_length=2)

    @model_validator(mode="after")
    def _check_fifo(self) -> "PiecewiseLinearTravelTime":
        pts = self.points
        if pts[0][0] != 0 or pts[-1][0] != SECONDS_PER_DAY:
            raise NonFIFOTravelTime(
                f"edge_id={self.edge_id} 的 τ(t) 控制点必须覆盖 [0, 86400] 全日"
                f"（首点 {pts[0][0]}，末点 {pts[-1][0]}）"
            )
        for tau in (p[1] for p in pts):
            if tau < 0:
                raise NonFIFOTravelTime(
                    f"edge_id={self.edge_id} 出现负 travel-time {tau}"
                )
        for (t1, tau1), (t2, tau2) in zip(pts, pts[1:]):
            if t2 <= t1:
                raise NonFIFOTravelTime(
                    f"edge_id={self.edge_id} 控制点时间戳必须严格递增"
                    f"（{t1} -> {t2}）"
                )
            slope = (tau2 - tau1) / (t2 - t1)
            if slope < -1.0:
                raise NonFIFOTravelTime(
                    f"edge_id={self.edge_id} 分段 [{t1},{t2}] 斜率 {slope:.4f} < -1 "
                    f"违反 FIFO（早出发者会被晚出发者超越）",
                    guidance=(
                        "τ(t) 分段线性需满足每个分段 1 + dτ/dt >= 0",
                        "或改用分段常速窗口参数化（求解层以入口等待包络 FIFO 化）",
                    ),
                )
        # R1-P1 同根项：当日循环绕回处的单调性（τ(86400) <= τ(0)），
        # 否则日尾出发者会晚于次日 0 点出发者到达（跨午夜 FIFO 破坏）
        if pts[-1][1] > pts[0][1]:
            raise NonFIFOTravelTime(
                f"edge_id={self.edge_id} 绕回违反 FIFO：τ(86400)={pts[-1][1]} "
                f"> τ(0)={pts[0][1]}（日尾出发会被次日绕回出发者超越）"
            )
        return self

    def travel_time_at(self, second_of_day: float) -> float:
        """线性插值 τ(t)；入参为当日钟面秒（可为小数）。"""
        t = float(second_of_day) % SECONDS_PER_DAY
        pts = self.points
        if t <= pts[0][0]:
            return float(pts[0][1])
        for (t1, tau1), (t2, tau2) in zip(pts, pts[1:]):
            if t1 <= t <= t2:
                if t2 == t1:
                    return float(tau2)
                ratio = (t - t1) / (t2 - t1)
                return float(tau1 + ratio * (tau2 - tau1))
        return float(pts[-1][1])


class TransitTransferPolicy(BaseModel):
    """换乘/等待规则（资格契约；约束在求解层逐条执行）。"""

    model_config = ConfigDict(extra="ignore")

    min_transfer_time_s: int = Field(
        default=0, ge=0, description="同站换乘的最短留候（ GTFS transfers 最小支持）"
    )
    max_transfer_time_s: Optional[int] = Field(
        default=None, ge=0, description="步行换乘的最长接驳时长（秒）；None = 不限"
    )
    max_transfers: Optional[int] = Field(
        default=None, ge=0, description="最大换乘次数；None = 不限（求解层仍受扫描界限制）"
    )
    max_walk_access_m: Optional[float] = Field(
        default=None, gt=0.0, description="起点/终点步行接驳半径（米）；None = 不限"
    )


class TemporalFacilityHours(BaseModel):
    """设施分日开放区间与容量（服务公平性/供给时段的资格契约）。

    ``close_s <= open_s`` 表示跨午夜（如 22:00–06:00）；容量按区间声明，
    与可达机会指标分离使用（WP3 裁决：容量 ≠ 可达设施数）。
    """

    model_config = ConfigDict(extra="ignore")

    facility_id: str
    #: 按 ISO 周几（0=周一）给出区间列表；缺某日 = 当日不开放（显式语义）。
    intervals: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="[{day_of_week, open_s, close_s, capacity}]",
    )

    @model_validator(mode="after")
    def _check_intervals(self) -> "TemporalFacilityHours":
        for iv in self.intervals:
            day = iv.get("day_of_week")
            open_s = iv.get("open_s")
            close_s = iv.get("close_s")
            capacity = iv.get("capacity", 1.0)
            if day not in (0, 1, 2, 3, 4, 5, 6):
                raise TimeWindowInvalid(
                    f"facility_id={self.facility_id} 的 day_of_week 非法: {day!r}（ISO 0–6）"
                )
            if not isinstance(open_s, int) or not isinstance(close_s, int):
                raise TimeWindowInvalid(
                    f"facility_id={self.facility_id} 开放区间必须是整数钟面秒"
                )
            if not (0 <= open_s < SECONDS_PER_DAY and 0 < close_s <= SECONDS_PER_DAY):
                raise TimeWindowInvalid(
                    f"facility_id={self.facility_id} 开放区间越界: "
                    f"[{open_s}, {close_s})"
                )
            if float(capacity) < 0:
                raise TimeWindowInvalid(
                    f"facility_id={self.facility_id} 容量不能为负: {capacity}"
                )
        return self

    def capacity_at(self, day: date, second_of_day: int) -> float:
        """查询某日某钟面秒的开放容量；不开放返回 0.0。"""
        sec = second_of_day % SECONDS_PER_DAY
        for iv in self.intervals:
            if iv.get("day_of_week") != day.weekday():
                continue
            open_s, close_s = int(iv["open_s"]), int(iv["close_s"])
            if close_s <= open_s:  # 跨午夜：[open, 86400) ∪ [0, close)
                in_window = sec >= open_s or sec < close_s
            else:
                in_window = open_s <= sec < close_s
            if in_window:
                return float(iv.get("capacity", 1.0))
        return 0.0


class TemporalDemandPeriod(BaseModel):
    """需求点按时段的权重（如早高峰人口权重 ≠ 深夜权重）。"""

    model_config = ConfigDict(extra="ignore")

    demand_id: str
    periods: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="[{start_s, end_s, weight}]；未覆盖时段权重 0（显式语义）",
    )

    @model_validator(mode="after")
    def _check_periods(self) -> "TemporalDemandPeriod":
        ordered = sorted(self.periods, key=lambda p: (p.get("start_s", 0), p.get("end_s", 0)))
        for p in ordered:
            start_s, end_s = p.get("start_s"), p.get("end_s")
            if not isinstance(start_s, int) or not isinstance(end_s, int):
                raise TimeWindowInvalid(
                    f"demand_id={self.demand_id} 需求时段边界必须是整数钟面秒"
                )
            if not (0 <= start_s < end_s <= SECONDS_PER_DAY):
                raise TimeWindowInvalid(
                    f"demand_id={self.demand_id} 需求时段非法: [{start_s}, {end_s})"
                )
            if float(p.get("weight", 0.0)) < 0:
                raise TimeWindowInvalid(
                    f"demand_id={self.demand_id} 需求权重不能为负"
                )
        for prev, cur in zip(ordered, ordered[1:]):
            if cur["start_s"] < prev["end_s"]:
                raise TimeWindowInvalid(
                    f"demand_id={self.demand_id} 需求时段重叠: "
                    f"[{prev['start_s']},{prev['end_s']}) 与 [{cur['start_s']},{cur['end_s']})"
                )
        self.periods = ordered
        return self

    def weight_at(self, second_of_day: int) -> float:
        sec = second_of_day % SECONDS_PER_DAY
        for p in self.periods:
            if int(p["start_s"]) <= sec < int(p["end_s"]):
                return float(p.get("weight", 0.0))
        return 0.0


class TemporalNetworkSpec(BaseModel):
    """时变分析输入的冻结总契约（WP1 交付物）。

    ``source_license`` 必填：合成数据显式 ``synthetic``，公开数据带版本
    与许可字符串；无许可来源的观测数据在此被资格层拒绝。
    """

    model_config = ConfigDict(extra="ignore")

    spec_id: str = Field(..., description="本契约实例的稳定标识")
    timezone: str = Field(..., description="IANA 时区")
    #: 底图网络：ref + 版本 + 许可（复用静态 graph_builder 的输入语义）
    network_ref: str
    network_version: str = ""
    network_license: str = Field(default="synthetic")
    #: 时刻表版本与许可（无时刻表的纯道路时变可为空串）
    timetable_version: str = ""
    timetable_license: str = ""
    source_license: str = Field(
        ...,
        description="汇总来源许可声明（必填；synthetic 显式标注）",
    )
    road_profiles: List[EdgeTimeProfile] = Field(default_factory=list)
    road_travel_time_curves: List[PiecewiseLinearTravelTime] = Field(default_factory=list)
    facility_hours: List[TemporalFacilityHours] = Field(default_factory=list)
    demand_periods: List[TemporalDemandPeriod] = Field(default_factory=list)
    transfer_policy: TransitTransferPolicy = Field(default_factory=TransitTransferPolicy)
    #: 生成时间网络时的静态图指纹（与 graph_builder fingerprint 同源语义）
    graph_fingerprint: str = ""
    algorithm_version: str = Field(default="temporal-net-v1")
    notes: List[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_license_and_zone(self) -> "TemporalNetworkSpec":
        _validate_timezone(self.timezone)
        if not self.source_license:
            raise GTFSSchemaViolation(
                "TemporalNetworkSpec.source_license 必填（合成数据填 'synthetic'）"
            )
        edge_ids = [p.edge_id for p in self.road_profiles]
        curve_ids = [c.edge_id for c in self.road_travel_time_curves]
        dup = {x for x in edge_ids + curve_ids if (edge_ids + curve_ids).count(x) > 1}
        if dup:
            raise TimeWindowInvalid(
                f"同一条边不能同时声明多种分时成本参数化: {sorted(dup)[:5]}"
            )
        return self


class TemporalScheduleNetwork(BaseModel):
    """GTFS 最小导入的解析结果（时刻表侧冻结数据）。

    ``warnings`` 承载诚实标注（DST 转换日、wheelchair unknown 计数、
    跨午夜班次计数等），绝不静默。
    """

    model_config = ConfigDict(extra="ignore")

    timezone: str
    stops: List[TimetableStop] = Field(default_factory=list)
    routes: List[TimetableRoute] = Field(default_factory=list)
    trips: List[TimetableTrip] = Field(default_factory=list)
    #: 按 trip_id 分组、stop_sequence 升序的 stop_times
    stop_times: Dict[str, List[StopTime]] = Field(default_factory=dict)
    calendar: List[ServiceCalendar] = Field(default_factory=list)
    calendar_dates: List[ServiceCalendarDate] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    source: str = Field(default="synthetic", description="数据来源描述（合成/文件名）")

    @property
    def trip_count(self) -> int:
        return len(self.trips)

    @property
    def connection_count(self) -> int:
        return sum(max(0, len(v) - 1) for v in self.stop_times.values())
