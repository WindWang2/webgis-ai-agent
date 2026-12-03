"""高德/百度/天地图工具包（M2 拆分自单文件 chinese_maps.py）。

公共入口：
- register_chinese_map_tools(registry) — 注册所有 LLM 工具
- geocode_cn / batch_geocode_cn — 跨 provider 地址→坐标 dispatcher

子模块：
- http.py     — _amap_get / _baidu_get / _tianditu_get + _has_provider + _fallback_order + _speed_mps
- amap.py     — Amap provider 实现
- baidu.py    — Baidu provider 实现
- tianditu.py — Tianditu provider 实现

为了让 register_chinese_map_tools 里现有的 `_dispatch = {"amap": _xxx_amap, ...}`
写法尽量少改，本 __init__.py 一次性把三个 provider 模块所有 _xxx 函数 import 进来。
"""
import asyncio
import logging
from typing import List, Literal

from app.tools.strict_schema_types import GeoJSONArg, OptNumListArg
from app.tools.registry import ToolRegistry, tool
from app.utils.coord_transform import (
    gcj02_to_wgs84,
)

# HTTP + provider 路由（_amap_get/_baidu_get/_tianditu_get 由各 provider 模块自行导入）
from app.tools.chinese_maps.http import (
    _FALLBACK_ERRORS,
    _has_provider,
    _VALID_PROVIDERS,
    with_fallback,
    stamp_fetched_at,
)

# ── Provider 缓存 TTL（#702：按能力族集中定义，不散落魔法数）─────────────
# 底图数据（地理编码/POI/行政区划）变化以天计 → 长缓存；
# 路线族受路况影响但结构稳定 → 短缓存；
# 实时态势（get_traffic_status）显式不缓存——实时语义，缓存即错误信息。
GEOCODE_CACHE_TTL_S = 3600
ROUTE_CACHE_TTL_S = 600

from app.lib.tool_cache import cached_tool

# 三个 provider 已全部深化为类（架构评审 F1）。每个类封装自己的端点、参数构造、
# 解包键和双向 CRS。_PROVIDERS 是唯一的派发入口；能力矩阵 = Protocol 成员关系 +
# 各 dispatch 点的 exclude= 集合（声明 tianditu 不支持的 route/input_tips/polygon）。
from app.tools.chinese_maps.amap import AmapProvider
from app.tools.chinese_maps.baidu import BaiduProvider
from app.tools.chinese_maps.tianditu import TiandituProvider

# Provider 单例。每个 Provider 接受注入的 get（默认走真实 tracked_provider_get）。
_AMAP = AmapProvider()
_BAIDU = BaiduProvider()
_TIANDITU = TiandituProvider()
_PROVIDERS = {"amap": _AMAP, "baidu": _BAIDU, "tianditu": _TIANDITU}

logger = logging.getLogger(__name__)


class ChineseMapsEngine:
    """Chinese Maps Deep Provider Engine with provider health tracking & automatic failover."""

    def __init__(self):
        self.providers = _PROVIDERS

    async def geocode(self, address: str, city: str = "", provider: str = "amap") -> dict:
        return await geocode_cn(address, city, provider)

    async def batch_geocode(self, addresses: list[str], provider: str = "amap", max_concurrency: int = 3) -> dict:
        return await batch_geocode_cn(addresses, provider, max_concurrency)

    async def reverse_geocode(self, location: list, provider: str = "amap") -> dict:
        if len(location) != 2:
            return {"error": "location 必须是 [经度, 纬度]"}
        if provider not in _VALID_PROVIDERS:
            return {"error": "provider 必须是 'amap', 'baidu' 或 'tianditu'"}
        _dispatch = {
            "amap": _AMAP.reverse_geocode, "baidu": _BAIDU.reverse_geocode,
            "tianditu": _TIANDITU.reverse_geocode,
        }
        return await with_fallback(
            provider,
            lambda p: _dispatch[p](location[0], location[1]),
            tool_name="reverse_geocode_cn",
        )

    async def route(self, origin: List[float], destination: List[float], mode: str = "driving", city: str = "", provider: str = "amap") -> dict:
        if len(origin) != 2 or len(destination) != 2:
            return {"error": "origin/destination 必须是 [经度, 纬度]"}
        if provider not in _VALID_PROVIDERS:
            return {"error": "provider 必须是 'amap' 或 'baidu'"}
        _dispatch = {"amap": _AMAP.route, "baidu": _BAIDU.route}
        return await with_fallback(
            provider,
            lambda p: _dispatch[p](origin, destination, mode, city),
            exclude={"tianditu"},
            no_key_msg="未配置高德或百度 API Key，路径规划需要 API Key",
            tool_name="plan_route",
        )

    async def search_poi(self, keyword: str, city: str = "", provider: str = "amap", limit: int = 20) -> dict:
        if provider not in _VALID_PROVIDERS:
            return {"error": f"provider 必须是 'amap', 'baidu' 或 'tianditu'，收到: {provider}"}
        _dispatch = {
            "amap": _AMAP.search_poi, "baidu": _BAIDU.search_poi, "tianditu": _TIANDITU.search_poi,
        }
        errors = []
        async def _call(p):
            try:
                return await _dispatch[p](keyword, city, limit)
            except _FALLBACK_ERRORS as e:
                errors.append(f"{p}: {e}")
                raise
        return await with_fallback(
            provider, _call,
            no_key_msg=(f"所有服务商均失败: {'; '.join(errors)}" if errors else "未配置任何地图 API Key"),
            tool_name="search_poi",
            city=city or None,
        )


