"""Pi native GIS surface: live schemas + resolveCall kinds."""
from pathlib import Path

import pytest

from app.services.chat.pi_native_surface import (
    EXECUTE_PROXY_NAME,
    NATIVE_TOOL_NAMES,
    STATUS_TOOL,
    native_tools_for_pi,
    resolve_pi_tool_call,
    write_native_tools_file,
)


def test_status_extra_keys_reject():
    resolved = resolve_pi_tool_call(
        STATUS_TOOL,
        {"city": "成都市", "topic": "小学分布", "scope": "全市"},
    )
    assert resolved.kind == "reject"
    assert "city" in resolved.error


def test_empty_status_is_native():
    resolved = resolve_pi_tool_call(STATUS_TOOL, {})
    assert resolved.kind == "native"
    assert resolved.name == STATUS_TOOL


def test_execute_wrapping_intent_rejects():
    resolved = resolve_pi_tool_call(
        EXECUTE_PROXY_NAME,
        {"toolName": "webgis_map_intent", "arguments": {"query": "成都市小学分布情况"}},
    )
    assert resolved.kind == "reject"
    assert "webgis_map_intent" in resolved.error


def test_execute_heatmap_unwraps():
    resolved = resolve_pi_tool_call(
        EXECUTE_PROXY_NAME,
        {"toolName": "heatmap_data", "arguments": {"render_type": "native"}},
    )
    assert resolved.kind == "execute"
    assert resolved.name == "heatmap_data"
    assert resolved.arguments["render_type"] == "native"


def test_unknown_bare_name_rejects_on_model_surface():
    resolved = resolve_pi_tool_call(
        "heatmap_data", {}, allow_passthrough=False,
    )
    assert resolved.kind == "reject"


def test_unknown_bare_name_rejects_by_default():
    resolved = resolve_pi_tool_call("heatmap_data", {})
    assert resolved.kind == "reject"
    assert "list_available_tools" in resolved.error
    assert "webgis_execute" in resolved.error


def test_unknown_bare_name_passthrough_is_explicit_opt_in():
    resolved = resolve_pi_tool_call(
        "pi_test_echo", {"msg": "x"}, allow_passthrough=True,
    )
    assert resolved.kind == "passthrough"
    assert resolved.name == "pi_test_echo"


def test_status_null_valued_extra_keys_reject():
    """Key-sensitive fail-closed: `{"city": null}` is still a hallucination."""
    resolved = resolve_pi_tool_call(STATUS_TOOL, {"city": None, "topic": ""})
    assert resolved.kind == "reject"
    assert "city" in resolved.error
    assert "topic" in resolved.error


def test_native_dump_uses_live_registry_schemas():
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    registry = ToolRegistry()
    init_tools(registry)
    dumped = {item["name"]: item for item in native_tools_for_pi(registry)}
    assert set(dumped) == set(NATIVE_TOOL_NAMES)

    status = dumped[STATUS_TOOL]["parameters"]
    assert status["properties"] == {} or "city" not in status["properties"]
    assert status.get("additionalProperties") is False

    intent = dumped["webgis_map_intent"]["parameters"]
    assert "query" in intent["properties"]
    assert "query" in intent.get("required", [])
    assert "session_id" not in intent["properties"]


def test_write_native_tools_file(tmp_path: Path):
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    registry = ToolRegistry()
    init_tools(registry)
    path = write_native_tools_file(registry, tmp_path / "native-tools.json")
    text = path.read_text(encoding="utf-8")
    for name in NATIVE_TOOL_NAMES:
        assert name in text


def test_native_dump_raises_on_missing_registry_name():
    """A native name absent from the registry must fail the dump, not
    silently stub an empty schema (spec story 35: live registry only)."""
    class _PartialRegistry:
        def get_schemas_subset(self, names):
            return []  # nothing registered — every native name is missing

    with pytest.raises(ValueError, match="missing from live registry"):
        native_tools_for_pi(_PartialRegistry())


def test_status_session_id_is_not_an_extra():
    """The sole passthrough key: an extension-injected session_id keeps a
    status call legal — a regression dropping the exemption would reject the
    extension's real callbacks."""
    resolved = resolve_pi_tool_call(STATUS_TOOL, {"session_id": "sess-1"})
    assert resolved.kind == "native"
    assert resolved.name == STATUS_TOOL


