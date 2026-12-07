"""上游 Pi strict 拒绝谓词的宿主侧移植（共享模块，goal P5 WP2）。

消费方：``tests/unit/test_pi_native_surface.py``（前门硬闸 + 长尾披露）与
``scripts/pi_doctor.py`` surface 域（``strict_ratio`` 指标）。此前谓词只住
在测试文件里，pi_doctor 无法复用（生产脚本不得 import tests/）—— 本模块
把移植上移为 app 代码，测试文件做薄再导出。

事实（上游源码核实，vendor/pi v1.7.0 packages/ai/src/api/constrained-sampling.ts
的 makeJsonSchemaNodeStrict / resolveJsonSchemaStrictSampling）：
  * **#12049 增量谓词（v1.6.0 新增）**：节点无 `type` 且无 `anyOf` 且无
    `enum` → 抛错 → 该工具静默降级为非 strict 发送。上游注释明示：裸
    `enum` 算 typed，裸 `const` **不算**。
  * **v1.5.2 既有谓词（非本轮增量）**：UNSUPPORTED_STRICT_SCHEMA_KEYS 全量
    16 键（$ref/$defs/definitions/allOf/oneOf/patternProperties/
    dependentSchemas/dependencies/unevaluatedProperties/propertyNames/
    contains/prefixItems/not/if/then/else）；布尔子 schema；空/非数组
    anyOf；anyOf 结构化变体（type object/array 或带 properties/items）；
    tuple items（数组）；properties 无 object type；对象节点
    additionalProperties ≠ false；required 非字符串数组或含未知键。
    这些工具在 v1.5.2 就已是非 strict，与迁移无关。
  * **#12067**：Anthropic 非 strict schema 现在显式执行额外参数禁令
    （dump 已投影 additionalProperties:false，本面满足）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

#: v1.6.0 #12049 增量谓词的「自愈键」：有任一即不算裸节点（const 不在内 ——
#: 上游注释明示裸 const 不算 typed）。
STRICT_DELTA_TYPED_KEYS = ("type", "anyOf", "enum")

#: v1.5.2 既有的 strict 不支持 keyword（UNSUPPORTED_STRICT_SCHEMA_KEYS 全集，
#: 上游 constrained-sampling.ts）。
STRICT_LEGACY_KEYWORDS = (
    "$ref", "$defs", "definitions", "allOf", "oneOf", "patternProperties",
    "dependentSchemas", "dependencies", "unevaluatedProperties", "propertyNames",
    "contains", "prefixItems", "not", "if", "then", "else",
)

#: other 桶子类（既有拒绝类；披露/分桶用）。
OTHER_REJECT_CLASSES = (
    "boolean_schema", "anyof_empty", "structured_union", "tuple_items",
    "properties_without_object", "additional_properties_not_false",
    "properties_not_map", "required_malformed", "required_unknown",
)


def is_structured_variant(schema: object) -> bool:
    """上游 isStructuredSchema：object/array 类型或带 properties/items 的变体
    —— anyOf 里的这类变体被 strict 拒绝（对象/数组联合不支持）。"""
    if not isinstance(schema, dict):
        return False
    types = schema.get("type")
    type_list = (
        [types] if isinstance(types, str)
        else types if isinstance(types, list)
        else []
    )
    return (
        "object" in type_list
        or "array" in type_list
        or "properties" in schema
        or "items" in schema
    )


def strict_reject_nodes(schema: object, path: str = "") -> dict[str, list[str]]:
    """上游 makeJsonSchemaNodeStrict **拒绝路径**的忠实移植（只收集拒绝，
    不移植 nullability 自动改写等变换），按桶返回：

    - ``bare``：#12049 增量谓词 —— 无 type/anyOf/enum 的节点（裸 const 在内；
      布尔子 schema 亦属此类路径上的拒绝，dump 实测 0 个）。
    - ``keyword``：v1.5.2 既有 UNSUPPORTED_STRICT_SCHEMA_KEYS 16 键。
    - ``other``：其余既有拒绝类（v1.5.2 已存在，非本轮增量）：见
      :data:`OTHER_REJECT_CLASSES`。

    已知理论分歧（dump 实测 0 命中，JSON Schema 生成器不产出此类形态，
    故计数无损）：显式 ``null`` 的 items/anyOf/properties/
    additionalProperties/required 上游会进入分支并多数抛错，本移植用
    ``.get() is not None`` 跳过；``required`` 未知键在 properties 缺席时
    上游按空 properties 判未知，本移植仅在 properties 为 dict 时核对。

    同一节点可命中多桶（如 `{"$ref": ...}` 也无 type）——各桶分别记录，
    披露时按类归位，不合并计数。节点路径形如 ``tool.properties.x.items``。
    """
    findings: dict[str, list[str]] = {"bare": [], "keyword": [], "other": []}
    _collect_strict_rejects(schema, path, findings)
    return findings


def _collect_strict_rejects(schema: object, path: str, out: dict[str, list[str]]) -> None:
    here = path or "<root>"
    if isinstance(schema, bool):
        # 上游：布尔 schema 直接抛（v1.5.2 既有，非 #12049 增量）。
        out["other"].append(f"{here}[boolean_schema]")
        return
    if not isinstance(schema, dict):
        return
    if not any(key in schema for key in STRICT_DELTA_TYPED_KEYS):
        out["bare"].append(here)
    for key in STRICT_LEGACY_KEYWORDS:
        if key in schema:
            out["keyword"].append(f"{here}[{key}]")
    any_of = schema.get("anyOf")
    if any_of is not None:
        if not isinstance(any_of, list) or not any_of:
            out["other"].append(f"{here}[anyof_empty]")
        else:
            for i, variant in enumerate(any_of):
                if is_structured_variant(variant):
                    out["other"].append(f"{here}.anyOf[{i}][structured_union]")
                _collect_strict_rejects(variant, f"{here}.anyOf[{i}]", out)
    items = schema.get("items")
    if items is not None:
        if isinstance(items, list):
            out["other"].append(f"{here}[tuple_items]")
        else:
            _collect_strict_rejects(items, f"{here}.items", out)
    properties = schema.get("properties")
    if properties is not None and schema.get("type") != "object":
        out["other"].append(f"{here}[properties_without_object]")
    if schema.get("type") == "object":
        additional = schema.get("additionalProperties")
        if additional is not None and additional is not False:
            out["other"].append(f"{here}[additional_properties_not_false]")
        if properties is not None and not isinstance(properties, dict):
            out["other"].append(f"{here}[properties_not_map]")
        required = schema.get("required")
        if required is not None:
            if not isinstance(required, list) or any(not isinstance(k, str) for k in required):
                out["other"].append(f"{here}[required_malformed]")
            elif isinstance(properties, dict):
                for key in required:
                    if key not in properties:
                        out["other"].append(f"{here}[required_unknown:{key}]")
    if isinstance(properties, dict):
        for name, sub in properties.items():
            _collect_strict_rejects(sub, f"{here}.properties.{name}", out)
    for key in ("oneOf", "allOf", "prefixItems"):
        branches = schema.get(key)
        if isinstance(branches, list):
            for i, sub in enumerate(branches):
                _collect_strict_rejects(sub, f"{here}.{key}[{i}]", out)
    for key in ("$defs", "definitions"):
        defs = schema.get(key)
        if isinstance(defs, dict):
            for name, sub in defs.items():
                _collect_strict_rejects(sub, f"{here}.{key}.{name}", out)


def strict_class(node: str) -> str:
    """从 violating 节点串提取类名（如 ``...anyOf[1][structured_union]``；
    ``required_unknown:KEY`` 的取值键不参与类名，与长尾披露分桶口径一致）。"""
    return node.rsplit("[", 1)[-1].rstrip("]").split(":", 1)[0]


def scan_surface_strict(tools: list[dict[str, Any]]) -> dict[str, Any]:
    """对 spawn dump tools[] 跑完整谓词：全量分桶扫描 + 聚合。

    返回 ``{"total", "clean", "violating", "strict_ratio",
    "node_classes": {class: count}, "violating_tools": sorted names}``。
    单工具 schema 损坏不抛（按 bare 计入），保证诊断恒可产出。
    """
    total = len(tools)
    violating_tools: list[str] = []
    node_classes: dict[str, int] = {}
    for item in tools:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "?"))
        try:
            rejects = strict_reject_nodes(item.get("parameters"))
        except Exception:  # noqa: BLE001 —— 诊断永不因单个 schema 中断
            rejects = {"bare": [name], "keyword": [], "other": []}
        if rejects["bare"] or rejects["keyword"] or rejects["other"]:
            violating_tools.append(name)
            for bucket in ("bare", "keyword", "other"):
                for node in rejects[bucket]:
                    cls = strict_class(node) if bucket == "other" else bucket
                    node_classes[cls] = node_classes.get(cls, 0) + 1
    clean = total - len(violating_tools)
    return {
        "total": total,
        "clean": clean,
        "violating": len(violating_tools),
        "strict_ratio": (clean / total) if total else 0.0,
        "node_classes": dict(sorted(node_classes.items())),
        "violating_tools": sorted(violating_tools),
    }


def classify_bucket(rejects: dict[str, list[str]]) -> str:
    """违规工具的 bucket 归类（strict-tool-manifest 用，ADR-0325）。

    优先级 keyword > bare > typed_non_strict（多类并存时取最「上游拒绝」
    的类）：keyword = v1.5.2 既有不支持 keyword（需 schema 重排才可修）；
    bare = #12049 增量裸节点（type 注解可修，应趋零）；typed_non_strict =
    文档化的真实开放语义（开放字典 / 结构化联合等 other 桶，C20 纪律禁止
    删约束硬凑）。
    """
    if rejects["keyword"]:
        return "keyword"
    if rejects["bare"]:
        return "bare"
    return "typed_non_strict"


# ── GOAL-20261206-P5 WP2（ADR-0332）：变换安全门 ─────────────────────────────
#
# vendor ``makeStrictJsonSchema``（v1.8.0 constrained-sampling.ts）对每个
# ``type === "object"``（**字面量单值**）且无 ``properties`` 的节点无条件
# ``required = propertyNames([]) + additionalProperties = false``（L97/L127-
# 128）—— 裸 ``{"type":"object"}`` 节点被闭合为 wire 面只接受 ``{}``
# （ADR-0328 review P0/D6）。``type`` 为**数组**的节点（``["object","null"]``
# 等单节点投影）不命中对象闸（``isObjectSchema`` 仅匹配字面量），原样透传
# —— 变换安全。本谓词只**收集**闭合暴露面、不移植变换（与
# :func:`strict_reject_nodes` 同纪律），供 manifest 的 ``strict_upload``
# 门与 pi_doctor 暴露面披露使用：``strict_clean ∧ 变换安全`` 才允许 opt-in
# constrainedSampling（vendor 通道开启 supportsStrictMode 后被变换的唯一
# 集合），strict_ratio 卫生度量语义不变（D6/D7 裁定）。


def _collect_transform_unsafe(schema: object, path: str, out: list[str]) -> None:
    here = path or "<root>"
    if isinstance(schema, bool) or not isinstance(schema, dict):
        return
    if schema.get("type") == "object" and "properties" not in schema:
        out.append(here)
    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        for i, variant in enumerate(any_of):
            _collect_transform_unsafe(variant, f"{here}.anyOf[{i}]", out)
    items = schema.get("items")
    if isinstance(items, dict):
        _collect_transform_unsafe(items, f"{here}.items", out)
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for name, sub in properties.items():
            _collect_transform_unsafe(sub, f"{here}.properties.{name}", out)
    additional = schema.get("additionalProperties")
    if isinstance(additional, dict):
        _collect_transform_unsafe(additional, f"{here}.additionalProperties", out)
    for key in ("oneOf", "allOf", "prefixItems"):
        branches = schema.get(key)
        if isinstance(branches, list):
            for i, sub in enumerate(branches):
                _collect_transform_unsafe(sub, f"{here}.{key}[{i}]", out)
    for key in ("$defs", "definitions"):
        defs = schema.get(key)
        if isinstance(defs, dict):
            for name, sub in defs.items():
                _collect_transform_unsafe(sub, f"{here}.{key}.{name}", out)


def transform_unsafe_nodes(schema: object, path: str = "") -> list[str]:
    """裸 object 节点（闭合暴露面）的节点路径列表；变换安全 → 空列表。"""
    out: list[str] = []
    _collect_transform_unsafe(schema, path, out)
    return out


def strict_upload_eligibility(tools: list[dict[str, Any]]) -> dict[str, Any]:
    """对谓词全净工具集合做变换安全二分（``strict_upload`` 门的活体口径）。

    返回 ``{"eligible": sorted names, "optout_transform_unsafe": sorted names,
    "unsafe_nodes": {tool: [node paths]}}``。谓词违规工具不在集合内（它们
    strict 解析即失败、不经变换 —— resolveJsonSchemaStrictSampling 抛错路径，
    无闭合风险）。
    """
    eligible: list[str] = []
    optout: list[str] = []
    unsafe_nodes: dict[str, list[str]] = {}
    for item in tools:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "?"))
        try:
            rejects = strict_reject_nodes(item.get("parameters"))
        except Exception:  # noqa: BLE001 —— 与 scan_surface_strict 同口径
            rejects = {"bare": [name], "keyword": [], "other": []}
        if rejects["bare"] or rejects["keyword"] or rejects["other"]:
            continue
        try:
            nodes = transform_unsafe_nodes(item.get("parameters"))
        except Exception:  # noqa: BLE001 —— 单工具损坏按不安全处理（保守）
            nodes = ["<root>"]
        if nodes:
            optout.append(name)
            unsafe_nodes[name] = nodes
        else:
            eligible.append(name)
    return {
        "eligible": sorted(eligible),
        "optout_transform_unsafe": sorted(optout),
        "unsafe_nodes": unsafe_nodes,
    }


def build_strict_tool_manifest() -> dict[str, dict[str, Any]]:
    """逐工具 strict 判定表（``strict-tool-manifest.json`` 的内存形态）。

    数据源与 pi_doctor surface 域同源：live registry →
    ``pi_surface_for_spawn`` → dump tools[]，逐工具跑完整谓词。返回
    ``{tool_name: {"strict_clean": bool, "bucket": str,
    "strict_upload": bool}}``，按工具名排序。**不含** ``webgis_execute``
    （扩展自注册，不在 dump tools[]；其 schema 的 ``arguments`` 为开放
    对象，本就不参与 opt-in）。

    ``strict_upload``（GOAL-20261206-P5 WP2，ADR-0332）= ``strict_clean ∧
    变换安全``（无裸 ``{"type":"object"}`` 节点）—— 扩展侧 opt-in
    constrainedSampling 的唯一依据：vendor 通道 ``supportsStrictMode`` 开启
    后，opt-in 工具会被 ``makeStrictJsonSchema`` **变换**（裸 object 闭合为
    只接受 ``{}``），不安全者必须留在 opt-in 之外（D6/P0 的结构性清偿）。
    ``strict_clean`` 语义不变（上游拒绝谓词卫生度量，strict_ratio 分子）。
    扩展侧消费 ``strict_upload``；旧 manifest（无该键）→ 全部不 opt-in
    （安全方向），pi_doctor ratio 会如实报漂移。

    重依赖 import 全部延迟到函数体内（本模块顶层保持零 app 依赖，测试
    与 pi_doctor 可只 import 谓词本体）。
    """
    from app.services.chat.pi_native_surface import pi_surface_for_spawn
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    registry = ToolRegistry()
    init_tools(registry)
    surface = pi_surface_for_spawn(registry)
    tools = [t for t in surface.get("tools", []) if isinstance(t, dict)]
    eligibility = strict_upload_eligibility(tools)
    eligible = set(eligibility["eligible"])
    manifest: dict[str, dict[str, Any]] = {}
    for item in tools:
        name = str(item.get("name", "?"))
        try:
            rejects = strict_reject_nodes(item.get("parameters"))
        except Exception:  # noqa: BLE001 —— 与 scan_surface_strict 同口径
            rejects = {"bare": [name], "keyword": [], "other": []}
        violating = bool(rejects["bare"] or rejects["keyword"] or rejects["other"])
        clean = not violating
        manifest[name] = {
            "strict_clean": clean,
            "bucket": "clean" if clean else classify_bucket(rejects),
            "strict_upload": bool(clean and name in eligible),
        }
    return {name: manifest[name] for name in sorted(manifest)}


def dump_strict_tool_manifest(path: str | Path) -> int:
    """把 manifest 写盘（仓库内生成文件，确定性输出：排序键 + 缩进 2 +
    结尾换行，无时间戳）。返回 0；重依赖缺失/registry 失败时抛出（生成
    命令必须真实可复现，静默空表会毁掉一致性测试的防御意义）。"""
    manifest = build_strict_tool_manifest()
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    sys.stderr.write(
        f"[pi_strict_hygiene] manifest: {len(manifest)} tools -> {out}\n"
    )
    clean = sum(1 for v in manifest.values() if v["strict_clean"])
    upload = sum(1 for v in manifest.values() if v.get("strict_upload") is True)
    sys.stderr.write(
        f"[pi_strict_hygiene] strict_clean={clean}/{len(manifest)} "
        f"({clean / len(manifest) * 100:.1f}%)\n"
        if manifest
        else "[pi_strict_hygiene] manifest is empty\n"
    )
    if manifest:
        sys.stderr.write(
            f"[pi_strict_hygiene] strict_upload={upload}/{len(manifest)} "
            f"(clean ∧ transform-safe; optout_transform_unsafe={clean - upload})\n"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.services.chat.pi_strict_hygiene",
        description=(
            "Strict 拒绝谓词宿主侧移植的生成命令：导出扩展侧 opt-in 所用的 "
            "strict-tool-manifest.json（ADR-0325）。"
        ),
    )
    parser.add_argument(
        "--dump-manifest",
        metavar="PATH",
        help="把逐工具 strict 判定表写到 PATH（仓库内生成文件）",
    )
    args = parser.parse_args(argv)
    if not args.dump_manifest:
        parser.error("nothing to do: pass --dump-manifest PATH")
    return dump_strict_tool_manifest(args.dump_manifest)


if __name__ == "__main__":
    sys.exit(main())
