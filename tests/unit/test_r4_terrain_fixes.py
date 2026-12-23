"""R4 评审修复（package F —— terrain）：F159 / F175 / F178 回归。

- F159（P1）：``_read_terrain_window`` 的窗口路径绕过栅格资源预算 —— 近全幅
  窗口必须与整读同款类型化拒绝，合法小窗口照常工作；
- F175（P2）：地形工具的 ``raster_path`` 只做全局 DATA_DIR containment ——
  绑定会话时必须是本会话 scoped roots 内的路径；
- F178（P2）：``ls_factor_analysis`` 把 Horn **度** 坡度当 percent 传给
  ``terrain_lib.ls_factor`` —— 45° 平面 DEM 的 LS 必须等于公式值。
"""
from __future__ import annotations

import math
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from app.lib.geo_analysis.raster_guard import (
    RasterResourceExceededError,
    RasterResourceGuard,
)
from app.tools import _terrain_support as ts

# 合成 DEM：40×40、10 m 像元、EPSG:32650（米制，无 cos-lat 换算干扰）。
_N = 40
_RES = 10.0
_ORIGIN_X = 500000.0
_ORIGIN_Y = 4000000.0


def _write_dem(path: Path, n: int = _N) -> str:
    dem = np.arange(n * n, dtype="float64").reshape(n, n) * 0.5
    with rasterio.open(
        str(path), "w", driver="GTiff", height=n, width=n, count=1,
        dtype="float32", crs="EPSG:32650",
        transform=from_origin(_ORIGIN_X, _ORIGIN_Y, _RES, _RES),
    ) as dst:
        dst.write(dem.astype("float32"), 1)
    return str(path)


@pytest.fixture()
def dem_path(tmp_path: Path) -> str:
    return _write_dem(tmp_path / "dem.tif")


@pytest.fixture()
def unscoped(monkeypatch) -> None:
    """不绑定运行时会话：路径只过全局 containment（此处恒等，tmp_path 可读）。"""
    monkeypatch.setattr(ts, "validate_data_path", lambda p, data_dir=None: str(p))


# xy_bbox 在栅格四周各留 3/4 px —— 经 _windowed_read 的 2 px 外扩后得到
# 37×37 的近全幅窗口（< (40-1)×(40-1)，不走整读回落路径）。
_NEAR_FULL_BBOX = (
    _ORIGIN_X + 3 * _RES, _ORIGIN_Y - (_N - 4) * _RES,
    _ORIGIN_X + (_N - 4) * _RES, _ORIGIN_Y - 3 * _RES,
)
_NEAR_FULL_PX = 37 * 37
# 中部 5×5 px 包络（像元 15..20）→ 外扩 2 px 后 [13:22]×[13:22] 的 9×9 小窗口。
_SMALL_BBOX = (
    _ORIGIN_X + 15 * _RES, _ORIGIN_Y - 20 * _RES,
    _ORIGIN_X + 20 * _RES, _ORIGIN_Y - 15 * _RES,
)
_SMALL_PX = 9 * 9


def _spy_reads(monkeypatch) -> list:
    """记录 DatasetReader.read 调用 —— 护栏必须在任何像元读取之前拒绝。"""
    import rasterio.io

    calls: list = []
    real_read = rasterio.io.DatasetReader.read

    def _spy(self, *args, **kwargs):
        calls.append(kwargs.get("window"))
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(rasterio.io.DatasetReader, "read", _spy)
    return calls


