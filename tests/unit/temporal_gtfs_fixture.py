"""合成 GTFS zip 构造器（测试共享；显式 synthetic，无真实许可数据）。

用法::

    feed = build_gtfs_zip({
        "stops.txt": [{"stop_id": "S1", "stop_lat": "30.0", "stop_lon": "104.0"}, ...],
        ...
    })
    network = import_gtfs_zip(feed, timezone="Asia/Shanghai")
"""
from __future__ import annotations

import csv
import io
import zipfile
from typing import Dict, Iterable, List, Optional

#: 每表完整标准表头（按最小支持子集 + 常用可选列）
HEADERS: Dict[str, List[str]] = {
    "stops.txt": ["stop_id", "stop_name", "stop_lat", "stop_lon",
                  "location_type", "parent_station", "wheelchair_boarding"],
    "routes.txt": ["route_id", "route_short_name", "route_long_name", "route_type"],
    "trips.txt": ["route_id", "service_id", "trip_id", "direction_id", "trip_headsign"],
    "stop_times.txt": ["trip_id", "arrival_time", "departure_time",
                       "stop_id", "stop_sequence", "timepoint"],
    "calendar.txt": ["service_id", "start_date", "end_date",
                     "monday", "tuesday", "wednesday", "thursday",
                     "friday", "saturday", "sunday"],
    "calendar_dates.txt": ["service_id", "date", "exception_type"],
}


def build_gtfs_zip(
    tables: Dict[str, List[Dict[str, str]]],
    *,
    extra_members: Optional[Dict[str, bytes]] = None,
) -> bytes:
    """把 {表名: [行 dict]} 打包成 GTFS zip 字节。

    行里未提供的列留空字符串；缺失整表（键不存在）即构造缺表 feed。
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, rows in tables.items():
            header = HEADERS.get(name)
            if header is None:
                # 非标准表：表头取首行键
                header = list(rows[0].keys()) if rows else ["col"]
            sio = io.StringIO()
            writer = csv.DictWriter(sio, fieldnames=header, extrasaction="ignore")
            writer.writeheader()
            for row in rows:
                writer.writerow({**{col: "" for col in header}, **row})
            zf.writestr(name, sio.getvalue().encode("utf-8"))
        for name, payload in (extra_members or {}).items():
            zf.writestr(name, payload)
    return buf.getvalue()


def weekday_calendar_rows(
    service_id: str = "SVC1",
    start: str = "20260105",
    end: str = "20261231",
    days: Iterable[str] = ("monday", "tuesday", "wednesday", "thursday", "friday"),
) -> List[Dict[str, str]]:
    row = {d: "" for d in HEADERS["calendar.txt"]}
    row.update({"service_id": service_id, "start_date": start, "end_date": end})
    for d in days:
        row[d] = "1"
    return [row]


def simple_feed() -> Dict[str, List[Dict[str, str]]]:
    """两站一线一班的最小合法 feed（周一运行，8:00 发车）。"""
    return {
        "stops.txt": [
            {"stop_id": "S1", "stop_name": "学校", "stop_lat": "30.6500", "stop_lon": "104.0600"},
            {"stop_id": "S2", "stop_name": "医院", "stop_lat": "30.6700", "stop_lon": "104.0800"},
        ],
        "routes.txt": [
            {"route_id": "R1", "route_short_name": "1路", "route_long_name": "学校-医院", "route_type": "3"},
        ],
        "trips.txt": [
            {"route_id": "R1", "service_id": "SVC1", "trip_id": "T1", "direction_id": "0"},
        ],
        "stop_times.txt": [
            {"trip_id": "T1", "arrival_time": "08:00:00", "departure_time": "08:00:00",
             "stop_id": "S1", "stop_sequence": "1", "timepoint": "1"},
            {"trip_id": "T1", "arrival_time": "08:20:00", "departure_time": "08:20:00",
             "stop_id": "S2", "stop_sequence": "2", "timepoint": "1"},
        ],
        "calendar.txt": weekday_calendar_rows(),
    }
