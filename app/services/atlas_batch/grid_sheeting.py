"""Atlas grid sheeting —— 图集网格分幅纯函数（map series grid sheeting）。

请求范围（WGS84 bbox）+ 目标比例尺 + 页面尺寸/边距 + 重叠率 → 确定性
rows×cols 图幅计划（每幅：id、投影范围、WGS84 范围、比例尺、四向邻接、
覆盖校验）。红线：

- **纯函数**：无时钟/无随机/无 IO/无模块级可变态（Transformer 每次现建
  —— 全计划 <1ms，缓存无必要）；两次调用 JSON 序列化逐字节相同（测试
  锁定；同机同 PROJ 构建口径）。数值统一 round（投影米 3 位、度 9 位）
  并归一化 ``-0.0``；反投影经度按请求分支展开（贴近 180° 经线的合法
  请求不被 PROJ 卷绕破坏并集覆盖判据）。
- **typed 拒绝**：非法/不可分幅请求沿 ``MapSpecSchemaError``（结构化
  原因码，绝不抛裸异常）——跨 180° 经线（``grid_crosses_antimeridian``）、
  经度跨度 ≥180°/投影奇点（``grid_extent_invalid``）、极区
  （``grid_polar_unsupported``）、图幅超预算
  （``grid_too_many_sheets``，附建议比例尺）。
- **披露而非拒绝**：比例尺/页面导致单幅 ≥ 请求范围时退化为 1×1 并披露
  ``grid_single_sheet``（诚实降级，不是错误）。
- 计划源语义：本模块只产出**图幅几何**；成员页装配/编号/索引页插入
  100% 复用 ``publication_ir.plan_publication_pages``（PublicationIR 单一
  真相，ADR-0323）。

算法（详见 ADR-0323）：

1. 投影选择：bbox 中心 |lat|<60 → UTM 带（zone=central_lon → EPSG 326xx/
   327xx）；|lat|≥60 → Albers 等积（lat_0/lon_0=中心，lat_1/lat_2=±5°）。
2. bbox 4 角投影 → 投影 extent；单幅实地尺寸 = 可用页宽/高（页面−2×边距，
   mm→m）× 比例尺分母。
3. 步距 = 幅宽×(1−重叠率)；n = ceil((extent−sheet)/step)+1（extent ≤ sheet
   → 1）；网格中心对齐 extent 中心（覆盖过冲对称、确定性）。
4. 每幅投影矩形 4 角+4 边中点反投影 → WGS84 bbox（min/max）。
5. 邻接按行列索引（N=r−1/S=r+1/E=c+1/W=c−1）；id = 行字母 + 两位列号，
   西北角起行优先（北→南、西→东）——与系列图幅编号惯例一致。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.lib.cartography.mapspec_schema import MapSpecSchemaError
from app.lib.cartography.print_layout_schema import MAX_ATLAS_PAGES

#: 覆盖判据（目标书口径：并集面积 ≥ 请求面积 × 0.999）。
_COVERAGE_RATIO_MIN = 0.999

#: 投影选择纬度分界（≥60° 用等积 —— UTM 六度带在高纬变形过大）。
_UTM_LAT_LIMIT = 60.0
#: 极区上界（|lat|>85 拒绝：UTM/aea 均不适用的分幅域）。
_POLAR_LAT_LIMIT = 85.0

#: WGS84 bbox 采样点：4 角 + 4 边中点（反投影 bbox 的确定性采样集）。
#: 如实声明：这是 **8 点近似 bbox** —— UTM 小幅下与稠密采样逐位一致；
#: aea 情形下图幅边含中央经线时纬度极值可落在边内点（欠报 ≤米级，
#: 纸面 ≤0.01mm）。欠报方向**安全**：并集覆盖判据更保守（门 6 无漏洞），
#: 不做稠密采样（确定性/性能收益不抵复杂度）。
_SAMPLE_TS = (0.0, 0.5, 1.0)


class GridSheetingRequest(BaseModel):
    """网格分幅请求（闭合词表 + 全字段有界；extra=forbid）。"""

    model_config = ConfigDict(frozen=True, extra="forbid")

    bbox_wgs84: Tuple[float, float, float, float]
    """请求范围 (W, S, E, N)，度。W≥E 视为跨 180° 经线（typed 拒绝）。"""
    target_scale: int = Field(ge=100, le=10_000_000)
    """目标比例尺分母（如 50000 = 1:50,000）。"""
    page_width_mm: float = Field(gt=10.0, le=1200.0)
    page_height_mm: float = Field(gt=10.0, le=1200.0)
    margin_mm: float = Field(default=10.0, ge=0.0, le=60.0)
    """印刷边距（单侧毫米）；可用幅面 = 页面 − 2×margin。"""
    overlap_ratio: float = Field(default=0.05, ge=0.0, le=0.2)
    """相邻图幅重叠率（占单幅边长比例）。"""

    @model_validator(mode="after")
    def _usable_page(self) -> "GridSheetingRequest":
        if self.page_width_mm - 2 * self.margin_mm <= 0 or \
                self.page_height_mm - 2 * self.margin_mm <= 0:
            raise ValueError("margin leaves no usable page area")
        return self


class GridSheet(BaseModel):
    """单幅计划（几何 + 邻接；无数据载荷）。"""

    model_config = ConfigDict(frozen=True)

    sheet_id: str = Field(min_length=2, max_length=16)
    row: int = Field(ge=0)
    """行号（0 = 最北行）。"""
    col: int = Field(ge=0)
    """列号（0 = 最西列）。"""
    projected_bounds: Tuple[float, float, float, float]
    """投影坐标范围 (xmin, ymin, xmax, ymax)，米（round 3 位）。"""
    bounds_wgs84: Tuple[float, float, float, float]
    """WGS84 范围 (W, S, E, N)，度（round 9 位；反投影 bbox 过覆盖披露）。"""
    scale: int
    neighbors: Dict[str, Optional[str]]
    """四向邻接（{"n","s","e","w"} → 图幅 id 或 None）。"""


class GridSheetingPlan(BaseModel):
    """网格分幅计划（确定性；JSON 序列化逐字节可复现）。"""

    model_config = ConfigDict(frozen=True)

    projection: str
    """proj4/CRS 描述（审计与 manifest 披露用）。"""
    rows: int = Field(ge=1, le=MAX_ATLAS_PAGES)
    cols: int = Field(ge=1, le=MAX_ATLAS_PAGES)
    scale: int
    sheets: List[GridSheet] = Field(max_length=MAX_ATLAS_PAGES)
    coverage_ok: bool
    disclosures: List[str] = Field(default_factory=list, max_length=8)
    request: GridSheetingRequest

    @property
    def sheet_count(self) -> int:
        return len(self.sheets)

    def sheet_by_id(self, sheet_id: str) -> Optional[GridSheet]:
        for s in self.sheets:
            if s.sheet_id == sheet_id:
                return s
        return None


def _transformers(proj4: str) -> Any:
    """proj4 → (forward, inverse) Transformer 对（每次现建）。

    全计划实测 <1 ms（20 幅 × 8 采样点 0.65 ms 量级）—— 缓存无性能必要；
    每次现建让「无模块级可变态」的确定性声明更简单（同进程/跨进程输出
    逐位一致，pyproj 3.8/PROJ 9.8 实测）。
    """
    from pyproj import Transformer

    fwd = Transformer.from_crs("EPSG:4326", proj4, always_xy=True)
    inv = Transformer.from_crs(proj4, "EPSG:4326", always_xy=True)
    return fwd, inv


def _projection_for(
    bbox: Tuple[float, float, float, float], disclosures: List[str],
) -> str:
    """bbox → 投影定义（|中心纬|<60 UTM 带；否则 Albers 等积）。

    - UTM 带 = 中心经度所在六度带（clamp 1..60，防浮点中心 180.0 落入
      32661 UPS 语义）；角点距中央经线 >3°（标称域外）→ 披露变形
      ``grid_zone_edge_distortion``（比例尺失真仍在 0.2% 内，可分幅）。
    - aea 标准纬线按 bbox 纬度跨度六分拟合（S+span/6、N−span/6；经典
      规则）—— 宽带（60–85°）比例尺失真从 ±9% 级降到 ±6% 内，窄带行为
      不变；lat_1<lat_2 恒成立（span>0 已由 extent 校验保证）。
    """
    w, s, e, n = bbox
    clon = (w + e) / 2.0
    clat = (s + n) / 2.0
    if abs(clat) < _UTM_LAT_LIMIT:
        zone = max(1, min(60, int(math.floor((clon + 180.0) / 6.0)) + 1))
        south = "" if clat >= 0 else " +south"
        cm = zone * 6 - 183
        if max(abs(w - cm), abs(e - cm)) > 3.0:
            disclosures.append("grid_zone_edge_distortion")
        return f"+proj=utm +zone={zone}{south} +datum=WGS84 +units=m"
    span = n - s
    lat1 = s + span / 6.0
    lat2 = n - span / 6.0
    return (
        f"+proj=aea +lat_0={clat:.6f} +lon_0={clon:.6f} "
        f"+lat_1={lat1:.6f} +lat_2={lat2:.6f} +datum=WGS84 +units=m"
    )


def _validate_extent(bbox: Tuple[float, float, float, float]) -> None:
    """范围合法性（typed 拒绝；错误码即披露词表）。"""
    w, s, e, n = bbox
    if not all(-180.0 <= v <= 180.0 for v in (w, e)) or \
            not all(-90.0 <= v <= 90.0 for v in (s, n)):
        raise MapSpecSchemaError(
            "grid_extent_invalid",
            "bbox_wgs84 超出经纬度值域（经度 ±180 / 纬度 ±90）")
    if w >= e:
        # W≥E 在本契约里无法表达不跨 180° 的合法区间 —— 显式拒绝并
        # 指引拆分，绝不静默取模（隐式换日界线是错误分幅的常见根源）。
        raise MapSpecSchemaError(
            "grid_crosses_antimeridian",
            f"请求范围西界 {w} ≥ 东界 {e}：视为跨 180° 经线（或非法经度区间）；"
            "请拆分为两个不跨 180° 的范围分别分幅")
    if e - w >= 180.0:
        # 经度跨度 ≥180°：横向墨卡托相对中央经线 ±90° 外出现折叠/inf
        #（实测 |Δlon|∈[86°,96°] 即 x=y=inf）—— 任何 UTM 带都无法表达，
        # 显式拒绝而不是产出垃圾计划。
        raise MapSpecSchemaError(
            "grid_extent_invalid",
            f"经度跨度 {e - w}° ≥ 180°：横向墨卡托在反经线附近折叠/发散，"
            "请拆分为两个不跨 180° 的范围分别分幅")
    if s >= n:
        raise MapSpecSchemaError(
            "grid_extent_invalid",
            f"请求范围南界 {s} ≥ 北界 {n}：纬度区间为空")
    if abs(s) > _POLAR_LAT_LIMIT or abs(n) > _POLAR_LAT_LIMIT:
        raise MapSpecSchemaError(
            "grid_polar_unsupported",
            f"请求范围含 |lat|>{_POLAR_LAT_LIMIT:.0f}（[{s}, {n}]）：极区投影"
            "分幅不在本能力域内")


def _sheet_extent_m(
    page_usable_m: Tuple[float, float], scale: int,
) -> Tuple[float, float]:
    """可用幅面(mm) × 比例尺 → 单幅实地宽/高（米）。"""
    return (page_usable_m[0] * scale, page_usable_m[1] * scale)


def _grid_shape(
    extent_wh: Tuple[float, float], sheet_wh: Tuple[float, float],
    overlap: float,
) -> Tuple[int, int]:
    """投影 extent 与单幅尺寸 → (rows, cols)；步距 = 幅×(1−重叠)。

    浮点边界保护：比值落入 ±1e-9 相对带内按「恰好一格」处理（避免
    extent 恰等于幅宽时 ceil 抖动产生 2 列）。
    """
    eps = 1e-9

    def _count(extent: float, sheet: float) -> int:
        if extent <= sheet * (1.0 + eps):
            return 1
        step = sheet * (1.0 - overlap)
        return int(math.ceil((extent - sheet) / step - eps)) + 1

    return _count(extent_wh[1], sheet_wh[1]), _count(extent_wh[0], sheet_wh[0])


def _sheet_id(row: int, col: int) -> str:
    """图幅 id：行字母（A..，西北起）+ 两位列号（01..，西起）。"""
    letter = chr(ord("A") + row)
    return f"{letter}-{col + 1:02d}"


def expected_neighbors(
    row: int, col: int, rows: int, cols: int,
) -> Dict[str, Optional[str]]:
    """四向邻接（按行列索引的封闭规则；QA 复算同一函数 —— 单一事实源）。"""
    return {
        "n": _sheet_id(row - 1, col) if row > 0 else None,
        "s": _sheet_id(row + 1, col) if row + 1 < rows else None,
        "e": _sheet_id(row, col + 1) if col + 1 < cols else None,
        "w": _sheet_id(row, col - 1) if col > 0 else None,
    }


def _rz(v: float, nd: int) -> float:
    """round 并归一化 ``-0.0``（JSON 序列化不得出现 ``-0.0`` —— 确定性）。"""
    return round(v, nd) or 0.0


def _unwrap_lon(lon: float, ref_w: float) -> float:
    """反投影经度按请求分支展开（相对西界 ref_w 映射到 (ref_w−180, ref_w+180]）。

    合法请求贴近 180° 经线时 PROJ 把越线经度卷绕到 −180 侧（实测
    lon 179.9995 → −179.9938），直接 min/max 会让并集 bbox 覆盖判据
    打回合法计划 —— 展开到请求分支的连续语义（值可略超 ±180）。
    """
    return ref_w + ((lon - ref_w + 180.0) % 360.0) - 180.0


def plan_grid_sheets(
    request: GridSheetingRequest, *, max_sheets: int = MAX_ATLAS_PAGES,
) -> GridSheetingPlan:
    """分幅请求 → 确定性图幅计划（typed 拒绝；披露退化）。

    ``max_sheets``：成员页预算帽（planner 传
    ``min(page_budget, MAX_ATLAS_PAGES)`` —— 网格模式沿用全 driver 的
    ``page_budget`` 契约；**截断不适用**：网格页联合保证并集覆盖，砍页
    即破约，故超帽 = typed 拒绝 + 附符合预算的建议比例尺）。

    纯函数：同一请求恒产出同一计划（JSON 序列化逐字节相同）。拒绝码
    ``grid_crosses_antimeridian`` / ``grid_polar_unsupported`` /
    ``grid_extent_invalid`` / ``grid_too_many_sheets``；退化披露
    ``grid_single_sheet``。
    """
    bbox = tuple(float(v) for v in request.bbox_wgs84)  # type: ignore[arg-type]
    _validate_extent(bbox)  # type: ignore[arg-type]

    disclosures: List[str] = []
    proj4 = _projection_for(bbox, disclosures)  # type: ignore[arg-type]
    fwd, inv = _transformers(proj4)

    w, s, e, n = bbox
    corners = [(w, s), (e, s), (e, n), (w, n)]
    px = [fwd.transform(lon, lat)[0] for lon, lat in corners]
    py = [fwd.transform(lon, lat)[1] for lon, lat in corners]
    if not all(math.isfinite(v) for v in (*px, *py)):
        # 投影奇点守卫（belt-and-suspenders：经度跨度守卫已封主路径，
        # 数值面仍 fail-closed —— 绝不产出含 inf/nan 的分幅计划）。
        raise MapSpecSchemaError(
            "grid_extent_invalid",
            "请求范围在该投影下产生非有限坐标（投影奇点）")
    xmin, xmax = min(px), max(px)
    ymin, ymax = min(py), max(py)
    ext_w, ext_h = xmax - xmin, ymax - ymin

    usable_w_m = (request.page_width_mm - 2 * request.margin_mm) / 1000.0
    usable_h_m = (request.page_height_mm - 2 * request.margin_mm) / 1000.0
    sheet_w, sheet_h = _sheet_extent_m((usable_w_m, usable_h_m), request.target_scale)
    rows, cols = _grid_shape((ext_w, ext_h), (sheet_w, sheet_h), request.overlap_ratio)

    cap = max(1, min(int(max_sheets), MAX_ATLAS_PAGES))
    if rows * cols > cap:
        factor = int(math.ceil(math.sqrt((rows * cols) / cap)))
        suggested = request.target_scale * factor
        raise MapSpecSchemaError(
            "grid_too_many_sheets",
            f"网格 {rows}×{cols}={rows * cols} 幅超成员页预算 {cap}"
            f"（上限 {MAX_ATLAS_PAGES}）；截断会破坏并集覆盖，不予分幅 —— "
            f"建议比例尺 ≥ 1:{suggested}（当前 1:{request.target_scale}）")
    if rows == 1 and cols == 1:
        disclosures.append("grid_single_sheet")

    # 网格中心对齐 extent 中心：过冲对称、确定性（西北角锚定会把过冲
    # 全压到东侧/南侧，边界图幅覆盖不均）。
    step_x = sheet_w * (1.0 - request.overlap_ratio)
    step_y = sheet_h * (1.0 - request.overlap_ratio)
    total_w = (cols - 1) * step_x + sheet_w
    total_h = (rows - 1) * step_y + sheet_h
    x0 = (xmin + xmax) / 2.0 - total_w / 2.0
    y0 = (ymin + ymax) / 2.0 - total_h / 2.0

    sheets: List[GridSheet] = []
    for row in range(rows):
        for col in range(cols):
            sxmin = x0 + col * step_x
            symin = y0 + (rows - 1 - row) * step_y  # row 0 = 最北行
            sxmax = sxmin + sheet_w
            symax = symin + sheet_h
            lons: List[float] = []
            lats: List[float] = []
            for tx in _SAMPLE_TS:
                for ty in _SAMPLE_TS:
                    if tx in (0.0, 1.0) or ty in (0.0, 1.0):  # 边界点（3×3 去中心）
                        lon, lat = inv.transform(sxmin + tx * sheet_w,
                                                 symin + ty * sheet_h)
                        lons.append(_unwrap_lon(lon, w))
                        lats.append(lat)
            sheet = GridSheet(
                sheet_id=_sheet_id(row, col),
                row=row,
                col=col,
                projected_bounds=(
                    _rz(sxmin, 3), _rz(symin, 3), _rz(sxmax, 3), _rz(symax, 3)),
                bounds_wgs84=(
                    _rz(min(lons), 9), _rz(min(lats), 9),
                    _rz(max(lons), 9), _rz(max(lats), 9)),
                scale=request.target_scale,
                neighbors=expected_neighbors(row, col, rows, cols),
            )
            sheets.append(sheet)

    coverage_ok = (total_w * total_h) >= (ext_w * ext_h) * _COVERAGE_RATIO_MIN \
        and x0 <= xmin + 1e-6 and y0 <= ymin + 1e-6 \
        and x0 + total_w >= xmax - 1e-6 and y0 + total_h >= ymax - 1e-6

    return GridSheetingPlan(
        projection=proj4,
        rows=rows,
        cols=cols,
        scale=request.target_scale,
        sheets=sheets,
        coverage_ok=coverage_ok,
        disclosures=disclosures,
        request=request,
    )


def union_covers_request(plan: GridSheetingPlan) -> bool:
    """图幅并集覆盖校验（QA 第 6 门复算入口）。

    投影面：sheets 的 projected_bounds min/max ⊇ 请求 bbox 4 角的投影
    extent；WGS84 面：sheets 的 bounds min/max ⊇ 请求 bbox（反投影 bbox
    过覆盖使该判据保守成立 —— 报告的是「至少覆盖」，符合门语义）。
    空 sheets（防御：``plan_grid_sheets`` 不可达，rows/cols ≥1）→ False
    —— 覆盖判据 fail-closed，绝不抛裸异常炸 QA。
    """
    if not plan.sheets:
        return False
    req = plan.request.bbox_wgs84
    fwd, _ = _transformers(plan.projection)
    corners = [(req[0], req[1]), (req[2], req[1]), (req[2], req[3]), (req[0], req[3])]
    px = [fwd.transform(lon, lat)[0] for lon, lat in corners]
    py = [fwd.transform(lon, lat)[1] for lon, lat in corners]
    pminx = min(s.projected_bounds[0] for s in plan.sheets)
    pminy = min(s.projected_bounds[1] for s in plan.sheets)
    pmaxx = max(s.projected_bounds[2] for s in plan.sheets)
    pmaxy = max(s.projected_bounds[3] for s in plan.sheets)
    tol_m = 0.01
    projected_ok = (
        pminx <= min(px) + tol_m and pminy <= min(py) + tol_m
        and pmaxx >= max(px) - tol_m and pmaxy >= max(py) - tol_m
    )
    wminx = min(s.bounds_wgs84[0] for s in plan.sheets)
    wminy = min(s.bounds_wgs84[1] for s in plan.sheets)
    wmaxx = max(s.bounds_wgs84[2] for s in plan.sheets)
    wmaxy = max(s.bounds_wgs84[3] for s in plan.sheets)
    tol_deg = 1e-6
    wgs84_ok = (
        wminx <= req[0] + tol_deg and wminy <= req[1] + tol_deg
        and wmaxx >= req[2] - tol_deg and wmaxy >= req[3] - tol_deg
    )
    return bool(projected_ok and wgs84_ok)


def sheet_binding_view(sheet: GridSheet) -> Dict[str, Any]:
    """图幅 → binding/页编译注入投影（有界、无投影坐标载荷）。"""
    return {
        "sheet_id": sheet.sheet_id,
        "row": sheet.row,
        "col": sheet.col,
        "scale": sheet.scale,
        "bounds_wgs84": [_rz(v, 9) for v in sheet.bounds_wgs84],
        "neighbors": dict(sheet.neighbors),
    }


__all__ = [
    "GridSheet",
    "GridSheetingPlan",
    "GridSheetingRequest",
    "expected_neighbors",
    "plan_grid_sheets",
    "sheet_binding_view",
    "union_covers_request",
]
