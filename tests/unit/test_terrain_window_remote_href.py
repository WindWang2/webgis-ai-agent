"""terrain_profile/LOS/地表量测读取链的远程 href 路由回归（Open-6 r2 证据）。

r2 stepError：`cannot open raster '/home/.../runtime/data/https:/copernicus-dem-30m...'`
—— 模型把 fetch_dem 资产 href（https URL）传给 terrain_profile，
`_read_terrain_window` 却把它塞进本地沙箱 validate_data_path 拼成
`data_dir/https:/...` 错位路径；即便路径不烂，裸 rasterio.open 也绕过
guarded opener 的连接级 SSRF 钉扎。
修复：http(s) href 走 open_raster（validate_remote_href + pinned fsspec），
本地路径行为一字不变。
"""
from __future__ import annotations

from contextlib import contextmanager

import numpy as np
import pytest

from app.tools import _terrain_support as ts


class _FakeDataset:
    width = 4
    height = 4
    count = 1
    nodata = None
    dtypes = ["float32"]
    transform = type("T", (), {"__iter__": lambda self: iter((0.1, 0.0, 138.0, 0.0, -0.1, 36.0))})()
    bounds = type("B", (), {"left": 138.0, "bottom": 35.6, "right": 138.4, "top": 36.0})()
    crs = "EPSG:4326"

    def read(self, band):
        return np.arange(16, dtype="float64").reshape(4, 4) + 3000.0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_https_href_routes_through_guarded_open_raster(monkeypatch):
    calls = []

    @contextmanager
    def _fake_open_raster(uri, *args, **kwargs):
        calls.append(uri)
        yield _FakeDataset()

    monkeypatch.setattr(ts, "open_raster", _fake_open_raster, raising=False)
    # 若实现选择 import inside function，则补丁 env 模块同名绑定
    import app.lib.geo_raster.env as env_mod
    monkeypatch.setattr(env_mod, "open_raster", _fake_open_raster)

    arr, transform, crs, nodata, bounds = ts._read_terrain_window(
        "https://copernicus-dem-30m.s3.amazonaws.com/x/y.tif", None
    )
    assert calls == ["https://copernicus-dem-30m.s3.amazonaws.com/x/y.tif"]
    assert arr.shape == (4, 4)


def test_https_href_never_touches_local_sandbox(monkeypatch):
    """远程 href 不得进入 validate_data_path（错位路径的源头）。"""
    @contextmanager
    def _fake_open_raster(uri, *args, **kwargs):
        yield _FakeDataset()

    import app.lib.geo_raster.env as env_mod
    monkeypatch.setattr(env_mod, "open_raster", _fake_open_raster)
    monkeypatch.setattr(ts, "open_raster", _fake_open_raster, raising=False)

    def _explode(path, data_dir=None):
        raise AssertionError("validate_data_path must not be called for remote hrefs")

    monkeypatch.setattr(ts, "validate_data_path", _explode)
    arr, _, _, _, _ = ts._read_terrain_window(
        "https://copernicus-dem-30m.s3.amazonaws.com/x/y.tif", None
    )
    assert arr.shape == (4, 4)


def test_local_path_still_uses_classic_channel(monkeypatch, tmp_path):
    """本地路径行为零变化：仍经 validate_data_path + 裸 rasterio。"""
    seen = []
    real_validate = ts.validate_data_path

    def _spy(path, data_dir=None):
        seen.append(path)
        return real_validate(path, data_dir)

    monkeypatch.setattr(ts, "validate_data_path", _spy)
    with pytest.raises(Exception):
        # 文件不存在也没关系——关键点在 validate_data_path 被调用、
        # open_raster 不被调用（本地不信任远程通道）
        ts._read_terrain_window("nonexistent-local.tif", None)
    assert seen == ["nonexistent-local.tif"]
