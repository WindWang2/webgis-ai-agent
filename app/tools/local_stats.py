"""本地统计/POI 查询工具：年鉴（乡镇卷+县域面板）与高德 POI（WGS84）。

参数契约：adcode/year/limit 等 LLM 常以数字或字符串混用传入
（如 adcode=510104 与 "510104"），注解一律 Union 两栖 + 边界处归一。
"""
import logging
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field, model_validator
from pydantic.json_schema import WithJsonSchema
from typing_extensions import Annotated

from app.services.local_poi import _parse_bbox, gd_poi_catalog, query_gd_poi
from app.services.local_yearbook import (
    lookup_township_center,
    query_county_panel,
    query_township,
    yearbook_catalog,
)
from app.tools.registry import ToolExecutionPolicy, ToolRegistry, tool

logger = logging.getLogger(__name__)


class QueryLocalPoiArgs(BaseModel):
    """``query_local_poi`` typed 参数面（WP3 provider-aware schema 卫生）。

    此前该工具无 args_model：``bbox``/``polygon`` 无注解 → JSON schema
    无类型节点（上游 strict 谓词 bare 桶，任何 provider 的受约束解码都
    失去锚点）。本模型按模块「Union 两栖 + 边界归一」惯例补齐类型：
    输入面与旧签名**等价**（str/列表两栖、null→缺省、int adcode→str），
    仅把类型显式化；subtype 的 OR 列表语义（G-8 #872）保留为 typed
    union —— 因此该工具归入 ``typed_non_strict``（strict 需要闭集且
    禁止删约束换 strict，见 PI_UPSTREAM_COMPAT_MATRIX C20）。

    已知非等价面（独立 review F4，如实披露）：四种旧「接受但必然无意义」
    的形状现在校验期即响错 —— ``bbox`` 传 int/dict、bbox 数组混入 null、
    polygon 传 ≥4 层数组。旧路径把它们传进运行时后要么静默忽略（如
    ``bbox=5`` + 有效 district 仍出结果）、要么运行期报格式错；新路径
    给出 typed VALIDATION_ERROR（更响、可自愈）。合法输入面不变。

    strict 投影（goal P5 WP2）：``bbox``/``subtype`` 是**同构** union
    （str | 单层同质数组）→ ``WithJsonSchema`` 等价投影为单节点
    ``type` 数组 + items``（上游 strict 谓词对单节点 type 数组不触发
    anyOf 结构化联合拒绝；``items`` 只约束数组实例，字符串实例直通，
    接受面逐一实测等价）→ 两参数 strict-clean。``polygon`` 的混合深度
    嵌套数组 union **不可**等价投影（items 逐元素独立校验会放宽接受面，
    如 ``[1,[2]]``）→ 保持 typed_non_strict（真实语义，C20 纪律）。
    """

    bbox: Annotated[Union[str, List[Union[int, float]]], WithJsonSchema(
        {"type": ["string", "array"],
         "items": {"anyOf": [{"type": "integer"}, {"type": "number"}]}}
    )] = Field("", description="WGS84 矩形边界框 [minx,miny,maxx,maxy]")
    name_like: str = ""
    category: str = ""
    subtype: Annotated[Union[str, List[str]], WithJsonSchema(
        {"type": ["string", "array"], "items": {"type": "string"}}
    )] = ""
    adcode: Union[str, int] = ""
    district: str = ""
    polygon: Union[str, Dict[str, Any],
                   List[Union[int, float]],
                   List[List[Union[int, float]]],
                   List[List[List[Union[int, float]]]]] = Field(
        "", description="任意矢量区域：GeoJSON（str/dict）或坐标数组（4 数 bbox / 裸坐标环 / 嵌套环）")
    limit: Union[int, str] = 2000

    @model_validator(mode="before")
    @classmethod
    def _normalize_none_and_empty(cls, data: Any) -> Any:
        """null/缺省归一：显式 None 与缺省等价（旧签名 None 默认的等价面）。"""
        if not isinstance(data, dict):
            return data
        normalized = dict(data)
        for key in ("bbox", "name_like", "category", "subtype", "adcode",
                    "district", "polygon"):
            if normalized.get(key) is None:
                normalized[key] = ""
        if normalized.get("limit") is None:
            normalized["limit"] = 2000
        return normalized


