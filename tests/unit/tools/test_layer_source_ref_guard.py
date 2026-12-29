"""webgis_layer_upsert 伪 ref 串守卫（QA-25 Case-10 r2 根因修复）。

`upload:25` 这类 scheme 样伪 ref 串（非 http(s)、非 ref:、非别名、非裸名命中）
此前穿透所有解析分支，被 store_data 当作 URL 静默写入 source entry——前端
无法取数，图层空载而 agent 零反馈（r2 三线层全灭实证）。写边界拒收并出具
纠正提示。
"""

import pytest

from app.tools.cartography_tools import _is_unresolvable_pseudo_ref


@pytest.mark.parametrize("bad", [
    "upload:25",
    "upload:0",
    "geojson:12",
    "export:3",
    "data:7",
])
def test_scheme_like_pseudo_refs_detected(bad):
    assert _is_unresolvable_pseudo_ref(bad) is True


@pytest.mark.parametrize("good", [
    "https://example.com/data.geojson",
    "http://localhost:8000/x.json",
    "ref:upload-b5d450012bcd4bfe",
    "munich_ubahn_lines.geojson",
    " München 地铁线路",  # 裸名走 catalog 查找，不属伪 ref
    "/abs/path/file.geojson",
    "./rel/path.geojson",
    "data/uploads/x.geojson",
])
def test_legitimate_strings_pass(good):
    assert _is_unresolvable_pseudo_ref(good) is False