chinese_maps_engine = ChineseMapsEngine()


# ── 在线回退路径的缓存包装（#702）─────────────────────────────────────────
# search_poi / search_poi_around / search_poi_polygon / get_admin_division /
# get_child_districts 带 local-first 分支：本地命中与否取决于服务器本地库
# 状态而非入参，整工具挂缓存会让「先在线、后装本地库」的部署拿到错误的
# 在线缓存（反之亦然）。因此只缓存在线回退路径——本地命中永不进缓存。

@cached_tool(ttl=GEOCODE_CACHE_TTL_S)
async def _search_poi_online(keyword: str, city: str, provider: str, limit: int) -> dict:
    _dispatch = {
        "amap": _AMAP.search_poi, "baidu": _BAIDU.search_poi, "tianditu": _TIANDITU.search_poi,
    }
    errors: list[str] = []

    async def _call(p):
        try:
            return await _dispatch[p](keyword, city, limit)
        except _FALLBACK_ERRORS as e:
            errors.append(f"{p}: {e}")
            raise

    return await with_fallback(
        provider, _call,
        no_key_msg=(f"所有服务商均失败: {'; '.join(errors)}" if errors else "未配置任何地图 API Key"),
        tool_name="search_poi",
        city=city or None,
    )


@cached_tool(ttl=GEOCODE_CACHE_TTL_S)
async def _search_poi_around_online(center: List[float], radius_m: int, keyword: str,
                                    types: str, provider: str, limit: int) -> dict:
    _dispatch = {
        "amap": _AMAP.search_poi_around,
        "baidu": _BAIDU.search_poi_around,
        "tianditu": _TIANDITU.search_poi_around,
    }
    return await with_fallback(
        provider,
        lambda p: _dispatch[p](center, radius_m, keyword, types, limit),
        tool_name="search_poi_around",
    )


@cached_tool(ttl=GEOCODE_CACHE_TTL_S)
async def _search_poi_polygon_online(target_poly: list, keyword: str,
                                     types: str, provider: str, limit: int) -> dict:
    _dispatch = {"amap": _AMAP.search_poi_polygon, "baidu": _BAIDU.search_poi_polygon}
    return await with_fallback(
        provider,
        lambda p: _dispatch[p](target_poly, keyword, types, limit),
        exclude={"tianditu"},
        no_key_msg="未配置高德或百度 API Key",
        tool_name="search_poi_polygon",
    )


@cached_tool(ttl=GEOCODE_CACHE_TTL_S)
async def _admin_division_online(keywords: str, child_level: int, extensions_all: bool) -> dict:
    result = await _TIANDITU.district_v2(keywords, child_level, extensions_all)
    return stamp_fetched_at(result, "tianditu")


@cached_tool(ttl=GEOCODE_CACHE_TTL_S)
async def _child_districts_online(keywords: str, return_geometry: str, provider: str) -> dict:
    """get_child_districts 的在线回退路径（原嵌套体原样搬移，语义不变）。"""
    if provider == "tianditu" or not _has_provider("amap"):
        # 天地图 V2 本身就支持返回下级，且支持 polygon
        result = await _TIANDITU.district_v2(keywords, child_level=1, return_polygon=(return_geometry == "polygon"))
        return stamp_fetched_at(result, "tianditu")

    # 高德方案：先获取下级名称列表，然后（如果是 polygon 模式）并发获取每个下级的边界
    params = {"keywords": keywords, "subdistrict": "1", "extensions": "base"}
    data = await _AMAP._get("/config/district", params)
    if "error" in data:
        return data

    districts = data.get("districts", [])
    if not districts:
        return {"error": f"未找到 '{keywords}' 的下级行政区"}

    sub_units = districts[0].get("districts", [])
    if not sub_units:
        return {"error": f"'{keywords}' 没有更细分的下级单位"}

    if return_geometry == "point":
        features = []
        for s in sub_units:
            loc = s.get("center", "").split(",")
            if len(loc) == 2:
                lng, lat = gcj02_to_wgs84(float(loc[0]), float(loc[1]))
                features.append({
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [lng, lat]},
                    "properties": {"name": s.get("name"), "adcode": s.get("adcode"), "level": s.get("level")}
                })
        return stamp_fetched_at(
            {"type": "FeatureCollection", "features": features, "count": len(features), "provider": "amap"},
            "amap",
        )

    # Polygon 模式：并发请求每个子级的边界
    import asyncio
    tasks = []
    task_names = []
    for s in sub_units:
        name = s.get("name")
        if name:
            task_names.append(name)
            tasks.append(_AMAP.district(name, level=s.get("level", "district"), return_geometry="polygon"))

    results = await asyncio.gather(*tasks, return_exceptions=True)
    all_features = []
    # P3：return_exceptions=True 曾让异常与 error dict 被静默丢弃——部分下级
    # 边界缺失时调用方只看到缩水的 count。显式披露失败项。
    failures: list[str] = []
    for name, r in zip(task_names, results):
        if isinstance(r, dict) and "features" in r:
            all_features.extend(r["features"])
        elif isinstance(r, dict):
            failures.append(f"{name}: {r.get('error') or r}")
        else:
            failures.append(f"{name}: {r}")

    payload = {
        "type": "FeatureCollection",
        "features": all_features,
        "count": len(all_features),
        "provider": "amap",
        "parent": keywords,
    }
    if failures:
        payload["errors"] = failures
        payload["missing_count"] = len(failures)
    return stamp_fetched_at(payload, "amap")


