"""公开数据 API 的短时缓存（防止多轮重跑打爆免费接口）。

背景（Open-2/Open-3 视觉闭环 QA）：OSRM / Open-Meteo / RainViewer 等免 Key 公开
接口都有按 IP 的速率限制，自修复重跑同一用例时反复打同一请求既慢又容易触发
429/熔断。本模块在 ``tracked_provider_get`` 之上加一层 TTL 缓存：

- 只缓存**成功**响应（失败返回 ``{"error": ...}`` 且绝不写缓存）；
- 进程内缓存恒生效（TTL 内同 URL 直接命中，不再计入 provider 速率窗口）；
- 落盘缓存可选：``PUBLIC_API_CACHE_DIR`` 指向目录时同时写 JSON 文件（跨进程
  重启复用，如 QA 会话的 ``.qa_artifacts/api_cache``）；未设置则不触碰磁盘。

通用性：与具体 provider / 用例无关，任何返回 JSON（对象或数组）的接口都可复用。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, MutableMapping, Optional, Tuple, Union

from app.services.provider_health import tracked_provider_get

logger = logging.getLogger(__name__)

#: 缺省 TTL：同一次 QA 会话 / 同一轮交互内复用。
DEFAULT_TTL_S = 3600

JsonDoc = Union[MutableMapping[str, Any], list]

#: 进程内缓存：key → (fetched_at, data)。
_MEM: Dict[str, Tuple[float, JsonDoc]] = {}

# ── 命中/未命中统计（ADR-0352 WP5：公开数据源面板的缓存统计披露）──────────
# 读写都走事件循环线程（cached_get_json 的内存面不跨线程），锁只保护
# 统计快照的读取一致性；与 _MEM 的既有单线程假设同级别。
_STATS_LOCK = threading.Lock()
_STATS = {"hits": 0, "misses": 0}


def cache_dir() -> Optional[Path]:
    """``PUBLIC_API_CACHE_DIR`` 指向的落盘目录（未设置/为空 → None，不落盘）。"""
    raw = (os.getenv("PUBLIC_API_CACHE_DIR") or "").strip()
    return Path(raw) if raw else None


def cache_key(provider: str, url: str) -> str:
    """稳定的缓存键（provider + URL 的 sha256 前 24 位）。"""
    return f"{provider}_{hashlib.sha256(url.encode()).hexdigest()[:24]}"


def _is_error_doc(data: Any) -> bool:
    return isinstance(data, dict) and "error" in data


def _read_disk(key: str, ttl_s: float) -> Optional[JsonDoc]:
    d = cache_dir()
    if d is None:
        return None
    path = d / f"{key}.json"
    try:
        if not path.exists() or (time.time() - path.stat().st_mtime) >= ttl_s:
            return None
        payload = json.loads(path.read_text())
    except Exception:  # noqa: BLE001 — 缓存不可读视为未命中（如实回源）
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, (dict, list)) and not _is_error_doc(data):
        return data
    return None


def _write_disk(key: str, url: str, data: JsonDoc) -> None:
    d = cache_dir()
    if d is None:
        return
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{key}.json").write_text(
            json.dumps({"url": url, "fetched_at": time.time(), "data": data}, ensure_ascii=False)
        )
    except Exception:  # noqa: BLE001 — 缓存写失败不影响返回（回源结果照常交付）
        logger.debug("public api cache write failed for %s", key, exc_info=True)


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
    命中（内存或磁盘）/未命中各计入统计（``cache_stats`` 投露给健康面板）。

    取数边界（ADR-0357）：``max_bytes``（传输层字节帽）与 ``redirect_gate``
    （重定向逐跳门：给定绝对 URL 返回 None=放行 / 错误消息=拒绝，拒绝即
    不跟随）为 opt-in——仅通用公开取数缝 ``fetch_external_json`` 启用，
    其余消费方缺省 None 与既有行为逐字节一致。
    """
    key = cache_key(provider, url)
    now = time.time()
    hit = _MEM.get(key)
    if hit is not None and now - hit[0] < ttl_s:
        with _STATS_LOCK:
            _STATS["hits"] += 1
        return hit[1]
    disk = await asyncio.to_thread(_read_disk, key, ttl_s)
    if disk is not None:
        _MEM[key] = (now, disk)
        with _STATS_LOCK:
            _STATS["hits"] += 1
        return disk
    with _STATS_LOCK:
        _STATS["misses"] += 1
    # 边界参数只在启用时传递（缺省 None = 既有语义；同时兼容以既有签名
    # 替换 tracked_provider_get 的测试替身）。
    boundary: dict = {}
    if max_bytes is not None:
        boundary["max_bytes"] = max_bytes
    if redirect_gate is not None:
        boundary["redirect_gate"] = redirect_gate
    result = await tracked_provider_get(
        provider, url, params or {}, method=method, data=data, timeout=timeout,
        json_content_type=json_content_type, **boundary,
    )
    if isinstance(result, (dict, list)) and not _is_error_doc(result):
        _MEM[key] = (time.time(), result)
        _write_disk(key, url, result)
        return result
    if isinstance(result, dict):
        return result
    return {"error": f"{provider} returned non-JSON payload", "error_type": type(result).__name__}


def cache_stats() -> Dict[str, Any]:
    """缓存统计投影（公开数据源健康面板消费，ADR-0352 WP5）。

    - ``hits`` / ``misses``：进程启动以来内存或磁盘命中、回源未命中次数；
    - ``hit_rate``：hits/(hits+misses)；尚无请求时为 ``None``（=未知，绝不 0 冒充）；
    - ``entries``：进程内缓存条目数（含已过期未逐出者 —— 如实反映内存占用；
      落盘缓存目录不在此投影内，跨进程盘点成本不对称，诚实声明进程内范围）；
    - ``oldest_entry_age_s``：最旧条目的年龄（秒）；无条目 → ``None``。
    """
    now = time.time()
    with _STATS_LOCK:
        hits, misses = _STATS["hits"], _STATS["misses"]
    total = hits + misses
    entries = len(_MEM)
    oldest: Optional[float] = None
    if entries:
        oldest = max(0.0, now - min(fetched_at for fetched_at, _ in _MEM.values()))
    return {
        "hits": hits,
        "misses": misses,
        "hit_rate": (hits / total) if total > 0 else None,
        "entries": entries,
        "oldest_entry_age_s": oldest,
    }


def clear_memory_cache() -> None:
    """测试/诊断用：清空进程内缓存与命中统计（计数器一并归零，保证隔离）。"""
    _MEM.clear()
    with _STATS_LOCK:
        _STATS["hits"] = 0
        _STATS["misses"] = 0
