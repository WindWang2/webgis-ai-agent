"""WP1 契约单测：时间口径、FIFO 资格、窗口/容量/需求时段模型。

oracle 口径均为手算（goal §6 WP3 同款纪律在 WP1 契约层先行落地）。
"""
from __future__ import annotations

import contextlib
from datetime import date

import pytest
from pydantic import ValidationError

from app.services.network.temporal.errors import (
    GTFSSchemaViolation,
    NonFIFOTravelTime,
    TimeWindowInvalid,
)


@contextlib.contextmanager
def expects_scientific(error_cls, match=None):
    """断言抛出的 ScientificError（pydantic validator 内抛出时被包装为
    ValidationError，原始实例保留在 ``ctx.error`` —— 这里统一解包）。

    yield 一个单元素列表，with 块正常结束后回填解包后的原始科学错误
    （contextmanager 只能单次 yield，不能在 throw() 之后二次 yield）——
    测试体随后对 ``unwrapped[0]`` 做显式类型断言。
    """
    unwrapped: list = []
    with pytest.raises(ValidationError) as exc_info:
        yield unwrapped
    err = exc_info.value.errors()[0]
    original = (err.get("ctx") or {}).get("error") or exc_info.value
    assert isinstance(original, error_cls), (
        f"expected {error_cls.__name__}, got {type(original).__name__}: {original!r}"
    )
    if match is not None:
        assert match in str(original), str(original)
    unwrapped.append(original)
from app.services.network.temporal.models import (
    SECONDS_PER_DAY,
    EdgeTimeProfile,
    PiecewiseLinearTravelTime,
    SpeedWindow,
    TemporalDemandPeriod,
    TemporalFacilityHours,
    TemporalNetworkSpec,
    StopTime,
    TransitTransferPolicy,
    format_gtfs_time,
    parse_gtfs_time,
)


class TestGtfsTime:
    def test_parse_plain_time(self):
        assert parse_gtfs_time("08:30:00") == 8 * 3600 + 30 * 60

    def test_parse_cross_midnight_25xx(self):
        # 手算: 25:43:10 = 25*3600 + 43*60 + 10 = 92590
        assert parse_gtfs_time("25:43:10") == 92_590

    def test_rejects_garbage(self):
        with pytest.raises(GTFSSchemaViolation):
            parse_gtfs_time("8am")
        with pytest.raises(GTFSSchemaViolation):
            parse_gtfs_time("08:30")

    def test_rejects_beyond_48h_cap(self):
        with pytest.raises(GTFSSchemaViolation):
            parse_gtfs_time("49:00:00")

    def test_rejects_out_of_range_fields(self):
        with pytest.raises(GTFSSchemaViolation):
            parse_gtfs_time("08:75:00")

    def test_format_roundtrip(self):
        assert format_gtfs_time(parse_gtfs_time("25:43:10")) == "25:43:10"
        assert format_gtfs_time(0) == "00:00:00"
        assert format_gtfs_time(SECONDS_PER_DAY) == "24:00:00"


class TestStopTimeContract:
    def test_departure_before_arrival_rejected(self):
        with expects_scientific(GTFSSchemaViolation) as unwrapped:
            StopTime(trip_id="T1", stop_id="S1", stop_sequence=1,
                     arrival_s=100, departure_s=50)

        assert isinstance(unwrapped[0], GTFSSchemaViolation)
    def test_cross_midnight_allowed(self):
        st = StopTime(trip_id="T1", stop_id="S1", stop_sequence=1,
                      arrival_s=92_590, departure_s=92_600)
        assert st.arrival_s == 92_590


