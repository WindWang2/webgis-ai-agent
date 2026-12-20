"""网络请求工具模块"""
import asyncio
import ssl
import logging
import threading
import weakref
from typing import Any

import aiohttp
import certifi

logger = logging.getLogger(__name__)

def get_ssl_context(verify: bool = True) -> ssl.SSLContext:
    """
    获取跨平台 SSL 上下文。
    
    Args:
        verify: 是否验证 SSL 证书。生产环境必须为 True；仅允许在显式配置
                ALLOW_INSECURE_SSL=true 时使用 verify=False。
    """
    if not verify:
        import os
        if os.environ.get("ALLOW_INSECURE_SSL", "").lower() not in ("1", "true", "yes"):
            raise ValueError(
                "SSL verification is disabled but ALLOW_INSECURE_SSL is not set. "
                "Refusing to create insecure SSL context. "
                "Set ALLOW_INSECURE_SSL=true explicitly if you really want this."
            )
        logger.warning("SSL verification DISABLED — ALLOW_INSECURE_SSL is set. This is insecure.")
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
        
    ctx = ssl.create_default_context()
    try:
        # 使用 certifi 提供的 CA 证书，确保跨平台一致性
        ctx.load_verify_locations(certifi.where())
    except Exception as e:
        logger.warning(f"Failed to load certifi CA certs: {e}. Falling back to default system certs.")
        # 如果 certifi 失败，尝试系统默认路径（aiohttp 默认行为）
        pass
    return ctx

def get_base_headers() -> dict:
    """获取基础请求头，符合 Nominatim 等服务的 Usage Policy。

    Nominatim 的 Usage Policy 要求 UA 带**真实可联系**的应用标识；此前 UA 里的
    `contact@example.com` 是 example.com 占位邮箱（保留示例域名，非真实联系方式），
    被 Nominatim 直接返回 403 "Access denied"（实测）。改为只保留应用名 + 项目 URL，
    不再携带占位邮箱。
    """
    return {
        "User-Agent": "WebGIS-AI-Agent-V2/1.0 (https://github.com/WindWang2/webgis-ai-agent)",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept": "application/json",
    }

def _egress_trace_config_if_active():
    """allowlist 模式下返回 egress 守卫 TraceConfig；否则 None（零开销路径）。

    ADR-197：cloud 默认不装 trace——行为与守卫引入前逐字节一致。session
    按 loop 池化复用，模式/白名单变更以进程重启生效（Settings 为启动期
    配置，与仓库现有语义一致）。
    """
    from app.core.egress import assert_egress_allowed, current_policy

    if current_policy().mode != "allowlist":
        return None

    async def _on_request_start(session, trace_ctx, params):
        # 在连接建立之前触发；拒绝 = AirGappedEgressError 直达调用方。
        # aiohttp TraceConfig 信号要求 async 接收器（aiosignal await）。
        assert_egress_allowed(str(params.url))

    async def _on_request_redirect(session, trace_ctx, params):
        # review P0-1：redirect 跳不触发 on_request_start——若只挂首跳
        # 信号，302 Location 指向公网/元数据端点就是出网逃逸通道。此处
        # 对解析后的绝对目标重过守卫（Location 相对路径经 url.join 折叠；
        # 头缺失/非法时交由 aiohttp 自身失败，不做越权判定）。
        location = params.response.headers.get("Location")
        if not location:
            return
        try:
            from yarl import URL as _URL

            target = params.url.join(_URL(location))
        except Exception:  # noqa: BLE001 — 非法 Location 交由请求层失败
            return
        assert_egress_allowed(str(target))

    trace = aiohttp.TraceConfig()
    trace.on_request_start.append(_on_request_start)
    trace.on_request_redirect.append(_on_request_redirect)
    return trace


async def create_client_session(**kwargs) -> aiohttp.ClientSession:
    """
    创建一个预配置的 aiohttp.ClientSession。
    会自动处理 Proxy 设置（如果配置了）。

    SSRF (#2387)：默认挂 SafeResolver 连接期 DNS 钉扎（与
    ``safe_fsspec_http_client`` / ``SSRFSafeHTTPAdapter`` 同语义），杜绝
    ``validate_url`` 预检通过后 DNS 重绑定到 IMDS。调用方传入自建
    ``connector`` 时视为自行负责解析策略，不再覆盖。
    """
    headers = get_base_headers()
    if "headers" in kwargs:
        headers.update(kwargs.pop("headers"))

    allow_private = bool(kwargs.pop("allow_private", False))

    # egress 守卫（ADR-0197）：allowlist 模式下每请求出网前过白名单；
    # 与调用方自带 trace_configs 合并，不覆盖。
    guard_trace = _egress_trace_config_if_active()
    if guard_trace is not None:
        kwargs["trace_configs"] = [guard_trace, *kwargs.pop("trace_configs", [])]

    # 连接期 DNS 钉扎：未显式传入 connector 时强制 SafeResolver。
    # （ADR-0216：实现原件 kernel 化于 app.core.ssrf_http；曾误引
    # app.services.data_fabric.security，构成 core→services 回潮边。）
    # fake-ip 豁免与 validate_url 同口径（WP4）：白名单公开数据源主机 +
    # fake-ip 段才放行，真私网与非白名单主机仍拦截。
    if "connector" not in kwargs:
        from app.core.ssrf_http import ssrf_safe_tcp_connector

        kwargs["connector"] = ssrf_safe_tcp_connector(
            allow_private=allow_private, fake_ip_exempt=True
        )

    # 注意：aiohttp.ClientSession 不直接在构造函数中接收 proxy，
    # 但我们可以在这层封装中处理通用的握手逻辑或默认设置。
    # 实际请求时推荐使用 session.get(..., proxy=settings.HTTP_PROXY)
    return aiohttp.ClientSession(headers=headers, **kwargs)


