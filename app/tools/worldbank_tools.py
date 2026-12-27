"""世界银行指标 → ISO-3 国界分级设色图层（Open-5 场景通用能力）。

- ``worldbank_choropleth``：按 World Bank Open Data API（免 Key）拉取指定指标在若干
  年份的「国家 × 年」数值，与国界面要素按 ISO-3 关联（``ISO_A3`` → ``ADM0_A3`` 回退，
  ``-99`` 视为缺失），为每个年份授权一个分级设色图层。**所有年份共用同一组断点 /
  色带 / 图例刻度**（断点取自各年数值的并集），缺失数据国家用中性灰；随后按数据
  范围取景，``swipe=true`` 时直接打开左右卷帘（左 = 首年份的历史快照、右 = 末年份
  的当前图），否则以 ``next_action`` 引导模型打开卷帘。

通用性：任意指标 / 年份 / 国界数据（缺省 Natural Earth 1:110m，可传 ref 或 URL）；
不 Mock——接口失败、指标无数据都如实返回。
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import re
from typing import Any, List, MutableMapping, Optional, Sequence, Tuple
from urllib.parse import quote, urlsplit

from pydantic import BaseModel, Field

from app.lib.cartography.quantile_breaks import class_breaks
from app.lib.cartography.thematic_spec import COLOR_PALETTES, resolve_thematic_colors
from app.lib.public_api_cache import cached_get_json
from app.services.data_fabric.security import DataFabricSecurity, DataFabricSecurityError
from app.tools.layer_authoring import author_layers
from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

JsonDict = MutableMapping[str, Any]

_WB = "https://api.worldbank.org/v2"
#: Natural Earth 1:110m Admin-0 countries（公有领域；官方仓库 GeoJSON，含 ISO_A3 / ADM0_A3）。
DEFAULT_BOUNDARIES_URL = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/"
    "ne_110m_admin_0_countries.geojson"
)
#: ISO-3 字段回退链（Natural Earth 的 ISO_A3 对法国/挪威等为 "-99"，回退 ADM0_A3）。
_ISO3_FIELDS = ("ISO_A3", "ADM0_A3", "iso_a3", "adm0_a3", "ISO3", "iso3")
#: 缺失数据的中性灰（H02 §B nodata 契约）。
NODATA_COLOR = "#c9c9c9"
_NODATA_LABEL = "无数据"
_DEFAULT_PALETTE = "Blues"
# scheme://user:pass@host — 失败文案不得回显 userinfo（凭证）。
_URL_USERINFO_RE = re.compile(r"//[^/\s@]+@")


def _finite(value: Any) -> Optional[float]:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def build_worldbank_url(indicator: str, year: int, per_page: int = 400) -> str:
    """World Bank ``country/all/indicator/{indicator}?date={year}``（单页取全部国家）。"""
    return (
        f"{_WB}/country/all/indicator/{quote(str(indicator), safe='.')}"
        f"?date={int(year)}&format=json&per_page={int(per_page)}"
    )


def parse_worldbank_payload(payload: Any) -> List[JsonDict]:
    """World Bank ``[metadata, rows]`` 响应 → ``[{iso3, country, year, value}]``（value 可为 None）。"""
    rows = payload[1] if isinstance(payload, list) and len(payload) >= 2 else payload
    out: List[JsonDict] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        country = row.get("country") if isinstance(row.get("country"), dict) else {}
        iso3 = str(row.get("countryiso3code") or country.get("id") or "").strip().upper()
        if len(iso3) != 3:
            continue  # 聚合区域（如 AFE「非洲东部和南部」）无 ISO-3，不参与国界关联
        year = _finite(row.get("date"))
        out.append({
            "iso3": iso3,
            "country": str(country.get("value") or iso3),
            "year": int(year) if year is not None else None,
            "value": _finite(row.get("value")),
        })
    return out


def payload_indicator_name(payload: Any) -> str:
    """World Bank 响应里的指标名（rows[0].indicator.value；缺席返回空串）。"""
    rows = payload[1] if isinstance(payload, list) and len(payload) >= 2 else payload
    for row in rows or []:
        if isinstance(row, dict) and isinstance(row.get("indicator"), dict):
            name = str(row["indicator"].get("value") or "").strip()
            if name:
                return name
    return ""


def iso3_of(props: JsonDict) -> Optional[str]:
    """国界要素属性 → ISO-3（回退链；``-99``/空视为缺失）。"""
    for key in _ISO3_FIELDS:
        raw = props.get(key)
        if isinstance(raw, str) and len(raw.strip()) == 3 and raw.strip().upper() != "-99":
            return raw.strip().upper()
    return None


def join_by_iso3(boundaries: JsonDict, rows: Sequence[JsonDict], value_field: str) -> JsonDict:
    """把 ``rows`` 的数值按 ISO-3 关联到国界要素（缺失 → None，图上为中性灰）。"""
    lookup = {r["iso3"]: r["value"] for r in rows}
    features = []
    matched = 0
    for feature in (boundaries.get("features") or []):
        props = dict((feature.get("properties") or {}))
        code = iso3_of(props)
        value = lookup.get(code) if code else None
        if value is not None:
            matched += 1
        new_props = {k: v for k, v in props.items() if isinstance(k, str)}
        new_props.update({"iso3": code, value_field: value})
        features.append({**feature, "properties": new_props})
    return {"type": "FeatureCollection", "features": features, "_matched": matched}


def shared_legend(
    field: str, breaks: Sequence[float], *, palette: str, title: str, unit: str = "",
) -> JsonDict:
    """所有年份共用的分级图例（断点 / 色带 / 标签一致；缺失数据中性灰）。"""
    colors = resolve_thematic_colors(palette, len(breaks) - 1, breaks=breaks, min_val=breaks[0], max_val=breaks[-1])
    labels = [f"{breaks[i]:g}–{breaks[i + 1]:g}" for i in range(len(breaks) - 1)]
    legend: JsonDict = {
        "type": "graduated",
        "field": field,
        "breaks": list(breaks),
        "palette": palette,
        "palette_colors": colors,
        "labels": labels,
        "method": "quantile",
        "title": title,
        "nodata": {"color": NODATA_COLOR, "label": _NODATA_LABEL},
    }
    if unit:
        legend["unit"] = unit
    return legend


class WorldbankChoroplethArgs(BaseModel):
    indicator: str = Field(..., description="World Bank 指标代码，如 EG.FEC.RNEW.ZS（可再生能源消费占比）、SP.URB.TOTL.IN.ZS")
    years: List[int] = Field(..., description="年份列表（每个年份一个图层），如 [2000, 2021]")
    boundaries: Optional[Any] = Field(default=None, description="国界面要素：ref:xxx / GeoJSON / URL；缺省 Natural Earth 1:110m 国家")
    classes: int = Field(default=5, description="分级数（各年份共用同一组断点）")
    palette: str = Field(
        default=_DEFAULT_PALETTE,
        description="分级色带（各年份共用）：Blues / Greens / Oranges / Purples / Reds / YlOrRd / Viridis / Plasma 等 COLOR_PALETTES 名",
    )
    layer_prefix: str = Field(default="wb", description="图层 id 前缀（每层为 {prefix}-{year}）")
    unit: str = Field(default="%", description="数值单位（仅用于图例）")
    title: Optional[str] = Field(
        default=None,
        description="图层短名（不含年份；年份自动前置，如『2000 可再生能源消费占比』），缺省取指标名主名",
    )
    swipe: bool = Field(
        default=False,
        description=(
            "用户要求左右卷帘 / 对比时置 true：本工具直接打开卷帘场景（左=首个年份、右=末个年份，"
            "平移缩放联动）并下发数据范围视角，无需再调 webgis_comparison_open 或视角工具"
        ),
    )


def short_indicator_title(title: Optional[str], indicator_name: str, code: str) -> str:
    """图层短名：显式 ``title`` 优先；否则指标名括号前的主名；再否则指标代码。"""
    base = (title or "").strip() or indicator_name or code
    return (base.split(" (")[0].strip() or code)[:40]


#: 取景画布提示（对比工作区常见尺寸）与占幅：全球数据按此落到一屏。
_WORLD_CANVAS = (1050, 840)
_WORLD_FILL = 0.98


async def open_swipe_scene(
    session_id: str, *, left_layer: JsonDict, right_layer_id: str,
) -> Tuple[JsonDict, Optional[JsonDict]]:
    """经注册表调用 ``webgis_comparison_open``（与模型直调同一通道）打开左右卷帘。

    左 = 只含首年份层的那一版 MapSpec（后续层提交时自动留下的历史 checkpoint），
    右 = 当前 MapSpec；两侧各按图层族过滤，各只剩自己年份的一层。checkpoint 不可
    用时退回 ``current`` + 族过滤。返回 ``(comparison 摘要, set_comparison 命令)``。
    """
    from app.agent_pi_bridge import try_get_tool_registry

    registry = try_get_tool_registry()
    if registry is None or not registry.has("webgis_comparison_open"):
        return {"opened": False, "error": "webgis_comparison_open 不可用，卷帘未打开"}, None

    def _args(left_source: JsonDict) -> JsonDict:
        return {
            "kind": "swipe",
            "left": {"source": dict(left_source), "family": left_layer.get("layer_id")},
            "right": {"source": {"kind": "current"}, "family": right_layer_id},
            "sync": {"pan": True, "zoom": True, "bearing": True, "pitch": True, "time": False},
        }

    def _failed(res: Any) -> Optional[str]:
        if not isinstance(res, dict) or not res.get("ok"):
            message = res.get("error") or res.get("message") if isinstance(res, dict) else res
            return str(message)[:200]
        bad = [v for v in res.get("verifications") or [] if isinstance(v, dict) and v.get("status") != "verified"]
        if bad:
            return "; ".join(f"{v.get('view_id')}: {v.get('status')} {v.get('code') or ''}".strip() for v in bad)[:200]
        return None

    revision = left_layer.get("mutation_revision")
    attempts: List[Tuple[str, JsonDict]] = []
    if isinstance(revision, int) and not isinstance(revision, bool):
        attempts.append(("checkpoint", {"kind": "checkpoint", "map_revision": revision}))
    attempts.append(("current", {"kind": "current"}))
    errors: List[str] = []
    for label, source in attempts:
        try:
            res = await registry.dispatch("webgis_comparison_open", _args(source), session_id=session_id)
        except Exception as exc:  # noqa: BLE001 — 失败如实披露，继续尝试下一来源
            errors.append(f"{label}: {type(exc).__name__}: {exc}"[:200])
            continue
        problem = _failed(res)
        if problem is None and isinstance(res, dict):
            params = res.get("params") or {}
            return {
                "opened": True,
                "kind": "swipe",
                "left": {"family": left_layer.get("layer_id"), "source": dict(source)},
                "right": {"family": right_layer_id, "source": {"kind": "current"}},
                "scene_id": params.get("scene_id"),
                "scene_version": params.get("scene_version"),
                "verifications": [
                    {k: v.get(k) for k in ("view_id", "status", "code", "source_kind", "family")}
                    for v in res.get("verifications") or [] if isinstance(v, dict)
                ],
            }, {"command": res.get("command") or "set_comparison", "params": params}
        errors.append(f"{label}: {problem}")
    return {"opened": False, "error": "；".join(errors)[:400]}, None


def boundary_request_url(boundaries: Any) -> str:
    """调用方 http(s) 国界 URL；否则缺省 Natural Earth（两者都要过 SSRF 门）。"""
    if isinstance(boundaries, str) and boundaries.strip().startswith("http"):
        return boundaries.strip()
    return DEFAULT_BOUNDARIES_URL


def _boundary_block_message(exc: DataFabricSecurityError) -> str:
    """与国界拉取失败同一形态。去掉 URL userinfo，避免凭证进入工具结果。"""
    detail = _URL_USERINFO_RE.sub("//", str(exc)).strip() or "地址未通过安全校验"
    return f"国界数据不可用：{detail}"


def _boundary_proxy_allowlist() -> frozenset[str]:
    """显式代理下允许经代理解析的国界域名白名单（默认仅官方 Natural Earth 主机）。"""
    default_host = (urlsplit(DEFAULT_BOUNDARIES_URL).hostname or "").strip().lower()
    hosts = {default_host} if default_host else set()
    for item in os.environ.get("WORLDBANK_BOUNDARIES_PROXY_ALLOWLIST", "").split(","):
        h = item.strip().lower()
        if h:
            hosts.add(h)
    return frozenset(hosts)


def _boundary_block_reason(url: str) -> Optional[str]:
    """返回 None=放行 / 用户可读拒绝原因（已脱敏，不回显带 userinfo URL）。"""
    try:
        DataFabricSecurity.validate_url(url, allow_private=False)
    except DataFabricSecurityError as exc:
        return _boundary_block_message(exc)
    # F364：显式出站代理下目标域名由代理解析（SafeResolver 只能钉代理主机），
    # 无法校验代理侧 DNS —— 与 data_fabric 拒绝代理侧未校验 DNS 的策略对齐，
    # 仅允许显式白名单域名；未配置代理时维持逐跳 validate_url + redirect_gate。
    from app.core.config import settings

    proxy = getattr(settings, "HTTPS_PROXY", None) or getattr(settings, "HTTP_PROXY", None)
    if proxy:
        host = (urlsplit(url).hostname or "").strip().lower()
        if not host or host not in _boundary_proxy_allowlist():
            return (
                "国界数据不可用：已配置出站代理（proxy-side DNS 不可由应用钉扎），"
                "目标域名不在国界代理白名单内"
            )
    return None


def _boundary_redirect_gate(target: str) -> Optional[str]:
    """``tracked_provider_get`` 逐跳重定向门：每一跳重过 SSRF + 代理白名单。"""
    return _boundary_block_reason(target)


def _blocked_boundary_url(url: str) -> Optional[dict]:
    """``validate_url(..., allow_private=False)`` + 代理白名单。拒绝时不发起请求。"""
    reason = _boundary_block_reason(url)
    if reason is not None:
        return {"success": False, "code": "api_unavailable", "message": reason}
    return None


async def load_remote_boundaries(boundaries: Any = None) -> dict:
    """校验并拉取国界 FeatureCollection（调用方 URL 与缺省 Natural Earth 同一条路径）。

    成功：``{"success": True, "fc", "boundaries_source"}``。
    SSRF 或拉取失败：``{"success": False, "code": "api_unavailable", "message"}``，
    且拒绝时不调用 ``cached_get_json``。
    """
    url = boundary_request_url(boundaries)
    blocked = _blocked_boundary_url(url)
    if blocked is not None:
        return blocked
    raw = await cached_get_json(
        "natural-earth", url, ttl_s=86400, timeout=60, json_content_type=None,
        redirect_gate=_boundary_redirect_gate,
    )
    if isinstance(raw, dict) and isinstance(raw.get("features"), list):
        return {"success": True, "fc": raw, "boundaries_source": url}
    return {
        "success": False,
        "code": "api_unavailable",
        "message": f"国界数据不可用：{(raw or {}).get('error') if isinstance(raw, dict) else '非 FeatureCollection'}",
    }


def register_worldbank_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="worldbank_choropleth",
        description=(
            "公开世界银行数据（免 Key）：拉取指定指标在若干年份的各国数值，与国界按 "
            "ISO-3 关联，为每个年份生成一个分级设色图层——各年份共用同一组断点/色带/"
            "图例刻度（可直接公平对比），缺失数据国家显示中性灰。适用于跨年对比、"
            "卷帘/双窗格对比的底稿；用户要卷帘对比时传 swipe=true，本工具会直接打开"
            "卷帘场景并取景，无需再调对比 / 视角工具。"
        ),
        tier=2,
        domains=["statistics", "cartography"],
        capabilities=["thematic_cartography"],
        args_model=WorldbankChoroplethArgs,
        side_effect="state_mutation",
        deterministic=True,
        network=True,
        latency_class="slow",
        memory_class="medium",
        scale_class="medium",
        output_semantic_type="json",
        result_size_policy="inline_small",
        tags=("世界银行", "世界发展指标", "分级设色", "choropleth", "国家对比", "worldbank", "ISO3", "卷帘"),
        failure_modes=("invalid_args", "api_unavailable", "no_data", "authoring_failed"),
    )
    async def worldbank_choropleth(
        indicator: str,
        years: List[int],
        boundaries: Optional[Any] = None,
        classes: int = 5,
        palette: str = _DEFAULT_PALETTE,
        layer_prefix: str = "wb",
        unit: str = "%",
        title: Optional[str] = None,
        swipe: bool = False,
        session_id: str = "",
    ) -> dict:
        code = str(indicator).strip()
        if not code:
            return {"success": False, "code": "invalid_args", "message": "indicator 不能为空"}
        years = sorted({int(y) for y in years or []})
        if not years:
            return {"success": False, "code": "invalid_args", "message": "years 不能为空"}
        if len(years) > 6:
            return {"success": False, "code": "invalid_args", "message": "一次最多 6 个年份（每层一次对比窗格）"}
        k = max(2, min(int(classes), 8))

        # 调用方国界 URL 在任何 cached_get_json 之前过 SSRF 门（私网/元数据/坏 scheme）。
        # 缺省 Natural Earth 在下方 load_remote_boundaries 里同一函数校验。
        if isinstance(boundaries, str) and boundaries.strip().startswith("http"):
            blocked = _blocked_boundary_url(boundaries.strip())
            if blocked is not None:
                return blocked

        # 1) World Bank：各年份数值（短时缓存；同用例复跑不打接口）
        rows_by_year: dict[int, List[JsonDict]] = {}
        urls: dict[int, str] = {}
        indicator_name = ""
        for year in years:
            url = build_worldbank_url(code, year)
            urls[year] = url
            raw = await cached_get_json("worldbank", url, timeout=40)
            if isinstance(raw, dict) and "error" in raw:
                return {"success": False, "code": "api_unavailable", "message": f"World Bank 请求失败：{raw.get('error')}"}
            rows = parse_worldbank_payload(raw)
            rows_by_year[year] = rows
            if year == years[0]:
                indicator_name = payload_indicator_name(raw)
        union = [r["value"] for rows in rows_by_year.values() for r in rows if r["value"] is not None]
        if not union:
            return {"success": False, "code": "no_data", "message": f"World Bank 指标 {code} 在 {years} 年无任何国家数值"}

        # 2) 国界：ref / 内联 GeoJSON / URL（缺省 Natural Earth 1:110m）
        fc: Optional[JsonDict] = None
        boundaries_source = ""
        if isinstance(boundaries, dict) and isinstance(boundaries.get("features"), list):
            fc = boundaries
            boundaries_source = "inline/ref GeoJSON"
        elif isinstance(boundaries, str) and boundaries.strip().startswith("ref:") and session_id:
            from app.services.session_data import session_data_manager

            data = await session_data_manager.get(session_id, boundaries.strip())
            if isinstance(data, dict) and isinstance(data.get("features"), list):
                fc = data
                boundaries_source = boundaries.strip()
        if fc is None:
            # 调用方 URL 与缺省 Natural Earth：validate_url 通过后才 cached_get_json。
            loaded = await load_remote_boundaries(boundaries)
            if not loaded.get("success"):
                return loaded
            fc = loaded["fc"]
            boundaries_source = loaded["boundaries_source"]

        # 数据质量门禁对自相交多边形是 BLOCK（Natural Earth 1:110m 就有个别国家
        # 不合法）：先按门禁指定的修复路径 make_valid，再关联上图；如实记录修复统计。
        fc, boundary_repairs = await asyncio.to_thread(repair_boundaries, fc)
        if not fc.get("features"):
            return {"success": False, "code": "no_data", "message": "国界数据修复后无任何面要素"}

        # 3) 共用断点 + 逐年份图层
        breaks = class_breaks(sorted(union), k)
        palette_warnings: List[str] = []
        if palette not in COLOR_PALETTES:
            palette_warnings.append(f"色带 {palette!r} 不受支持，已回退为 YlOrRd")
        value_field = "value"
        short = short_indicator_title(title, indicator_name, code)
        specs: List[JsonDict] = []
        stats: dict[int, JsonDict] = {}
        for year in years:
            joined = join_by_iso3(fc, rows_by_year[year], value_field)
            vals = [f["properties"][value_field] for f in joined["features"] if f["properties"][value_field] is not None]
            stats[year] = {
                "matched_countries": joined["_matched"],
                "missing_countries": len(joined["features"]) - joined["_matched"],
                "min": min(vals) if vals else None,
                "max": max(vals) if vals else None,
            }
            layer_id = f"{layer_prefix}-{year}"
            # 年份前置：对比控制条 / 图例标题会被截断，年份必须留在可见的前缀里。
            layer_name = f"{year} {short}"
            legend = shared_legend(value_field, breaks, palette=palette, unit=unit, title=layer_name)
            specs.append({
                "role": f"choropleth_{year}",
                "layer": {
                    "id": layer_id, "name": layer_name, "source": f"{layer_id}-source", "type": "fill",
                    "paint": {"opacity": 0.85, "strokeColor": "#6b7280", "strokeWidth": 0.4},
                    "legend_spec": legend,
                },
                "source_data": {"geojson": joined_minus(joined), "legend_spec": legend, "algorithm": "worldbank_choropleth"},
            })
        result: JsonDict = {
            "success": True,
            "indicator": code,
            "indicator_name": indicator_name,
            "years": years,
            "breaks": breaks,
            "stats": stats,
            "api_urls": urls,
            "boundaries_source": boundaries_source,
            "boundary_repairs": boundary_repairs,
            "summary": (
                f"{code}（{', '.join(str(y) for y in years)}）：{len(fc.get('features') or [])} 个国家/地区"
                + (f"（其中 {boundary_repairs['repaired']} 个几何经 make_valid 修复）" if boundary_repairs["repaired"] else "")
                + "；".join(
                    f"{y} 年 {stats[y]['matched_countries']} 国有值（{stats[y]['min']:g}–{stats[y]['max']:g}{unit}）"
                    if stats[y]["matched_countries"] else f"{y} 年无值"
                    for y in years
                )
                + "；各年份共用断点 " + " / ".join(f"{b:g}" for b in breaks) + f"，缺失国家为中性灰（{NODATA_COLOR}）。"
            ),
        }
        if palette_warnings:
            result["warnings"] = list(palette_warnings)
        if not session_id:
            result.setdefault("warnings", []).append("缺少 session_id：未授权图层")
            return result
        authored = await author_layers(session_id, specs)
        # 不回传顶层 result_ref / runtime_patch：单 ref 只能绑定其中一个年份层，
        # 调度缝把它提升为 geojson_ref 会让前端多挂一条与 MapSpec 层重复的挂载行；
        # 各年份层已随 mapspec 进 MapSpec 并由图层族（层 id）过滤参与卷帘。
        result.update({
            "layer_ids": authored["layer_ids"],
            "layers": authored["layers"],
            "commands": list(authored["commands"]),
            "mapspec": authored["mapspec"],
            "mapspec_fingerprint": authored["mapspec_fingerprint"],
            "mutation_revision": authored["mutation_revision"],
            "authoring_failures": authored["failures"],
        })
        if authored["failures"] and not authored["layers"]:
            result["success"] = False
            result["code"] = "authoring_failed"
            return result

        # 数据范围取景（按 Web Mercator 屏幕占比；全球数据 → 一屏看全世界）。
        from app.tools.layer_authoring import coords_bbox, fly_to_command, geojson_coords, view_for_bbox_webmercator

        camera: Optional[JsonDict] = None
        extent = coords_bbox(geojson_coords(fc))
        if extent is not None:
            view = view_for_bbox_webmercator(extent, canvas=_WORLD_CANVAS, fill=_WORLD_FILL)
            camera = await fly_to_command(session_id, view)
            result["view"] = {"center": [view[0], view[1]], "zoom": view[2], "bbox": extent}
        layer_ids = [lid for lid in authored["layer_ids"] if isinstance(lid, str)]
        scene_cmd: Optional[JsonDict] = None
        if swipe and len(layer_ids) >= 2:
            comparison, scene_cmd = await open_swipe_scene(
                session_id, left_layer=authored["layers"][0], right_layer_id=layer_ids[-1],
            )
            result["comparison"] = comparison
            # 顺序：先开卷帘，后取景。前端把左窗格绑到历史来源时会卸载主图，
            # 指令处理器在分离宿主就位前原地等待 —— 相机指令落在它（此刻的
            # 主视图）上，而不是即将卸载的主图上。
            if scene_cmd:
                result["commands"].append(scene_cmd)
        if camera:
            result["commands"].append(camera)
        if len(layer_ids) >= 2:
            if swipe and (result.get("comparison") or {}).get("opened"):
                result["next_action"] = _wrapped_up_action(layer_ids, years, short)
            else:
                result["next_action"] = _model_open_action(layer_ids, years, authored["layers"][0].get("mutation_revision"))
        elif swipe:
            result.setdefault("warnings", []).append("授权成功的图层不足 2 个，未打开卷帘")
        return result


#: 跨图层对比的预期结论：两个年份是独立授权的层，比较框架按 family / data_ref 判定
#: 可比性，必然给出 not_comparable —— 提前告知模型，免得它当错误去「修」。
_EXPECTED_NOT_COMPARABLE = "两个年份是独立图层，comparability 必然报 not_comparable（family/data_ref 不同），这是预期结论而非错误"


def _model_open_action(layer_ids: List[str], years: List[int], revision: Any) -> JsonDict:
    """卷帘未由工具打开：引导模型调一次 ``webgis_comparison_open``（左 = 首年份层的历史快照）。"""
    left: JsonDict = {"family": layer_ids[0]}
    left["source"] = (
        {"kind": "checkpoint", "map_revision": revision}
        if isinstance(revision, int) and not isinstance(revision, bool)
        else {"kind": "current"}
    )
    return {
        "tool": "webgis_comparison_open",
        "arguments": {
            "kind": "swipe",
            "left": left,
            "right": {"source": {"kind": "current"}, "family": layer_ids[-1]},
            "sync": {"pan": True, "zoom": True, "bearing": True, "pitch": True, "time": False},
        },
        "instruction": (
            f"左={years[0]}（只有首年份层的历史快照）、右={years[-1]}（当前）共用同一色带/断点；"
            "调用 webgis_comparison_open(kind='swipe') 打开左右卷帘，平移缩放联动（数据范围视角已下发，"
            "卷帘宿主会继承主图相机）。若 verifications 报 checkpoint_unavailable，把 left.source 换成 "
            "{\"kind\": \"current\"} 重试。打开后直接作答，不要 inspect/configure/cartography_status："
            f"{_EXPECTED_NOT_COMPARABLE}；系统无球体投影。"
        ),
    }


def _wrapped_up_action(layer_ids: List[str], years: List[int], short: str) -> JsonDict:
    """卷帘已由工具打开：只引导收尾（一次 map product），并拦住会引发循环的检视调用。"""
    return {
        "tool": "webgis_map_product",
        "arguments": {"layer_ids": layer_ids, "title": f"{short}：{years[0]} 与 {years[-1]} 卷帘对比"},
        "instruction": (
            f"卷帘已由本工具打开并取景（左={years[0]} 历史快照、右={years[-1]} 当前图，平移缩放联动）。"
            "如需收尾只调用一次 webgis_map_product（可再 finalize_display），随后直接用文字作答。"
            "不要调用 webgis_comparison_open/configure/inspect、webgis_view_set、webgis_cartography_status："
            f"{_EXPECTED_NOT_COMPARABLE}；系统无球体投影，Web Mercator 的全球取景已是可用视角。"
        ),
    }


def repair_boundaries(fc: JsonDict) -> Tuple[JsonDict, JsonDict]:
    """国界面几何 make_valid（数据质量门禁对自相交是 BLOCK，这是其指定修复路径）。

    只保留面部分：``make_valid`` 可能把自相交环拆成「面 + 线」的 GeometryCollection，
    线对设色层无用。属性原样保留；空几何要素剔除。返回 ``(fc, 统计)``。
    """
    import shapely
    from shapely.geometry import mapping, shape
    from shapely.ops import unary_union

    stats: JsonDict = {"checked": 0, "invalid": 0, "repaired": 0, "dropped": 0}
    features: List[JsonDict] = []
    for feat in fc.get("features") or []:
        stats["checked"] += 1
        try:
            geom = shape(feat["geometry"]) if feat.get("geometry") else None
        except (AttributeError, KeyError, TypeError, ValueError):
            geom = None
        if geom is None or geom.is_empty:
            stats["dropped"] += 1
            continue
        invalid = not geom.is_valid
        if invalid:
            stats["invalid"] += 1
            geom = shapely.make_valid(geom)
        if geom.geom_type == "GeometryCollection":
            parts = [g for g in geom.geoms if g.geom_type in ("Polygon", "MultiPolygon")]
            if not parts or geom.is_empty:
                stats["dropped"] += 1
                continue
            geom = unary_union(parts)
        elif geom.geom_type not in ("Polygon", "MultiPolygon"):
            stats["dropped"] += 1
            continue
        if invalid:
            stats["repaired"] += 1
        features.append({**feat, "geometry": mapping(geom)})
    return {"type": "FeatureCollection", "features": features}, stats


def joined_minus(joined: JsonDict) -> JsonDict:
    """去掉内部统计键后的 FeatureCollection。"""
    return {"type": "FeatureCollection", "features": list(joined.get("features") or [])}
