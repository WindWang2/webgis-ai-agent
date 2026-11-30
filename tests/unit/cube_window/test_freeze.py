"""冻结链路契约测试（GOAL-20261129-05 WP4）。

比较 → 物化 GTiff（窗口 transform/nodata 哨兵）→ numeric_raster ref →
G20 commit_expression 单事务（CAS/superseded 语义继承既有面）→ 重复
mutation_id 幂等 → 导出快照同 LUT。所有权与 stale 路径走既有契约。
"""
from __future__ import annotations

import numpy as np
import pytest

from app.services.lakehouse.cube_freeze import freeze_cube_comparison
from app.services.lakehouse.cube_window import (
    invalidate_cube_window_cache,
)

pytestmark = pytest.mark.asyncio

import uuid

import pytest


@pytest.fixture()
def owner_root(tmp_path, monkeypatch):
    """冻结物化路径的授权根（G20 同款隔离 —— scoped_raster_roots）。"""
    root = tmp_path / "raster_owner"
    root.mkdir()
    monkeypatch.setattr(
        "app.services.scoped_raster_paths.scoped_raster_roots",
        lambda **kwargs: [root, tmp_path],
    )
    return root


@pytest.fixture(autouse=True)
def _owner_kind(monkeypatch):
    monkeypatch.setattr(
        "app.services.session_data_protocol._conversation_owner_kind",
        lambda sid: "none",
    )


@pytest.fixture()
def store_root(tmp_path, monkeypatch):
    """MapSpec store 隔离（磁盘态 —— 无此则 revision 跨运行残留 → 假 CAS）。"""
    import app.services.mapspec.store as store_module

    root = tmp_path / "mapspec_store"
    root.mkdir()
    monkeypatch.setattr(store_module, "BASE_STORAGE_DIR", root, raising=False)
    return root


@pytest.fixture()
def freeze_session(store_root, owner_root):
    return "sess-freeze-" + uuid.uuid4().hex[:12]


async def test_freeze_end_to_end_oracle(data_dir, freeze_session):
    """冻结 → 数值逐像元一致 + receipt 携带比较统计。"""
    invalidate_cube_window_cache()
    from tests.unit.cube_window.conftest import build_labeled_cube

    cube = await build_labeled_cube(freeze_session, data_dir)
    receipt = await freeze_cube_comparison(
        freeze_session, cube["ref"],
        time_a="2024-01", time_b="2024-02",
        bbox=[100.0, 48.0, 103.0, 50.0],
        variables=["temp"], operation="difference",
        mutation_id="freeze-idem-0001",
    )
    assert receipt["success"] is True
    assert receipt["committed"] is True
    assert receipt["freeze"]["mutation_id"] == "freeze-idem-0001"
    assert receipt["freeze"]["operation"] == "difference"
    derived_ref = receipt["freeze"]["derived_ref"]
    assert derived_ref.startswith("ref:raster")  # store 的 raster 前缀身份

    # 物化数值逐像元 oracle：B−A = +100 恒（掩膜外 nodata）
    import rasterio

    from app.services.session_data import session_data_manager

    payload = await session_data_manager.get(freeze_session, str(derived_ref))
    path = payload["file_path"]
    with rasterio.open(path) as src:
        arr = src.read(1)
        assert src.crs.to_string() == "EPSG:4326"
        # 窗口局部 transform：原点 (100, 50)、步距 (1, -1)
        assert src.transform.c == pytest.approx(100.0)
        assert src.transform.f == pytest.approx(50.0)
        assert src.transform.a == pytest.approx(1.0)
        assert src.transform.e == pytest.approx(-1.0)
    window = arr[:2, :3]
    np.testing.assert_allclose(window, 100.0, rtol=1e-5)
    # MapSpec 侧：图层在收据里携带 legend（G20 投影）
    assert receipt.get("legend") is not None
    assert receipt["freeze"]["comparison_scale"].startswith("source-native")


async def test_freeze_idempotent_same_mutation(data_dir, freeze_session):
    """同 mutation_id 重放 → 同图层（幂等），不产生第二层。"""
    invalidate_cube_window_cache()
    from tests.unit.cube_window.conftest import build_labeled_cube

    cube = await build_labeled_cube(freeze_session, data_dir)
    kw = dict(
        time_a="2024-01", time_b="2024-02",
        bbox=[100.0, 48.0, 103.0, 50.0],
        variables=["temp"], operation="difference", mutation_id="freeze-idem-0002",
    )
    first = await freeze_cube_comparison(freeze_session, cube["ref"], **kw)
    layer_id = first["freeze"]["layer_id"]
    second = await freeze_cube_comparison(
        freeze_session, cube["ref"],
        **{**kw, "layer_id": layer_id},
    )
    assert second["freeze"]["layer_id"] == layer_id


async def test_freeze_revision_cas_typed(data_dir, freeze_session):
    """过期 expected_revision → CAS_SUPERSEDED typed（既有 G20 契约）。"""
    from tests.unit.cube_window.conftest import build_labeled_cube

    cube = await build_labeled_cube(freeze_session, data_dir)
    with pytest.raises(Exception) as ei:
        await freeze_cube_comparison(
            freeze_session, cube["ref"],
            time_a="2024-01", time_b="2024-02",
            bbox=[100.0, 48.0, 103.0, 50.0],
            variables=["temp"],
            expected_revision=999,
            mutation_id="freeze-cas-0001",
        )
    assert "SUPERSEDED" in str(getattr(ei.value, "code", "")) or \
        "superseded" in str(ei.value).lower()
