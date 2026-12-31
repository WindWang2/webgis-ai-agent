"""#2570 user-wins：聚类专题在案时产品通道禁止 heatmap 主表达（A2/A4a）。

QA-25 case12 五轮熔断实证：agent 经 spatial_cluster 产出簇分色专题后，
产品通道仍自主补发 product-*-heatmap 主表达，热斑淹没簇分色。修复面：
1. ``_has_cluster_semantics`` 语义探测（style.cluster / paint.cluster /
   metadata.cluster / producer_tool=spatial_cluster，不只是 representation
   窗口）；
2. 未绑定但**同数据**的可见聚类层同样压制 heatmap；
3. 密度语义（query 显式点名密度/热力）不受压制——正例锚点。
"""
import uuid

import pytest

from app.services.gis_harness.tools import register_gis_harness_tools
from app.services.session_data import session_data_manager
from app.tools.registry import ToolRegistry

pytestmark = pytest.mark.cartography


def _point_fc(n: int):
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [104.06 + i * 0.008, 30.66 + i * 0.004]},
                "properties": {"name": f"模拟点-{i}", "cluster_id": i % 3},
            }
            for i in range(n)
        ],
    }


@pytest.fixture
def registry():
    reg = ToolRegistry()
    register_gis_harness_tools(reg)
    return reg


@pytest.fixture
async def sid():
    session_id = f"sess-cluster-user-wins-{uuid.uuid4().hex[:8]}"
    await session_data_manager.clear_session(session_id)
    yield session_id
    await session_data_manager.clear_session(session_id)


async def _seed_cluster_layer(sid: str, ref: str, layer_id: str) -> None:
    """预置一个带 V4 聚类语义块的用户专题层（同 primary_ref 数据）。"""
    from app.services.mapspec_store import mapspec_store

    await mapspec_store.layer_upsert(sid, {
        "id": layer_id,
        "type": "circle",
        "source": f"src-{layer_id}",
        "style": {"cluster": {"radius": 60}},
        "paint": {"cluster": {"radius": 60}},
        "layout": {"visibility": "visible"},
        "metadata": {"algorithm": "spatial_cluster"},
    }, {"type": "geojson", "ref_id": ref})


async def _final_layers(sid: str) -> list[dict]:
    from app.services.mapspec_store import mapspec_store

    spec = await mapspec_store.get_mapspec(sid) or {}
    return [ly for ly in spec.get("layers", []) if isinstance(ly, dict)]


@pytest.mark.asyncio
async def test_cluster_semantics_layer_suppresses_product_heatmap(
    registry, sid,
):
    """spec 内同数据聚类专题层（style.cluster 块）→ 产品不补 heatmap。"""
    fc = _point_fc(600)
    ref = await session_data_manager.store(sid, fc, prefix="geojson")
    await _seed_cluster_layer(sid, ref, "user-cluster-layer")

    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都市设施 DBSCAN 聚类分布", "session_id": sid,
         "primary_ref": ref, "title": "聚类分布（模拟）"},
        session_id=sid,
    )
    assert res.get("success") is True, res
    layers = await _final_layers(sid)
    heatmap_ids = [ly.get("id") for ly in layers if "-heatmap" in str(ly.get("id"))]
    assert heatmap_ids == [], (
        f"聚类专题在案时产品通道不得补发 heatmap 层：{heatmap_ids}")
    # 用户聚类层仍在案且未被降级
    assert any(ly.get("id") == "user-cluster-layer" for ly in layers)


@pytest.mark.asyncio
async def test_cluster_metadata_provenance_suppresses_heatmap(registry, sid):
    """producer_tool=spatial_cluster 溯源信号同样触发压制（无 style 块）。"""
    from app.services.mapspec_store import mapspec_store

    fc = _point_fc(600)
    ref = await session_data_manager.store(sid, fc, prefix="geojson")
    await mapspec_store.layer_upsert(sid, {
        "id": "user-cluster-prov",
        "type": "circle",
        "source": "src-user-cluster-prov",
        "paint": {"color": {"method": "identity", "field": "cluster_id"}},
        "layout": {"visibility": "visible"},
        "provenance": {"producer_tool": "spatial_cluster"},
    }, {"type": "geojson", "ref_id": ref})

    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都市设施分布", "session_id": sid,
         "primary_ref": ref, "title": "分布（模拟）"},
        session_id=sid,
    )
    assert res.get("success") is True
    layers = await _final_layers(sid)
    assert not [ly for ly in layers if "-heatmap" in str(ly.get("id"))]


@pytest.mark.asyncio
async def test_explicit_density_query_still_authors_heatmap(registry, sid):
    """正例：密度语义（query 显式点名）+ 无聚类层 → heatmap 主表达不回归。"""
    fc = _point_fc(600)
    ref = await session_data_manager.store(sid, fc, prefix="geojson")

    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都市设施密度热力分析", "session_id": sid,
         "primary_ref": ref, "title": "密度热力（模拟）"},
        session_id=sid,
    )
    assert res.get("success") is True, res
    layers = await _final_layers(sid)
    assert [ly for ly in layers if "-heatmap" in str(ly.get("id"))], (
        "密度语义产品必须保留 heatmap 主表达（case10 不回归）")


