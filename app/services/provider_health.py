"""Provider 级别的速率限制 + 电路保险丝，防止频繁失败时仍然持续调用已宕机的 provider。"""
from __future__ import annotations

import threading
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from urllib.parse import urljoin

logger = logging.getLogger(__name__)

PROVIDER_NAMES = frozenset({"amap", "baidu", "tianditu", "overpass", "nominatim"})


@dataclass
class _State:
    consecutive_errors: int = 0
    last_failure_ts: float = 0.0
    # ADR-0352 WP5：最近成功时间（0.0 = 从未成功）——公开数据源健康面板的
    # 「最近成功」披露；record_success 打点，snapshot 透出。
    last_success_ts: float = 0.0
    # 60s 滑动窗口（issue #433）：deque 按 append 顺序（≈时间升序）存放被
    # **放行**的调用时间戳；过期项从左端弹出，均摊 O(1)，长度恒 ≤ 限流阈值，
    # 失败/被拒路径不再无界增长。
    call_timestamps: deque = field(default_factory=deque)
    circuit_open: bool = False


class ProviderHealthTracker:
    """对每个 provider 独立维护错误计数 / 速率窗口 / 熔断状态的 tracker。

    用法::

        from app.services.provider_health import health_tracker as ht

        # 在各 provider helper 函数开头：
        if not await ht.record_attempt("amap"):
            return {"error": "Amap 暂时不可用，请稍后重试"}
        try:
            result = await _do_amap_request(...)
            await ht.record_success("amap")
            return result
        except Exception as e:
            await ht.record_error("amap", e)
            raise  # 异常交给上层 failover 逻辑处理
    """

    # Amap 免费配额约 60 次/分钟；取保守值防超限
    DEFAULT_RATE_LIMIT: int = 60
    DEFAULT_ERROR_THRESHOLD: int = 5  # 连续这么多次错误后短路
    DEFAULT_RECOVERY_SECONDS: int = 300  # 5 分钟冷静期后恢复尝试
    _WINDOW_SECONDS: int = 60  # 速率窗口宽度（calls_per_minute 对应的秒数）

    def __init__(
        self,
        *,
        calls_per_minute: int = DEFAULT_RATE_LIMIT,
        error_threshold: int = DEFAULT_ERROR_THRESHOLD,
        recovery_seconds: int = DEFAULT_RECOVERY_SECONDS,
        shared_rate_limit: bool = False,
    ) -> None:
        self._calls_per_minute = calls_per_minute
        self._error_threshold = error_threshold
        self._recovery_seconds = recovery_seconds
        self._state: dict[str, _State] = {}
        self._lock = threading.RLock()
        self._shared_rate_limit = shared_rate_limit

    # ── Internal helpers（调用方必须已持有 self._lock）───────────────────────

    def _prune_window(self, s: _State, now: float) -> None:
        """弹出窗外时间戳。append 顺序 ≈ 时间升序 → 左端弹出，均摊 O(1)。"""
        cutoff = now - self._WINDOW_SECONDS
        while s.call_timestamps and s.call_timestamps[0] <= cutoff:
            s.call_timestamps.popleft()

    def _circuit_gates(self, s: _State, now: float) -> bool:
        """熔断检查；冷静期已过则悄悄复位（原 can_call 语义）。"""
        if not s.circuit_open:
            return True
        if now - s.last_failure_ts < self._recovery_seconds:
            return False
        s.circuit_open = False
        s.consecutive_errors = 0
        return True

    # ── Public API ────────────────────────────────────────────────────────────

    async def can_call(self, provider: str) -> bool:
        """如果被速率限制或熔断（仍在冷静期内）则返回 False。"""
        with self._lock:
            s = self._state.get(provider)
            if s is None:
                return True
            now = time.time()
            if not self._circuit_gates(s, now):
                return False
            self._prune_window(s, now)
            return len(s.call_timestamps) < self._calls_per_minute

    async def record_attempt(self, provider: str) -> bool:
        """记录一次调用意图，返回 True 表示允许调用，False 代表被限制。

        被拒（熔断/限流）的尝试**不写入**窗口：写入会让持续打点把限流窗
        无限向后推、且窗口随失败路径无界增长（issue #433）。窗口在每次
        检查前按 60s 剪枝，长度恒 ≤ calls_per_minute。
        """
        if not await self.can_call(provider):
            return False
        if self._shared_rate_limit:
            from app.core.rate_limiter import get_rate_limiter, RedisRateLimiter
            from app.core.config import settings
            limiter = await get_rate_limiter()
            key = f"provider_http:{provider}"
            if isinstance(limiter, RedisRateLimiter):
                if not await limiter.is_allowed_shared(key, self._calls_per_minute, self._WINDOW_SECONDS):
                    return False
            elif settings.is_production():
                logger.warning("Shared provider rate ledger unavailable; provider %s denied", provider)
                return False
            elif not await limiter.is_allowed(key, self._calls_per_minute, self._WINDOW_SECONDS):
                return False
        ts = time.time()
        with self._lock:
            s = self._state.setdefault(provider, _State())
            if not self._circuit_gates(s, ts):
                return False
            self._prune_window(s, ts)
            if len(s.call_timestamps) >= self._calls_per_minute:
                return False
            s.call_timestamps.append(ts)
            return True

    async def record_success(self, provider: str) -> None:
        """请求成功：重置错误计数器，清除熔断标记，打最近成功时间并剪枝窗口。"""
        with self._lock:
            s = self._state.setdefault(provider, _State())
            s.consecutive_errors = 0
            s.circuit_open = False
            s.last_success_ts = time.time()
            self._prune_window(s, time.time())

    async def record_error(self, provider: str, exc: Exception | None = None) -> None:
        """请求出错：累加连续错误计数，达到阈值后打开熔断。"""
        with self._lock:
            s = self._state.setdefault(provider, _State())
            s.consecutive_errors += 1
            s.last_failure_ts = time.time()
            if s.consecutive_errors >= self._error_threshold and not s.circuit_open:
                s.circuit_open = True
                p = provider.upper() if provider in PROVIDER_NAMES else provider
                msg = (
                    f"[ProviderHealth] {p} 连续 {s.consecutive_errors} 次错误，"
                    f"打开熔断（{self._recovery_seconds}s 内不再尝试）"
                )
                if exc:
                    msg += f"｜{type(exc).__name__}: {exc}"
                logger.warning(msg)

    # ── 诊断用 ────────────────────────────────────────────────────────────────

    async def snapshot(self) -> dict[str, dict]:
        """返回可读快照（仅供监控/日志）。

        审计 M3：之前 snapshot 不加锁，并发 record_attempt 可能修改 self._state
        导致 RuntimeError 'dictionary changed size during iteration' 或重复/缺失。
        snapshot 现在加锁（与 record_* 一致），用 copy 防 release 后 mutate。
        ads-v1 DS4：合并 fabric bridge 的同步记账状态（``fabric:*`` 键）。
        """
        now = time.time()
        with self._lock:
            out: dict[str, dict] = {}
            for p, s in self._state.items():
                self._prune_window(s, now)
                out[p] = {
                    "consecutive_errors": s.consecutive_errors,
                    "last_failure_ts": s.last_failure_ts,
                    "last_success_ts": s.last_success_ts,
                    "circuit_open": s.circuit_open,
                    "calls_last_minute": len(s.call_timestamps),
                    "calls_last_minute_scope": "process",
                    "shared_rate_admission": self._shared_rate_limit,
                }
        out.update(FabricHealthBridge_states())
        return out


