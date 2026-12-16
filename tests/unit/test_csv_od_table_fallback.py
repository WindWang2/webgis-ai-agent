"""CSV 上传：起 / 终点各带经纬度的 OD 表不再被「无法自动检测经纬度列」拒收。

视觉闭环 QA Case 9：上传一份 OD 通勤表（origin_lng/origin_lat/
destination_lng/destination_lat/weight）得到 400。通用修复 —— 没有单一经纬度
列对时按「角色前缀 + 经纬度词」识别 OD 成对坐标列，行几何取起点，另一端
留作属性，meta 披露 ``od_table``；纯表格（无任何坐标）仍然诚实拒收。
"""
import json

import pandas as pd
import pytest

from app.services.data_parser import (
    ParseError,
    _column_tokens,
    _detect_csv_columns,
    _detect_od_columns,
    parse_vector,
)


def _write_csv(tmp_path, header: str, rows) -> "object":
    path = tmp_path / "table.csv"
    lines = [header] + [",".join(str(v) for v in r) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _parse(tmp_path, header, rows, **kw):
    path = _write_csv(tmp_path, header, rows)
    out = tmp_path / "out"
    out.mkdir()
    return parse_vector(path, out, "od-upload", **kw)


# ———————————————————————— 列名识别 ————————————————————————

@pytest.mark.parametrize(
    "column, tokens",
    [
        ("origin_lng", ["origin", "lng"]),
        ("start_lat", ["start", "lat"]),
        ("fromLongitude", ["from", "longitude"]),
        ("O-Lon", ["o", "lon"]),
        ("dest.latitude", ["dest", "latitude"]),
        ("起点经度", ["起点", "经度"]),
        ("终点 纬度", ["终点", "纬度"]),
        ("出发点_lng", ["出发点", "lng"]),
    ],
)
def test_column_tokens_split_roles_and_coordinates(column, tokens):
    assert _column_tokens(column) == tokens


def test_detect_od_columns_prefers_canonical_origin_destination_pair():
    df = pd.DataFrame(
        columns=[
            "origin_id", "origin_name", "origin_lng", "origin_lat",
            "destination_id", "destination_lng", "destination_lat", "weight",
        ]
    )
    assert _detect_od_columns(df) == {
        "origin": ("origin_lng", "origin_lat"),
        "destination": ("destination_lng", "destination_lat"),
    }


def test_detect_od_columns_accepts_naming_variants():
    df = pd.DataFrame(columns=["fromLongitude", "start_lat", "to_lon", "end_y", "weight"])
    assert _detect_od_columns(df) == {
        "origin": ("fromLongitude", "start_lat"),
        "destination": ("to_lon", "end_y"),
    }
    cn = pd.DataFrame(columns=["起点经度", "起点纬度", "终点经度", "终点纬度"])
    assert _detect_od_columns(cn) == {
        "origin": ("起点经度", "起点纬度"),
        "destination": ("终点经度", "终点纬度"),
    }


def test_detect_od_columns_ignores_half_pairs_and_plain_tables():
    # 只有起点经度、没有起点纬度 → 不算一对；纯表格 / 普通点表 → 空
    half = pd.DataFrame(columns=["o_lng", "dest_lng", "dest_lat"])
    assert _detect_od_columns(half) == {"destination": ("dest_lng", "dest_lat")}
    plain = pd.DataFrame(columns=["区县", "人口", "weight"])
    assert _detect_od_columns(plain) == {}
    assert _detect_csv_columns(plain) == (None, None)


def test_detect_od_columns_refuses_ambiguous_roles():
    df = pd.DataFrame(columns=["origin_lng", "origin_lat", "start_lng", "start_lat"])
    with pytest.raises(ParseError, match="歧义"):
        _detect_od_columns(df)


# ———————————————————————— 解析端到端 ————————————————————————

_OD_HEADER = (
    "origin_id,origin_name,origin_lng,origin_lat,"
    "destination_id,destination_name,destination_lng,destination_lat,weight"
)
_OD_ROWS = [
    ("o1", "青羊区", 104.06, 30.67, "d1", "锦江区", 104.08, 30.66, 120),
    ("o2", "武侯区", 104.04, 30.64, "d1", "锦江区", 104.08, 30.66, 80),
]


def test_od_csv_ingests_with_origin_geometry_and_disclosure(tmp_path):
    meta = _parse(tmp_path, _OD_HEADER, _OD_ROWS)

    assert meta["feature_count"] == 2
    assert meta["geometry_type"] == "Point"
    # bbox / 行几何只代表起点
    assert meta["bbox"] == [104.04, 30.64, 104.06, 30.67]
    # 终点坐标与其余列都保留为属性
    for col in ("destination_lng", "destination_lat", "destination_name", "weight", "origin_name"):
        assert col in meta["attributes"]
    assert meta["od_table"] == {
        "geometry_role": "origin",
        "origin": {"lng": "origin_lng", "lat": "origin_lat"},
        "destination": {"lng": "destination_lng", "lat": "destination_lat"},
    }
    warning = next(w for w in meta["warnings"] if w.startswith("OD_TABLE"))
    assert "行几何取 origin 坐标" in warning
    assert "od_flow_edges" in warning
    # CRS 假设照旧披露（OD 回退不改变诚实语义）
    assert meta["crs_source"] == "assumed"
    assert any(w.startswith("CRS_MISSING") for w in meta["warnings"])

    gdf = json.loads((tmp_path / "out" / "original.geojson").read_text(encoding="utf-8"))
    coords = [f["geometry"]["coordinates"] for f in gdf["features"]]
    assert coords == [[104.06, 30.67], [104.04, 30.64]]
    assert gdf["features"][0]["properties"]["destination_lng"] == 104.08


def test_od_csv_with_only_destination_pair_uses_destination(tmp_path):
    meta = _parse(
        tmp_path,
        "dest_lng,dest_lat,weight",
        [(104.08, 30.66, 12), (104.10, 30.70, 5)],
    )
    assert meta["od_table"]["geometry_role"] == "destination"
    assert meta["bbox"] == [104.08, 30.66, 104.10, 30.70]


def test_plain_table_is_still_rejected_without_geometry(tmp_path):
    with pytest.raises(ParseError, match="无法自动检测经纬度列"):
        _parse(tmp_path, "区县,人口", [("锦江区", 100), ("青羊区", 200)])


def test_regular_point_csv_unchanged_by_od_fallback(tmp_path):
    meta = _parse(tmp_path, "name,lng,lat", [("a", 104.06, 30.67)])
    assert "od_table" not in meta
    assert not any(w.startswith("OD_TABLE") for w in meta.get("warnings", []))


def test_non_finite_origin_rows_are_dropped(tmp_path):
    meta = _parse(
        tmp_path,
        _OD_HEADER,
        _OD_ROWS + [("o3", "坏点", "abc", "", "d1", "锦江区", 104.08, 30.66, 3)],
    )
    assert meta["feature_count"] == 2
