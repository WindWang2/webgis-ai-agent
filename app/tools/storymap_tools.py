"""StoryMap 受控导览创作工具面（Open-10 [NEW_FEATURE]）。

与 compile/brief 链互补：模型把外部真实素材（Wikipedia 等公开 API 的
坐标/摘要/配图）组织成站点清单，一次落成会话 StoryMap 资产；
前端 /story 页滚动或「上一站/下一站」切换时地图平滑飞跃聚焦。
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from app.tools.brief_tools import _get_conversation, _open_db
from app.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


def register_storymap_tools(registry: ToolRegistry) -> None:
    """注册叙事导览创作工具（tier=2，domains=["storymap"]）。"""

    @registry.tool(
        tier=2, domains=["storymap"], name="storymap_author",
        capabilities=["evidence_map_brief"],
        description=(
            "把一组叙事站点编排成本会话的互动式叙事导览（Story Map）资产："
            "每站一章（标题/正文/真实配图/机位），自动生成相机关键帧，"
            "前端 /story 页滚动或『上一站/下一站』切换时地图平滑飞跃聚焦。"
            "\n何时用：『围绕某区域精选几处地标做叙事导览/Story Map/漫游路线讲解』。"
            "\n何时不用：用户只要简报（用 brief_create_draft）或只要标点连线（用图层工具）。"
            "\n关键约束：stations 1~32 站；每站必填 title/narrative/center；"
            "image_url 仅 http(s) 真实公开图源（先经 fetch_external_json 等取到真实数据再编排，"
            "严禁编造配图与简介）。重复调用覆盖式更新（revision 单调递增）。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "导览标题（可选）"},
                "stations": {
                    "type": "array",
                    "description": "站点清单（1~32）",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "站点名"},
                            "narrative": {"type": "string", "description": "本站简介（markdown/plain）"},
                            "center": {"type": "array", "description": "[lng, lat]"},
                            "image_url": {"type": "string", "description": "http(s) 真实配图 URL（可选）"},
                            "image_alt": {"type": "string", "description": "配图替代文本（可选）"},
                            "zoom": {"type": "number", "description": "落点缩放（缺省 15）"},
                            "pitch": {"type": "number", "description": "俯仰角 0~60（缺省 45）"},
                            "bearing": {"type": "number", "description": "方位角（缺省 0）"},
                        },
                        "required": ["title", "narrative", "center"],
                    },
                },
            },
            "required": ["stations"],
        },
        side_effect="artifact_creation",
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=("storymap", "叙事", "导览", "漫游", "story map", "讲解"),
        output_semantic_type="brief",
        result_size_policy="inline_small",
        data_mutations=("artifact_write",),
        failure_modes=("invalid_args",),
        examples=[
            "罗马三站导览：storymap_author(title='罗马一日', stations=[{title:'斗兽场', narrative:'…', center:[12.49,41.89], image_url:'https://…/colosseo.jpg'}, …])",
            "两站漫游（机位缺省自动补）：storymap_author(stations=[{title:'A', narrative:'…', center:'116.39,39.90'}, {title:'B', narrative:'…', center:'116.40,39.91'}])",
        ],
        anti_examples=[
            "用户只要简报文本——用 brief_create_draft",
            "只要标点连线不叙事——用图层工具",
            "编造配图 URL 或简介（必须先经 fetch_external_json 取真实数据）",
        ],
    )
    async def storymap_author(
        stations: Any,
        title: Optional[str] = None,
        session_id: str = "",
    ) -> dict[str, object]:
        if not session_id:
            return {"error": "无法确定当前会话 ID。"}
        import json as _json

        if isinstance(stations, str):
            try:
                stations = _json.loads(stations)
            except _json.JSONDecodeError as exc:
                return {"error": f"stations 不是合法 JSON：{exc}"}

        from app.lib.storymap.tour_spec import build_tour_spec
        from app.services.storymap.assets import save_story_spec

        try:
            spec = build_tour_spec(
                title=title or "叙事导览", stations=stations, session_id=session_id,
            )
        except ValueError as exc:
            return {"error": f"导览参数非法：{exc}"}

        gen = db = None
        try:
            gen, db = await _open_db()
            conv = await _get_conversation(db, session_id)
            if conv is None:
                return {"error": f"会话 {session_id} 不存在"}
            result = await save_story_spec(db, conv, spec)
            await db.commit()
            n_img = sum(1 for c in spec.chapters if c.image)
            return {
                "type": "storymap_authored",
                "revision": result.get("revision"),
                "chapters": len(spec.chapters),
                "keyframes": len(spec.camera_keyframes),
                "chapters_with_image": n_img,
                "message": (
                    f"叙事导览「{spec.metadata.title}」已保存（revision "
                    f"{result.get('revision')}）：{len(spec.chapters)} 站 / "
                    f"{n_img} 站配图。打开 /story?session_id={session_id} "
                    "即可滚动导览或上下站飞跃。"
                ),
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("storymap_author failed: %s", exc)
            return {"error": f"导览资产保存失败：{exc}"}
        finally:
            if gen is not None:
                await gen.aclose()


__all__ = ["register_storymap_tools"]