class TestF159WindowBypassesBudget:
    def test_near_full_window_rejected_like_full_read_budget(self, dem_path, unscoped, monkeypatch):
        """整读被 RASTER_FULL_READ_BUDGET_EXCEEDED 拒绝的同一栅格，差 3 px 的
        近全幅窗口必须得到同款类型化错误（此前完全不设防）。"""
        # 预算卡在「小窗口 972 B < cap < 近全幅窗口 16428 B < 整读 19200 B」。
        monkeypatch.setattr(RasterResourceGuard, "MAX_ESTIMATED_OUTPUT_BYTES", 10_000)
        calls = _spy_reads(monkeypatch)

        with pytest.raises(RasterResourceExceededError) as full:
            ts._read_terrain_window(dem_path, None)
        assert full.value.error_code == "RASTER_FULL_READ_BUDGET_EXCEEDED"

        with pytest.raises(RasterResourceExceededError) as near:
            ts._read_terrain_window(dem_path, None, xy_bbox=_NEAR_FULL_BBOX)
        assert near.value.error_code == full.value.error_code
        assert near.value.total_pixels == _NEAR_FULL_PX
        assert near.value.requested_width == 37
        assert near.value.requested_height == 37
        assert near.value.estimated_bytes == _NEAR_FULL_PX * (8 + 4)  # float64 + float32 源
        # 两次拒绝都发生在像元读取之前（零分配）。
        assert calls == []

    def test_near_full_window_rejected_like_full_read_grid_cap(self, dem_path, unscoped, monkeypatch):
        """check_grid 同理：像元数封套下近全幅窗口与整读同款 RASTER_RESOURCE_EXCEEDED。"""
        monkeypatch.setattr(RasterResourceGuard, "MAX_RASTER_PIXELS", 1_000)
        calls = _spy_reads(monkeypatch)

        with pytest.raises(RasterResourceExceededError) as full:
            ts._read_terrain_window(dem_path, None)
        assert full.value.error_code == "RASTER_RESOURCE_EXCEEDED"

        with pytest.raises(RasterResourceExceededError) as near:
            ts._read_terrain_window(dem_path, None, xy_bbox=_NEAR_FULL_BBOX)
        assert near.value.error_code == full.value.error_code
        assert near.value.total_pixels == _NEAR_FULL_PX
        assert calls == []

    def test_small_window_still_reads_under_the_same_budget(self, dem_path, unscoped, monkeypatch):
        """合法小窗口不受影响：同一预算下照常读取，transform/bounds 随窗口平移。"""
        monkeypatch.setattr(RasterResourceGuard, "MAX_ESTIMATED_OUTPUT_BYTES", 10_000)
        monkeypatch.setattr(RasterResourceGuard, "MAX_RASTER_PIXELS", 1_000)

        arr, transform, crs, nodata, bounds = ts._read_terrain_window(
            dem_path, None, xy_bbox=_SMALL_BBOX
        )
        assert arr.shape == (9, 9)
        assert arr.dtype == np.float64
        assert crs == "EPSG:32650"
        # 逐像元值 = 源栅格 [13:22, 13:22] 切片（窗口不得错位）。
        with rasterio.open(dem_path) as src:
            expected = src.read(1, window=rasterio.windows.Window(13, 13, 9, 9))
        np.testing.assert_allclose(arr, expected.astype("float64"))
        a, b, c, d, e, f = transform
        assert (a, b, d, e) == (_RES, 0.0, 0.0, -_RES)
        assert c == pytest.approx(_ORIGIN_X + 13 * _RES)
        assert f == pytest.approx(_ORIGIN_Y - 13 * _RES)
        assert bounds[0] == pytest.approx(_ORIGIN_X + 13 * _RES)
        assert bounds[3] == pytest.approx(_ORIGIN_Y - 13 * _RES)

    def test_terrain_profile_tool_rejects_near_full_vertices(self, dem_path, unscoped, monkeypatch):
        """工具面复现（评审给出的攻击面）：xy_bbox 由 terrain_profile 顶点包络驱动。"""
        from app.tools import terrain_analysis as ta
        from app.tools.registry import ToolRegistry

        reg = ToolRegistry()
        ta.register_terrain_tools(reg)
        profile = reg._tools["terrain_profile"]
        monkeypatch.setattr(RasterResourceGuard, "MAX_ESTIMATED_OUTPUT_BYTES", 10_000)

        minx, miny, maxx, maxy = _NEAR_FULL_BBOX
        with pytest.raises(RasterResourceExceededError) as near:
            profile(dem_path, [[minx, miny], [maxx, maxy]])
        assert near.value.error_code == "RASTER_FULL_READ_BUDGET_EXCEEDED"

        minx, miny, maxx, maxy = _SMALL_BBOX
        out = profile(dem_path, [[minx, miny], [maxx, maxy]])
        assert out["success"] is True
        assert out["geojson"]["features"][0]["geometry"]["coordinates"]


# ── F175：raster_path 的会话归属（scoped roots）────────────────────────


