"""GTFS 最小导入（WP1）：zip/目录 → 冻结的 ``TemporalScheduleNetwork``。

最小支持子集：``stops / routes / trips / stop_times / calendar /
calendar_dates`` 六表的合法组合。超出子集的**合法 GTFS 特性**（插值
时刻、frequencies.txt、路径服务日偏移等）按资格语义 **typed 拒绝**
并给出 guidance —— 不猜测、不插值、不把等待时间静默吞掉。

安全边界：
- 只读 zip 成员到内存，**从不解压到磁盘**（无路径穿越面）；
- zip 总字节与单成员解压字节上限、逐表行数上限，超限 typed 拒绝；
- CSV 用标准库 ``csv`` + ``utf-8-sig`` 解析，不执行任何表达式；
- 不做任何网络抓取（数据必须由调用方显式提供）。
"""
from __future__ import annotations

import csv
import io
import zipfile
from datetime import date
from pathlib import Path
from typing import BinaryIO, Dict, List, Optional, Tuple, Union

from app.services.network.temporal.errors import GTFSSchemaViolation
from app.services.network.temporal.models import (
    SECONDS_PER_DAY,
    ServiceCalendar,
    ServiceCalendarDate,
    StopTime,
    TemporalScheduleNetwork,
    TimetableRoute,
    TimetableStop,
    TimetableTrip,
    _validate_timezone,
    format_gtfs_time,
    parse_gtfs_time,
)

#: zip 压缩包字节上限（合成/规划级 feed 足够；防内存放大）
MAX_ZIP_BYTES = 64 * 1024 * 1024
#: 单成员解压字节上限（防 zip bomb）
MAX_MEMBER_BYTES = 128 * 1024 * 1024
#: 逐表行数上限（可 monkeypatch 收缩做测试）
MAX_TABLE_ROWS: Dict[str, int] = {
    "stops.txt": 100_000,
    "routes.txt": 20_000,
    "trips.txt": 200_000,
    "stop_times.txt": 1_000_000,
    "calendar.txt": 10_000,
    "calendar_dates.txt": 50_000,
}

REQUIRED_TABLES = ("stops.txt", "routes.txt", "trips.txt", "stop_times.txt")

REQUIRED_COLUMNS: Dict[str, Tuple[str, ...]] = {
    "stops.txt": ("stop_id", "stop_lat", "stop_lon"),
    "routes.txt": ("route_id", "route_type"),
    "trips.txt": ("route_id", "service_id", "trip_id"),
    "stop_times.txt": ("trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"),
    "calendar.txt": ("service_id", "start_date", "end_date",
                     "monday", "tuesday", "wednesday", "thursday",
                     "friday", "saturday", "sunday"),
    "calendar_dates.txt": ("service_id", "date", "exception_type"),
}

DateLike = Union[str, Path, bytes, BinaryIO]


def _read_zip_members(source: DateLike) -> Dict[str, str]:
    """定位 zip 中六表成员并以文本返回（utf-8-sig）；全程不落盘。"""
    if isinstance(source, (str, Path)):
        raw = Path(source).read_bytes()
        origin = str(source)
    else:
        raw = source.read() if hasattr(source, "read") else source
        origin = "<bytes>"
    if len(raw) > MAX_ZIP_BYTES:
        raise GTFSSchemaViolation(
            f"GTFS zip {origin} 超出字节上限（{len(raw)} > {MAX_ZIP_BYTES}）",
            guidance=("拆分 feed 或提升导入上限后重试", "本导入面向规划级 feed，不做分片拼接"),
        )
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise GTFSSchemaViolation(f"GTFS zip 无法解析: {exc}") from exc

    members: Dict[str, zipfile.ZipInfo] = {}
    for info in zf.infolist():
        if info.is_dir():
            continue
        base = PurePosixName(info.filename)
        if base in ("frequencies.txt", "transfers.txt", "pathways.txt",
                    "levels.txt"):
            # R1-P2：影响时刻/接驳语义的合法 GTFS 表必须 typed 拒绝，不静默
            # 忽略 —— frequencies（headway 班次）按单一实例导入会静默低估
            # 可达性；transfers.txt（站间最小换乘）忽略会改变换乘语义。
            # feed_info/fare_rules/attributions 等纯元数据表不影响求解语义，
            # 容忍忽略。
            raise GTFSSchemaViolation(
                f"GTFS 含最小支持子集之外的语义表: {base}"
                "（frequencies/headway、transfers、pathways、levels "
                "不在本导入的可证明范围内）",
                guidance=(
                    "将 frequencies 展开为显式时刻表（每班一行 stop_times）后再导入",
                    "或将换乘约束改为查询参数 min_transfer_time_s 显式传入",
                ),
            )
        if base in REQUIRED_TABLES or base in ("calendar.txt", "calendar_dates.txt"):
            if base in members:
                raise GTFSSchemaViolation(
                    f"zip 中出现多个 {base} 成员（{info.filename} 与 {members[base].filename}）"
                )
            if info.file_size > MAX_MEMBER_BYTES:
                raise GTFSSchemaViolation(
                    f"{base} 解压后 {info.file_size} 字节超出单成员上限 {MAX_MEMBER_BYTES}"
                )
            members[base] = info

    missing = [t for t in REQUIRED_TABLES if t not in members]
    if missing:
        raise GTFSSchemaViolation(
            f"GTFS 缺必需表: {', '.join(missing)}（最小支持子集要求 "
            f"stops/routes/trips/stop_times 齐备）",
            guidance=("确认 feed 完整或改用仅含必需表的子集",),
        )
    if "calendar.txt" not in members and "calendar_dates.txt" not in members:
        raise GTFSSchemaViolation(
            "GTFS 缺服务日表：calendar.txt 与 calendar_dates.txt 至少需要一个"
        )

    out: Dict[str, str] = {}
    for name, info in members.items():
        out[name] = zf.read(info).decode("utf-8-sig")
    return out


