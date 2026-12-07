"""Mapbox Vector Tile (MVT) encoder — V2: all geometry types + performance layer.

V1 was a stdlib-only tracer bullet for Point features. V2 keeps that encode
core and adds:

* Geometry support: Point / MultiPoint / LineString / MultiLineString /
  Polygon / MultiPolygon (correct winding, holes, ClosePath). GeometryCollection
  is skipped with a warning (never encoded).
* Spatial index: one STRtree per (session_id, ref_id), bounded LRU (256 refs),
  thread-safe. Tile queries use index.query(tile_bbox) instead of scanning all
  features.
* Tile LRU cache: per-(session_id, ref_id, z, x, y) cache of the final gzip
  bytes, bounded by entry count (4096) and total bytes (256 MB), thread-safe,
  session-isolated via the key.
* Single-flight dedup: concurrent same-tile requests share one computation
  (asyncio.Future), bounded to 512 in-flight keys.
* Zoom-aware simplification: Line/Polygon are simplified at z < 14 with
  shapely.simplify; the tolerance is half a pixel (in degree terms
  360 / (256 * 2^z) / 2). Degenerate results are dropped; self-intersecting
  polygons are never emitted (shapely.is_valid gate).
* Web-Mercator geometry encoding per the MVT 2.1 spec: layer "data",
  extent 4096, zigzag/varint delta commands.

Winding convention: exterior rings are emitted counter-clockwise and holes
clockwise in geographic (lon/lat) terms — i.e. RFC 7946 GeoJSON winding. In
the tile's y-down coordinate space that is exactly the orientation the MVT 2.1
spec requires (4.3.4.4) and what map renderers expect.

shapely (>= 2.1, a hard dependency of the project) is imported behind a guard:
without it the encoder falls back to a pure-python clipper and the spatial
index degrades to a full bbox scan.
"""
import asyncio
import logging
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.services.feature_pages import FEATURE_ID_KEYS
from app.services.singleflight import SingleFlight

logger = logging.getLogger(__name__)

_LAYER_NAME = "data"


def _chain_stable_id(feature: Any) -> Optional[str]:
    """FEATURE_ID_KEYS 链 → 稳定 id；无 → None。

    与 feature_pages.resolve_feature_stable_id / layer.py::_find_feature_by_id
    同链同语义（常量取自 feature_pages 单一真相，避免三处漂移）。
    G24/P0：``properties._wfid`` 先于顶层 id（G14 物化后 WFID 是唯一跨
    revision 稳定寻址键；前端拾取链同序）。feature_id_index 因此能按
    wfid 命中已编辑数据集。瓦片字节影响面（有意为之，正确性优先）：
    仅物化后**原本无其它链内 id** 的要素（编辑创建件）不再编码 field-1
    位置 id —— 其瓦片寻址改走 properties._wfid（跨 revision 稳定，优于
    位置 id）；其余数据集字节不变（ETag 内容寻址自然失效）。
    """
    if not isinstance(feature, dict):
        return None
    props = feature.get("properties")
    if isinstance(props, dict):
        wfid = props.get("_wfid")
        if isinstance(wfid, (str, int)) and not isinstance(wfid, bool):
            return str(wfid)
    top = feature.get("id")
    if isinstance(top, (str, int)) and not isinstance(top, bool):
        return str(top)
    if isinstance(props, dict):
        for key in FEATURE_ID_KEYS:
            value = props.get(key)
            if isinstance(value, (str, int)) and not isinstance(value, bool):
                return str(value)
    return None


def _positional_feature_id(feature: Any, natural_index: int) -> Optional[int]:
    """要素 → MVT field 1 id：无链内稳定 id 时 = FC 自然索引+1，否则 None。

    位置 id 仅 revision 内稳定（锚点 = revision 内不可变的 FC 数组，与
    feature_pages cursor 同源）；跨 revision 不可寻址，也不进入 feature_edit
    写通道（#1873 WFID 独立）。有链内 id 的要素返回 None —— 瓦片字节与
    master 保持一致，前端继续用 properties 字段过滤寻址。
    """
    if not isinstance(feature, dict) or _chain_stable_id(feature) is not None:
        return None
    return natural_index + 1 if natural_index >= 0 else None
_EXTENT = 4096

# wire types
_VARINT = 0
_BYTES = 2

# value field tags (MVT Value message: only the types we actually emit)
_VAL_STRING = 1
_VAL_DOUBLE = 3
_VAL_INT = 4
_VAL_BOOL = 7

# geometry types (MVT)
_GT_POINT = 1
_GT_LINESTRING = 2
_GT_POLYGON = 3

# command ids
_MOVETO = 1
_LINETO = 2
_CLOSEPATH = 7

# zoom threshold: simplification is skipped at z >= this (preserve detail)
_SIMPLIFY_MAX_ZOOM = 14
# clip buffer beyond the tile extent, in extent units (4/16 = 0.25 px)
_BUFFER_UNITS = 4.0
_BUFFER_PX = _BUFFER_UNITS / (_EXTENT / 256.0)
# minimum ring area (extent units^2) after quantization; smaller is invisible
_AREA_EPS = 1.0

# Web-Mercator is only defined for |lat| <= ~85.051129°. A vertex at the poles
# (lat = ±90) makes tan(±π/2)/1/cos(±π/2) blow up: the pure path raises
# ValueError (math domain), the shapely path emits +inf/NaN. Clamp latitude
# before projecting so pole-spanning geometries (e.g. Antarctica) render at the
# world edge instead of crashing or distorting.
_MAX_WEBMERCATOR_LAT = 85.05112878


def _finite_pair(lon: float, lat: float) -> bool:
    """True iff both coordinates are present and finite (drops NaN/Inf inputs)."""
    try:
        return math.isfinite(float(lon)) and math.isfinite(float(lat))
    except (TypeError, ValueError, OverflowError):
        # OverflowError: float(huge_int) overflows (e.g. a pathological coord).
        return False

_SUPPORTED_TYPES = frozenset(
    {"Point", "MultiPoint", "LineString", "MultiLineString", "Polygon", "MultiPolygon"}
)
_IS_POINT = frozenset({"Point", "MultiPoint"})
_IS_LINE = frozenset({"LineString", "MultiLineString"})
_IS_POLY = frozenset({"Polygon", "MultiPolygon"})

# ─── spatial index memory accounting (Issue #395) ────────────────────────────
# Byte allowances used by build_spatial_index_entry's estimated_bytes. The old
# flat heuristic (~350 B/feature) was only valid for points and simple
# geometries; entries retain the raw feature dicts plus TWO shapely copies
# (lon/lat and z0) of every geometry, and for complex polygons the Python
# coordinate objects dominate (a 100k-vertex polygon is ~6-10 MB of Python
# objects). Estimates are computed once at insert time — the cache LRU only
# ever reads the resulting scalar, never re-estimates on get.
_COORD_OBJ_BYTES = 64  # per counted vertex: ~2 Python floats (48 B) in the raw
# dict + packed float64 storage (2 x 16 B) across the two shapely copies
_FEATURE_OBJ_BYTES = 400  # feature/geometry/properties dict container overhead
_GEOM_OBJ_BYTES = 256  # per shapely wrapper object (GEOS struct + Python), per copy

# ─── optional shapely / numpy ───────────────────────────────────────────────
try:  # pragma: no cover - exercised only in environments without shapely
    import numpy as np
    import shapely
    import shapely.geometry

    _SHAPELY = True
except ImportError:  # pragma: no cover
    np = None
    shapely = None
    _SHAPELY = False


class RefDataUnavailableError(RuntimeError):
    """Raised when a spatial-index build needs ref data that was not supplied."""


# ─── low-level protobuf helpers (unchanged from V1) ─────────────────────────


def _field(num: int, wire: int) -> bytes:
    return _varint((num << 3) | wire)


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _zigzag32(n: int) -> int:
    return ((n << 1) ^ (n >> 31)) & 0xFFFFFFFF


def _string_field(num: int, s: str) -> bytes:
    raw = s.encode("utf-8")
    return _field(num, _BYTES) + _varint(len(raw)) + raw


