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
  （``grid_too_many_sheets``，附建议比例尺）；多边形模式（ADR-0333）
  追加 ``grid_polygon_invalid``（<3 顶点/越域/包络≠bbox/自交/零面积）与
  ``grid_polygon_too_small``（裁剪后 0 格）。
- **披露而非拒绝**：比例尺/页面导致单幅 ≥ 请求范围时退化为 1×1 并披露
  ``grid_single_sheet``（诚实降级，不是错误）；多边形裁剪的跨界格按
  面积比阈值保留时披露 ``grid_cells_clipped``。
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
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.lib.cartography.mapspec_schema import MapSpecSchemaError
from app.lib.cartography.print_layout_schema import MAX_ATLAS_PAGES

#: 覆盖判据（目标书口径：并集面积 ≥ 请求面积 × 0.999）。
_COVERAGE_RATIO_MIN = 0.999

#: 多边形裁剪保留阈值（ADR-0333）：跨边界格 ∩面积/格面积 ≥ 0.3 保留。
_CLIP_KEEP_RATIO = 0.3
#: 阈值边界保护（与 ``_grid_shape`` 的 ±1e-9 相对带同手法：ratio 恰在
#: 0.3 附近时 GEOS 末位差异不翻转去留）。
_CLIP_RATIO_EPS = 1e-9
#: bbox == 多边形包络的契约容差（度）。
_POLYGON_ENVELOPE_TOL_DEG = 1e-9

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
    polygon_wgs84: Optional[List[Tuple[float, float]]] = Field(
        default=None, max_length=200)
    """P3 v3 ADR-0333：可选分幅范围多边形（WGS84 顶点 (lon, lat)，3..200 点）。

    在场时网格按多边形裁剪：格心在多边形内（含边界）保留；跨边界格按
    投影面 ∩面积/格面积 ≥ 0.3 保留并披露 ``grid_cells_clipped``；其余剔除
    （不入计划 —— 与 ``disable_cell`` 的「在册不出页」语义区分，这里是
    「范围外无格」）。**bbox_wgs84 必须等于多边形包络**（容差 1e-9 度）：
    bbox 继续驱动投影选择 / 网格铺铺 / 拒绝面（反经线/极区/跨度），
    polygon 只收窄保留集 —— 既有管线零改动。跨 180° 经线不在能力域
    （W≥E 包络被既有 ``grid_crosses_antimeridian`` 拒绝）。顶点帽 200 对齐
    走廊 centerline（``BOUNDED_LIST_KEYS`` 体积纪律；键名不含
    ``coordinates`` 等脱敏词表词，durable 参数忠实落库供 executor 重规划）。
    """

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
    disabled: bool = False
    """P3 ADR-0330：禁用格（``edit_grid_plan`` disable 操作置位）。

    True = 从成员页剔除但**保留在计划内**（索引页灰显示意必需几何；
    ``union_covers_request`` 过滤禁用格、QA 第 6 门按启用格数断言）。
    缺省 False = 既有计划（含走廊计划）零行为变化。"""
    bearing_deg: Optional[float] = None
    """P3 ADR-0330：轴线方位角（走廊分幅专用；``Geod`` AZ12 前向方位角，
    北顺时针，round 0.1°）。None = 网格图幅（无轴线语义；binding 投影
    不携带该键，既有网格页指纹字节不变）。"""


class GridSheetingPlan(BaseModel):
    """网格分幅计划（确定性；JSON 序列化逐字节可复现）。"""

    model_config = ConfigDict(frozen=True)

    plan_kind: Literal["grid", "corridor"] = "grid"
    """计划形态显式标记（ADR-0330 review P3-5：走廊/网格的鸭子类型分派
    用本字段，不用结构探针 —— 结构将来演化时不静默翻分支）。"""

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


def _validate_polygon_envelope(
    bbox: Tuple[float, float, float, float],
    vertices: List[Tuple[float, float]],
) -> None:
    """多边形形状校验（typed ``grid_polygon_invalid``；投影面校验在调用方）。

    判定顺序固定（词表单门，逐条给具体顶点证据）：顶点数 <3 → 坐标越域
    → 包络 ≠ bbox（bbox 是投影选择/网格铺铺/拒绝面的驱动域，多边形只
    收窄保留集 —— 不允许「bbox 大圈套多边形小圈」的双域漂移）。
    """
    if len(vertices) < 3:
        raise MapSpecSchemaError(
            "grid_polygon_invalid",
            f"分幅范围多边形至少需要 3 个顶点（得到 {len(vertices)}）")
    for lon, lat in vertices:
        if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
            raise MapSpecSchemaError(
                "grid_polygon_invalid",
                f"多边形顶点越域: ({lon}, {lat})（经度 ±180 / 纬度 ±90）")
    tol = _POLYGON_ENVELOPE_TOL_DEG
    env = (
        min(v[0] for v in vertices), min(v[1] for v in vertices),
        max(v[0] for v in vertices), max(v[1] for v in vertices))
    if any(abs(a - b) > tol for a, b in zip(env, bbox)):
        raise MapSpecSchemaError(
            "grid_polygon_invalid",
            f"bbox_wgs84 {bbox} 与多边形包络 {env} 不一致（容差 "
            f"{tol:.0e}°）：bbox 必须等于多边形包络 —— bbox 驱动投影选择"
            "与网格铺铺，多边形只收窄保留集")


