"""Atlas corridor sheeting —— 图集走廊分幅纯函数（strip map sheeting）。

折线中心线 + 走廊宽度 + 目标比例尺 + 页面尺寸/边距 + 重叠率 → 确定性
带状图幅计划（与 ``grid_sheeting`` 同构：每幅 :class:`~app.services.
atlas_batch.grid_sheeting.GridSheet`，row=0、col=里程序号、邻接=前后幅、
``bearing_deg``=段方位角）。产出计划走**同一条** atlas 提交 / dry-run /
页编译 / QA 链（``plan_publication_pages`` 的 grid_sheets 通道 + QA 第
6 门鸭子类型兼容 —— ``request.bbox_wgs84`` 为中心线包络属性）。

红线（与 grid_sheeting 同纪律）：

- **纯函数**：无时钟/无随机/无 IO/无模块级可变态；两次调用 JSON 序列化
  逐字节相同；数值统一 round（投影米 3 位、度 9 位）并归一化 ``-0.0``。
- **typed 拒绝**：沿 ``MapSpecSchemaError``（原因码即披露词表）——
  ``corridor_invalid_line``（点数 <2 / 坐标越域 / 零长 / 自交）、
  ``corridor_too_short``（测地长 < 走廊宽：退化非走廊）、
  ``corridor_width_exceeds_page``（ADR-0333 起仅排数超 ``MAX_ATLAS_PAGES``
  时；宽度超单幅横向幅面不再拒绝 —— 排成多排带，见下）、
  ``corridor_too_many_sheets``（超成员页预算，附建议比例尺）。
- **测地里程（ADR-0330 D-走廊）**：长度/插值/方位角全部经
  ``pyproj.Geod(ellps="WGS84")``（仓库既有科学口径：距离/方位为 WGS84
  测地量 —— survey_sampling / crs_safety / moving_object 同源），
  不做投影后欧氏双轨制；投影（UTM 带）只用于图幅矩形构造与覆盖判据。
- **计划源语义**：本模块只产出**图幅几何**；成员页装配/编号/索引页插入
  100% 复用 ``publication_ir.plan_publication_pages``（单一真相）。

算法（详见 ADR-0330 / ADR-0333）：

1. 中心线合法性：点数 ≥2、坐标值域、shapely ``LineString.is_simple``
   （自交拒绝）、测地总长 >0。
2. 投影：中心线包络中心 → UTM 带（与网格 ``_projection_for`` 同口径）。
3. 单幅沿线实地长 = 可用页宽 × 比例尺分母；横向幅面 = 可用页高 × 分母；
   步距 = 幅长 × (1−重叠率)；n = ceil((L−幅长)/步距)+1（L ≤ 幅长 → 1）；
   **起点锚定**（里程 0 起铺 —— 走廊图幅编号=里程桩惯例，非网格的中心
   对称）。
4. **多排带（ADR-0333）**：走廊宽 > 横向幅面时排成 ``n_rows =
   ceil(width/across)`` 排 —— 每排独立图幅序列（id ``S-<排>-<排内序
   3 位>``），排间零重叠相贴、中心对称展开（排 1 = +v 最大正偏移侧，
   v = 轴线右手侧法向），**全部排共享同一里程锚点**（同 seq 同里程、
   bearing 一致）；排间邻接 = 同 seq 相邻排。预算按 排×每排 幅数复判。
5. 图幅矩形（投影面）：沿线插值点（段行走 + ``Geod.fwd``）起止里程 →
   投影轴线向量 u；横向 v = u 旋转 90°；矩形 = 中点 ± (幅长/2)u ±
   (横向幅面/2)v（多排加排偏移 off_v·v）；WGS84 bbox = 8 点采样反投影
   （角点即极值 —— lat/lon 是投影坐标的线性函数，rotated 矩形极值恒在
   角点）。
6. ``bearing_deg`` = 该幅中心里程所在段的 AZ12 前向方位角（round 0.1°）；
   单排 id = ``S-001…``（里程序号）；邻接 = 前后幅（``expected_neighbors(
   0, i, 1, n)`` 现成语义，QA 门 6 查表复用）；多排 e/w=排内前后、
   n/s=同里程相邻排。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.lib.cartography.mapspec_schema import MapSpecSchemaError
from app.lib.cartography.print_layout_schema import MAX_ATLAS_PAGES
from app.services.atlas_batch.grid_sheeting import (
    GridSheet,
    _projection_for,
    _rz,
    _SAMPLE_TS,
    _unwrap_lon,
)

#: 覆盖判据采样步长系数（中心线按 1/4 幅长采样进覆盖校验）。
_COVER_SAMPLE_PER_SHEET = 4

_EPS = 1e-9


class CorridorSheetingRequest(BaseModel):
    """走廊分幅请求（闭合词表 + 全字段有界；extra=forbid）。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    centerline: List[Tuple[float, float]] = Field(min_length=2, max_length=200)
    """中心线折点 (lon, lat)，度（WGS84）。

    词表键名 ``centerline``（非 ``coordinates``）：durable job 参数脱敏
    （``jobs/redaction.BULK_KEYS``）把 ``coordinates`` 视为几何载荷摘要化
    —— 而本请求块必须**忠实落库**（executor 依参数重建 spec 重规划）。
    帽 200 点：2 数值 × 200 ≈ 2.8KB JSON < ``MAX_PARAMETERS_BYTES`` 8KB
    （redaction 白名单同款界；超界折线请简化或分段）。"""
    width_m: float = Field(gt=0.0, le=200_000.0)
    """走廊宽度（米；带状幅面覆盖 [中心线 ± width/2]）。"""
    target_scale: int = Field(ge=100, le=10_000_000)
    page_width_mm: float = Field(gt=10.0, le=1200.0)
    page_height_mm: float = Field(gt=10.0, le=1200.0)
    margin_mm: float = Field(default=10.0, ge=0.0, le=60.0)
    overlap_ratio: float = Field(default=0.05, ge=0.0, le=0.2)

    @model_validator(mode="after")
    def _usable_page(self) -> "CorridorSheetingRequest":
        if self.page_width_mm - 2 * self.margin_mm <= 0 or \
                self.page_height_mm - 2 * self.margin_mm <= 0:
            raise ValueError("margin leaves no usable page area")
        return self

    @property
    def bbox_wgs84(self) -> Tuple[float, float, float, float]:
        """中心线包络 (W, S, E, N)（投影选择 / QA 门 6 包络双门的判据域）。

        注意：这只是中心线包络，不含 ``width_m`` 横向缓冲 —— 走廊带的
        沿线 + 横向覆盖由 QA 门 6 经 ``_corridor_coverage_ok`` 同口径
        复算（#2391 G-M2）。"""
        lons = [c[0] for c in self.centerline]
        lats = [c[1] for c in self.centerline]
        return (min(lons), min(lats), max(lons), max(lats))


