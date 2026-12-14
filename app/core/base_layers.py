"""可用底图供应商目录 (后端 LLM 感知端)。

G3D01 起，本模块**派生自** ``app/lib/cartography/basemap_profiles.py``
的 typed 治理目录（单一事实源）：name/keywords/license/attribution 漂移
由 ``tests/cartography/test_basemap_profile_projection.py`` 与前端
``basemap-profiles.contract.test.ts`` 双侧契约锁拦截，不再手工同步。
前端 ``frontend/lib/providers.ts`` 仍是渲染端真相（env 门控逻辑在手写端），
两侧一致性同样由契约测试保证。
"""
# ADR-0216 分层：画像 kernel 契约在 app/contracts（app.core 禁依赖 app.lib）。
from typing import Iterable, Optional

from app.contracts.basemap_profiles import (
    BASEMAP_PROVIDER_PROFILES,
    BaseLayerInfo as BaseLayerInfo,
    iter_llm_catalog,
)


# 派生自 basemap_profiles.BASEMAP_PROVIDER_PROFILES（llm_visible 过滤）。
# 本目录 = LLM 可提议的底图全集；前端按 env/部署 profile 决定渲染注册。
BASE_LAYER_CATALOG: list[BaseLayerInfo] = iter_llm_catalog()


def get_base_layer_names() -> list[str]:
    return [b["name"] for b in BASE_LAYER_CATALOG]


def _providers_by_id() -> dict[str, str]:
    """providerId → canonical name（id 与前端 TILE_PROVIDERS.id 对齐）。

    注意（review R2 P2-2）：本映射**不过滤** llm_visible（local-xyz 在册）——
    它服务于模板种子 providerId 解析（历史载荷可能携带 local-xyz）；前端
    未配置 env 时 switch_base_layer 会显式 target_not_found（诚实失败），
    与 BASE_LAYER_CATALOG 的 llm_visible 过滤刻意不对称。
    """
    return {p.provider_id: p.name for p in BASEMAP_PROVIDER_PROFILES}


# 模板种子里的 providerId 别名 → 规范名（种子词汇与前端 TILE_PROVIDERS.id 有出入：
# esri-imagery、osm-standard、gaode-satellite、open-topo、carto-voyager 等）
_SEED_PROVIDER_ALIASES: dict[str, str] = {
    "esri-imagery": "ESRI 影像",
    "osm-standard": "OSM 地图",
    "gaode-satellite": "高德影像",
    "gaode-vec": "高德矢量",
    "open-topo": "OpenTopoMap",
    "carto-voyager": "Carto 浅色",
    "carto-positron-labels": "Carto Positron 矢量",
}


def resolve_provider_id_to_name(provider_id: str) -> str | None:
    """模板 providerId → 前端 TILE_PROVIDERS 规范名（#557 断点 2）。

    apply_template 的 basemap 分支必须发出 frontend `base_layer_change` 期望的
    ``params.name``（TILE_PROVIDERS[].name），而不是模板载荷里的 providerId。
    解析顺序：精确 id 映射 → 种子别名 → 精确目录名/关键字；
    解析不出返回 None，交给调用方显式报错（绝不静默降级）。
    """
    pid = (provider_id or "").strip().lower()
    if not pid:
        return None
    by_id = _providers_by_id()
    if pid in by_id:
        return by_id[pid]
    if pid in _SEED_PROVIDER_ALIASES:
        return _SEED_PROVIDER_ALIASES[pid]

    for name in get_base_layer_names():
        if name.lower() == pid:
            return name
    for info in BASE_LAYER_CATALOG:
        if any(pid == keyword.lower() for keyword in info["keywords"]):
            return info["name"]
    return None


def format_base_layer_catalog(available: Optional[Iterable[str]] = None) -> str:
    """单行紧凑文本：把所有底图名以 / 分隔，关键字以括号附后。

    ``available`` 给出时只列前端**实际能渲染**的条目（名称仍取自本目录，
    前端上报的任意字符串不会被回显）；全部不在目录内则回落全量。
    """
    catalog = BASE_LAYER_CATALOG
    if available is not None:
        wanted = {str(name) for name in available}
        filtered = [b for b in BASE_LAYER_CATALOG if b["name"] in wanted]
        if filtered:
            catalog = filtered
    parts = []
    for b in catalog:
        kw = "/".join(b["keywords"][:3])  # 最多 3 个关键字够 LLM 匹配
        parts.append(f"{b['name']}({kw})")
    return " | ".join(parts)


# switch_base_layer 历史上硬编码的关键字兜底（优先级即列表顺序）。
_KEYWORD_FALLBACKS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("卫星", "影像", "satellite"), "ESRI 影像"),
    (("深色", "dark"), "Carto 深色"),
    (("地图", "osm", "street"), "OSM 地图"),
)


def _resolve_against(search_name: str, catalog: list[BaseLayerInfo]) -> Optional[str]:
    """在给定目录内按 精确 → 包含 → 关键字兜底 → 目录关键字 解析规范名。"""
    names = [b["name"] for b in catalog]
    # 1. 精确匹配
    for cname in names:
        if cname.lower() == search_name:
            return cname
    # 2. 模糊包含匹配
    for cname in names:
        c_low = cname.lower()
        if search_name in c_low or c_low in search_name:
            return cname
    # 3. 关键字兜底（目标必须仍在给定目录内；目标缺席时退而取同义关键字
    #    类别里的其它画像 —— 如无 ESRI 时的「高德影像」）
    for keywords, target in _KEYWORD_FALLBACKS:
        if not any(k in search_name for k in keywords):
            continue
        if target in names:
            return target
        for info in catalog:
            if any(
                any(k in str(kw).lower() for k in keywords)
                for kw in info["keywords"]
            ):
                return info["name"]
        return None
    # 4. 目录关键字兜底
    for info in catalog:
        if any(str(k).lower() in search_name for k in info["keywords"]):
            return info["name"]
    return None


def resolve_base_layer_name(
    name: str, available: Optional[Iterable[str]] = None
) -> Optional[str]:
    """把 Agent/用户给的底图名解析为规范名；解析不出返回 ``None``。

    ``available`` 是前端**实际能渲染**的规范名子集 —— 前端注册表受 env /
    部署 profile 门控（CARTO key、天地图 token、air_gapped），可能只是本目录
    的一部分。给出时**绝不返回子集之外的名字**：既有解析结果落在子集外
    （如无 Carto key 时的 "Carto 深色"）就退而在子集内按关键字重新解析，
    仍无则 ``None``。未给出（旧前端 / 测试）保持历史行为。
    """
    search_name = str(name).lower()
    if not search_name:
        return None
    resolved = _resolve_against(search_name, BASE_LAYER_CATALOG)
    if resolved is None or available is None:
        return resolved
    available_set = {str(item) for item in available}
    if resolved in available_set:
        return resolved
    return _resolve_against(
        search_name,
        [b for b in BASE_LAYER_CATALOG if b["name"] in available_set],
    )