@cached_tool(ttl=GEOCODE_CACHE_TTL_S)
async def geocode_cn(address: str, city: str = "", provider: str = "amap") -> dict:
    if provider not in _VALID_PROVIDERS:
        return {"error": "provider 必须是 'amap', 'baidu' 或 'tianditu'"}

    _dispatch = {
        "amap": _AMAP.geocode, "baidu": _BAIDU.geocode, "tianditu": _TIANDITU.geocode,
    }
    return await with_fallback(
        provider,
        lambda p: _dispatch[p](address, city),
        tool_name="geocode_cn",
    )



async def batch_geocode_cn(
    addresses: list[str],
    provider: str = "amap",
    max_concurrency: int = 3,
) -> dict:
    if provider not in _VALID_PROVIDERS:
        return {"error": "provider 必须是 'amap', 'baidu' 或 'tianditu'"}
    if not addresses or len(addresses) > 100:
        return {"error": "地址列表长度必须在 1~100 之间"}
    if not _has_provider(provider):
        return {"error": f"未配置 {provider} API Key"}
    # #2156 P3：max_concurrency 未钳制时 0 → Semaphore(0) 全部协程永久阻塞
    # （工具挂死到注册表超时），负数直接 ValueError，超大值打穿 provider
    # QPS/熔断。钳到 1..10 并显式拒绝非法值。
    if not 1 <= int(max_concurrency) <= 10:
        return {"error": "max_concurrency 必须在 1~10 之间"}

    semaphore = asyncio.Semaphore(max_concurrency)

    async def _one(idx: int, addr: str) -> dict:
        # 不在这里 record_attempt/success/error —— 内层 _amap_get/_baidu_get/_tianditu_get
        # 已经做过熔断计数，重复打点会让 5 错熔断和速率窗口提前误触发。
        async with semaphore:
            try:
                result = await geocode_cn(addr, provider=provider)
                if "error" in result:
                    return {"index": idx, "status": "error", "address": addr, "error": str(result["error"])}
                return {"index": idx, "status": "ok", "address": addr, **result}
            except _FALLBACK_ERRORS as e:
                # 仅隔离瞬时 provider 失败（transport/timeout/parse，统一回退语义
                # #479）；自身代码 bug（KeyError/ValueError/TypeError）直接穿透。
                return {"index": idx, "status": "error", "address": addr, "error": str(e)}

    results = await asyncio.gather(*[_one(i, a) for i, a in enumerate(addresses)])

    ok = [r for r in results if r["status"] == "ok"]
    errs = [r for r in results if r["status"] != "ok"]
    return {"total": len(addresses), "success_count": len(ok), "error_count": len(errs),
            "results": ok, "errors": errs, "provider": provider}