class CorridorSheetingPlan(BaseModel):
    """走廊分幅计划（与 :class:`GridSheetingPlan` 鸭子类型同构；确定性）。

    P3 v3 ADR-0333：走廊宽 > 单幅横向幅面时自动排成**多排带**（``rows``
    = 排数；每排同里程锚点独立 S 序列；排间零重叠相贴、中心对称展开）。
    单排计划 ``rows=1``、id 词表 ``S-001``（既有输出逐字节不变）。
    """

    model_config = ConfigDict(frozen=True)

    plan_kind: Literal["grid", "corridor"] = "corridor"
    """计划形态显式标记（review P3-5；分派语义见 GridSheetingPlan）。"""

    projection: str
    rows: int = Field(ge=1, le=MAX_ATLAS_PAGES)
    """排数（ADR-0333 多排带；单排恒 1 —— 既有窄走廊零变化）。"""
    cols: int = Field(ge=1, le=MAX_ATLAS_PAGES)
    """每排图幅数（多排带各排共享同一里程锚点序列 → 恒等长）。"""
    scale: int
    sheets: List[GridSheet] = Field(max_length=MAX_ATLAS_PAGES)
    coverage_ok: bool
    disclosures: List[str] = Field(default_factory=list, max_length=8)
    request: CorridorSheetingRequest
    total_length_m: float = Field(ge=0.0)
    """中心线测地总长（米，round 3 位；manifest 披露用）。"""

    @property
    def sheet_count(self) -> int:
        return len(self.sheets)

    def sheet_by_id(self, sheet_id: str) -> Optional[GridSheet]:
        for s in self.sheets:
            if s.sheet_id == sheet_id:
                return s
        return None