def test_execute_missing_tool_name_rejects():
    assert resolve_pi_tool_call(EXECUTE_PROXY_NAME, {}).kind == "reject"
    assert resolve_pi_tool_call(EXECUTE_PROXY_NAME, {"toolName": ""}).kind == "reject"


# ── WP3 schema 严格模式卫生（上游 #12049/#12067）───────────────────────────
#
# 事实（上游源码核实，vendor/pi v1.6.0 packages/ai/src/api/constrained-sampling.ts
# 的 makeJsonSchemaNodeStrict / resolveJsonSchemaStrictSampling）：
#   * **#12049 增量谓词（v1.6.0 新增）**：节点无 `type` 且无 `anyOf` 且无
#     `enum` → 抛错 → 该工具静默降级为非 strict 发送。上游注释明示：裸
#     `enum` 算 typed，裸 `const` **不算**。
#   * **v1.5.2 既有谓词（非本轮增量）**：UNSUPPORTED_STRICT_SCHEMA_KEYS 全量
#     16 键（$ref/$defs/definitions/allOf/oneOf/patternProperties/
#     dependentSchemas/dependencies/unevaluatedProperties/propertyNames/
#     contains/prefixItems/not/if/then/else）；布尔子 schema；空/非数组
#     anyOf；anyOf 结构化变体（type object/array 或带 properties/items）；
#     tuple items（数组）；properties 无 object type；对象节点
#     additionalProperties ≠ false；required 非字符串数组或含未知键。
#     这些工具在 v1.5.2 就已是非 strict，与迁移无关。
#   * **#12067**：Anthropic 非 strict schema 现在显式执行额外参数禁令
#     （dump 已投影 additionalProperties:false，本面满足）。
#
# **接入条件（review 收紧口径，关键事实）**：vendor `registerTool` 的
# `constrainedSampling` 字段可选，未设 = 线上 `strict:false`
# （resolveJsonSchemaStrictSampling 对无 config 的工具返回 undefined →
# `strict: strict ?? false`）。本仓扩展 app/extensions/webgis-tools/index.mjs
# **未设**该字段 → GIS 工具当前全部以非 strict 发送，上述所有拒绝路径
# **尚未被触发**。本车道是「预接入卫生」+ 存量债披露，不是现存缺陷的
# 修复声称；一旦某工具 opt-in `strict:"prefer"`，披露总数即真实 fallout
# 门禁清单（P5 WP2 基线实测 299/668 工具，注解波次后见 pi_doctor
# `strict_ratio` 与 DECISIONS.md 逐桶 fallout）。
#
# 车道做两件事：
#   1. front-door（native 7，常驻声明面）硬闸（完整谓词三桶 + typed_non_
#      strict 精确白名单，P5 WP2 起无 xfail）—— 全部 7 工具 bare/keyword
#      恒空；5 个全净工具 other 桶也恒空；白名单内（query_local_poi 的
#      polygon 混合深度坐标 union、webgis_component_update 的 5 个开放
#      字典参数）violating path 与类都必须落在文档化集合内 —— 任何新增
#      违规直接翻红（比整刀 xfail 更强的门禁）；
#   2. 长尾披露 —— 全量扫描 v4 spawn dump，按拒绝类分桶输出工具清单与计数
#      （不锁死精确数字，任何 schema 改动不误伤；披露可见即可）。

#: v1.6.0 #12049 增量谓词的「自愈键」与 v1.5.2 既有 keyword 全集：谓词本体
#: 已上移 :mod:`app.services.chat.pi_strict_hygiene`（pi_doctor strict_ratio
#: 与本闸共享同一实现，防漂移）；此处薄再导出保持既有引用形态。
from app.services.chat.pi_strict_hygiene import (  # noqa: E402
    strict_class as _strict_class,
    strict_reject_nodes as _strict_reject_nodes,
)


