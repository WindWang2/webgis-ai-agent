"""Unit tests for raster tile streaming service (app/services/raster_tile_service.py)."""
import io
import os
import tempfile
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_bounds
from PIL import Image

from app.services.raster_tile_service import (
    tile_bounds_3857,
    _transparent_tile_png,
    _normalize_channel,
    render_raster_tile,
    RasterTileError,
)


def test_tile_bounds_3857_zoom0():
    bounds = tile_bounds_3857(0, 0, 0)
    assert len(bounds) == 4
    # Full world bounding box approx [-20037508, -20037508, 20037508, 20037508]
    assert abs(bounds[0] - (-20037508.342789244)) < 1.0
    assert abs(bounds[2] - 20037508.342789244) < 1.0


def test_transparent_tile_png():
    png_bytes = _transparent_tile_png(256)
    assert png_bytes.startswith(b"\x89PNG")
    img = Image.open(rasterio.io.MemoryFile(png_bytes) if hasattr(rasterio.io, "MemoryFile") else open_image_bytes(png_bytes))
    assert img.size == (256, 256)
    assert img.mode == "RGBA"


def open_image_bytes(b: bytes) -> Image.Image:
    import io
    return Image.open(io.BytesIO(b))


def test_render_raster_tile_synthetic_geotiff():
    # Create small synthetic GeoTIFF (EPSG:4326, Beijing area)
    with tempfile.NamedTemporaryFile(suffix=".tif", delete=False) as f:
        path = f.name

    try:
        width, height = 100, 100
        data = np.ones((1, height, width), dtype=np.float32) * 50.0
        transform = from_bounds(116.0, 39.0, 117.0, 40.0, width, height)

        with rasterio.open(
            path,
            "w",
            driver="GTiff",
            height=height,
            width=width,
            count=1,
            dtype="float32",
            crs="EPSG:4326",
            transform=transform,
            nodata=-9999.0,
        ) as dst:
            dst.write(data)

        # Render tile covering Beijing zoom 8 (z=8, x=210, y=100)
        png_bytes = render_raster_tile(path, z=8, x=210, y=100, tile_size=256)
        assert png_bytes.startswith(b"\x89PNG")

        img = open_image_bytes(png_bytes)
        assert img.size == (256, 256)
        assert img.mode == "RGBA"
    finally:
        os.unlink(path)


def _write_dual_region_tiff(path: str) -> None:
    """200x200 float32 GeoTIFF: left half 0, right half 1000, nodata top rows,
    one stray NaN pixel inside the left half."""
    width = height = 200
    data = np.zeros((1, height, width), dtype=np.float32)
    data[0, :, width // 2:] = 1000.0
    data[0, :5, :] = -9999.0  # declared nodata
    data[0, 20, 20] = np.nan  # NaN that is NOT the declared nodata
    transform = from_bounds(116.0, 39.0, 117.0, 40.0, width, height)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=transform,
        nodata=-9999.0,
    ) as dst:
        dst.write(data)


def test_render_uses_dataset_global_stretch_across_tiles(monkeypatch, tmp_path):
    """Issue #410: all tiles of one raster normalize with the SAME
    dataset-global min/max (no per-tile stretch -> no color seams), and
    nodata/NaN pixels never enter the global stats."""
    from app.services import raster_tile_service as svc

    path = str(tmp_path / "dual_region.tif")
    _write_dual_region_tiff(path)

    seen = []
    real_normalize = svc._normalize_channel

    def spy(arr, valid_mask, *stretch):
        seen.append(stretch)
        return real_normalize(arr, valid_mask, *stretch)

    monkeypatch.setattr(svc, "_normalize_channel", spy)

    rendered = []
    # Grid of tiles overlapping the raster footprint (z=8, Beijing area).
    for x in range(209, 213):
        for y in range(95, 100):
            png = svc.render_raster_tile(path, z=8, x=x, y=y, tile_size=256)
            img = Image.open(io.BytesIO(png))
            if np.asarray(img)[:, :, 3].any():
                rendered.append((x, y))

    assert len(rendered) >= 2, "expected at least two non-transparent tiles"

    # Every normalization across every tile used one identical stretch.
    assert seen, "no normalization happened"
    assert len(set(seen)) == 1
    vmin, vmax = seen[0]
    # Dataset-global stats over VALID data only: nodata row (-9999) and the
    # stray NaN pixel are excluded from the min/max.
    assert vmin == 0.0
    assert vmax == 1000.0

    # Stats are cached per (raster, fingerprint, band-subset) after the first render (C5).
    assert any(k[0] == path and k[-1] == (1,) for k in svc._STATS_CACHE)