class TestSpeedWindows:
    def test_window_bounds_inverted_rejected(self):
        with expects_scientific(TimeWindowInvalid) as unwrapped:
            SpeedWindow(start_s=7200, end_s=3600, speed_kmh=30.0)

        assert isinstance(unwrapped[0], TimeWindowInvalid)
    def test_negative_speed_rejected(self):
        with pytest.raises(ValidationError):
            SpeedWindow(start_s=0, end_s=3600, speed_kmh=-1.0)

    def test_profile_overlap_rejected(self):
        with expects_scientific(TimeWindowInvalid) as unwrapped:
            EdgeTimeProfile(
                edge_id="E1",
                fallback_speed_kmh=30.0,
                windows=[
                    SpeedWindow(start_s=0, end_s=7200, speed_kmh=40.0),
                    SpeedWindow(start_s=3600, end_s=10800, speed_kmh=20.0),
                ],
            )

        assert isinstance(unwrapped[0], TimeWindowInvalid)
    def test_speed_at_with_fallback(self):
        profile = EdgeTimeProfile(
            edge_id="E1",
            fallback_speed_kmh=30.0,
            windows=[SpeedWindow(start_s=0, end_s=7200, speed_kmh=60.0)],
        )
        assert profile.speed_at(0) == 60.0
        assert profile.speed_at(7199) == 60.0
        # 手算: 窗口外回落 fallback
        assert profile.speed_at(7200) == 30.0
        # 当日循环
        assert profile.speed_at(SECONDS_PER_DAY + 100) == 60.0

    def test_closed_window_reports_zero(self):
        profile = EdgeTimeProfile(
            edge_id="E1",
            fallback_speed_kmh=30.0,
            windows=[SpeedWindow(start_s=3600, end_s=7200, speed_kmh=0.0)],
        )
        assert profile.speed_at(3601) == 0.0
        assert profile.speed_at(0) == 30.0


class TestPiecewiseLinearFIFO:
    def test_valid_curve_passes(self):
        # 手算: τ 恒 600；绕回 τ(86400)=600 <= τ(0)=600 ✓；各段斜率 0 ≥ -1
        curve = PiecewiseLinearTravelTime(
            edge_id="E2",
            points=[(0, 600.0), (3600, 600.0), (SECONDS_PER_DAY, 600.0)],
        )
        assert curve.travel_time_at(0) == 600.0
        assert curve.travel_time_at(3600) == 600.0

    def test_travel_time_interpolation_hand_computed(self):
        # 手算: [0,3600] τ 从 1200 降到 600（斜率 -1/6 ≥ -1 ✓，绕回
        # τ(86400)=600 <= τ(0)=1200 ✓）；[3600,86400] 恒 600 → t=45000 → τ=600
        curve = PiecewiseLinearTravelTime(
            edge_id="E2",
            points=[(0, 1200.0), (3600, 600.0), (SECONDS_PER_DAY, 600.0)],
        )
        assert curve.travel_time_at(45_000) == pytest.approx(600.0)

    def test_violating_slope_rejected(self):
        # 手算: τ 从 600 在 600 秒内降到 0 → 斜率 -1.0 → 恰好非 FIFO 边界
        # 用 -1.5 的等价构造: τ(3600)=600 → τ(4000)=0, 斜率 = -600/400 = -1.5
        with expects_scientific(NonFIFOTravelTime) as unwrapped:
            PiecewiseLinearTravelTime(
                edge_id="E3",
                points=[(0, 600.0), (3600, 600.0), (4000, 0.0), (SECONDS_PER_DAY, 0.0)],
            )

        assert isinstance(unwrapped[0], NonFIFOTravelTime)
    def test_negative_tau_rejected(self):
        with expects_scientific(NonFIFOTravelTime) as unwrapped:
            PiecewiseLinearTravelTime(
                edge_id="E4",
                points=[(0, -5.0), (SECONDS_PER_DAY, 100.0)],
            )

        assert isinstance(unwrapped[0], NonFIFOTravelTime)
    def test_partial_day_coverage_rejected(self):
        with expects_scientific(NonFIFOTravelTime) as unwrapped:
            PiecewiseLinearTravelTime(
                edge_id="E5",
                points=[(0, 600.0), (40000, 600.0)],
            )

        assert isinstance(unwrapped[0], NonFIFOTravelTime)
    def test_day_wrap_interp(self):
        # 钟面秒 > 86400 时按当日循环取模
        curve = PiecewiseLinearTravelTime(
            edge_id="E6",
            points=[(0, 100.0), (SECONDS_PER_DAY, 100.0)],
        )
        assert curve.travel_time_at(SECONDS_PER_DAY + 123) == 100.0


