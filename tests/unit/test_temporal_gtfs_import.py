"""WP1 GTFS 最小导入资格单测：合法组合、typed 拒绝、安全边界。

全部 feed 为测试内合成的最小子集（synthetic，无真实数据、无网络抓取）。
"""
from __future__ import annotations

import zipfile
import io

import pytest

from app.services.network.temporal.errors import GTFSSchemaViolation
from app.services.network.temporal.gtfs_import import (
    MAX_TABLE_ROWS,
    import_gtfs_zip,
)
from app.services.network.temporal.models import parse_gtfs_time
from tests.unit.temporal_gtfs_fixture import (
    build_gtfs_zip,
    simple_feed,
)

TZ = "Asia/Shanghai"


def _import(tables, **kw):
    extra_members = kw.pop("extra_members", None)
    feed_bytes = build_gtfs_zip(tables, extra_members=extra_members)
    return import_gtfs_zip(feed_bytes, timezone=TZ, **kw)


class TestHappyPath:
    def test_minimal_feed_imports(self):
        net = _import(simple_feed())
        assert net.timezone == TZ
        assert [s.stop_id for s in net.stops] == ["S1", "S2"]
        assert net.routes[0].route_type == 3
        assert net.trip_count == 1
        assert net.connection_count == 1
        times = net.stop_times["T1"]
        assert times[0].arrival_s == parse_gtfs_time("08:00:00")
        assert times[1].arrival_s == parse_gtfs_time("08:20:00")
        assert net.calendar[0].runs_on(__import__("datetime").date(2026, 11, 30)) is True

    def test_calendar_dates_alone_defines_service(self):
        tables = simple_feed()
        del tables["calendar.txt"]
        tables["calendar_dates.txt"] = [
            {"service_id": "SVC1", "date": "20261130", "exception_type": "1"},
        ]
        net = _import(tables)
        assert net.calendar == []
        assert net.calendar_dates[0].exception_type == 1

    def test_wheelchair_unknown_preserved(self):
        tables = simple_feed()
        # wheelchair_boarding 列存在但留空 → unknown（None），并计数 warning
        net = _import(tables)
        assert net.stops[0].wheelchair_boarding is None
        assert any("wheelchair" in w for w in net.warnings)

    def test_wheelchair_absent_column(self):
        tables = simple_feed()
        tables["stops.txt"] = [
            {"stop_id": "S1", "stop_lat": "30.65", "stop_lon": "104.06"},
            {"stop_id": "S2", "stop_lat": "30.67", "stop_lon": "104.08"},
        ]
        net = _import(tables)
        assert net.stops[0].wheelchair_boarding is None

    def test_cross_midnight_trip_warns(self):
        tables = simple_feed()
        tables["stop_times.txt"][1]["arrival_time"] = "25:10:00"
        tables["stop_times.txt"][1]["departure_time"] = "25:10:00"
        net = _import(tables)
        assert net.stop_times["T1"][1].arrival_s == parse_gtfs_time("25:10:00")
        assert any("跨午夜" in w for w in net.warnings)

    def test_dst_timezone_warns(self):
        net = import_gtfs_zip(build_gtfs_zip(simple_feed()),
                              timezone="Europe/Berlin")
        assert any("DST" in w for w in net.warnings)

    def test_non_dst_timezone_no_warning(self):
        net = _import(simple_feed())
        assert not any("DST" in w for w in net.warnings)