from typing import Callable, Any

# 全局单例，chinese_maps.py 直接 import 使用
health_tracker = ProviderHealthTracker(shared_rate_limit=True)


# ─── Fabric source health bridge（ads-v1 DS4 / ADR-0174）────────────────────
# 线程安全的同步记账面：data_fabric 降级链把每次尝试镜像进来，键为
# ``fabric:<source_id>``，使 provider_health 的监控快照覆盖 fabric 源
# （原 tracker 仅覆盖 5 个在线地图 provider，且为 asyncio.Lock 语义）。
# 与 async 路径分 dict 分锁，互不干扰；snapshot 合并两者。


class FabricHealthBridge:
    """Sync health bookkeeping for data-fabric sources (thread-safe)."""

    def __init__(self, error_threshold: int = 5, recovery_seconds: int = 300) -> None:
        import threading

        self._error_threshold = error_threshold
        self._recovery_seconds = recovery_seconds
        self._lock = threading.Lock()
        self._state: dict[str, dict] = {}
        self._attempt_windows: dict[str, list[float]] = {}

    def _entry(self, provider: str) -> dict:
        return self._state.setdefault(
            provider,
            {"consecutive_errors": 0, "last_failure_ts": 0.0,
             "last_success_ts": 0.0, "circuit_open": False, "calls_last_minute": 0},
        )

    def record_attempt(self, provider: str) -> bool:
        import time as _time

        with self._lock:
            s = self._entry(provider)
            if s["circuit_open"]:
                if _time.time() - s["last_failure_ts"] < self._recovery_seconds:
                    return False
                s["circuit_open"] = False
                s["consecutive_errors"] = 0
            now = _time.monotonic()
            window = [stamp for stamp in self._attempt_windows.get(provider, []) if stamp > now - 60]
            window.append(now)
            self._attempt_windows[provider] = window
            s["calls_last_minute"] = len(window)
            return True

    def record_success(self, provider: str) -> None:
        import time as _time

        with self._lock:
            s = self._entry(provider)
            s["consecutive_errors"] = 0
            s["circuit_open"] = False
            s["last_success_ts"] = _time.time()

    def record_error(self, provider: str, exc: Exception | None = None) -> None:
        import time as _time

        with self._lock:
            s = self._entry(provider)
            s["consecutive_errors"] += 1
            s["last_failure_ts"] = _time.time()
            if s["consecutive_errors"] >= self._error_threshold and not s["circuit_open"]:
                s["circuit_open"] = True
                logger.warning(
                    "[ProviderHealth] %s 连续 %d 次错误，打开熔断（fabric bridge）",
                    provider, s["consecutive_errors"],
                )

    def states(self) -> dict[str, dict]:
        import time as _time

        with self._lock:
            now = _time.monotonic()
            for provider, state in self._state.items():
                window = [stamp for stamp in self._attempt_windows.get(provider, []) if stamp > now - 60]
                self._attempt_windows[provider] = window
                state["calls_last_minute"] = len(window)
            return {p: dict(s) for p, s in self._state.items()}


