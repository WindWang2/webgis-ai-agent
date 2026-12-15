"""#678 guardrail: tier-1 bound, chinese domain activation, schema token bound (flip-red)."""
import json

from app.tools.registry import ToolRegistry
from app.tools import init_tools
from app.services.tool_catalog import ToolCatalog


def _prod_registry():
    r = ToolRegistry()
    init_tools(r)
    return r


def test_tier1_count_bounded():
    """护栏：生产注册表 tier-1 数量必须 ≤40。新增工具默认 tier=2，tier-1 需要论证 (#678)。"""
    r = _prod_registry()
    metas = r.all_metadata()
    tier1 = [k for k, v in metas.items() if int(v.get("tier", 1)) == 1]
    assert len(tier1) <= 40, (
        f"tier-1 工具数量 {len(tier1)} 超过上限 40，"
        f"新工具默认 tier=2，tier-1 需要论证 (#678)。tier-1: {sorted(tier1)}"
    )


def test_chinese_domain_has_expected_count():
    """chinese 域应门控 15 工具（11 chinese_maps + 本地行政/乡镇 + transform_coordinates）。"""
    r = _prod_registry()
    metas = r.all_metadata()
    chinese_tools = [k for k, v in metas.items() if "chinese" in v.get("domains", [])]
    assert len(chinese_tools) >= 14, (
        f"chinese 域门控工具数 {len(chinese_tools)} 少于预期 14，实际: {sorted(chinese_tools)}"
    )


def test_chinese_activation_for_city_query():
    """典型中文城市名查询（含‘成都’不含‘市’）必须激活 chinese 域并注入 search_poi 等。"""
    r = _prod_registry()
    catalog = ToolCatalog(r, sticky_ttl=0)
    # 不含“市”的城市名查询，之前关键词表漏命中（仅“市”单字触发）
    schemas = catalog.select_schemas("成都的小学分布", session_id="test-city")
    names = {s["function"]["name"] for s in schemas}
    # 至少应包含 chinese 域的核心 POI/地理编码工具
    for required in ("search_poi", "geocode_cn", "search_poi_around"):
        assert required in names, (
            f"中文查询‘成都的小学分布’未激活 chinese 域工具 {required}，"
            f"当前注入: {sorted(names)}，domains 检测: {ToolCatalog.detect_domains('成都的小学分布')}"
        )


def test_schema_count_and_token_bound_for_typical_query():
    """典型查询一轮注入的 schema 数量与 token 量级有界（tier-1 + 少量 domain）。"""
    r = _prod_registry()
    catalog = ToolCatalog(r, sticky_ttl=0)
    # 空/通用问候：仅 tier-1
    schemas = catalog.select_schemas("你好", session_id="s-typical")
    # 数量有界：tier-1 ≤40 + 粘性 0，所以总数应 ≤40
    assert len(schemas) <= 40, f"通用查询 schema 数 {len(schemas)} 超过 40"
    # token 量级：按 250-350 tokens/工具 估算，40 工具约 10k-14k tokens，设上限 15000
    total_chars = sum(len(json.dumps(s, ensure_ascii=False)) for s in schemas)
    est_tokens = total_chars / 4.0  # ~4 chars per token
    assert est_tokens <= 15000, f"通用查询预估 tokens {est_tokens:.0f} 超过 15000 (chars={total_chars})"
    # 中文+多域查询：chinese+osm+raster+statistics 最多叠加，但仍有界（≤100）
    # tier1 40 + chinese 15 + osm 7 + raster 15 + statistics 18 ≈ 95
    schemas2 = catalog.select_schemas("成都市的医院 NDVI 分布并算下热点", session_id="s-multi")
    assert len(schemas2) <= 100, f"多域查询 schema 数 {len(schemas2)} 超过 100"
    total_chars2 = sum(len(json.dumps(s, ensure_ascii=False)) for s in schemas2)
    est_tokens2 = total_chars2 / 4.0
    assert est_tokens2 <= 35000, f"多域查询预估 tokens {est_tokens2:.0f} 超过 35000"


def test_dataset_domain_activatable_for_data_queries():
    """#678 复核补丁：dataset 域（data_fabric/upload 9 工具）从 tier-1 降级后，
    DOMAIN_KEYWORDS 必须含 dataset 激活词——否则降级即永久不可见（可达性回归）。

    2026-12-12 随动：dataset 域此后扩容至 120+ 工具（data_join/data_fusion/
    coordop/query_view/field_contract…），#981 tier-2 字节预算按「webgis_ 前门
    优先」填充 —— 早期 6 个核心接入工具不再保证进首轮投影（显式点名仍可达：
    query_terms 命中排最前）。可达性契约按注册表元数据钉整域交集：数据查询
    必须注入至少一个 dataset 域工具；原 6 核心工具必须仍在注册表（产品面
    未删除）。
    """
    r = _prod_registry()
    catalog = ToolCatalog(r, sticky_ttl=0)
    metas = r.all_metadata()
    core = {
        "connect_data_source", "query_dataset", "list_uploaded_data",
        "describe_dataset", "materialize_dataset", "get_upload_info",
    }
    missing = core - set(metas)
    assert not missing, f"dataset 核心接入工具从注册表消失: {sorted(missing)}"
    dataset_tools = {k for k, v in metas.items() if "dataset" in v.get("domains", [])}
    assert dataset_tools, "dataset 域无工具（域词表/标注断裂）"
    for q in ("连接上传的数据集做分析", "查询数据源里的表"):
        names = {s["function"]["name"] for s in catalog.select_schemas(q, session_id="t-ds")}
        hit = names & dataset_tools
        assert hit, f"数据查询 {q!r} 未激活任何 dataset 工具，当前注入 {len(names)} 个 schema"
