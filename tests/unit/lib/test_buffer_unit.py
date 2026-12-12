"""Issue #693 item 3: buffer unit whitelist (m/km), illegal values fail explicitly."""

import pytest
from app.lib.geo_processor.geometry import buffer_smart


def _pt():
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [116.39, 39.9]}, "properties": {}}
    ]}


def test_buffer_unit_km_ok():
    res = buffer_smart(_pt(), distance=1, unit="km")
    assert res.success


def test_buffer_unit_m_ok():
    res = buffer_smart(_pt(), distance=100, unit="m")
    assert res.success


def test_buffer_unit_invalid_fails():
    # 2026-12-12 随动：c087f94c0 把 unit 词表扩为 (m|km|ft|ft_us)（ft=国际
    # 英尺 0.3048 / ft_us=US survey foot 1200/3937，见 Z_UNIT_VOCABULARY
    # 同一词汇纪律）—— 原断言钉的是 ft 非法旧词表；真非法单位照旧拒绝。
    res = buffer_smart(_pt(), distance=100, unit="furlong")
    assert not res.success
    assert "Unsupported" in res.summary or "unit" in res.summary.lower()
    # ft/ft_us 合法且成功（词表演进的正面契约）
    for u in ("ft", "ft_us"):
        assert buffer_smart(_pt(), distance=100, unit=u).success


def test_buffer_schema_rejects_invalid_unit():
    from app.tools.spatial import BufferAnalysisArgs
    import pydantic
    with pytest.raises(pydantic.ValidationError):
        BufferAnalysisArgs(geojson={}, distance=100, unit="furlong")
    # allowed values pass（词表演进：ft / ft_us 已入 pattern ^(m|km|ft|ft_us)$）
    BufferAnalysisArgs(geojson={}, distance=100, unit="km")
    BufferAnalysisArgs(geojson={}, distance=100, unit="m")
    BufferAnalysisArgs(geojson={}, distance=100, unit="ft")
    BufferAnalysisArgs(geojson={}, distance=100, unit="ft_us")


@pytest.mark.parametrize("chinese", ["gcj02", "bd09"])
def test_buffer_smart_accepts_explicit_chinese_source_crs(chinese):
    """Regression: source_crs="gcj02"/"bd09" was used as the to_crs target on
    the way back, which pyproj cannot parse -> CRSError and no buffer."""
    res = buffer_smart(_pt(), distance=100, unit="m", source_crs=chinese)
    assert res.success, res.summary
    assert res.data and res.data.get("features")