# ─── Standard Provider Business Status Checkers ─────────────────────────────


def check_amap_status(data: dict) -> tuple[bool, str]:
    """Check Amap JSON response for status == '1' or infocode == '10000'."""
    if not isinstance(data, dict):
        return False, "Invalid Amap response format"
    if data.get("status") != "1" and data.get("infocode") != "10000":
        return False, f"Amap: {data.get('info', 'unknown error')}"
    return True, ""


def check_baidu_status(data: dict) -> tuple[bool, str]:
    """Check Baidu JSON response for status == 0.

    Fail-closed（与其余 checker 一致）：``status`` 键缺失（如代理错误页、
    HTML/畸形 JSON 被解析成无 status 的 dict）一律判失败，避免把原始
    payload 当成功数据上抛。
    """
    if not isinstance(data, dict):
        return False, "Invalid Baidu response format"
    status = data.get("status")
    if status != 0:
        return False, f"Baidu: {data.get('message', f'error status {status}')}"
    return True, ""


def check_tianditu_status(data: dict) -> tuple[bool, str]:
    """Check Tianditu JSON response: status must be "1000" (success).

    #771: the previous check only looked for an ``error`` key, so business
    failures like ``{"status": "101", "msg": "找不到结果"}`` passed as valid —
    the geocoder then defaulted the missing location to (0, 0) and the row was
    counted as a successful geocode (Null Island). Tianditu 2.0 endpoints
    report ``status: "1000"`` on success; anything else is a failure.
    """
    if not isinstance(data, dict):
        return False, "Invalid Tianditu response format"
    if "error" in data:
        return False, f"Tianditu: {data.get('error')}"
    status = data.get("status")
    if str(status).strip() != "1000":
        return False, f"Tianditu: status {status!r} ({data.get('msg', 'not success')})"
    return True, ""