def _projected_polygon(
    vertices: List[Tuple[float, float]], fwd: Any,
) -> Any:
    """WGS84 顶点 → 投影面 shapely Polygon（typed 校验；调用方现建现用）。

    校验：自交（``is_valid`` 含 bowtie/环重叠）、零/退化面积（三点共线）、
    投影坐标非有限（奇点守卫，与 bbox 4 角守卫同口径）。GEOS 布尔同构建
    逐位确定（与走廊 ``LineString.is_simple`` 同先例）；不缓存（模块纪律）。
    """
    from shapely.geometry import Polygon

    pts: List[Tuple[float, float]] = []
    for lon, lat in vertices:
        x, y = fwd.transform(float(lon), float(lat))
        if not (math.isfinite(x) and math.isfinite(y)):
            raise MapSpecSchemaError(
                "grid_polygon_invalid",
                f"顶点 ({lon}, {lat}) 在该投影下产生非有限坐标（投影奇点）")
        pts.append((x, y))
    poly = Polygon(pts)
    if not poly.is_valid:
        raise MapSpecSchemaError(
            "grid_polygon_invalid",
            "分幅范围多边形自交（bowtie/环重叠）：请简化或拆分顶点序列")
    if poly.area <= 1e-9:
        raise MapSpecSchemaError(
            "grid_polygon_invalid",
            "分幅范围多边形零面积（顶点共线或退化）：请检查顶点序列")
    return poly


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