def test_three_band_request_with_missing_band_raises_not_degrades(tmp_path):
    """P2: bands=(1,2,4) on a 3-band raster must raise BAND_OUT_OF_RANGE.

    The range filter previously left two indexes, which fell outside the
    count>=3 branch and silently rendered band 1 as a grayscale tile for an
    RGB request.
    """
    path = str(tmp_path / "three_band.tif")
    width = height = 100
    data = np.ones((3, height, width), dtype=np.uint16)
    transform = from_bounds(116.0, 39.0, 117.0, 40.0, width, height)
    with rasterio.open(
        path, "w", driver="GTiff", height=height, width=width,
        count=3, dtype="uint16", crs="EPSG:4326", transform=transform,
    ) as dst:
        dst.write(data)

    with pytest.raises(RasterTileError) as excinfo:
        render_raster_tile(path, z=8, x=210, y=97, tile_size=256, bands=(1, 2, 4))
    assert excinfo.value.code == "BAND_OUT_OF_RANGE"


def test_multiband_read_uses_indexes_not_all_bands(monkeypatch, tmp_path):
    """Issue #410: src.read is called with indexes=(1,2,3) — a >3-band raster
    is no longer decoded band-by-band (previously read ALL bands then sliced
    [:3], ~2x decode waste for 4+ band rasters)."""
    from app.services import raster_tile_service as svc

    path = str(tmp_path / "four_band.tif")
    width = height = 100
    base = np.linspace(0.0, 1.0, width * height, dtype=np.float32).reshape(1, height, width)
    data = np.repeat(base, 4, axis=0) * np.array([1.0, 100.0, 10000.0, 1e6]).reshape(4, 1, 1)
    transform = from_bounds(116.0, 39.0, 117.0, 40.0, width, height)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=4,
        dtype="float32",
        crs="EPSG:4326",
        transform=transform,
        nodata=-9999.0,
    ) as dst:
        dst.write(data)

    read_calls = []

    class RecordingReader:
        """Proxy around a real rasterio dataset that records read() calls."""

        def __init__(self, src):
            self._src = src

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._src.close()

        def __getattr__(self, name):
            return getattr(self._src, name)

        def read(self, *args, **kwargs):
            read_calls.append((args, kwargs))
            return self._src.read(*args, **kwargs)

    real_open = rasterio.open
    monkeypatch.setattr(
        rasterio, "open",
        lambda p, *a, **k: RecordingReader(real_open(p, *a, **k)),
    )

    png_bytes = svc.render_raster_tile(path, z=8, x=210, y=97, tile_size=256)
    assert png_bytes.startswith(b"\x89PNG")
    img = open_image_bytes(png_bytes)
    assert img.size == (256, 256)
    assert np.asarray(img)[:, :, 3].any()  # window actually overlaps the raster

    assert read_calls, "no read() calls recorded"
    for args, kwargs in read_calls:
        assert "indexes" in kwargs, f"read() called without indexes: {args=} {kwargs=}"
        assert kwargs["indexes"] == (1, 2, 3)

    # Stats cache holds exactly the 3 rendered bands (keyed by path+fingerprint+subset).
    # R6: entries are (stats, expire_at) — the stats tuple itself is [0].
    stats_keys = [k for k in svc._STATS_CACHE if k[0] == path and k[-1] == (1, 2, 3)]
    assert stats_keys
    assert len(svc._STATS_CACHE[stats_keys[0]][0]) == 3