@contextmanager
def _bind_session(session_id: str, project_id: str | None = None) -> Iterator[None]:
    """绑定可信运行时会话（registry.dispatch 在同步工具线程里的同款上下文）。"""
    from app.core.runtime_context import bind_runtime_context

    with bind_runtime_context(session_id=session_id, project_id=project_id):
        yield


class TestF175ScopedRasterPath:
    def test_other_session_raster_rejected_own_session_allowed(self, monkeypatch, tmp_path: Path):
        """绑定会话 A 时：会话 B 的 DEM 路径被拒；会话 A 自己的路径可读；
           全局 DATA_DIR 之外的路径仍由 validate_data_path 拒绝。"""
        from app.services import scoped_raster_paths as srp

        data_dir = tmp_path / "data"
        own = data_dir / "sess-A"
        other = data_dir / "sess-B"
        own.mkdir(parents=True)
        other.mkdir(parents=True)
        own_dem = _write_dem(own / "own.tif")
        other_dem = _write_dem(other / "secret.tif")

        monkeypatch.setattr(ts, "validate_data_path", lambda p, data_dir=None: str(p))
        # 所有权账本（UploadRecord）依赖数据库 —— 测试里以确定 roots 替身。
        seen: list = []

        def _fake_roots(*, session_id=None, project_id=None):
            seen.append((session_id, project_id))
            return [data_dir / str(session_id or project_id)]

        monkeypatch.setattr(srp, "scoped_raster_roots", _fake_roots)

        with _bind_session("sess-A"):
            with pytest.raises(ts.TerrainRasterScopeError) as rejected:
                ts._read_terrain_window(other_dem, None)
            assert seen == [("sess-A", None)]
            assert rejected.value.error_code == "RASTER_PATH_OUTSIDE_OWNER_SCOPE"

            arr, _transform, _crs, _nodata, _bounds = ts._read_terrain_window(own_dem, None)
        assert arr.shape == (_N, _N)

    def test_scoped_error_is_a_value_error_with_correction_hint(self, monkeypatch, tmp_path: Path):
        """类型化错误经 registry.dispatch 映射为 VALIDATION_ERROR 信封。"""
        from app.services import scoped_raster_paths as srp
        from app.tools import terrain_analysis as ta
        from app.tools.registry import ToolRegistry

        data_dir = tmp_path / "data"
        (data_dir / "sess-A").mkdir(parents=True)
        (data_dir / "sess-B").mkdir(parents=True)
        foreign = _write_dem(data_dir / "sess-B" / "b.tif")

        monkeypatch.setattr(ts, "validate_data_path", lambda p, data_dir=None: str(p))
        monkeypatch.setattr(srp, "scoped_raster_roots", lambda **kw: [data_dir / str(kw.get("session_id"))])

        reg = ToolRegistry()
        ta.register_terrain_tools(reg)
        flow = reg._tools["flow_analysis"]

        with _bind_session("sess-A"), pytest.raises(ts.TerrainRasterScopeError) as rejected:
            flow(foreign, "flow_direction")
        assert isinstance(rejected.value, ValueError)
        assert "outside" in rejected.value.correction_hint
        assert rejected.value.to_dict()["code"] == "RASTER_PATH_OUTSIDE_OWNER_SCOPE"

    async def test_registry_dispatch_enforces_scope_for_bound_session(self, monkeypatch, tmp_path: Path):
        """真实调用链：dispatch(session_id=…) 绑定上下文 → 他人会话路径得到
        VALIDATION_ERROR 信封；本会话路径照常成功。"""
        from app.services import scoped_raster_paths as srp
        from app.tools import terrain_analysis as ta
        from app.tools.registry import ToolRegistry

        data_dir = tmp_path / "data"
        (data_dir / "sess-A").mkdir(parents=True)
        (data_dir / "sess-B").mkdir(parents=True)
        own = _write_dem(data_dir / "sess-A" / "a.tif")
        foreign = _write_dem(data_dir / "sess-B" / "b.tif")

        monkeypatch.setattr(ts, "validate_data_path", lambda p, data_dir=None: str(p))
        monkeypatch.setattr(srp, "scoped_raster_roots", lambda **kw: [data_dir / str(kw.get("session_id"))])

        reg = ToolRegistry()
        ta.register_terrain_tools(reg)

        rejected = await reg.dispatch(
            "flow_analysis", {"raster_path": foreign, "product": "flow_direction"},
            session_id="sess-A",
        )
        assert rejected["success"] is False
        assert rejected["code"] == "VALIDATION_ERROR"
        assert "栅格归属范围" in rejected["message"]

        ok = await reg.dispatch(
            "flow_analysis", {"raster_path": own, "product": "flow_direction"},
            session_id="sess-A",
        )
        assert ok["success"] is True

    def test_project_scope_union_and_unbound_fallback(self, monkeypatch, tmp_path: Path):
        """session+project 同时在场取并集（项目数据集的 DEM 可读）；未绑定任何
        作用域的直调保持全局 containment（既有行为，见报告 residual）。"""
        from app.services import scoped_raster_paths as srp

        data_dir = tmp_path / "data"
        for sub in ("sess-A", "projects/proj-7", "shared"):
            (data_dir / sub).mkdir(parents=True)
        session_dem = _write_dem(data_dir / "sess-A" / "a.tif")
        project_dem = _write_dem(data_dir / "projects" / "proj-7" / "p.tif")
        shared_dem = _write_dem(data_dir / "shared" / "legacy.tif")

        monkeypatch.setattr(ts, "validate_data_path", lambda p, data_dir=None: str(p))

        def _fake_roots(*, session_id=None, project_id=None):
            if session_id:
                return [data_dir / str(session_id)]
            return [data_dir / "projects" / str(project_id)]

        monkeypatch.setattr(srp, "scoped_raster_roots", _fake_roots)

        with _bind_session("sess-A", "proj-7"):
            assert ts._read_terrain_window(session_dem, None)[0].shape == (_N, _N)
            assert ts._read_terrain_window(project_dem, None)[0].shape == (_N, _N)
            with pytest.raises(ts.TerrainRasterScopeError):
                ts._read_terrain_window(shared_dem, None)

        # 无归属作用域：全局 containment 之外不再收窄（shared 仍可读）。
        assert ts._read_terrain_window(shared_dem, None)[0].shape == (_N, _N)

    def test_scope_resolution_failure_fails_closed(self, monkeypatch, tmp_path: Path):
        """归属根解析失败（非法 scope / 账本不可用）= 无法证明所有权 → 拒绝。"""
        from app.core.ssrf_http import DataFabricSecurityError
        from app.services import scoped_raster_paths as srp

        dem = _write_dem(tmp_path / "dem.tif")
        monkeypatch.setattr(ts, "validate_data_path", lambda p, data_dir=None: str(p))

        def _boom(**_kw):
            raise DataFabricSecurityError("invalid raster owner scope")

        monkeypatch.setattr(srp, "scoped_raster_roots", _boom)
        with _bind_session("bad scope!"), pytest.raises(ts.TerrainRasterScopeError):
            ts._read_terrain_window(dem, None)