def register_chinese_map_tools(registry: ToolRegistry):

    @tool(registry, tier=2, domains=["chinese"], name="search_poi",
           description=(
               "中国境内不要调用本工具，改用 query_local_osm。"
               "若仍被调用，境内只查本地 OSM，不会请求高德/百度。"
           ),
           param_descriptions={
               "keyword": "搜索关键词，如'小学'、'大学'、'医院'",
               "city": "城市名称，如'成都'、'成都市'（天地图需可解析为 adcode，否则显式失败）",
               "provider": "已忽略。中国境内固定本地 OSM。",
               "limit": "返回结果数量，默认20；本地 gd_poi 单次 ≤2000，在线单页 ≤25（无翻页，超限自动钳制；返回 count 为本页条数，total 为 provider 上报总命中数如有）",
           },
           side_effect="cacheable_read",
           network=True,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("poi", "兴趣点", "关键词搜索", "地点查询", "place search", "本地osm"),
           output_semantic_type="geojson_fc",
           result_size_policy="bounded",
           crs_semantics="wgs84",
           failure_modes=("empty_result", "network_error"),
           capabilities=("poi_query",))
    async def search_poi(keyword: str, city: str = "", provider: str = "amap", limit: int = 20) -> dict:
        from app.services.local_first import try_local_search_poi

        # Review F5: sync sqlite/pyogrio/GeoPandas chain — keep it off the event loop.
        local = await asyncio.to_thread(try_local_search_poi, keyword, city, limit)
        if local is not None:
            return local

        if provider not in _VALID_PROVIDERS:
            return {"error": f"provider 必须是 'amap', 'baidu' 或 'tianditu'，收到: {provider}"}

        return await _search_poi_online(keyword=keyword, city=city, provider=provider, limit=limit)

    tool(registry, tier=2, domains=["chinese"], name="geocode_cn",
    capabilities=['geocoding'],
         description="中文地址转坐标，比 Nominatim 中文地址准确率更高，可选高德/百度/天地图",
         param_descriptions={
             "address": "中文地址，如'北京市海淀区中关村'",
             "city": "限定城市，如'北京'",
             "provider": "服务商: 'amap'(默认), 'baidu', 'tianditu'",
         },
         side_effect="cacheable_read",
         network=True,
         deterministic=False,
         latency_class="fast",
         memory_class="light",
         scale_class="small",
         tags=("地理编码", "geocode", "地址转坐标", "中文地址", "坐标"),
         output_semantic_type="list",
         result_size_policy="inline_small",
         crs_semantics="wgs84",
         failure_modes=("empty_result", "network_error", "rate_limit"))(geocode_cn)

    @tool(registry, tier=2, domains=["chinese"], name="reverse_geocode_cn",
    capabilities=['geocoding'],
           description="坐标转中文地址，返回详细地址和附近 POI，可选高德/百度/天地图",
           param_descriptions={
               "location": "WGS84 坐标 [经度, 纬度]",
               "provider": "服务商: 'amap'(默认), 'baidu', 'tianditu'",
           },
           side_effect="cacheable_read",
           network=True,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("逆地理编码", "reverse geocode", "坐标转地址", "地址"),
           output_semantic_type="text",
           result_size_policy="inline_small",
           crs_semantics="wgs84",
           failure_modes=("network_error", "rate_limit"))
    @cached_tool(ttl=GEOCODE_CACHE_TTL_S)
    async def reverse_geocode_cn(location: List[float], provider: str = "amap") -> dict:
        if len(location) != 2:
            return {"error": "location 必须是 [经度, 纬度]"}
        if provider not in _VALID_PROVIDERS:
            return {"error": "provider 必须是 'amap', 'baidu' 或 'tianditu'"}

        _dispatch = {
            "amap": _AMAP.reverse_geocode, "baidu": _BAIDU.reverse_geocode,
            "tianditu": _TIANDITU.reverse_geocode,
        }
        return await with_fallback(
            provider,
            lambda p: _dispatch[p](location[0], location[1]),
            tool_name="reverse_geocode_cn",
        )

    @tool(registry, tier=2, domains=["network", "chinese"], name="plan_route",
           description="路径规划（驾车/步行/骑行/公交），返回距离、时间和路线坐标",
           param_descriptions={
               "origin": "起点 WGS84 坐标 [经度, 纬度]",
               "destination": "终点 WGS84 坐标 [经度, 纬度]",
               "mode": "出行方式: 'driving'(默认), 'walking', 'cycling', 'transit'",
               "city": "城市名（公交模式必填）",
               "provider": "服务商: 'amap'(默认) 或 'baidu'（天地图不支持路径规划）",
           },
           side_effect="cacheable_read",
           network=True,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("路径规划", "route", "导航", "驾车", "公交", "距离时间"),
           output_semantic_type="text",
           result_size_policy="inline_small",
           crs_semantics="wgs84",
           failure_modes=("empty_result", "network_error"))
    @cached_tool(ttl=ROUTE_CACHE_TTL_S)
    async def plan_route(origin: List[float], destination: List[float],
                         # #995: 分类参数 schema 层枚举（合法值与 amap/baidu
                         # route 的 mode_map 键、with_fallback(exclude={"tianditu"})
                         # 的可用 provider 一致；体内运行时校验保留）
                         mode: Literal["driving", "walking", "cycling", "transit"] = "driving",
                         city: str = "",
                         provider: Literal["amap", "baidu"] = "amap") -> dict:
        if len(origin) != 2 or len(destination) != 2:
            return {"error": "origin/destination 必须是 [经度, 纬度]"}
        if provider not in _VALID_PROVIDERS:
            return {"error": "provider 必须是 'amap' 或 'baidu'"}

        _dispatch = {"amap": _AMAP.route, "baidu": _BAIDU.route}
        return await with_fallback(
            provider,
            lambda p: _dispatch[p](origin, destination, mode, city),
            exclude={"tianditu"},
            no_key_msg="未配置高德或百度 API Key，路径规划需要 API Key",
            tool_name="plan_route",
        )

    @tool(registry, tier=2, domains=["chinese"], name="get_district",
           description=(
               "高德行政区划查询：获取省、市、区/县的范围轮廓或下级单元列表。"
               "✅ 用于：作为 get_admin_division 失败时的备选在线数据源。"
               "\n❌ 不要用于：中国境内首选本地库 get_local_admin_boundary（更快更稳）。"
           ),
           param_descriptions={
               "keywords": "行政区划名称，如'海淀区'、'成都市'",
               "level": "级别: 'province', 'city', 'district'",
               "provider": "服务商: 'amap'(默认), 'baidu', 'tianditu'",
               "return_geometry": "返回几何类型: 'point'(默认,中心点), 'polygon'(返回完整的行政边界轮廓)",
           },
           side_effect="cacheable_read",
           network=True,
           deterministic=False,
           latency_class="fast",
           memory_class="medium",
           scale_class="medium",
           tags=("行政区划", "行政边界", "轮廓", "district boundary", "高德"),
           output_semantic_type="geojson_fc",
           result_size_policy="inline_small",
           crs_semantics="wgs84",
           failure_modes=("empty_result", "network_error"),
           capabilities=("admin_boundary_query",))
    @cached_tool(ttl=GEOCODE_CACHE_TTL_S)
    async def get_district(keywords: str, level: str = "district", provider: str = "amap",
                           return_geometry: str = "point") -> dict:
        if return_geometry not in ("point", "polygon"):
            return {"error": "return_geometry 必须是 'point' 或 'polygon'"}
        if provider not in _VALID_PROVIDERS:
            return {"error": "provider 必须是 'amap', 'baidu' 或 'tianditu'"}

        _dispatch = {
            "amap": _AMAP.district, "baidu": _BAIDU.district, "tianditu": _TIANDITU.district,
        }
        return await with_fallback(
            provider,
            lambda p: _dispatch[p](keywords, level, return_geometry),
            tool_name="get_district",
        )

    tool(registry, tier=2, domains=["chinese"], name="batch_geocode_cn",
    capabilities=['geocoding'],
         description="批量中文地址转坐标，支持高德/百度/天地图。一次处理多条地址，带并发控制。返回每个地址的 WGS84 坐标、成功/失败状态和标准化地址。",
         param_descriptions={
             "addresses": "地址列表，最多100条，例如 ['北京市朝阳区','上海市浦东新区']",
             "provider": "服务商: 'amap'(默认，高德国内准确率最高)，'baidu'，'tianditu'",
             "max_concurrency": "最大并发调用数（默认3，防止触发限流）",
         },
         side_effect="cacheable_read",
         network=True,
         deterministic=False,
         latency_class="medium",
         memory_class="light",
         scale_class="medium",
         tags=("批量地理编码", "batch geocode", "地址列表", "批量转坐标"),
         output_semantic_type="list",
         result_size_policy="bounded",
         crs_semantics="wgs84",
         failure_modes=("partial_coverage", "rate_limit", "network_error"))(batch_geocode_cn)

    @tool(registry, tier=2, domains=["network", "chinese"], name="distance_matrix_cn",
           description="OD距离矩阵：计算多个起点到多个终点之间的驾驶/步行/骑行距离和时间，结果为二维矩阵。适合物流选址、通勤可达性分析。",
           param_descriptions={
               "origins": "起点坐标列表 [[lng, lat], ...]，最多10个（WGS84）",
               "destinations": "终点坐标列表 [[lng, lat], ...]，最多10个（WGS84）",
               "mode": "出行方式: 'driving'(默认)，'walking'，'riding'",
               "provider": "服务商: 'amap'(默认)，'baidu'",
           },
           side_effect="cacheable_read",
           network=True,
           deterministic=False,
           latency_class="medium",
           memory_class="light",
           scale_class="medium",
           tags=("距离矩阵", "od matrix", "可达性", "物流选址", "通勤"),
           output_semantic_type="table",
           result_size_policy="bounded",
           crs_semantics="wgs84",
           failure_modes=("invalid_args", "partial_coverage", "network_error"))
    @cached_tool(ttl=ROUTE_CACHE_TTL_S)
    async def distance_matrix_cn(
        origins: List[List[float]],
        destinations: List[List[float]],
        mode: str = "driving",
        provider: str = "amap",
    ) -> dict:
        if provider not in ("amap", "baidu"):
            return {"error": "provider 必须是 'amap' 或 'baidu'"}
        if not origins or not destinations:
            return {"error": "origins 和 destinations 不能为空"}
        if len(origins) > 10 or len(destinations) > 10:
            return {"error": "origins 和 destinations 最多支持 10 个"}
        if mode not in ("driving", "walking", "riding"):
            return {"error": "mode 必须是 'driving', 'walking' 或 'riding'"}
        if not _has_provider(provider):
            return {"error": f"未配置 {provider} API Key"}

        # 直调 provider（不经 with_fallback）→ 手动盖章（#702）
        if provider == "amap":
            result = await _AMAP.distance_matrix(origins, destinations, mode)
        else:
            result = await _BAIDU.distance_matrix(origins, destinations, mode)
        return stamp_fetched_at(result, provider)

    @tool(registry, tier=2, domains=["network", "chinese"], name="isochrone_analysis",
           description="等时圈分析：从一个中心点出发，计算并可视化指定时间内可达的范围。支持驾驶/步行/骑行方向。返回 GeoJSON 面数据和半径米数。当前仅支持高德路径规划。",
           param_descriptions={
               "center": "中心点坐标 [lng, lat]（WGS84）",
               "minutes": "时间（分钟），如 5, 10, 15",
               "mode": "出行方式: 'driving'(默认)，'walking'，'riding'",
               "provider": "服务商: 'amap'(默认，当前仅支持高德)",
           },
           side_effect="cacheable_read",
           network=True,
           deterministic=False,
           latency_class="medium",
           memory_class="light",
           scale_class="medium",
           tags=("等时圈", "isochrone", "可达范围", "时间圈", "通勤圈"),
           output_semantic_type="geojson_fc",
           result_size_policy="inline_small",
           crs_semantics="wgs84",
           unit_semantics="meters",
           failure_modes=("network_error", "invalid_args"))
    @cached_tool(ttl=ROUTE_CACHE_TTL_S)
    async def isochrone_analysis(
        center: List[float],
        minutes: int = 10,
        mode: str = "driving",
        provider: str = "amap",
    ) -> dict:
        if not center or len(center) != 2:
            return {"error": "center 必须是 [经度, 纬度] 格式"}
        if not isinstance(minutes, int) or minutes <= 0 or minutes > 60:
            return {"error": "minutes 必须是 1~60 的整数（分钟）"}
        if mode not in ("driving", "walking", "riding"):
            return {"error": "mode 必须是 'driving', 'walking' 或 'riding'"}
        if provider != "amap":
            return {"error": "等时圈分析当前仅支持 amap（高德）"}
        if not _has_provider(provider):
            return {"error": f"未配置 {provider} API Key"}

        # 直调 provider（不经 with_fallback）→ 手动盖章（#702）
        result = await _AMAP.isochrone(center, minutes, mode)
        return stamp_fetched_at(result, provider)

    @tool(registry, tier=2, domains=["chinese"], name="search_poi_around",
           description=(
               "在指定坐标周围按半径搜索 POI。中国境内优先查本地 OSM，"
               "不要为补点再改调高德/百度。"
           ),
           param_descriptions={
               "center": "中心点 WGS84 坐标 [经度, 纬度]",
               "radius_m": "搜索半径（米），1~50000，默认 1000",
               "keyword": "搜索关键词（可选）；为空则按 types 检索",
               "types": "POI 分类编码或中文分类（可选），如 '050000'(餐饮) 或 '餐饮'",
               "provider": "服务商: 'amap'(默认), 'baidu', 'tianditu'",
               "limit": "返回结果数量，默认 20",
           },
           side_effect="cacheable_read",
           network=True,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("周边搜索", "poi around", "半径搜索", "附近", "设施"),
           output_semantic_type="geojson_fc",
           result_size_policy="bounded",
           crs_semantics="wgs84",
           failure_modes=("empty_result", "invalid_args", "network_error"),
           capabilities=("poi_query",))
    async def search_poi_around(
        center: List[float],
        radius_m: float = 1000,
        keyword: str = "",
        types: str = "",
        provider: str = "amap",
        limit: int = 20,
    ) -> dict:
        if not center or len(center) != 2:
            return {"error": "center 必须是 [经度, 纬度]"}
        if radius_m <= 0 or radius_m > 50000:
            return {"error": "radius_m 必须在 1~50000 之间"}
        if not keyword and not types:
            return {"error": "keyword 与 types 至少提供一个"}

        from app.services.local_first import try_local_search_poi_around

        # Review F5: sync sqlite/pyogrio/GeoPandas chain — keep it off the event loop.
        local = await asyncio.to_thread(
            try_local_search_poi_around, center, radius_m, keyword, types, limit
        )
        if local is not None:
            return local

        if provider not in _VALID_PROVIDERS:
            return {"error": "provider 必须是 'amap', 'baidu' 或 'tianditu'"}

        return await _search_poi_around_online(
            center=center, radius_m=radius_m, keyword=keyword,
            types=types, provider=provider, limit=limit,
        )

    @tool(registry, tier=2, domains=["chinese"], name="search_poi_polygon",
           description=(
               "多边形区域内搜索 POI。中国境内优先查本地 OSM；"
               "行政区场景请直接 query_local_osm，不要再打高德/百度。"
           ),
           param_descriptions={
               "polygon": "闭合多边形坐标列表 [[lng,lat],...]，或 4 元素 bbox [w,s,e,n]，或 GeoJSON 要素引用(ref:xxx)",
               "keyword": "搜索关键词，如'咖啡'",
               "types": "POI 类型，如'餐饮服务'",
               "provider": "服务商: 'amap'(默认), 'baidu'",
               "limit": "返回数量限制，默认 50",
           },
           side_effect="cacheable_read",
           network=True,
           latency_class="fast",
           memory_class="light",
           scale_class="medium",
           tags=("多边形搜索", "区域内poi", "polygon search", "范围查询"),
           output_semantic_type="geojson_fc",
           result_size_policy="bounded",
           crs_semantics="wgs84",
           failure_modes=("invalid_args", "empty_result", "network_error"),
           capabilities=("poi_query",))
    async def search_poi_polygon(
        polygon: GeoJSONArg,
        keyword: str = "",
        types: str = "",
        provider: str = "amap",
        limit: int = 50,
    ) -> dict:
        if not polygon:
            return {"error": "polygon 参数不能为空"}

        target_poly = []

        # 处理 GeoJSON 或引用解析后的 dict
        if isinstance(polygon, dict):
            # 尝试从 FeatureCollection 或 Feature 中提取多边形
            features = polygon.get("features", []) if polygon.get("type") == "FeatureCollection" else [polygon]
            for f in features:
                geom = f.get("geometry") or {}
                if geom.get("type") in ("Polygon", "MultiPolygon"):
                    # 取第一个多边形的外环作为搜索范围（API 限制）
                    coords = geom["coordinates"]
                    ring = coords[0] if geom["type"] == "Polygon" else coords[0][0]
                    target_poly = ring
                    break
            if not target_poly:
                return {"error": "无法从输入数据中提取有效的多边形边界"}
        elif isinstance(polygon, list):
            # bbox 形式 → 转 4 点多边形
            if len(polygon) == 4 and all(isinstance(v, (int, float)) for v in polygon):
                w, s, e, n = polygon
                target_poly = [[w, s], [e, s], [e, n], [w, n]]
            else:
                target_poly = polygon
        else:
            return {"error": f"不支持的多边形格式: {type(polygon)}"}

        if len(target_poly) < 3:
            return {"error": "多边形至少需要 3 个坐标点"}

        # P3：仅校验点数不够——[[lng,lat],[lng,lat],[lng]] 这类缺分量/非数值
        # 的畸形点会穿透到 provider 的 p[0]/p[1]（amap.py:146 / baidu.py:126），
        # IndexError/TypeError 崩工具而非干净报错。
        for p in target_poly:
            if (
                not isinstance(p, (list, tuple))
                or len(p) < 2
                or not isinstance(p[0], (int, float))
                or not isinstance(p[1], (int, float))
            ):
                return {"error": "多边形坐标点必须是 [经度, 纬度] 数值对"}

        if not keyword and not types:
            return {"error": "keyword 与 types 至少提供一个"}

        from app.services.local_first import try_local_search_poi_polygon

        # Review F5: sync sqlite/pyogrio/GeoPandas chain — keep it off the event loop.
        local = await asyncio.to_thread(
            try_local_search_poi_polygon, polygon, keyword, types, limit
        )
        if local is not None:
            return local

        return await _search_poi_polygon_online(
            target_poly=target_poly, keyword=keyword,
            types=types, provider=provider, limit=limit,
        )

    @tool(registry, tier=2, domains=["chinese"], name="input_tips",
           description="地点输入联想/纠错。给一个不完整或可能拼错的地名（如『中关创业大街』），返回候选地名+坐标，帮助消除歧义。比直接 geocode 更鲁棒，适合用户口语化输入。",
           param_descriptions={
               "keyword": "用户输入的地名片段，如『中关创』",
               "city": "限定城市（可选）",
               "location": "附近优先排序的坐标 [lng,lat]（可选）",
               "provider": "服务商: 'amap'(默认), 'baidu'",
           },
           side_effect="cacheable_read",
           network=True,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("输入联想", "input tips", "地名提示", "模糊搜索", "地名纠错"),
           output_semantic_type="list",
           result_size_policy="bounded",
           crs_semantics="wgs84",
           failure_modes=("empty_result", "network_error"),
           capabilities=("poi_query",))
    @cached_tool(ttl=GEOCODE_CACHE_TTL_S)
    async def input_tips(
        keyword: str,
        city: str = "",
        location: OptNumListArg = None,
        provider: str = "amap",
    ) -> dict:
        if not keyword:
            return {"error": "keyword 不能为空"}
        if provider not in ("amap", "baidu"):
            return {"error": "provider 必须是 'amap' 或 'baidu'"}

        _dispatch = {"amap": _AMAP.input_tips, "baidu": _BAIDU.input_tips}
        return await with_fallback(
            provider,
            lambda p: _dispatch[p](keyword, city, location),
            exclude={"tianditu"},
            no_key_msg="未配置高德或百度 API Key",
            tool_name="input_tips",
        )

    @tool(registry, tier=2, domains=["network"], name="search_transit_route",
           description="公交路径规划：起终点之间的公交/地铁换乘方案，返回多个备选路线（步行段+乘车段），含换乘次数、总耗时、票价。仅支持 Amap。",
           param_descriptions={
               "origin": "起点 WGS84 [lng,lat]",
               "destination": "终点 WGS84 [lng,lat]",
               "city": "起点城市名（必填），如'北京'",
               "city_d": "终点城市名（跨城公交才需要）",
               "strategy": "策略: 0=最快捷, 1=最经济, 2=最少换乘, 3=最少步行, 5=不乘地铁。默认 0",
           },
           side_effect="cacheable_read",
           network=True,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("公交", "地铁", "换乘", "transit", "公共交通"),
           output_semantic_type="list",
           result_size_policy="bounded",
           crs_semantics="wgs84",
           failure_modes=("empty_result", "invalid_args", "network_error"))
    @cached_tool(ttl=ROUTE_CACHE_TTL_S)
    async def search_transit_route(
        origin: List[float],
        destination: List[float],
        city: str,
        city_d: str = "",
        strategy: int = 0,
    ) -> dict:
        if not city:
            return {"error": "公交查询必须传 city（起点城市）"}
        if len(origin) != 2 or len(destination) != 2:
            return {"error": "origin/destination 必须是 [lng,lat]"}
        if not _has_provider("amap"):
            return {"error": "公交查询当前仅支持 amap，请配置 AMAP_API_KEY"}
        # 直调 provider（不经 with_fallback）→ 手动盖章（#702）
        result = await _AMAP.transit(origin, destination, city, city_d, strategy)
        return stamp_fetched_at(result, "amap")

    @tool(registry, tier=2, domains=["network", "chinese"], name="get_traffic_status",
           description="查询实时路况：指定矩形或圆形范围内的道路拥堵情况。返回道路名+拥堵等级+长度。适合『现在三环堵不堵』『机场高速路况』等问题。仅 Amap。",
           param_descriptions={
               "mode": "查询模式: 'rectangle'(矩形) 或 'circle'(圆形)",
               "rectangle": "矩形左下右上 [west,south,east,north]（mode=rectangle 时）",
               "center": "圆心 [lng,lat]（mode=circle 时）",
               "radius_m": "圆半径米数（mode=circle，默认 1000）",
               "level": "拥堵等级过滤: 0=全部 1=畅通 2=缓行 3=拥堵 4=严重拥堵。默认 0",
           },
           side_effect="cacheable_read",
           network=True,
           deterministic=False,
           latency_class="fast",
           memory_class="light",
           scale_class="small",
           tags=("实时路况", "traffic", "拥堵", "交通状态"),
           output_semantic_type="table",
           result_size_policy="bounded",
           crs_semantics="wgs84",
           failure_modes=("network_error", "missing_data"))
    # #702：get_traffic_status 显式不缓存——实时语义，缓存即错误信息。
    async def get_traffic_status(
        mode: str = "rectangle",
        rectangle: OptNumListArg = None,
        center: OptNumListArg = None,
        radius_m: int = 1000,
        level: int = 0,
    ) -> dict:
        if mode not in ("rectangle", "circle"):
            return {"error": "mode 必须是 'rectangle' 或 'circle'"}
        if mode == "rectangle" and (not rectangle or len(rectangle) != 4):
            return {"error": "rectangle 模式需要 [west,south,east,north]"}
        if mode == "circle" and (not center or len(center) != 2):
            return {"error": "circle 模式需要 center=[lng,lat]"}
        if not _has_provider("amap"):
            return {"error": "实时路况当前仅支持 amap"}
        # 直调 provider（不经 with_fallback）→ 手动盖章（#702）
        result = await _AMAP.traffic(mode, rectangle, center, radius_m, level)
        return stamp_fetched_at(result, "amap")

    @tool(registry, tier=2, domains=["chinese"], name="get_admin_division",
           description=(
               "在线行政区划查询（天地图）：获取省、市、区/县的行政边界（GeoJSON）"
               "及下级行政单元列表。"
               "✅ 用于：本地库未覆盖或非中国区域，如『成都市的轮廓』『查询锦江区下属街道』。"
               "\n❌ 不要用于：中国境内优先 get_local_admin_boundary（本地矢量库更快更稳）。"
           ),
           param_descriptions={
               "keywords": "行政区名称，如'成都市'、'锦江区'",
               "child_level": "是否查询下一级行政单元: 0=不查询(默认), 1=查询一级, 2=查询二级",
               "extensions": "是否返回行政边界轮廓（GeoJSON）: 'base'=不返回, 'all'=返回(默认)",
               "provider": "服务商: 'tianditu'(默认)",
           },
           side_effect="cacheable_read",
           network=True,
           latency_class="fast",
           memory_class="medium",
           scale_class="medium",
           tags=("行政区划", "行政边界", "天地图", "tianditu", "geojson", "下级行政区"),
           output_semantic_type="geojson_fc",
           result_size_policy="inline_small",
           crs_semantics="wgs84",
           failure_modes=("empty_result", "missing_data", "network_error"),
           capabilities=("admin_boundary_query",))
    async def get_admin_division(
        keywords: str,
        child_level: int = 0,
        extensions: str = "all",
        provider: str = "tianditu",
    ) -> dict:
        if not keywords:
            return {"error": "keywords 不能为空"}

        from app.services.local_first import try_local_admin_division

        # #1388 P01: local_admin hits gpd.read_file + simplify; keep it off
        # the FastAPI event loop (registry awaits this ASYNC tool in-process).
        local = await asyncio.to_thread(try_local_admin_division, keywords, child_level)
        if local is not None:
            return local

        # 目前仅 Tianditu 支持较好的边界输出
        if provider != "tianditu":
            # 自动 fallback 到 tianditu 如果可用
            provider = "tianditu"

        if not _has_provider("tianditu"):
            return {"error": "行政区划查询需要配置 TIANDITU_TOKEN"}

        return await _admin_division_online(
            keywords=keywords, child_level=child_level, extensions_all=(extensions == "all"),
        )

    @tool(registry, tier=2, domains=["chinese"], name="get_child_districts",
           description="获取下级行政区列表及轮廓。例如『获取成都市的所有区县边界』或『获取锦江区的所有街道边界』。比多次调用 get_district 更高效。",
           param_descriptions={
               "keywords": "父级行政区名称，如'成都市'、'锦江区'",
               "return_geometry": "返回几何类型: 'point'(默认), 'polygon'(返回下级单位的完整轮廓)",
               "provider": "服务商: 'amap'(默认), 'tianditu'",
           },
           side_effect="cacheable_read",
           network=True,
           latency_class="fast",
           memory_class="medium",
           scale_class="medium",
           tags=("下级行政区", "区县", "街道", "行政边界", "boundary"),
           output_semantic_type="geojson_fc",
           result_size_policy="bounded",
           crs_semantics="wgs84",
           failure_modes=("empty_result", "missing_data"),
           capabilities=("admin_boundary_query",))
    async def get_child_districts(keywords: str, return_geometry: str = "point", provider: str = "amap") -> dict:
        """获取下级行政区的列表及几何边界"""
        if not keywords:
            return {"error": "keywords 不能为空"}

        from app.services.local_first import try_local_child_districts

        # #1388 P01: same local_admin GeoPandas path as get_admin_division.
        local = await asyncio.to_thread(try_local_child_districts, keywords)
        if local is not None:
            return local

        return await _child_districts_online(
            keywords=keywords, return_geometry=return_geometry, provider=provider,
        )


    @tool(registry, tier=2, domains=["chinese"], name="get_sub_districts_polygons",
           description="获取指定区域下属所有子单位的边界轮廓。例如『获取锦江区下属所有街道的边界』。适合做街道级空间统计。",
           param_descriptions={
               "keywords": "行政区名称，如'锦江区'、'成都市'",
               "provider": "服务商: 'amap'(默认), 'tianditu'",
           },
           side_effect="cacheable_read",
           network=True,
           latency_class="medium",
           memory_class="medium",
           scale_class="medium",
           tags=("街道边界", "子区域", "多边形", "下级轮廓", "街道级"),
           output_semantic_type="geojson_fc",
           result_size_policy="bounded",
           crs_semantics="wgs84",
           failure_modes=("empty_result", "missing_data"),
           capabilities=("admin_boundary_query",))
    async def get_sub_districts_polygons(keywords: str, provider: str = "amap") -> dict:
        """获取下级行政区的多边形边界"""
        # 封装 get_child_districts 的 polygon 模式，更方便 AI 发现和调用
        return await get_child_districts(keywords, return_geometry="polygon", provider=provider)

# ── Provider-specific helper functions ──────────────────────────