# ── 共享连接池（供 chinese_maps.py 的多 provider 共用）───────────────────────

# Per-event-loop registry (fix #933): the shared session and its lock must not
# be reused across worker-thread event loops created via asyncio.run().  A
# module-level asyncio.Lock / aiohttp.ClientSession binds to the loop that
# created it; reusing it on a different loop raises
# "Timeout context manager should be used inside a task" /
# "Future attached to a different loop".
#
# The session and lock are attributes of the loop, not WeakKeyDictionary
# values. ClientSession._loop and asyncio.Lock._loop strongly reference the
# loop, so a weak-key entry whose value points back at the key is never
# collected. A cycle stored on the loop itself is collectable by cyclic GC
# once external references drop. WeakSet only remembers loops for shutdown.
_SESSION_ATTR = "_webgis_shared_http_session"
_LOCK_ATTR = "_webgis_shared_http_lock"
_known_loops: weakref.WeakSet = weakref.WeakSet()
_registry_lock = threading.Lock()

# Legacy aliases kept for backward compatibility (tests may import them).
# They always mirror the *calling* loop's entry after each public call.
_shared_session: aiohttp.ClientSession | None = None
_shared_session_loop: asyncio.AbstractEventLoop | None = None


def _loop_session(loop: asyncio.AbstractEventLoop) -> aiohttp.ClientSession | None:
    return getattr(loop, _SESSION_ATTR, None)


def _set_loop_session(loop: asyncio.AbstractEventLoop, session: aiohttp.ClientSession | None) -> None:
    if session is None:
        try:
            delattr(loop, _SESSION_ATTR)
        except AttributeError:
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
        return
    setattr(loop, _SESSION_ATTR, session)
    _known_loops.add(loop)


def _get_loop_lock(loop: asyncio.AbstractEventLoop) -> asyncio.Lock:
    """Return the asyncio.Lock for *loop*, creating it atomically."""
    with _registry_lock:
        lock = getattr(loop, _LOCK_ATTR, None)
        if lock is None:
            lock = asyncio.Lock()
            setattr(loop, _LOCK_ATTR, lock)
            _known_loops.add(loop)
        return lock


class _PerLoopLockProxy:
    """Proxy so legacy `async with _pool_lock:` is per-loop safe.

    Before #933, `_pool_lock = asyncio.Lock()` was instantiated at import and
    then awaited from worker-thread loops — violating asyncio's loop affinity.
    This proxy delegates every `async with _pool_lock` to the *current*
    running loop's lock, so old import sites remain correct without code
    changes.
    """

    def __init__(self) -> None:
        self._held: weakref.WeakKeyDictionary[asyncio.Task[Any], asyncio.Lock] = weakref.WeakKeyDictionary()
        self._guard = threading.Lock()

    async def __aenter__(self) -> asyncio.Lock:
        await self.acquire()
        return _get_loop_lock(asyncio.get_running_loop())

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> bool:
        self.release()
        return False

    async def acquire(self) -> bool:
        lock = _get_loop_lock(asyncio.get_running_loop())
        await lock.acquire()
        task = asyncio.current_task()
        if task is None:
            lock.release()
            raise RuntimeError("lock acquisition requires a task")
        with self._guard:
            self._held[task] = lock
        return True

    def release(self) -> None:
        try:
            task = asyncio.current_task()
        except RuntimeError:
            return
        with self._guard:
            lock = self._held.pop(task, None) if task is not None else None
        if lock is not None:
            lock.release()

    def locked(self) -> bool:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        with _registry_lock:
            lock = getattr(loop, _LOCK_ATTR, None)
        return lock.locked() if lock is not None else False


_pool_lock = _PerLoopLockProxy()


