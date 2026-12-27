"""公开数据 API 的短时缓存（防止多轮重跑打爆免费接口）。

背景（Open-2/Open-3 视觉闭环 QA）：OSRM / Open-Meteo / RainViewer 等免 Key 公开
接口都有按 IP 的速率限制，自修复重跑同一用例时反复打同一请求既慢又容易触发
429/熔断。本模块在 ``tracked_provider_get`` 之上加一层 TTL 缓存：

- 只缓存**成功**响应（失败返回 ``{"error": ...}`` 且绝不写缓存）；
- 进程内缓存恒生效（TTL 内同 URL 直接命中，不再计入 provider 速率窗口）；
- 落盘缓存可选：``PUBLIC_API_CACHE_DIR`` 指向目录时同时写 JSON 文件（跨进程
  重启复用，如 QA 会话的 ``.qa_artifacts/api_cache``）；未设置则不触碰磁盘。

通用性：与具体 provider / 用例无关，任何返回 JSON（对象或数组）的接口都可复用。

有界性（R4 review F161/F180/F201）：

- 进程内缓存有条目数帽（``MAX_ENTRIES``）与近似字节帽（``MAX_BYTES``），超出按
  LRU 淘汰；过期条目在下次写入时清除；``ttl_s <= 0`` 不读不写缓存——``provider``
  与 URL 都可经通用取数缝由 LLM 给定，修复前每换一个 ``provider`` 串就是一个
  永不淘汰的新缓存键；
- 落盘文件名只取缓存键的 sha256 摘要（``provider`` 原样进路径可逃出缓存目录、
  Windows 下可成为 UNC 路径）；
- 调用方不传 ``max_bytes`` 时施加 ``DEFAULT_MAX_BYTES``（16 MiB）传输层字节帽。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, MutableMapping, Optional, Union

from app.lib.public_api_cache_quota import ENV_MAX_BYTES, ENV_MAX_FILES, DiskCacheQuota
from app.services.provider_health import RESPONSE_CAP_POLICY, tracked_provider_get

logger = logging.getLogger(__name__)

#: 缺省 TTL：同一次 QA 会话 / 同一轮交互内复用。
DEFAULT_TTL_S = 3600

JsonDoc = Union[MutableMapping[str, Any], list]

# ── 进程内缓存上限（R4 review F161）────────────────────────────────────────
# provider / URL 都是 LLM 可控参数（fetch_external_json），修复前 _MEM 无容量上限、
# 无淘汰、过期条目也常驻——轮换 provider 串即可把 API 进程内存单调推高至 OOM。
# 条目数帽挡「海量小响应」，近似字节帽挡「少量大响应」（单条上限 16 MiB × 无界
# 条数）；任一超出即按 LRU 淘汰最久未用的条目。
MAX_ENTRIES = 128
MAX_BYTES = 32 * 1024 * 1024

#: 调用方未显式给 ``max_bytes`` 时的缺省传输层字节帽（R4 review F201）：与通用
#: 取数缝 ``fetch_external_json`` 的 ``MAX_PAYLOAD_BYTES`` 同值（16 MiB）。此前帽
#: 是 opt-in，worldbank/weather/osrm/gbif 等 8 处消费方整包无界读入。
DEFAULT_MAX_BYTES = 16 * 1024 * 1024

# ── 命中/未命中统计（ADR-0352 WP5：公开数据源面板的缓存统计披露）──────────
# 读写都走事件循环线程（cached_get_json 的内存面不跨线程），锁只保护
# 统计快照的读取一致性；与 _MEM 的既有单线程假设同级别。
_STATS_LOCK = threading.Lock()
_STATS = {"hits": 0, "misses": 0}


@dataclass(slots=True)
class _Entry:
    """一条进程内缓存：取数时刻、寿命上界、载荷与近似常驻字节。"""

    fetched_at: float
    #: = fetched_at + **写入时**的 ttl_s：条目寿命由写入方声明，读取方的 ttl_s
    #: 只会在其上更严（修复后 30s 实时遥测不会被后续 3600s 的读取当成新鲜数据）。
    expires_at: float
    data: JsonDoc
    approx_bytes: int


#: 进程内缓存：key → 条目。OrderedDict 尾端 = 最近使用（LRU 淘汰从首端起）。
_MEM: OrderedDict[str, _Entry] = OrderedDict()

#: 落盘缓存的配额实例：目录 → 配额（R6 review F413）。``PUBLIC_API_CACHE_DIR`` 配置后每个
#: provider/URL 组合各写一个文件，此前磁盘面没有累计上限也没有过期清扫——轮换 URL 即可
#: 缓慢写满磁盘。实例按（目录, 环境变量原值）复用，让清扫节流与用量统计跨写入生效。
_DISK_QUOTAS: Dict[tuple, DiskCacheQuota] = {}


def _disk_quota(d: Path) -> DiskCacheQuota:
    """``d`` 对应的落盘配额（``PUBLIC_API_CACHE_MAX_BYTES`` / ``_MAX_FILES``）。"""
    cache_key_ = (str(d), os.getenv(ENV_MAX_BYTES) or "", os.getenv(ENV_MAX_FILES) or "")
    quota = _DISK_QUOTAS.get(cache_key_)
    if quota is None:
        quota = DiskCacheQuota.for_env(d)
        _DISK_QUOTAS[cache_key_] = quota
    return quota


def cache_dir() -> Optional[Path]:
    """``PUBLIC_API_CACHE_DIR`` 指向的落盘目录（未设置/为空 → None，不落盘）。"""
    raw = (os.getenv("PUBLIC_API_CACHE_DIR") or "").strip()
    return Path(raw) if raw else None


_KEY_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")

#: 缓存键的表示类型命名空间（R6 review F317）：``cached_get_json`` 存 JSON 文档，
#: ``cached_get_text`` 存 ``{"_text": ...}`` 信封。修复前两者共用 ``cache_key(provider,
#: url)`` —— 同一 TTL 内先 ``fetch_external_table`` 再 ``fetch_external_json`` 同一 URL，
#: 后者拿到成功的 ``{"_text": "<raw>"}`` 当作 JSON 数据交付。
KIND_JSON = "json"
KIND_TEXT = "text"


def cache_key(provider: str, url: str, kind: str = KIND_JSON) -> str:
    """稳定的缓存键（provider + URL 的 sha256 前 24 位）。

    provider 只保留 ``[A-Za-z0-9._-]`` 并截断到 64 字符（F161：provider 可由 LLM
    给定，键不得携带任意字节 / 超长串）；良构 provider 的键与历史逐字节一致。

    ``kind`` 是表示类型命名空间（F317）：缺省 ``"json"`` 的键与历史逐字节一致
    （既有落盘缓存照常命中）；``"text"`` 的摘要材料带类型前缀，与同一 URL 的 JSON
    条目互不覆盖、互不命中。
    """
    safe = _KEY_UNSAFE_RE.sub("_", str(provider))[:64]
    material = url if kind == KIND_JSON else f"{kind}:{url}"
    return f"{safe}_{hashlib.sha256(material.encode()).hexdigest()[:24]}"


def _flat_cache_file_name(name: str) -> str:
    """落盘文件名守卫（R4 review F180）：文件名必须自成一个路径段。

    显式查分隔符 / 盘符 / NUL，再以 ``Path(name).name == name`` 兜底（两口径取
    交集语义：POSIX 上反斜杠不是分隔符，也照样拒绝）。触碰文件系统前调用。
    """
    if (
        not name
        or name in {".", ".."}
        or any(ch in name for ch in ("/", "\\", ":", "\x00"))
        or Path(name).name != name
    ):
        raise ValueError(f"unsafe public api cache file name: {name!r}")
    return name


def _disk_file_name(key: str) -> str:
    """缓存键 → 落盘文件名：只取决于键的 sha256 摘要（F180）。

    键里含 provider 与 URL 片段——此前原样拼进路径：provider=``../../x`` 可逃出
    缓存目录写 ``.json``；Windows 下 ``\\\\host\\share`` / ``//host/share`` 开头
    则成为绝对 UNC 路径（``exists()`` 即触发 SMB 认证）。进程内键语义不变。
    """
    return _flat_cache_file_name(f"{hashlib.sha256(key.encode('utf-8')).hexdigest()}.json")


def _is_error_doc(data: Any) -> bool:
    return isinstance(data, dict) and "error" in data


def _is_text_envelope(data: Any) -> bool:
    """``cached_get_text`` 的 ``{"_text": <raw>}`` 信封判定（F317）。

    JSON 路径据此拒绝命中：修复前文本信封与本函数共用同一缓存键，磁盘上仍可能
    留有旧进程按 JSON 键写入的文本信封——对 ``cached_get_json`` 而言它绝不是数据。
    """
    return isinstance(data, dict) and "_text" in data


def _read_disk(key: str, ttl_s: float) -> Optional[tuple[JsonDoc, float]]:
    """读落盘缓存 → ``(data, remaining_ttl_s)``；未命中/过期 → None。

    F273：磁盘信封同时保存写入时的 ``expires_at``/``ttl_s``，读取时执行
    双重上界——**写入 TTL**（条目寿命硬上界）与**本次读取 TTL**（调用方
    要求的最大年龄）；缺 ``expires_at`` 的旧信封无法证明寿命，按未命中
    回源（绝不因读取方 ttl 更长而复活短 TTL 实时数据）。
    """
    d = cache_dir()
    if d is None:
        return None
    path = d / _disk_file_name(key)
    now = time.time()
    try:
        if not path.exists():
            return None
        mtime = path.stat().st_mtime
        if (now - mtime) >= ttl_s:
            return None
        payload = json.loads(path.read_text())
    except Exception:  # noqa: BLE001 — 缓存不可读视为未命中（如实回源）
        return None
    if not isinstance(payload, dict):
        return None
    data = payload.get("data")
    if not (isinstance(data, (dict, list)) and not _is_error_doc(data)):
        return None
    fetched_raw = payload.get("fetched_at")
    try:
        fetched_at = float(fetched_raw) if fetched_raw is not None else mtime
    except (TypeError, ValueError):
        return None
    remaining_read = ttl_s - (now - fetched_at)
    if remaining_read <= 0:
        return None
    expires_raw = payload.get("expires_at")
    if expires_raw is None:
        return None
    try:
        remaining_write = float(expires_raw) - now
    except (TypeError, ValueError):
        return None
    if remaining_write <= 0:
        return None
    return data, min(remaining_read, remaining_write)


def _write_disk(key: str, url: str, data: JsonDoc, ttl_s: float) -> None:
    d = cache_dir()
    if d is None or ttl_s <= 0:
        return
    try:
        name = _disk_file_name(key)
        d.mkdir(parents=True, exist_ok=True)
        now = time.time()
        payload = json.dumps({
            "url": url,
            "fetched_at": now,
            "expires_at": now + ttl_s,
            "ttl_s": ttl_s,
            "data": data,
        }, ensure_ascii=False)
        # F413：落盘前先预留——累计字节 / 文件数超预算时清扫过期并按 mtime-LRU 驱逐；
        # 单条就超预算则不落盘（回源结果照常交付）。
        if not _disk_quota(d).reserve(incoming_bytes=len(payload.encode("utf-8")), keep_name=name):
            return
        (d / name).write_text(payload)
    except Exception:  # noqa: BLE001 — 缓存写失败不影响返回（回源结果照常交付）
        logger.debug("public api cache write failed for %s", key, exc_info=True)


def _approx_json_bytes(data: Any) -> int:
    """已解析 JSON 的进程内常驻字节估算（偏保守：宁可高估，绝不低估）。

    逐节点累加对象头与内容长度：str 49 + len（非 ASCII 按 4 字节/字符的最宽
    形态计）、int 28、float 24、dict 64 + 40×条目（键引用 + 表槽；键字符串由
    json 解析器 memo 共享，不逐键重复计）、list 56 + 8×长度，其余类型按 64 计，
    最后整体加 10% 余量。显式栈迭代——json.loads 产出的嵌套可深至递归上限，
    不递归。在 ``asyncio.to_thread`` 中调用，不占事件循环。
    """
    total = 0
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            total += 49 + len(node) * (1 if node.isascii() else 4)
        elif isinstance(node, dict):
            total += 64 + 40 * len(node)
            stack.extend(node.values())
        elif isinstance(node, (list, tuple)):
            total += 56 + 8 * len(node)
            stack.extend(node)
        elif isinstance(node, bool) or node is None:
            continue  # 单例，无独立占用
        elif isinstance(node, int):
            total += 28
        elif isinstance(node, float):
            total += 24
        else:
            total += 64
    return total + total // 10


def _mem_get(key: str, now: float) -> Optional[_Entry]:
    """未过期条目（并标记为最近使用）；已过寿命上界的条目顺手删除。"""
    entry = _MEM.get(key)
    if entry is None:
        return None
    if now >= entry.expires_at:
        del _MEM[key]
        return None
    _MEM.move_to_end(key)
    return entry


def _evict_expired(now: float) -> None:
    for key in [k for k, entry in _MEM.items() if now >= entry.expires_at]:
        del _MEM[key]


def _evict_overflow(keep: str) -> None:
    """条目数 / 近似字节任一超帽 → 从最久未用端淘汰（刚写入的 keep 除外）。"""
    while len(_MEM) > 1 and (
        len(_MEM) > MAX_ENTRIES
        or sum(entry.approx_bytes for entry in _MEM.values()) > MAX_BYTES
    ):
        oldest = next(iter(_MEM))
        if oldest == keep:
            break
        del _MEM[oldest]


async def _mem_put(key: str, data: JsonDoc, ttl_s: float, now: float) -> None:
    """写入进程内缓存（LRU 尾端）。单条超出字节预算或条目数帽 < 1 时不缓存。"""
    if MAX_ENTRIES < 1:
        return
    approx = await asyncio.to_thread(_approx_json_bytes, data)
    if approx > MAX_BYTES:
        return  # 结果照常交付，只是不驻留
    _evict_expired(now)
    _MEM[key] = _Entry(fetched_at=now, expires_at=now + ttl_s, data=data, approx_bytes=approx)
    _MEM.move_to_end(key)
    _evict_overflow(keep=key)


async def _fetch_through(
    provider: str,
    url: str,
    params: Optional[dict],
    *,
    timeout: float,
    method: str,
    data: Optional[dict],
    json_content_type: Optional[str],
    max_bytes: Optional[int],
    redirect_gate: Optional[Any],
) -> Any:
    """回源：边界参数只在启用时经 kwargs 传递（缺省 None = 既有语义；同时兼容
    以既有签名替换 ``tracked_provider_get`` 的测试替身）。"""
    boundary: dict = {}
    if max_bytes is not None:
        boundary["max_bytes"] = max_bytes
    if redirect_gate is not None:
        boundary["redirect_gate"] = redirect_gate
    # F201：调用方未显式给帽 → 本层的缺省帽经 ContextVar 施加（不改
    # tracked_provider_get 的签名）；调用结束即复位，绝不泄漏到后续请求。
    token = RESPONSE_CAP_POLICY.set(max_bytes if max_bytes is not None else DEFAULT_MAX_BYTES)
    try:
        return await tracked_provider_get(
            provider, url, params or {}, method=method, data=data, timeout=timeout,
            json_content_type=json_content_type, **boundary,
        )
    finally:
        RESPONSE_CAP_POLICY.reset(token)


async def cached_get_json(
    provider: str,
    url: str,
    params: Optional[dict] = None,
    *,
    ttl_s: float = DEFAULT_TTL_S,
    timeout: float = 30.0,
    method: str = "GET",
    data: Optional[dict] = None,
    json_content_type: Optional[str] = "application/json",
    max_bytes: Optional[int] = None,
    redirect_gate: Optional[Any] = None,
) -> JsonDoc:
    """``tracked_provider_get`` + TTL 缓存。

    返回解析后的 JSON（对象或数组）；接口失败返回 ``{"error": ...}``（不缓存）。
    ``json_content_type=None`` 接受以 text/plain 等类型返回 JSON 的端点。
    命中（内存或磁盘）/未命中各计入统计（``cache_stats`` 披露给健康面板）。

    取数边界（ADR-0357；R4 review F201 起缺省有帽）：``max_bytes``（传输层字节帽）
    缺省 ``None`` 时由本层施加 ``DEFAULT_MAX_BYTES``（16 MiB），显式传值以其为
    准；``redirect_gate``（重定向逐跳门：给定绝对 URL 返回 None=放行 / 错误消息=
    拒绝，拒绝即不跟随）仍为 opt-in——仅通用公开取数缝 ``fetch_external_json`` 启用。
    ``ttl_s <= 0``：不读也不写缓存（内存与磁盘），每次回源。
    """
    async def fetch() -> Any:
        # 惰性创建：命中缓存时绝不留下未 await 的协程对象
        return await _fetch_through(
            provider, url, params, timeout=timeout, method=method, data=data,
            json_content_type=json_content_type, max_bytes=max_bytes, redirect_gate=redirect_gate,
        )

    key = cache_key(provider, url, kind=KIND_JSON)
    now = time.time()
    if ttl_s <= 0:
        with _STATS_LOCK:
            _STATS["misses"] += 1
        return await fetch()
    hit = _mem_get(key, now)
    # F317：文本信封（``cached_get_text`` 的载荷形态）对 JSON 路径不是命中——
    # 按未命中回源，绝不把 ``{"_text": "<raw>"}`` 当 JSON 数据返回。
    if hit is not None and now - hit.fetched_at < ttl_s and not _is_text_envelope(hit.data):
        with _STATS_LOCK:
            _STATS["hits"] += 1
        return hit.data
    disk_entry = await asyncio.to_thread(_read_disk, key, ttl_s)
    if disk_entry is not None and not _is_text_envelope(disk_entry[0]):
        disk, disk_ttl = disk_entry
        await _mem_put(key, disk, min(ttl_s, disk_ttl), now)
        with _STATS_LOCK:
            _STATS["hits"] += 1
        return disk
    with _STATS_LOCK:
        _STATS["misses"] += 1
    result = await fetch()
    if isinstance(result, (dict, list)) and not _is_error_doc(result):
        await _mem_put(key, result, ttl_s, time.time())
        _write_disk(key, url, result, ttl_s)
        return result
    if isinstance(result, dict):
        return result
    return {"error": f"{provider} returned non-JSON payload", "error_type": type(result).__name__}


def cache_stats() -> Dict[str, Any]:
    """缓存统计投影（公开数据源健康面板消费，ADR-0352 WP5）。

    - ``hits`` / ``misses``：进程启动以来内存或磁盘命中、回源未命中次数；
    - ``hit_rate``：hits/(hits+misses)；尚无请求时为 ``None``（=未知，绝不 0 冒充）；
    - ``entries``：进程内缓存条目数（上限 ``MAX_ENTRIES``；已过期条目在下次写入
      时淘汰 —— 如实反映内存占用；落盘缓存目录不在此投影内，跨进程盘点成本
      不对称，诚实声明进程内范围）；
    - ``oldest_entry_age_s``：最旧条目的年龄（秒）；无条目 → ``None``。
    """
    now = time.time()
    with _STATS_LOCK:
        hits, misses = _STATS["hits"], _STATS["misses"]
    total = hits + misses
    entries = len(_MEM)
    oldest: Optional[float] = None
    if entries:
        oldest = max(0.0, now - min(entry.fetched_at for entry in _MEM.values()))
    return {
        "hits": hits,
        "misses": misses,
        "hit_rate": (hits / total) if total > 0 else None,
        "entries": entries,
        "oldest_entry_age_s": oldest,
    }


def cached_bytes() -> int:
    """进程内缓存的近似常驻字节合计（``MAX_BYTES`` 预算的当前占用）。"""
    return sum(entry.approx_bytes for entry in _MEM.values())
async def cached_get_text(
    provider: str,
    url: str,
    *,
    ttl_s: float = DEFAULT_TTL_S,
    timeout: float = 30.0,
    max_bytes: Optional[int] = None,
    redirect_gate: Optional[Any] = None,
) -> str | dict:
    """``cached_get_json`` 的 raw-text 变体 —— qa-cases-v2（CSV/DAT 表格接入层）。

    与 JSON 版共享：熔断/限流（tracked 同通道）+ 进程内 TTL + 磁盘缓存
    （文本载荷以 {"_text": ...} 封套复用同一落盘格式）。缓存键按表示类型
    命名空间（F317）：与同一 URL 的 JSON 条目互不覆盖、互不命中。
    返回文本字符串；失败返回 {"error": ...}（不缓存）。

    F211：与 JSON 版同款传输层字节帽（``max_bytes`` 缺省由本层施加
    ``DEFAULT_MAX_BYTES``，经 ContextVar 下传；有界读在解析/解码前拒绝超帽）
    与可选 ``redirect_gate``（逐跳重定向门）。
    """
    key = cache_key(provider, url, kind=KIND_TEXT)
    now = time.time()
    if ttl_s > 0:
        hit = _mem_get(key, now)
        if hit is not None and now - hit.fetched_at < ttl_s and _is_text_envelope(hit.data):
            return hit.data["_text"]
        disk_entry = await asyncio.to_thread(_read_disk, key, ttl_s)
        if disk_entry is not None:
            disk, disk_ttl = disk_entry
            if _is_text_envelope(disk):
                await _mem_put(key, disk, min(ttl_s, disk_ttl), now)
                return disk["_text"]

    from app.services.provider_health import tracked_provider_get_text

    boundary: dict = {}
    if max_bytes is not None:
        boundary["max_bytes"] = max_bytes
    if redirect_gate is not None:
        boundary["redirect_gate"] = redirect_gate
    token = RESPONSE_CAP_POLICY.set(max_bytes if max_bytes is not None else DEFAULT_MAX_BYTES)
    try:
        result = await tracked_provider_get_text(provider, url, timeout=timeout, **boundary)
    finally:
        RESPONSE_CAP_POLICY.reset(token)
    if isinstance(result, str):
        if ttl_s > 0:
            envelope = {"_text": result}
            await _mem_put(key, envelope, ttl_s, time.time())
            _write_disk(key, url, envelope, ttl_s)
        return result
    return result


def clear_memory_cache() -> None:
    """测试/诊断用：清空进程内缓存与命中统计（计数器一并归零，保证隔离）。"""
    _MEM.clear()
    _DISK_QUOTAS.clear()
    with _STATS_LOCK:
        _STATS["hits"] = 0
        _STATS["misses"] = 0