def _geod() -> Any:
    from pyproj import Geod

    return Geod(ellps="WGS84")


def _validate_line(coordinates: List[Tuple[float, float]]) -> None:
    """折线合法性（typed 拒绝；走廊专用 —— 直线 bbox 高/宽可为 0）。"""
    if len(coordinates) < 2:
        raise MapSpecSchemaError(
            "corridor_invalid_line", "中心线至少需要 2 个折点")
    for lon, lat in coordinates:
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            raise MapSpecSchemaError(
                "corridor_invalid_line",
                f"中心线坐标越域: ({lon}, {lat})（经度 ±180 / 纬度 ±90）")
    lons = [c[0] for c in coordinates]
    lats = [c[1] for c in coordinates]
    # 极区（走廊投影分幅域与网格一致：|lat|>85 不在能力域内）
    if max(abs(v) for v in lats) > 85.0:
        raise MapSpecSchemaError(
            "corridor_invalid_line",
            "中心线含 |lat|>85 折点：极区投影分幅不在本能力域内")
    # 跨 180° 经线（段间跳变或总跨度 ≥180° —— UTM 投影域不可表达）
    if max(lons) - min(lons) >= 180.0 or any(
            abs(b[0] - a[0]) >= 180.0 for a, b in zip(coordinates, coordinates[1:])):
        raise MapSpecSchemaError(
            "corridor_invalid_line",
            "中心线跨 180° 经线（或经度跨度 ≥180°）：请拆分为不跨线的多段")
    # 自交（GEOS 布尔，确定性；n≤500 → O(n²) 毫秒级备选，shapely 是一级依赖）
    from shapely.geometry import LineString

    if not LineString([(float(lon), float(lat)) for lon, lat in coordinates]).is_simple:
        raise MapSpecSchemaError(
            "corridor_invalid_line",
            "中心线自交（strip map 要求简单折线）；请拆分或简化折线")


def _segment_azimuths(
    geod: Any, coordinates: List[Tuple[float, float]],
) -> Tuple[List[float], List[float]]:
    """逐段 (AZ12 前向方位角, 测地长)；方位角 round 0.1°、长度 round 3 位。"""
    azimuths: List[float] = []
    lengths: List[float] = []
    for (lon1, lat1), (lon2, lat2) in zip(coordinates, coordinates[1:]):
        az12, _az21, dist = geod.inv(float(lon1), float(lat1),
                                     float(lon2), float(lat2))
        azimuths.append(_rz(az12 % 360.0, 1))
        lengths.append(_rz(dist, 3))
    return azimuths, lengths


def _point_at_mileage(
    geod: Any,
    coordinates: List[Tuple[float, float]],
    seg_lengths: List[float],
    seg_azimuths: List[float],
    mileage: float,
) -> Tuple[float, float]:
    """里程 → WGS84 点（段行走 + ``Geod.fwd`` 段内插值；确定性）。"""
    remaining = mileage
    for i, seg_len in enumerate(seg_lengths):
        if remaining <= seg_len or i == len(seg_lengths) - 1:
            lon, lat, _back = geod.fwd(
                float(coordinates[i][0]), float(coordinates[i][1]),
                seg_azimuths[i], remaining)
            return float(lon), float(lat)
        remaining -= seg_len
    lon, lat = float(coordinates[-1][0]), float(coordinates[-1][1])
    return lon, lat