def _polygon_cell_verdict(
    poly: Any, rect: Tuple[float, float, float, float],
) -> int:
    """多边形 × 格矩形去留判定（0=剔除 1=格心在内 2=跨界按阈值保留）。

    全程投影面（格是投影轴对齐矩形；WGS84 测地面与矩形不同构且引入第二
    套数值口径）。判定序：格心 ``covers``（含边界）→ 1；∩面积比 round 9
    位后 ≥ 0.3−1e-9（GEOS 末位抖动不翻转去留）→ 2；否则 0。返回 int 而
    非枚举：路径内联热循环，避免字符串比较（全计划毫秒级口径）。
    """
    from shapely.geometry import Point, box

    xmin, ymin, xmax, ymax = rect
    if poly.covers(Point((xmin + xmax) / 2.0, (ymin + ymax) / 2.0)):
        return 1
    inter = poly.intersection(box(xmin, ymin, xmax, ymax)).area
    ratio = round(inter / max((xmax - xmin) * (ymax - ymin), 1e-12), 9)
    return 2 if ratio >= _CLIP_KEEP_RATIO - _CLIP_RATIO_EPS else 0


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
    ``grid_extent_invalid`` / ``grid_too_many_sheets``；多边形模式追加
    ``grid_polygon_invalid``（形状/包络契约）/ ``grid_polygon_too_small``
    （裁剪后 0 格）；退化披露 ``grid_single_sheet`` / ``grid_cells_clipped``
    （ADR-0333：跨界格按阈值保留时披露）。

    多边形模式（``polygon_wgs84`` 在场）：网格照常按 bbox 铺铺，逐格
    判定去留（格心在内保留 / ∩面积比 ≥0.3 保留并计数 / 其余剔除），
    邻接只指向在册格（被剔除格置 None），``coverage_ok`` 改判
    「启用格并集 ∩ 多边形 ≥ 多边形面积 × 0.999」（投影面 shapely 布尔，
    同机构建逐位确定；GEOS 派生浮点不进序列化输出 —— 去留与披露是
    布尔/整数，``bounds_wgs84`` 仍出自既有 8 点采样管线）。
    """
    bbox = tuple(float(v) for v in request.bbox_wgs84)  # type: ignore[arg-type]
    _validate_extent(bbox)  # type: ignore[arg-type]
    polygon: Optional[List[Tuple[float, float]]] = None
    if request.polygon_wgs84 is not None:
        polygon = [(float(lon), float(lat)) for lon, lat in request.polygon_wgs84]
        _validate_polygon_envelope(bbox, polygon)  # type: ignore[arg-type]

    disclosures: List[str] = []
    proj4 = _projection_for(bbox, disclosures)  # type: ignore[arg-type]
    fwd, inv = _transformers(proj4)
    poly_proj = None
    if polygon is not None:
        poly_proj = _projected_polygon(polygon, fwd)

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
    if poly_proj is None and rows * cols > cap:
        factor = int(math.ceil(math.sqrt((rows * cols) / cap)))
        suggested = request.target_scale * factor
        raise MapSpecSchemaError(
            "grid_too_many_sheets",
            f"网格 {rows}×{cols}={rows * cols} 幅超成员页预算 {cap}"
            f"（上限 {MAX_ATLAS_PAGES}）；截断会破坏并集覆盖，不予分幅 —— "
            f"建议比例尺 ≥ 1:{suggested}（当前 1:{request.target_scale}）")
    # 多边形模式的预算帽在**裁剪后**按保留格数复判（裁剪前 rows×cols 超
    # 帽不必然超页：polygon 可能剔除大半格；裁剪后保留数才是成员页真值）。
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
    clipped_cells = 0
    kept_rects: List[Tuple[float, float, float, float]] = []
    for row in range(rows):
        for col in range(cols):
            sxmin = x0 + col * step_x
            symin = y0 + (rows - 1 - row) * step_y  # row 0 = 最北行
            sxmax = sxmin + sheet_w
            symax = symin + sheet_h
            if poly_proj is not None:
                verdict = _polygon_cell_verdict(
                    poly_proj, (sxmin, symin, sxmax, symax))
                if verdict == 0:
                    continue  # 范围外无格（非 disabled —— 不在计划内）
                if verdict == 2:
                    clipped_cells += 1
                kept_rects.append((sxmin, symin, sxmax, symax))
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

    if poly_proj is not None:
        if not sheets:
            raise MapSpecSchemaError(
                "grid_polygon_too_small",
                f"多边形范围裁剪后 0 格（格心全在多边形外且跨界格 ∩面积比 "
                f"< {_CLIP_KEEP_RATIO}）：范围过小或与网格错位，"
                "请扩大多边形或减小比例尺分母")
        if len(sheets) > cap:
            factor = int(math.ceil(math.sqrt(len(sheets) / cap)))
            suggested = request.target_scale * factor
            raise MapSpecSchemaError(
                "grid_too_many_sheets",
                f"多边形裁剪后保留 {len(sheets)} 幅仍超成员页预算 {cap}"
                f"（上限 {MAX_ATLAS_PAGES}）；截断会破坏多边形覆盖，"
                f"不予分幅 —— 建议比例尺 ≥ 1:{suggested}"
                f"（当前 1:{request.target_scale}）")
        # 邻接只指向在册格：被剔除方向的 id 置 None（诚实邻接 —— 纸面
        # 标注 N:<id> 不指向不存在的图幅；在册格的 id 与 expected_neighbors
        # 同一词表，bbox 全格模式不进本分支、输出字节不变）。
        kept_keys = {(s.row, s.col) for s in sheets}
        _dir_deltas = (("n", -1, 0), ("s", 1, 0), ("e", 0, 1), ("w", 0, -1))
        sheets = [
            s.model_copy(update={"neighbors": {
                d: (_sheet_id(s.row + dr, s.col + dc)
                    if (s.row + dr, s.col + dc) in kept_keys else None)
                for d, dr, dc in _dir_deltas
            }})
            for s in sheets
        ]
        if clipped_cells:
            disclosures.append("grid_cells_clipped")

    if poly_proj is not None:
        # 多边形模式覆盖判据（构造期）：启用格并集 ∩ 多边形 ≥ 多边形
        # 面积 × 0.999（QA 门 6 经 union_covers_request 同口径复算）。
        from shapely.geometry import box as _shp_box
        from shapely.ops import unary_union as _shp_union

        _cells = _shp_union([_shp_box(*r) for r in kept_rects])
        ratio = round(_cells.intersection(poly_proj).area / poly_proj.area, 9)
        coverage_ok = bool(ratio >= _COVERAGE_RATIO_MIN - _CLIP_RATIO_EPS)
    else:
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

    **多边形模式**（``request.polygon_wgs84`` 在场，ADR-0333）：投影面
    单门 —— 启用格并集 ∩ 多边形 ≥ 多边形面积 × 0.999（``_COVERAGE_RATIO_MIN``
    复用；构造期 ``coverage_ok`` 同口径 —— 计划输出与 QA 复算不各说各话）。
    bbox 包络双门在多边形模式下**替换而非叠加**：凹多边形的 bbox 角点
    必然伸出格并集，包络判据会误杀合法计划；与计划构造同款 shapely
    投影面布尔（同机构建逐位确定）。空 sheets / 空交 → False（fail-closed）。

    **bbox 模式**（缺省，语义不变）：sheets 的 projected_bounds min/max
    ⊇ 请求 bbox 4 角的投影 extent；WGS84 面：sheets 的 bounds min/max ⊇
    请求 bbox（反投影 bbox 过覆盖使该判据保守成立 —— 报告的是「至少
    覆盖」，符合门语义）。**禁用格过滤**（ADR-0330）：disabled 格不参与
    包络 —— 这是**包络级保守判据**：≥2×≥2 网格禁用任意单格（含角/边格）
    包络均不变 → 覆盖判据通过、真实洞由 ``disabled`` 标志 + QA
    ``disabled_sheet_count`` 如实披露（索引页灰显）；仅当整条边行/列禁用
    使包络收缩时判据才 fail-closed 打回。禁用洞的逐格级覆盖复核不在本
    函数语义内（保守披露而非假绿 —— 洞的区域确实不出页，成员页集合与
    计划一致由门 6 另证）。空 sheets（防御：``plan_grid_sheets`` 不可达，
    rows/cols ≥1）→ False —— 覆盖判据 fail-closed，绝不抛裸异常炸 QA。
    """
    enabled = [s for s in plan.sheets if not s.disabled]
    if not enabled:
        return False
    if getattr(plan, "plan_kind", "grid") == "corridor":
        # #2391 G-M2：走廊计划的请求域是**走廊带**（中心线 ± width/2，
        # 多排带含横向排偏移），不是中心线包络 bbox —— 复用构造期
        # ``_corridor_coverage_ok`` 同一采样口径独立复算（含多排横向
        # 边缘采样），再叠加下方包络双门（只收紧不放宽）。
        if not _corridor_plan_coverage_ok(plan):
            return False
    fwd, _ = _transformers(plan.projection)
    polygon = getattr(plan.request, "polygon_wgs84", None)
    if polygon:
        from shapely.geometry import Polygon as _shp_polygon
        from shapely.geometry import box as _shp_box
        from shapely.ops import unary_union as _shp_union

        pts = [fwd.transform(float(lon), float(lat)) for lon, lat in polygon]
        poly = _shp_polygon(pts)
        if poly.area <= 0:
            return False
        cells = _shp_union([_shp_box(*s.projected_bounds) for s in enabled])
        ratio = round(cells.intersection(poly).area / poly.area, 9)
        return bool(ratio >= _COVERAGE_RATIO_MIN - _CLIP_RATIO_EPS)
    req = plan.request.bbox_wgs84
    corners = [(req[0], req[1]), (req[2], req[1]), (req[2], req[3]), (req[0], req[3])]
    px = [fwd.transform(lon, lat)[0] for lon, lat in corners]
    py = [fwd.transform(lon, lat)[1] for lon, lat in corners]
    pminx = min(s.projected_bounds[0] for s in enabled)
    pminy = min(s.projected_bounds[1] for s in enabled)
    pmaxx = max(s.projected_bounds[2] for s in enabled)
    pmaxy = max(s.projected_bounds[3] for s in enabled)
    tol_m = 0.01
    projected_ok = (
        pminx <= min(px) + tol_m and pminy <= min(py) + tol_m
        and pmaxx >= max(px) - tol_m and pmaxy >= max(py) - tol_m
    )
    wminx = min(s.bounds_wgs84[0] for s in enabled)
    wminy = min(s.bounds_wgs84[1] for s in enabled)
    wmaxx = max(s.bounds_wgs84[2] for s in enabled)
    wmaxy = max(s.bounds_wgs84[3] for s in enabled)
    tol_deg = 1e-6
    wgs84_ok = (
        wminx <= req[0] + tol_deg and wminy <= req[1] + tol_deg
        and wmaxx >= req[2] - tol_deg and wmaxy >= req[3] - tol_deg
    )
    return bool(projected_ok and wgs84_ok)


