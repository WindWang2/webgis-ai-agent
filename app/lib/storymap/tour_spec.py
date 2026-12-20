"""模型受控导览（tour）的 StoryMapSpec 纯构造（Open-10 [NEW_FEATURE]）。

与 compile 链（会话消息自动抽取）互补：本模块把**站点清单**（标题/正文/
配图/机位）一次落成全合法 spec —— 每站一章、每章一枚 t=0 落点关键帧。
纯函数无副作用：db 持久化由工具/路由层负责，pydantic 校验为最终守门。
"""
from __future__ import annotations

import math
import re
from typing import Any, List, Optional, Sequence, TypedDict

from app.lib.storymap.spec import (
    CameraKeyframe,
    StoryChapter,
    StoryMapMetadata,
    StoryMapSpec,
)

#: 站点数硬界：1（空导览无意义）~ 32（卡片列/关键帧载荷有界）。
MAX_STATIONS = 32

_CENTER_RE = re.compile(r"^\s*-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?\s*$")


class TourStationInput(TypedDict, total=False):
    """Caller-provided station fields; required fields are checked at runtime."""

    title: str
    narrative: str
    center: str | List[float] | tuple[float, float]
    image_url: str
    image_alt: str
    zoom: float
    pitch: float
    bearing: float
    arc_role: str


def _norm_center(raw: Any, idx: int) -> List[float]:
    """[lng, lat]（数组或 'lng,lat' 文本）→ 校验后的二元浮点列。"""
    if isinstance(raw, str):
        if not _CENTER_RE.match(raw):
            raise ValueError(f"stations[{idx}]: center 文本应为 'lng,lat'")
        parts = [float(p.strip()) for p in raw.split(",")]
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        try:
            parts = [float(raw[0]), float(raw[1])]
        except (TypeError, ValueError) as exc:
            raise ValueError(f"stations[{idx}]: center 坐标非数值") from exc
    else:
        raise ValueError(f"stations[{idx}]: center 应为 [lng, lat]")
    lng, lat = parts
    if not (math.isfinite(lng) and math.isfinite(lat)):
        raise ValueError(f"stations[{idx}]: center 坐标非有限值")
    if not (-180.0 <= lng <= 180.0 and -90.0 <= lat <= 90.0):
        raise ValueError(f"stations[{idx}]: center 超出 WGS84 合法域")
    return [lng, lat]


def _norm_image_url(raw: Any, idx: int) -> Optional[str]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if not isinstance(raw, str):
        raise ValueError(f"stations[{idx}]: image_url 应为字符串")
    url = raw.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError(
            f"stations[{idx}]: image_url 仅允许 http(s)（浏览器直取公开图源）"
        )
    if len(url) > 2048:
        raise ValueError(f"stations[{idx}]: image_url 超长（>2048）")
    return url


def _clamp_zoom(raw: Any, idx: int) -> float:
    if raw is None:
        return 15.0
    try:
        z = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"stations[{idx}]: zoom 非数值") from exc
    return min(18.0, max(0.0, z))


def _clamp_pitch(raw: Any, idx: int) -> float:
    if raw is None:
        return 45.0
    try:
        p = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"stations[{idx}]: pitch 非数值") from exc
    return min(60.0, max(0.0, p))


def _clamp_bearing(raw: Any, idx: int) -> float:
    if raw is None:
        return 0.0
    try:
        b = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"stations[{idx}]: bearing 非数值") from exc
    return min(180.0, max(-180.0, b))


def build_tour_spec(
    *,
    title: str,
    stations: Sequence[TourStationInput],
    session_id: str = "",
    default_zoom: Optional[float] = None,
) -> StoryMapSpec:
    """站点清单 → 全合法 StoryMapSpec。

    每站必填：title / narrative / center；可选：image_url / image_alt /
    zoom / pitch / bearing。非法输入 ValueError（诚实错误给模型修正）。
    """
    if not isinstance(stations, (list, tuple)) or not stations:
        raise ValueError("stations 应为非空列表（至少 1 站）")
    if len(stations) > MAX_STATIONS:
        raise ValueError(f"stations 超界（{len(stations)} > {MAX_STATIONS}）")

    chapters: List[StoryChapter] = []
    keyframes: List[CameraKeyframe] = []
    for i, st in enumerate(stations):
        if not isinstance(st, dict):
            raise ValueError(f"stations[{i}] 应为对象")
        st_title = str(st.get("title") or "").strip()
        narrative = str(st.get("narrative") or "").strip()
        if not st_title:
            raise ValueError(f"stations[{i}]: title 必填")
        if not narrative:
            raise ValueError(f"stations[{i}]: narrative 必填")
        center = _norm_center(st.get("center"), i)
        image = _norm_image_url(st.get("image_url"), i)
        image_alt = st.get("image_alt")
        if image_alt is not None and not isinstance(image_alt, str):
            raise ValueError(f"stations[{i}]: image_alt 应为字符串")

        zoom = _clamp_zoom(st.get("zoom", default_zoom), i)
        pitch = _clamp_pitch(st.get("pitch"), i)
        bearing = _clamp_bearing(st.get("bearing"), i)

        chapter_id = f"tour-{i + 1}"
        # 导览弧语义：首站引言、末站建言、中段重点解剖（可站点级覆盖）。
        arc_role = st.get("arc_role")
        if not arc_role:
            if i == 0:
                arc_role = "introduction"
            elif i == len(stations) - 1 and len(stations) > 2:
                arc_role = "recommendation"
            else:
                arc_role = "focus_dissection"

        chapters.append(StoryChapter(
            id=chapter_id,
            title=st_title,
            narrative=narrative,
            arc_role=arc_role,
            image=image,
            image_alt=image_alt,
        ))
        keyframes.append(CameraKeyframe(
            chapter_id=chapter_id,
            t=0.0,
            center=center,
            zoom=zoom,
            pitch=pitch,
            bearing=bearing,
        ))

    return StoryMapSpec(
        metadata=StoryMapMetadata(
            title=(title or "叙事导览").strip() or "叙事导览",
            session_id=session_id,
        ),
        chapters=chapters,
        camera_keyframes=keyframes,
    )


__all__ = ["build_tour_spec", "MAX_STATIONS"]
