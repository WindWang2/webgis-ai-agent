"""GIS 数据文件解析服务"""
import contextlib
import json
import logging
import math
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, NoReturn, Optional, Tuple

import geopandas as gpd
import rasterio

if TYPE_CHECKING:  # 仅类型标注用；运行期 pandas 在调用点惰性导入
    import pandas as pd

logger = logging.getLogger(__name__)

# 支持的格式
VECTOR_FORMATS = {".geojson", ".json", ".shp", ".zip", ".kml", ".gpkg", ".csv"}
RASTER_FORMATS = {".tif", ".tiff"}
VECTOR_EXTENSIONS = {".shp", ".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx"}

# 文件大小限制 (字节)
MAX_VECTOR_SIZE = 50 * 1024 * 1024   # 50MB
MAX_RASTER_SIZE = 200 * 1024 * 1024  # 200MB

# CSV 经纬度列名候选
LNG_COLUMNS = {"lng", "lon", "long", "longitude", "x", "经度"}
LAT_COLUMNS = {"lat", "latitude", "y", "纬度"}

# OD 表（起 / 终点各带经纬度）没有单一的经纬度列对：列名按「角色前缀 +
# 经纬度词」识别（origin_lng / start_lat / fromLongitude / 起点经度 …）。
_OD_ROLE_ALIASES = {
    "origin": frozenset(
        {"origin", "start", "from", "source", "o", "起点", "出发", "出发点"}
    ),
    "destination": frozenset(
        {"destination", "dest", "end", "to", "target", "d", "终点", "到达", "到达点", "目的"}
    ),
}
# 中文列名没有分隔符：按已知词切分（长词在前，免得「出发点」被切成 出+起点）
_OD_CJK_TOKENS = (
    "出发点", "到达点", "起点", "终点", "出发", "到达", "目的", "经度", "纬度",
)

# 编码回退链（审计 R3，有界：只认解码错误，不做 chardet 猜测）：
# 请求编码解码失败 → 尝试链上下一个；链尾仍失败 → ParseError（400 + 修复建议）。
_CSV_ENCODING_FALLBACK = {"utf-8": "gb18030"}
# Shapefile 无 .cpg 时的 DBF 解码链（中文数据常见 GBK/GB18030）。
_SHAPEFILE_ENCODING_FALLBACK = ("gb18030", "utf-8")


# —— 不可信上传的 GDAL 驱动白名单（审查 G1/G2）——
# GDAL/OGR 按**内容**嗅探驱动而非扩展名：扩展名为 .geojson/.tif 的文件若内容是
# OGR VRT / GDAL VRT XML，会被 VRT 驱动打开并读取 <SrcDataSource>/<SourceFilename>
# 指向的任意服务器本地文件（或 /vsicurl/、http:// → SSRF），内容回显给上传者。
# 因此在把文件交给 GDAL 前，先按扩展名做不依赖 GDAL 的内容魔数校验，再用
# pyogrio.read_info 确认实际驱动在该扩展名的白名单内。
_VECTOR_DRIVER_ALLOWLIST: Dict[str, frozenset] = {
    ".geojson": frozenset({"GeoJSON", "GeoJSONSeq", "ESRIJSON", "TopoJSON"}),
    ".json": frozenset({"GeoJSON", "GeoJSONSeq", "ESRIJSON", "TopoJSON"}),
    ".kml": frozenset({"KML", "LIBKML"}),
    ".gpkg": frozenset({"GPKG"}),
    ".shp": frozenset({"ESRI Shapefile"}),
    ".zip": frozenset({"ESRI Shapefile"}),
}
_RASTER_DRIVERS = ("GTiff",)
# 出现在文件头部即拒绝的标记（VRT 数据源 / GDAL 虚拟文件系统 / XML DTD 实体）。
_FORBIDDEN_MARKERS = (
    b"<ogrvrtdatasource", b"<vrtdataset", b"/vsi", b"<!doctype", b"<!entity",
)
_SNIFF_BYTES = 65536
# shapefile zip 内禁止出现的成员（GDAL 虚拟数据源 / 其它可被嗅探打开的容器）
_ZIP_FORBIDDEN_MEMBER_EXTS = frozenset({".vrt"})


def _read_head(file_path: Path, n: int = _SNIFF_BYTES) -> bytes:
    try:
        with open(file_path, "rb") as f:
            return f.read(n)
    except OSError as e:
        raise ParseError(f"文件读取失败: {e}")