def _spawn_dump() -> tuple[dict, dict]:
    """生产 dump 生成入口（与 pi_doctor surface 域同一函数）：registry →
    ``pi_surface_for_spawn`` → v4 spawn dump（注册超集 + 执行 proxy）。

    返回 ``(tools_by_name, surface)``：``webgis_execute`` 不是 tools[] 条目
    （扩展自注册），只以顶层 ``execute_proxy`` 名字出现在 dump 里。"""
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry
    from app.services.chat.pi_native_surface import pi_surface_for_spawn

    registry = ToolRegistry()
    init_tools(registry)
    surface = pi_surface_for_spawn(registry)
    assert surface.get("version", 0) >= 3, "hygiene lane pins the v3/v4 dump"
    return {item["name"]: item for item in surface["tools"]}, surface


#: typed_non_strict 前门白名单（P5 WP2，goal 纪律：禁止删约束换 strict）。
#: 每项 = (允许的 violating 路径子串, 允许的类集合, 语义原因)。
#: 白名单外 violations（含 bare/keyword 任何命中）一律翻红。
_TYPED_NON_STRICT_FRONTDOOR_ALLOWANCE = {
    "query_local_poi": (
        ("properties.polygon",),
        ("structured_union", "additional_properties_not_false"),
        "polygon 混合深度坐标 union（str/GeoJSON dict/4数bbox/裸环/嵌套环 "
        "5 路三栖）：items 逐元素独立校验无法等价投影（会放宽接受面如 "
        "[1,[2]]），删约束换 strict 为 C20 纪律禁止；bbox/subtype 已用 "
        "WithJsonSchema 等价投影为单节点 type 数组（strict-clean）",
    ),
    "webgis_component_update": (
        ("properties.placement", "properties.style", "properties.options",
         "properties.chart", "properties.stats"),
        ("structured_union", "additional_properties_not_false"),
        "5 个自由对象参数（placement/style/options/chart/stats）：组件样式"
        "合并的开放字典语义必需，收窄成闭集 properties 会改组件数据面",
    ),
}


def test_native_frontdoor_schemas_are_openai_strict_clean():
    """front-door（native 7，每个会话常驻声明面）schema strict 卫生硬闸
    （P5 WP2 起**无 xfail**，不依赖扩展侧开关 —— 纯宿主侧 schema 判定）：

    - 全部 7 工具：#12049 裸节点桶与 v1.5.2 既有 keyword 桶**恒空**；
    - 白名单外的 5 个工具：其余既有拒绝类（other 桶）也必须为空；
    - 白名单内（``_TYPED_NON_STRICT_FRONTDOOR_ALLOWANCE``，typed_non_strict
      真实语义）：other 桶 violating 路径 ⊆ 文档化参数集合、类 ⊆ 文档化
      集合 —— 任何漂移（新增违规/挪位/换类）直接翻红。

    否则这些工具一旦 opt-in strict 即静默降级（#12049），Anthropic 侧还
    叠加 #12067 的额外参数禁令。当前接入条件下（扩展未设 constrainedSampling
    → 线上 strict:false）本闸是预接入卫生，非现存缺陷修复声称；扩展侧
    opt-in 是 #2344 合并后的后续 PR（矩阵 C20「后续」段）。

    webgis_execute（proxy）不在 dump tools[]（扩展自注册，schema 静态且已
    全 type 化）——其声明面契约由 vendor contract 车道钉住；这里核对
    ``execute_proxy`` 字段仍在（proxy front door 不丢）。
    """
    dumped, surface = _spawn_dump()
    assert surface.get("execute_proxy") == EXECUTE_PROXY_NAME
    missing = set(NATIVE_TOOL_NAMES) - set(dumped)
    assert not missing, f"front-door tools absent from spawn dump: {sorted(missing)}"
    findings: dict[str, dict[str, list[str]]] = {}
    for name in sorted(NATIVE_TOOL_NAMES):
        rejects = _strict_reject_nodes(dumped[name].get("parameters"))
        assert not rejects["bare"], (
            f"{name} has #12049 bare nodes on the front door: {rejects['bare']}"
        )
        assert not rejects["keyword"], (
            f"{name} has legacy unsupported-keyword nodes: {rejects['keyword']}"
        )
        if name in _TYPED_NON_STRICT_FRONTDOOR_ALLOWANCE:
            paths, classes, _reason = _TYPED_NON_STRICT_FRONTDOOR_ALLOWANCE[name]
            stray = [n for n in rejects["other"]
                     if not any(p in n for p in paths)]
            assert not stray, (
                f"{name} typed_non_strict violations outside the documented "
                f"paths {paths}: {stray}"
            )
            off_class = [n for n in rejects["other"]
                         if _strict_class(n) not in classes]
            assert not off_class, (
                f"{name} typed_non_strict violations outside the documented "
                f"classes {classes}: {off_class}"
            )
        else:
            assert not rejects["other"], (
                f"{name} (not in the typed_non_strict allowance) gained "
                f"strict-hostile nodes: {rejects['other']}"
            )
        if rejects["bare"] or rejects["keyword"] or rejects["other"]:
            findings[name] = rejects
    # 白名单恰好覆盖两个工具，其余 5 个全净 —— 披露可读。
    assert set(findings) == set(_TYPED_NON_STRICT_FRONTDOOR_ALLOWANCE), (
        f"front-door strict findings drifted from the allowance set: {findings}"
    )