# ── F178：ls_factor_analysis 的坡度单位契约 ──────────────────────────────


_LS_N_COLS, _LS_N_ROWS, _LS_CELL = 24, 8, 10.0


def _write_plane_45_dem(path: Path) -> str:
    """平面 DEM z = 10·col（10 m 像元）：内部列 dz/dx = 1、dz/dy = 0 → Horn 坡度恰 45°。

    Horn 3x3 对边界做 edge 复制：首/末列的梯度退化为 0.5（坡度 atan(0.5)），
    这是解析已知的边界效应，期望值据此逐列给出，不取自被测代码的输出。
    """
    cols = np.arange(_LS_N_COLS, dtype="float64")
    dem = np.tile(cols * _LS_CELL, (_LS_N_ROWS, 1))
    with rasterio.open(
        str(path), "w", driver="GTiff", height=_LS_N_ROWS, width=_LS_N_COLS,
        count=1, dtype="float64", crs="EPSG:32650",
        transform=from_origin(_ORIGIN_X, _ORIGIN_Y, _LS_CELL, _LS_CELL),
    ) as dst:
        dst.write(dem, 1)
    return str(path)


def _analytic_slope_deg_per_col() -> np.ndarray:
    """逐列解析坡度（度）：内部 45°，首末列 atan(0.5)。"""
    grad = np.ones(_LS_N_COLS, dtype="float64")
    grad[0] = grad[-1] = 0.5
    return np.degrees(np.arctan(grad))


