"""Cube live-window 测试 fixtures（GOAL-20261129-05）。

合成数据纪律（J1 oracle 前半）：已知值 GTiff（cell = 行×10+列 + 步进 k）
经**真实生产路径** build_session_cube 入 cube；labeled cube 走
write_labeled_cube 唯一写入器，store 落 artifact registry 派生路径
（DATA_DIR/<session>/lakehouse-cubes/<id> —— 与真实发布同构）。
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

try:  # 可选依赖：zarr 不在 requirements.lock —— 缺席时整目录跳过。
    import zarr  # noqa: F401
    _ZARR_AVAILABLE = True
except ImportError:  # pragma: no cover - 取决于安装面
    # conftest 顶层 importorskip 会让 pytest 把 Skipped 当致命导入失败
    # （每个 shard 都 exit 1）。目录级忽略 + 显式文件参数下的标记跳过。
    _ZARR_AVAILABLE = False
    collect_ignore_glob = ["test_*.py"]


def pytest_collection_modifyitems(config, items):
    """--argfile 显式列出测试文件时 collect_ignore_glob 不生效，补 skip 标记。"""
    if _ZARR_AVAILABLE:
        return
    here = Path(__file__).resolve().parent
    skip = pytest.mark.skip(reason="zarr is not installed in this environment")
    for item in items:
        if getattr(item, "path", None) is not None and item.path.resolve().parent == here:
            item.add_marker(skip)

X_ORIGIN = 100.0
Y_ORIGIN = 50.0
PX = 1.0  # 4326 度（正 x 步进 / 负 y 步进，北-up）

V6_TIMESTEPS = ("2024-01", "2024-02", "2024-03")


def write_gradient_slice(path, *, step: float = 0.0, h: int = 8, w: int = 8,
                         dtype: str = "float32", nodata: float = -9999.0):
    """已知值栅格：cell(r,c) = step + r*10 + c（行×10+列 —— 双向可分辨）。"""
    arr = (np.add.outer(np.arange(h) * 10.0, np.arange(w))
           + step).astype(dtype)
    with rasterio.open(
        path, "w", driver="GTiff", width=w, height=h, count=1, dtype=dtype,
        crs="EPSG:4326", transform=from_origin(X_ORIGIN, Y_ORIGIN, PX, PX),
        nodata=nodata,
    ) as dst:
        dst.write(arr, 1)
    return str(path)


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "DATA_DIR", str(tmp_path / "data"))
    return tmp_path / "data"


async def build_v6_cube(session_id: str, data_dir):
    """3 步 V6 cube（梯度步进 0/100/200；同网格 8×8 @ [100,42,108,50]）。"""
    from app.services.lakehouse.cube_service import build_session_cube

    src = data_dir / "src"
    src.mkdir(parents=True, exist_ok=True)
    time_sources = [
        {"time": label,
         "source": write_gradient_slice(src / f"t{i}.tif", step=100.0 * i)}
        for i, label in enumerate(V6_TIMESTEPS)
    ]
    return await build_session_cube(
        session_id, time_sources=time_sources, title="gradient-cube",
    )


@pytest.fixture()
def cube_v6(data_dir):
    return asyncio.run(build_v6_cube("sess-win", data_dir))


async def build_labeled_cube(session_id: str, data_dir, *, cube_id: str = "labeled01"):
    """labeled cube（2 时相 × 2 变量；units 声明走 additivity 通道）。

    temp[t] = 100*t + r*10 + c；quality_mask = 1（uint8，nodata 255）。
    """
    from app.services.artifact_registry import (
        cube_store_path,
        register_artifact,
    )
    from app.services.lakehouse.cube_store import write_labeled_cube

    h, w, t = 8, 8, 2
    ref = f"ref:cube/{cube_id}"
    store = cube_store_path(session_id, ref)
    store.parent.mkdir(parents=True, exist_ok=True)
    ys = [Y_ORIGIN - (i + 0.5) * PX for i in range(h)]
    xs = [X_ORIGIN + (j + 0.5) * PX for j in range(w)]
    times = ["2024-01", "2024-02"]
    temp = np.stack([
        (np.add.outer(np.arange(h) * 10.0, np.arange(w)) + 100.0 * i)
        .astype("float32")
        for i in range(t)
    ])
    qmask = np.full((t, h, w), 1, dtype="uint8")
    write_labeled_cube(
        {"temp": (["time", "y", "x"], temp),
         "quality_mask": (["time", "y", "x"], qmask)},
        {"time": times, "y": ys, "x": xs},
        str(store),
        crs="EPSG:4326",
        transform=[PX, 0.0, X_ORIGIN, 0.0, -PX, Y_ORIGIN],
        nodata=-9999.0,
        chunks={"time": 1, "y": 4, "x": 4},
        nodata_per_variable={"temp": -9999.0, "quality_mask": 255.0},
        extra_attrs={"units_per_variable": {"temp": "K"}},
    )
    await register_artifact(
        session_id, artifact_id=ref, artifact_type="lakehouse_cube",
        producer_capability="lakehouse.cube_build",
        producer_tool="write_labeled_cube",
        descriptor={"feature_count": t},
        metadata={"title": "labeled-cube", "times": times,
                  "cube_id": cube_id},
        )
    return {"ref": ref, "path": str(store), "times": times, "shape": (t, h, w)}


@pytest.fixture()
def cube_labeled(data_dir):
    return asyncio.run(build_labeled_cube("sess-win", data_dir))