def _corridor_plan_coverage_ok(plan: Any) -> bool:
    """走廊计划的沿线 + 横向覆盖复算（QA 门 6 与构造期同口径）。

    ``corridor_sheeting._corridor_coverage_ok`` 是构造期 ``coverage_ok``
    的事实源：中心线按 1/4 幅长采样，多排带（``rows > 1``）追加每个里程
    点沿法向 ±外排轴偏移的横向边缘采样。此处从计划自身重建投影
    Transformer 与横向幅面，使 QA 复算走**同一**采样面（而非只看
    ``request.bbox_wgs84`` 中心线包络）。异常 → False（fail-closed）。
    """
    from app.services.atlas_batch.corridor_sheeting import _corridor_coverage_ok

    request = plan.request
    try:
        fwd, inv = _transformers(plan.projection)
        across_m = (float(request.page_height_mm) - 2 * float(request.margin_mm)) \
            / 1000.0 * float(request.target_scale)
        return bool(_corridor_coverage_ok(
            request,
            list(plan.sheets),
            fwd_t=fwd,
            inv_t=inv,
            n_rows=int(getattr(plan, "rows", 1) or 1),
            across_m=across_m,
        ))
    except Exception:  # noqa: BLE001 — 覆盖判据 fail-closed，不炸 QA
        return False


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