def _project(lon: float, lat: float, z: int) -> Tuple[float, float]:
    """WGS84 → Web-Mercator pixels at zoom z (world = 256 * 2^z).

    Projection is homogeneous in z: _project(lon, lat, z) ==
    _project(lon, lat, 0) * 2^z, so geometries indexed in z0 world pixels
    (world = 256) can be re-used at any zoom by a simple scale.

    Latitude is clamped to the Web-Mercator valid range (|lat| <= 85.0511°);
    without this, a pole vertex (lat = ±90) makes the projection diverge.
    """
    world = 256.0 * (1 << z)
    if lat > _MAX_WEBMERCATOR_LAT:
        lat = _MAX_WEBMERCATOR_LAT
    elif lat < -_MAX_WEBMERCATOR_LAT:
        lat = -_MAX_WEBMERCATOR_LAT
    x = (lon + 180.0) / 360.0 * world
    lat_rad = math.radians(lat)
    y = (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * world
    return x, y


def _transform_z0(coords: object) -> object:
    """Vectorized _project(..., z=0) for shapely.transform (y-down world px).

    Latitude is clamped to the Web-Mercator valid range (see ``_project``); a
    pole vertex otherwise produces inf/NaN and corrupts the indexed geometry.
    """
    x = coords[:, 0]
    y = np.clip(coords[:, 1], -_MAX_WEBMERCATOR_LAT, _MAX_WEBMERCATOR_LAT)
    xs = (x + 180.0) / 360.0 * 256.0
    lat_rad = np.radians(y)
    ys = (1.0 - np.log(np.tan(lat_rad) + 1.0 / np.cos(lat_rad)) / np.pi) / 2.0 * 256.0
    return np.column_stack([xs, ys])


def _encode_value(v: Any) -> Optional[bytes]:
    """Proto Value message for a property value; None for unsupported types."""
    if isinstance(v, bool):
        return _field(_VAL_BOOL, _VARINT) + _varint(1 if v else 0)
    if isinstance(v, int) and not isinstance(v, bool):
        # G24/P0（A06）：MVT int_value 是 64 位，但浏览器侧（MapLibre → JS
        # Number）varint 解码在 |v| > 2^53 时静默丢精度 —— 拾取到的 id 与
        # 权威 id 不再相等（点选/框选把别的要素当命中）。凡超出 JS
        # Number.MAX_SAFE_INTEGER 的整数一律以字符串下行：id 链两侧都是
        # str() 比较（_find_feature_by_id / _chain_stable_id），字符串往返
        # 精确；代价是这些数据集的瓦片字节变化（ETag 内容寻址，自然失效）。
        if v < -(1 << 53) + 1 or v > (1 << 53) - 1:
            return _encode_value(str(v))
        # GIS-P3-1: int_value is sint64 — emit the FULL 64-bit value. The old
        # 32-bit wrap silently corrupted real-world IDs > 2^31 (OSM ids,
        # int64 keys): 2**31 → -2**31, 2**32+5 → 5. Negatives go through the
        # unsigned 64-bit two's complement (_varint loops forever on < 0).
        return _field(_VAL_INT, _VARINT) + _varint(
            v if v >= 0 else v + (1 << 64)
        )
    if isinstance(v, float):
        return _field(_VAL_DOUBLE, 1) + _double_bytes(v)
    if isinstance(v, str):
        raw = v.encode("utf-8")
        return _field(_VAL_STRING, _BYTES) + _varint(len(raw)) + raw
    return None


def _double_bytes(v: float) -> bytes:
    import struct
    return struct.pack("<d", v)


def _encode_feature(
    geometry: bytes, tags: List[int], type_: int = _GT_POINT, feature_id: Optional[int] = None
) -> bytes:
    out = bytearray()
    # MVT field 1 (uint64 feature id)：仅给「无链内稳定 id」的要素编码位置
    # id（FC 自然索引+1，revision 内稳定）—— 有链内 id 的数据集保持字节
    # 不变（ETag/瓦片缓存奇偶性），其要素寻址继续走 properties 字段过滤。
    if feature_id is not None and feature_id > 0:
        out += _field(1, _VARINT) + _varint(feature_id)
    out += _field(3, _VARINT) + _varint(type_)
    if tags:
        tag_bytes = bytearray()
        for t in tags:
            tag_bytes += _varint(t)
        out += _field(2, _BYTES) + _varint(len(tag_bytes)) + bytes(tag_bytes)
    out += _field(4, _BYTES) + _varint(len(geometry)) + geometry
    return bytes(out)


# ─── geometry helpers ───────────────────────────────────────────────────────


def _geometry_parts(gtype: str, coords: object) -> List[Tuple[str, Optional[str], List[Tuple[float, float]]]]:
    """Split GeoJSON coordinates into (kind, role, lonlat_points) parts.

    kind: "point" | "line" | "ring"; role: "exterior"/"hole" for rings, else None.
    """
    if gtype == "Point":
        return [("point", None, [tuple(coords)])]
    if gtype == "MultiPoint":
        return [("point", None, [tuple(c) for c in coords])]
    if gtype == "LineString":
        return [("line", None, [tuple(c) for c in coords])]
    if gtype == "MultiLineString":
        return [("line", None, [tuple(c) for c in line]) for line in coords]
    if gtype == "Polygon":
        return [
            ("ring", "exterior" if i == 0 else "hole", [tuple(c) for c in ring])
            for i, ring in enumerate(coords)
        ]
    if gtype == "MultiPolygon":
        parts = []
        for poly in coords:
            for i, ring in enumerate(poly):
                parts.append(("ring", "exterior" if i == 0 else "hole", [tuple(c) for c in ring]))
        return parts
    return []


# ─── antimeridian splitting (Issue #598) ────────────────────────────────────
#
# RFC 7946 §3.1.9: geometries whose edges wrap the antimeridian (a longitude
# jump > 180°) must be split at ±180 before encoding. ``_project`` is linear
# in longitude (lon 170 → z0 x≈248.9px, lon −170 → 7.1px), so an unsplit
# AM-crossing polygon projects as a ~242px horizontal jump and renders as a
# world-spanning arc instead of hugging the world edge. The splitter unwraps
# longitudes along each ring/line (each vertex snapped to the 360°-shift
# nearest its predecessor), cuts at the ±180 meridian, and rewraps the pieces
# back into [−180, 180). Non-crossing input is returned unchanged.


def _ring_crosses_am(pts: Sequence[Sequence[float]]) -> bool:
    """True if a closed ring wraps the antimeridian (closing edge included).

    ``pts`` may or may not repeat the first vertex as the last; the closing
    edge (last → first) is always examined.
    """
    if len(pts) < 3:
        return False
    pairs = list(zip(pts, pts[1:])) + [(pts[-1], pts[0])]
    return any(abs(b[0] - a[0]) > 180.0 for a, b in pairs)


def _polyline_crosses_am(pts: Sequence[Sequence[float]]) -> bool:
    """True if an open polyline has any AM-wrapping edge."""
    return len(pts) >= 2 and any(
        abs(b[0] - a[0]) > 180.0 for a, b in zip(pts, pts[1:])
    )


def _unwrap_along(pts: Sequence[Sequence[float]], closed: bool) -> List[Tuple[float, float]]:
    """Longitude-unwrap a point list along its walk: each vertex's lon is
    snapped to the 360°-shift nearest its predecessor's unwrapped lon, making
    edges continuous. Returns None when a closed walk does not return to its
    own frame (pathological input) — callers then leave the geometry as-is.
    """
    unwrapped = [(pts[0][0], pts[0][1])]
    for a, b in zip(pts, pts[1:]):
        ua = unwrapped[-1][0]
        ub = min(
            (b[0] + 360.0 * k for k in (-1, 0, 1)),
            key=lambda v: abs(v - ua),
        )
        unwrapped.append((ub, b[1]))
    if closed and abs(unwrapped[-1][0] - unwrapped[0][0]) > 180.0:
        return None
    return unwrapped


def _rewrap(seg: Sequence[Sequence[float]]) -> List[Tuple[float, float]]:
    """Shift a split piece's longitudes back into [−180, 180).

    A split piece spans at most ~180°, so the 360°-band that brings the
    WHOLE piece into [−180, 180) is unique; the band is derived from the
    piece's mid-range longitude (ceil(mid/360 − 0.5) puts the ±180 meridian
    into the lower band, so an east-side piece at [170..180] stays east while
    a west-side piece at [180..190] wraps to [−180..−170]).
    """
    if not seg:
        return seg
    lons = [p[0] for p in seg]
    mid = (max(lons) + min(lons)) / 2.0
    band = math.ceil(mid / 360.0 - 0.5)
    shift = 360.0 * band
    return [(lon - shift, lat) for lon, lat in seg]


def _split_line(coords: Sequence[Sequence[float]]) -> List[List[Tuple[float, float]]]:
    """Split a LineString crossing the antimeridian into non-crossing pieces."""
    pts = [tuple(c) for c in coords]
    if len(pts) < 2:
        return [coords]
    if not _polyline_crosses_am(pts):
        return [coords]
    unwrapped = _unwrap_along(pts, closed=False)
    if unwrapped is None:
        return [coords]
    pieces = []
    cur = [unwrapped[0]]
    for a, b in zip(unwrapped, unwrapped[1:]):
        lo, hi = min(a[0], b[0]), max(a[0], b[0])
        # a boundary meridian (≡ 180 mod 360) lies strictly inside [lo, hi]?
        if hi - lo > 1e-9 and math.floor((lo + 180.0) / 360.0) != math.floor((hi + 180.0) / 360.0):
            bd = 360.0 * math.floor((hi + 180.0) / 360.0) - 180.0
            t = (bd - a[0]) / (b[0] - a[0])
            cut = (bd, a[1] + t * (b[1] - a[1]))
            cur.append(cut)
            pieces.append(cur)
            cur = [cut, b]
        else:
            cur.append(b)
    if len(cur) >= 2:
        pieces.append(cur)
    out = [_rewrap(p) for p in pieces if len(p) >= 2]
    return out or [coords]


def _split_ring(ring: Sequence[Sequence[float]]) -> List[List[Tuple[float, float]]]:
    """Split a closed ring crossing the antimeridian into closed sub-rings.

    The ring is cut at the ±180 meridian crossings; each sub-ring is the arc
    between two consecutive cuts, closed back along the meridian. Non-crossing
    or degenerate rings are returned unchanged (or dropped by the caller's
    ring normalization).
    """
    pts = [tuple(c) for c in ring]
    if pts and pts[0] == pts[-1]:
        pts = pts[:-1]
    if len(pts) < 3:
        return [ring]
    if not _ring_crosses_am(pts):
        return [ring]
    unwrapped = _unwrap_along(pts, closed=True)
    if unwrapped is None:
        return [ring]
    closed = unwrapped + [unwrapped[0]]
    # insert cut vertices into the closed walk, remembering their positions
    walk = [closed[0]]
    cut_pos = []
    for a, b in zip(closed, closed[1:]):
        lo, hi = min(a[0], b[0]), max(a[0], b[0])
        if hi - lo > 1e-9 and math.floor((lo + 180.0) / 360.0) != math.floor((hi + 180.0) / 360.0):
            bd = 360.0 * math.floor((hi + 180.0) / 360.0) - 180.0
            t = (bd - a[0]) / (b[0] - a[0])
            cut = (bd, a[1] + t * (b[1] - a[1]))
            walk.append(cut)
            cut_pos.append(len(walk) - 1)
        walk.append(b)
    if len(cut_pos) < 2:
        # the ring merely touches the meridian — no split needed
        return [ring]
    subs = []
    for m in range(len(cut_pos)):
        s = cut_pos[m]
        e = cut_pos[(m + 1) % len(cut_pos)]
        seg = (walk[s:] + walk[:e + 1]) if e < s else walk[s:e + 1]
        rewrapped = _rewrap(seg)
        ring_closed = _normalize_ring(rewrapped)
        if ring_closed is not None:
            subs.append(ring_closed)
    return subs or [ring]


def _split_polygon(coords: Sequence[Sequence[Sequence[float]]]) -> List[List[List[Tuple[float, float]]]]:
    """Split a Polygon (exterior + holes) crossing the antimeridian into
    Polygon coordinate lists. Hole pieces are attributed to the exterior piece
    on the same side of the meridian (their median longitude matches)."""
    ext_pieces = _split_ring(coords[0])
    hole_pieces = [h for hole in coords[1:] for h in _split_ring(hole)]
    if len(ext_pieces) == 1 and not hole_pieces:
        return [coords]

    def _side(seg: Sequence[Sequence[float]]) -> str:
        med = sorted(p[0] for p in seg)[len(seg) // 2]
        return "e" if med > 0 else "w"

    def _median_lon(seg: Sequence[Sequence[float]]) -> float:
        return sorted(p[0] for p in seg)[len(seg) // 2]

    def _assign(hole: Sequence[Sequence[float]]) -> Optional[List[Tuple[float, float]]]:
        side = _side(hole)
        candidates = [e for e in ext_pieces if _side(e) == side]
        if not candidates:
            return None
        h_med = _median_lon(hole)
        return min(candidates, key=lambda e: abs(_median_lon(e) - h_med))

    polys = []
    for ext in ext_pieces:
        if _normalize_ring(ext) is None:
            continue
        polys.append([ext] + [h for h in hole_pieces if _assign(h) is ext])
    return polys or [coords]


def _antimeridian_pieces(gtype: str, coords: object) -> List[Tuple[str, object]]:
    """Split an AM-crossing geometry into (piece_gtype, piece_coords) pieces.

    Polygon/MultiPolygon pieces are emitted as ``Polygon`` and
    MultiLineString pieces as ``LineString`` (flattening the multi-member
    coordinate structure, exactly how the encoder already emits
    MultiPolygon/MultiLineString). Non-crossing input yields the original
    geometry unchanged — a single piece, byte-identical to the pre-split
    encoding.
    """
    if not _crosses_antimeridian(gtype, coords):
        return [(gtype, coords)]
    if gtype == "Polygon":
        return [("Polygon", p) for p in _split_polygon(coords)]
    if gtype == "MultiPolygon":
        return [
            ("Polygon", p)
            for poly in coords
            for p in _split_polygon(poly)
        ]
    if gtype == "LineString":
        return [("LineString", p) for p in _split_line(coords)]
    if gtype == "MultiLineString":
        return [
            ("LineString", p)
            for line in coords
            for p in _split_line(line)
        ]
    return [(gtype, coords)]


def _crosses_antimeridian(gtype: str, coords: object) -> bool:
    """True if any ring/line of the geometry wraps the antimeridian."""
    if gtype not in _IS_LINE and gtype not in _IS_POLY:
        return False
    for _kind, role, part in _geometry_parts(gtype, coords):
        pts = [tuple(c) for c in part]
        if _polyline_crosses_am(pts) or (
            role is not None and _ring_crosses_am(pts)
        ):
            return True
    return False


def _shapely_geom_from_coords(gtype: str, coords: object) -> Optional[Any]:
    """Build a shapely geometry (lon/lat space) from GeoJSON coordinates."""
    try:
        if gtype == "Point":
            return shapely.geometry.Point(coords)
        if gtype == "MultiPoint":
            return shapely.geometry.MultiPoint(coords)
        if gtype == "LineString":
            return shapely.geometry.LineString(coords)
        if gtype == "MultiLineString":
            return shapely.geometry.MultiLineString(coords)
        if gtype == "Polygon":
            holes = coords[1:] if len(coords) > 1 else None
            return shapely.geometry.Polygon(coords[0], holes)
        if gtype == "MultiPolygon":
            polys = []
            for poly in coords:
                holes = poly[1:] if len(poly) > 1 else None
                polys.append(shapely.geometry.Polygon(poly[0], holes))
            return shapely.geometry.MultiPolygon(polys)
    except Exception:
        return None
    return None


def _tile_rect_z0(z: int, x: int, y: int) -> Tuple[float, float, float, float]:
    """Tile rect in z0 world pixels (world = 256), expanded by the clip buffer.

    buffer = 4 extent units = 0.25 px at zoom z = 0.25 / 2^z px at z0.
    """
    scale = 256.0 / (1 << z)
    buf = _BUFFER_PX / (1 << z)
    return (
        x * scale - buf,
        y * scale - buf,
        (x + 1) * scale + buf,
        (y + 1) * scale + buf,
    )


def _to_extent(z0x: float, z0y: float, factor: int, tile_x: int, tile_y: int) -> Tuple[int, int]:
    """z0 world px → quantized extent units, clamped to the clip buffer.

    Coords may land in ``[-_BUFFER_UNITS, _EXTENT+_BUFFER_UNITS]`` so
    geometries that clip into the tile buffer keep their extra vertices
    instead of collapsing onto the tile edge (T-junctions at seams).
    """
    px = z0x * factor
    py = z0y * factor
    scale = _EXTENT / 256.0
    ex = int(round((px - tile_x * 256.0) * scale))
    ey = int(round((py - tile_y * 256.0) * scale))
    lo = int(-_BUFFER_UNITS)
    hi = int(_EXTENT + _BUFFER_UNITS)
    return min(max(ex, lo), hi), min(max(ey, lo), hi)


def _shoelace(pts: List[Tuple[float, float]]) -> float:
    n = len(pts)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return 0.5 * s


def _normalize_ring(coords: Sequence[Sequence[float]]) -> Optional[List[Tuple[float, float]]]:
    """Ensure the ring is closed and consecutive duplicates are dropped."""
    if len(coords) < 3:
        return None
    ring = [tuple(c) for c in coords]
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    deduped = []
    for p in ring:
        if deduped and deduped[-1] == p:
            continue
        deduped.append(p)
    if len(deduped) < 4:  # fewer than 3 distinct points + closing
        return None
    return deduped


def _orient_ring(ring: List[Tuple[float, float]], exterior: bool) -> List[Tuple[float, float]]:
    """MVT tile coordinates: exterior signed area positive, holes negative."""
    s = _shoelace(ring)
    if exterior and s < 0:
        return list(reversed(ring))
    if not exterior and s > 0:
        return list(reversed(ring))
    return ring


def _quantize_ring(ring: Sequence[Sequence[float]], factor: int, tile_x: int, tile_y: int) -> Optional[List[Tuple[int, int]]]:
    """Quantize a closed z0-px ring to extent coords; None if degenerate."""
    pts = []
    for zx, zy in ring[:-1]:  # drop the closing duplicate
        ex, ey = _to_extent(zx, zy, factor, tile_x, tile_y)
        if pts and pts[-1] == (ex, ey):
            continue
        pts.append((ex, ey))
    if len(pts) < 3:
        return None
    if abs(_shoelace(pts)) < _AREA_EPS:
        return None
    return pts


def _quantize_line(coords: Sequence[Sequence[float]], factor: int, tile_x: int, tile_y: int) -> List[Tuple[int, int]]:
    pts = []
    for zx, zy in coords:
        ex, ey = _to_extent(zx, zy, factor, tile_x, tile_y)
        if pts and pts[-1] == (ex, ey):
            continue
        pts.append((ex, ey))
    return pts


def _emit_line_commands(out: bytearray, q: Sequence[Sequence[int]], cursor_x: int, cursor_y: int) -> Tuple[int, int]:
    """MoveTo(1) + LineTo(n-1) with cursor delta encoding.

    MVT command integer = (count << 3) | command_id.
    """
    out += _varint((1 << 3) | _MOVETO)
    out += _varint(_zigzag32(q[0][0] - cursor_x))
    out += _varint(_zigzag32(q[0][1] - cursor_y))
    cursor_x, cursor_y = q[0]
    out += _varint(((len(q) - 1) << 3) | _LINETO)
    for ex, ey in q[1:]:
        out += _varint(_zigzag32(ex - cursor_x))
        out += _varint(_zigzag32(ey - cursor_y))
        cursor_x, cursor_y = ex, ey
    return cursor_x, cursor_y


def _emit_ring_commands(out: bytearray, q: Sequence[Sequence[int]], cursor_x: int, cursor_y: int) -> Tuple[int, int]:
    """MoveTo(1) + LineTo(n-1) + ClosePath; cursor returns to the ring start."""
    cursor_x, cursor_y = _emit_line_commands(out, q, cursor_x, cursor_y)
    out += _varint((1 << 3) | _CLOSEPATH)
    return q[0][0], q[0][1]


# ─── clipping (pure-python fallback when shapely is unavailable) ────────────


def _edge_intersect(a: Sequence[float], b: Sequence[float], v: float, axis: int) -> Sequence[float]:
    da, db = a[axis], b[axis]
    if da == db:
        return b
    t = (v - da) / (db - da)
    return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))


def _clip_polygon_rect(pts: Sequence[Sequence[float]], x0: float, y0: float, x1: float, y1: float) -> List[Tuple[float, float]]:
    """Sutherland–Hodgman clip of a ring against the (convex) rect."""
    if len(pts) < 3:
        return []
    cur = list(pts)
    for v, keep_ge, axis in (
        (x0, True, 0),
        (x1, False, 0),
        (y0, True, 1),
        (y1, False, 1),
    ):
        if len(cur) < 3:
            return []
        nxt = []
        prev = cur[-1]
        prev_in = (prev[axis] >= v) if keep_ge else (prev[axis] <= v)
        for p in cur:
            pin = (p[axis] >= v) if keep_ge else (p[axis] <= v)
            if pin:
                if not prev_in:
                    nxt.append(_edge_intersect(prev, p, v, axis))
                nxt.append(p)
            elif prev_in:
                nxt.append(_edge_intersect(prev, p, v, axis))
            prev, prev_in = p, pin
        cur = nxt
    return cur


def _clip_segment_lb(a: Sequence[float], b: Sequence[float], x0: float, y0: float, x1: float, y1: float) -> Optional[Tuple[float, float]]:
    """Liang–Barsky: clip segment a→b to the rect; None if fully outside."""
    ax, ay = a
    bx, by = b
    dx = bx - ax
    dy = by - ay
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
        if p == 0:
            if q < 0:
                return None
        else:
            r = q / p
            if p < 0:
                if r > t1:
                    return None
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return None
                if r < t1:
                    t1 = r
    if t1 < t0:
        return None
    return (ax + t0 * dx, ay + t0 * dy), (ax + t1 * dx, ay + t1 * dy)


def _same_point(a: Sequence[float], b: Sequence[float], eps: float = 1e-9) -> bool:
    return abs(a[0] - b[0]) <= eps and abs(a[1] - b[1]) <= eps


def _clip_polyline_lb(pts: Sequence[Sequence[float]], x0: float, y0: float, x1: float, y1: float) -> List[List[Tuple[float, float]]]:
    """Clip a polyline to the rect; returns a list of clipped polylines."""
    if len(pts) < 2:
        return []
    runs = []
    cur = []
    for i in range(len(pts) - 1):
        seg = _clip_segment_lb(pts[i], pts[i + 1], x0, y0, x1, y1)
        if seg is None:
            if cur:
                runs.append(cur)
                cur = []
            continue
        ca, cb = seg
        if not cur:
            cur = [ca, cb]
        elif _same_point(cur[-1], ca):
            cur.append(cb)
        else:
            runs.append(cur)
            cur = [ca, cb]
    if cur:
        runs.append(cur)
    return runs


# ─── geometry encoding ──────────────────────────────────────────────────────


def _encode_points(points: Iterable[Tuple[float, float]], z: int, x: int, y: int) -> Optional[bytes]:
    """Encode Point/MultiPoint coordinates; None if nothing falls inside the tile.

    Behavior matches V1: points are clipped to [tile_x*256, (tile_x+1)*256) ×
    [tile_y*256, (tile_y+1)*256) in zoom-z pixels and clamped to [0, extent-1].
    """
    scale = _EXTENT / 256.0
    out = bytearray()
    cursor_x = 0
    cursor_y = 0
    wrote = False
    for pt in points:
        try:
            lon, lat = pt[0], pt[1]
        except (TypeError, IndexError, ValueError):
            continue
        if lon is None or lat is None:
            continue
        if not (math.isfinite(lon) and math.isfinite(lat)):
            continue
        try:
            px_x, px_y = _project(lon, lat, z)
        except (ValueError, ZeroDivisionError, OverflowError):
            continue
        if not (x * 256 <= px_x < (x + 1) * 256 and y * 256 <= px_y < (y + 1) * 256):
            continue
        ex = min(int(round((px_x - x * 256) * scale)), _EXTENT - 1)
        ey = min(int(round((px_y - y * 256) * scale)), _EXTENT - 1)
        out += _varint((1 << 3) | _MOVETO)  # MoveTo, count=1
        out += _varint(_zigzag32(ex - cursor_x))
        out += _varint(_zigzag32(ey - cursor_y))
        cursor_x, cursor_y = ex, ey
        wrote = True
    return bytes(out) if wrote else None


def _encode_parts(parts: Sequence[Tuple[str, Optional[str], object]], is_poly: bool, z: int, x: int, y: int) -> Optional[bytes]:
    """Encode line/ring parts given in z0 world pixels into MVT commands."""
    out = bytearray()
    cursor_x = 0
    cursor_y = 0
    wrote = False
    factor = 1 << z
    for kind, role, coords in parts:
        if kind == "ring":
            if not is_poly:
                continue
            ring = _normalize_ring(coords)
            if ring is None:
                continue
            ring = _orient_ring(ring, exterior=(role == "exterior"))
            q = _quantize_ring(ring, factor, x, y)
            if q is None:
                continue
            cursor_x, cursor_y = _emit_ring_commands(out, q, cursor_x, cursor_y)
            wrote = True
        elif kind == "line":
            if is_poly:
                continue
            q = _quantize_line(coords, factor, x, y)
            if len(q) < 2:
                continue
            cursor_x, cursor_y = _emit_line_commands(out, q, cursor_x, cursor_y)
            wrote = True
    return bytes(out) if wrote else None


def _shapely_parts(geom: object) -> Iterator[Tuple[str, Optional[str], List[Sequence[float]]]]:
    """Yield (kind, role, coords) from a clipped shapely geometry (z0 px)."""
    gt = geom.geom_type
    if gt == "LineString":
        yield ("line", None, list(geom.coords))
    elif gt == "MultiLineString":
        for line in geom.geoms:
            yield ("line", None, list(line.coords))
    elif gt == "Polygon":
        yield ("ring", "exterior", list(geom.exterior.coords))
        for hole in geom.interiors:
            yield ("ring", "hole", list(hole.coords))
    elif gt == "MultiPolygon":
        for poly in geom.geoms:
            yield ("ring", "exterior", list(poly.exterior.coords))
            for hole in poly.interiors:
                yield ("ring", "hole", list(hole.coords))
    elif gt == "GeometryCollection":
        for g in geom.geoms:
            yield from _shapely_parts(g)


def _simplify_and_project(gtype: str, geom_lonlat: object, geom_z0: object, z: int) -> object:
    """Return the z0 world-px geometry to clip, reusing cached projections.

    The geometry construction and (for high zoom) the z0 projection are the
    expensive parts of the encode hot path; this function lets an index that
    already built both reuse them instead of redoing the work per tile.

    ``geom_lonlat`` is the lon/lat shapely geometry (always required: the
    simplify tolerance is zoom-dependent and applied in lon/lat space, and the
    is_valid gate runs against it). ``geom_z0`` is the cached z0 projection of
    the *unsimplified* lon/lat geometry, or None when the caller has no index
    (then it is rebuilt on demand at z >= _SIMPLIFY_MAX_ZOOM).

    Output is identical regardless of whether geom_z0 is cached or rebuilt:
    projection is homogeneous in z, so transform(geom_lonlat) is exactly what
    the z >= threshold path emits. Returns None when the feature must be dropped
    (empty / invalid polygon / degenerate simplification).
    """
    is_poly = gtype in _IS_POLY
    if geom_lonlat is None or geom_lonlat.is_empty:
        return None
    if is_poly and not geom_lonlat.is_valid:
        # never emit self-intersecting polygons
        logger.debug("mvt: skipping invalid %s feature", gtype)
        return None
    if z >= _SIMPLIFY_MAX_ZOOM:
        # no simplification: reuse the cached z0 geometry (or rebuild it once).
        # An exception here propagates to the encode guards above, which
        # fall back to the pure-python encoder — matching the pre-refactor
        # behavior exactly. (Index callers never reach this line: they pass a
        # cached geom_z0 and return above.)
        if geom_z0 is not None:
            return geom_z0
        return shapely.transform(geom_lonlat, _transform_z0)
    projected = geom_z0 if geom_z0 is not None else shapely.transform(geom_lonlat, _transform_z0)
    # Half a display pixel in the z0 world plane, independent of latitude.
    simplified = projected.simplify(2.0 ** -(z + 1), preserve_topology=True)
    if simplified.is_empty:
        return None
    return simplified if not is_poly or simplified.is_valid else projected


def _clip_and_encode(geom: object, is_poly: bool, z: int, x: int, y: int) -> Optional[bytes]:
    """Clip a z0 geometry to the tile rect and encode it; None if nothing inside."""
    if geom is None:
        return None
    clipped = geom.intersection(shapely.geometry.box(*_tile_rect_z0(z, x, y)))
    if clipped.is_empty:
        return None
    return _encode_parts(_shapely_parts(clipped), is_poly, z, x, y)


def _encode_line_polygon_shapely(gtype: str, coords: object, z: int, x: int, y: int) -> Optional[bytes]:
    """Line/Polygon encode from raw GeoJSON coords (no index to reuse from).

    Constructs the lon/lat shapely geometry and lets ``_simplify_and_project``
    rebuild the z0 projection on demand. This is the path used by the public
    ``encode_tile``; the index-aware path uses ``_encode_line_polygon_from_geoms``.
    """
    geom_lonlat = _shapely_geom_from_coords(gtype, coords)
    geom = _simplify_and_project(gtype, geom_lonlat, None, z)
    return _clip_and_encode(geom, gtype in _IS_POLY, z, x, y)


def _encode_line_polygon_from_geoms(
    gtype: str, geom_lonlat: object, geom_z0: object, z: int, x: int, y: int
) -> Optional[bytes]:
    """Line/Polygon encode reusing a feature's pre-built shapely geometries.

    ``geom_lonlat`` / ``geom_z0`` come from the spatial index (built once per
    ref), so no GeoJSON→Shapely construction happens per tile and the z0
    projection is reused at z >= _SIMPLIFY_MAX_ZOOM. Output is byte-identical to
    ``_encode_line_polygon_shapely`` for the same input coordinates.
    """
    geom = _simplify_and_project(gtype, geom_lonlat, geom_z0, z)
    return _clip_and_encode(geom, gtype in _IS_POLY, z, x, y)


def _encode_line_polygon_pure(gtype: str, coords: object, z: int, x: int, y: int) -> Optional[bytes]:
    """Line/Polygon encode without shapely: pure-python clipping, no simplify."""
    parts = _geometry_parts(gtype, coords)
    rect = _tile_rect_z0(z, x, y)
    out = bytearray()
    cursor_x = 0
    cursor_y = 0
    wrote = False
    factor = 1 << z
    is_poly = gtype in _IS_POLY
    for kind, role, part in parts:
        if kind == "ring":
            if not is_poly:
                continue
            projected = [_project(lon, lat, 0) for lon, lat in part if _finite_pair(lon, lat)]
            clipped = _clip_polygon_rect(projected, *rect)
            ring = _normalize_ring(clipped)
            if ring is None:
                continue
            ring = _orient_ring(ring, exterior=(role == "exterior"))
            q = _quantize_ring(ring, factor, x, y)
            if q is None:
                continue
            cursor_x, cursor_y = _emit_ring_commands(out, q, cursor_x, cursor_y)
            wrote = True
        elif kind == "line":
            if is_poly:
                continue
            projected = [_project(lon, lat, 0) for lon, lat in part if _finite_pair(lon, lat)]
            for run in _clip_polyline_lb(projected, *rect):
                q = _quantize_line(run, factor, x, y)
                if len(q) < 2:
                    continue
                cursor_x, cursor_y = _emit_line_commands(out, q, cursor_x, cursor_y)
                wrote = True
    return bytes(out) if wrote else None


def _encode_line_polygon_piece(gtype: str, coords: object, z: int, x: int, y: int) -> Optional[bytes]:
    """Encode one line/polygon piece via the shapely or pure-python path."""
    if _SHAPELY:
        try:
            return _encode_line_polygon_shapely(gtype, coords, z, x, y)
        except Exception:
            logger.warning("mvt: shapely encode failed, using pure-python fallback", exc_info=True)
    return _encode_line_polygon_pure(gtype, coords, z, x, y)


def _encode_geometry_pieces(gtype: str, coords: object, z: int, x: int, y: int) -> List[bytes]:
    """Encode one feature geometry into one or more MVT geometry byte groups.

    Issue #598: AM-crossing lines/polygons are split at the antimeridian
    first (RFC 7946 §3.1.9) so each piece projects onto its own side of the
    world instead of a world-spanning arc. Each piece is returned as its own
    byte group so the caller can emit it as a separate feature record — MVT
    MoveTo deltas are relative to the feature's cursor, and concatenating
    pieces into one geometry would make the second piece's commands decode
    relative to the first piece's cursor position. Non-crossing input yields
    a single group, byte-identical to the pre-split encoding.
    """
    if coords is None:
        # Malformed feature (supported type but null coordinates): skip it
        # instead of crashing the whole tile encode.
        return []
    if gtype in _IS_POINT:
        pts = coords if gtype == "MultiPoint" else [coords]
        gb = _encode_points(pts, z, x, y)
        return [gb] if gb else []
    if gtype in _IS_LINE or gtype in _IS_POLY:
        out = []
        for piece_gtype, piece_coords in _antimeridian_pieces(gtype, coords):
            gb = _encode_line_polygon_piece(piece_gtype, piece_coords, z, x, y)
            if gb:
                out.append(gb)
        return out
    return []


MAX_TILE_FEATURES = 50_000


class TileFeatureBudgetExceeded(ValueError):
    """A tile needs subdivision before it can be encoded within its budget."""


# ─── public encode API ──────────────────────────────────────────────────────


def extract_features(data: object) -> List[dict]:
    """Extract GeoJSON feature dicts from ref-data shapes.

    Accepts a bare FeatureCollection, {"geojson": FC} or
    {"type": "poi_query", "geojson": FC}. Geometry-less entries are dropped.
    """
    fc = data
    if isinstance(data, dict):
        nested = data.get("geojson")
        if isinstance(nested, dict):
            fc = nested
    if not isinstance(fc, dict) or fc.get("type") != "FeatureCollection":
        return []
    return [
        f
        for f in fc.get("features", [])
        if isinstance(f, dict) and isinstance(f.get("geometry"), dict)
    ]


def _to_feature_dicts(features_data: object) -> List[dict]:
    """Normalize encode_tile input into a list of GeoJSON feature dicts."""
    if isinstance(features_data, dict):
        fc = features_data.get("geojson", features_data)
        if isinstance(fc, dict) and fc.get("type") == "FeatureCollection":
            return [item if isinstance(item, dict) else {} for item in fc.get("features", [])]
        return []
    if isinstance(features_data, (list, tuple)):
        out = []
        for item in features_data:
            if isinstance(item, dict):
                out.append(item)
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                # legacy point format: ((lon, lat), properties)
                coord, props = item
                if (
                    isinstance(coord, (list, tuple))
                    and len(coord) >= 2
                    and coord[0] is not None
                    and coord[1] is not None
                ):
                    out.append(
                        {
                            "type": "Feature",
                            "geometry": {"type": "Point", "coordinates": [coord[0], coord[1]]},
                            "properties": props or {},
                        }
                    )
        return out
    return []


def _type_id_for(gtype: str) -> Optional[int]:
    if gtype in _IS_POINT:
        return _GT_POINT
    if gtype in _IS_LINE:
        return _GT_LINESTRING
    if gtype in _IS_POLY:
        return _GT_POLYGON
    return None


def _assemble_mvt(records: List[Tuple[int, bytes, Dict[str, Any]]]) -> bytes:
    """Assemble the final MVT tile bytes from encoded feature records.

    Each record is ``(type_id, geometry_bytes, properties, feature_id)`` —
    ``feature_id``（MVT field 1）仅对无链内稳定 id 的要素非 None（位置 id
    = FC 自然索引+1）。Property keys and values are deduplicated in
    first-seen order, exactly as the wire format requires. Returns b"" when no
    feature produced geometry (a valid empty tile message with no layer).
    """
    if len(records) > MAX_TILE_FEATURES:
        raise TileFeatureBudgetExceeded("tile feature budget exceeded; zoom in")
    keys: List[str] = []
    key_idx: Dict[str, int] = {}
    values: List[bytes] = []
    value_idx: Dict[bytes, int] = {}

    def _k(k: str) -> int:
        if k not in key_idx:
            key_idx[k] = len(keys)
            keys.append(k)
        return key_idx[k]

    def _v(encoded: bytes) -> int:
        if encoded not in value_idx:
            value_idx[encoded] = len(values)
            values.append(encoded)
        return value_idx[encoded]

    feature_msgs: List[bytes] = []
    for record in records:
        type_id, geom_bytes, props = record[0], record[1], record[2]
        fid = record[3] if len(record) > 3 else None
        tags: List[int] = []
        for k, v in (props or {}).items():
            encoded = _encode_value(v)
            if encoded is None:
                continue
            tags.append(_k(k))
            tags.append(_v(encoded))
        feature_msgs.append(_encode_feature(geom_bytes, tags, type_id, feature_id=fid))

    if not feature_msgs:
        return b""  # empty tile: valid empty message (no layer)

    layer = bytearray()
    layer += _field(15, _VARINT) + _varint(2)          # version=2
    layer += _string_field(1, _LAYER_NAME)             # name="data"
    for fm in feature_msgs:
        layer += _field(2, _BYTES) + _varint(len(fm)) + fm
    for k in keys:
        layer += _string_field(3, k)
    for v in values:
        layer += _field(4, _BYTES) + _varint(len(v)) + v
    layer += _field(5, _VARINT) + _varint(_EXTENT)     # extent=4096

    tile = _field(3, _BYTES) + _varint(len(layer)) + bytes(layer)
    return bytes(tile)


def encode_tile(features_data: object, z: int, x: int, y: int, natural_indices: object=None) -> bytes:
    """Encode features into a raw (uncompressed) MVT tile for (z, x, y).

    ``features_data`` may be a list of GeoJSON feature dicts, a bare
    FeatureCollection, a wrapped ref-data shape ({"geojson": ...}) or the
    legacy point list [((lon, lat), props), ...]. Returns a valid (possibly
    empty) tile: b"" when nothing falls inside the tile.

    This is the coordinate-based path: it parses GeoJSON coordinates into
    shapely geometries on each call. The index-aware path
    (``encode_tile_from_index``) reuses geometries already built by the spatial
    index and produces byte-identical output.

    ``natural_indices``（可选，与输入要素列表平行）：各要素在源 FC 里的
    自然索引 —— 子集调用（index 回退路径）必须显式传入，位置 id（MVT
    field 1）才与全量路径一致；缺省按输入列表枚举（全量输入时即自然序）。
    """
    features = _to_feature_dicts(features_data)
    indices = natural_indices if natural_indices is not None else range(len(features))
    records: List[Tuple[int, bytes, Dict[str, Any], Optional[int]]] = []
    for natural_index, f in zip(indices, features):
        if len(records) >= MAX_TILE_FEATURES:
            raise TileFeatureBudgetExceeded("tile feature budget exceeded; zoom in")
        geometry = f.get("geometry")
        if not isinstance(geometry, dict):
            continue
        gtype = geometry.get("type")
        coords = geometry.get("coordinates")
        if gtype == "GeometryCollection":
            logger.warning("mvt: GeometryCollection features are not encoded, skipping")
            continue
        if gtype not in _SUPPORTED_TYPES:
            continue
        type_id = _type_id_for(gtype)
        if type_id is None:
            continue
        props = f.get("properties") or {}
        fid = _positional_feature_id(f, natural_index)
        # Issue #598: an AM-crossing geometry may yield several pieces; each
        # is emitted as its own feature record (cursor-relative MVT commands),
        # carrying the same feature id (同一要素的分裂件，同 id 正确).
        for geom_bytes in _encode_geometry_pieces(gtype, coords, z, x, y):
            records.append((type_id, geom_bytes, props, fid))
    return _assemble_mvt(records)


def encode_point_tile(
    features: List[Tuple[Tuple[float, float], Dict[str, Any]]],
    z: int,
    x: int,
    y: int,
) -> bytes:
    """Backward-compat wrapper: [(lon, lat), properties] → MVT tile.

    Equivalent to V1's encode_point_tile; delegates to encode_tile with the
    legacy point list format.
    """
    return encode_tile(features, z, x, y)


def encode_tile_from_index(entry: "SpatialIndexEntry", z: int, x: int, y: int) -> bytes:
    """Encode a tile reusing a spatial index's pre-built geometries.

    This is the Data Plane hot path: STRtree candidates come with their already
    projected shapely geometries, so the per-tile GeoJSON→Shapely construction
    and (at z >= _SIMPLIFY_MAX_ZOOM) the z0 projection are eliminated — that
    work happens once at index-build time. Output is byte-identical to
    ``encode_tile(entry.query_tile(z, x, y), z, x, y)``.

    Points still read their coordinates from the feature dict (their projection
    is cheap scalar math, no shapely construction). Falls back to the raw
    ``encode_tile`` path when the index has no prepared shapely geometries
    (shapely unavailable).
    """
    if not _SHAPELY or entry.geoms is None:
        indices = entry._candidate_indices(z, x, y)
        return encode_tile(
            [entry.features[i] for i in indices], z, x, y, natural_indices=[entry.natural_indices[i] for i in indices]
        )
    records: List[Tuple[int, bytes, Dict[str, Any], Optional[int]]] = []
    candidates = entry.query_candidates_indexed(z, x, y)
    if len(candidates) > MAX_TILE_FEATURES:
        raise TileFeatureBudgetExceeded("tile feature budget exceeded; zoom in")
    for natural_index, (feature, geom_lonlat, geom_z0, crosses_am) in candidates:
        geometry = feature.get("geometry")
        gtype = geometry.get("type") if isinstance(geometry, dict) else None
        # GeometryCollections and unsupported types are excluded at index-build
        # time, so this guard is defensive only (no warning, unlike encode_tile
        # which receives arbitrary user input).
        if gtype == "GeometryCollection" or gtype not in _SUPPORTED_TYPES:
            continue
        type_id = _type_id_for(gtype)
        if type_id is None:
            continue
        props = feature.get("properties") or {}
        fid = _positional_feature_id(feature, natural_index)
        if gtype in _IS_POINT:
            coords = geometry.get("coordinates")
            pts = coords if gtype == "MultiPoint" else [coords]
            geom_bytes = _encode_points(pts, z, x, y)
            if geom_bytes is not None:
                records.append((type_id, geom_bytes, props, fid))
        else:
            coords = geometry.get("coordinates") if isinstance(geometry, dict) else None
            # #1003: AM-crossing flag precomputed at index-build time; the old
            # per-candidate _crosses_antimeridian scan walked every vertex of
            # every candidate on every tile request.
            if crosses_am and coords is not None:
                # Issue #598: the cached z0 projection of an unsplit
                # AM-crossing geometry is unusable (it spans the world
                # interior and renders as a world-spanning arc). Route through
                # the coordinate path, which splits at the meridian
                # (RFC 7946 §3.1.9) and may emit several records. Only
                # affects the rare AM-crossing features; the cached-geometry
                # fast path below is unchanged.
                for geom_bytes in _encode_geometry_pieces(gtype, coords, z, x, y):
                    records.append((type_id, geom_bytes, props, fid))
            else:
                try:
                    geom_bytes = _encode_line_polygon_from_geoms(gtype, geom_lonlat, geom_z0, z, x, y)
                except Exception:
                    # Mirror _encode_geometry_pieces' resilience: a pathological
                    # geometry that survives index build but fails shapely
                    # simplify/intersect falls back to the coordinate path
                    # (which itself degrades to the pure-python encoder) rather
                    # than failing the whole tile.
                    logger.warning("mvt: shapely encode failed, using pure-python fallback", exc_info=True)
                    geom_bytes = None
                    for gb in _encode_geometry_pieces(gtype, coords, z, x, y):
                        records.append((type_id, gb, props, fid))
                if geom_bytes is not None:
                    records.append((type_id, geom_bytes, props, fid))
    return _assemble_mvt(records)


# ─── spatial index ──────────────────────────────────────────────────────────


class SpatialIndexEntry:
    """Immutable per-(session_id, ref_id) index over feature dicts.

    ``geoms`` are shapely geometries in z0 world pixels (world = 256); the
    query box is the tile rect in the same space, so one index serves every
    zoom (projection is homogeneous in z). ``geoms_lonlat`` are the matching
    lon/lat shapely geometries (retained so tile encoding can apply the
    zoom-dependent simplification in lon/lat space without re-parsing the
    GeoJSON coordinates). Retaining both arrays roughly doubles the index's
    per-ref geometry memory vs. the z0-only design; this is the deliberate
    trade-off for eliminating per-tile reconstruction, and stays bounded by the
    per-(session, ref) byte and entry count LRU. ``bounds`` are plain z0-px bboxes
    used by the no-shapely full-scan fallback. ``geoms`` / ``geoms_lonlat`` /
    ``crosses_am`` are None when shapely is unavailable.
    """

    __slots__ = (
        "key", "features", "geoms", "geoms_lonlat", "crosses_am",
        "tree", "bounds", "estimated_bytes", "id_index", "natural_indices", "source_features",
    )

    def __init__(self, key: Tuple[str, str], features: List[dict], geoms: object, geoms_lonlat: object, crosses_am: List[bool], tree: object, bounds: object,
                 estimated_bytes: int = 0, natural_indices: object=None, source_features: object=None) -> None:
        self.natural_indices = list(range(len(features))) if natural_indices is None else natural_indices
        self.source_features = features if source_features is None else source_features
        self.key = key
        self.features = features
        self.geoms = geoms
        self.geoms_lonlat = geoms_lonlat
        # #1003: antimeridian-crossing flag per feature (parallel to
        # ``features``), precomputed once here so the per-tile hot path reads a
        # bool instead of rescanning every candidate's coordinates.
        self.crosses_am = crosses_am
        self.tree = tree
        self.bounds = bounds
        self.estimated_bytes = estimated_bytes
        # 链内稳定 id → 自然索引（懒构建，first-wins；重复 id 的寻址语义 =
        # 首中即返，与 layer.py::_find_feature_by_id 一致）。单要素详情端点
        # 用它把 O(n) 线性扫降为 O(1)。
        self.id_index: Optional[Dict[str, int]] = None

    def _candidate_indices(self, z: int, x: int, y: int) -> List[int]:
        """Insertion-ordered feature indices whose bbox intersects the tile."""
        x0, y0, x1, y1 = _tile_rect_z0(z, x, y)
        if self.tree is not None:
            return [int(i) for i in np.sort(np.atleast_1d(
                self.tree.query(shapely.geometry.box(x0, y0, x1, y1))))]
        return [
            i for i, b in enumerate(self.bounds)
            if b[0] <= x1 and b[2] >= x0 and b[1] <= y1 and b[3] >= y0
        ]

    def query_tile(self, z: int, x: int, y: int) -> List[dict]:
        """Features whose bbox intersects the tile (exact filter at encode).

        Results keep the original feature order (STRtree returns spatially
        sorted indices; re-sorting restores insertion order).
        """
        return [self.features[i] for i in self._candidate_indices(z, x, y)]

    def query_candidates(self, z: int, x: int, y: int) -> List[Tuple[dict, object, object, bool]]:
        """Prepared ``(feature, geom_lonlat, geom_z0, crosses_am)`` for each
        bbox-hit candidate.

        Insertion-ordered (parallel to ``query_tile``). Only valid when
        ``geoms`` is set (shapely available); callers gate on that.
        """
        return [
            (self.features[i], self.geoms_lonlat[i], self.geoms[i], self.crosses_am[i])
            for i in self._candidate_indices(z, x, y)
        ]

    def query_candidates_indexed(self, z: int, x: int, y: int) -> List[Tuple[int, Tuple[dict, object, object, bool]]]:
        """同 ``query_candidates``，但携带 (natural_index, tuple) —— 瓦片编码
        需要自然索引推导位置 id（MVT field 1，仅无链内 id 的要素）。"""
        return [
            (self.natural_indices[i], (self.features[i], self.geoms_lonlat[i], self.geoms[i], self.crosses_am[i]))
            for i in self._candidate_indices(z, x, y)
        ]

    def feature_id_index(self) -> Dict[str, int]:
        """链内稳定 id → 自然索引（懒构建一次；并发重复构建幂等无害）。"""
        if self.id_index is None:
            index: Dict[str, int] = {}
            for i, f in enumerate(self.features):
                sid = _chain_stable_id(f)
                if sid is not None and sid not in index:
                    index[sid] = i
            self.id_index = index
        return self.id_index


def _pure_bounds(gtype: str, coords: object) -> Optional[Tuple[float, float, float, float]]:
    """Bbox in z0 world px computed without shapely; None for bad coords."""
    parts = _geometry_parts(gtype, coords)
    minx = miny = math.inf
    maxx = maxy = -math.inf
    count = 0
    for _kind, _role, part in parts:
        for lon, lat in part:
            # R2F-1: skip non-finite vertices (same guard as the pure encoder)
            # — a NaN y silently "passes" the clamp comparisons, and its finite
            # x would still enter the bbox, producing an oversized envelope.
            if not _finite_pair(lon, lat):
                continue
            px, py = _project(lon, lat, 0)
            if px < minx:
                minx = px
            if px > maxx:
                maxx = px
            if py < miny:
                miny = py
            if py > maxy:
                maxy = py
            count += 1
    if count == 0 or not all(math.isfinite(v) for v in (minx, miny, maxx, maxy)):
        return None
    return (minx, miny, maxx, maxy)


def build_spatial_index_entry(key: Tuple[str, str], data: object) -> SpatialIndexEntry:
    """Build a spatial index entry for (session_id, ref_id) from raw ref data.

    Each kept feature's lon/lat shapely geometry and its z0 projection are
    retained (parallel to ``features``) so that tile encoding can reuse them
    instead of re-parsing coordinates and re-projecting per tile request. The
    per-feature antimeridian-crossing flag is likewise precomputed once here
    (#1003): it is invariant per feature but was previously rescanned from the
    coordinates on every tile request for every candidate.
    """
    if data is None:
        raise RefDataUnavailableError(f"ref data unavailable for index build: {key}")
    fc = data.get("geojson", data) if isinstance(data, dict) else {}
    features = fc.get("features", []) if isinstance(fc, dict) and fc.get("type") == "FeatureCollection" else []
    natural_indices = []
    geoms: List[Any] = []
    geoms_lonlat: List[Any] = []
    crosses_am: List[bool] = []
    bounds: List[Tuple[float, float, float, float]] = []
    kept: List[dict] = []
    for natural_index, f in enumerate(features):
        if not isinstance(f, dict):
            continue
        g = f.get("geometry")
        gtype = g.get("type") if isinstance(g, dict) else None
        coords = g.get("coordinates") if isinstance(g, dict) else None
        if gtype == "GeometryCollection" or gtype not in _SUPPORTED_TYPES:
            continue
        if _SHAPELY:
            geom = _shapely_geom_from_coords(gtype, coords)
            if geom is None or geom.is_empty:
                continue
            try:
                geom_z0 = shapely.transform(geom, _transform_z0)
                b = geom_z0.bounds
                if b is None or not np.isfinite(b).all():
                    continue
            except Exception:
                continue
            geoms_lonlat.append(geom)
            geoms.append(geom_z0)
            crosses = bool(_crosses_antimeridian(gtype, coords))
            bounds.append((0.0, b[1], 256.0, b[3]) if crosses else tuple(b))
            crosses_am.append(crosses)
        else:  # pragma: no cover - no-shapely environments
            b = _pure_bounds(gtype, coords)
            if b is None:
                continue
            bounds.append(b)
        kept.append(f)
        natural_indices.append(natural_index)
    tree = None
    if _SHAPELY and geoms:
        try:
            tree = shapely.STRtree([
                shapely.geometry.box(*bounds[i]) if crosses_am[i] else geom
                for i, geom in enumerate(geoms)
            ])
        except Exception:  # pragma: no cover - defensive
            tree = None

    # Calculate estimated memory footprint for size-aware cache budgeting.
    # Issue #395: the old per-feature constant (~350 B) under-counted complex
    # polygons by 100x+ (a 100k-vertex polygon retains ~6-10 MB of Python
    # coordinate objects + two shapely copies), so the byte LRU never actually
    # capped memory. Estimate from the real payload instead: JSON structural
    # bytes of the kept features (reusing the registry's walker) plus a
    # per-vertex term counting BOTH retained shapely copies. Done once at
    # insert time; the cache only stores the resulting scalar.
    from app.tools.registry import _estimate_json_bytes  # local import: keep mvt's import graph light

    vertex_count = 0
    if _SHAPELY and geoms:
        try:
            vertex_count = int(shapely.get_num_coordinates(geoms).sum()) + int(
                shapely.get_num_coordinates(geoms_lonlat).sum()
            )
        except Exception:  # pragma: no cover - defensive
            vertex_count = 0
    est_bytes = (
        _estimate_json_bytes(kept)
        + vertex_count * _COORD_OBJ_BYTES
        + len(kept) * _FEATURE_OBJ_BYTES
        + len(geoms) * _GEOM_OBJ_BYTES
        + len(geoms_lonlat) * _GEOM_OBJ_BYTES
        + len(bounds) * 80
        + len(kept) * 8  # crosses_am bool pointers (#1003)
        + 1024
    )
    return SpatialIndexEntry(
        key,
        kept,
        geoms if _SHAPELY else None,
        geoms_lonlat if _SHAPELY else None,
        crosses_am if _SHAPELY else None,
        tree,
        bounds,
        estimated_bytes=est_bytes, natural_indices=natural_indices, source_features=features,
    )


#: CONC MINOR-1：epoch 行的 prune 宽限期 —— bump 后 60s 内的行绝不允许被
#: prune（它们是在飞构建 insert 检查的拦截依据）。表仍然有界：超龄行在
#: 后续 prune 中必然被回收。
_EPOCH_PRUNE_GRACE_S = 60.0


class SpatialIndexCache:
    """Per-(session_id, ref_id) STRtree cache with bounded count & byte LRU eviction.

    Thread-safe (threading.Lock). Bounded by both maximum entry count (max_refs)
    and maximum total estimated bytes (max_bytes). The heavy build runs outside
    the lock (double-checked) and — R4a (audit 07 §6.1) — under a per-key
    singleflight: concurrent misses for one (session, ref) share ONE build
    instead of racing N times (each previously holding a 256MB-budget slot and
    an N×-amplified ref fetch). Follower wait is bounded (``wait_timeout`` →
    honest degrade to direct rebuild); builder exceptions propagate to waiters.

    失效语义：composite epoch ``(global_gen, per_key)`` — invalidate/overwrite
    bumps per-key, session-wide/clear bumps global; stale builds raise
    ``RefDataUnavailableError`` at insert time and are never cached. The
    singleflight is a pure optimization: correctness (no ghost resurrection)
    is enforced solely by the epoch guards, exactly as before.
    """

    def __init__(self, max_refs: int = 256, max_bytes: int = 256 * 1024 * 1024, max_entry_bytes: int = 64 * 1024 * 1024) -> None:
        self._max_refs = max_refs
        self._max_bytes = max_bytes
        self._max_entry_bytes = min(max_entry_bytes, max_bytes)
        self._entries: "OrderedDict[tuple, SpatialIndexEntry]" = OrderedDict()
        self._total_bytes = 0
        self._lock = threading.Lock()
        # P1-1: per-key generation counter, bumped on EVERY invalidation —
        # including when no entry exists yet, which is exactly the
        # invalidate-during-build window (build_fn holds the pre-invalidation
        # epoch; the insert-time check below then discards the stale build).
        # CONC MINOR-1（round1）：值带 ``bumped_at``（monotonic）—— epoch 行
        # 的 prune 只针对超过宽限期的旧行，刚刚 bump 的行绝不可删（删掉会让
        # 在飞构建的 insert 检查 ``get(key, 0)`` 重新读到 0，等于把拦截解除）。
        self._epochs: "Dict[tuple, Tuple[int, float]]" = {}
        # Session-wide/clear events bump a GLOBAL generation: they also affect
        # keys the per-key table has never seen (in-flight builds for
        # brand-new keys). Captures are (global, per_key) composites.
        self._global_gen = 0
        self._building: Dict[tuple, int] = {}
        # R4a: per-instance build dedup (thread context — get_or_build runs on
        # asyncio.to_thread workers). Instance-scoped so independent caches
        # (tests, alternate budgets) never share flight state. Overload above
        # max_inflight computes directly instead of queuing.
        self._build_flight = SingleFlight(max_inflight=128, wait_timeout=30.0)

    @property
    def total_bytes(self) -> int:
        with self._lock:
            return self._total_bytes

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def __iter__(self) -> Iterator[SpatialIndexEntry]:
        """Snapshot iteration over the cached entries (read-only introspection)."""
        with self._lock:
            return iter(list(self._entries.values()))

    def keys(self) -> List[Tuple[str, str]]:
        """Snapshot of the cache keys (read-only introspection)."""
        with self._lock:
            return list(self._entries.keys())

    def get(self, key: object) -> Optional[SpatialIndexEntry]:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            self._entries.move_to_end(key)
            return entry

    def get_or_build(self, key: Tuple[str, str], build_fn: object) -> SpatialIndexEntry:
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
                return entry
            build_epoch = (self._global_gen, self._epochs.get(key, (0, 0.0))[0])
            self._building[key] = self._building.get(key, 0) + 1
        # R4a: heavy work outside the lock AND deduplicated per key — concurrent
        # tile misses share one build_fn execution. Epoch guards below are
        # unchanged and per-caller: each waiter re-validates its own captured
        # epoch at insert time, so an invalidation during the shared build
        # still refuses the stale result for every participant.
        try:
            entry = self._build_flight.run(("spatial_index", *key), build_fn)
        except BaseException:
            with self._lock:
                self._building[key] -= 1
                if not self._building[key]:
                    del self._building[key]
            raise
        entry_bytes = getattr(entry, "estimated_bytes", 0)
        with self._lock:
            self._building[key] -= 1
            if not self._building[key]:
                del self._building[key]
            # P1-1: the authoritative payload was invalidated while this build
            # ran — inserting would resurrect ghost geometry derived from the
            # superseded payload. Raise so the caller refetches fresh data and
            # retries (the tile route's existing RefDataUnavailableError path).
            if (self._global_gen, self._epochs.get(key, (0, 0.0))[0]) != build_epoch:
                self._prune_epochs_locked()
                raise RefDataUnavailableError(
                    f"spatial index build staled by concurrent invalidation: {key}"
                )
            existing = self._entries.get(key)
            if existing is not None:
                return existing
            if entry_bytes > self._max_entry_bytes:
                return entry  # serve without flushing other tenants' hot refs
            self._entries[key] = entry
            self._prune_epochs_locked()
            self._entries.move_to_end(key)
            self._total_bytes += entry_bytes
            while (
                self._entries
                and (
                    len(self._entries) > self._max_refs
                    or self._total_bytes > self._max_bytes
                )
            ):
                _k, evicted = self._entries.popitem(last=False)
                self._total_bytes -= getattr(evicted, "estimated_bytes", 0)
            return entry

    def invalidate_ref(self, session_id: str, ref_id: str) -> bool:
        """Invalidate the spatial index entry for (session_id, ref_id).

        P1-1: bumps the key's build epoch even when no entry exists — the
        bump is what discards in-flight builds based on the superseded
        payload. Returns True when a materialized entry was removed.
        """
        key = (session_id, ref_id)
        with self._lock:
            prev = self._epochs.get(key)
            self._epochs[key] = ((prev[0] if prev else 0) + 1, time.monotonic())
            entry = self._entries.pop(key, None)
            if entry is not None:
                self._total_bytes -= getattr(entry, "estimated_bytes", 0)
                return True
            return False

    def _prune_epochs_locked(self) -> None:
        """Bound the epoch table: keep only keys that still hold an entry.

        Called on the insert path. An in-flight build whose epoch row was
        pruned simply sees 0 != captured and discards (safe over-invalidation).

        CONC MINOR-1（round1）：刚刚 bump（60s 宽限期内）的行**绝不 prune**
        —— 它正是某个在飞构建的拦截依据；删掉行会让 insert 检查重新读到
        缺省 0，恰好等于构建捕获的旧 epoch → 幽灵复活。只删「无 entry 且
        bump 已超龄」的行；表仍然有界（每行随时间必然超龄，后续 prune
        回收）。
        """
        if len(self._epochs) <= self._max_refs * 4:
            return
        now = time.monotonic()
        for k in [
            k for k, v in self._epochs.items()
            if k not in self._entries and k not in self._building and (now - v[1]) >= _EPOCH_PRUNE_GRACE_S
        ]:
            del self._epochs[k]

    def invalidate_session(self, session_id: str) -> int:
        """Invalidate all spatial index entries for session_id."""
        with self._lock:
            to_remove = [k for k in self._entries if k[0] == session_id]
            # In-flight keys are registered before leaving the lock. Invalidate
            # only this session, keeping other sessions' builds usable.
            affected = {key for key in (*self._epochs, *self._entries, *self._building) if key[0] == session_id}
            for key in affected:
                previous = self._epochs.get(key, (0, 0.0))[0]
                self._epochs[key] = (previous + 1, time.monotonic())
            removed = 0
            for k in to_remove:
                entry = self._entries.pop(k, None)
                if entry is not None:
                    self._total_bytes -= getattr(entry, "estimated_bytes", 0)
                    removed += 1
            return removed

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._total_bytes = 0
            self._epochs.clear()
            self._global_gen += 1  # invalidates every outstanding capture


# ─── tile LRU cache ─────────────────────────────────────────────────────────


class TileLRUCache:
    """Per-(session_id, ref_id, z, x, y) LRU cache of final gzip bytes.

    Bounded by entry count, max entry bytes, and total bytes; thread-safe.
    Session-isolated because session_id is part of the key.
    """

    def __init__(
        self,
        max_tiles: int = 4096,
        max_bytes: int = 256 * 1024 * 1024,
        max_entry_bytes: int = 4 * 1024 * 1024,
    ) -> None:
        self._max_tiles = max_tiles
        self._max_bytes = max_bytes
        self._max_entry_bytes = max_entry_bytes
        self._cache: "OrderedDict[tuple, bytes]" = OrderedDict()
        self._total_bytes = 0
        self._lock = threading.Lock()
        # P1-1: per-(session_id, ref_id) generation, bumped on every
        # invalidation; conditional puts refuse bytes computed from a
        # superseded payload generation.
        self._epochs: dict[tuple, int] = {}
        # Session-wide and cache-wide events bump a GLOBAL generation: they
        # affect keys the per-key table has never seen (an in-flight build for
        # a brand-new key has no epoch row). get_epoch returns
        # (global_gen, per_key_gen) so ANY global bump invalidates captures.
        self._global_gen = 0

    @property
    def total_bytes(self) -> int:
        with self._lock:
            return self._total_bytes

    def __len__(self) -> int:
        with self._lock:
            return len(self._cache)

    def get(self, key: object) -> Optional[bytes]:
        with self._lock:
            value = self._cache.get(key)
            if value is None:
                return None
            self._cache.move_to_end(key)
            return value

    def get_epoch(self, session_id: str, ref_id: str) -> tuple:
        """Current generation token for (session_id, ref_id) — capture before a
        build, pass back to :meth:`put_if_current` afterwards (P1-1). Composite
        of the global and per-key generations so session-wide/clear events
        also invalidate captures for keys with no epoch row yet."""
        with self._lock:
            return (self._global_gen, self._epochs.get((session_id, ref_id), 0))

    def put(self, key: object, value: bytes) -> None:
        self.put_if_current(key, value, self.get_epoch(key[0], key[1]))

    def put_if_current(self, key: object, value: bytes, expected_epoch: int) -> bool:
        """Insert only while (session_id, ref_id) is still at ``expected_epoch``.

        P1-1: a build/encode that raced with an overwrite/rollback must not
        cache (and the tile route must not serve) bytes derived from the
        superseded payload. Returns False (nothing inserted) on epoch mismatch.
        """
        if value is None or len(value) > self._max_entry_bytes or len(value) > self._max_bytes:
            return True  # oversized single entry: not cached (existing policy)
        with self._lock:
            current = (self._global_gen, self._epochs.get((key[0], key[1]), 0))
            if current != expected_epoch:
                return False
            old = self._cache.get(key)
            if old is not None:
                self._total_bytes -= len(old)
            self._cache[key] = value
            self._cache.move_to_end(key)
            self._total_bytes += len(value)
            while (
                self._cache
                and (
                    len(self._cache) > self._max_tiles
                    or self._total_bytes > self._max_bytes
                )
            ):
                _key, evicted = self._cache.popitem(last=False)
                self._total_bytes -= len(evicted)
            return True

    def invalidate_ref(self, session_id: str, ref_id: str) -> int:
        """Invalidate all cached tiles for (session_id, ref_id).

        P1-1: bumps the generation even when no tile bytes exist — the bump
        is what rejects in-flight encodes based on the superseded payload.
        """
        with self._lock:
            self._epochs[(session_id, ref_id)] = self._epochs.get((session_id, ref_id), 0) + 1
            to_remove = [k for k in self._cache if k[0] == session_id and k[1] == ref_id]
            removed = 0
            for k in to_remove:
                evicted = self._cache.pop(k, None)
                if evicted is not None:
                    self._total_bytes -= len(evicted)
                    removed += 1
            return removed

    def invalidate_session(self, session_id: str) -> int:
        """Invalidate all cached tiles for session_id (bumps generations, P1-1)."""
        with self._lock:
            self._global_gen += 1  # covers unseen/in-flight keys of this session
            to_remove = [k for k in self._cache if k[0] == session_id]
            removed = 0
            for k in to_remove:
                evicted = self._cache.pop(k, None)
                if evicted is not None:
                    self._total_bytes -= len(evicted)
                    removed += 1
            return removed

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
            self._total_bytes = 0
            self._epochs.clear()
            self._global_gen += 1  # invalidates every outstanding capture


# ─── single-flight dedup ────────────────────────────────────────────────────


class SingleFlightManager:
    """Dedupe concurrent same-key computations: waiters share the leader's result.

    Bounded: when max_inflight keys are already in flight, new callers fall
    through and compute directly instead of waiting. Thread-safe registration
    with an asyncio.Future as the shared result channel.

    CONC MINOR-3（round1）：等待者的等待是**有界且诚实降级**的（镜像线程版
    ``SingleFlight``）——leader 崩溃（含 CancelledError）或等待超过
    ``wait_timeout``（默认 30s，防 leader 挂死传染）时，等待者降级为直接
    ``coro_factory()`` 自行计算，绝不共享/吞掉 leader 的异常（leader 的
    CancelledError 是它自己任务的取消，传播给等待者等于取消无关任务）。
    等待者自身的取消原样传播（``return_fut`` 未完成即自身取消）。
    """

    def __init__(self, max_inflight: int = 512, wait_timeout: float = 30.0) -> None:
        self._max_inflight = max_inflight
        self._wait_timeout = max(0.0, float(wait_timeout))
        self._inflight: Dict[Any, "asyncio.Future"] = {}
        self._waiter_counts: Dict[Any, int] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        """Number of keys currently in flight (read-only introspection)."""
        with self._lock:
            return len(self._inflight)

    async def run(self, key: object, coro_factory: object) -> Any:
        """Run a coroutine once per key; concurrent same-key callers await it.

        ``coro_factory`` is a zero-arg callable returning a coroutine (or a
        coroutine itself).
        """
        with self._lock:
            fut = self._inflight.get(key)
            if fut is not None:
                # another request is computing this key: share its result
                self._waiter_counts[key] = self._waiter_counts.get(key, 0) + 1
                return_fut = fut
                direct = False
            elif len(self._inflight) >= self._max_inflight:
                # overloaded: compute directly, don't register / wait
                return_fut = None
                direct = True
            else:
                return_fut = None
                direct = False
                fut = asyncio.get_running_loop().create_future()
                self._inflight[key] = fut
                self._waiter_counts[key] = 0

        # NB: never await while holding the lock above — a suspended waiter
        # would block the leader's finally-pop and deadlock.
        if return_fut is not None:
            degraded = False
            try:
                try:
                    if self._wait_timeout > 0:
                        return await asyncio.wait_for(
                            asyncio.shield(return_fut), self._wait_timeout
                        )
                    return await asyncio.shield(return_fut)
                except asyncio.TimeoutError:
                    degraded = True  # leader 挂死 → 有界等待后诚实降级
                except BaseException as exc:  # noqa: BLE001
                    if isinstance(exc, asyncio.CancelledError) and asyncio.current_task().cancelling():
                        raise  # 等待者自身取消：原样传播（绝不吞）
                    degraded = True  # leader 崩溃 → 降级直接重算，不消费其异常
            finally:
                with self._lock:
                    if key in self._waiter_counts:
                        self._waiter_counts[key] = max(0, self._waiter_counts[key] - 1)
            assert degraded
            coro = coro_factory() if callable(coro_factory) else coro_factory
            return await coro

        coro = coro_factory() if callable(coro_factory) else coro_factory
        if direct:
            return await coro
        try:
            result = await coro
        except BaseException as exc:
            if not fut.done():
                fut.set_exception(exc)
                # 标记已检索 → 无 "Future exception was never retrieved" 警告；
                # 等待者仍会从 await 处看到异常并各自降级（见上方等待者路径）。
                _ = fut.exception()
            raise
        else:
            if not fut.done():
                fut.set_result(result)
            return result
        finally:
            with self._lock:
                self._inflight.pop(key, None)
                self._waiter_counts.pop(key, None)


# module-level singletons (bounded caches, one per process)
spatial_index_cache = SpatialIndexCache()
tile_lru_cache = TileLRUCache()
single_flight = SingleFlightManager()
