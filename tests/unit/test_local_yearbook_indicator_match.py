"""县域年鉴指标匹配：由数据决定「年鉴是否覆盖该主体」（视觉闭环 QA Case 10）。

意图层据此决定行政区统计任务的第一步是否直接走年鉴专题图工具；年鉴没有的
主体（咖啡馆等）必须返回空，沿用 POI 计划。
"""
import pytest

from app.services import local_yearbook
from app.services.local_yearbook import (
    indicator_supply_role,
    match_panel_indicators,
    order_supply_demand,
)

_PANEL = [
    "户籍人口数(万人)",
    "普通小学专任教师数(人)",
    "普通小学在校生数(人)",
    "普通小学学校数(个)",
    "普通中学学校数(个)",
    "规模以上工业企业数(个)",
    "医院、卫生院数(个)",
    "粮食总产量(吨)",
]


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.setattr(local_yearbook, "panel_indicators", lambda: list(_PANEL))


def test_full_term_match_orders_demand_before_supply(panel):
    assert indicator_supply_role("普通小学在校生数(人)") == "demand"
    assert indicator_supply_role("普通小学学校数(个)") == "supply"
    assert indicator_supply_role("医院、卫生院数(个)") == "supply"
    assert indicator_supply_role("粮食总产量(吨)") == ""
    # sorted 稳定：同类与未分类指标保持目录序
    assert order_supply_demand(["普通小学学校数(个)", "粮食总产量(吨)",
                                "普通小学在校生数(人)", "户籍人口数(万人)"]) == [
        "普通小学在校生数(人)", "户籍人口数(万人)", "普通小学学校数(个)", "粮食总产量(吨)"]
    assert match_panel_indicators("小学") == [
        "普通小学在校生数(人)", "普通小学学校数(个)", "普通小学专任教师数(人)"]


def test_free_text_hint_falls_back_to_cjk_bigrams(panel):
    # 模型常把整句当 subject_hint 传进来：去掉填充词后按二元组命中
    matched = match_panel_indicators("各区县小学资源供需")
    assert matched[:2] == ["普通小学在校生数(人)", "普通小学学校数(个)"]
    assert all("小学" in name for name in matched)


@pytest.mark.parametrize("term", ["咖啡馆", "地铁站", "空气质量", "", "   "])
def test_uncovered_subject_returns_empty(panel, term):
    assert match_panel_indicators(term) == []


def test_unavailable_yearbook_means_no_coverage(monkeypatch):
    monkeypatch.setattr(local_yearbook, "panel_indicators", lambda: [])
    assert match_panel_indicators("小学") == []


def test_match_is_bounded(panel):
    assert len(match_panel_indicators("数", cap=3)) == 3


def test_ratio_pair_follows_roles_not_caller_order(panel):
    from app.services.local_yearbook import demand_supply_pair

    # 供给写在前面、人口夹在中间：分子仍是在校生，分母仍是学校数
    assert demand_supply_pair(["普通小学学校数(个)", "年末总人口(万人)",
                               "普通小学在校生数(人)"]) == (
        "普通小学在校生数(人)", "普通小学学校数(个)")
    # 没有设施数时退而取人员数；角色完全不明时沿用调用方顺序
    assert demand_supply_pair(["普通小学在校生数(人)", "普通小学专任教师数(人)"]) == (
        "普通小学在校生数(人)", "普通小学专任教师数(人)")
    assert demand_supply_pair(["粮食总产量(吨)", "棉花产量(吨)"]) == (
        "粮食总产量(吨)", "棉花产量(吨)")
    assert demand_supply_pair(["粮食总产量(吨)"]) == ("", "")


@pytest.mark.parametrize("name,unit", [
    ("普通小学学校数(个)", "个"),         # 半角
    ("普通小学学校数（个）", "个"),       # 全角：另一种年鉴表的列名写法
    ("医院(含卫生院)数(个)", "个"),       # 只认尾部的括注
    ("普通小学专任教师数(人)", "人"),
    ("医院、卫生院床位数(床)", "床"),
    ("普通小学学校数", ""),
])
def test_unit_is_read_from_the_trailing_annotation(name, unit):
    from app.services.local_yearbook import indicator_unit, is_facility_count

    assert indicator_unit(name) == unit
    # 设施数只看计量单位：人员数、床位数都不算
    assert is_facility_count(name) is (unit in {"个", "所", "家", "处", "座"})


def test_facility_count_does_not_depend_on_the_parenthesis_width(monkeypatch):
    from app.services.local_yearbook import demand_supply_pair, order_supply_demand

    full_width = [
        "普通小学专任教师数(人)", "普通小学学校数（个）", "普通小学在校生数(人)",
        "医院、卫生院床位数(床)",
    ]
    assert order_supply_demand(full_width) == [
        "普通小学在校生数(人)", "普通小学学校数（个）",
        "普通小学专任教师数(人)", "医院、卫生院床位数(床)",
    ]
    # 分母仍是学校数，不因为括号是全角就退到教师数 / 床位数
    assert demand_supply_pair(full_width) == (
        "普通小学在校生数(人)", "普通小学学校数（个）")


def _panel_with_sparse_latest_year(**kwargs):
    return {"rows": [
        {"year": y, "adcode": f"5101{i:02d}", "county": f"区{i}",
         "indicators": {"普通小学学校数(个)": (None if (y == 2024 and i >= 13) else 5 + i)}}
        for y in (2022, 2023, 2024) for i in range(20)
    ]}


def test_latest_complete_panel_year_skips_unfinished_latest_year(monkeypatch):
    """最新年份常未收齐（实测 2024 年成都仅 13/20 个区县有小学指标）：默认年份
    取最近达到峰值九成的那一年，否则图上会有 7 个区县显示 No data。"""
    monkeypatch.setattr(local_yearbook, "query_county_panel", _panel_with_sparse_latest_year)
    monkeypatch.setattr(local_yearbook, "yearbook_catalog",
                        lambda: {"panel_years": [2000, 2022, 2023, 2024]})
    assert local_yearbook.latest_complete_panel_year(
        "成都市", "city", ["普通小学学校数(个)"]) == 2023


def test_latest_complete_panel_year_without_data_is_none(monkeypatch):
    monkeypatch.setattr(local_yearbook, "query_county_panel", lambda **kwargs: {"rows": []})
    monkeypatch.setattr(local_yearbook, "yearbook_catalog", lambda: {"panel_years": [2024]})
    assert local_yearbook.latest_complete_panel_year("成都市", "city", ["x"]) is None
    assert local_yearbook.latest_complete_panel_year("", "city", ["x"]) is None
    assert local_yearbook.latest_complete_panel_year("成都市", "city", []) is None