def check_overpass_status(data: Any) -> tuple[bool, str]:
    """Overpass 响应业务校验：应含 elements 数组（查询错误时可能只含 remark）。"""
    if not isinstance(data, dict) or "elements" not in data:
        return False, "Overpass 响应缺少 elements"
    return True, ""


def check_nominatim_status(data: Any) -> tuple[bool, str]:
    """Nominatim 响应业务校验：search 返回 list，reverse 返回 dict（无 error 键）。"""
    if isinstance(data, dict) and "error" in data:
        return False, str(data["error"])
    if isinstance(data, list) or isinstance(data, dict):
        return True, ""
    return False, "Nominatim 响应格式异常"


class BusinessFailureKind(Enum):
    REQUEST = "request"
    PROVIDER = "provider"


def _business_failure_kind(
    checker: Callable[[dict], tuple[bool, str]], payload: Any,
) -> BusinessFailureKind:
    """Only known request-local failures bypass the provider circuit.

    Keep the public two-value checker contract. Unknown codes, malformed
    payloads, credentials, quotas and service errors remain provider failures;
    arbitrary error-message text must not disable the circuit.
    """
    if not isinstance(payload, dict):
        return BusinessFailureKind.PROVIDER
    if checker is check_amap_status and str(payload.get("infocode")) in {"20000", "20001", "20002"}:
        return BusinessFailureKind.REQUEST
    if checker is check_baidu_status and str(payload.get("status")) == "2":
        return BusinessFailureKind.REQUEST
    if checker is check_tianditu_status and "error" not in payload and str(payload.get("status")) == "101":
        return BusinessFailureKind.REQUEST
    if checker is check_nominatim_status and payload.get("error") == "Unable to geocode":
        return BusinessFailureKind.REQUEST
    return BusinessFailureKind.PROVIDER


#: 取数边界（ADR-0357）：重定向手动跟随的跳数上限（合法公开 API 链 ≤2 跳；
#: 超限视为循环/滥用，typed 停止）。仅 ``redirect_gate`` 在场时生效。
_REDIRECT_HOP_CAP = 5