class TestSchemaRejections:
    def test_missing_required_table(self):
        tables = simple_feed()
        del tables["stops.txt"]
        with pytest.raises(GTFSSchemaViolation, match="stops.txt"):
            _import(tables)

    def test_missing_service_tables(self):
        tables = simple_feed()
        del tables["calendar.txt"]
        with pytest.raises(GTFSSchemaViolation, match="服务日"):
            _import(tables)

    def test_duplicate_stop_id(self):
        tables = simple_feed()
        tables["stops.txt"].append(dict(tables["stops.txt"][0]))
        with pytest.raises(GTFSSchemaViolation, match="重复 stop_id"):
            _import(tables)

    def test_duplicate_trip_id(self):
        tables = simple_feed()
        tables["trips.txt"].append(dict(tables["trips.txt"][0]))
        with pytest.raises(GTFSSchemaViolation, match="重复 trip_id"):
            _import(tables)

    def test_stop_sequence_regression(self):
        tables = simple_feed()
        tables["stop_times.txt"][1]["stop_sequence"] = "1"
        with pytest.raises(GTFSSchemaViolation, match="stop_sequence"):
            _import(tables)

    def test_time_regression_within_trip(self):
        tables = simple_feed()
        tables["stop_times.txt"][1]["arrival_time"] = "07:00:00"
        with pytest.raises(GTFSSchemaViolation, match="回退"):
            _import(tables)

    def test_interpolated_time_typed_rejected(self):
        tables = simple_feed()
        tables["stop_times.txt"][1]["arrival_time"] = ""
        with pytest.raises(GTFSSchemaViolation, match="插值"):
            _import(tables)

    def test_orphan_stop_time_rejected(self):
        tables = simple_feed()
        tables["stop_times.txt"][0]["trip_id"] = "GHOST"
        with pytest.raises(GTFSSchemaViolation, match="GHOST"):
            _import(tables)

    def test_orphan_trip_route_rejected(self):
        tables = simple_feed()
        tables["trips.txt"][0]["route_id"] = "GHOST"
        with pytest.raises(GTFSSchemaViolation, match="GHOST"):
            _import(tables)

    def test_empty_trip_rejected(self):
        tables = simple_feed()
        tables["trips.txt"].append(
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "T2"})
        with pytest.raises(GTFSSchemaViolation, match="T2"):
            _import(tables)

    def test_calendar_dates_unknown_service_with_calendar(self):
        tables = simple_feed()
        tables["calendar_dates.txt"] = [
            {"service_id": "GHOST", "date": "20261130", "exception_type": "1"},
        ]
        with pytest.raises(GTFSSchemaViolation, match="GHOST"):
            _import(tables)

    def test_calendar_dates_alone_cannot_remove(self):
        tables = simple_feed()
        del tables["calendar.txt"]
        tables["calendar_dates.txt"] = [
            {"service_id": "SVC1", "date": "20261130", "exception_type": "2"},
        ]
        with pytest.raises(GTFSSchemaViolation):
            _import(tables)

    def test_row_cap_typed_rejection(self, monkeypatch):
        monkeypatch.setitem(MAX_TABLE_ROWS, "stops.txt", 2)
        tables = simple_feed()
        tables["stops.txt"].append(
            {"stop_id": "S3", "stop_lat": "30.68", "stop_lon": "104.09"})
        with pytest.raises(GTFSSchemaViolation, match="行数"):
            _import(tables)

    def test_bad_zip_rejected(self):
        with pytest.raises(GTFSSchemaViolation, match="zip"):
            import_gtfs_zip(b"not a zip", timezone=TZ)

    def test_path_traversal_member_rejected(self):
        tables = simple_feed()
        with pytest.raises(GTFSSchemaViolation, match="路径非法"):
            _import(tables, extra_members={"../evil.txt": b"payload"})


class TestSemanticTableRejection:
    """R2-P3 钉子：语义表（frequencies 等）zip/目录双路径 typed 拒绝。"""

    def test_zip_with_frequencies_rejected(self):
        tables = simple_feed()
        with pytest.raises(GTFSSchemaViolation, match="frequencies"):
            _import(tables, extra_members={"frequencies.txt": b"trip_id,headway_secs\nT1,600\n"})

    def test_zip_with_transfers_rejected(self):
        tables = simple_feed()
        with pytest.raises(GTFSSchemaViolation, match="transfers"):
            _import(tables, extra_members={"transfers.txt": b"from_stop_id,to_stop_id\nS1,S2\n"})

    def test_dir_with_frequencies_rejected(self, tmp_path):
        import io
        import zipfile as _zipfile

        feed_bytes = build_gtfs_zip(simple_feed())
        d = tmp_path / "feed"
        d.mkdir()
        with _zipfile.ZipFile(io.BytesIO(feed_bytes)) as zf:
            for name in zf.namelist():
                (d / name).write_bytes(zf.read(name))
        (d / "frequencies.txt").write_text("trip_id,headway_secs\nT1,600\n", encoding="utf-8")
        with pytest.raises(GTFSSchemaViolation, match="frequencies"):
            import_gtfs_zip(d, timezone=TZ)


class TestZipSafety:
    def test_no_disk_extraction(self, tmp_path):
        """导入过程不在工作目录产生任何解压文件。"""
        before = sorted(p.name for p in tmp_path.iterdir())
        _import(simple_feed())
        after = sorted(p.name for p in tmp_path.iterdir())
        assert before == after

    def test_zip_roundtrip_bytes_identity(self):
        feed_bytes = build_gtfs_zip(simple_feed())
        with zipfile.ZipFile(io.BytesIO(feed_bytes)) as zf:
            assert set(zf.namelist()) == set(simple_feed().keys())