def PurePosixName(filename: str) -> str:
    """取 zip 成员的 posix basename；拒绝包含 ``..`` 或反斜杠的路径。"""
    name = filename.replace("\\", "/")
    parts = [p for p in name.split("/") if p]
    if not parts or any(p == ".." for p in parts):
        raise GTFSSchemaViolation(f"zip 成员路径非法: {filename!r}")
    return parts[-1]


def _read_dir_tables(source: Union[str, Path]) -> Dict[str, str]:
    root = Path(source)
    if not root.is_dir():
        raise GTFSSchemaViolation(f"GTFS 目录不存在: {root}")
    # R2-P3：目录源与 zip 源同资格 —— 语义表（frequencies 等）typed 拒绝
    for extra in ("frequencies.txt", "transfers.txt", "pathways.txt", "levels.txt"):
        if (root / extra).is_file():
            raise GTFSSchemaViolation(
                f"GTFS 含最小支持子集之外的语义表: {extra}"
                "（frequencies/headway、transfers、pathways、levels "
                "不在本导入的可证明范围内）",
                guidance=(
                    "将 frequencies 展开为显式时刻表（每班一行 stop_times）后再导入",
                    "或将换乘约束改为查询参数 min_transfer_time_s 显式传入",
                ),
            )
    out: Dict[str, str] = {}
    for name in list(REQUIRED_TABLES) + ["calendar.txt", "calendar_dates.txt"]:
        p = root / name
        if p.is_file():
            size = p.stat().st_size
            if size > MAX_MEMBER_BYTES:
                raise GTFSSchemaViolation(f"{name} 超出单文件字节上限 {MAX_MEMBER_BYTES}")
            out[name] = p.read_text(encoding="utf-8-sig")
    missing = [t for t in REQUIRED_TABLES if t not in out]
    if missing:
        raise GTFSSchemaViolation(f"GTFS 目录缺必需表: {', '.join(missing)}")
    if "calendar.txt" not in out and "calendar_dates.txt" not in out:
        raise GTFSSchemaViolation("GTFS 缺服务日表：calendar.txt 与 calendar_dates.txt 至少需要一个")
    return out


def _parse_csv(name: str, text: str) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise GTFSSchemaViolation(f"{name} 缺表头行")
    header = [h.strip() for h in reader.fieldnames]
    missing_cols = [c for c in REQUIRED_COLUMNS.get(name, ()) if c not in header]
    if missing_cols:
        raise GTFSSchemaViolation(
            f"{name} 缺必需列: {', '.join(missing_cols)}",
            guidance=(f"补齐 {name} 的标准 GTFS 列后重试",),
        )
    cap = MAX_TABLE_ROWS.get(name, 100_000)
    for i, row in enumerate(reader):
        if i >= cap:
            raise GTFSSchemaViolation(
                f"{name} 行数 {i + 1} 超出上限 {cap}",
                guidance=("缩小 feed 范围（子网/子时段）或提升 MAX_TABLE_ROWS 后重试",),
            )
        rows.append({(k or "").strip(): (v or "").strip() for k, v in row.items()})
    return rows