# ── 计划级编辑操作（ADR-0330 WP2；纯函数，与 plan_grid_sheets 同确定性纪律）──
#
# 不变量（QA 第 6 门复算面）：
# 1. 合并 = 共享**正长度完整边**且并集恰为矩形（Σ面积 == 包络面积）——
#    范围并集不变、包络不变（union_covers_request 原样通过）；
# 2. 拆分 = 原格中心二分（direction x|y），子格精确铺贴父格；
# 3. 禁用 = disabled 置位、保留几何（索引页灰显），从成员页与覆盖包络剔除；
# 4. 任何编辑后：几何邻接重算（共享边检测，非行列推导 —— 编辑后格网
#    不规则，索引空间邻接会撒谎）、行列按「北→南带、带内西→东」确定性
#    重排（(row,col) 恒唯一，索引页格位不塌缩）、披露 ``grid_plan_edited``。

_EDIT_TOL_M = 1e-3
"""投影米容差（与 test_grid_sheeting.py:75-82 边相等断言同口径）。"""


class GridPlanEditOp(BaseModel):
    """计划编辑操作（闭合词表；kind 判别 + 按需字段）。"""

    model_config = ConfigDict(frozen=True)

    kind: Literal["merge_cells", "split_cell", "rename_sheet", "disable_cell"]
    ids: Optional[List[str]] = Field(default=None, max_length=8)
    """merge_cells：参与合并的图幅 id（≥2；非相邻 / 非矩形并集拒绝）。"""
    id: Optional[str] = Field(default=None, max_length=16)
    """split_cell / rename_sheet / disable_cell 的目标图幅 id。"""
    direction: Optional[Literal["x", "y"]] = None
    """split_cell：二分轴向（x = 东西分、y = 南北分）。"""
    new_id: Optional[str] = Field(default=None, min_length=2, max_length=16)
    """rename_sheet：新图幅 id（重名拒绝）。"""


def _require_enabled(*sheets: GridSheet) -> None:
    """操作目标含禁用格 → typed 拒绝（``grid_edit_disabled_overlap``）。"""
    for s in sheets:
        if s.disabled:
            raise MapSpecSchemaError(
                "grid_edit_disabled_overlap",
                f"图幅 {s.sheet_id} 已禁用：编辑操作不得作用于禁用格"
                "（先恢复再编辑）")


def _sheet_by_id(plan: GridSheetingPlan, sheet_id: str) -> GridSheet:
    for s in plan.sheets:
        if s.sheet_id == sheet_id:
            return s
    raise MapSpecSchemaError(
        "grid_edit_invalid", f"未知图幅 id: {sheet_id}（计划中不存在）")


def _rect_union(bounds: List[Tuple[float, float, float, float]],
                ) -> Tuple[Tuple[float, float, float, float], float]:
    """矩形列表 → (包络, Σ面积)；供合并的矩形铺贴校验。"""
    xmin = min(b[0] for b in bounds)
    ymin = min(b[1] for b in bounds)
    xmax = max(b[2] for b in bounds)
    ymax = max(b[3] for b in bounds)
    area_sum = sum((b[2] - b[0]) * (b[3] - b[1]) for b in bounds)
    return (xmin, ymin, xmax, ymax), area_sum


def _split_bounds(
    bounds: Tuple[float, float, float, float], direction: str,
) -> Tuple[Tuple[float, float, float, float],
           Tuple[float, float, float, float]]:
    """原格中心二分（x = 东西两半、y = 南北两半；子格精确铺贴父格）。"""
    xmin, ymin, xmax, ymax = bounds
    if direction == "x":
        mid = (xmin + xmax) / 2.0
        return ((xmin, ymin, mid, ymax), (mid, ymin, xmax, ymax))
    mid = (ymin + ymax) / 2.0
    return ((xmin, mid, xmax, ymax), (xmin, ymin, xmax, mid))