def test_normalize_channel_explicit_stretch():
    """Issue #410: explicit dataset-global bounds override the per-tile min/max."""
    arr = np.array([[0.0, 50.0], [100.0, 100.0]])
    valid = np.ones_like(arr, dtype=bool)

    local = _normalize_channel(arr, valid)  # per-tile stretch 0..100
    assert local[0, 0] == 0
    assert local[0, 1] == int(50 / 100 * 255)

    global_ = _normalize_channel(arr, valid, 0.0, 200.0)  # global stretch 0..200
    assert global_[0, 1] == int(50 / 200 * 255)
    assert global_[1, 1] == int(100 / 200 * 255)  # not clipped to 255 by local max

    # vmax == vmin -> zeros (constant band renders as 0).
    flat = _normalize_channel(arr, valid, 5.0, 5.0)
    assert (flat == 0).all()


# ---------------------------------------------------------------------------
# Issue #595: low-zoom reads must be decimated (out_shape), not full-res
# ---------------------------------------------------------------------------


def test_low_zoom_tile_read_is_decimated_to_destination(monkeypatch, tmp_path):
    """A low-zoom tile whose window covers a large raster must not decode it
    at native resolution: the render read passes an out_shape scaled to the
    256px destination (~256×256 buffer, not window×window) so GDAL can serve
    it from an overview and per-request memory stays bounded — a 10000²
    uint16×3 full decode (~600MB) becomes ~200KB per request."""
    from app.services import raster_tile_service as svc

    path = str(tmp_path / "big.tif")
    width = height = 4000
    ramp = np.arange(width * height, dtype=np.float32).reshape(1, height, width)
    data = (ramp % 1000) / 10.0
    transform = from_bounds(116.0, 39.0, 117.0, 40.0, width, height)
    with rasterio.open(
        path, "w", driver="GTiff", height=height, width=width, count=1,
        dtype="float32", crs="EPSG:4326", transform=transform, nodata=-9999.0,
    ) as dst:
        dst.write(data)

    read_calls = []

    class RecordingReader:
        """Proxy around a real rasterio dataset that records read() calls."""

        def __init__(self, src):
            self._src = src

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._src.close()

        def __getattr__(self, name):
            return getattr(self._src, name)

        def read(self, *args, **kwargs):
            read_calls.append((args, kwargs))
            return self._src.read(*args, **kwargs)

    real_open = rasterio.open
    monkeypatch.setattr(
        rasterio, "open",
        lambda p, *a, **k: RecordingReader(real_open(p, *a, **k)),
    )

    png_bytes = svc.render_raster_tile(path, z=8, x=210, y=97, tile_size=256)
    img = open_image_bytes(png_bytes)
    assert np.asarray(img)[:, :, 3].any()  # window actually overlaps the raster

    # The RENDER read is the one with out_shape ≈ destination (256²); the
    # stats read is decimated to at most _STATS_MAX_SIDE per side instead.
    render_reads = [
        kwargs
        for args, kwargs in read_calls
        if kwargs.get("indexes") == (1,) and kwargs.get("out_shape") is not None
        and kwargs["out_shape"][1] * kwargs["out_shape"][2] <= 256 * 256
    ]
    assert render_reads, "render read was NOT decimated to ~256x256"
    kwargs = render_reads[0]
    win = kwargs["window"]
    assert kwargs["out_shape"][1] > 0 and kwargs["out_shape"][2] > 0
    # Window here is thousands of pixels wide — the read must be a small
    # fraction of it (never the native window size).
    assert kwargs["out_shape"][1] < win.height / 2
    assert kwargs["out_shape"][2] < win.width / 2