def test_strict_hygiene_longtail_disclosure(capsys):
    """全量 v4 dump 扫描：按上游完整拒绝谓词分桶披露（#12049 增量裸节点 /
    v1.5.2 既有 keyword / 其余既有拒绝类）的工具清单与计数。

    长尾规模随注解波次推进（P5 WP2 基线 299/668；波次后看 pi_doctor
    `strict_ratio` 与 DECISIONS.md 逐桶 fallout）。本测试不锁精确数字
    （schema 任何改动都不该误伤），只锁扫描器行为与披露可见性。披露总数
    即某工具 opt-in ``strict:"prefer"`` 后的真实 fallout 门禁清单。
    """
    dumped, _surface = _spawn_dump()
    per_tool: dict[str, dict[str, list[str]]] = {}
    for name, tool in dumped.items():
        rejects = _strict_reject_nodes(tool.get("parameters"))
        if rejects["bare"] or rejects["keyword"] or rejects["other"]:
            per_tool[name] = rejects
    total_bare = sum(len(v["bare"]) for v in per_tool.values())
    total_keyword = sum(len(v["keyword"]) for v in per_tool.values())
    total_other = sum(len(v["other"]) for v in per_tool.values())
    # 扫描器自证：确实扫了全量面，且披露可读（stdout 有工具清单头）。
    assert len(dumped) > 400, f"spawn dump unexpectedly small: {len(dumped)}"
    assert "query_local_poi" in per_tool, (
        "documented typed_non_strict violation (polygon mixed-depth union) "
        "vanished — if the annotation was narrowed, update the front-door "
        "allowance table too"
    )
    # ADR-0335 WP2 修订（master 既有红清偿）：活体面在注解波次 + items 位
    # 单元素 type 数组投影后 **合法地** 归零了 #12049 裸节点桶（上一波已把
    # strict_ratio 推到 94.8%，残余 35 全为 keyword/typed_non_strict）——
    # 「面内仍有裸节点」的旧自证前提不再成立。扫描器活性改用**合成裸 schema
    # **直接钉（谓词对无 type/anyOf/enum 节点必须报 bare），不再依赖表面
    # 内容恰好含某类违规（那会随每次合法注解/投影波次翻红）。
    assert _strict_reject_nodes({"properties": {"x": {}}})["bare"], (
        "scanner lost its #12049 delta predicate (type/anyOf/enum) — "
        "synthetic bare node must be reported as bare"
    )
    other_classes: dict[str, int] = {}
    for rejects in per_tool.values():
        for node in rejects["other"]:
            cls = node.rsplit("[", 1)[-1].rstrip("]").split(":", 1)[0]
            other_classes[cls] = other_classes.get(cls, 0) + 1
    print(f"\n[strict-hygiene] violating tools: {len(per_tool)}/{len(dumped)}; "
          f"#12049 bare nodes: {total_bare}; legacy keyword nodes: {total_keyword}; "
          f"other legacy classes: {total_other} {dict(sorted(other_classes.items()))}")
    print("[strict-hygiene] tools:", ", ".join(sorted(per_tool)[:40]),
          "..." if len(per_tool) > 40 else "")
    captured = capsys.readouterr().out
    assert "violating tools" in captured
    assert "#12049 bare nodes" in captured
    assert "other legacy classes" in captured