def _azimuth_at_mileage(
    seg_lengths: List[float], seg_azimuths: List[float], mileage: float,
) -> float:
    """里程 → 所在段方位角（末段末点取末段；起点取首段）。"""
    acc = 0.0
    for i, seg_len in enumerate(seg_lengths):
        if mileage <= acc + seg_len or i == len(seg_lengths) - 1:
            return seg_azimuths[i]
        acc += seg_len
    return seg_azimuths[-1]


def _sheet_rectangle(
    fwd: Any,
    p_start_proj: Tuple[float, float],
    p_end_proj: Tuple[float, float],
    sheet_len_m: float,
    across_m: float,
    off_v: float = 0.0,
) -> Tuple[Tuple[float, float, float, float], Tuple[float, float]]:
    """投影面轴线 → 旋转矩形（角点 4 + 包络 bbox + 中心点）。

    ``off_v``：沿法向 v 的排偏移（ADR-0333 多排带；缺省 0 = 单排原路径
    字节不变）。排 1 = +v 最大正偏移侧（v = 轴线右手侧法向；东西向线即
    北侧 —— docstring 固定声明，确定性不依赖地理北）。排间零重叠相贴：
    相邻排 |Δoff| = across → 边界精确相贴。
    """
    sx, sy = p_start_proj
    ex, ey = p_end_proj
    seg = math.hypot(ex - sx, ey - sy)
    if seg <= _EPS:
        raise MapSpecSchemaError(
            "corridor_invalid_line", "投影面段长为零（退化轴线）")
    ux, uy = (ex - sx) / seg, (ey - sy) / seg
    vx, vy = -uy, ux  # 轴线右手侧法向
    hl = sheet_len_m / 2.0
    hw = across_m / 2.0
    cx, cy = (sx + ex) / 2.0 + off_v * vx, (sy + ey) / 2.0 + off_v * vy
    corners = [
        (cx - hl * ux - hw * vx, cy - hl * uy - hw * vy),
        (cx + hl * ux - hw * vx, cy + hl * uy - hw * vy),
        (cx + hl * ux + hw * vx, cy + hl * uy + hw * vy),
        (cx - hl * ux + hw * vx, cy - hl * uy + hw * vy),
    ]
    xs = [c[0] for c in corners]
    ys = [c[1] for c in corners]
    return ((min(xs), min(ys), max(xs), max(ys)), (cx, cy))


def _corridor_neighbors(index: int, total: int) -> Dict[str, Optional[str]]:
    """带状邻接（前后幅互指；id = S-001 词表 —— 非网格 A-01 行列词表）。"""
    return {
        "n": None,
        "s": None,
        "e": f"S-{index + 2:03d}" if index + 1 < total else None,
        "w": f"S-{index:03d}" if index > 0 else None,
    }


def _band_sheet_id(row_1b: int, seq_1b: int) -> str:
    """多排带图幅 id 词表：``S-<排>-<排内序 3 位>``（排 1 起、seq 3 位）。"""
    return f"S-{row_1b}-{seq_1b:03d}"


def _band_neighbors(
    row_1b: int, seq_1b: int, n_rows: int, n_seq: int,
) -> Dict[str, Optional[str]]:
    """多排带邻接：e/w = 同排前后（seq ±1）；n/s = 同里程相邻排（同 seq、
    排 ±1，排不存在 → None —— ragged 不适用：各排共享里程锚点恒等长，
    但词表仍只指向**在册** id，绝不捏造）。"""
    return {
        "n": _band_sheet_id(row_1b - 1, seq_1b) if row_1b > 1 else None,
        "s": _band_sheet_id(row_1b + 1, seq_1b) if row_1b < n_rows else None,
        "e": _band_sheet_id(row_1b, seq_1b + 1) if seq_1b < n_seq else None,
        "w": _band_sheet_id(row_1b, seq_1b - 1) if seq_1b > 1 else None,
    }