# ---------------------------------------------------------------------------
# Issue #596: nodata-less rasters must NOT treat 0 as nodata
# ---------------------------------------------------------------------------


def _write_nodata_less_tiff(path):
    """200x200 float32 GeoTIFF WITHOUT a declared nodata tag: left half true
    0.0 data (flat 0° slope / 0°C style), right half 1000.0, one NaN pixel
    inside the left half (genuine non-data)."""
    width = height = 200
    data = np.zeros((1, height, width), dtype=np.float32)
    data[0, :, width // 2:] = 1000.0
    data[0, 20, 20] = np.nan  # real NaN with NO declared nodata
    transform = from_bounds(116.0, 39.0, 117.0, 40.0, width, height)
    with rasterio.open(
        path, "w", driver="GTiff", height=height, width=width,
        count=1, dtype="float32", crs="EPSG:4326", transform=transform,
    ) as dst:
        dst.write(data)


def test_nodata_less_raster_zero_pixels_render_opaque(monkeypatch, tmp_path):
    """Issue #596: a raster with NO declared nodata must not treat 0 as
    nodata — true 0-valued pixels (flat slope 0°, 0°C, sea level 0m) render
    opaque black instead of being punched transparent and excluded from the
    stretch. Only genuine non-finite pixels (NaN) stay transparent."""
    from app.services import raster_tile_service as svc

    path = str(tmp_path / "nodata_less.tif")
    _write_nodata_less_tiff(path)

    seen = []
    real_normalize = svc._normalize_channel

    def spy(arr, valid_mask, *stretch):
        seen.append(stretch)
        return real_normalize(arr, valid_mask, *stretch)

    monkeypatch.setattr(svc, "_normalize_channel", spy)

    # Tile inside the all-zero left half, below the NaN row: every pixel is a
    # real 0 and must render opaque black (was: fully transparent).
    png0 = svc.render_raster_tile(path, z=10, x=842, y=389, tile_size=256)
    px0 = np.asarray(open_image_bytes(png0))
    assert (px0[:, :, 3] > 0).mean() > 0.99  # zeros are data, not holes
    opaque0 = px0[px0[:, :, 3] > 0]
    assert (opaque0[:, 0] == 0).all()        # and they render as value 0

    # Tile containing the NaN pixel: NaN stays transparent (genuine
    # non-data) while surrounding zeros remain opaque.
    png_nan = svc.render_raster_tile(path, z=10, x=842, y=388, tile_size=256)
    px_nan = np.asarray(open_image_bytes(png_nan))
    assert (px_nan[:, :, 3] == 255).any()   # not fully transparent
    assert (px_nan[:, :, 3] == 0).any()     # the NaN pixel is punched out
    assert (px_nan[:, :, 3] == 255).sum() > (px_nan[:, :, 3] == 0).sum()

    # Zero pixels take part in the stretch: dataset-global vmin is the true
    # data minimum 0.0 (not silently re-stretched around the surviving 1000s).
    assert seen
    assert seen[0] == (0.0, 1000.0)


def test_nodata_less_three_band_zero_bands_not_holes(tmp_path):
    """Issue #596, 3-band path: RGB bands of true zeros must not be punched
    into alpha holes when no nodata is declared (was: band_valid all-False
    → fully transparent tile)."""
    path = str(tmp_path / "rgb_zero.tif")
    width = height = 200
    data = np.zeros((3, height, width), dtype=np.uint16)
    transform = from_bounds(116.0, 39.0, 117.0, 40.0, width, height)
    with rasterio.open(
        path, "w", driver="GTiff", height=height, width=width,
        count=3, dtype="uint16", crs="EPSG:4326", transform=transform,
    ) as dst:
        dst.write(data)

    from app.services import raster_tile_service as svc

    png_bytes = svc.render_raster_tile(path, z=8, x=210, y=97, tile_size=256)
    px = np.asarray(open_image_bytes(png_bytes))
    assert (px[:, :, 3] > 0).any()          # something renders at all
    opaque = px[px[:, :, 3] > 0]
    assert (opaque[:, :3] == 0).all()       # zero-valued RGB renders black


def test_invalidate_raster_ref_races_band_stats_without_exception(tmp_path):
    """CONC MAJOR-2（round1）：``invalidate_raster_ref`` 的 stats 扫描/删除
    与并发 ``_get_band_stats`` 的插入/过期弹出竞态 —— 修复前在
    ``_RASTER_CACHE_LOCK`` 内裸改 ``_STATS_CACHE``，触发
    "dictionary changed size during iteration"。修复后 stats 操作持
    ``_STATS_CACHE_LOCK``（锁序 raster→stats），并发下无异常且失效清干净。
    """
    import threading
    import time as _time

    from app.services import raster_tile_service as svc

    path = str(tmp_path / "race.tif")
    _write_dual_region_tiff(path)
    sid, ref = "sess-stats-race", "ref:race"
    svc.register_raster_ref(sid, ref, path)

    stop = _time.monotonic() + 2.0
    errors: list[BaseException] = []
    srcs: list = []

    def statser():
        # rasterio dataset 句柄不是线程安全的 —— 每个线程独立打开。
        src = rasterio.open(path)
        srcs.append(src)
        try:
            while _time.monotonic() < stop:
                svc._get_band_stats(path, src, (1,))
        except BaseException as exc:  # noqa: BLE001 - race observability
            errors.append(exc)
        finally:
            src.close()

    def invalidator():
        try:
            while _time.monotonic() < stop:
                svc.register_raster_ref(sid, ref, path)
                svc.invalidate_raster_ref(sid, ref)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    try:
        threads = [threading.Thread(target=statser) for _ in range(4)] + [
            threading.Thread(target=invalidator) for _ in range(2)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        assert not any(t.is_alive() for t in threads)
        assert not errors, f"race surfaced: {errors!r}"

        # 收尾：最后一次 invalidate 后该路径的 stats 条目必须清干净。
        svc._STATS_CACHE[(path, (1,))] = (((0.0, 1.0),), _time.monotonic() + 600)
        svc.register_raster_ref(sid, ref, path)
        cleared = svc.invalidate_raster_ref(sid, ref)
        assert cleared >= 1
        assert not [k for k in svc._STATS_CACHE if k[0] == path], "stats 必须被清除"
    finally:
        for src in srcs:
            src.close()


def test_crs_less_raster_refuses_to_assume_3857(tmp_path):
    """F-GEO-06: a CRS-less raster must not be silently placed in EPSG:3857."""
    path = str(tmp_path / "crs_less.tif")
    width = height = 100
    data = np.ones((1, height, width), dtype=np.float32) * 50.0
    # Bounds look geographic (Beijing) — assuming 3857 would misplace this DEM.
    transform = from_bounds(116.0, 39.0, 117.0, 40.0, width, height)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=height,
        width=width,
        count=1,
        dtype="float32",
        crs=None,
        transform=transform,
        nodata=-9999.0,
    ) as dst:
        dst.write(data)

    with pytest.raises(RasterTileError) as excinfo:
        render_raster_tile(path, z=8, x=210, y=97, tile_size=256)
    assert excinfo.value.code == "MISSING_CRS"

    # Explicit source_crs is accepted when the file itself has no tag.
    png = render_raster_tile(
        path, z=8, x=210, y=97, tile_size=256, source_crs="EPSG:4326"
    )
    assert png.startswith(b"\x89PNG")
    img = open_image_bytes(png)
    assert img.size == (256, 256)
    assert np.asarray(img)[:, :, 3].any()


def test_in_place_overwrite_serves_new_tiles(tmp_path):
    """F-GEO-03: overwriting a raster in place must not serve the cached old tile."""
    from app.services import raster_tile_service as svc

    path = str(tmp_path / "scene_filled.tif")
    width = height = 100
    transform = from_bounds(116.0, 39.0, 117.0, 40.0, width, height)

    def _write(flip: bool) -> None:
        # Left/right split so min/max stretch cannot collapse two constant
        # rasters to the same PNG (a uniform 10 and a uniform 240 both
        # normalize to a flat tile).
        data = np.zeros((1, height, width), dtype=np.float32)
        data[0, :, : width // 2] = 0.0
        data[0, :, width // 2 :] = 1000.0
        if flip:
            data = 1000.0 - data
        with rasterio.open(
            path,
            "w",
            driver="GTiff",
            height=height,
            width=width,
            count=1,
            dtype="float32",
            crs="EPSG:4326",
            transform=transform,
            nodata=-9999.0,
        ) as dst:
            dst.write(data)
        # Guarantee a newer mtime even on coarse timestamp filesystems.
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

    with svc._RASTER_CACHE_LOCK:
        svc._RASTER_TILE_CACHE.clear()
        svc._raster_tile_total_bytes = 0
    with svc._STATS_CACHE_LOCK:
        stale = [k for k in svc._STATS_CACHE if k[0] == path]
        for k in stale:
            svc._STATS_CACHE.pop(k, None)

    _write(False)
    first = render_raster_tile(path, z=8, x=210, y=97, tile_size=256)
    first_px = np.asarray(open_image_bytes(first))

    _write(True)
    second = render_raster_tile(path, z=8, x=210, y=97, tile_size=256)
    second_px = np.asarray(open_image_bytes(second))

    assert first != second
    # Valid pixels must actually change; a cache hit would be byte-identical.
    mask = first_px[:, :, 3] > 0
    assert mask.any()
    assert not np.array_equal(first_px[mask], second_px[mask])


def test_in_place_overwrite_serves_new_terrarium_tiles(tmp_path):
    """#2431：terrarium 缓存键含文件指纹 —— DEM 被原地覆盖后必须返回新
    编码（与彩色路径 test_in_place_overwrite_serves_new_tiles 对等）。"""
    from app.services import raster_tile_service as svc
    from app.services.raster_tile_service import render_terrarium_tile

    path = str(tmp_path / "dem.tif")
    width = height = 100
    transform = from_bounds(116.0, 39.0, 117.0, 40.0, width, height)
    # 9/210/97 覆盖 (116–117E, 39–40N) 一带的可见瓦片。
    z, x, y = 8, 210, 97

    def _write(elevation: float) -> None:
        data = np.full((1, height, width), elevation, dtype=np.float32)
        with rasterio.open(
            path,
            "w",
            driver="GTiff",
            height=height,
            width=width,
            count=1,
            dtype="float32",
            crs="EPSG:4326",
            transform=transform,
            nodata=-9999.0,
        ) as dst:
            dst.write(data)
        # 粗时间戳文件系统上也保证 mtime 前移（指纹两条轴之一）。
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

    with svc._RASTER_CACHE_LOCK:
        svc._RASTER_TILE_CACHE.clear()
        svc._raster_tile_total_bytes = 0

    _write(100.0)
    first = render_terrarium_tile(path, z=z, x=x, y=y, tile_size=256)

    _write(2000.0)
    second = render_terrarium_tile(path, z=z, x=x, y=y, tile_size=256)

    assert first.startswith(b"\x89PNG") and second.startswith(b"\x89PNG")
    assert first != second, (
        "in-place DEM overwrite must not serve the stale terrarium tile"
    )
    first_px = np.asarray(open_image_bytes(first))
    second_px = np.asarray(open_image_bytes(second))
    mask = first_px[:, :, 3] > 0
    assert mask.any()
    # 高程差 1900 m → terrarium R/G 通道必然位移（8 m/单位 → 237 个色阶）。
    assert not np.array_equal(first_px[mask, :3], second_px[mask, :3])