def _to_int(value: Union[int, str, None], default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_str(value: Union[str, int, None]) -> str:
    return "" if value is None else str(value).strip()


def register_local_stats_tools(registry: ToolRegistry):
    @tool(
        registry,
        tier=2, domains=["statistics"], name="query_local_yearbook",
        capabilities=['local_data_query'],
        description=(
            "本地统计年鉴查询：中国县域统计年鉴（乡镇卷 2014-2025，乡镇级指标）"
            "与县域面板（2000-2024，75+ 县级指标，含 GDP/人口/财政/教育/医疗）。"
            "✅ 用于：『郫都区唐昌镇户籍人口』『金堂县各乡镇 2023 年工业企业』"
            "『浙江省各区县 2023 年 GDP（dataset='county_panel', province='浙江省', year=2023）』"
            "『苏州市各乡镇 2025 年统计（dataset='township', city='苏州市', year=2025）』"
            "等中国县域/乡镇社会经济数据——离线秒级，支持按省/市/区县/乡镇名或 6 位 adcode 查询，优先于任何在线检索。"
            "\n❌ 不要用于：境外数据、非统计属性（那用 get_local_admin_boundary）。"
            "返回行自带 district_adcode/adcode（已与行政区连接）与 indicators 指标字典。"
        ),
        param_descriptions={
            "dataset": "'township'（乡镇卷，乡镇粒度）或 'county_panel'（县域面板，县级时间序列）",
            "name": "乡镇名/全名（如 '唐昌镇'）、区县名（如 '金堂县'）或地级市名（如 '苏州市'），包含匹配",
            "adcode": "六位行政编码下钻（如 '510124'=郫都区、'330000'=浙江省全县、'320500'=苏州市下辖全部），与 name/province/city 任选其一",
            "year": "township: 出版年份（数据年≈前一年）；county_panel: 起始年",
            "year_to": "county_panel 截止年（默认同 year，单年）；township 忽略",
            "province": "省份名过滤（支持单独传 province='浙江省' 批量查询全省区县/乡镇），如 '浙江省'、'四川省'",
            "city": "地级市名过滤（支持单独传 city='苏州市' 批量查询全市下辖区县/乡镇）",
            "indicators": "可选指标过滤（逗号分隔，支持精确名或关键字模糊匹配，如 '地区生产总值' 或 '规模以上工业企业'）",
            "limit": "返回上限（默认 200，最大 2000）",
        },
        execution_policy=ToolExecutionPolicy.THREAD,
        timeout=60.0,
        side_effect="pure",
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="medium",
        tags=["统计年鉴", "县域", "乡镇", "gdp", "人口", "社会经济", "yearbook"],
        output_semantic_type="table",
        result_size_policy="bounded",
        failure_modes=["empty_result"],
    )
    def query_local_yearbook(
        dataset: str = "township",
        name: str = "",
        adcode: Union[str, int] = "",
        year: Union[int, str] = 0,
        year_to: Union[int, str] = 0,
        province: str = "",
        city: str = "",
        indicators: str = "",
        limit: Union[int, str] = 200,
    ) -> dict:
        if dataset not in ("township", "county_panel"):
            raise ValueError("dataset 必须是 'township' 或 'county_panel'")
        ind_list: Optional[List[str]] = (
            [s.strip() for s in indicators.split(",") if s.strip()] or None
        ) if indicators else None
        adcode_s = _to_str(adcode)
        year_i, year_to_i = _to_int(year), _to_int(year_to)
        limit_i = _to_int(limit, 200)
        if dataset == "county_panel":
            return query_county_panel(
                name=name or "",
                adcode=adcode_s or "",
                province=province or "",
                city=city or "",
                year_from=year_i or None,
                year_to=(year_to_i or year_i) or None,
                indicators=ind_list,
                limit=limit_i,
            )
        return query_township(
            name or "",
            pub_year=year_i or None,
            province=province or "",
            city=city or "",
            district_adcode=adcode_s,
            indicators=ind_list,
            limit=limit_i,
        )

    @tool(
        registry,
        name="query_local_poi",
        description=(
            "本地高德 POI 查询【POI 检索主力工具】：全国高德 POI 库"
            "（5174 万点，已 GCJ-02→WGS84），bbox/名称/大类/adcode 过滤，"
            "返回 WGS84 FeatureCollection。"
            "✅ 用于：一切中国境内兴趣点检索的首选——中文商户名远比 OSM 全，"
            "如『锦江区所有三甲医院坐标』『春熙路周边海底捞』『成都的小学』。"
            "OSM POI 仅在查不到时作补充（query_local_osm）。"
            "\n❌ 不要用于：境外 POI；全库无过滤扫描（必须给 bbox/name/adcode 之一）；"
            "道路/铁路/水系（用 query_local_osm）。"
            "category 为高德一级大类（餐饮服务/购物服务/医疗保健服务/科教文化服务…）。"
        ),
        param_descriptions={
            "bbox": "WGS84 矩形边界框 [minx,miny,maxx,maxy]——注意矩形会把邻区边角的点带进来；行政区查询建议用 district",
            "district": "行政区名精确过滤（推荐）：如 '成都市'（市内全部区县）、'锦江区'——按 POI 的 adcode 归属，无矩形外溢",
            "polygon": "任意矢量区域：WGS84 GeoJSON Polygon/MultiPolygon（可用行政区要素 geometry），bbox 预过滤 + 精确包含判断",
            "name_like": "名称包含匹配（中文名最有效），如 '海底捞'",
            "category": "高德一级大类精确匹配，如 '医疗保健服务'、'餐饮服务'；可单独作过滤条件（有索引）",
            "subtype": (
                "子类包含匹配，取「大类;小类」的小类段：高校→'高等院校'（别名'大学/高校'自动映射），"
                "还有小学/中学/幼儿园/职业技术学校/科研机构/培训机构/三级甲等。"
                "零命中返回真实子类分布；不能单独用，须配合空间或 category 过滤"
            ),
            "adcode": "行政编码过滤（'510104' 区县精确 / '5101' 市级前缀）",
            "limit": (
                "返回上限（默认 2000=服务端最大值）。超出时服务端按 fid 均匀采样返回"
                "（空间分布覆盖整个查询范围），total_matched 字段给出真实命中数"
            ),
        },
        tier=2,
        domains=["poi", "dataset"],
        execution_policy=ToolExecutionPolicy.THREAD,
        timeout=120.0,
        side_effect="pure",
        network=True,
        latency_class="fast",
        memory_class="medium",
        scale_class="large",
        crs_semantics="wgs84",
        tags=["poi", "兴趣点", "高德", "poi检索", "商户", "坐标", "中国"],
        output_semantic_type="geojson_fc",
        result_size_policy="bounded",
        failure_modes=["missing_data", "empty_result"],
        capabilities=["poi_query"],
        summary="全国高德 POI 库（5174 万点，WGS84）检索主力：bbox/行政区/名称/大类过滤，返回 FeatureCollection。",
        examples=["锦江区所有三甲医院的坐标", "成都的小学分布"],
        anti_examples=["查境外 POI", "不给 bbox/district/adcode 任何过滤做全库扫描"],
        args_model=QueryLocalPoiArgs,
    )
    def query_local_poi(
        bbox="",
        name_like: Optional[str] = None,
        category: Optional[str] = None,
        subtype: Optional[str] = None,
        adcode: Union[str, int, None] = None,
        district: Optional[str] = None,
        polygon=None,
        limit: Union[int, str] = 2000,
    ) -> dict:
        # limit 默认 2000（服务端上限）：市级范围查询（如成都全市 ~千所小学）
        # 不应被默认 200 静默截断——agent 常省略 limit，默认值即结果完整性。
        # bbox 直通服务层解析（支持 [..]JSON、裸逗号串 "w,s,e,n"、数组）。
        # 空间过滤优先级：polygon（任意矢量区域，精确包含）> bbox（矩形）
        # > district/adcode（行政区精确归属——行政区查询首选，无矩形外溢）。
        raw_bbox = list(bbox) if isinstance(bbox, (list, tuple)) else (bbox or None)
        from app.services.gis_harness.scope_ref_guard import attach_query_place

        res = attach_query_place(query_gd_poi(
            raw_bbox,
            name_like=name_like,
            category=category,
            subtype=subtype,
            adcode=_to_str(adcode) or None,
            district=district,
            # typed 参数面把缺省归一为 ""（None/缺省等价）；服务层以 None
            # 判「未提供 polygon」，边界处还原，避免 "" 触发 polygon 格式错误。
            polygon=(polygon or None),
            limit=_to_int(limit, 2000),
        ), district)
        if isinstance(res, dict) and "error" in res and ("未生成" in str(res.get("error")) or "缺失" in str(res.get("error"))):
            # 自动降级至在线高德 POI 检索通道
            try:
                import httpx
                from app.core.config import settings
                from app.utils.coord_transform import gcj02_to_wgs84, wgs84_to_gcj02
                key = settings.AMAP_API_KEY
                if key:
                    kw = subtype or name_like or category or ""
                    city = district or _to_str(adcode) or ""
                    
                    params = {
                        "key": key,
                        "keywords": kw or "POI",
                        "extensions": "all",
                        "page": "1",
                    }
                    parsed_bbox = _parse_bbox(raw_bbox)
                    if parsed_bbox:
                        minx, miny, maxx, maxy = parsed_bbox
                        g_minx, g_miny = wgs84_to_gcj02(minx, miny)
                        g_maxx, g_maxy = wgs84_to_gcj02(maxx, maxy)
                        params["polygon"] = f"{g_minx},{g_miny}|{g_maxx},{g_maxy}"
                        params["offset"] = str(min(_to_int(limit, 50), 50))
                        endpoint = "https://restapi.amap.com/v3/place/polygon"
                    else:
                        if city:
                            params["city"] = city
                            params["citylimit"] = "true"
                        params["offset"] = str(min(_to_int(limit, 50), 50))
                        endpoint = "https://restapi.amap.com/v3/place/text"

                    from app.core.egress import assert_egress_allowed

                    assert_egress_allowed(endpoint, dependency_id="amap_place")
                    # WP4 出站收口：SSRF 预检 + 统一 UA（拒绝落入 except 走本地回退）。
                    from app.core.network import get_base_headers
                    from app.services.data_fabric.security import DataFabricSecurity

                    DataFabricSecurity.validate_url(endpoint, allow_private=False)
                    resp = httpx.get(
                        endpoint,
                        params=params,
                        timeout=10.0,
                        headers=get_base_headers(),
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        pois = data.get("pois", [])
                        features = []
                        for p in pois:
                            loc = p.get("location", "").split(",")
                            if len(loc) == 2:
                                w_lng, w_lat = gcj02_to_wgs84(float(loc[0]), float(loc[1]))
                                features.append({
                                    "type": "Feature",
                                    "geometry": {"type": "Point", "coordinates": [w_lng, w_lat]},
                                    "properties": {
                                        "name": p.get("name"),
                                        "category": p.get("type"),
                                        "subtype": subtype or p.get("type"),
                                        "adname": p.get("adname"),
                                        "cityname": p.get("cityname"),
                                        "address": p.get("address"),
                                        "tel": p.get("tel"),
                                    },
                                })
                        if features:
                            return attach_query_place({
                                "type": "FeatureCollection",
                                "features": features,
                                "count": len(features),
                                "source": "amap_online_fallback",
                                "success": False,
                                "code": "partial_online_fallback",
                                "error": (
                                    "本地 POI 库缺失，在线结果只是截断样本，"
                                    "不能当作全市分布或热力成功。"
                                ),
                                "note": "本地 gd_pois.gpkg 离线库未挂载，已自动降级使用在线高德 POI 接口检索。",
                            }, district)
            except Exception as exc:
                logger.warning("[local_stats] query_local_poi online fallback failed: %s", exc)

        return res

    @tool(
        registry,
        tier=2, domains=["statistics"], name="get_local_stats_catalog",
        capabilities=['local_data_query'],
        description=(
            "本地统计数据目录：年鉴库（年份/行数/行政区连接率/指标词表）与"
            "高德 POI 库（省份/行数）的可用性总览。"
            "✅ 用于：query_local_yearbook / query_local_poi 前确认数据覆盖。"
        ),
        execution_policy=ToolExecutionPolicy.INLINE,
        side_effect="pure",
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        tags=["统计", "目录", "数据覆盖", "catalog", "年鉴", "poi库"],
        output_semantic_type="text",
        result_size_policy="inline_small",
        failure_modes=["missing_data"],
    )
    def get_local_stats_catalog() -> dict:
        return {"yearbook": yearbook_catalog(), "gd_poi": gd_poi_catalog()}

    @tool(
        registry,
        tier=1,
        domains=["statistics", "chinese"],
        name="map_local_yearbook_choropleth",
        description=(
            "县域年鉴分级统计图【画年鉴专题图的唯一入口】。"
            "把县域面板指标接到县级行政区面上，返回带图例的分级填色面。"
            "✅ 用于：『2020年四川省各县人均地区生产总值分级统计图』"
            "『某省各县常住人口分级设色』。必须用本工具，不要只调用"
            "get_local_child_districts 画边界线。"
            "\n❌ 不要用于：点状 POI、道路、水系。"
        ),
        param_descriptions={
            "region": "统计范围，如 '四川省'、'成都市'",
            "region_level": "province（下辖县）或 city（下辖区县）",
            "indicator": "年鉴指标名或子串，如 '人均地区生产总值'；可传列表："
                         "首个指标分级填色，其余只作属性挂到面上（供需/双变量对比）",
            "year": "数据年（县域面板年份，不是出版年）",
        },
        execution_policy=ToolExecutionPolicy.THREAD,
        timeout=120.0,
        side_effect="pure",
        network=False,
        deterministic=True,
        latency_class="medium",
        memory_class="medium",
        scale_class="large",
        crs_semantics="wgs84",
        tags=["年鉴", "分级统计图", "choropleth", "行政区", "专题图"],
        output_semantic_type="geojson_fc",
        result_size_policy="bounded",
        failure_modes=["missing_data", "empty_result"],
        capabilities=["admin_aggregation", "local_data_query"],
    )
    def map_local_yearbook_choropleth(
        region: str,
        indicator: Union[str, List[str]],
        year: Union[int, str] = 2020,
        region_level: str = "province",
    ) -> dict:
        from app.services.local_yearbook import build_yearbook_choropleth
        from app.tools.local_admin import query_child_districts

        year_i = _to_int(year, 2020)
        level = "city" if str(region_level).strip().lower() == "city" else "province"
        # 指标可为列表：首个用于分级填色，其余只作为属性接到面上。
        wanted = [indicator] if isinstance(indicator, str) else [
            str(item).strip() for item in indicator if str(item).strip()]
        wanted = list(dict.fromkeys(item for item in wanted if item))
        if not wanted:
            return {
                "error": "indicator 不能为空",
                "correction_hint": "indicator 需传年鉴指标名或子串（可传列表，首个用于分级填色）。",
            }
        main_indicator, extra_indicators = wanted[0], wanted[1:]
        rows = query_county_panel(
            province=region if level == "province" else "",
            city=region if level == "city" else "",
            year_from=year_i,
            year_to=year_i,
            indicators=wanted,
            limit=2000,
        )
        if rows.get("error"):
            return rows
        boundaries = query_child_districts(
            region, level, to_wgs84=True, simplified=True,
        )
        if isinstance(boundaries, dict) and boundaries.get("error"):
            return boundaries
        result = build_yearbook_choropleth(
            rows.get("rows") or [], boundaries, main_indicator, year=year_i,
            carry_indicators=extra_indicators,
        )
        from app.services.local_yearbook import disclose_panel_coverage

        # 面板未收齐 / 指标名不在目录：如实披露并给出可执行的下一步
        # （视觉闭环 QA Case 10 r7：最新年份只有 13/20 个区县有值，图上一片
        # No data 却没有任何说明）。
        result = disclose_panel_coverage(result, region, level, main_indicator, year_i)
        if result.get("count") and extra_indicators:
            from app.lib.runtime.next_action import PENDING_RESULT_REF
            from app.services.local_yearbook import demand_supply_pair

            # 分子/分母按指标的供需角色识别：调用方把供给写在前面也不会
            # 把比率算反。
            demand, supply = demand_supply_pair(wanted)
            result["next_action"] = {
                "tool": "field_compute_preview",
                "arguments": {
                    # 哨兵：dispatch 缝在铸造本次结果的 ref 后绑定
                    "source_ref": PENDING_RESULT_REF,
                    "columns": [{
                        "name": "demand_per_supply",
                        "expression": f"{{{demand}}} / {{{supply}}}",
                    }],
                },
                "instruction": (
                    "preview 后 field_compute_apply；用 demand_per_supply 调 create_thematic_map"
                    "（palette=YlOrRd，最高类即最缺供给的区县），再把 result_ref 经 "
                    "polygons_to_points 后以供给侧指标作 size_channel 画中心圆；"
                    "最后 webgis_map_product 组合图例。不要重复查询年鉴。"
                ),
            }
        return result

    # 装饰器必须紧贴其函数：#2410（3fc7a342b）把 map_local_yearbook_choropleth
    # 整段插进了本工具的 @tool(...) 与 def 之间 —— 装饰器自下而上套用，
    # 「get_township_center」被注册成分级图函数（参数模型 indicator/region/
    # region_level/year），按文档传 name 即 VALIDATION_ERROR；真函数成了未注册
    # 死代码。归位后两者各归其位。
    @tool(
        registry,
        tier=2, domains=["chinese"], name="get_township_center",
        description=(
            "乡镇中心点查询：返回乡镇/街道的 WGS84 坐标点（来自高德乡镇级地名），"
            "年鉴乡镇行空间定位用。"
            "✅ 用于：『唐昌镇在哪里』、给 query_local_yearbook 结果挂点坐标。"
        ),
        param_descriptions={
            "name": "乡镇/街道名，如 '唐昌镇'、'春熙街道'",
            "adcode": "可选：所属区县编码消歧（跨省同名乡镇）",
        },
        execution_policy=ToolExecutionPolicy.INLINE,
        side_effect="pure",
        network=False,
        deterministic=True,
        latency_class="fast",
        memory_class="light",
        scale_class="small",
        crs_semantics="wgs84",
        tags=["乡镇", "中心点", "坐标", "地名", "township", "街道"],
        output_semantic_type="text",
        result_size_policy="inline_small",
        failure_modes=["empty_result"],
        capabilities=["poi_query"],
    )
    def get_township_center(name: str, adcode: Union[str, int] = "") -> dict:
        hit = lookup_township_center(name, _to_str(adcode))
        if hit is None:
            return {
                "error": f"未找到乡镇中心点 '{name}'",
                "correction_hint": "中心点来自高德乡镇级地名，仅覆盖大陆；可用 get_local_admin_boundary 查区县替代。",
            }
        return hit
