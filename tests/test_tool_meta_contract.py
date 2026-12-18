"""#556 contract: the domain vocabulary advertised by ``list_available_tools``
and the Pi extension's example tool names must match the LIVE registry.

Previously the ``ListAvailableToolsArgs.domain`` description was a hand-written
list claiming ``core`` / ``report`` domains that have ZERO tools in the
registry (dead end for the LLM) while omitting four real ones
(``temporal`` / ``data_fabric`` / ``spatial_catalog`` / ``dataset``), and the
Pi extension's ``webgis_execute`` parameter description cited example tool
names (``spatial_analyze`` / ``raster_ndvi``) that do not exist — following
them literally caused UNKNOWN_TOOL round trips.

The contract pinned here: every domain the tool advertises must return ≥1
tool, and every example name published by the Pi extension must resolve in
the live registry (mirror of the #438 name-integrity gate).
"""
import re

import pytest

from app.services.tool_dispatch_service import LEGACY_TOOL_NAME_MAP


@pytest.fixture(scope="module")
def registry():
    from app.tools import init_tools
    from app.tools.registry import ToolRegistry

    r = ToolRegistry()
    init_tools(r)
    return r


def _list_available_tools_schema(registry) -> dict:
    """Return the JSON schema of the list_available_tools tool."""
    for schema in registry.get_schemas():
        fn = schema.get("function", {})
        if fn.get("name") == "list_available_tools":
            return schema
    raise AssertionError("list_available_tools is not registered")


def _advertised_domains(registry) -> list[str]:
    """主动披露的合法域名集合。

    ADR-0339 WP4（L6，P5）：合法取值迁到 schema `enum` 权威携带（此前后
    描述里逐字重复同一份 / 分隔列表，~230 chars × 每轮恒发）。断言直接读
    enum（模型 structured-output 实际消费的机器面，比字符串解析更强），
    描述仅要求指向枚举表。
    """
    schema = _list_available_tools_schema(registry)
    domain_prop = (
        (schema.get("function", {}).get("parameters", {})
         .get("properties", {}).get("domain", {}))
    )
    desc = domain_prop.get("description", "")
    assert "枚举" in desc, f"domain description must reference the enum table: {desc!r}"
    vocab = list(domain_prop.get("enum") or [])
    assert vocab, "domain field lost its schema enum (audit4 #983 dead-end guard)"
    return vocab


def _registry_domains(registry) -> dict[str, int]:
    """domain -> number of tools carrying it (from the registry's own metadata)."""
    counts: dict[str, int] = {}
    for meta in registry.all_metadata().values():
        for d in meta.get("domains", []):
            counts[d] = counts.get(d, 0) + 1
    return counts


def test_list_available_tools_advertised_domains_all_have_tools(registry):
    counts = _registry_domains(registry)
    for domain in _advertised_domains(registry):
        assert counts.get(domain, 0) >= 1, (
            f"list_available_tools advertises domain {domain!r} which has no "
            "tools in the live registry — an LLM following the description "
            "hits a zero-result dead end"
        )


def test_list_available_tools_vocab_covers_real_domains(registry):
    """The live vocabulary must include the real high-value domains and must
    NOT claim ghost domains. #678 consolidated data_fabric/spatial_catalog
    into `dataset` and gave report/export tools the `report` domain — the
    pinned vocab follows the live registry (#556 contract stays drift-proof:
    advertised == real)."""
    advertised = set(_advertised_domains(registry))
    for real in ("temporal", "dataset", "raster", "network", "statistics",
                 "report", "chinese"):
        assert real in advertised, f"real domain {real!r} missing from the advertised vocab"
    assert "core" not in advertised
    # 已收敛的死域不得复活（#678：统一进 dataset）
    assert "data_fabric" not in advertised
    assert "spatial_catalog" not in advertised


@pytest.mark.asyncio
async def test_report_domain_query_truthful(registry):
    """list_available_tools('report') must return the true count — the
    #556 honesty contract holds in both regimes (0 tools or N tools)."""
    counts = _registry_domains(registry)
    result = await registry.dispatch(
        "list_available_tools", {"domain": "report"}, session_id="contract"
    )
    assert result["count"] == counts.get("report", 0), (
        f"list_available_tools('report') returned {result['count']} but the live "
        f"registry carries {counts.get('report', 0)} report-domain tools"
    )


@pytest.mark.asyncio
async def test_list_available_tools_discloses_pi_schema_activation_boundary(registry):
    """后端目录可见 ≠ Pi 本轮 schema 已激活。发现结果必须给出可执行
    恢复路径（tool_search 后再直调），否则模型会把已注册工具错误包进
    webgis_execute 或塞进 codemode。"""
    result = await registry.dispatch(
        "list_available_tools", {"domain": "dataset"}, session_id="contract"
    )
    activation = result.get("pi_activation")
    assert isinstance(activation, dict), "list_available_tools must disclose the Pi activation boundary"
    assert activation.get("catalog_visibility") == "backend_catalog_only"
    how = str(activation.get("how_to_activate") or "")
    assert "tool_search" in how
    assert "directly" in how or "直调" in how
    assert "webgis_execute" in how


def test_extension_example_names_exist(registry):
    """The Pi extension's webgis_execute toolName description examples must be
    real registry tool names (or legacy aliases the dispatch normalizes). The
    compiled runtime artifact (index.mjs) is checked — the extension ships from
    the .mjs (the index.ts dead copy was removed, ARCH-17)."""
    import pathlib

    ext_dir = pathlib.Path(__file__).resolve().parents[1] / "app" / "extensions" / "webgis-tools"
    # ARCH-17：死副本不复活 —— Pi 只加载 index.mjs（上面的 docstring 必须为真）。
    assert not (ext_dir / "index.ts").exists(), (
        "index.ts 死副本不应存在（Pi 只加载 index.mjs；本测试面只覆盖 .mjs）"
    )
    registered = set(registry.all_metadata().keys()) | set(
        LEGACY_TOOL_NAME_MAP.keys()
    )
    for artifact in ("index.mjs",):
        text = (ext_dir / artifact).read_text(encoding="utf-8")
        m = re.search(r"e\.g\.,\s*([^)\"]+)", text)
        assert m, f"could not find the toolName example list in {artifact}"
        examples = [x.strip() for x in m.group(1).split(",") if x.strip()]
        assert examples, f"no example tool names found in {artifact}"

        missing = [e for e in examples if e not in registered]
        assert not missing, (
            f"{artifact} advertises example tool names that do not resolve in "
            f"the live registry (UNKNOWN_TOOL round trips): {missing}"
        )


def test_extension_routes_distribution_before_status_pull():
    """Native GIS tools + execute tail. The snippet used to advertise
    webgis_cartography_status as the GIS example, so live turns stuffed
    city/topic/scope into that zero-arg verdict pull. The prompt must name
    the real first-turn tools and pin status to {}."""
    import pathlib

    text = (
        pathlib.Path(__file__).resolve().parents[1]
        / "app" / "extensions" / "webgis-tools" / "index.mjs"
    ).read_text(encoding="utf-8")
    assert "webgis_map_intent" in text
    assert "query_local_poi" in text
    assert "get_local_admin_boundary" in text
    assert "webgis_cartography_status {}" in text or "webgis_cartography_status', {})" in text
    assert "Never pass city" in text or "does not accept city" in text
    assert "--no-builtin-tools" not in text  # spawn flag lives in the RPC client
    assert "before_agent_start" in text
    assert "GeoAgent" in text
    assert "WEBGIS_NATIVE_TOOLS_PATH" in text