def _shared_session_usable() -> bool:
    """缓存 session 只有在「未关闭」且其事件循环仍存活时才可复用。

    session 是在创建它的那个 event loop 上工作的；若该 loop 已被关闭（例如前一个
    测试的函数级 loop），继续复用或 close 它都会在已关闭的 loop 上调度任务并抛出
    ``RuntimeError: Event loop is closed``。此时必须当作不可用并重新创建。

    Per-loop variant: checks the *current* running loop's session only; returns
    False when called outside a running loop.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    with _registry_lock:
        sess = _loop_session(loop)
    if sess is None or sess.closed:
        return False
    return not loop.is_closed()


async def get_shared_client() -> aiohttp.ClientSession:
    """返回跨请求复用的 aiohttp ClientSession（TCP connector pool）。

    与每次 `async with aiohttp.ClientSession()` 比较：
    - 避免频繁 TCP 握手，降低延迟
    - 为 ProviderHealthTracker 提供统一的速率计数注入点
    注意：并发量由调用方的 Semaphore / rate limiter 另行约束，非此模块负责。

    WP4 出站收口（2026-12-19）：connector 统一挂 SafeResolver 连接期 DNS
    钉扎（与 ``create_client_session`` 同语义）——tracked_provider_get /
    cached_get_json 的全部公开 API 入口（OSRM / 天气 / GBIF / World Bank /
    Nominatim / Overpass …）此前在 unrestricted 模式下没有任何连接期私网
    拒绝，预检也不经过 validate_url。fake-ip 代理豁免与 validate_url 同口径
    （白名单公开数据源主机 + fake-ip 段才放行）。
    """
    global _shared_session, _shared_session_loop
    loop = asyncio.get_running_loop()
    lock = _get_loop_lock(loop)
    async with lock:
        # Re-check under lock (double-checked) — another coroutine on the same
        # loop may have created the session while we waited for the lock.
        with _registry_lock:
            sess = _loop_session(loop)
            if sess is not None and not sess.closed and not loop.is_closed():
                _shared_session = sess
                _shared_session_loop = loop
                return sess
            # Stale entry (closed session) — drop it; a new one will be created.
            if sess is not None and sess.closed:
                _set_loop_session(loop, None)

        from app.core.ssrf_http import ssrf_safe_tcp_connector

        conn = ssrf_safe_tcp_connector(
            fake_ip_exempt=True, ttl_dns_cache=300, limit=20, limit_per_host=10
        )
        session_kwargs: dict[str, Any] = {}
        guard_trace = _egress_trace_config_if_active()
        if guard_trace is not None:
            session_kwargs["trace_configs"] = [guard_trace]
        new_sess = aiohttp.ClientSession(
            connector=conn,
            timeout=aiohttp.ClientTimeout(total=10),
            headers=get_base_headers(),
            **session_kwargs,
        )
        with _registry_lock:
            _set_loop_session(loop, new_sess)
            _shared_session = new_sess
            _shared_session_loop = loop
        return new_sess


async def close_shared_client() -> None:
    """服务关闭时释放共享 session。应在 FastAPI lifespan shutdown 事件中调用。"""
    global _shared_session, _shared_session_loop
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        # No running loop (e.g. called from sync context after the loop was
        # closed). Best-effort: close all known sessions whose loops are still
        # open by scheduling closes on their own loops if possible; otherwise
        # just drop references — weak dict will GC them.
        with _registry_lock:
            loops = list(_known_loops)
            _shared_session = None
            _shared_session_loop = None
        items = [(sess_loop, _loop_session(sess_loop)) for sess_loop in loops]
        for sess_loop, _sess in items:
            _set_loop_session(sess_loop, None)
            try:
                delattr(sess_loop, _LOCK_ATTR)
            except AttributeError:
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
        for sess_loop, sess in items:
            if sess is None or sess.closed:
                continue
            if sess_loop.is_closed():
                continue
            # Try to close on its own loop if that loop is still running in
            # another thread; otherwise ignore (GC will reap).
            try:
                if sess_loop.is_running():
                    fut = asyncio.run_coroutine_threadsafe(sess.close(), sess_loop)
                    fut.result(timeout=2)
                else:
                    # Loop exists but not running — spin a temporary run to close.
                    # aiohttp close must be awaited on the session's loop; if we
                    # can't, just drop.
                    pass
            except Exception:
                logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
        return

    lock = _get_loop_lock(loop)
    async with lock:
        with _registry_lock:
            sess = _loop_session(loop)
            _set_loop_session(loop, None)
            # Update legacy aliases if they pointed at this loop's session.
            if _shared_session_loop is loop:
                _shared_session = None
                _shared_session_loop = None
        if sess is not None and not sess.closed:
            if not loop.is_closed():
                await sess.close()
        # Clean up the lock entry for this loop (no longer needed).
        try:
            delattr(loop, _LOCK_ATTR)
        except AttributeError:
            logger.debug("suppressed non-fatal error (best-effort path)", exc_info=True)
