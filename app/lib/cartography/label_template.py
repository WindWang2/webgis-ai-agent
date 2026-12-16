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

import math
import re
from typing import Any, Dict, List, Optional, Tuple

# 占位字段：标识符（含中文）并可带括注的单位后缀，如 ``{年末总人口(万人)}``。
# 与 field_compute 的 ``{字段名}`` 引用同口径 —— 年鉴/统计表的列名最常见的就是
# 中文加单位括注；此前只认 ASCII 标识符，这类占位符不被识别，花括号原样留在
# 地图标签里（视觉闭环 QA Case 10 r7）。只做精确字段名替换：不存在的字段在
# apply 阶段结构化拒绝，不猜。
PLACEHOLDER = re.compile(r"\{(\w+(?:\([^{}()]*\))?)\}")
MAX_TEMPLATE_LENGTH = 200
MAX_LABEL_TEXT_LENGTH = 120
MAX_FIELDS_HINT = 20


def template_fields(template: str) -> List[str]:
    """模板引用的字段名（去重、保序）。"""
    return list(dict.fromkeys(PLACEHOLDER.findall(template)))


def format_label_value(value: Any) -> str:
    """标注里的数值写法：整数不带小数位，浮点最多两位小数。

    ``str(value)`` 会把 3.95123654173213 整串写上地图，标签互相压盖、读者
    也用不上那么多位。非有限数（NaN/inf）没有可读含义，按缺失处理。
    """
    if isinstance(value, bool) or not isinstance(value, float):
        return str(value)
    if not math.isfinite(value):
        return ""
    if value.is_integer():
        return str(int(value))
    text = f"{value:.2f}"
    # 小于 0.005 的非零值两位小数会被抹成 0：保留三位有效数字
    if float(text) == 0.0:
        text = f"{value:.3g}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def render_label_template(template: str, properties: Dict[str, object],
                          max_length: int = MAX_LABEL_TEXT_LENGTH) -> str:
    """渲染单个要素的标注文本；null 属性 → 空串，长度有界。"""
    def _repl(match: re.Match) -> str:
        value = properties.get(match.group(1))
        return "" if value is None else format_label_value(value)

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
    props_list = [
        feature.get("properties") if isinstance(feature.get("properties"), dict) else {}
        for feature in features if isinstance(feature, dict)
    ]
    constant, varying = indistinct_label_fields(fields, props_list)
    if constant and varying:
        sample = props_list[0].get(constant[0])
        return None, {
            "error": (
                f"label_template 的字段 {constant} 在全部 {len(props_list)} 个要素上取值相同"
                f"（{sample!r}），标注无法区分要素"
            ),
            "correction_hint": (
                f"按要素取值各异的文本字段：{varying}；名称占位改用其中之一，"
                f"例如 {{{varying[0]}}}"
            ),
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


def indistinct_label_fields(
    fields: List[str], props_list: List[Dict[str, object]],
) -> Tuple[List[str], List[str]]:
    """(无法区分要素的占位字段, 可替代的名称字段)。

    模板引用的文本字段在全部要素上取值相同、而模板里没有任何按要素变化的
    文本占位时，每条标注的文字部分都一样（视觉闭环 QA r22 Case 5：行政区面
    自带 ``ct_name``（市级）与 ``dt_name``（区级），模型选了前者，20 个区全标成
    「成都市：N 所」）。只在数据里确有按要素取值各异的文本字段可替代时才报——
    没有更好的选择就不打断。单要素数据不判。
    """
    if len(props_list) < 2:
        return [], []

    def distinct_text_values(key: str) -> List[str]:
        return list(dict.fromkeys(
            value for value in (props.get(key) for props in props_list)
            if isinstance(value, str) and value.strip()
        ))

    referenced = {field: distinct_text_values(field) for field in fields}
    if any(len(values) >= 2 for values in referenced.values()):
        return [], []
    constant = [
        field for field, values in referenced.items()
        if len(values) == 1 and all(
            isinstance(props.get(field), str) for props in props_list)
    ]
    if not constant:
        return [], []
    floor = max(2, (len(props_list) + 1) // 2)
    varying = [
        key for key in dict.fromkeys(key for props in props_list for key in props)
        if key not in referenced and len(distinct_text_values(key)) >= floor
    ]
    return constant, varying[:MAX_FIELDS_HINT]
