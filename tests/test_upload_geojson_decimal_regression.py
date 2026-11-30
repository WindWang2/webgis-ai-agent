"""GOAL-20261130-03 共享修复回归：上传 GeoJSON 流式解析不得产生 Decimal。

基线 bug（pristine 316d8d159 即在）：ijson 3.x（yajl2_c 后端）默认把浮点解析为
decimal.Decimal；`_load_geojson_features` 的产物进入 ingest lane → session
store 后 JSON 序列化直接失败（STORE_FAILED: Object of type Decimal is not
JSON serializable）—— 任何含浮点坐标的真实 GeoJSON 上传 + register_ref 全部
踩中（真实 GeoJSON 必有浮点坐标）。
"""
from decimal import Decimal
from pathlib import Path

FC = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"name": "a", "score": 0.1, "count": 3},
            "geometry": {"type": "Point", "coordinates": [104.06, 30.66]},
        },
        {
            "type": "Feature",
            "properties": {"name": "b", "score": 12.5},
            "geometry": {"type": "Point", "coordinates": [104.5, 30.6]},
        },
    ],
}


def _write_fc(tmp_path: Path) -> Path:
    import json

    p = tmp_path / "fc.geojson"
    p.write_text(json.dumps(FC), encoding="utf-8")
    return p


def test_load_geojson_features_has_no_decimals(tmp_path: Path) -> None:
    from app.api.routes.upload import _load_geojson_features

    feats = _load_geojson_features(_write_fc(tmp_path))
    assert len(feats) == 2
    coords = feats[0]["geometry"]["coordinates"]
    assert not isinstance(coords[0], Decimal)
    assert isinstance(coords[0], float)
    assert not isinstance(feats[0]["properties"]["score"], Decimal)
    assert isinstance(feats[0]["properties"]["count"], int)
    assert not isinstance(feats[1]["properties"]["score"], Decimal)
    assert isinstance(feats[1]["properties"]["score"], float)


def test_ingest_pipeline_store_succeeds_with_float_coords() -> None:
    """端到端（内存 store）：float 坐标的 FC 经管线入库产出 ref（基线即 STORE_FAILED）。"""
    import asyncio
    import json

    from app.services.data_ingest.pipeline import get_ingest_pipeline

    fc = json.loads(json.dumps(FC))  # 标准语义浮点

    async def run():
        return await get_ingest_pipeline().ingest(
            "aw-fix-session-01", fc, name="fc.geojson", crs="EPSG:4326"
        )

    result = asyncio.run(run())
    assert not result.error_code, f"ingest failed: {result.error}"
    assert result.ref_id, "expected a session ref"


def test_ingest_rejects_nonfinite_property_numbers() -> None:
    """R1-B P2-2：超大指数（1e400 → Decimal → inf）必须在上传期 typed 拒绝，
    绝不入库（放行会以 Infinity 字面量毒化 features 读路径）。"""
    import asyncio
    import json

    from app.services.data_ingest.pipeline import get_ingest_pipeline

    fc = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"score": 1e400},
                "geometry": {"type": "Point", "coordinates": [104.06, 30.66]},
            }
        ],
    }

    async def run():
        return await get_ingest_pipeline().ingest(
            "aw-fix-session-02", fc, name="inf.geojson", crs="EPSG:4326"
        )

    result = asyncio.run(run())
    assert result.error_code, "non-finite property values must be rejected at upload"
    assert result.ref_id is None or result.ref_id == "", "no ref may be minted"