def _bounds_wgs84_for(
    projection: str, bounds: Tuple[float, float, float, float],
    ref_w: float,
) -> Tuple[float, float, float, float]:
    """投影矩形 → WGS84 bbox（与 plan_grid_sheets 同款 8 点采样 + 展开）。"""
    _fwd, inv = _transformers(projection)
    xmin, ymin, xmax, ymax = bounds
    w = xmax - xmin
    h = ymax - ymin
    lons: List[float] = []
    lats: List[float] = []
    for tx in _SAMPLE_TS:
        for ty in _SAMPLE_TS:
            if tx in (0.0, 1.0) or ty in (0.0, 1.0):
                lon, lat = inv.transform(xmin + tx * w, ymin + ty * h)
                lons.append(_unwrap_lon(lon, ref_w))
                lats.append(lat)
    return (_rz(min(lons), 9), _rz(min(lats), 9),
            _rz(max(lons), 9), _rz(max(lats), 9))


def _geometric_neighbors(sheets: List[GridSheet]) -> Dict[str, Dict[str, Optional[str]]]:
    """几何邻接检测 → 逐幅四向邻接（编辑后唯一诚实的邻接事实源）。

    网格图幅带重叠率（缺省 5%）：邻接 = **主轴相贴或正重叠 + 交叠轴满
    覆盖**：
    - 东/西邻：x 向相贴（|边界差|≤容差，拆分子格精确铺贴）或正重叠
     （网格重叠率），且 y 向覆盖对方全高（对角 5%×5% 重叠因 y 不满
      覆盖被排除）；
    - 南/北邻：y 向相贴或正重叠，且 x 向覆盖对方全宽（同列纵排）；
    - 方向 = 中心偏移符号。一格一侧触多邻（合并后可能）→ 取共享段最
      长者，并列取最北/最西 —— 确定性；纸面标注是单值词表（``E:<id>``），
      多邻取舍如实披露 ``grid_plan_edited``。
    """
    out: Dict[str, Dict[str, Optional[str]]] = {
        s.sheet_id: {"n": None, "s": None, "e": None, "w": None} for s in sheets
    }
    best: Dict[tuple, tuple] = {}  # (sheet_id, 方向) → (共享段长, tie, 邻 id)
    for a in sheets:
        for b in sheets:
            if a.sheet_id == b.sheet_id:
                continue
            ax0, ay0, ax1, ay1 = a.projected_bounds
            bx0, by0, bx1, by1 = b.projected_bounds
            x_ov = min(ax1, bx1) - max(ax0, bx0)
            y_ov = min(ay1, by1) - max(ay0, by0)
            ah, bh = ay1 - ay0, by1 - by0
            aw, bw = ax1 - ax0, bx1 - bx0
            dcx = (ax0 + ax1) / 2.0 - (bx0 + bx1) / 2.0
            dcy = (ay0 + ay1) / 2.0 - (by0 + by1) / 2.0
            x_touch = abs(ax1 - bx0) <= _EDIT_TOL_M or abs(ax0 - bx1) <= _EDIT_TOL_M
            y_touch = abs(ay1 - by0) <= _EDIT_TOL_M or abs(ay0 - by1) <= _EDIT_TOL_M
            if (x_ov > _EDIT_TOL_M or x_touch) \
                    and y_ov >= min(ah, bh) - _EDIT_TOL_M:
                # 同带横排：dcx<0 → a 西 b 东；dcx>0 → a 东 b 西
                #（并列 tie 键 = by1 取大 → 最北者胜，与 docstring 口径一致）
                if dcx < 0 and (max(y_ov, 0.0), by1, ) > best.get((a.sheet_id, "e"), (-1.0, 0.0, ""))[:2]:
                    best[(a.sheet_id, "e")] = (max(y_ov, 0.0), by1, b.sheet_id)
                if dcx > 0 and (max(y_ov, 0.0), by1, ) > best.get((a.sheet_id, "w"), (-1.0, 0.0, ""))[:2]:
                    best[(a.sheet_id, "w")] = (max(y_ov, 0.0), by1, b.sheet_id)
            if (y_ov > _EDIT_TOL_M or y_touch) \
                    and x_ov >= min(aw, bw) - _EDIT_TOL_M:
                # 同列纵排：dcy<0 → a 南 b 北；dcy>0 → a 北 b 南
                if dcy < 0 and (max(x_ov, 0.0), -bx0, ) > best.get((a.sheet_id, "n"), (-1.0, 0.0, ""))[:2]:
                    best[(a.sheet_id, "n")] = (max(x_ov, 0.0), -bx0, b.sheet_id)
                if dcy > 0 and (max(x_ov, 0.0), -bx0, ) > best.get((a.sheet_id, "s"), (-1.0, 0.0, ""))[:2]:
                    best[(a.sheet_id, "s")] = (max(x_ov, 0.0), -bx0, b.sheet_id)
    for (sid, direction), (_shared, _tie, nid) in best.items():
        out[sid][direction] = nid
    return out