class TestFacilityHours:
    def test_capacity_across_midnight(self):
        # 22:00–06:00 跨午夜营业，容量 8
        hours = TemporalFacilityHours(
            facility_id="F1",
            intervals=[{"day_of_week": 0, "open_s": 22 * 3600, "close_s": 6 * 3600, "capacity": 8}],
        )
        monday = date(2026, 11, 30)  # ISO 周一
        assert hours.capacity_at(monday, 23 * 3600) == 8.0
        assert hours.capacity_at(monday, 5 * 3600) == 8.0
        assert hours.capacity_at(monday, 12 * 3600) == 0.0
        # 手算: 周二 05:00 仍属周一晚间跨午夜段? 否 —— 区间绑定周一，
        # 周二 05:00 不在任何区间 → 0（显式语义，不猜测延续）
        tuesday = date(2026, 12, 1)
        assert hours.capacity_at(tuesday, 5 * 3600) == 0.0

    def test_invalid_day_rejected(self):
        with expects_scientific(TimeWindowInvalid) as unwrapped:
            TemporalFacilityHours(
                facility_id="F2",
                intervals=[{"day_of_week": 7, "open_s": 0, "close_s": 3600}],
            )

        assert isinstance(unwrapped[0], TimeWindowInvalid)
    def test_cross_midnight_interval_is_legal(self):
        # close_s <= open_s 即跨午夜（22:00-06:00 形态）；不存在"倒置"
        # 表达 —— 跨午夜容量语义由 test_capacity_across_midnight 覆盖
        hours = TemporalFacilityHours(
            facility_id="F3",
            intervals=[{"day_of_week": 1, "open_s": 7200, "close_s": 3600}],
        )
        assert hours.capacity_at(date(2026, 12, 1), 3 * 3600) == 1.0


class TestDemandPeriods:
    def test_weight_by_period(self):
        demand = TemporalDemandPeriod(
            demand_id="D1",
            periods=[
                {"start_s": 7 * 3600, "end_s": 9 * 3600, "weight": 120.0},
                {"start_s": 17 * 3600, "end_s": 19 * 3600, "weight": 90.0},
            ],
        )
        assert demand.weight_at(8 * 3600) == 120.0
        assert demand.weight_at(18 * 3600) == 90.0
        assert demand.weight_at(12 * 3600) == 0.0

    def test_overlapping_periods_rejected(self):
        with expects_scientific(TimeWindowInvalid) as unwrapped:
            TemporalDemandPeriod(
                demand_id="D2",
                periods=[
                    {"start_s": 0, "end_s": 7200, "weight": 1.0},
                    {"start_s": 3600, "end_s": 10800, "weight": 1.0},
                ],
            )


        assert isinstance(unwrapped[0], TimeWindowInvalid)
class TestTemporalNetworkSpec:
    def _profile(self, edge_id="E1"):
        return EdgeTimeProfile(edge_id=edge_id, fallback_speed_kmh=30.0)

    def test_missing_license_rejected(self):
        with expects_scientific(GTFSSchemaViolation) as unwrapped:
            TemporalNetworkSpec(
                spec_id="SP1", timezone="Asia/Shanghai", network_ref="net:1",
                source_license="",
            )

        assert isinstance(unwrapped[0], GTFSSchemaViolation)
    def test_duplicate_edge_parametrization_rejected(self):
        with expects_scientific(TimeWindowInvalid) as unwrapped:
            TemporalNetworkSpec(
                spec_id="SP2", timezone="Asia/Shanghai", network_ref="net:1",
                source_license="synthetic",
                road_profiles=[self._profile("E1")],
                road_travel_time_curves=[PiecewiseLinearTravelTime(
                    edge_id="E1", points=[(0, 600.0), (SECONDS_PER_DAY, 600.0)])],
            )

        assert isinstance(unwrapped[0], TimeWindowInvalid)
    def test_unknown_timezone_rejected(self):
        with expects_scientific(GTFSSchemaViolation) as unwrapped:
            TemporalNetworkSpec(
                spec_id="SP3", timezone="Mars/Olympus", network_ref="net:1",
                source_license="synthetic",
            )

        assert isinstance(unwrapped[0], GTFSSchemaViolation)
    def test_valid_spec_defaults(self):
        spec = TemporalNetworkSpec(
            spec_id="SP4", timezone="Asia/Shanghai", network_ref="net:1",
            source_license="synthetic",
            road_profiles=[self._profile()],
        )
        assert spec.algorithm_version == "temporal-net-v1"
        assert isinstance(spec.transfer_policy, TransitTransferPolicy)
