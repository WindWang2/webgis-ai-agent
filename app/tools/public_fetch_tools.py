"""通用公开 JSON API 取数工具（第二批公开 API 场景：Open-6 ~ Open-10）。

背景：CityBikes 共享单车、NASA EONET、wheretheiss.at、Wikipedia GeoSearch/Summary、
OpenTopoData 等免 Key 公开接口没有也不应各自平铺专用工具——它们共享同一条
「HTTPS JSON 取回 → 会话工作区落盘 → execute_python 变换 → geojson ref 上图」管线。
本模块提供**唯一的通用取数缝**（与具体 provider/场景无关）：

- 安全：仅 https；主机必须在**公开取数白名单**内（内置免 Key 公开数据源
  清单，``DATA_FABRIC_PUBLIC_HOSTS`` 环境变量可扩展——扩面属运维配置）；
  ``DataFabricSecurity.validate_url`` SSRF 全门（私网/环回/IMDS/DNS 解析
  失败一律 fail-closed）；重定向**逐跳过门**（白名单外/私网目标拒绝不跟随，
  跳数有帽），与 data_fabric 同一纪律；
- 取回：``cached_get_json`` —— UA/熔断/限流/超时（``tracked_provider_get``）+
  **传输层字节帽**（Content-Length 预检 + 有界读，超帽在解析前 typed 拒绝）+
  进程内 TTL 缓存 + 可选 ``PUBLIC_API_CACHE_DIR`` 落盘（QA 复跑免打爆外部接口）；
- 交付：载荷**始终**写入会话 Python 工作区 ``fetched/<slug>.json``（bounded 字节帽，
  超帽 typed 失败绝不交付截断的坏 JSON），返回路径/字节数/shape 摘要/有界样本 —
  模型据此规划 execute_python 变换，无需猜测载荷结构。

反模式防线：本工具**不**替代专用工具（worldbank/gbif/weather/osrm/geocode 等
已带语义变换与直接上图）；它是无专用工具时的通用取数缝。错误一律 typed 如实
披露，绝不静默空结果或伪造数据。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any, MutableMapping, Optional
from urllib.parse import urlparse

from app.core.ssrf_http import is_public_data_host
from app.lib.public_api_cache import cached_get_json, cached_get_text
from app.services.data_fabric.security import DataFabricSecurity, DataFabricSecurityError
from app.services.python_exec.workspace import (
    WorkspaceError,
    ensure_workspace,
    resolve_workspace_path,
)
from app.tools.registry import ToolRegistry, tool

logger = logging.getLogger(__name__)

JsonDict = MutableMapping[str, Any]

#: 序列化后载荷字节帽（CityBikes 全城 ~1MB、EONET 60 事件带全时间步 ~几百 KB；
#: 16 MiB 足以覆盖公开 API 单页响应，超出必是异常用途）。
MAX_PAYLOAD_BYTES = 16 * 1024 * 1024
#: shape 摘要样本字符帽（够模型判断结构，不灌满上下文）。
_SAMPLE_CHARS = 600
#: shape 摘要键名列举帽。
_MAX_KEYS = 24
#: 文件名 slug 允许字符（防路径遍历；写盘前再过 resolve_workspace_path 收容）。
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")

#: 已知数据源标签 → 自有主机（后缀匹配）。R4 review F161：``provider`` 是 LLM
#: 可控参数，而它直接成为缓存键 / 限流桶 / 熔断状态键——任意字符串 = 无限铸造
#: 新桶（绕过按 provider 的限流；内存按 provider 永久建键）。只有「已知标签 +
#: 其自有主机」才按标签分桶（与专用工具共享同一限流 / 熔断 / 缓存桶，行为与
#: 既往一致）；其余一律回落为 URL 主机名分桶（工具文档的缺省语义）并以
#: warnings 显式披露——标签既不能无限铸造，也不能跨主机劫持别的 provider 的
#: 熔断态（如借 ``amap`` 标签打失败请求熔断地理编码）。
_KNOWN_PROVIDER_HOSTS: dict[str, tuple[str, ...]] = {
    "amap": ("restapi.amap.com",),
    "baidu": ("api.map.baidu.com",),
    "tianditu": ("tianditu.gov.cn",),
    "overpass": ("overpass-api.de", "overpass.kumi.systems", "overpass.private.coffee", "maps.mail.ru"),
    "nominatim": ("nominatim.openstreetmap.org",),
    "gbif": ("api.gbif.org",),
    "osrm": ("router.project-osrm.org",),
    "open-meteo": ("api.open-meteo.com",),
    "rainviewer": ("rainviewer.com",),
    "rainviewer-api": ("api.rainviewer.com",),
    "natural-earth": ("raw.githubusercontent.com",),
    "worldbank": ("api.worldbank.org",),
}


def resolve_provider_bucket(provider: Any, host: str) -> tuple[str, list[str]]:
    """``provider`` 实参 → (熔断 / 缓存 / 限流桶标签, warnings)（F161）。

    - 空 / 空白 → 主机名（缺省语义，无告警）；
    - 已知标签且 URL 主机是其自有主机 → 沿用标签（大小写 / 首尾空白归一）；
    - 其余（未知标签、已知标签打在别家主机、非字符串）→ 主机名 + 显式告警，
      绝不静默替换，也绝不把任意字符串放行成新桶。
    """
    host_label = host.casefold()
    if not isinstance(provider, str):
        if provider is None or provider == "":
            return host, []
        return host, [f"provider 实参须为字符串（收到 {type(provider).__name__}），已按主机名 {host!r} 分桶"]
    label = provider.strip().casefold()
    if not label or label == host_label:
        return label or host, []
    suffixes = _KNOWN_PROVIDER_HOSTS.get(label)
    if suffixes and any(host_label == s or host_label.endswith("." + s) for s in suffixes):
        return label, []
    return host, [(
        f"provider 标签 {label[:40]!r} 未采纳：仅已知数据源标签（如 osrm/gbif/nominatim）"
        f"在其自有主机上生效，已按 URL 主机名 {host!r} 分桶"
    )]


def validate_fetch_url(url: str) -> tuple[Optional[str], Optional[str]]:
    """https-only + 白名单门 + SSRF 全门。返回 ``(规范化 url, 错误消息)``。"""
    if not isinstance(url, str) or not url.strip():
        return None, "url 必须是非空字符串"
    cleaned = url.strip()
    if len(cleaned) > 2048:
        return None, "url 超长（>2048）"
    if not cleaned.lower().startswith("https://"):
        return None, "仅允许 https:// 公开接口（明文 http 与 file/内网 scheme 一律拒绝）"
    # 公开取数白名单门（ADR-0357）：通用缝只服务内置免 Key 公开数据源清单
    # （DATA_FABRIC_PUBLIC_HOSTS 可扩展）；语义变换型专用工具（worldbank/
    # gbif/weather/osrm/geocode…）不走本缝。清单内容被
    # tests/unit/test_public_fetch_boundary.py 逐项钉住。
    hostname = (urlparse(cleaned).hostname or "").lower()
    if not hostname or not is_public_data_host(hostname):
        return None, (
            f"主机 {hostname or '(无法解析)'} 不在公开取数白名单内：本工具仅服务"
            "内置免 Key 公开数据源（部署方可用环境变量 DATA_FABRIC_PUBLIC_HOSTS 扩展）；"
            "专用语义工具（worldbank/gbif/weather/osrm/geocode 等）请直接使用"
        )
    try:
        DataFabricSecurity.validate_url(cleaned, allow_private=False)
    except DataFabricSecurityError as exc:
        return None, f"SSRF 防线拒绝：{exc}"
    except Exception as exc:  # noqa: BLE001 — DNS 不可解析等按不可用如实披露
        return None, f"URL 校验失败：{exc}"
    return cleaned, None


def slugify_save_as(raw: str, url: str) -> str:
    """``save_as`` 归一化为安全文件名（无扩展名补 .json；缺省取 URL sha 前 12 位）。"""
    if raw and raw.strip():
        slug = _SLUG_RE.sub("_", raw.strip())
        # 「..」段压平——斜杠虽已转成下划线、遍历在形上不可能，但扁平名里
        # 不留父目录语义的残留片段（resolve_workspace_path 收容之外的深度防线）。
        while ".." in slug:
            slug = slug.replace("..", "_")
        slug = re.sub(r"_+", "_", slug).strip("._")[:64]
        if slug:
            if not slug.endswith(".json"):
                slug = f"{slug}.json"
            return slug
    digest = hashlib.sha256(url.encode()).hexdigest()[:12]
    return f"fetch_{digest}.json"


def shape_summary(data: Any) -> JsonDict:
    """载荷结构摘要：顶层类型 + 键名/长度 + 首个数组字段长度（有界）。"""
    if isinstance(data, list):
        summary: JsonDict = {"type": "array", "length": len(data)}
        if data and isinstance(data[0], dict):
            summary["item_keys"] = sorted(str(k) for k in data[0].keys())[:_MAX_KEYS]
        return summary
    if isinstance(data, dict):
        summary = {"type": "object", "keys": sorted(str(k) for k in data.keys())[:_MAX_KEYS]}
        for key, value in data.items():
            if isinstance(value, list):
                summary["first_array_field"] = str(key)
                summary["first_array_length"] = len(value)
                if value and isinstance(value[0], dict):
                    summary["first_array_item_keys"] = sorted(str(k) for k in value[0].keys())[:_MAX_KEYS]
                break
        return summary
    return {"type": type(data).__name__}


def bounded_sample(data: Any) -> str:
    """结构样本（数组取首元素，对象整体）截断到 ``_SAMPLE_CHARS``。"""
    target = data[0] if isinstance(data, list) and data else data
    try:
        text = json.dumps(target, ensure_ascii=False)
    except (TypeError, ValueError):
        return ""
    return text[:_SAMPLE_CHARS]


async def write_payload_to_workspace(
    session_id: str, filename: str, payload_bytes: bytes
) -> tuple[Optional[str], Optional[str]]:
    """原子写入会话工作区 ``fetched/<filename>``。返回 ``(工作区相对路径, 错误)``。"""
    try:
        root = await _ensure_workspace_async(session_id)
        rel = f"fetched/{filename}"
        dest = resolve_workspace_path(root, rel, allow_internal=False)
        # F310：公开抓取写盘纳入工作区累计配额（文件数 + 字节数），防反复命中
        # 缓存以不同 save_as 写满磁盘。覆盖已有文件只计增量字节、不增文件数。
        import asyncio as _asyncio

        from app.services.python_exec.models import PythonExecLimits
        from app.services.python_exec.workspace import enforce_workspace_quota

        existing_size = 0
        try:
            if dest.is_file():
                existing_size = dest.stat().st_size
        except OSError:
            existing_size = 0
        await _asyncio.to_thread(
            enforce_workspace_quota,
            root,
            PythonExecLimits(),
            incoming_bytes=max(0, len(payload_bytes) - existing_size),
            incoming_files=0 if existing_size else 1,
        )
        await _makedirs_async(dest.parent)
        # 同目录临时文件 + rename：读方（execute_python）绝不看到半写文件。
        fd, tmp_name = tempfile.mkstemp(dir=str(dest.parent), prefix=".fetch_", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(payload_bytes)
            os.replace(tmp_name, dest)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError as exc:
                logger.warning("failed to remove temporary fetch payload %s: %s", tmp_name, exc)
            raise
        return rel, None
    except WorkspaceError as exc:
        code = getattr(exc, "code", "") or ""
        return None, f"工作区写入失败（{code}）：{exc}" if code else f"工作区写入失败：{exc}"
    except OSError as exc:
        return None, f"工作区写入 IO 失败：{exc}"


async def _ensure_workspace_async(session_id: str) -> Path:
    import asyncio

    return await asyncio.to_thread(ensure_workspace, session_id)


async def _makedirs_async(path: Path) -> None:
    import asyncio

    await asyncio.to_thread(path.mkdir, parents=True, exist_ok=True)


def register_public_fetch_tools(registry: ToolRegistry) -> None:
    @tool(
        registry,
        name="fetch_external_json",
        description=(
            "通用公开 JSON API 取数（免 Key 公开接口专用，后端代理）：HTTPS+白名单"
            "+SSRF 防线取回内置公开数据源清单内的 JSON 接口，写入会话工作区 fetched/"
            "并返回路径/结构摘要。"
            "\n何时用：CityBikes/NASA EONET/ISS 遥测/Wikipedia/OpenTopoData 等"
            "**没有专用工具**且在白名单内的公开 JSON API —— 取回后用 execute_python 读取"
            "工作区文件做变换、生成 geojson 再上图。"
            "\n何时不用：(1) 已有专用工具（worldbank/gbif/weather/osrm/geocode/overpass"
            "等——它们带语义变换且直接上图）；(2) 非 JSON 响应（二进制/瓦片/HTML）；"
            "(3) 白名单外/内网/私有地址（白名单与 SSRF 防线必拒；部署方可用"
            " DATA_FABRIC_PUBLIC_HOSTS 扩展白名单）。"
            "\n关键约束：仅 https；主机须在白名单内；重定向逐跳过门（白名单外不跟随）；"
            "载荷上限 16 MiB；响应带 TTL 缓存（重复 URL 不重复打外部接口）；"
            "失败 typed 披露（HTTP 状态/限流/超时），绝不返回伪造数据。"
        ),
        tier=2,
        domains=["dataset"],
        capabilities=["data_source_pipeline"],
        cost="light",
        # Open-6 r5-r9 流产流行病学主根因（修复）：本工具误标 artifact_creation
        # ∈ 进展追踪 mutation 集——只读取数每发一次推进 no-progress 硬停连击，
        # 长链路分析（取数→处理→上图，图在最后几步才变）被结构性错杀。
        # 词表先例：fetch_dem 同款「远程取数+工作区物化」即 cacheable_read；
        # artifact_creation 专属导出/报告类用户可见产物。data_mutations 如实
        # 保留 artifact_write（物化事实），进展分类归读。
        side_effect="cacheable_read",
        data_mutations=["artifact_write"],
        network=True,
        deterministic=False,
        latency_class="medium",
        memory_class="light",
        scale_class="small",
        result_size_policy="bounded",
        output_semantic_type="json",
        param_descriptions={
            "url": "完整 https URL（含 query string；单 URL 上限 2048 字符；主机须在公开取数白名单内）",
            "provider": (
                "可选：已知数据源标签（osrm/gbif/nominatim 等），仅在其自有主机上生效——"
                "同标签共享限流、熔断与缓存；缺省按 URL 主机名分桶。未采纳的标签按主机名"
                "分桶并在 warnings 中披露"
            ),
            "ttl_s": "可选：缓存 TTL 秒（默认 3600；实时遥测类应传小值如 30-120）",
            "save_as": "可选：工作区文件名 slug（缺省按 URL 哈希；非法字符归一化）",
            "session_id": "会话 id（dispatch 自动注入）",
        },
        examples=[
            "取 CityBikes 全城实时站点：fetch_external_json(url='https://api.citybik.es/v2/networks/velib', save_as='citybikes_velib')",
            "取 NASA EONET 活跃事件：fetch_external_json(url='https://eonet.gsfc.nasa.gov/api/v3/events?status=open&limit=60', save_as='eonet_open')",
            "取 ISS 实时位置（实时遥测用小 TTL）：fetch_external_json(url='https://api.wheretheiss.at/v1/satellites/25544', ttl_s=30, save_as='iss_now')",
        ],
        anti_examples=["查询 POI 用 query_osm/geocode", "世界银行指标用 worldbank_choropleth", "下载二进制瓦片"],
        failure_modes=["invalid_args", "network", "missing_data"],
        tags=("公开API", "fetch", "json", "外部数据", "proxy"),
    )
    async def fetch_external_json(
        url: str,
        provider: str = "",
        ttl_s: int = 3600,
        save_as: str = "",
        session_id: str = "",
    ) -> dict:
        cleaned, err = validate_fetch_url(url)
        if err:
            return {"success": False, "code": "invalid_args", "message": err}
        if not session_id or not session_id.strip():
            return {"success": False, "code": "missing_session", "message": "缺少 session_id，无法写入会话工作区"}

        # 桶标签只可能是「已知标签 + 其自有主机」或 URL 主机名（F161：provider 是
        # LLM 可控参数，任意字符串曾是新的缓存键 / 限流桶 / 熔断状态键）；未采纳
        # 的标签以 warnings 披露。hostname 已小写且不含 userinfo / 端口。
        bucket, provider_warnings = resolve_provider_bucket(provider, urlparse(cleaned).hostname or "")
        try:
            ttl = max(0, min(int(ttl_s), 86400))
        except (TypeError, ValueError):
            ttl = 3600

        # json_content_type=None：通用缝按 JSON 解析成败而非声明 mimetype 判合法 ——
        # NASA EONET 上游实证以 application/rss+xml 误标 JSON 正文（Apache 怪癖），
        # raw.githubusercontent 以 text/plain 供 GeoJSON；解析失败仍 typed error。
        # 取数边界（ADR-0357）：传输层 16MiB 字节帽 + 重定向逐跳过门——
        # 白名单外/私网目标在跟随前拒绝（门 = 与首跳同一 validate_fetch_url）。
        def redirect_gate(target: str) -> Optional[str]:
            # 与首跳同一 validate_fetch_url（https + 白名单 + SSRF）
            return validate_fetch_url(target)[1]
        data = await cached_get_json(
            bucket, cleaned, ttl_s=ttl, timeout=30.0, json_content_type=None,
            max_bytes=MAX_PAYLOAD_BYTES, redirect_gate=redirect_gate,
        )
        # qa-classic-gis Open-11：agent 直取裸 Overpass URL（GET 形态）时同样
        # 需要镜像容灾——r2 实证主实例 502 重试风暴吃光 300s 回合预算，分析
        # 完成但样式收尾被 budget kill。镜像清单与 osm.py 同一权威来源，
        # 仅对已知 overpass 宿主生效，其余宿主单发即决。
        host = (urlparse(cleaned).hostname or "").lower()
        if isinstance(data, dict) and "error" in data and "overpass" in host:
            from app.tools.osm import _OVERPASS_MIRRORS

            for mirror in _OVERPASS_MIRRORS:
                mirror_host = mirror.split("/", 3)[2] if "://" in mirror else ""
                if not mirror_host or mirror_host == host:
                    continue
                alt = cleaned.replace(host, mirror_host, 1)
                alt_data = await cached_get_json(
                    bucket, alt, ttl_s=ttl, timeout=30.0, json_content_type=None,
                    max_bytes=MAX_PAYLOAD_BYTES, redirect_gate=redirect_gate,
                )
                if not (isinstance(alt_data, dict) and "error" in alt_data):
                    data = alt_data
                    break
        if isinstance(data, dict) and "error" in data:
            err_type = str(data.get("error_type") or "")
            code = {
                "PayloadTooLarge": "payload_too_large",
                "RedirectBlocked": "redirect_blocked",
                "RedirectLoop": "redirect_loop",
            }.get(err_type, "upstream_error")
            return {
                "success": False,
                "code": code,
                "message": f"公开接口取回失败：{data.get('error')}",
                "url": cleaned,
                **({"redirect_target": data["redirect_target"]}
                   if "redirect_target" in data else {}),
            }

        try:
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError) as exc:
            return {"success": False, "code": "bad_payload", "message": f"响应不可序列化为 JSON：{exc}"}
        if len(payload) > MAX_PAYLOAD_BYTES:
            return {
                "success": False,
                "code": "payload_too_large",
                "message": f"响应 {len(payload)} 字节超上限 {MAX_PAYLOAD_BYTES}（请改用带分页/过滤参数的 URL 缩小载荷）",
                "url": cleaned,
            }

        filename = slugify_save_as(save_as, cleaned)
        rel_path, write_err = await write_payload_to_workspace(session_id.strip(), filename, payload)
        if write_err:
            return {"success": False, "code": "workspace_error", "message": write_err}

        return {
            "success": True,
            "workspace_path": rel_path,
            "bytes": len(payload),
            "shape": shape_summary(data),
            "sample": bounded_sample(data),
            "provider": bucket,
            "url": cleaned,
            "ttl_s": ttl,
            "warnings": provider_warnings,
            "usage_hint": (
                "在 execute_python 中以 open('<workspace>/{}') 读取（工作区根即 cwd）；"
                "变换后写 .geojson 文件即自动注册会话 ref 供上图".format(rel_path)
            ),
        }

    @tool(
        registry,
        name="fetch_external_table",
        description=(
            "通用公开表格取数（CSV/无表头 DAT，免 Key 公开数据专用，后端代理）——"
            "Layer-1 多格式接入层的表格缝：HTTPS+SSRF 防线取回 CSV/DAT 文本，"
            "写入会话工作区 fetched/ 并返回列模式/行数/样本摘要。"
            "\n何时用：OWID 系列 CSV（能源/人口/疫情）、OpenFlights 无表头 .dat"
            "（airports/routes）、USGS 地震 CSV 等**非 JSON 表格**公开数据。"
            "\n何时不用：(1) JSON/GeoJSON 接口——fetch_external_json；(2) 二进制。"
            "\n关键约束：无表头文件须传 column_names（OpenFlights 官定列序）；"
            "响应带 TTL 缓存；失败 typed 披露绝不伪造。"
        ),
        tier=2,
        domains=["dataset"],
        cost="light",
        side_effect="cacheable_read",
        data_mutations=["artifact_write"],
        network=True,
        deterministic=False,
        latency_class="medium",
        memory_class="light",
        scale_class="small",
        result_size_policy="bounded",
        param_descriptions={
            "url": "完整 https URL（CSV/DAT 文本端点）",
            "provider": "可选：熔断/缓存桶标签（缺省取主机名）",
            "ttl_s": "可选：缓存 TTL 秒（默认 3600）",
            "save_as": "可选：工作区文件名 slug",
            "has_header": "首行是否表头（默认 true；OpenFlights .dat 传 false）",
            "column_names": "无表头文件的列名数组（has_header=false 时必填，如 OpenFlights airports: ['id','name','city','country','iata','icao','lat','lon','altitude','timezone','dst','tz','type','source']）",
            "session_id": "会话 id（dispatch 自动注入）",
        },
        examples=[
            "取 OWID 能源 CSV：fetch_external_table(url='https://raw.githubusercontent.com/owid/energy-data/master/owid-energy-data.csv', save_as='owid_energy')",
            "取 OpenFlights 机场：fetch_external_table(url='https://raw.githubusercontent.com/jpatokal/openflights/master/data/airports.dat', has_header=false, column_names=['id','name','city','country','iata','icao','lat','lon','altitude','timezone','dst','tz','type','source'], save_as='airports')",
        ],
        anti_examples=["JSON 接口用 fetch_external_json", "世界银行指标用 worldbank 专用工具"],
        failure_modes=["invalid_args", "network", "missing_data"],
        tags=("公开API", "fetch", "csv", "dat", "表格", "外部数据"),
    )
    async def fetch_external_table(
        url: str,
        provider: str = "",
        ttl_s: int = 3600,
        save_as: str = "",
        has_header: bool = True,
        column_names: Optional[list] = None,
        session_id: str = "",
    ) -> dict:
        cleaned, err = validate_fetch_url(url)
        if err:
            return {"success": False, "code": "invalid_args", "message": err}
        if not session_id or not session_id.strip():
            return {"success": False, "code": "missing_session", "message": "缺少 session_id，无法写入会话工作区"}
        if not has_header and not column_names:
            return {"success": False, "code": "invalid_args", "message": "无表头文件必须提供 column_names"}

        host = (urlparse(cleaned).hostname or "").lower()
        bucket, provider_warnings = resolve_provider_bucket(provider, host)
        try:
            ttl = max(0, min(int(ttl_s), 86400))
        except (TypeError, ValueError):
            ttl = 3600

        # 与 fetch_external_json 同一取数边界（F211）：传输层 16 MiB 字节帽 +
        # 重定向逐跳过门——文本路径不再整包 resp.text() 后校验；provider 桶
        # 经 resolve_provider_bucket 归一（任意字符串不再铸造新桶，F161）。
        def redirect_gate(target: str) -> Optional[str]:
            return validate_fetch_url(target)[1]
        text = await cached_get_text(
            bucket, cleaned, ttl_s=ttl, timeout=45.0,
            max_bytes=MAX_PAYLOAD_BYTES, redirect_gate=redirect_gate,
        )
        if isinstance(text, dict):
            err_type = str(text.get("error_type") or "")
            code = {
                "PayloadTooLarge": "payload_too_large",
                "RedirectBlocked": "redirect_blocked",
                "RedirectLoop": "redirect_loop",
            }.get(err_type, "upstream_error")
            return {
                "success": False,
                "code": code,
                "message": f"公开表格取回失败：{text.get('error')}",
                "url": cleaned,
                **({"redirect_target": text["redirect_target"]}
                   if "redirect_target" in text else {}),
            }
        payload = text.encode("utf-8", errors="replace")
        if len(payload) > MAX_PAYLOAD_BYTES:
            return {
                "success": False,
                "code": "payload_too_large",
                "message": f"响应 {len(payload)} 字节超上限 {MAX_PAYLOAD_BYTES}（请用带过滤的 narrower 端点）",
                "url": cleaned,
            }

        filename = slugify_save_as(save_as, cleaned)
        if not filename.endswith(".csv") and not filename.endswith(".dat"):
            filename += ".csv"
        rel_path, write_err = await write_payload_to_workspace(session_id.strip(), filename, payload)
        if write_err:
            return {"success": False, "code": "workspace_error", "message": write_err}

        # 轻量模式剖析（有界：只读前 200 行判结构——全文解析留给 execute_python）
        import csv as _csv
        import io as _io

        sample_text = "\n".join(text.splitlines()[:201])
        rows = []
        parse_err = None
        try:
            reader = _csv.reader(_io.StringIO(sample_text))
            for row in reader:
                rows.append(row)
        except Exception as exc:  # noqa: BLE001 — 剖析失败如实披露，原文已在工作区
            parse_err = str(exc)
        if rows and not has_header and column_names:
            header = list(column_names)
        elif rows and has_header:
            header = rows[0]
            rows = rows[1:]
        else:
            header = []
        return {
            "success": True,
            "workspace_path": rel_path,
            "bytes": len(payload),
            "columns": header[:40],
            "column_count": len(header),
            "sample_rows": rows[:5],
            "parse_error": parse_err,
            "provider": bucket,
            "url": cleaned,
            "ttl_s": ttl,
            "warnings": provider_warnings,
            "usage_hint": (
                "在 execute_python 中以 pandas.read_csv(open('<workspace>/{}')) 读取"
                "（无表头文件传 names=column_names 与 header=None）；变换后写 .geojson"
                " 文件即自动注册会话 ref 供上图".format(rel_path)
            ),
        }