def _mccool_m(slope_deg: np.ndarray) -> np.ndarray:
    """McCool 1987 m 表（按坡度 % 分档）。"""
    pct = np.tan(np.radians(slope_deg)) * 100.0
    m = np.full(pct.shape, 0.5)
    for bound, m_val in ((1.0, 0.2), (3.0, 0.3), (5.0, 0.4)):
        m = np.where(pct < bound, m_val, m)
    return m


def test_f178_ls_factor_mccool_on_planar_45_dem(unscoped, tmp_path: Path):
    """45° 平面 + flow_length=100：LS = (100/22.13)^0.5·(65.41·sin²θ+4.56·sinθ+0.065)
    = 76.51。把度当 percent 传入会得到 ≈27.5（低估 64%）。"""
    from app.tools import terrain_analysis as ta
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    ta.register_terrain_tools(reg)
    ls_factor_analysis = reg._tools["ls_factor_analysis"]
    dem = _write_plane_45_dem(tmp_path / "plane45.tif")

    out = ls_factor_analysis(dem, "mccool", 100.0)
    assert out["success"] is True
    slope_deg = _analytic_slope_deg_per_col()
    theta = np.radians(slope_deg)
    sin_t = np.sin(theta)
    m = _mccool_m(slope_deg)
    expected_cols = (100.0 / 22.13) ** m * (65.41 * sin_t**2 + 4.56 * sin_t + 0.065)
    expected = np.tile(expected_cols, (_LS_N_ROWS, 1))

    sample = np.asarray(out["sample"], dtype="float64")
    assert sample.shape == (_LS_N_ROWS, _LS_N_COLS)
    np.testing.assert_allclose(sample, expected, rtol=1e-9, atol=6e-5)
    # 公式闭式锚点：内部列全部是 45° 的 LS。
    interior = sample[:, 1:-1]
    closed_form = math.sqrt(100.0 / 22.13) * (
        65.41 * math.sin(math.pi / 4) ** 2 + 4.56 * math.sin(math.pi / 4) + 0.065
    )
    assert closed_form == pytest.approx(76.51, abs=0.01)
    np.testing.assert_allclose(interior, closed_form, rtol=1e-9, atol=6e-5)
    # 旧实现的错值（度被当成 percent）不得再出现。
    assert not np.any(np.isclose(interior, 27.54, atol=0.05))
    assert out["meta"]["slope_units"] == "degrees"


def test_f178_ls_factor_desmet_govers_on_planar_45_dem(unscoped, tmp_path: Path):
    """desmet_govers：LS = (m+1)·(SCA/22.13)^m·(sinβ/0.0896)^1.3，
    SCA = (accum+1)·cell_size，accum 为 D8 上游像元数。平面向西单调下降，
    每个像元的最陡下坡恰为正西 → accum[r, c] = ncols−1−c（解析可得）。"""
    from app.tools import terrain_analysis as ta
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    ta.register_terrain_tools(reg)
    ls_factor_analysis = reg._tools["ls_factor_analysis"]
    dem = _write_plane_45_dem(tmp_path / "plane45.tif")

    out = ls_factor_analysis(dem, "desmet_govers", 100.0)
    assert out["success"] is True
    slope_deg = _analytic_slope_deg_per_col()
    sin_t = np.sin(np.radians(slope_deg))
    m = _mccool_m(slope_deg)
    accum = (_LS_N_COLS - 1) - np.arange(_LS_N_COLS, dtype="float64")
    sca = (accum + 1.0) * _LS_CELL  # contour_width = cell_size = 10 m
    expected_cols = (m + 1.0) * (sca / 22.13) ** m * (sin_t / 0.0896) ** 1.3
    expected = np.tile(expected_cols, (_LS_N_ROWS, 1))

    sample = np.asarray(out["sample"], dtype="float64")
    np.testing.assert_allclose(sample, expected, rtol=1e-9, atol=6e-5)
    # 独立闭式锚点：内部列（45°，m=0.5），accum= ncols−1−c。
    c = 5
    anchor = 1.5 * math.sqrt(((_LS_N_COLS - c) * _LS_CELL) / 22.13) * (
        math.sin(math.pi / 4) / 0.0896
    ) ** 1.3
    assert sample[0, c] == pytest.approx(anchor, abs=6e-5)
    assert out["meta"]["slope_units"] == "degrees"