def _parse_date(raw: str, context: str) -> date:
    if len(raw) != 8 or not raw.isdigit():
        raise GTFSSchemaViolation(f"{context} 日期必须是 YYYYMMDD，得到 {raw!r}")
    try:
        return date(int(raw[:4]), int(raw[4:6]), int(raw[6:8]))
    except ValueError as exc:
        raise GTFSSchemaViolation(f"{context} 日期非法: {raw!r}（{exc}）") from exc


def _parse_int(raw: str, context: str) -> int:
    try:
        return int(raw)
    except ValueError as exc:
        raise GTFSSchemaViolation(f"{context} 必须是整数，得到 {raw!r}") from exc


def _parse_float(raw: str, context: str) -> float:
    try:
        return float(raw)
    except ValueError as exc:
        raise GTFSSchemaViolation(f"{context} 必须是数字，得到 {raw!r}") from exc


def import_gtfs_zip(
    source: DateLike,
    *,
    timezone: str,
    source_label: str = "synthetic",
) -> TemporalScheduleNetwork:
    """导入 GTFS 最小子集并返回冻结的时刻表网络。

    Args:
        source: zip 路径 / 目录路径 / zip 字节 / 二进制流。
        timezone: IANA 时区（时刻表钟面基准，必填显式声明）。
        source_label: 来源描述（进结果的 ``source`` 字段，许可信息由
            上层 ``TemporalNetworkSpec`` 冻结）。

    Raises:
        GTFSSchemaViolation: 缺表/缺列/重复 ID/顺序回退/越界时刻/
            超限体积与行数等一切资格失败。
    """
    _validate_timezone(timezone)
    tables = _read_dir_tables(source) if isinstance(source, (str, Path)) and Path(source).is_dir() else _read_zip_members(source)
    warnings: List[str] = []

    # ── stops ───────────────────────────────────────────────────────────
    stop_rows = _parse_csv("stops.txt", tables["stops.txt"])
    stops: Dict[str, TimetableStop] = {}
    wheelchair_unknown = 0
    for row in stop_rows:
        stop_id = row.get("stop_id", "")
        if not stop_id:
            raise GTFSSchemaViolation("stops.txt 出现空 stop_id")
        if stop_id in stops:
            raise GTFSSchemaViolation(f"stops.txt 重复 stop_id: {stop_id}")
        wheelchair_raw = row.get("wheelchair_boarding", "")
        wheelchair: Optional[int]
        if wheelchair_raw == "":
            wheelchair = None
            wheelchair_unknown += 1
        else:
            wheelchair = _parse_int(wheelchair_raw, f"stops[{stop_id}].wheelchair_boarding")
        stops[stop_id] = TimetableStop(
            stop_id=stop_id,
            stop_name=row.get("stop_name", ""),
            stop_lat=_parse_float(row.get("stop_lat", ""), f"stops[{stop_id}].stop_lat"),
            stop_lon=_parse_float(row.get("stop_lon", ""), f"stops[{stop_id}].stop_lon"),
            location_type=_parse_int(row.get("location_type") or "0", f"stops[{stop_id}].location_type"),
            parent_station=row.get("parent_station") or None,
            wheelchair_boarding=wheelchair,
        )
    if not stops:
        raise GTFSSchemaViolation("stops.txt 为空：无停靠点的时刻表不可分析")

    # ── routes ──────────────────────────────────────────────────────────
    routes: Dict[str, TimetableRoute] = {}
    for row in _parse_csv("routes.txt", tables["routes.txt"]):
        route_id = row.get("route_id", "")
        if not route_id:
            raise GTFSSchemaViolation("routes.txt 出现空 route_id")
        if route_id in routes:
            raise GTFSSchemaViolation(f"routes.txt 重复 route_id: {route_id}")
        route_type = _parse_int(row.get("route_type", ""), f"routes[{route_id}].route_type")
        if route_type < 0:
            raise GTFSSchemaViolation(f"routes[{route_id}].route_type 不能为负: {route_type}")
        routes[route_id] = TimetableRoute(
            route_id=route_id,
            route_short_name=row.get("route_short_name", ""),
            route_long_name=row.get("route_long_name", ""),
            route_type=route_type,
        )

    # ── trips ───────────────────────────────────────────────────────────
    trips: Dict[str, TimetableTrip] = {}
    trip_order: List[str] = []
    for row in _parse_csv("trips.txt", tables["trips.txt"]):
        trip_id = row.get("trip_id", "")
        if not trip_id:
            raise GTFSSchemaViolation("trips.txt 出现空 trip_id")
        if trip_id in trips:
            raise GTFSSchemaViolation(f"trips.txt 重复 trip_id: {trip_id}")
        route_id = row.get("route_id", "")
        if route_id not in routes:
            raise GTFSSchemaViolation(
                f"trips[{trip_id}] 引用未定义 route_id: {route_id!r}",
                guidance=("先补 routes.txt 或剔除孤儿 trip",),
            )
        service_id = row.get("service_id", "")
        if not service_id:
            raise GTFSSchemaViolation(f"trips[{trip_id}] 缺 service_id")
        direction_raw = row.get("direction_id", "")
        trips[trip_id] = TimetableTrip(
            trip_id=trip_id,
            route_id=route_id,
            service_id=service_id,
            direction_id=_parse_int(direction_raw, f"trips[{trip_id}].direction_id") if direction_raw else None,
            trip_headsign=row.get("trip_headsign", ""),
        )
        trip_order.append(trip_id)

    # ── stop_times ──────────────────────────────────────────────────────
    stop_times: Dict[str, List[StopTime]] = {}
    cross_midnight_trips: set = set()
    equal_time_transitions = 0
    for row in _parse_csv("stop_times.txt", tables["stop_times.txt"]):
        trip_id = row.get("trip_id", "")
        if trip_id not in trips:
            raise GTFSSchemaViolation(
                f"stop_times 引用未定义 trip_id: {trip_id!r}",
                guidance=("先补 trips.txt 或剔除孤儿 stop_time",),
            )
        stop_id = row.get("stop_id", "")
        if stop_id not in stops:
            raise GTFSSchemaViolation(
                f"stop_times[{trip_id}] 引用未定义 stop_id: {stop_id!r}"
            )
        sequence_raw = row.get("stop_sequence", "")
        sequence = _parse_int(sequence_raw, f"stop_times[{trip_id}].stop_sequence")
        arrival_raw = row.get("arrival_time", "")
        departure_raw = row.get("departure_time", "")
        if not arrival_raw or not departure_raw:
            # 合法 GTFS 的插值时刻超出最小支持子集：typed 拒绝（不插值）
            raise GTFSSchemaViolation(
                f"stop_times[{trip_id}] seq={sequence} 缺 arrival/departure 时间"
                "（插值时刻不在最小支持子集内）",
                guidance=(
                    "为每行填入显式 arrival_time/departure_time",
                    "或改用支持插值的上游工具补全后再导入",
                ),
            )
        arrival_s = parse_gtfs_time(arrival_raw)
        departure_s = parse_gtfs_time(departure_raw)
        entry = StopTime(
            trip_id=trip_id,
            stop_id=stop_id,
            stop_sequence=sequence,
            arrival_s=arrival_s,
            departure_s=departure_s,
        )
        trip_rows = stop_times.setdefault(trip_id, [])
        if trip_rows:
            prev = trip_rows[-1]
            if sequence <= prev.stop_sequence:
                raise GTFSSchemaViolation(
                    f"stop_times[{trip_id}] stop_sequence 非严格递增: "
                    f"{prev.stop_sequence} -> {sequence}（文件顺序必须按站序）"
                )
            if arrival_s < prev.departure_s:
                raise GTFSSchemaViolation(
                    f"stop_times[{trip_id}] 时刻回退: seq={sequence} arrival "
                    f"早于前一站 departure（{format_gtfs_time(arrival_s)} < "
                    f"{format_gtfs_time(prev.departure_s)}）"
                )
            if arrival_s == prev.departure_s:
                equal_time_transitions += 1
        trip_rows.append(entry)
        if arrival_s >= SECONDS_PER_DAY or departure_s >= SECONDS_PER_DAY:
            cross_midnight_trips.add(trip_id)

    empty_trips = [t for t in trip_order if not stop_times.get(t)]
    if empty_trips:
        raise GTFSSchemaViolation(
            f"trips.txt 中 {len(empty_trips)} 个 trip 无任何 stop_times"
            f"（如 {empty_trips[0]!r}）：空班次不可求解",
            guidance=("补全 stop_times 或剔除空 trip",),
        )

    # ── calendar / calendar_dates ───────────────────────────────────────
    calendar: List[ServiceCalendar] = []
    calendar_ids: set = set()
    if "calendar.txt" in tables:
        for row in _parse_csv("calendar.txt", tables["calendar.txt"]):
            service_id = row.get("service_id", "")
            if not service_id:
                raise GTFSSchemaViolation("calendar.txt 出现空 service_id")
            if service_id in calendar_ids:
                raise GTFSSchemaViolation(f"calendar.txt 重复 service_id: {service_id}")
            calendar_ids.add(service_id)
            calendar.append(ServiceCalendar(
                service_id=service_id,
                start_date=_parse_date(row.get("start_date", ""), f"calendar[{service_id}]"),
                end_date=_parse_date(row.get("end_date", ""), f"calendar[{service_id}]"),
                monday=row.get("monday") == "1",
                tuesday=row.get("tuesday") == "1",
                wednesday=row.get("wednesday") == "1",
                thursday=row.get("thursday") == "1",
                friday=row.get("friday") == "1",
                saturday=row.get("saturday") == "1",
                sunday=row.get("sunday") == "1",
            ))

    calendar_dates: List[ServiceCalendarDate] = []
    if "calendar_dates.txt" in tables:
        seen_pairs: set = set()
        for row in _parse_csv("calendar_dates.txt", tables["calendar_dates.txt"]):
            service_id = row.get("service_id", "")
            exc_date = _parse_date(row.get("date", ""), f"calendar_dates[{service_id}]")
            exc_type = _parse_int(row.get("exception_type", ""), f"calendar_dates[{service_id}]")
            key = (service_id, exc_date)
            if key in seen_pairs:
                raise GTFSSchemaViolation(
                    f"calendar_dates 重复 (service_id, date): {service_id} @ {exc_date}"
                )
            seen_pairs.add(key)
            if calendar_ids and service_id not in calendar_ids:
                # 严格 GTFS 语义：calendar 与 calendar_dates 并存时，后者的
                # service_id 必须已在 calendar 定义
                raise GTFSSchemaViolation(
                    f"calendar_dates 引用 calendar.txt 未定义的 service_id: {service_id!r}"
                )
            if not calendar_ids and exc_type != 1:
                # 仅 calendar_dates 定义服务时，2（停运）无从定义起
                raise GTFSSchemaViolation(
                    f"无 calendar.txt 时 calendar_dates 只能以 exception_type=1 "
                    f"定义服务（{service_id} @ {exc_date} 是 {exc_type}）"
                )
            calendar_dates.append(ServiceCalendarDate(
                service_id=service_id, date=exc_date, exception_type=exc_type,
            ))

    if not calendar_ids and not any(d.exception_type == 1 for d in calendar_dates):
        raise GTFSSchemaViolation(
            "服务日表为空：calendar 与 calendar_dates 均未定义任何可运行服务"
        )

    # ── 诚实标注 ────────────────────────────────────────────────────────
    if wheelchair_unknown:
        warnings.append(
            f"wheelchair_boarding: {wheelchair_unknown}/{len(stops)} 站点缺列或为空 → "
            "无障碍字段 unknown（不猜测）"
        )
    if cross_midnight_trips:
        warnings.append(f"{len(cross_midnight_trips)} 个 trip 含 >=24:00 跨午夜时刻")
    if equal_time_transitions:
        warnings.append(
            f"{equal_time_transitions} 处站间零时长过渡（arrival == 前站 departure）；"
            "按零耗时通行处理，不吸收等待"
        )
    if _tz_has_dst(timezone):
        warnings.append(
            f"时区 {timezone} 存在 DST 转换；转换日班次按钟面时刻解释，"
            "实际间隔与钟面差一天最多 1 小时（查询层显式标注转换日）"
        )

    return TemporalScheduleNetwork(
        timezone=timezone,
        stops=[stops[k] for k in sorted(stops)],
        routes=[routes[k] for k in sorted(routes)],
        trips=[trips[k] for k in trip_order],
        stop_times={t: stop_times[t] for t in trip_order},
        calendar=calendar,
        calendar_dates=calendar_dates,
        warnings=warnings,
        source=source_label,
    )


def _tz_has_dst(tz_name: str) -> bool:
    """廉价探测：次年 1 月与 7 月的 UTC 偏移是否不同。"""
    from datetime import datetime
    from datetime import timezone as dt_timezone

    try:
        tz = _load_zone(tz_name)
        year = datetime.now(dt_timezone.utc).date().year + 1
        jan = datetime(year, 1, 15, tzinfo=tz).utcoffset()
        jul = datetime(year, 7, 15, tzinfo=tz).utcoffset()
        return bool(jan != jul and jan is not None and jul is not None)
    except Exception:  # noqa: BLE001 — 探测失败不阻塞导入
        return False


def _load_zone(name: str):
    from zoneinfo import ZoneInfo

    return ZoneInfo(name)