def _strip_bom_ws(head: bytes) -> bytes:
    for bom in (b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff"):
        if head.startswith(bom):
            head = head[len(bom):]
            break
    return head.lstrip()


def _check_untrusted_vector_content(file_path: Path, ext: str) -> None:
    """GDAL 打开前的内容校验：内容必须与扩展名对应的格式一致（G1/G2）。"""
    head = _read_head(file_path)
    body = _strip_bom_ws(head)
    if ext in {".geojson", ".json"}:
        # GeoJSON/EsriJSON/TopoJSON 均以 '{' 开头（GeoJSONSeq 可带 RS 0x1e 前缀）
        if body[:1] not in (b"{", b"\x1e"):
            raise ParseError("文件内容不是有效的 GeoJSON（应为 JSON 对象）")
        lowered = head.lower()
        if b"<ogrvrtdatasource" in lowered or b"<vrtdataset" in lowered:
            raise ParseError("文件内容不是有效的 GeoJSON")
    elif ext == ".kml":
        lowered = head.lower()
        for marker in _FORBIDDEN_MARKERS:
            if marker in lowered:
                raise ParseError(
                    "KML 文件包含不允许的内容（DOCTYPE/实体声明或虚拟数据源）"
                )
        if b"<kml" not in lowered and b":kml" not in lowered:
            raise ParseError("文件内容不是有效的 KML")
    elif ext == ".gpkg":
        if not head.startswith(b"SQLite format 3\x00"):
            raise ParseError("文件内容不是有效的 GeoPackage")
    elif ext == ".shp":
        if head[:4] != b"\x00\x00\x27\x0a":
            raise ParseError("文件内容不是有效的 Shapefile")
    elif ext == ".zip":
        pass  # 由 _validate_shapefile_zip 校验成员


def _check_detected_driver(file_path: Path, ext: str) -> Mapping[str, object]:
    """内容校验通过后，确认 GDAL 实际选用的驱动在白名单内（纵深防御）。

    返回 ``pyogrio.read_info`` 的元信息 —— 其 ``features`` 是头部计数（GPKG /
    Shapefile 零行读取；未知时 ≤0），调用方据此在读任何行之前做要素预算预检。
    """
    allowed = _VECTOR_DRIVER_ALLOWLIST.get(ext)
    if not allowed:
        return {}
    import pyogrio

    try:
        info: Mapping[str, object] = pyogrio.read_info(file_path)
    except Exception as e:  # noqa: BLE001 — 打不开交给后续读取报错
        raise ParseError(f"矢量文件读取失败: {e}")
    if info.get("driver") not in allowed:
        raise ParseError(
            f"文件格式与扩展名 {ext} 不符（检测到 {info.get('driver')}），已拒绝"
        )
    return info


def _check_untrusted_raster_content(file_path: Path) -> None:
    """栅格上传只接受 TIFF（含 BigTIFF）魔数 —— 拒绝 GDAL VRT 等伪装文件。"""
    head = _read_head(file_path, 8)
    if head[:4] not in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        raise ParseError("文件内容不是有效的 GeoTIFF")


def _quality_remediation(code: str) -> str:
    """引用 app/lib/data/quality.py 的修复建议文本（单一事实源，不复制）。"""
    from app.lib.data.quality import QualityIssueCode, _REMEDIATIONS

    try:
        return _REMEDIATIONS.get(QualityIssueCode(code), "")
    except ValueError:
        return ""


class ParseError(Exception):
    """数据解析错误"""
    pass


class ParseBudgetExceeded(ParseError):
    """解析资源预算超限（行数 / 要素数）—— 数据本身没错，是量超了。

    仍是 ``ParseError`` 子类：既有 ``except ParseError`` 调用方语义不变；上传
    路由据此映射 413 + typed code（普通解析错误仍是 400）。
    """

    def __init__(self, message: str, *, code: str, limit: int) -> None:
        super().__init__(message)
        self.code = code
        self.limit = limit


def _vector_row_budget() -> int:
    """矢量行 / 要素预算 —— 与导入工作台的提交预算同源（不复制数值）。

    惰性导入：``data_import`` 包在 ``__init__`` 期装载 service，其 discovery
    回依赖本模块，模块级导入会成环。
    """
    from app.services.data_import.budgets import COMMIT_ROW_LIMIT

    return COMMIT_ROW_LIMIT


def _over_row_budget(count: int, limit: int, *, subject: str) -> NoReturn:
    """行 / 要素数超预算：诚实失败，不静默截断（与导入工作台同码同口径）。"""
    raise ParseBudgetExceeded(
        f"{subject}超过上传预算 {limit}（检测到 {count}），已拒绝（不静默截断）；"
        "请分批或缩减数据",
        code="ROW_BUDGET_EXCEEDED",
        limit=limit,
    )


def _atomic_write_geojson(gdf: Any, output_path: Path) -> None:
    """GeoJSON 原子发布（#1634）：同目录隐藏 tmp + os.replace。

    上传请求内失败（异常中止/进程被杀）不遗留半成品 original.geojson ——
    下游按 output_path 直读，残缺文件会被当成完整解析结果服务。
    """
    tmp = output_path.with_name(f".{output_path.name}.tmp")
    try:
        gdf.to_file(tmp, driver="GeoJSON")
        os.replace(tmp, output_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _atomic_write_json(path: Path, payload: Any) -> None:
    """JSON 原子写（#1634；仓库原子写范式：同目录 tmp + fsync + os.replace）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _atomic_copy_file(src: Path, dst: Path) -> None:
    """文件原子复制（#1634 范式）：同目录 tmp + os.replace。

    非原子 copy2 在磁盘满/进程被杀时会在 dst 留下残缺文件；下游按
    output_path 直读，会把半截结果当成完整文件服务。
    """
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{dst.name}.", suffix=".tmp", dir=str(dst.parent),
    )
    os.close(fd)
    try:
        shutil.copy2(src, tmp_name)
        os.replace(tmp_name, dst)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _validate_shapefile_zip(file_path: Path) -> None:
    """Validate a zip archive contains a valid shapefile and is safe to process."""
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            names = zf.namelist()

            # Reject path traversal
            for name in names:
                if name.startswith("/") or ".." in name:
                    raise ParseError(f"Zip 包含不安全路径: {name}")
                if Path(name).suffix.lower() in _ZIP_FORBIDDEN_MEMBER_EXTS:
                    raise ParseError(f"Zip 包含不允许的文件类型: {name}")

            # Check required components
            extensions = {Path(n).suffix.lower() for n in names if not n.endswith("/")}
            required = {".shp", ".dbf"}
            missing = required - extensions
            if missing:
                raise ParseError(f"Shapefile zip 缺少必要组件: {', '.join(sorted(missing))}")

            # Check uncompressed size (zip bomb protection)
            total_uncompressed = sum(info.file_size for info in zf.infolist())
            if total_uncompressed > MAX_VECTOR_SIZE:
                raise ParseError(
                    f"Zip 解压后大小 ({total_uncompressed / 1024 / 1024:.1f}MB) 超过限制 ({MAX_VECTOR_SIZE / 1024 / 1024:.0f}MB)"
                )
    except ParseError:
        raise
    except zipfile.BadZipFile:
        raise ParseError("无效的 Zip 文件")


def _detect_csv_columns(df) -> Tuple[Optional[str], Optional[str]]:
    """自动检测 CSV 中的经纬度列"""
    lng_col = lat_col = None
    for c in df.columns:
        low = c.strip().lower()
        if low in LNG_COLUMNS:
            lng_col = c
        if low in LAT_COLUMNS:
            lat_col = c
    return lng_col, lat_col


def _column_tokens(name: str) -> List[str]:
    """列名 → 小写词元：按分隔符 / 驼峰边界 / 中西文边界切分，中文按已知词切分。"""
    s = name.strip()
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", s)
    s = re.sub(r"(?<=[A-Za-z0-9])(?=[\u4e00-\u9fff])", " ", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff])(?=[A-Za-z0-9])", " ", s)
    s = s.lower()
    # 单趟正则按长词优先切分（逐词 replace 会把「出发点」再切成 出+起点）
    s = re.sub("|".join(_OD_CJK_TOKENS), lambda m: f" {m.group(0)} ", s)
    return [t for t in re.split(r"[\s_\-.]+", s) if t]


def _detect_od_columns(df: "pd.DataFrame") -> Dict[str, Tuple[str, str]]:
    """OD 表的起 / 终点坐标列：``{role: (lng_col, lat_col)}``。

    末词是经纬度词、首词（或去分隔符后的前缀）是角色词才算候选；同一角色
    出现多个候选即歧义 —— 不猜，抛 ParseError 让上传者收窄列名。
    """
    found: Dict[str, Dict[str, List[str]]] = {}
    for c in df.columns:
        tokens = _column_tokens(str(c))
        if len(tokens) < 2 or tokens[-1] not in LNG_COLUMNS and tokens[-1] not in LAT_COLUMNS:
            continue
        prefix = "".join(tokens[:-1])
        role = next(
            (
                r
                for r, aliases in _OD_ROLE_ALIASES.items()
                if tokens[0] in aliases or prefix in aliases
            ),
            None,
        )
        if role is None:
            continue
        axis = "lng" if tokens[-1] in LNG_COLUMNS else "lat"
        found.setdefault(role, {"lng": [], "lat": []})[axis].append(str(c))
    pairs: Dict[str, Tuple[str, str]] = {}
    ambiguous: List[str] = []
    for role, axes in found.items():
        if not axes["lng"] or not axes["lat"]:
            continue
        if len(axes["lng"]) > 1 or len(axes["lat"]) > 1:
            ambiguous.extend(axes["lng"] + axes["lat"])
            continue
        pairs[role] = (axes["lng"][0], axes["lat"][0])
    if ambiguous:
        raise ParseError(
            f"OD 表坐标列存在歧义，无法判定起 / 终点：{', '.join(ambiguous)}"
            "；请保留唯一的起点、终点经纬度列"
        )
    return pairs


def _od_table_warning(od_meta: Dict[str, object]) -> str:
    role = od_meta["geometry_role"]
    ends = "; ".join(
        f"{r}: {p['lng']}/{p['lat']}" for r, p in od_meta.items() if isinstance(p, dict)
    )
    return (
        f"OD_TABLE: 检测到起终点 OD 表（{ends}）；行几何取 {role} 坐标"
        f"（落图 / bbox 仅代表 {role}），另一端坐标保留为属性列，"
        "流向分析请用 od_flow_edges"
    )


def _get_format(ext: str) -> Tuple[str, str]:
    """根据扩展名返回 (file_type, format)"""
    ext = ext.lower()
    if ext in {".tif", ".tiff"}:
        return "raster", "geotiff"
    if ext in {".shp", ".zip"}:
        return "vector", "shapefile"
    if ext in {".kml"}:
        return "vector", "kml"
    if ext in {".gpkg"}:
        return "vector", "gpkg"
    if ext in {".csv"}:
        return "vector", "csv"
    if ext in {".geojson", ".json"}:
        return "vector", "geojson"
    raise ParseError(f"不支持的文件格式: {ext}")


def _geojson_declares_crs(file_path: Path) -> bool:
    """GeoJSON 文件头部是否含显式 ``crs`` 成员（有界嗅探：前 64KB）。

    GDAL/pyogrio 读取无 ``crs`` 成员的 GeoJSON 时会按 RFC 7946 直接给出
    EPSG:4326 —— ``gdf.crs`` 无法区分「文件声明了」与「规范缺省」。crs
    成员按规范位于顶层（features 之前），头部嗅探足够可靠；误报方向是
    把缺省标成 declared（properties 里恰有名为 crs 的字段），保守无害。
    """
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            head = f.read(65536)
    except OSError:
        return False
    return '"crs"' in head


def _shapefile_has_cpg(file_path: Path) -> bool:
    """Whether a shapefile (.shp or .zip) ships a .cpg encoding sidecar."""
    ext = file_path.suffix.lower()
    if ext == ".shp":
        return file_path.with_suffix(".cpg").is_file()
    if ext == ".zip":
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                return any(
                    Path(n).suffix.lower() == ".cpg"
                    for n in zf.namelist()
                    if not n.endswith("/")
                )
        except zipfile.BadZipFile:
            return False
    return False


def _read_shapefile(file_path: Path, rows: Optional[int] = None) -> Tuple[Any, Dict[str, Any]]:
    """Read a shapefile / shapefile-zip, falling back on encoding when no .cpg.

    With a .cpg sidecar, GDAL/pyogrio uses it (no extra disclosure). Without
    one, try gb18030 then utf-8 and surface ``encoding`` / ``encoding_fallback``
    like CSV so Chinese DBF is not silently mojibake.

    ``rows``：``max_features`` 式读取上限（缺省 = 矢量预算 + 1 探测行）——
    物化不随文件大小增长，超预算由 parse_vector 读完即拒。
    """
    if rows is None:
        rows = _vector_row_budget() + 1
    if _shapefile_has_cpg(file_path):
        return gpd.read_file(file_path, engine="pyogrio", rows=rows), {}
    last_err: Optional[BaseException] = None
    for enc in _SHAPEFILE_ENCODING_FALLBACK:
        try:
            gdf = gpd.read_file(file_path, engine="pyogrio", encoding=enc, rows=rows)
            return gdf, {"encoding": enc, "encoding_fallback": True}
        except Exception as e:
            last_err = e
            logger.warning("shapefile encoding %s failed for %s: %s", enc, file_path, e)
            continue
    raise ParseError(
        f"Shapefile 无 .cpg 且 gb18030/utf-8 均无法解码。"
        f"{_quality_remediation('encoding_issues')}"
    ) from last_err


def parse_vector(
    file_path: Path,
    upload_dir: Path,
    upload_id: str,
    *,
    crs: Optional[str] = None,
) -> Dict[str, Any]:
    """解析矢量文件，转为 GeoJSON 存储

    ``crs``：用户显式声明的坐标系（仅对无 CRS 元数据的格式有意义，当前为
    CSV 点表）。None = 未声明，解析器保持诚实未知/既有默认并披露来源。
    """
    ext = file_path.suffix.lower()

    if ext == ".csv":
        return _parse_csv(file_path, upload_dir, upload_id, crs=crs)

    if ext == ".zip":
        _validate_shapefile_zip(file_path)

    # 读取矢量数据
    encoding_meta: Dict[str, Any] = {}
    if ext not in _VECTOR_DRIVER_ALLOWLIST:
        raise ParseError(f"不支持的矢量格式: {ext}")
    _check_untrusted_vector_content(file_path, ext)
    info = _check_detected_driver(file_path, ext)
    feature_budget = _vector_row_budget()
    # F164：要素预算先于一切几何 / CRS / 落盘。头部计数已知（GPKG / Shapefile 零行
    # 读取）且已超预算 → 连读都不读；计数未知（或 ≤0）→ 读取带 max_features 式上限
    # （预算 + 1 探测行），物化被钉在预算 + 1，读完即拒 —— 绝不截断交付。
    try:
        declared_count = int(info["features"])
    except (KeyError, TypeError, ValueError):
        declared_count = 0
    if declared_count > feature_budget:
        _over_row_budget(declared_count, feature_budget, subject="矢量要素数")
    read_cap = feature_budget + 1
    try:
        if ext in {".zip", ".shp"}:
            gdf, encoding_meta = _read_shapefile(file_path, read_cap)
        elif ext == ".kml":
            gdf = gpd.read_file(file_path, driver="KML", engine="pyogrio", rows=read_cap)
        else:
            gdf = gpd.read_file(file_path, engine="pyogrio", rows=read_cap)
    except ParseError:
        raise
    except Exception as e:
        raise ParseError(f"矢量文件读取失败: {e}")

    if len(gdf) > feature_budget:
        _over_row_budget(len(gdf), feature_budget, subject="矢量要素数")

    if gdf.empty:
        raise ParseError("文件中没有要素数据")

    # 统一转 EPSG:4326，保存原始 CRS。
    # GeoJSON without a CRS is lon/lat WGS84 (RFC 7946). A shapefile / GPKG /
    # KML / other vector missing CRS is NOT — treating metre-scale projected
    # coordinates as lon/lat silently drops them on the wrong hemisphere.
    # 审计 R4（CRS honesty）：无论哪个分支，meta 都必须披露 crs_source ——
    # source（源元数据确认）/ rfc7946_default（RFC 7946 缺省，附 crs_assumed）。
    original_crs = None
    crs_source = "source"
    crs_assumed: Optional[str] = None
    if gdf.crs is not None:
        original_crs = str(gdf.crs)
        if ext in {".geojson", ".json"} and not _geojson_declares_crs(file_path):
            # GDAL 对无 crs 成员的 GeoJSON 依 RFC 7946 读取即得 4326 ——
            # 这是规范缺省而非源数据声明，必须披露（审计 R4）。
            crs_source = "rfc7946_default"
            crs_assumed = "EPSG:4326"
        try:
            gdf = gdf.to_crs(epsg=4326)
        except Exception as e:
            raise ParseError(f"坐标转换失败 (原始 CRS: {gdf.crs}): {e}")
        else:
            crs_str = "EPSG:4326"
    elif ext in {".geojson", ".json"}:
        # RFC 7946：无 CRS 成员的 GeoJSON 就是 WGS84 经纬度 —— 行为不变，
        # 但必须披露这是规范缺省而非源数据声明。
        crs_str = "EPSG:4326"
        crs_source = "rfc7946_default"
        crs_assumed = "EPSG:4326"
    else:
        raise ParseError(
            "文件缺少坐标参考系（CRS）。Shapefile 需包含 .prj，"
            "或请在上传前为数据指定 CRS。"
        )

    # 获取几何类型。全部 feature 几何为 null 时 unique() == [None] —— 原样写进
    # meta.json 是 JSON null，进 uploads.geometry_type（String(50)，NOT NULL）
    # 还会 IntegrityError。如实落字符串 "None"，保持严格 JSON 与 DB 可写。
    geom_types = gdf.geometry.type.unique()
    geometry_type = (geom_types[0] or "None") if len(geom_types) == 1 else "Mixed"
    feature_count = len(gdf)

    # 计算边界。全部几何为 null（或空几何）时 total_bounds 返回 NaN —— NaN 不是
    # 合法 JSON：写进 meta.json 即非严格 JSON，进 uploads.bbox（JSON 列）直接坏。
    # 没有可用几何 ⇒ bbox = None（诚实"无"），绝不写 NaN。
    bounds = gdf.total_bounds.tolist()  # [minx, miny, maxx, maxy]
    bbox = (
        [bounds[0], bounds[1], bounds[2], bounds[3]]
        if all(math.isfinite(b) for b in bounds)
        else None
    )

    # 保存为 GeoJSON（原子发布：#1634）
    output_path = upload_dir / "original.geojson"
    _atomic_write_geojson(gdf, output_path)

    # 提取属性字段
    attr_cols = [c for c in gdf.columns if c != gdf.geometry.name]

    result: Dict[str, Any] = {
        "file_type": "vector",
        "format": _get_format(ext)[1],
        "crs": crs_str,
        "original_crs": original_crs if original_crs and original_crs != "EPSG:4326" else None,
        "crs_source": crs_source,
        "crs_assumed": crs_assumed,
        "geometry_type": geometry_type,
        "feature_count": feature_count,
        "bbox": bbox,
        "attributes": attr_cols,
        "output_path": str(output_path),
    }
    result.update(encoding_meta)
    return result


def _read_csv_bounded(
    file_path: Path,
    *,
    encoding: str,
    max_rows: Optional[int] = None,
) -> Tuple[Any, Optional[str]]:
    """读 CSV，带**有界**编码回退链（utf-8 → gb18030）。

    - 只处理 UnicodeDecodeError（解码失败），不做 chardet 猜测、不吞其它异常；
    - 请求编码成功 → 原样返回（utf-8 文件行为逐字节不变，fallback=None）；
    - 解码失败且有回退项 → 用回退编码重试，返回 (df, fallback_encoding)；
    - 链尾仍解码失败 → ParseError（映射 400，附 quality.py ENCODING_ISSUES
      的修复建议文本），不再让 UnicodeDecodeError 逃逸成 HTTP 500；
    - ``max_rows``：行预算（缺省 = 矢量行预算）。两条编码路径都带
      ``nrows=预算+1`` 探测行 —— 超限文件只读到预算 + 1 行即止，物化不随文件
      大小增长；超限由调用方拒绝。
    """
    import pandas as pd

    if max_rows is None:
        max_rows = _vector_row_budget()
    try:
        return pd.read_csv(file_path, encoding=encoding, nrows=max_rows + 1), None
    except UnicodeDecodeError:
        fallback = _CSV_ENCODING_FALLBACK.get(encoding.lower())
        if not fallback:
            raise ParseError(
                f"文件不是有效的 {encoding} 编码，且没有可用的回退编码。"
                f"{_quality_remediation('encoding_issues')}"
            ) from None
        try:
            df = pd.read_csv(file_path, encoding=fallback, nrows=max_rows + 1)
        except UnicodeDecodeError:
            raise ParseError(
                f"文件既不是 {encoding} 也不是 {fallback} 编码，无法解码。"
                f"{_quality_remediation('encoding_issues')}"
            ) from None
        return df, fallback


def _parse_csv(
    file_path: Path,
    upload_dir: Path,
    upload_id: str,
    *,
    encoding: str = "utf-8",
    crs: Optional[str] = None,
) -> Dict[str, Any]:
    """解析 CSV 文件，自动检测经纬度列

    - ``encoding``：文本编码（默认 utf-8；utf-8 解码失败自动回退 gb18030
      并在 meta 披露 ``encoding``/``encoding_fallback``）；
    - ``crs``：用户声明的坐标系。**CSV 没有 CRS 元数据** —— 未声明时不再
      谎称确认了 EPSG:4326：meta 写 ``crs_source: "assumed"`` +
      ``crs_assumed: "EPSG:4326"`` + CRS_MISSING 类警告，``crs`` 如实为
      None（质量检查可据此提示补声明）。
    """
    import numpy as np
    import pandas as pd

    row_budget = _vector_row_budget()
    df, fallback_encoding = _read_csv_bounded(file_path, encoding=encoding, max_rows=row_budget)
    encoding_meta: Dict[str, Any] = {}
    if fallback_encoding is not None:
        # 回退发生过 → 必须披露（下游 / 用户需要知道真实编码）
        encoding_meta["encoding"] = fallback_encoding
        encoding_meta["encoding_fallback"] = True
    # F164：行预算先于一切几何 / 掩膜 / 落盘（探测行 = 预算 + 1）。
    if len(df) > row_budget:
        _over_row_budget(len(df), row_budget, subject="CSV 行数")
    if df.empty:
        raise ParseError("CSV 文件中没有数据行")

    lng_col, lat_col = _detect_csv_columns(df)
    od_meta: Optional[Dict[str, object]] = None
    if not lng_col or not lat_col:
        # 单一经纬度列对缺失 → 看是不是起 / 终点各带坐标的 OD 表：行几何取
        # 起点（只有终点时取终点），另一端留作属性，meta 披露 od_table。
        od_pairs = _detect_od_columns(df)
        if od_pairs:
            role = "origin" if "origin" in od_pairs else "destination"
            lng_col, lat_col = od_pairs[role]
            od_meta = {"geometry_role": role}
            od_meta.update({r: {"lng": p[0], "lat": p[1]} for r, p in od_pairs.items()})
        else:
            available = ", ".join(df.columns.tolist())
            raise ParseError(
                f"无法自动检测经纬度列。可用列: {available}\n"
                f"支持的列名: 经度({', '.join(LNG_COLUMNS)}), 纬度({', '.join(LAT_COLUMNS)})"
            )

    # 转为 GeoDataFrame. Coerce non-numeric / blank cells to NaN (instead of a
    # raw ValueError -> HTTP 500), then drop every row whose coordinates are not
    # finite. A ``POINT (nan nan)`` is neither empty nor NA, so the old filter
    # kept it and downstream consumers (mvt/utm/stats) silently propagated NaN.
    lng = pd.to_numeric(df[lng_col], errors="coerce")
    lat = pd.to_numeric(df[lat_col], errors="coerce")

    # CRS 诚实语义（审计 §三）：声明 → 可信转换；未声明 → 披露假设 + 警告，
    # meta.crs = None（绝不静默把 assumed 写成 confirmed）。
    warnings: List[str] = []
    declared_crs = (crs or "").strip() or None
    original_crs: Optional[str] = None
    if declared_crs:
        crs_source = "declared"
        crs_assumed = None
        try:
            gdf = gpd.GeoDataFrame(
                df,
                geometry=gpd.points_from_xy(lng, lat),
                crs=declared_crs,
            )
        except Exception as e:
            raise ParseError(f"无效的 CRS 声明: {declared_crs} ({e})")
        crs_str = str(gdf.crs)
        if crs_str.upper() != "EPSG:4326":
            original_crs = crs_str
            try:
                gdf = gdf.to_crs(epsg=4326)
            except Exception as e:
                raise ParseError(f"坐标转换失败 (声明 CRS: {declared_crs}): {e}")
            crs_str = "EPSG:4326"
    else:
        crs_source = "assumed"
        crs_assumed = "EPSG:4326"
        crs_str = None
        warnings.append(
            "CRS_MISSING: CSV 无坐标参考系信息，坐标按 EPSG:4326 假设处理"
            f"（未确认）。{_quality_remediation('crs_missing')}"
        )
        # 工作假设仍是 4326（出界检测 / bbox / 落图需要），但已显式披露，
        # 且响应与 DB 行都不再谎称 confirmed 4326。
        gdf = gpd.GeoDataFrame(
            df,
            geometry=gpd.points_from_xy(lng, lat),
            crs="EPSG:4326",
        )

    # 去掉无效几何 (NaN/Inf coordinates included). Build the mask as a Series
    # aligned to df's index so it stays correct even if read_csv gains an
    # index_col or the frame is reindexed before masking.
    finite = pd.Series(
        np.isfinite(lng.to_numpy()) & np.isfinite(lat.to_numpy()), index=df.index
    )
    gdf = gdf[finite & ~gdf.geometry.is_empty & gdf.geometry.notna()]
    if gdf.empty:
        raise ParseError("CSV 中没有有效的坐标数据")

    feature_count = len(gdf)
    bounds = gdf.total_bounds.tolist()
    bbox = [bounds[0], bounds[1], bounds[2], bounds[3]]

    output_path = upload_dir / "original.geojson"
    _atomic_write_geojson(gdf, output_path)

    attr_cols = [c for c in gdf.columns if c != gdf.geometry.name]

    meta: Dict[str, Any] = {
        "file_type": "vector",
        "format": "csv",
        "crs": crs_str,
        "original_crs": original_crs,
        "crs_source": crs_source,
        "crs_assumed": crs_assumed,
        "geometry_type": "Point",
        "feature_count": feature_count,
        "bbox": bbox,
        "attributes": attr_cols,
        "output_path": str(output_path),
    }
    if od_meta:
        meta["od_table"] = od_meta
        warnings.append(_od_table_warning(od_meta))
    if warnings:
        meta["warnings"] = warnings
    meta.update(encoding_meta)
    return meta


def parse_raster(
    file_path: Path,
    upload_dir: Path,
    upload_id: str,
) -> Dict[str, Any]:
    """解析栅格文件，保存并提取元信息"""
    _check_untrusted_raster_content(file_path)
    try:
        # driver 白名单：GDAL 只尝试 GTiff，不会再按内容嗅探成 VRT 等驱动
        with rasterio.open(file_path, driver=_RASTER_DRIVERS[0]) as src:
            crs_str = str(src.crs) if src.crs else "未知"
            bounds = src.bounds  # BoundingBox(left, bottom, right, top)
            bbox = [bounds.left, bounds.bottom, bounds.right, bounds.top]
            band_count = src.count
            width, height = src.width, src.height
            dtype = src.dtypes[0] if src.dtypes else "unknown"
            transform = list(src.transform[:6]) if src.transform else None
    except Exception as e:
        raise ParseError(f"栅格文件读取失败: {e}")

    # 复制原始文件到上传目录（避免同名 SameFileError；原子发布，见 #1634）
    output_path = upload_dir / "original.tif"
    if file_path.resolve() != output_path.resolve():
        _atomic_copy_file(file_path, output_path)

    return {
        "file_type": "raster",
        "format": "geotiff",
        "crs": crs_str,
        "geometry_type": "raster",
        "feature_count": 0,
        "bbox": bbox,
        "band_count": band_count,
        "width": width,
        "height": height,
        "dtype": dtype,
        "transform": transform,
        "output_path": str(output_path),
    }


def save_meta(upload_dir: Path, meta: Dict[str, Any]) -> None:
    """保存元信息到 meta.json（原子写：#1634）"""
    meta_path = upload_dir / "meta.json"
    # 移除 output_path 等内部字段
    export_meta = {k: v for k, v in meta.items() if k != "output_path"}
    _atomic_write_json(meta_path, export_meta)


def get_upload_dir(base_dir: str, upload_id: str) -> Path:
    """获取上传目录路径，自动创建"""
    upload_dir = Path(base_dir) / "uploads" / upload_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    return upload_dir


# ── G17 导入工作台可复用原语（公共别名，additive；ADR 见 planning/goal-g17-import-workbench）──
# staged 导入域（app/services/data_import/）与上传解析共用同一批不可信
# 内容守卫，避免复制安全关键逻辑造成两处漂移。语义与上方私有实现一致。
check_untrusted_vector_content = _check_untrusted_vector_content
check_detected_driver = _check_detected_driver
validate_shapefile_zip = _validate_shapefile_zip
geojson_declares_crs = _geojson_declares_crs
