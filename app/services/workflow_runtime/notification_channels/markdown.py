"""三家 IM 共用的事件渲染（markdown 子集 + 正文转义）。

各平台自定义机器人支持的 markdown 子集不同（钉钉/企业微信支持
``markdown`` 消息类型；飞书自定义机器人官方支持 ``text``/``post``，
纯 markdown 类型不在其列——以 DECISIONS.md 文档对照为准）。共用底座：

- ``escape_markdown``：commonmark 反斜杠转义子集（\\ `` * # _ ~ [ ] < > ! -
  | 与换行）——事件载荷里的用户派生文本（工作流名/错误消息）不得注入
  markdown 结构（@人、链接、标题）或破坏 JSON；
- ``render_event_lines``：统一的事件摘要行（类型/严重程度/项目/时间/载荷
  关键字段），各平台渲染器在其上拼装。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Iterable, List

#: commonmark 反斜杠转义字符集（保守子集——覆盖平台文档提到的语法字符）。
_MD_ESCAPE_CHARS = tuple("\\`*_{}[]()<>#+-.!|~$")


def escape_markdown(text: str) -> str:
    """markdown 控制字符反斜杠转义（commonmark 子集）。

    换行统一为空格（防止行结构注入）；@ 与链接语法随 []() 的转义失效。"""
    if not isinstance(text, str):
        text = str(text)
    text = text.replace("\r", " ").replace("\n", " ")
    out: List[str] = []
    for ch in text:
        out.append("\\" + ch if ch in _MD_ESCAPE_CHARS else ch)
    return "".join(out)


def _payload_summary(payload: dict, limit: int = 6) -> Iterable[str]:
    """载荷关键字段行（稳定排序，防 dict 序噪声；键值同经转义）。"""
    for key in sorted((payload or {}).keys())[:limit]:
        value = (payload or {}).get(key)
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)[:120]
        yield (f"{escape_markdown(str(key))}: "
               f"{escape_markdown(str(value)[:120])}")


def render_event_lines(
    *,
    event_type: str,
    severity: str,
    project_id: str,
    created_at: datetime | None,
    payload: dict,
    event_id: str = "",
    trigger: bool = False,
) -> List[str]:
    """统一事件摘要行（平台渲染器的公共底座；全部经转义）。"""
    ts = created_at.strftime("%Y-%m-%d %H:%M UTC") if created_at else "-"
    lines = [
        f"[{escape_markdown(severity)}] {escape_markdown(event_type)}"
        + ("（触发本摘要）" if trigger else ""),
        f"project: {escape_markdown(project_id)}",
        f"time: {escape_markdown(ts)}",
    ]
    if event_id:
        lines.append(f"event: {escape_markdown(event_id)}")
    lines.extend(_payload_summary(payload or {}))
    return lines