def plan_corridor_sheets(
    request: CorridorSheetingRequest, *, max_sheets: int = MAX_ATLAS_PAGES,
) -> CorridorSheetingPlan:
    """走廊分幅请求 → 确定性带状图幅计划（typed 拒绝）。

    ``max_sheets``：成员页预算帽（planner 传 ``min(page_budget,
    MAX_ATLAS_PAGES)``；超帽 typed 拒绝附建议比例尺 —— 与网格同口径，
    截断会破坏沿线覆盖）。纯函数：同一请求恒产出同一计划（JSON 序列化
    逐字节相同）。
    """
    coords = [(float(lon), float(lat)) for lon, lat in request.centerline]
    _validate_line(coords)
    geod = _geod()
    seg_azimuths, seg_lengths = _segment_azimuths(geod, coords)
    # 相邻重复点（零长段）：is_simple 容忍重复顶点，但 Geod.inv 对零长段
    # 的方位角不可用（NaN 污染 bearing_deg/插值）——逐段 typed 拒绝。
    if any(seg <= 1e-9 for seg in seg_lengths):
        raise MapSpecSchemaError(
            "corridor_invalid_line",
            "中心线含零长段（相邻折点重复）：请去重后重试")
    total_m = _rz(math.fsum(seg_lengths), 3)
    if total_m <= 1e-6:
        raise MapSpecSchemaError(
            "corridor_invalid_line", "中心线零长（无可用走廊）")
    if total_m < request.width_m:
        raise MapSpecSchemaError(
            "corridor_too_short",
            f"中心线测地长 {total_m:.1f} m < 走廊宽 {request.width_m:.1f} m："
            "退化非走廊（加长中心线或减窄走廊）")

    disclosures: List[str] = []
    proj4 = _projection_for(request.bbox_wgs84, disclosures)
    from pyproj import Transformer

    fwd_t = Transformer.from_crs("EPSG:4326", proj4, always_xy=True)
    inv_t = Transformer.from_crs(proj4, "EPSG:4326", always_xy=True)

    usable_w_m = (request.page_width_mm - 2 * request.margin_mm) / 1000.0
    usable_h_m = (request.page_height_mm - 2 * request.margin_mm) / 1000.0
    sheet_len_m = usable_w_m * request.target_scale
    across_m = usable_h_m * request.target_scale
    # ADR-0333 多排带：宽度超单幅横向幅面 → 排成多排（每排独立 S 序列、
    # 排间零重叠相贴、中心对称展开），取代既有 ``corridor_width_exceeds_page``
    # typed 拒绝（旧词表场景现在是合法输入 —— 排数 = ceil(width/across)）。
    n_rows = 1
    if request.width_m > across_m * (1.0 + _EPS):
        n_rows = int(math.ceil(request.width_m / across_m - _EPS))
    if n_rows > MAX_ATLAS_PAGES:
        raise MapSpecSchemaError(
            "corridor_width_exceeds_page",
            f"走廊宽 {request.width_m:.1f} m 需 {n_rows} 排（排数超上限 "
            f"{MAX_ATLAS_PAGES}）：减小比例尺分母或加大页高")

    if total_m <= sheet_len_m * (1.0 + _EPS):
        n = 1
    else:
        step = sheet_len_m * (1.0 - request.overlap_ratio)
        n = int(math.ceil((total_m - sheet_len_m) / step - _EPS)) + 1
    cap = max(1, min(int(max_sheets), MAX_ATLAS_PAGES))
    if n_rows * n > cap:
        factor = int(math.ceil(math.sqrt(n_rows * n / cap)))
        suggested = request.target_scale * factor
        raise MapSpecSchemaError(
            "corridor_too_many_sheets",
            f"走廊 {n_rows} 排 × 每排 {n} 幅 = {n_rows * n} 幅超成员页预算 "
            f"{cap}（上限 {MAX_ATLAS_PAGES}）；截断会破坏沿线覆盖，不予分幅"
            f" —— 建议比例尺 ≥ 1:{suggested}（当前 1:{request.target_scale}）")
    if n == 1 and n_rows == 1:
        disclosures.append("corridor_single_sheet")
    if n_rows > 1:
        disclosures.append("corridor_multi_row")

    step = sheet_len_m * (1.0 - request.overlap_ratio) if n > 1 else 0.0
    ref_w = request.bbox_wgs84[0]
    sheets: List[GridSheet] = []
    for row_1b in range(1, n_rows + 1):
        # 排 1 = +v 最大正偏移侧（_sheet_rectangle docstring 固定声明）；
        # 排间零重叠相贴：|Δoff| = across → 边界精确相贴。
        off_v = ((n_rows + 1) / 2.0 - row_1b) * across_m
        for i in range(n):
            m_start = i * step
            m_end = min(m_start + sheet_len_m, max(total_m, m_start + sheet_len_m))
            lon_s, lat_s = _point_at_mileage(
                geod, coords, seg_lengths, seg_azimuths, m_start)
            lon_e, lat_e = _point_at_mileage(
                geod, coords, seg_lengths, seg_azimuths,
                min(m_end, total_m) if n > 1 else total_m)
            ps = fwd_t.transform(lon_s, lat_s)
            pe = fwd_t.transform(lon_e, lat_e)
            envelope, _mid = _sheet_rectangle(
                fwd_t, ps, pe, sheet_len_m, across_m,
                off_v=off_v if n_rows > 1 else 0.0)
            xmin, ymin, xmax, ymax = envelope
            # WGS84 bbox：矩形 4 角 + 4 边中点反投影（rotated 矩形极值恒在
            # 角点；8 点与网格同款采样集，含轴线起止中点 → 中心线端点在 hull 内）
            lons: List[float] = []
            lats: List[float] = []
            rect_pts = _rect_sample_points(envelope)
            for px, py in rect_pts:
                lon, lat = inv_t.transform(px, py)
                lons.append(_unwrap_lon(lon, ref_w))
                lats.append(lat)
            if n_rows == 1:
                sheet_id = f"S-{i + 1:03d}"
                neighbors = _corridor_neighbors(i, n)
                row_idx, col_idx = 0, i
            else:
                sheet_id = _band_sheet_id(row_1b, i + 1)
                neighbors = _band_neighbors(row_1b, i + 1, n_rows, n)
                row_idx, col_idx = row_1b - 1, i
            sheet = GridSheet(
                sheet_id=sheet_id,
                row=row_idx,
                col=col_idx,
                projected_bounds=(
                    _rz(xmin, 3), _rz(ymin, 3), _rz(xmax, 3), _rz(ymax, 3)),
                bounds_wgs84=(
                    _rz(min(lons), 9), _rz(min(lats), 9),
                    _rz(max(lons), 9), _rz(max(lats), 9)),
                scale=request.target_scale,
                neighbors=neighbors,
                bearing_deg=_azimuth_at_mileage(
                    seg_lengths, seg_azimuths, (m_start + m_end) / 2.0),
            )
            sheets.append(sheet)

    coverage_ok = _corridor_coverage_ok(
        request, sheets, fwd_t=fwd_t, inv_t=inv_t, n_rows=n_rows,
        across_m=across_m)
    return CorridorSheetingPlan(
        projection=proj4,
        rows=n_rows,
        cols=n,
        scale=request.target_scale,
        sheets=sheets,
        coverage_ok=coverage_ok,
        disclosures=disclosures,
        request=request,
        total_length_m=total_m,
    )