async def tracked_provider_get(
    provider: str,
    url: str,
    params: dict,
    *,
    method: str = "GET",
    data: dict | None = None,
    business_checker: Callable[[dict], tuple[bool, str]] | None = None,
    tracker: ProviderHealthTracker | None = None,
    ssl_context: Any = None,
    proxy: str | None = None,
    timeout: float = 10.0,
    json_content_type: str | None = "application/json",
    max_bytes: int | None = None,
    redirect_gate: Callable[[str], str | None] | None = None,
) -> dict:
    """Execute a tracked HTTP request using get_shared_client() with circuit breaker protection.

    `method` 支持 "GET"（默认，用 `params`）与 "POST"（用 `data`）——Overpass 走
    POST 提交查询体，其余第三方 API 均为 GET。`json_content_type` 是响应
    必须声明的 JSON 类型；传 None 跳过类型检查（如 raw.githubusercontent.com
    以 text/plain 返回的 GeoJSON）。
    """
    ht = tracker or health_tracker
    if not await ht.record_attempt(provider):
        return {"error": f"{provider.capitalize()} 暂时不可用（频率限制或服务故障），请稍后重试"}

    from app.core.network import get_shared_client, get_ssl_context
    from app.core.config import settings
    from aiohttp import ClientTimeout

    actual_ssl = ssl_context or get_ssl_context()
    actual_proxy = proxy if proxy is not None else (settings.HTTPS_PROXY or settings.HTTP_PROXY)

    try:
        session = await get_shared_client()
        is_post = method.upper() == "POST"
        request = session.post if is_post else session.get
        kwargs: dict = {"data": data} if is_post else {"params": params}
        # 取数边界（ADR-0357）：``redirect_gate`` 在场 → 不让 aiohttp 自动跟随，
        # 每一跳重定向先过门（白名单外/私网目标 typed 拒绝，绝不静默改道）；
        # 缺席 → 显式 allow_redirects=True 与既有默认语义逐字节一致。
        # 注意：手动跟随不做 301/302/303 的 POST→GET 方法改写（aiohttp 自动
        # 跟随会降级）——当前组合调用方均为 GET；若未来 POST 调用方启用
        # gate，需先补方法改写语义。另：``max_bytes`` 路径直接 json.loads
        # 有界字节，``json_content_type`` 声明校验在该路径不生效（fetch 缝
        # 本就传 None）——两者同时严格使用的调用方需自证语义。
        hop_cap = _REDIRECT_HOP_CAP if redirect_gate is not None else 0
        hop_left = hop_cap
        current_url = url
        while True:
            async with request(
                current_url,
                ssl=actual_ssl,
                proxy=actual_proxy,
                timeout=ClientTimeout(total=timeout),
                allow_redirects=(redirect_gate is None),
                **kwargs,
            ) as resp:
                if resp.status in {301, 302, 303, 307, 308} and redirect_gate is not None:
                    if hop_left <= 0:
                        await ht.record_error(provider)
                        return {"error": (
                            f"{provider.capitalize()} 重定向跳数超上限"
                            f"（>{_REDIRECT_HOP_CAP}），已停止跟随"),
                            "error_type": "RedirectLoop"}
                    location = resp.headers.get("Location", "")
                    target = urljoin(current_url, location)
                    gate_err = redirect_gate(target)
                    if gate_err is not None:
                        await ht.record_error(provider)
                        return {"error": gate_err, "error_type": "RedirectBlocked",
                                "redirect_target": target[:512]}
                    current_url = target
                    hop_left -= 1
                    continue
                if resp.status != 200:
                    if resp.status in {400, 422}:
                        await ht.record_success(provider)
                    else:
                        await ht.record_error(provider)
                    return {"error": f"{provider.capitalize()} API HTTP {resp.status}"}

                import json
                try:
                    if max_bytes is not None:
                        # 传输层字节帽：Content-Length 预检 + 有界读（超帽
                        # 在解析前 typed 拒绝，绝不整包进内存再校验）。
                        declared = resp.headers.get("Content-Length", "")
                        if declared.isdigit() and int(declared) > max_bytes:
                            await ht.record_error(provider)
                            return {"error": (
                                f"{provider.capitalize()} 响应声明 {declared} 字节，"
                                f"超传输上限 {max_bytes}"),
                                "error_type": "PayloadTooLarge"}
                        raw = await resp.content.read(max_bytes + 1)
                        if len(raw) > max_bytes:
                            await ht.record_error(provider)
                            return {"error": (
                                f"{provider.capitalize()} 响应体超传输上限 {max_bytes} 字节"),
                                "error_type": "PayloadTooLarge"}
                        data = json.loads(raw)
                    else:
                        data = await resp.json(content_type=json_content_type)
                except (json.JSONDecodeError, TypeError, Exception) as e:
                    await ht.record_error(provider, e)
                    return {"error": f"{provider.capitalize()} JSON decode error: {e}"}

                if business_checker is not None:
                    ok, err_msg = business_checker(data)
                    if not ok:
                        if _business_failure_kind(business_checker, data) is BusinessFailureKind.REQUEST:
                            # A healthy response rejected this query. It also breaks
                            # a run of consecutive provider failures.
                            await ht.record_success(provider)
                        else:
                            await ht.record_error(provider)
                        return {"error": err_msg}

                await ht.record_success(provider)
                return data
    except Exception as e:
        await ht.record_error(provider, e)
        return {"error": f"{provider.capitalize()} request failed", "error_type": type(e).__name__}

#: fabric 源健康记账单例（data_fabric.fallback 镜像写入；snapshot 合并输出）
fabric_health_bridge = FabricHealthBridge()


def FabricHealthBridge_states() -> dict[str, dict]:
    return fabric_health_bridge.states()
