"""#2391 G-M3 —— geo_analysis 栅格 lib 公共入口的路径纵深校验。

lib 被直调 / 绕过工具层 ``SpatialAnalyzer._prepare_raster_paths`` 时，
``raster_path`` 也不得逃出 ``DATA_DIR``（或其同级 ``tmp``），也不得是
GDAL 虚拟文件系统 / 远程 URI。
"""
from __future__ import annotations

import os

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from app.core.config import settings
from app.utils.path import validate_raster_input_path


@pytest.fixture()
def data_raster(tmp_path):
    """DATA_DIR 内的小栅格（conftest 把测试临时根钉在仓库 tmp/ 下）。"""
    path = tmp_path / "g.tif"
    with rasterio.open(
        str(path), "w", driver="GTiff", height=4, width=4, count=1,
        dtype="float32", crs="EPSG:4326", transform=from_origin(0, 4, 1, 1),
    ) as dst:
        dst.write(np.arange(16, dtype="float32").reshape(4, 4), 1)
    # 确认 fixture 本身在允许根内（否则下面的正向用例失去意义）
    assert validate_raster_input_path(str(path)) == os.path.realpath(str(path))
    return str(path)


def _square_fc():
    return {"type": "FeatureCollection", "features": [{
        "type": "Feature", "properties": {},
        "geometry": {"type": "Polygon", "coordinates": [[
            [0.5, 0.5], [3.5, 0.5], [3.5, 3.5], [0.5, 3.5], [0.5, 0.5]]]},
    }]}


@pytest.mark.parametrize("bad", [
    "/etc/passwd",
    "/etc/hostname",
    "/vsimem/escape.tif",
    "/vsicurl/https://example.test/a.tif",
    "https://example.test/a.tif",
])
def test_validate_raster_input_path_rejects_outside_and_virtual(bad):
    with pytest.raises(ValueError):
        validate_raster_input_path(bad)


def test_validate_raster_input_path_rejects_traversal(tmp_path):
    data_root = os.path.realpath(settings.DATA_DIR)
    escape = os.path.join(data_root, "..", "..", "etc", "passwd")
    with pytest.raises(ValueError, match="非法"):
        validate_raster_input_path(escape)


def test_validate_raster_input_path_rejects_symlink_escape(tmp_path):
    link = tmp_path / "link.tif"
    os.symlink("/etc/hostname", link)
    with pytest.raises(ValueError):
        validate_raster_input_path(str(link))


def test_validate_raster_input_path_accepts_data_dir(data_raster):
    assert validate_raster_input_path(data_raster) == os.path.realpath(data_raster)


def test_zonal_statistics_rejects_outside_raster():
    from app.lib.geo_analysis.raster_ops import zonal_statistics

    with pytest.raises(ValueError, match="非法"):
        zonal_statistics(_square_fc(), "/etc/hostname")


def test_zonal_statistics_accepts_data_dir_raster(data_raster):
    from app.lib.geo_analysis.raster_ops import zonal_statistics

    rows = zonal_statistics(_square_fc(), data_raster)
    assert rows and rows[0]["mean"] > 0


def test_raster_math_entrypoints_reject_outside_raster():
    from app.lib.geo_analysis.raster_math import (
        raster_calculator,
        reclassify,
        resample_raster,
    )

    with pytest.raises(ValueError, match="非法"):
        reclassify("/etc/hostname", [{"min": 0, "max": 1, "value": 1}])
    with pytest.raises(ValueError, match="非法"):
        raster_calculator("/etc/hostname", expression="A * 2")
    with pytest.raises(ValueError, match="非法"):
        resample_raster("/etc/hostname", 1.0)


def test_raster_calculator_rejects_outside_second_raster(data_raster):
    from app.lib.geo_analysis.raster_math import raster_calculator

    with pytest.raises(ValueError, match="非法"):
        raster_calculator(data_raster, "/etc/hostname", expression="A + B")


def test_detect_raster_change_rejects_outside_raster(data_raster):
    from app.lib.geo_analysis.raster_change import detect_raster_change

    with pytest.raises(ValueError, match="非法"):
        detect_raster_change("/etc/hostname", data_raster)
    with pytest.raises(ValueError, match="非法"):
        detect_raster_change(data_raster, data_raster, out_path="/etc/evil.tif")


def test_mosaic_entrypoints_reject_outside_raster(data_raster, tmp_path):
    from app.lib.geo_analysis.raster_mosaic import (
        crop_window,
        mosaic_tiles,
        raster_header,
    )

    window = {"col_off": 0, "row_off": 0, "width": 2, "height": 2}
    with pytest.raises(ValueError, match="非法"):
        raster_header("/etc/hostname")
    with pytest.raises(ValueError, match="非法"):
        crop_window("/etc/hostname", window, str(tmp_path / "o.tif"))
    with pytest.raises(ValueError, match="非法"):
        crop_window(data_raster, window, "/etc/evil.tif")
    with pytest.raises(ValueError, match="非法"):
        mosaic_tiles(
            [{"path": "/etc/hostname", "core_window": window}],
            out_path=str(tmp_path / "m.tif"), width=2, height=2,
            crs="EPSG:4326", transform=None,
        )
