"""cube 活窗口 Pi 工具面契约测试（GOAL-20261129-05 WP5）。

注册/命名/schema 预算/bounded 纪律（数值网格绝不入上下文）+ typed
拒绝路径与 UI/HTTP 同构（同服务层）。
"""
from __future__ import annotations

import json

import pytest

from app.tools.cube_window_tools import register_cube_window_tools
from app.services.lakehouse.cube_window import invalidate_cube_window_cache

pytest.importorskip("zarr")


@pytest.fixture()
def registry():
    from app.tools.registry import ToolRegistry

    reg = ToolRegistry()
    register_cube_window_tools(reg)
    return reg


_NAMES = (
    "webgis_cube_window_describe",
    "webgis_cube_window_open",
    "webgis_cube_window_series",
    "webgis_cube_window_compare",
    "webgis_cube_window_freeze",
)


def test_five_tools_registered(registry):
    listed = set(registry.list_tools())
    for name in _NAMES:
        assert name in listed, name


@pytest.mark.asyncio
async def test_describe_tool_bounded_summary(data_dir, cube_v6, registry):
    invalidate_cube_window_cache()
    out = await registry.dispatch(
        "webgis_cube_window_describe", {"ref": cube_v6["ref"]}, session_id="sess-win",
    )
    assert out["success"] is True
    assert out["crs"] == "EPSG:4326"
    assert out["variables"]["b1"]["units_declared"] is False
    assert out["time_labels"] == ["2024-01", "2024-02", "2024-03"]
    # 有界摘要：绝不含数值网格（数据网格的键不存在）
    assert not any(k in out for k in ("data", "grid_values", "bands"))


@pytest.mark.asyncio
async def test_open_tool_bounded_no_grid(data_dir, cube_v6, registry):
    invalidate_cube_window_cache()
    out = await registry.dispatch(
        "webgis_cube_window_open",
        {"ref": cube_v6["ref"], "bbox": [100.0, 48.0, 103.0, 50.0],
         "time_labels": ["2024-02"]},
        session_id="sess-win",
    )
    assert out["success"] is True
    assert out["selection"]["touched_chunks"] >= 1
    assert out["grid"]["source_shape"] == [2, 3]
    assert out["grid"]["times"] == ["2024-02"]
    payload = json.dumps(out)
    # 数值网格绝不进 LLM 上下文：不允许嵌套数组形态的数据键
    assert '"data"' not in payload
    assert '"values"' not in payload


@pytest.mark.asyncio
async def test_open_tool_typed_rejects_antimeridian(cube_v6, registry):
    out = await registry.dispatch(
        "webgis_cube_window_open",
        {"ref": cube_v6["ref"], "bbox": [103.0, 48.0, 100.0, 50.0]},
        session_id="sess-win",
    )
    assert out["success"] is False
    assert out["code"] == "CUBE_WINDOW_ANTIMERIDIAN_UNSUPPORTED"


@pytest.mark.asyncio
async def test_compare_tool_stats_only(cube_labeled, registry):
    invalidate_cube_window_cache()
    out = await registry.dispatch(
        "webgis_cube_window_compare",
        {"ref": cube_labeled["ref"], "time_a": "2024-01", "time_b": "2024-02",
         "bbox": [100.0, 48.0, 103.0, 50.0], "variables": ["temp"],
         "operation": "difference"},
        session_id="sess-win",
    )
    assert out["success"] is True
    assert out["variables"]["temp"]["valid_pixels"] == 6
    assert out["grid"]["comparison_scale"].startswith("source-native")
    payload = json.dumps(out)
    assert '"data"' not in payload  # 差值网格不入上下文


@pytest.mark.asyncio
async def test_series_tool_values_bounded(cube_v6, registry):
    invalidate_cube_window_cache()
    out = await registry.dispatch(
        "webgis_cube_window_series",
        {"ref": cube_v6["ref"], "lon": 101.5, "lat": 48.5},
        session_id="sess-win",
    )
    assert out["success"] is True
    assert out["variables"]["b1"]["values"] == pytest.approx([11.0, 111.0, 211.0])
    assert out["cell"]["row"] == 1 and out["cell"]["col"] == 1


@pytest.mark.asyncio
async def test_freeze_tool_commits_layer(data_dir, store_root, owner_root, registry):
    import uuid

    from tests.unit.cube_window.conftest import build_labeled_cube

    sess = "sess-tool-" + uuid.uuid4().hex[:10]
    cube = await build_labeled_cube(sess, data_dir)
    invalidate_cube_window_cache()
    out = await registry.dispatch(
        "webgis_cube_window_freeze",
        {"ref": cube["ref"], "time_a": "2024-01", "time_b": "2024-02",
         "bbox": [100.0, 48.0, 103.0, 50.0], "variables": ["temp"],
         "operation": "difference", "mutation_id": "tool-freeze-0001"},
        session_id=sess,
    )
    assert out["success"] is True
    assert out["committed"] is True
    assert out["layer_id"].startswith("cube-freeze-")
    assert out["comparison_scale"].startswith("source-native")


@pytest.mark.asyncio
async def test_freeze_tool_cas_typed(data_dir, store_root, owner_root, registry):
    import uuid

    from tests.unit.cube_window.conftest import build_labeled_cube

    sess = "sess-tool-cas-" + uuid.uuid4().hex[:10]
    cube = await build_labeled_cube(sess, data_dir)
    out = await registry.dispatch(
        "webgis_cube_window_freeze",
        {"ref": cube["ref"], "time_a": "2024-01", "time_b": "2024-02",
         "bbox": [100.0, 48.0, 103.0, 50.0], "variables": ["temp"],
         "expected_revision": 999},
        session_id=sess,
    )
    assert out["success"] is False
    assert "SUPERSEDED" in str(out.get("code", "")).upper()


@pytest.fixture()
def store_root(tmp_path, monkeypatch):
    import app.services.mapspec.store as store_module

    root = tmp_path / "mapspec_store"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(store_module, "BASE_STORAGE_DIR", root, raising=False)
    return root


@pytest.fixture()
def owner_root(tmp_path, monkeypatch):
    root = tmp_path / "raster_owner"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "app.services.scoped_raster_paths.scoped_raster_roots",
        lambda **kwargs: [root, tmp_path],
    )
    monkeypatch.setattr(
        "app.services.session_data_protocol._conversation_owner_kind",
        lambda sid: "none",
    )
    return root