def _renumber(sheets: List[GridSheet]) -> List[GridSheet]:
    """北→南分带、带内西→东编号（(row,col) 恒唯一；确定性）。

    带 = 唯一 ymin 值（round 3 位）降序分组；合并格归属其顶带，拆分子格
    同带依次占位 —— 索引页格位不塌缩、门 6 查表 (row,col) 单射。
    """
    by_ymin: Dict[float, List[GridSheet]] = {}
    for s in sheets:
        by_ymin.setdefault(_rz(s.projected_bounds[1], 3), []).append(s)
    out: List[GridSheet] = []
    for row, ymin in enumerate(sorted(by_ymin, reverse=True)):
        band = sorted(by_ymin[ymin], key=lambda s: s.projected_bounds[0])
        for col, s in enumerate(band):
            out.append(s.model_copy(update={"row": row, "col": col}))
    return out


def _with_sheets(plan: GridSheetingPlan, sheets: List[GridSheet]) -> GridSheetingPlan:
    """编辑后装配：几何邻接 + 行列重排 + 披露（纯函数出口）。"""
    neighbors = _geometric_neighbors(sheets)
    rebuilt = [
        s.model_copy(update={"neighbors": neighbors[s.sheet_id]})
        for s in sheets
    ]
    rebuilt = _renumber(rebuilt)
    disclosures = list(plan.disclosures)
    if "grid_plan_edited" not in disclosures:
        disclosures.append("grid_plan_edited")
    rows = max(s.row for s in rebuilt) + 1
    cols = max(s.col for s in rebuilt) + 1
    return plan.model_copy(update={
        "sheets": rebuilt, "rows": rows, "cols": cols,
        "disclosures": disclosures,
    })


def _edited_sheet(
    plan: GridSheetingPlan, sheet: GridSheet,
    **updates: Any,
) -> GridSheet:
    """编辑单格：投影边界更新时重算 WGS84 bbox（8 点采样同源）。"""
    if "projected_bounds" in updates:
        updates["bounds_wgs84"] = _bounds_wgs84_for(
            plan.projection, updates["projected_bounds"],
            plan.request.bbox_wgs84[0])
    return sheet.model_copy(update=updates)


def _op_merge(plan: GridSheetingPlan, op: GridPlanEditOp) -> GridSheetingPlan:
    if not op.ids or len(op.ids) < 2:
        raise MapSpecSchemaError(
            "grid_edit_invalid", "merge_cells 需要 ≥2 个图幅 id")
    members = [_sheet_by_id(plan, i) for i in op.ids]
    if len({m.sheet_id for m in members}) != len(members):
        raise MapSpecSchemaError(
            "grid_edit_invalid", "merge_cells 的图幅 id 重复")
    _require_enabled(*members)
    envelope, area_sum = _rect_union([m.projected_bounds for m in members])
    env_area = (envelope[2] - envelope[0]) * (envelope[3] - envelope[1])
    if area_sum < env_area - _EDIT_TOL_M:
        raise MapSpecSchemaError(
            "grid_edit_non_adjacent",
            f"merge_cells {op.ids} 并集非矩形铺贴（Σ面积 {area_sum:.3f} < "
            f"包络 {env_area:.3f}）：仅允许共享完整边的相邻格合并")
    # 合并格 id = 西北序第一员（确定性）；其余成员从计划剔除
    anchor = sorted(members, key=lambda s: (-s.projected_bounds[3],
                                            s.projected_bounds[0]))[0]
    merged = _edited_sheet(plan, anchor, projected_bounds=envelope)
    kept = [s for s in plan.sheets if s.sheet_id not in set(op.ids)]
    return _with_sheets(plan, kept + [merged])