def _rect_sample_points(
    envelope: Tuple[float, float, float, float],
) -> List[Tuple[float, float]]:
    """包络 bbox 的 8 点采样（4 角 + 4 边中点；与网格 ``_SAMPLE_TS`` 同构）。"""
    xmin, ymin, xmax, ymax = envelope
    pts: List[Tuple[float, float]] = []
    for tx in _SAMPLE_TS:
        for ty in _SAMPLE_TS:
            if tx in (0.0, 1.0) or ty in (0.0, 1.0):
                pts.append((xmin + tx * (xmax - xmin), ymin + ty * (ymax - ymin)))
    return pts


def _corridor_coverage_ok(
    request: CorridorSheetingRequest,
    sheets: List[GridSheet],
    *,
    fwd_t: Any = None,
    inv_t: Any = None,
    n_rows: int = 1,
    across_m: float = 0.0,
) -> bool:
    """沿线覆盖判据（中心线 1/4 幅长采样 ∈ 图幅 WGS84 bbox 并集）。

    投影面矩形构造保证沿线连续覆盖；此处采样复核是「至少覆盖」的保守
    证据（QA 门 6 ``union_covers_request`` 另做包络复算，双面 fail-closed）。

    ADR-0333 多排带追加横向边缘采样（``n_rows > 1`` 时）：每个里程采样
    点沿该处轴线法向 v 平移 ±外排轴偏移（(n_rows−1)/2×across，即最外排
    的轴线 —— 构造保证在其矩形 v 域中心），must ∈ 某幅 bbox —— 抓排偏移
    /排数错误。单排不进该分支（采样面与既有输出语义一致）。
    """
    if not sheets:
        return False
    geod = _geod()
    coords = [(float(lon), float(lat)) for lon, lat in request.centerline]
    seg_azimuths, seg_lengths = _segment_azimuths(geod, coords)
    total_m = math.fsum(seg_lengths)
    sheet_len_m = (request.page_width_mm - 2 * request.margin_mm) / 1000.0 \
        * request.target_scale
    step = sheet_len_m / float(_COVER_SAMPLE_PER_SHEET)
    n_samples = max(2, int(math.ceil(total_m / max(step, 1.0))) + 1)
    boxes = [s.bounds_wgs84 for s in sheets if not s.disabled]
    if not boxes:
        return False

    def _inside(lon: float, lat: float) -> bool:
        return any(
            b[0] - 1e-6 <= lon <= b[2] + 1e-6 and b[1] - 1e-6 <= lat <= b[3] + 1e-6
            for b in boxes)

    for k in range(n_samples):
        mileage = total_m * k / (n_samples - 1)
        lon, lat = _point_at_mileage(
            geod, coords, seg_lengths, seg_azimuths, mileage)
        if not _inside(lon, lat):
            return False
        if n_rows > 1 and fwd_t is not None and inv_t is not None:
            # 横向边缘采样：该里程轴线在投影面的单位向量 u → 法向 v；
            # 外排轴偏移 = (n_rows−1)/2 × across（v 域中心，构造保证在册）。
            px, py = fwd_t.transform(lon, lat)
            d_m = min(max(mileage - 1.0, 0.0), total_m)
            if abs(mileage - d_m) <= 1e-9 and mileage + 1.0 <= total_m:
                d_m = min(mileage + 1.0, total_m)
            dx, dy = _point_at_mileage(
                geod, coords, seg_lengths, seg_azimuths, d_m)
            qx, qy = fwd_t.transform(dx, dy)
            seg = math.hypot(qx - px, qy - py)
            if seg <= _EPS:
                continue  # 投影退化段（构面已 typed 拒绝；此处防御跳过）
            ux, uy = (qx - px) / seg, (qy - py) / seg
            off = (n_rows - 1) / 2.0 * across_m
            for sgn in (1.0, -1.0):
                ex, ey = px + sgn * off * (-uy), py + sgn * off * ux
                elon, elat = inv_t.transform(ex, ey)
                if not _inside(elon, elat):
                    return False
    return True


def corridor_binding_view(sheet: GridSheet) -> Dict[str, Any]:
    """走廊图幅 → binding/页编译注入投影（``sheet_binding_view`` + 方位角）。"""
    from app.services.atlas_batch.grid_sheeting import sheet_binding_view

    view = sheet_binding_view(sheet)
    if sheet.bearing_deg is not None:
        view["bearing_deg"] = sheet.bearing_deg
    return view


__all__ = [
    "CorridorSheetingPlan",
    "CorridorSheetingRequest",
    "corridor_binding_view",
    "plan_corridor_sheets",
]