@pytest.mark.asyncio
async def test_cluster_semantics_helper_surface(registry, sid):
    """_has_cluster_semantics 四类信号逐一覆盖（单元面）。"""
    from app.services.gis_harness.tool_map_product import (
        _has_cluster_semantics,
    )
    base: dict = {"id": "ly", "type": "circle"}
    assert _has_cluster_semantics(base) is False
    # representation 窗口（既有判据）
    assert _has_cluster_semantics({
        **base,
        "representation": {"windows": [{"mode": "point_cluster"}]},
    }) is True
    # style / paint 块
    assert _has_cluster_semantics({**base, "style": {"cluster": {}}}) is True
    assert _has_cluster_semantics({**base, "paint": {"cluster": {}}}) is True
    # metadata 族
    assert _has_cluster_semantics({**base, "metadata": {"cluster": {}}}) is True
    assert _has_cluster_semantics(
        {**base, "metadata": {"algorithm": "spatial_cluster"}}) is True
    # 溯源族
    assert _has_cluster_semantics(
        {**base, "provenance": {"producer_tool": "spatial_cluster"}}) is True
    # 非聚类噪声不误报
    assert _has_cluster_semantics(
        {**base, "metadata": {"algorithm": "kde_density"}}) is False
    assert _has_cluster_semantics(
        {**base, "provenance": {"producer_tool": "concave_hull"}}) is False


@pytest.mark.asyncio
async def test_param_slider_component_survives_product_dispatch(registry, sid):
    """#2570 组件存活不变式（A5）：预置的 param_slider 组件在产品重组后
    仍在 layout.components 中，且产品终局 components 非空。

    QA-25 case12 终局 components=0（eps/min_pts 滑块全缺）——本测试锁定
    「生成前后组件集合差异 ≥ 0」不变式：产品通道不得吞既有交互组件。
    """
    from app.services.gis_harness.components import param_slider_component
    from app.services.mapspec_store import mapspec_store

    fc = _point_fc(600)
    ref = await session_data_manager.store(sid, fc, prefix="geojson")

    # 生成前后组件集合差异测试的「前」：预置聚类重算滑块（真实契约参数名）
    slider = param_slider_component(
        component_id="slider-cluster-eps",
        param_key="eps",
        tool="spatial_cluster",
        target_layer_id="user-cluster-layer",
        min_value=100.0, max_value=5000.0, step=100.0, value=1000.0,
        base_args={"method": "dbscan", "min_samples": 5},
    )
    up = await mapspec_store.patch_component(
        sid, component_id=slider.id, component_type=slider.type,
        position=slider.position, options=slider.options, upsert=True,
        origin="agent", actor="test",
    )
    assert up.get("success") is True, up

    res = await registry.dispatch(
        "webgis_map_product",
        {"query": "成都市设施密度热力分析", "session_id": sid,
         "primary_ref": ref, "title": "密度热力（组件存活对照）"},
        session_id=sid,
    )
    assert res.get("success") is True, res

    spec = await mapspec_store.get_mapspec(sid) or {}
    comp_types = [c.get("type") for c in
                  (spec.get("layout") or {}).get("components") or []]
    assert comp_types, "产品终局 components 不得为空（case12 components=0 禁令）"
    assert "param_slider" in comp_types, (
        f"param_slider 组件被产品重组吞掉：types={comp_types}")


class TestExpressionAuditWriter:
    """#qa25（迁移 0133）：表达治理事件 append-only 审计 writer。

    best-effort 语义：空事件零写入；正常事件落行（density_opt_in_skipped /
    cluster_semantics_heatmap_suppressed）。"""

    async def test_writer_records_events_and_skips_empty(self, monkeypatch, tmp_path):
        from sqlalchemy import create_engine, select
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from app.models.db_model import Base, Conversation, ProductExpressionAudit
        from app.services.gis_harness.tool_map_product import (
            _record_expression_audit,
        )

        db_file = tmp_path / "audit.db"
        sync_engine = create_engine(f"sqlite:///{db_file.as_posix()}")
        Base.metadata.create_all(sync_engine, tables=[
            Conversation.__table__, ProductExpressionAudit.__table__])
        async_engine = create_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
        factory = async_sessionmaker(bind=async_engine, expire_on_commit=False)

        captured = {"engine": async_engine}

        def _fake_thread_engine():
            return captured["engine"]

        # writer 内 lazy import（调用点解析）—— patch 源模块属性。
        import app.core.async_runner as _runner_mod

        monkeypatch.setattr(_runner_mod, "get_thread_async_engine",
                            _fake_thread_engine)

        # 空事件 → 零写入
        await _record_expression_audit("sess-audit", skipped=[],
                                       heatmap_suppressed=False)
        async with factory() as db:
            rows = (await db.execute(
                select(ProductExpressionAudit.event_type))).scalars().all()
        assert rows == []

        # 正常事件 → 落行
        await _record_expression_audit(
            "sess-audit",
            skipped=[{"capability": "kde_density",
                      "reason": "density_analysis_opt_in_not_requested"}],
            heatmap_suppressed=True)
        async with factory() as db:
            types = sorted((await db.execute(
                select(ProductExpressionAudit.event_type))).scalars().all())
        assert types == ["cluster_semantics_heatmap_suppressed",
                         "density_opt_in_skipped"]
        await async_engine.dispose()
        sync_engine.dispose()