def _op_split(plan: GridSheetingPlan, op: GridPlanEditOp) -> GridSheetingPlan:
    if not op.id or op.direction is None:
        raise MapSpecSchemaError(
            "grid_edit_invalid", "split_cell 需要 id 与 direction(x|y)")
    target = _sheet_by_id(plan, op.id)
    _require_enabled(target)
    if len(plan.sheets) + 1 > MAX_ATLAS_PAGES:
        raise MapSpecSchemaError(
            "grid_too_many_sheets",
            f"拆分后 {len(plan.sheets) + 1} 幅超成员页预算 {MAX_ATLAS_PAGES}")
    first_b, second_b = _split_bounds(target.projected_bounds, op.direction)
    base = target.sheet_id[:12]
    second_id = f"{base}-2"[:16]
    taken = {s.sheet_id for s in plan.sheets}
    n = 2
    # 后缀探测有界（review P3-4）：截断塌缩时 typed 拒绝，绝不无界 while
    while second_id in taken and n < 64:
        n += 1
        second_id = f"{base}-{n}"[:16]
    if second_id in taken:
        raise MapSpecSchemaError(
            "grid_edit_invalid",
            f"split_cell 无法为新子格分配唯一 id（{base}-n 全被占用）"
            "——请先重命名父格再拆分")
    first = _edited_sheet(plan, target, projected_bounds=first_b)
    second = _edited_sheet(
        plan, target, projected_bounds=second_b, sheet_id=second_id)
    kept = [s for s in plan.sheets if s.sheet_id != target.sheet_id]
    return _with_sheets(plan, kept + [first, second])


def _op_rename(plan: GridSheetingPlan, op: GridPlanEditOp) -> GridSheetingPlan:
    if not op.id or not op.new_id:
        raise MapSpecSchemaError(
            "grid_edit_invalid", "rename_sheet 需要 id 与 new_id")
    target = _sheet_by_id(plan, op.id)
    _require_enabled(target)
    if op.new_id == op.id:
        return plan
    if any(s.sheet_id == op.new_id for s in plan.sheets):
        raise MapSpecSchemaError(
            "grid_edit_invalid",
            f"rename_sheet 冲突：{op.new_id} 已存在（重名拒绝）")
    renamed = target.model_copy(update={"sheet_id": op.new_id})
    kept = [s for s in plan.sheets if s.sheet_id != op.id]
    return _with_sheets(plan, kept + [renamed])


def _op_disable(plan: GridSheetingPlan, op: GridPlanEditOp) -> GridSheetingPlan:
    if not op.id:
        raise MapSpecSchemaError("grid_edit_invalid", "disable_cell 需要 id")
    target = _sheet_by_id(plan, op.id)
    _require_enabled(target)
    if len([s for s in plan.sheets if not s.disabled]) - 1 < 1:
        raise MapSpecSchemaError(
            "grid_edit_invalid", "禁用后启用格为 0：至少保留 1 个启用格")
    disabled = target.model_copy(update={"disabled": True})
    kept = [s for s in plan.sheets if s.sheet_id != op.id]
    return _with_sheets(plan, kept + [disabled])


_OP_HANDLERS = {
    "merge_cells": _op_merge,
    "split_cell": _op_split,
    "rename_sheet": _op_rename,
    "disable_cell": _op_disable,
}


def edit_grid_plan(plan: GridSheetingPlan, op: GridPlanEditOp) -> GridSheetingPlan:
    """计划级编辑纯函数（ADR-0330 WP2）：``plan + op → 新计划``。

    两次调用同一 (plan, op) JSON 序列化逐字节相同；拒绝码
    ``grid_edit_non_adjacent``（合并非相邻/非矩形并集）、
    ``grid_edit_disabled_overlap``（操作目标含禁用格）、
    ``grid_edit_invalid``（未知 id / 重名 / 字段缺失）、
    ``grid_too_many_sheets``（拆分超帽）。编辑后：几何邻接重算、行列
    确定性重排、披露 ``grid_plan_edited``；范围包络不变（合并/拆分），
    覆盖校验（``union_covers_request``）随编辑重跑。
    """
    if plan.coverage_ok is False:
        # 编辑只接受可交付基线：基线本身覆盖不成立的计划（不可达——
        # plan_grid_sheets 保证 coverage_ok）不进入编辑域，fail-closed。
        raise MapSpecSchemaError(
            "grid_edit_invalid", "基线计划覆盖校验未通过，不可编辑")
    return _OP_HANDLERS[op.kind](plan, op)


def enabled_sheet_count(plan: GridSheetingPlan) -> int:
    """启用格数（QA 第 6 门期望页数；未编辑计划 == sheet_count）。"""
    return sum(1 for s in plan.sheets if not s.disabled)


__all__ = [
    "GridSheet",
    "GridSheetingPlan",
    "GridSheetingRequest",
    "GridPlanEditOp",
    "edit_grid_plan",
    "enabled_sheet_count",
    "expected_neighbors",
    "plan_grid_sheets",
    "sheet_binding_view",
    "union_covers_request",
]
