"""``label_template`` → 派生 ``label_text`` 属性（视觉闭环 QA Case 2 能力缺口 G）。

通用机制，不含任何业务特判：模板形如 ``'{dt_name}：{school_count} 所'``，
占位符引用要素属性字段；渲染结果写入每个要素的 ``label_text`` 属性，
图层再经既有单字段标注机制（``layer.label.field = 'label_text'``）上地图。
下游 runtime / headless 编译器 / SVG 导出等消费点零改动 —— 它们都只认
``label.field``，不知道文本是单字段还是模板派生的。

纪律：
- 占位字段必须真实存在于要素属性（缺失即结构化拒绝 + 可用字段提示，
  不静默留空、不伪造文本）；
- 值为 null 的要素该占位渲染为空串（不输出 'None'/'null' 字样）；
- 文本长度有界（模板 ≤200、派生文本 ≤120，超出截断加省略号）。
"""

import re
from typing import Any, Dict, List, Optional, Tuple

PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
MAX_TEMPLATE_LENGTH = 200
MAX_LABEL_TEXT_LENGTH = 120
MAX_FIELDS_HINT = 20


def template_fields(template: str) -> List[str]:
    """模板引用的字段名（去重、保序）。"""
    return list(dict.fromkeys(PLACEHOLDER.findall(template)))


def render_label_template(template: str, properties: Dict[str, object],
                          max_length: int = MAX_LABEL_TEXT_LENGTH) -> str:
    """渲染单个要素的标注文本；null 属性 → 空串，长度有界。"""
    def _repl(match: re.Match) -> str:
        value = properties.get(match.group(1))
        return "" if value is None else str(value)

    text = PLACEHOLDER.sub(_repl, template)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_length:
        text = text[: max_length - 1] + "…"
    return text


def apply_label_template(
    data: Dict[str, object], template: Any,
) -> Tuple[Optional[Dict[str, str]], Optional[Dict[str, str]]]:
    """在 FeatureCollection 上就派生 ``label_text``。

    返回 ``(label_spec, error)``：成功时 ``label_spec = {"field": "label_text"}``
    且 data 的每个要素属性已写入 ``label_text``；失败时 error 为结构化拒绝
    （含 correction_hint），data 不被修改。
    """
    if not isinstance(template, str) or not template.strip():
        return None, {"error": "label_template 不能为空字符串",
                      "correction_hint": "形如 '{name}：{count} 所'，至少一个 {字段名} 占位"}
    if len(template) > MAX_TEMPLATE_LENGTH:
        return None, {"error": f"label_template 超过长度上限 {MAX_TEMPLATE_LENGTH}"}
    fields = template_fields(template)
    if not fields:
        return None, {"error": "label_template 须至少包含一个 {字段名} 占位符",
                      "correction_hint": "形如 '{name}：{count} 所'"}
    features = data.get("features") or []
    available: set = set()
    for feature in features:
        if isinstance(feature, dict):
            available.update((feature.get("properties") or {}).keys())
    missing = [f for f in fields if f not in available]
    if missing:
        return None, {
            "error": f"label_template 引用了数据中不存在的字段: {missing}",
            "correction_hint": f"可用字段（前 {MAX_FIELDS_HINT} 个）：{sorted(available)[:MAX_FIELDS_HINT]}",
        }
    for feature in features:
        if not isinstance(feature, dict):
            continue
        props = feature.get("properties")
        if not isinstance(props, dict):
            props = {}
            feature["properties"] = props
        props["label_text"] = render_label_template(template, props)
    return {"field": "label_text"}, None
