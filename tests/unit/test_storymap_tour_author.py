"""storymap_author 导览 spec 构建回归（Open-10 前置 [NEW_FEATURE]）。

模型创作路径缺口：既有 compile 链从会话消息自动抽取章节，无法表达
「围绕罗马 2.5km 精选 6~8 地标、每站配图/简介/机位」的受控导览；
REST 保存端点模型够不着。`build_tour_spec` 纯构造：站点清单（标题/
正文/配图/机位）→ 全合法 StoryMapSpec（章节+每章 t=0 落点关键帧），
pydantic 校验为最终守门。
"""
from __future__ import annotations

import pytest

from app.lib.storymap.tour_spec import build_tour_spec


def _stations(n=3):
    out = []
    for i in range(n):
        out.append({
            "title": f"地标{i+1}",
            "narrative": f"第{i+1}站简介",
            "image_url": f"https://upload.wikimedia.org/x{i}.jpg",
            "center": [12.49 + i * 0.005, 41.89],
            "zoom": 16.0,
        })
    return out


def test_valid_stations_produce_spec_with_chapter_per_station():
    spec = build_tour_spec(title="罗马导览", stations=_stations(3), session_id="s1")
    assert len(spec.chapters) == 3
    assert spec.metadata.title == "罗马导览"
    ids = [c.id for c in spec.chapters]
    assert len(set(ids)) == 3  # id 唯一（spec 硬约束）


def test_each_chapter_carries_image_and_exactly_one_keyframe():
    spec = build_tour_spec(title="t", stations=_stations(2), session_id="s1")
    kfs = spec.camera_keyframes
    assert len(kfs) == 2
    for ch in spec.chapters:
        assert ch.image == f"https://upload.wikimedia.org/x{spec.chapters.index(ch)}.jpg" or ch.image.startswith("https://")
        chapter_kfs = [k for k in kfs if k.chapter_id == ch.id]
        assert len(chapter_kfs) == 1
        kf = chapter_kfs[0]
        assert kf.t == 0.0
        assert len(kf.center) == 2


def test_keyframe_camera_matches_station_pose():
    spec = build_tour_spec(title="t", stations=_stations(1), session_id="s1")
    kf = spec.camera_keyframes[0]
    assert kf.center == [12.49, 41.89]
    assert kf.zoom == 16.0


def test_image_url_must_be_http_or_https():
    stations = _stations(1)
    stations[0]["image_url"] = "javascript:alert(1)"
    with pytest.raises(ValueError, match="image_url"):
        build_tour_spec(title="t", stations=stations, session_id="s1")


def test_station_requires_title_narrative_center():
    stations = [{"title": "只有标题"}]
    with pytest.raises(ValueError):
        build_tour_spec(title="t", stations=stations, session_id="s1")


def test_station_count_bounded():
    with pytest.raises(ValueError):
        build_tour_spec(title="t", stations=[], session_id="s1")
    with pytest.raises(ValueError):
        build_tour_spec(title="t", stations=_stations(40), session_id="s1")


def test_optional_fields_default_sensibly():
    stations = [{
        "title": "斗兽场", "narrative": "简介",
        "center": [12.4922, 41.8902],
    }]
    spec = build_tour_spec(title="t", stations=stations, session_id="s1")
    ch = spec.chapters[0]
    assert ch.image is None  # 缺省配图 = 纯文本卡
    kf = spec.camera_keyframes[0]
    assert 0.0 <= kf.pitch <= 60.0  # pitch 契约域
    assert kf.zoom >= 0.0


def test_spec_passes_model_validation_roundtrip():
    """构造产物必须过 StoryMapSpec 严格校验（保存路径同一守门）。"""
    from app.lib.storymap.spec import StoryMapSpec

    spec = build_tour_spec(title="t", stations=_stations(4), session_id="s1")
    payload = spec.model_dump(mode="json")
    validated = StoryMapSpec.model_validate(payload)
    assert validated.model_dump(mode="json") == payload
