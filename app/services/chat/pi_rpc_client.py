"""PiRpcClient - the deep RPC-client core for the Pi agent bridge.

Owns the Pi subprocess lifecycle (spawn, readiness poll, teardown) and the
async JSON-RPC multiplexing over stdin/stdout (request/future registry, pipe
writes via executor, response/event routing). This is the one genuinely deep
module extracted from ``app/agent_pi_bridge.py`` (architecture-review F3).

Interface:
    - :meth:`start` / :meth:`stop` - subprocess lifecycle
    - :meth:`request` - send a JSON-RPC command, await the multiplexed response
    - :attr:`events` - the raw ``AgentSessionEvent`` queue (consumed by the mapper)
    - :attr:`process_died` - True after the Pi process exits (lets the bridge
      fall back to the legacy path)
    - :attr:`process_died_event` - public ``asyncio.Event`` set at the same
      moment ``process_died`` flips True; ``start()`` clears both so a stale
      death can't fast-fail a healthy respawned turn. Lets a streaming turn
      park on ``{events.get(), process_died_event.wait()}`` and learn of a
      mid-stream death promptly instead of via heartbeat silence.

The ADR-0022 dispatch-result cache and the two dispatch adapters stay in
``agent_pi_bridge.py`` - this module has no knowledge of tool dispatch.
"""
from __future__ import annotations

import asyncio
import atexit
import json
import logging
import os
import re
import subprocess
import tempfile
import time
import weakref
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

from app.agent_pi_bridge import PiRpcError, PiVendorReportedError
from app.lib.redaction import scrub_secret_strings


class IssuedRequest(NamedTuple):
    """G22-P1：``PiRpcClient.issue`` 的产物 —— 已写出、待收响应的请求句柄。

    ``id`` 是 pending 表键；``future`` 由 ``_handle_response`` 解。调用方经
    ``collect`` 收响应（超时/F19 清理语义与 ``request()`` 一致）。
    """

    id: str
    command: str
    future: "asyncio.Future[Any]"


def _write_agent_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """Publish whole configuration files atomically across worker spawns."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding=encoding, dir=path.parent,
                                         prefix=f".{path.name}.", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

logger = logging.getLogger(__name__)

# ── worker spawn 基础旗标（单一事实源，ADR-0335 WP3）────────────────────────
# GIS product: Pi is the host, not a coding agent. Built-in bash/read/write/
# edit would otherwise swallow GIS failures (live: cartography status
# validation error → bash). Extension tools stay enabled.
# ``--no-session`` 是 vendor tree/fork 恢复能力的**事实锚点**：宿主 worker
# 不携带 vendor 侧持久会话 —— ADR-0308 Context（"vendor 侧无持久会话"）
# 与 ADR-0335 WP3 的 ``tree_restore_unsupported`` typed 披露据此判定
# （:func:`vendor_persisted_sessions_enabled`），未来若改 spawn 携带
# session 文件，仅需在此处改旗标（探针随事实自动翻转，不散落判定）。
VENDOR_RPC_BASE_FLAGS = ("--mode", "rpc", "--no-session", "--no-builtin-tools")


def vendor_persisted_sessions_enabled() -> bool:
    """vendor 侧持久会话是否在 worker spawn 面启用（当前恒 False）。

    事实探针（不写死结论）：spawn 旗标含 ``--no-session`` → vendor 无
    可恢复的会话文件/tree，RPC 协议的 fork/get_tree 命令面对空会话无
    意义。continuation_checkpoint.restore_continuation 的
    ``vendor_tree.supported`` 披露消费本探针。
    """
    return "--no-session" not in VENDOR_RPC_BASE_FLAGS


# Bundled Pi (vendor/pi) — never the user's global `pi` CLI / ~/.pi tree.
REPO_ROOT = Path(__file__).resolve().parents[3]
# Pi ≥v1.5.0 ships `dist/bundle/rpc-entry.js`; loading even an .mjs extension
# also requires its locked external jiti package under vendor/pi/node_modules.
# The tsgo-emitted `dist/rpc-entry.js` (workspace-wide build) stays a fallback
# for source checkouts. First existing entry wins; pi_doctor surfaces which.

# ADR-0301 D4：开发期 vendor 目录 override（仅显式 opt-in）。生产镜像与 CI 不设置
# 该变量，行为与默认路径完全一致；设置后 identity/doctor 会把来源标注为
# env_override（身份可追溯）。指向非 Pi checkout 时忽略并回退 canonical 路径。
PI_VENDOR_DIR_ENV = "PI_VENDOR_DIR"


def vendor_pi_dir() -> tuple[Path, str]:
    """(directory, source) — ``source`` is ``"default"`` or ``"env_override"``."""
    override = os.environ.get(PI_VENDOR_DIR_ENV, "").strip()
    if override:
        candidate = Path(override).expanduser().resolve()
        if (candidate / "package.json").is_file():
            return candidate, "env_override"
        logger.warning(
            "CONFIG: ignoring %s=%r — not a Pi checkout (no package.json); "
            "using canonical vendor/pi",
            PI_VENDOR_DIR_ENV, override[:128],
        )
    return REPO_ROOT / "vendor" / "pi", "default"


def pi_rpc_entry_candidates(vendor_dir: Path | None = None) -> tuple[Path, ...]:
    base = (vendor_dir or vendor_pi_dir()[0]) / "packages" / "coding-agent" / "dist"
    return (base / "bundle" / "rpc-entry.js", base / "rpc-entry.js")


def _strict_compat_overrides() -> dict:
    """provider strict 上送的 compat 合并键（GOAL-20261205-P4，ADR-0328）。

    薄委托到 ``model_runtime.strict_compat``（能力表 + PI_PROVIDER_STRICT_TOOLS
    kill-switch 的唯一 vendor 通道挂点）；延迟 import —— 本模块可在 app
    上下文外被测试加载，strict_compat 的重依赖不得阻断 spawn 面。
    """
    try:
        from app.services.chat.model_runtime.strict_compat import (
            strict_compat_overrides,
        )

        return strict_compat_overrides()
    except Exception:  # noqa: BLE001 — 投影增值，绝不阻断 spawn
        logger.debug("[PiRpcClient] strict compat projection unavailable", exc_info=True)
        return {}


def models_json_entry_with_window(mid: str) -> dict:
    """spawn ``models.json`` 条目 + descriptor 确证 contextWindow（WP3）。

    此前 vendor 对未知模型一律按默认 128k 窗口跑自动压缩
    （provider-composer 兜底），与真实模型窗口脱钩；descriptor 确证窗口
    经 models.json 进 vendor。描述符缺席/异常/非法值 → 不写该键（vendor
    默认不变，绝不编造）。
    """
    from app.services.visual_context.profile import model_catalog_entry

    entry = model_catalog_entry(mid, mid, True)
    try:
        from app.services.chat.model_runtime.descriptors import (
            get_model_descriptor_registry,
        )

        desc = get_model_descriptor_registry().get(mid)
        window = getattr(desc, "context_window", None) if desc else None
        if isinstance(window, int) and 0 < window <= 10_000_000:
            entry["contextWindow"] = int(window)
    except Exception:  # noqa: BLE001 — 投影增值，绝不阻断 spawn
        logger.debug(
            "[PiRpcClient] contextWindow projection unavailable for %s",
            mid, exc_info=True,
        )
    return entry


def resolve_pi_rpc_entry() -> Path:
    """First built Pi RPC entry that exists (bundle preferred), else the
    canonical bundle path (so the FileNotFoundError names the primary target)."""
    candidates = pi_rpc_entry_candidates()
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


# Evaluated at import: an env override set before process start wins; tests that
# mutate the environment afterwards should call resolve_pi_rpc_entry() directly.
PI_RPC_ENTRY = resolve_pi_rpc_entry()

#: 版本探针超时（秒）。探针每次 spawn 一个 ``node --version`` 进程，必须短。
PI_VERSION_PROBE_TIMEOUT = 10.0


_ENTRY_VERSION_OUTPUT: dict[tuple[str, int], str | None] = {}


def pi_entry_version_output(target: Path, *, timeout: float) -> str | None:
    """Cache version output (including failed probes) until the entry changes."""
    try:
        key = (str(target), target.stat().st_mtime_ns)
    except OSError:
        return None
    if key not in _ENTRY_VERSION_OUTPUT:
        try:
            result = subprocess.run(
                ["node", str(target), "--version"],
                capture_output=True, text=True, timeout=timeout,
            )
            output = result.stdout.strip() if result.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            output = None
        _ENTRY_VERSION_OUTPUT[key] = output
    return _ENTRY_VERSION_OUTPUT[key]


def probe_pi_entry_version(entry: Path | None = None) -> tuple[str | None, str]:
    """Return an exact version reported by the actual RPC entry and its provenance."""
    target = Path(entry) if entry is not None else resolve_pi_rpc_entry()
    output = pi_entry_version_output(target, timeout=PI_VERSION_PROBE_TIMEOUT)
    if output and re.fullmatch(r"(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)", output):
        return output, "entry_probe"
    return None, "unknown"


PI_AGENT_DIR = REPO_ROOT / ".pi" / "agent"
DEFAULT_SESSION_DIR = REPO_ROOT / ".pi" / "sessions"
BUNDLED_PI_PROVIDER = "webgis"

def _env_int(name: str, default: int) -> int:
    """Positive-int env with a safe fallback (import-time; never raise)."""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        logger.warning(
            "CONFIG-04: ignoring invalid %s=%r, using default %s", name, raw, default,
        )
        return default
    if value <= 0:
        logger.warning(
            "CONFIG-04: ignoring non-positive %s=%r, using default %s",
            name, raw, default,
        )
        return default
    return value


# REVIEW-P2 (Pi subprocess trust boundary):
# Cap a single stdout line at 16 MiB. Pi is a trusted subprocess, but "trusted"
# does not mean "well-behaved under every condition" — a runaway tool payload,
# a corrupted stream, or a debug log line that omits its trailing newline would
# otherwise buffer indefinitely in the reader thread and OOM the worker.
# 16 MiB is well above any legitimate AgentSessionEvent we have observed
# (typical tool-execution-end events are <10 KiB even with geojson refs).
MAX_STDOUT_LINE_BYTES = _env_int("PI_MAX_STDOUT_LINE_BYTES", 16 * 1024 * 1024)

# Cap the event queue at 1024 entries. A disconnected or slow SSE consumer
# would otherwise let events accumulate without bound; the previous unbounded
# asyncio.Queue meant a single abandoned chat turn could grow the process
# indefinitely. On overflow we drop new events and log — the alternative
# (blocking the reader) backpressures Pi's stdout pipe and can hang the
# subprocess, which is worse.
MAX_EVENT_QUEUE_SIZE = _env_int("PI_MAX_EVENT_QUEUE_SIZE", 1024)

# ── v1.6.0 stderr 诊断行识别（观测面增量）────────────────────────────────
# vendor/packages/coding-agent/src/modes/diagnostics-stderr.ts（v1.6.0）：
# writeDiagnosticsToStderr 把 runtime 诊断写成 `Error: {message}` /
# `Warning: {message}` / 无前缀 dim info 行。RPC 模式 rebind 后经
# rpc-mode.ts setRebindSession 落 stderr（stdout 永远只走 RPC 协议）。
# chalk 在管道（非 TTY）下退化为纯文本；FORCE_COLOR 存在时整行包 ANSI
# 码 —— 匹配前先剥 ANSI，两种形态都命中。
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")
_STDERR_DIAGNOSTIC_PREFIXES = ("Error: ", "Warning: ")
# 诊断消息可能列举多个文件/模型回退详情 —— 比普通 stderr 行给更宽的界。
_STDERR_DIAG_LOG_CAP = 300


def is_stderr_diagnostic_line(line: "str | bytes") -> bool:
    """Pure predicate: does this stderr line carry a vendor runtime diagnostic?

    Matches ``writeDiagnosticsToStderr``'s actual output format exactly
    (``Error: ``/``Warning: `` prefixes after ANSI stripping). Bare info
    lines carry no prefix in the vendor format — they stay DEBUG rather
    than risk false positives on arbitrary stderr noise. Accepts bytes
    (real pipes are binary) or str.
    """
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    plain = _ANSI_ESCAPE_RE.sub("", line).strip()
    return plain.startswith(_STDERR_DIAGNOSTIC_PREFIXES)


# ── WP2（GOAL-20261127-01）：provider 观测结构化行 ─────────────────────────
#
# 扩展 after_provider_response（v1.6.1 C24：对失败与每次重试尝试都触发）的
# 唯一宿主可达通道是 stderr（RPC stdout 不转发该事件）。行格式由扩展固定：
#   [webgis-tools][provider-obs] status=NNN retry_after=X|-
# 这里只做**纯解析**（有界整数/浮点、越界拒收），消费（健康表回写）由桥侧
# 注入的 sink 承担 —— 与 set_ui_request_sink 同款注入模式，本模块不感知路由。

_PROVIDER_OBS_RE = re.compile(
    r"\[webgis-tools\]\[provider-obs\]\s+status=(\d{3})(?:\s+retry_after=(-?\d+(?:\.\d+)?|-))?"
)

#: ADR-0332 WP1：vendor 通道 strict 回落上报行（扩展 after_provider_response
#: 首个 400 后打出；ADR-0335 WP1 起扩展侧按 400 文本分类——仅 strict/json
#: schema/tool schema 命中才回落并打本行，行含可选 ``reason=<code>`` 段；
#: context_length/other 类不回落，改打 ``[strict-observed]`` 行，见
#: :func:`parse_strict_observation`）。tools 为逗号连接的工具名，行尾锚定
#: —— 值内任何越界字符即整行不采信。
#: ADR-0335 WP4（P2-8 清偿）：名单字符上限从硬编码 600 改为可配置
#: （``PI_STRICT_FALLBACK_LINE_CAP``，默认 600；扩展侧同键截断，两侧一致
#: 升高即解除「12 名单 × 600 字符」耦合）。非法/越界值回落默认（不盲信 env）。
_STRICT_FALLBACK_LINE_CAP_DEFAULT = 600
STRICT_FALLBACK_LINE_CAP_ENV = "PI_STRICT_FALLBACK_LINE_CAP"
_strict_fallback_re_cache: "dict[int, re.Pattern]" = {}


def strict_fallback_line_cap() -> int:
    """strict-fallback 上报行字符上限（可配置；默认 600）。

    上界 200_000 防御性封顶（stderr 单行诊断本身有界）；下界 128 保证
    至少可容纳锚点 + 少量工具名；非法值（非整数/越界）一律回落默认。
    """
    raw = (os.getenv(STRICT_FALLBACK_LINE_CAP_ENV) or "").strip()
    if not raw:
        return _STRICT_FALLBACK_LINE_CAP_DEFAULT
    try:
        value = int(raw)
    except ValueError:
        return _STRICT_FALLBACK_LINE_CAP_DEFAULT
    return value if 128 <= value <= 200_000 else _STRICT_FALLBACK_LINE_CAP_DEFAULT


def _strict_fallback_re(cap: int) -> "re.Pattern":
    rx = _strict_fallback_re_cache.get(cap)
    if rx is None:
        if len(_strict_fallback_re_cache) > 8:
            _strict_fallback_re_cache.clear()
        rx = re.compile(
            r"\[webgis-tools\]\[strict-fallback\](?: reason=([a-z0-9_]{1,64}))?"
            r"\s+tools=([A-Za-z0-9_.,\-]{1,%d})\s*$" % cap
        )
        _strict_fallback_re_cache[cap] = rx
    return rx


def parse_strict_fallback_line(line: "str | bytes") -> "Optional[dict]":
    """stderr 行 → ``{"tools": [...], "reason": <code>}``，或 None（非回落行）。

    纯函数；工具名白名单字符集（名字面 [A-Za-z0-9_.-]，逗号分隔），超界
    字符即整行不采信（诊断面不透传自由文本，与 provider-obs 同纪律）。
    ``reason`` 缺席（ADR-0332 旧行格式）→ ``"invalid_tool_schema"``（既有
    语义：命中分类才回落）；新行格式由扩展侧显式携带。reason 白名单外
    （含大写/越界字符）整行不采信 —— 与 tools 同纪律。
    """
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    match = _strict_fallback_re(strict_fallback_line_cap()).search(
        _ANSI_ESCAPE_RE.sub("", line)
    )
    if match is None:
        return None
    names = [n for n in match.group(2).split(",") if n]
    if not names:
        return None
    return {"tools": names, "reason": match.group(1) or "invalid_tool_schema"}


#: ADR-0308/0332 既有词表之外的 strict-observed reason_code（ADR-0335 WP1）：
#: 400 命中分类但**不属于** strict 回落语义（context_length / other）时扩展
#: 打 ``[strict-observed] reason=<code>`` 行 —— 只观测计数，绝不剥除。
_STRICT_OBSERVED_RE = re.compile(
    r"\[webgis-tools\]\[strict-observed\]\s+reason=([a-z0-9_]{1,64})\s*$"
)


def parse_strict_observation(line: "str | bytes") -> "Optional[dict]":
    """stderr ``[strict-observed]`` 行 → ``{"reason_code": <code>}`` 或 None。

    non-fallback 400 的 typed 观测（pi_doctor ``fallback_signal_precision``
    分母来源之一）；白名单外字符整行不采信。
    """
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    match = _STRICT_OBSERVED_RE.search(_ANSI_ESCAPE_RE.sub("", line))
    if match is None:
        return None
    return {"reason_code": match.group(1)}


def parse_provider_observation(line: "str | bytes") -> Optional[dict]:
    """stderr 行 → 有界观测 dict（{status, retry_after}）或 None（非观测行）。

    status 必须 400-599（该事件在宿主侧只对失败有意义；扩展已过滤 <400，
    解析侧再钉一次边界）。retry_after 缺席/"-" → None（诚实未知）。
    """
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    match = _PROVIDER_OBS_RE.search(_ANSI_ESCAPE_RE.sub("", line))
    if match is None:
        return None
    status = int(match.group(1))
    if not (400 <= status <= 599):
        return None
    retry_after: Optional[float] = None
    raw_ra = match.group(2)
    if raw_ra and raw_ra != "-":
        value = float(raw_ra)
        if 0 <= value <= 3600:  # 有界：超过 1h 的 retry-after 不采信
            retry_after = value
    return {"status": status, "retry_after": retry_after}


# ── WP3（GOAL-20261128-01，v1.7.0 #12523）：models.json 诊断行分类 ──────────
#
# v1.7.0 起 createAgentSessionServices() 把无效 models.json 作为
# {type:"warning", message:"models.json error: ..."} 推入 runtime diagnostics；
# RPC 模式经 writeDiagnosticsToStderr 在**启动与 session rebind 两个时机**
# 落 stderr（main.ts startupDiagnostics + rpc-mode setRebindSession；stdout
# 永远只走 RPC 协议）。行前缀仍是 v1.6.0 的 `Warning: {message}` /
# `Error: {message}`（diagnostics-stderr.ts），新增的只是这条 message。
# 整条多行诊断交给一次 console.error，到 stderr 后**按行到达**：首行带前缀与
# `models.json error:` 锚点，续行（typebox 条目 `- <path>: <msg>`、
# `File: <path>`）无锚点 —— 只存在于环内。
# contextWindow 等类型错误在上游 schema 校验层检出（model-config.ts，
# v1.6.1→v1.7.0 零 diff）——变化的是"报出来"不是"检出"。
#
# 分类是**纯函数**：只钉上游有事实锚点的行形态（models.json 诊断首行）；
# 其余 vendor 诊断不发明子类。severity 直接取前缀（warning ≠ fatal：vendor
# 只对 type:"error" 才 exit(1)，宿主不得把 warning 升级为致命，也不得吞掉）。
#
# **原始 stderr 行与锚点行自由文本都不出进程**（GOAL-20261128-01 R1-P1-1 /
# R2-P3-1）：环是 worker 进程级累计状态（PI_BRIDGE_POOL_SIZE 默认 1 —— 所有
# 会话共用一个 worker），含他会话 turn 的 provider 观测行与扩展文本；而锚点行
# 自由文本形态不可预期（Node JSON.parse 的报错会内嵌 ~20 字符**源码片段**，
# 可带出 models.json 里的字面值）。API 面只暴露 typed_projection()：封闭词表
# category + 按形态校验的 typebox 条目 + 正则提取的 token + 常量；全文留在
# 进程内（停机日志 / `[PiStderrDiagnostic]` WARNING 日志）。provider 失败的
# 权威视图在路由健康表（GOAL-20261127-01），不在此重复。
_MODELS_JSON_ERROR_RE = re.compile(r"^(Error|Warning): models\.json error:( .*)?$")
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)

#: category 封闭词表 → 上游字面锚点（model-config.ts load() 的三种失败 +
#: model-runtime.ts getError() 的两类附加来源）。顺序即优先级；全部不中 →
#: "unknown"（诚实未知，不猜）。前四类均在真实 rpc-entry 上复现（前三类见
#: 契约车道）；availability_refresh 仅源码锚定（model-runtime.ts:519）。
_MODELS_JSON_CATEGORY_ANCHORS: "tuple[tuple[str, re.Pattern[str]], ...]" = (
    ("schema_invalid", re.compile(r"^Invalid models\.json schema:")),
    ("parse_error", re.compile(r"^Failed to parse models\.json:")),
    ("load_error", re.compile(r"^Failed to load models\.json:")),
    ("provider_composition", re.compile(r'^Provider "')),
    ("availability_refresh", re.compile(r"^Availability refresh: ")),
)
MODELS_JSON_CATEGORIES = tuple(
    name for name, _ in _MODELS_JSON_CATEGORY_ANCHORS
) + ("unknown",)

#: 使会话模型无法成立的配置失败类别（宿主 models.json 单 provider）：vendor
#: 对这类配置下的**每个** prompt 都是确定性拒绝，"重试无用"为真。另两类
#: （availability_refresh / unknown）下配置文件可能合法 —— 一次瞬态拒绝
#: （压缩进行中 / "Agent is already processing" / 扩展 input handler 抛错 /
#: OAuth 网络不可用）不得据此被判成确定性的配置错误（review R3-P3-1）。
MODELS_JSON_PROMPT_BLOCKING_CATEGORIES = frozenset({
    "schema_invalid", "parse_error", "load_error", "provider_composition",
})

#: typebox 条目形态（上游格式串 ``  - ${formatValidationPath(error)}:
#: ${error.message}``，model-config.ts:197）：path 是 instancePath 的 ``.``
#: 连接串 —— 无空白、无冒号。只有 schema_invalid 类的块接纳条目。
_TYPEBOX_ITEM_RE = re.compile(r"^- (?P<path>[^\s:]{1,200}): (?P<message>\S.*)$")
#: 锚点行自由文本里允许出面的 token（只投影匹配到的那一小段，其余丢弃）。
_PARSE_POSITION_RES = (
    re.compile(r"\(line (?P<line>\d+) column (?P<column>\d+)\)"),
    re.compile(r"\bat position (?P<position>\d+)"),
)
_ERRNO_CODE_RE = re.compile(r"\bE[A-Z]{2,11}\b")
_COMPOSITION_PROVIDER_RE = re.compile(r'^Provider "(?P<provider>[A-Za-z0-9_.-]{1,64})"')


def _redact_for_api(text: str) -> str:
    """typed 投影出进程前的末道净化：URL 整体替换（私有 baseUrl 与查询串
    不出面）+ 仓内唯一权威的秘密形态净化（app/lib/redaction，ADR-0262）。"""
    return scrub_secret_strings(_URL_RE.sub("<url>", text))


def _anchor_tokens(category: str, text: str) -> list[str]:
    """锚点行自由文本 → 允许出面的 token（匹配不到即空；其余文本丢弃）。"""
    tokens: list[str] = []
    if category == "parse_error":
        for pattern in _PARSE_POSITION_RES:
            match = pattern.search(text)
            if match:
                tokens.append(
                    "at " + " ".join(f"{k} {v}" for k, v in match.groupdict().items())
                )
    elif category == "load_error":
        match = _ERRNO_CODE_RE.search(text)
        if match:
            tokens.append(f"errno {match.group(0)}")
    elif category == "provider_composition":
        match = _COMPOSITION_PROVIDER_RE.match(text)
        if match:
            tokens.append(f"provider {match.group('provider')}")
    return tokens


def classify_stderr_diagnostic(line: "str | bytes") -> Optional[dict]:
    """stderr 行 → models.json 诊断锚点的 typed 分类，或 None（非锚点行）。

    返回 ``{"kind": "models_config_diagnostic", "category": <封闭词表
    MODELS_JSON_CATEGORIES>, "severity": "warning"|"error", "text": <锚点后
    ≤200 字符>}``。``text`` 只供进程内派生 token，**绝不直接出面**（见模块
    注释）。本函数只做分类与长度截断，不承担脱敏。
    """
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    plain = _ANSI_ESCAPE_RE.sub("", line).strip()
    match = _MODELS_JSON_ERROR_RE.match(plain)
    if match is None:
        return None
    text = (match.group(2) or "").strip()[:200]
    category = next(
        (name for name, anchor in _MODELS_JSON_CATEGORY_ANCHORS if anchor.match(text)),
        "unknown",
    )
    return {
        "kind": "models_config_diagnostic",
        "category": category,
        "severity": "warning" if match.group(1) == "Warning" else "error",
        "text": text,
    }


# ── usage-recorder stderr 诊断的 typed 分类（ADR-0329，goal P5 WP3）────────
#
# webgis 扩展 usage_recorder.mjs 在 vendor < v1.8.0 / appendUsage 被拒 /
# 畸形 usage 拒记时向 stderr 打单行诊断（ADR-0326 留下的 typed 投影缺口）。
# 与 C25 同口径：只钉上游有事实锚点的行形态，词表封闭，自由文本不出进程
# （环内行已 redact_paths + sanitize_error_msg，出投影前再过 _redact_for_api）。
_USAGE_RECORDER_LINE_RE = re.compile(
    r"^\[webgis-tools\]\[usage-recorder\] "
    r"(?P<status>usage_recorded|usage_unknown|usage_recorder_unavailable): "
    r"(?P<detail>.*)$"
)

#: 状态词 → 已知 reason 形态锚点（detail 首词）。全不中 → "unknown"（诚实
#: 未知，不猜 —— 与 MODELS_JSON_CATEGORIES 的 unknown 尾词同口径）。
_USAGE_RECORDER_REASON_ANCHORS: "tuple[tuple[str, re.Pattern[str]], ...]" = (
    ("append_usage_missing", re.compile(r"^pi\.appendUsage missing")),
    ("append_usage_rejected", re.compile(r"^appendUsage rejected:")),
    ("incomplete_usage_refused", re.compile(r"^incomplete usage shape refused")),
)


def classify_usage_recorder_diagnostic(line: "str | bytes") -> Optional[dict]:
    """usage-recorder stderr 行 → typed 事实（状态 + 原因码），或 None。

    返回 ``{"kind": "usage_recorder_diagnostic", "status": <闭合三值词>,
    "reason_code": <封闭词表>}``。自由文本（错误消息/usageKey）不出面。
    """
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    plain = _ANSI_ESCAPE_RE.sub("", line).strip()
    match = _USAGE_RECORDER_LINE_RE.match(plain)
    if match is None:
        return None
    detail = match.group("detail")
    reason = next(
        (name for name, anchor in _USAGE_RECORDER_REASON_ANCHORS
         if anchor.match(detail)),
        "unknown",
    )
    return {
        "kind": "usage_recorder_diagnostic",
        "status": match.group("status"),
        "reason_code": reason,
    }


# ── Config (CONFIG-04: env-tunable with safe defaults) ──────────────────────

def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        logger.warning(
            "CONFIG-04: ignoring invalid %s=%r, using default %s", name, raw, default,
        )
        return default


PI_RPC_TIMEOUT = _env_float("PI_RPC_TIMEOUT", 300.0)
PI_STARTUP_READY_TIMEOUT = _env_float("PI_STARTUP_READY_TIMEOUT", 10.0)

# ADR-0288（W07）/ C14：v1.5.1 停机语义 —— stdin EOF 触发 vendor 有序
# shutdown()（dispose 等 tool settlement + credential writes，**可合法耗时
# 数秒**）；首 SIGTERM 同为有序清理；**第二**信号才立即强退。宿主侧对应：
# EOF → 有界等待（本值，默认 8s）→ 单次 SIGTERM → 有界等待 → SIGKILL。
# 我们绝不在窗口内重复发信号（会截断 vendor 清理）。
PI_GRACEFUL_STOP_TIMEOUT = _env_float("PI_GRACEFUL_STOP_TIMEOUT_S", 8.0)
#: SIGTERM 后的等待窗（终止信号已发，vendor 此刻要么已清理完要么卡死）。
PI_TERM_STOP_TIMEOUT = _env_float("PI_TERM_STOP_TIMEOUT_S", 2.0)


def _drain_and_close_stdin(proc: subprocess.Popen) -> None:
    """Close the child's stdin — v1.5.1 rpc-mode treats EOF as an orderly
    shutdown request (onInputEnd → shutdown()). Safe when already closed.

    轻量进程 double（测试桩）可能没有 ``stdin`` 属性 —— 按缺席处理
    （EOF 无从送达），有序停机阶梯的其余级（SIGTERM/SIGKILL/收尸）
    不受影响，真实 Popen 的清理语义原样保留。
    """
    try:
        stdin = getattr(proc, "stdin", None)
        if stdin is not None and not stdin.closed:
            stdin.close()
    except (BrokenPipeError, OSError):
        pass  # child already gone / pipe torn down — EOF already delivered



# Review F16: environment allowlist for the Pi subprocess.
_PI_ENV_ALLOW_EXACT = frozenset({
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TZ",
    "TMPDIR", "TEMP", "TMP", "TERM", "SYSTEMROOT", "COMSPEC", "PATHEXT",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "no_proxy", "all_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR",
    "API_PORT", "PORT", "TOOL_TIMEOUT_S",
    "WEBGIS_API_BASE", "WEBGIS_TOOL_TIMEOUT_MS",
    # LLM provider credentials Pi may legitimately need for PI_PROVIDER.
    "OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
    "GOOGLE_API_KEY", "DEEPSEEK_API_KEY", "MINIMAX_API_KEY", "OPENROUTER_API_KEY",
    "MOONSHOT_API_KEY", "DASHSCOPE_API_KEY", "ZAI_API_KEY", "GROQ_API_KEY",
    "XAI_API_KEY", "MISTRAL_API_KEY",
})
_PI_ENV_ALLOW_PREFIXES = ("LC_", "NODE_", "NPM_CONFIG_", "PI_", "XDG_")


def _pi_subprocess_env(source: "os._Environ[str] | dict[str, str]") -> dict[str, str]:
    """Allowlisted copy of ``source`` for the Pi subprocess (review F16).

    Operators can pass extra names via ``PI_ENV_PASSTHROUGH`` (comma list).
    """
    extra = {
        n.strip() for n in (source.get("PI_ENV_PASSTHROUGH") or "").split(",") if n.strip()
    }
    return {
        k: v for k, v in source.items()
        if k in _PI_ENV_ALLOW_EXACT or k in extra or k.startswith(_PI_ENV_ALLOW_PREFIXES)
    }


class PiStderrDiagnostics:
    """Bounded, redacted ring of Pi stderr diagnostics (ADR-0301 D5).

    v1.6.x RPC mode writes startup/session-replacement/extension diagnostics
    to stderr. Lines are stored truncated and path-redacted — stderr is
    diagnostics, never protocol data, and must never carry internal paths or
    credentials into durable surfaces.
    """

    MAX_LINES = 64
    MAX_LINE_CHARS = 200

    def __init__(self, max_lines: int = MAX_LINES) -> None:
        self._lines: list[str] = []
        self._stamps: list[float] = []   # 逐行宿主接收时刻（UTC epoch 秒）
        self._max_lines = max_lines
        self._total = 0

    def record(self, line: str) -> None:
        try:
            from app.utils.security import redact_paths, sanitize_error_msg

            # R1-P3-4（防御纵深）：redact_paths 之外再过 sanitize_error_msg
            # （Bearer/密钥形 token 打码）——当前 stderr 来源虽不含 header
            # 原文，诊断面不该依赖来源假设。
            redacted = redact_paths(sanitize_error_msg(line))
        except Exception:  # noqa: BLE001 — 诊断记录绝不打断读循环
            redacted = line
        self._lines.append(redacted[: self.MAX_LINE_CHARS])
        self._stamps.append(time.time())
        del self._lines[:-self._max_lines]
        del self._stamps[:-self._max_lines]
        self._total += 1

    #: models.json 诊断块投影的 detail 上限（typebox 条目 + token + File 行合计）。
    MODELS_CONFIG_MAX_DETAIL = 8

    def snapshot(self) -> dict:
        return {"total_lines": self._total, "recent": list(self._lines)}

    def typed_projection(self) -> dict:
        """API-safe typed projection (WP3，GOAL-20261128-01) — no raw lines.

        从环内**已脱敏**的存储行派生（无第二状态），词表封闭：

        - ``window_lines``：环内非空行数（ANSI 剥离后；≤ MAX_LINES）；
        - ``vendor_diagnostic_lines``：其中 ``Error: `` / ``Warning: `` 前缀的
          vendor 诊断行数 —— **只计数**（文本不出进程）；
        - ``models_config``：**最后一条** models.json 诊断的 typed 块
          ``{category, severity, detail[, detail_truncated]}``（无则缺席）；
        - ``usage_recorder``（ADR-0329）：usage-recorder 诊断行的 typed 块
          ``{count, status, reason_code, last_observed_at}``（状态/原因码
          封闭词表；无行则缺席）。

        块内**没有自由文本通道**：category 是封闭词表（上游字面锚点）；detail
        只含 ①锚点行里正则提取的 token（解析位置 / errno / provider id），
        ②schema_invalid 块里按 ``- <path>: <msg>`` 形态校验的 typebox 条目，
        ③常量 ``File: <path>``。其余任何行（下一条诊断、扩展 stderr、多源错误
        的自由文本）都终止块，不进投影。锚点行自由文本与原始环只留在进程内
        （停机日志 / ``[PiStderrDiagnostic]`` WARNING 日志）。
        """
        plain_lines = [
            plain
            for plain in (
                _ANSI_ESCAPE_RE.sub("", stored).strip() for stored in self._lines
            )
            if plain
        ]
        vendor_diagnostic_lines = 0
        last_anchor: int | None = None
        for idx, plain in enumerate(plain_lines):
            if not is_stderr_diagnostic_line(plain):
                continue
            vendor_diagnostic_lines += 1
            if classify_stderr_diagnostic(plain) is not None:
                last_anchor = idx
        projection: dict = {
            "window_lines": len(plain_lines),
            "vendor_diagnostic_lines": vendor_diagnostic_lines,
        }
        if last_anchor is not None:
            projection["models_config"] = self._models_config_block(plain_lines, last_anchor)
        # ADR-0329（goal P5 WP3）：usage-recorder 诊断行的 typed 投影（状态 +
        # 原因码封闭词表 + 计数 + 宿主接收时刻）。原始行自由文本照旧不出进程。
        usage_recorder = self._usage_recorder_block()
        if usage_recorder is not None:
            projection["usage_recorder"] = usage_recorder
        return projection

    def _usage_recorder_block(self) -> "dict | None":
        """环内 usage-recorder 行的 typed 块；无则 None（不伪造空块）。

        ``last_observed_at`` 是宿主接收时刻（ISO 8601 UTC）—— stderr 行不
        携带 vendor 事件时间，不编造，只记观察时间（诚实边界，ADR-0329）。
        """
        last: Optional[dict] = None
        count = 0
        last_idx: int | None = None
        for idx, stored in enumerate(self._lines):
            classified = classify_usage_recorder_diagnostic(stored)
            if classified is None:
                continue
            count += 1
            last = classified
            last_idx = idx
        if last is None:
            return None
        stamp = (
            self._stamps[last_idx]
            if last_idx is not None and last_idx < len(self._stamps)
            else None
        )
        observed_at = (
            datetime.fromtimestamp(stamp, tz=timezone.utc).isoformat()
            if isinstance(stamp, float) and stamp > 0
            else "unknown"
        )
        return {
            # count 是**环窗口计数**（≤ MAX_LINES=64，随行老化递减），不是
            # 进程生命周期累计值 —— 消费方不得按累计语义解读（review P3-5）。
            "count": count,
            "status": last["status"],
            "reason_code": last["reason_code"],
            "last_observed_at": observed_at,
        }

    def _models_config_block(self, plain_lines: list[str], start: int) -> dict:
        anchor = classify_stderr_diagnostic(plain_lines[start])
        if anchor is None:  # defensive: caller passes a classified index
            return {}
        detail = _anchor_tokens(anchor["category"], anchor["text"])
        truncated = False
        for candidate in plain_lines[start + 1:]:
            item: Optional[str] = None
            if candidate.startswith("File: "):
                item = "File: <path>"  # 常量：路径文本不出面
            elif anchor["category"] == "schema_invalid":
                typebox = _TYPEBOX_ITEM_RE.match(candidate)
                if typebox:
                    item = _redact_for_api(
                        f"- {typebox.group('path')}: {typebox.group('message')}"
                    )
            if item is None:  # 下一条诊断 / 非续行形态 → 块结束
                break
            if len(detail) >= self.MODELS_CONFIG_MAX_DETAIL:
                truncated = True
                continue
            detail.append(item)
        block: dict = {
            "category": anchor["category"],
            "severity": anchor["severity"],
            "detail": detail,
        }
        if truncated:
            block["detail_truncated"] = True
        return block

    def __len__(self) -> int:
        return len(self._lines)


class PiRpcClient:
    """Owns the Pi subprocess and the async JSON-RPC multiplexing over pipes.

    One instance per Pi bridge. Not thread-safe (asyncio-bound); the caller
    serializes ``request`` calls via a lock if needed.
    """

    def __init__(
        self,
        pi_rpc_entry: Optional[Path] = None,
        session_dir: Optional[Path] = None,
        cwd: Optional[Path] = None,
        extension_paths: Optional[list[str]] = None,
    ):
        self._pi_rpc_entry = Path(pi_rpc_entry) if pi_rpc_entry else PI_RPC_ENTRY
        self._session_dir = session_dir or DEFAULT_SESSION_DIR
        self._cwd = cwd or REPO_ROOT
        self._extension_paths = extension_paths or []
        self._process: Optional[subprocess.Popen] = None
        self._pending_requests: dict[str, asyncio.Future] = {}
        self._event_queue: asyncio.Queue = asyncio.Queue(maxsize=MAX_EVENT_QUEUE_SIZE)
        self._request_counter = 0
        # G29（WP02）：extension_ui_request sink。stdout 读到原生 UI 请求时
        # 回调（sync，绝不能阻塞读循环）。None = 无人消费（丢弃并告警）。
        self._ui_request_sink = None
        # WP2（GOAL-20261127-01）：provider 失败观测 sink（stderr 结构化行 →
        # 桥 → 路由健康表）。None = 无人消费（诊断环照常记录，仅缺健康回写）。
        self._provider_observation_sink = None
        # G29（WP02）：stdin 单行写锁。issue()（RPC 命令）与 send_ui_response()
        # （原生 UI 单向回答）都经 executor 写 stdin；无锁时两段 write+flush
        # 可交错撕裂 JSON 行。answer 与 steer/abort 并发是 G29 的常态路径。
        self._stdin_write_lock = asyncio.Lock()
        # PI-03（ADR-0286 D4）：本次 spawn 的 dump registry_generation（空 =
        # v2 dump / 未锚定 —— bridge 的代漂移检测 fail-open 不回收）。
        self.spawn_surface_generation: str = ""
        # ADR-0288（W08，#2061）：本次 spawn 的 LLM 配置代际（空 = 解析失败 /
        # 未锚定 —— 配置换代回收 fail-open 不触发）。
        self.spawn_config_generation: str = ""
        # G36（ADR-0291）：本次 spawn 锚定的模型 id 与其目录是否声明 image
        # input（视觉能力投影锚点；描述符此后换代 → 送图前拒绝，V11）。
        self.spawn_model_id: str = ""
        self.spawn_declared_image_input: bool = False
        # G37：worker 运行代。每次 start()（含 respawn）递增并重铸
        # runtime_epoch —— receipt/账本按代归属；bridge 以 spawn_epoch 变化
        # 判定「已应用模型状态」必须重验证（new_session/respawn 后 vendor
        # 模型回到 settings 默认）。
        self.spawn_epoch: int = 0
        self.runtime_epoch: str = ""
        self._surface_dump_path: Optional[Path] = None
        self._reader_task: Optional[asyncio.Task] = None
        self._stderr_task: Optional[asyncio.Task] = None
        # ADR-0301 D5：stderr 有界诊断环（v1.6.x RPC 模式把启动/会话替换/
        # 扩展诊断写到 stderr——不再只进 debug 日志，stop 时对账）。
        self._stderr_diagnostics = PiStderrDiagnostics()
        # 审计 AGENT-05：Pi 进程死亡后标记为 True，让 _use_pi_bridge() 能回退
        self._process_died = False
        # 与 _process_died 同步翻转的 asyncio.Event：stream_prompt 把它和事件
        # 队列一起 wait，进程中途死亡时能立刻结束 turn，而不是靠心跳静默等满
        # PI_EVENT_STREAM_TIMEOUT。start() 里与 flag 一起 clear，防止上一次
        # 死亡的残留信号误杀重连后的新 turn。
        self._process_died_event = asyncio.Event()
        # Register an atexit hook so that if the Python process exits for any
        # catchable reason (SIGTERM, unhandled exception, normal shutdown) the
        # Pi child is terminated rather than orphaned. The k8s entrypoint's
        # `trap 'kill 0' TERM INT` covers graceful pod termination at the
        # container level; this hook covers the application level. SIGKILL/OOM
        # is uncatchable and remains a deployment-level concern (tini/init).
        # 弱引用注册：atexit 不得强引用实例（否则每个构造过的 client 永不 GC）。
        _self_ref = weakref.ref(self)

        def _atexit_cleanup() -> None:
            obj = _self_ref()
            if obj is not None:
                obj._cleanup_on_exit()

        atexit.register(_atexit_cleanup)

    @property
    def stderr_diagnostics(self) -> "PiStderrDiagnostics":
        """Bounded stderr diagnostic ring (ADR-0301 D5) — read-only surface
        for bridge/doctor consumption."""
        return self._stderr_diagnostics

    def _cleanup_on_exit(self) -> None:
        """Terminate the Pi subprocess if still alive (atexit safety net).

        Runs on Python-level exit. Cannot await stop() (no running loop at
        exit time), so does a best-effort synchronous terminate/kill. This is
        not a substitute for stop() during graceful ASGI shutdown - it's the
        safety net for paths that bypass lifespan teardown.
        """
        proc = self._process
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            # Process already gone or slow to exit; fall through to kill.
            try:
                proc.kill()
                # #810: kill 后同步收尸（atexit 安全网同样不留僵尸）
                try:
                    proc.wait(timeout=2)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    pass
            except ProcessLookupError:
                # Best-effort only: at exit the process may already be gone or
                # the OS is tearing down; nothing to do, nothing to log.
                pass

    @property
    def events(self) -> asyncio.Queue:
        """The raw AgentSessionEvent queue (consumed by the SSE mapper)."""
        return self._event_queue

    def set_ui_request_sink(self, sink) -> None:
        """G29（WP02）：注册 extension_ui_request 消费者（交互服务）。

        sink(obj: dict) -> None —— 同步回调，在读循环内执行：只允许字典登记
        与队列投递，任何 I/O/await 由消费方自己的任务承担。坏行/未知方法由
        协议层（pi_ui_protocol）抛 UiProtocolError，读循环捕获记日志继续。
        """
        self._ui_request_sink = sink

    def set_provider_observation_sink(self, sink) -> None:
        """WP2（GOAL-20261127-01）：注册 provider 失败观测消费者（桥 → 路由健康表）。

        sink(obs: dict) -> None —— 同步回调，在 stderr 读循环内执行：obs 为
        :func:`parse_provider_observation` 的有界产物（{status, retry_after}）。
        消费方不得抛出（读循环吞异常记 debug）；本类不感知路由/健康语义。
        """
        self._provider_observation_sink = sink

    def is_alive(self) -> bool:
        """Check if the Pi child process is running and healthy.

        Proactively polls the OS subprocess: if the process exited before
        the stdout reader reached EOF, sets process_died, clears _process,
        and triggers death events immediately.
        """
        if self._process_died:
            return False
        if self._process is None:
            return False
        if self._process.poll() is not None:
            self._process_died = True
            self._process_died_event.set()
            self._process = None
            self._fail_all_pending("Pi process exited (detected via poll)")
            return False
        return True

    @property
    def process_died(self) -> bool:
        """True after the Pi process exits or the reader task crashes."""
        if not self._process_died and self._process is not None and self._process.poll() is not None:
            self.is_alive()
        return self._process_died

    @property
    def process_died_event(self) -> asyncio.Event:
        """Public death signal: set the moment ``process_died`` flips True.

        Awaitable alongside :attr:`events` so a streaming consumer can fast-fail
        on a mid-stream subprocess death instead of waiting out the stall
        budget. Cleared by :meth:`start` so a stale death from a previous
        process can't fast-fail a healthy respawned turn.
        """
        return self._process_died_event

    async def start(self) -> None:
        """Start the Pi subprocess."""
        if self._process is not None and self._process.poll() is None:
            return

        # PI-08（ADR-0286 D4）：spawn→ready 墙钟计时（冷启动观测）。
        _spawn_t0 = time.monotonic()

        # 重连/respawn：清掉上一次死亡的残留信号，防止陈旧死亡误杀新 turn
        # （reader finally 里与 flag 一起 set 的 event，这里与 flag 一起 clear）。
        self._process_died = False
        self._process_died_event.clear()
        # ADR-0301 D5 / GOAL-20261128-01：stderr 诊断环按**代**归属 —— respawn
        # 即新环：stop() 的 "this generation" 对账名副其实；typed 投影里的
        # models.json 配置诊断也不会跨代残留，把新一代的传输失败误判成上一代
        # 的配置错误（_prompt_send_failure 以环内有无配置块为证据）。
        self._stderr_diagnostics = PiStderrDiagnostics()
        # G36（ADR-0291）：spawn 代计数（vision gate 的 get_state 缓存锚点；
        # 每次 respawn 自增，目录核对按新代重做）。
        # G37：新 spawn = 新运行代（respawn 后 vendor 会话/模型全部回到
        # spawn 快照，账本按新代归属）。
        import uuid as _uuid

        self.spawn_epoch += 1
        self.runtime_epoch = f"{os.getpid()}-{_uuid.uuid4().hex[:8]}-e{self.spawn_epoch}"

        # #1438：spawn 的全部阻塞步骤（目录/配置文件写盘、native surface
        # dump、subprocess.Popen 的 fork）整体 offload 到 worker 线程 ——
        # respawn 发生在流量中（Pi 死亡后的下一 turn），在协程体内直接执行
        # 会停摆事件循环上所有并发会话的流。
        await asyncio.to_thread(self._spawn_process)

        # Start reader tasks for stdout and stderr to avoid OS pipe deadlock.
        # G37（世代钉扎）：reader 绑定**本次 spawn 的进程对象**。外部 kill 后
        # respawn 换代时，旧 reader 的 finally 若无守卫会把全局 ``_process_died``
        # 翻真、fail 掉新代的 pending —— 新进程被旧尸体毒死（本任务 M06 旅程
        # 实测暴露的既有竞态）。
        _proc = self._process
        self._reader_task = asyncio.create_task(self._read_responses(_proc))
        # stderr 读循环绑定本代环对象（环在本次 start() 开头换新）。
        self._stderr_task = asyncio.create_task(
            self._read_stderr(_proc, ring=self._stderr_diagnostics)
        )

        # Yield to let the reader task start (avoid race where _send_request writes
        # to stdin before the reader is ready to consume the response).
        await asyncio.sleep(0)

        # Wait for Pi to initialize by polling get_state until it responds
        try:
            await asyncio.wait_for(self._wait_for_ready(), timeout=PI_STARTUP_READY_TIMEOUT)
        except (asyncio.TimeoutError, PiRpcError) as exc:
            await self.stop()
            raise PiRpcError("Pi did not become ready within its startup deadline") from exc

        # PI-03/PI-08（ADR-0286 D4）：锚定本次 spawn 的 dump 世代（代漂移
        # 检测锚点）+ spawn→ready 计时入聚合。观测面失败绝不影响启动。
        try:
            self.spawn_surface_generation = self._read_spawn_surface_generation()
        except Exception:  # noqa: BLE001 — 世代缺席则 bridge 不做代回收
            self.spawn_surface_generation = ""
        try:
            from app.services.chat.pi_surface_metrics import record_timing

            record_timing("spawn_ready_ms", (time.monotonic() - _spawn_t0) * 1000.0)
        except Exception:  # noqa: BLE001
            pass

        # audit4 #987: 可选的显式模型选择 —— PI_PROVIDER + PI_MODEL 同时设置
        # 时通过 set_model RPC 把 Pi 切到目录内指定模型（provider/modelId 必须
        # 是 Pi 已注册的；后端 chat-completions 端点不是 Pi provider，不能盲映射）。
        # 失败只记日志：模型保持 Pi 自身配置，绝不阻断桥启动。
        pi_provider = os.environ.get("PI_PROVIDER", "").strip()
        pi_model = os.environ.get("PI_MODEL", "").strip()
        if pi_provider and pi_model:
            try:
                await self.request("set_model", {"provider": pi_provider, "modelId": pi_model})
                logger.info(f"[PiRpcClient] Pi model set to {pi_provider}/{pi_model}")
            except Exception as e:  # noqa: BLE001 — 尽力而为
                logger.warning(f"[PiRpcClient] set_model {pi_provider}/{pi_model} failed: {e}")

    def _read_spawn_surface_generation(self) -> str:
        """PI-03（ADR-0286 D4）：读回本次 spawn dump 的 ``registry_generation``。

        v2 dump（无该键）→ 空串（bridge 的代漂移检测 fail-open 不回收）。
        """
        path = self._surface_dump_path
        if not path or not path.is_file():
            return ""
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return str(payload.get("registry_generation") or "")
        except Exception:  # noqa: BLE001 — 观测锚缺席不阻断启动
            return ""

    def _spawn_process(self) -> None:
        """Pi 子进程 spawn 的全部阻塞步骤（worker 线程内执行，#1438）。

        目录/配置文件写盘、native surface dump、subprocess.Popen 的 fork
        都是同步阻塞操作 —— respawn 发生在流量中（Pi 死亡后的下一 turn），
        在协程体内直接执行会停摆事件循环上所有并发会话的流。
        """
        self._session_dir.mkdir(parents=True, exist_ok=True)
        PI_AGENT_DIR.mkdir(parents=True, exist_ok=True)

        # Review F16: least privilege — the LLM-driven Pi host must not inherit
        # DATABASE_URL / JWT_SECRET_KEY / cloud & Redis credentials. Only an
        # allowlisted env is passed; the bridge secret and LLM key are added
        # explicitly below.
        env = _pi_subprocess_env(os.environ)
        env["PI_CODING_AGENT_DIR"] = str(PI_AGENT_DIR)
        env["PI_SESSION_DIR"] = str(self._session_dir)
        env["PI_OFFLINE"] = "1"
        env["PI_SKIP_VERSION_CHECK"] = "1"
        # 审计 SEC-01：注入共享密钥，Pi 扩展的 HTTP 回调用它调 /pi-tools/execute
        from app.core.bridge_secret import get_bridge_secret
        env["WEBGIS_BRIDGE_SECRET"] = get_bridge_secret()
        if not (env.get("WEBGIS_API_BASE") or "").strip():
            port = (env.get("API_PORT") or env.get("PORT") or "").strip()
            env["WEBGIS_API_BASE"] = (
                f"http://127.0.0.1:{port}" if port else "http://127.0.0.1:18000"
            )
        # audit4 #987 → ADR-0288（W08，#2061）：后端 LLM 凭证映射进 Pi 子进程。
        # 解析只走 ``model_config.resolve_llm_config``（Settings ⊕ 运行时覆盖
        # 的**单一解析点**）—— 此前直读 Settings 导致 /config/llm 更新后
        # 新 spawn 的 Pi 仍用旧配置（issue #2061：返回成功而对话用旧模型）。
        # 本次 spawn 的配置代际一并锚定（bridge 的代漂移回收检测消费）。
        llm_base = ""
        llm_model = ""
        try:
            from app.services.chat.model_config import (
                config_generation,
                resolve_llm_config,
            )

            _cfg = resolve_llm_config()
            llm_base = str(_cfg.base_url or "")
            llm_model = str(_cfg.model or "")
            # review-P1（W08）：解析结果（runtime override > Settings，且
            # Settings.LLM_API_KEY 本身可源自 env）是**唯一权威** —— 必须覆盖
            # 继承的 OPENAI_API_KEY。旧逻辑「env 已有则保留」会让 /config/llm
            # 更新后的新 key 被继承的旧 key 压过，而 generation 却哈希新 key
            # → 期望/生效对账失真。解析为空则保留 env 现状（诚实未配置）。
            _key = str(_cfg.api_key or "")
            if _key and "your-api-key" not in _key:
                env["OPENAI_API_KEY"] = _key
            self.spawn_config_generation = config_generation()
        except Exception:  # noqa: BLE001 — env 映射是尽力而为，绝不阻断 spawn
            self.spawn_config_generation = ""

        if llm_base and llm_model:
            # G36（ADR-0291）：视觉能力投影 —— 管理员描述符确证 vision=True
            # 时给模型条目加性补 input/inputLimits（Pi 目录省略 input 默认
            # text-only）。spawn 锚点记录声明结果：此后描述符换代 → 与锚点
            # 不一致 → 送图前拒绝（V11），文本不受影响。
            # model_catalog_entry 经模块级 models_json_entry_with_window 消费。
            from app.services.visual_context.profile import (
                model_entry_declares_image,
            )

            # G37（WP04）：原生目录投影 —— models.json 写**管理员允许目录**
            # 全部模型（基础模型在前，settings.json default 仍指基础模型）。
            # 共享文件只含管理员共同允许项 + $OPENAI_API_KEY 引用（无租户
            # 数据）；内容由部署配置/单一解析点决定，worker 并发 spawn 写
            # 同内容（原子替换）天然收敛。会话级选择经 turn 期 set_model，
            # 绝不重写公共 defaults 实现个性化。
            catalog_model_ids = [llm_model]
            try:
                from app.services.chat.model_runtime import session_catalog

                catalog_model_ids = [
                    item.item_id for item in session_catalog.build_catalog()
                ] or [llm_model]
            except Exception:  # noqa: BLE001 — 目录投影失败退回单模型（既有行为）
                logger.debug("[PiRpcClient] session catalog projection fell back to base model", exc_info=True)
            # G36 × G37：视觉投影必须覆盖目录中的每一项 —— 会话选择任一
            # vision 模型时，Pi 侧目录也必须声明 image input；非 vision 项
            # 保持 Pi 默认 text-only。
            _model_entries = [
                models_json_entry_with_window(mid) for mid in catalog_model_ids
            ]
            _model_entry = _model_entries[0]
            self.spawn_model_id = llm_model
            self.spawn_declared_image_input = model_entry_declares_image(_model_entry)
            _write_agent_text(PI_AGENT_DIR / "models.json",
                json.dumps(
                    {
                        "providers": {
                            BUNDLED_PI_PROVIDER: {
                                "baseUrl": llm_base.rstrip("/"),
                                "api": "openai-completions",
                                "apiKey": "$OPENAI_API_KEY",
                                # strict 上送（GOAL-20261205-P4 WP1，ADR-0328）：
                                # 能力表 + PI_PROVIDER_STRICT_TOOLS 开关的唯一
                                # vendor 通道挂点 —— 启用时合并
                                # {"supportsStrictMode": True}（vendor
                                # openai-completions 请求构建期随之为每个工具
                                # 解析 strict；prefer 模式下谓词不过静默回
                                # false）；关闭时合并空 dict（字节面同今日）。
                                "compat": {
                                    "supportsDeveloperRole": False,
                                    "supportsReasoningEffort": False,
                                    **_strict_compat_overrides(),
                                },
                                "models": _model_entries,
                            }
                        }
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            _write_agent_text(PI_AGENT_DIR / "settings.json",
                json.dumps(
                    {"defaultProvider": BUNDLED_PI_PROVIDER, "defaultModel": llm_model},
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            # 12-29 基建事故教训：spawn 写盘内容此前零可观测性——worker 目录
            # 缺失默认模型时无任何日志可定罪，只能靠事后考古。锚定 catalog
            # ids + 配置代际指纹（无凭证），供 set_model 失败时对账。
            logger.info(
                "[PiRpcClient] spawn catalog written: default=%s ids=%s generation=%s",
                llm_model,
                ",".join(catalog_model_ids),
                self.spawn_config_generation or "-",
            )
        else:
            # 解析失败/缺三元组 → 写盘整体跳过 → pi 将读到上一世代遗留文件
            # （内容可能不含当前默认模型——12-29 事故的候选形态之一）。此前
            # 该路径完全静默。
            logger.warning(
                "[PiRpcClient] spawn catalog write skipped (base=%r model=%r) — pi will read whatever stale models.json remains on disk",
                llm_base,
                llm_model,
            )

        # Build CLI args with --extension flags for each extension path
        rpc_entry = self._pi_rpc_entry.expanduser().resolve()
        if not rpc_entry.is_file():
            raise FileNotFoundError(
                f"Bundled Pi RPC entry missing: {rpc_entry}. "
                "Build vendor/pi (packages/coding-agent dist/rpc-entry.js)."
            )
        # Fail-fast: without this dump Pi would start with webgis_execute only
        # and the whole native surface (incl. webgis_map_intent) is unreachable
        # for the process lifetime. A raise here aborts the spawn; the API
        # lifespan catches it and falls back to ChatEngine.
        # ADR-0103: dump is now the v2 dynamic surface (registered superset +
        # default-active); extension registers all and activates the default.
        from app.services.chat.pi_native_surface import dump_surface_file
        _dump_path = dump_surface_file(PI_AGENT_DIR / "native-tools.json")
        env["WEBGIS_NATIVE_TOOLS_PATH"] = str(_dump_path)
        # PI-03（ADR-0286 D4）：记路径供 start() 读回世代锚点。
        self._surface_dump_path = _dump_path

        # GIS product: Pi is the host, not a coding agent. Built-in bash/read/
        # write/edit would otherwise swallow GIS failures (live: cartography
        # status validation error → bash). Extension tools stay enabled.
        args = ["node", str(rpc_entry), *VENDOR_RPC_BASE_FLAGS]
        for ext_path in self._extension_paths:
            args.extend(["--extension", str(ext_path)])

        # Binary pipes: _readline_bounded concatenates into a bytearray and
        # compares against b"\\n". Text mode made stdout.read(1) return str
        # and crashed the reader on the first character (TypeError).
        self._process = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=str(self._cwd),
            text=False,
        )

    async def _wait_for_ready(self) -> None:
        """Poll get_state until Pi responds or the reader task ends."""
        while True:
            if self.process_died:
                raise PiRpcError("Pi exited before becoming ready")
            try:
                await self.request("get_state", {})
                return  # Pi is ready
            except PiRpcError:
                if self.process_died:
                    raise
                await asyncio.sleep(0.2)

    async def stop(self) -> None:
        """Stop the Pi subprocess (ADR-0288 / W07, vendor C14).

        升序收敛，窗口分开记录：stdin EOF（vendor 有序 shutdown：dispose 等
        tool settlement + credential writes）→ ``PI_GRACEFUL_STOP_TIMEOUT``（默
        认 8s）内等自然退出 → 单次 SIGTERM → ``PI_TERM_STOP_TIMEOUT``（2s）→
        SIGKILL → 收尸。绝不双发信号（vendor 语义：第二信号立即强退、截断
        清理）；SIGTERM 只在 EOF 窗超时后才发（此刻清理要么完成要么卡死）。
        """
        proc = self._process
        if proc is None:
            return

        # ADR-0301 D5：stop 对账 —— 本代 stderr 诊断摘要有界落日志
        #（redact 已在 record 时做；recent 只取最后 5 条，防日志膨胀）。
        # 测试桩可经 __new__ 绕过 __init__（无该字段）——缺席即跳过。
        _diag = getattr(self, "_stderr_diagnostics", None)
        if _diag is not None:
            _snap = _diag.snapshot()
            if _snap["total_lines"]:
                logger.info(
                    "[PiRpcClient] stderr diagnostics: %d lines this generation; "
                    "recent=%r",
                    _snap["total_lines"], _snap["recent"][-5:],
                )

        # CONC-F5: the reader task's finally can clear self._process the
        # moment the terminated process exits (EOF → poll() is not None) —
        # dereferencing the field again below raised AttributeError and
        # skipped reader/stderr task reclamation. Work on a local handle.
        try:
            proc = self._process
            _t0 = time.monotonic()
            # 1) 有序：stdin EOF → vendor shutdown()（dispose 可合法耗时数秒）
            _drain_and_close_stdin(proc)
            try:
                # proc.wait 是阻塞调用 —— offload 到 worker 线程，绝不冻结
                # 事件循环上其他并发会话（#1438 同款纪律）。
                await asyncio.to_thread(proc.wait, timeout=PI_GRACEFUL_STOP_TIMEOUT)
                logger.info(
                    "[PiRpcClient] orderly stop via stdin EOF after %.2fs",
                    time.monotonic() - _t0,
                )
            except subprocess.TimeoutExpired:
                # 2) EOF 窗超时：单次 SIGTERM（vendor 首信号=有序、第二=强退；
                #    我们只发一次，绝不截断清理）。
                proc.terminate()
                try:
                    await asyncio.to_thread(proc.wait, timeout=PI_TERM_STOP_TIMEOUT)
                    logger.warning(
                        "[PiRpcClient] SIGTERM stop after EOF window (%.2fs); "
                        "orderly cleanup did not finish in %ss",
                        time.monotonic() - _t0, PI_GRACEFUL_STOP_TIMEOUT,
                    )
                except subprocess.TimeoutExpired:
                    # 3) 强制：SIGKILL + 收尸（#810：不留 defunct 僵尸）。
                    proc.kill()
                    try:
                        await asyncio.to_thread(proc.wait, timeout=2)
                    except (ProcessLookupError, subprocess.TimeoutExpired):
                        pass
                    logger.error(
                        "[PiRpcClient] SIGKILL stop after %.2fs (EOF+SIGTERM "
                        "windows both expired)",
                        time.monotonic() - _t0,
                    )
        finally:
            if self._process is proc:
                self._process = None
            # P2：reader 的 finally 代际守卫在 _process 清空后必然 return，跳过
            # _fail_all_pending —— stop() 自身必须无条件收口在飞 RPC，否则调用方
            # 只能等满 PI_RPC_TIMEOUT（默认 300s）。
            if getattr(self, "_pending_requests", None) is not None:
                self._fail_all_pending("Pi process stopped")

        if self._reader_task:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
            self._reader_task = None

        if self._stderr_task:
            self._stderr_task.cancel()
            try:
                await self._stderr_task
            except asyncio.CancelledError:
                pass
            self._stderr_task = None

    async def _read_stderr(
        self,
        proc: Optional[subprocess.Popen] = None,
        *,
        ring: Optional[PiStderrDiagnostics] = None,
    ) -> None:
        """Read and log stderr lines from Pi subprocess to prevent OS pipe deadlock.

        G37（世代钉扎）：与 _read_responses 同款 —— 只读自己代际的 stderr，
        并把行记进**本代的环对象**（``ring``）：环按 spawn 代重置，lazy
        respawn 不先 stop() 旧读循环，旧进程 EOF 前的迟到行若在记录时才取
        ``self._stderr_diagnostics``，会落进新环、成为配置诊断的伪证据
        （review R3-P3-2）。未显式传入时取当前环（单测与旧调用形态）。

        v1.6.0 起 RPC 模式 rebind 后运行时诊断经 ``writeDiagnosticsToStderr``
        写 stderr（vendor/packages/coding-agent/src/modes/diagnostics-stderr.ts：
        ``Error: {message}`` / ``Warning: {message}`` / 无前缀 info 行，chalk
        上色在管道下退化为纯文本、FORCE_COLOR 时带 ANSI 码）——诊断行升级为
        WARNING（模型回退/设置告警观测面），其余保持 DEBUG。
        ADR-0301 D5：v1.6.x RPC 模式把启动/会话替换/扩展诊断写到 stderr
        （print/JSON/RPC 模式同语义）——除 debug 日志外进入有界诊断环，
        供 stop 对账与运维快照（不进协议流、不假设语义）。
        """
        if proc is None:
            proc = self._process
        ring = ring if ring is not None else self._stderr_diagnostics
        try:
            while proc and proc.stderr:
                line = await asyncio.get_running_loop().run_in_executor(None, proc.stderr.readline)
                if not line:
                    break
                line = line.strip()
                if line:
                    # 二进制管道 → bytes；诊断匹配/日志前先解码（errors=replace
                    # 保证坏字节不炸读循环）。
                    text = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else line
                    ring.record(text)
                    # WP2：结构化 provider 观测行 → 注入 sink（消费方为桥，
                    # 回写路由健康表）。解析失败/非观测行零开销直通。
                    _obs = parse_provider_observation(text)
                    if _obs is not None:
                        _sink = self._provider_observation_sink
                        if _sink is not None:
                            try:
                                _sink(_obs)
                            except Exception:  # noqa: BLE001 — 观测绝不打断读循环
                                logger.debug(
                                    "[PiRpcClient] provider observation sink failed",
                                    exc_info=True,
                                )
                    # ADR-0332 WP1：vendor 通道 strict 回落行 → 进程台账 +
                    # decision_log 结构化事件（channel=vendor）。延迟 import，
                    # 落账失败只 debug（与 provider 观测同「绝不打断读循环」
                    # 纪律；health/降级路径不经此处）。ADR-0335 WP1：reason
                    # code 随行透传（分类命中才回落）；[strict-observed] 行
                    # 只观测计数（non-fallback 400），不落 fallback 台账。
                    _fb = parse_strict_fallback_line(text)
                    if _fb is not None:
                        try:
                            from app.services.chat.model_runtime.strict_compat import (
                                record_vendor_strict_fallback,
                            )

                            record_vendor_strict_fallback(
                                ",".join(_fb["tools"]), reason=_fb["reason"],
                            )
                        except Exception:  # noqa: BLE001 — 可观测不反压主流程
                            logger.debug(
                                "[PiRpcClient] strict fallback record failed",
                                exc_info=True,
                            )
                    _so = parse_strict_observation(text)
                    if _so is not None:
                        try:
                            from app.services.chat.model_runtime.strict_compat import (
                                record_vendor_strict_observation,
                            )

                            record_vendor_strict_observation(_so["reason_code"])
                        except Exception:  # noqa: BLE001 — 可观测不反压主流程
                            logger.debug(
                                "[PiRpcClient] strict observation record failed",
                                exc_info=True,
                            )
                    if is_stderr_diagnostic_line(text):
                        logger.warning("[PiStderrDiagnostic] %s", text[:_STDERR_DIAG_LOG_CAP])
                    else:
                        logger.debug("[PiStderr] %s", text[:200])
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug(f"[PiStderr] Reader exited: {e}")

    def _enqueue_event(self, event: dict) -> None:
        """Keep completion events when incremental messages exhaust the budget."""
        terminal = {"agent_settled", "agent_end", "tool_execution_end"}
        try:
            self._event_queue.put_nowait(event)
            return
        except asyncio.QueueFull:
            if event.get("type") not in terminal:
                logger.warning("Pi event queue full; dropping incremental event %s", event.get("type"))
                return
        buffered = []
        while not self._event_queue.empty():
            buffered.append(self._event_queue.get_nowait())
        victim = next((i for i, item in enumerate(buffered)
                       if item.get("type") in {"message_update", "message_delta"}), None)
        if victim is None:
            victim = next((i for i, item in enumerate(buffered)
                           if item.get("type") not in terminal), None)
        if victim is None:
            # No safe eviction remains: make the turn fail explicitly, never hang.
            for item in buffered:
                self._event_queue.put_nowait(item)
            self._process_died = True
            self._process_died_event.set()
            self._fail_all_pending("Pi terminal event queue overflow")
            logger.error("Pi terminal event queue overflow; turn must restart")
            return
        buffered.pop(victim)
        for item in buffered:
            self._event_queue.put_nowait(item)
        self._event_queue.put_nowait(event)

    async def _read_responses(self, proc: Optional[subprocess.Popen] = None) -> None:
        """Read responses and events from Pi stdout.

        审计 AGENT-05：之前 Pi 进程退出时 readline 返回 ""，循环 break 但
        所有 _pending_requests 的 future 永远不会被 resolve -> 调用方挂 300s。
        现在退出时主动 fail 所有 pending 请求。

        G37（世代钉扎）：``proc`` 是本 reader 所属的进程对象（start() 传入）。
        respawn 换代后旧 reader 只忠于自己的进程 —— 既不读新进程的 stdout
        （偷走新 reader 的事件），finally 也不把新代标记死亡/fail 新代的
        pending（守卫 ``self._process is proc``）。
        """
        if proc is None:  # 兼容旧调用形态：默认当前进程
            proc = self._process
        try:
            while proc and proc.stdout:
                # Bounded read: cap a single line at MAX_STDOUT_LINE_BYTES so
                # a runaway Pi payload can't OOM the reader thread. readline()
                # has no length limit; we approximate one by reading in chunks
                # and bailing if no newline appears within the budget.
                line = await asyncio.get_running_loop().run_in_executor(
                    None, self._readline_bounded, proc
                )
                if line is None:
                    # Line exceeded the budget without a newline. Drop it and
                    # continue — the next readline picks up after the next
                    # newline in the stream, which resyncs the reader.
                    logger.warning(
                        "[PiRpcClient] Dropped stdout line exceeding %d bytes "
                        "(no newline within budget); stream may be resyncing",
                        MAX_STDOUT_LINE_BYTES,
                    )
                    self._fail_all_pending("Pi response exceeded stdout byte budget")
                    if proc is not None:
                        proc.terminate()
                    break
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    # G29（WP02）：原生 extension_ui_request（有 type + id，落在
                    # 旧两分支之外被静默丢弃）→ 交给交互 sink；无人注册时告警
                    # 丢弃（dialog 请求由 vendor timeout/abort 兜底，不悬挂）。
                    if obj.get("type") == "extension_ui_request":
                        sink = self._ui_request_sink
                        if sink is None:
                            logger.warning(
                                "[PiRpcClient] extension_ui_request dropped (no sink; "
                                "method=%s id=%s)",
                                obj.get("method"), obj.get("id"),
                            )
                        else:
                            try:
                                sink(obj)
                            except Exception:  # noqa: BLE001 — sink 故障不毒化读循环
                                logger.exception(
                                    "[PiRpcClient] ui request sink failed (id=%s)",
                                    obj.get("id"),
                                )
                    # Request response: has "type": "response" and "id"
                    elif obj.get("type") == "response" and obj.get("id"):
                        await self._handle_response(obj)
                    # AgentSessionEvent: has "type" but no "id"
                    elif "type" in obj and "id" not in obj:
                        self._enqueue_event(obj)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    logger.warning(f"[PiRpcClient] Invalid JSON: {line[:200]}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"[PiRpcClient] Reader task crashed: {e}", exc_info=True)
        finally:
            # G37（世代守卫）：本 reader 只在「它读的进程仍是当前进程」时才
            # 应用死亡语义。旧代 reader（respawn 已换代 / stop() / is_alive()
            # 已先行清场）不翻全局死亡旗、不清引用、不动新代的 pending ——
            # 各先行路径自身已对旧代完成清算。
            if self._process is not proc:
                logger.info(
                    "[PiRpcClient] stale reader of a replaced Pi generation "
                    "exited (no cross-generation effects)"
                )
                return
            # Pi 进程退出 / reader 异常 -> fail 所有 pending 请求，避免 300s 挂起
            self._fail_all_pending("Pi process exited or reader stopped")
            # 标记为不可用（flag + 可等待的 asyncio.Event 同步翻转，让正在
            # stream_prompt 里等待的 turn 立刻感知死亡并 fast-fail）
            self._process_died = True
            self._process_died_event.set()
            # Clear the dead process reference so start() can respawn (its guard
            # is `if self._process is not None: return`). Only clear when the
            # process has actually exited (poll() returns a non-None exit code) -
            # on the stop()-cancellation path the process may still be
            # mid-terminate and stop()'s own finally handles the final clearing.
            if self._process is not None and self._process.poll() is not None:
                self._process = None
                logger.error(
                    "[PiRpcClient] Pi subprocess exited (poll=dead); "
                    "_process cleared, bridge can respawn via start()"
                )
            else:
                logger.error(
                    "[PiRpcClient] Pi subprocess exited; bridge is now unavailable until restart"
                )

    async def _handle_response(self, response: dict) -> None:
        """Handle a request response from Pi."""
        request_id = response.get("id")
        if not request_id:
            return
        future = self._pending_requests.pop(request_id, None)
        if future and not future.done():
            if response.get("success"):
                future.set_result(response.get("data"))
            else:
                # vendor 进程存活并以 success:false 明确拒绝 —— 与宿主侧传输/
                # 进程失败（下方各处 raise PiRpcError）区分为子类；既有
                # `except PiRpcError` 处理全部照旧。
                future.set_exception(
                    PiVendorReportedError(response.get("error", "Unknown error"))
                )

    def _fail_all_pending(self, reason: str) -> None:
        """审计 AGENT-05：Pi 退出时主动 fail 所有 pending future。"""
        for rid, future in list(self._pending_requests.items()):
            if not future.done():
                future.set_exception(PiRpcError(reason))
        self._pending_requests.clear()

    def fail_all_pending(self, reason: str) -> None:
        """Public version of _fail_all_pending. Used by PiBridge.abort() so
        in-flight `prompt` futures resolve with PiRpcError instead of timing
        out 30s later. Same semantics as _fail_all_pending."""
        self._fail_all_pending(reason)

    def fail_pending_ids(self, request_ids, reason: str) -> int:
        """Fail ONLY the given pending request ids (see PiBridge.abort F1:
        a late abort must not fail a successor turn's freshly registered
        futures). Returns how many were failed."""
        failed = 0
        for rid in request_ids:
            future = self._pending_requests.pop(rid, None)
            if future is not None and not future.done():
                future.set_exception(PiRpcError(reason))
                failed += 1
        return failed

    def pending_request_ids(self) -> set:
        """Snapshot of currently pending request ids (abort-scoping)."""
        return set(self._pending_requests.keys())

    def _readline_bounded(self, proc: Optional[subprocess.Popen] = None) -> Optional[bytes]:
        """Read one line from Pi stdout, capped at MAX_STDOUT_LINE_BYTES.

        Returns the line (bytes, including newline) on success, b"" on EOF,
        or None if the line exceeded the budget without a newline (the caller
        should resync by reading until the next newline and dropping the
        oversized payload).

        Synchronous — called via run_in_executor so it doesn't block the
        event loop. Production buffered pipes use one size-bounded readline;
        minimal legacy pipe adapters retain the bounded read(1) compatibility
        path. Neither buffers an entire unbounded malformed line.

        G37（世代钉扎）：reader 显式传入**自己代际的进程对象**；缺省（旧
        测试/兼容调用形态）回落 self._process —— respawn 换代后旧 reader
        不得偷读新进程的 stdout（会抢走新 reader 的事件流）。
        """
        if proc is None:
            proc = self._process
        stdout = proc.stdout if proc is not None else None
        if stdout is None:
            return b""
        import io

        if isinstance(stdout, (io.BufferedIOBase, io.RawIOBase, io.TextIOBase)):
            line = stdout.readline(MAX_STDOUT_LINE_BYTES)
            data = line.encode("utf-8") if isinstance(line, str) else line
            if len(data) > MAX_STDOUT_LINE_BYTES:
                return None
            if data.endswith(b"\n") or len(data) < MAX_STDOUT_LINE_BYTES:
                return data
            return None
        buf = bytearray()
        budget = MAX_STDOUT_LINE_BYTES
        while budget > 0:
            ch = stdout.read(1)
            if not ch:
                # EOF
                return bytes(buf) if buf else b""
            # text=True pipes yield str; production is binary. Accept both.
            chunk = ch.encode("utf-8") if isinstance(ch, str) else ch
            buf += chunk
            if chunk.endswith(b"\n") or ch == "\n":
                return bytes(buf)
            budget -= len(chunk)
        # Budget exhausted without a newline — signal overflow.
        return None

    async def request(self, command: str, data: Optional[dict] = None) -> Any:
        """Send a JSON-RPC request to Pi and wait for the multiplexed response.

        审计 BUG-02：之前 stdin.write + flush 是同步阻塞调用，在 async 路径里
        会卡住事件循环（所有并发协程被冻结）。现在用 run_in_executor 把
        write+flush 放到线程池，不阻塞事件循环。
        """
        issued = await self.issue(command, data)
        return await self.collect(issued, command)

    async def issue(self, command: str, data: Optional[dict] = None) -> "IssuedRequest":
        """G22-P1：request() 的**写相位** —— 只把命令字节写到 stdin 并登记
        pending future，不等待响应。

        供 turn 控制面（clear_queue/abort）在宿主 turn 交接门内完成「校验 +
        写出」原子段：写出完成后才释放门，使 turn N 的控制 RPC 字节严格
        先于 turn N+1 的 prompt 字节到达 vendor（单 stdin 流有序）。调用方
        **必须**最终 await ``collect``（或取消 future），否则泄漏 pending 表
        项（F19 语义由 collect 承担）。
        """
        if self._process is None or self._process.stdin is None:
            raise PiRpcError("Pi process not started")

        self._request_counter += 1
        request_id = str(self._request_counter)

        # 审计 AGENT-02：Pi 的 handleCommand 读扁平字段 (command.message,
        # command.provider, command.modelId 等)，不拆 command.data。
        # 之前嵌套在 data 里导致 Pi 收到 undefined 字段。
        request = {"id": request_id, "type": command}
        if data is not None:
            request.update(data)

        future = asyncio.get_running_loop().create_future()
        self._pending_requests[request_id] = future

        line = json.dumps(request) + "\n"
        # #810: 在 executor 跳转前捕获本地句柄 —— stop() 可能在循环侧
        # 校验之后、线程执行之前把 self._process 置 None，线程里再读
        # self._process.stdin 会抛裸 AttributeError 而非 PiRpcError。
        proc = self._process

        async def _write_line_locked() -> None:
            # G29（WP02）：与 send_ui_response 共用 _stdin_write_lock，保证
            # 单行 write+flush 原子（并发 steer/abort/回答不撕裂 JSON 行）。
            async with self._stdin_write_lock:
                await self._write_stdin_line(proc, line)

        try:
            await _write_line_locked()
        except (BrokenPipeError, OSError, ValueError) as e:
            # 写失败：立刻回收 pending 项（无响应会来解它）。ValueError 覆盖
            # stop() 已关 stdin 后并发写的 "I/O operation on closed file"。
            self._pending_requests.pop(request_id, None)
            future.cancel()
            raise PiRpcError(f"Pi pipe error: {e}")
        except BaseException:
            # F19 对齐（review 修复轮 P3）：写相位等待中被取消（executor
            # 跳转处 CancelledError）也要回收 pending 项——旧 request() 的
            # finally 无条件 pop；写已落地时响应方对 pop 后的 id 静默忽略，
            # pop 幂等无害。
            self._pending_requests.pop(request_id, None)
            raise
        return IssuedRequest(id=request_id, command=command, future=future)

    async def collect(self, issued: "IssuedRequest", command: Optional[str] = None) -> Any:
        """G22-P1：request() 的**响应相位** —— 等待 ``issue`` 的响应并保持
        ``request()`` 的异常/清理语义（超时→PiRpcError；F19 无条件弹表）。"""
        cmd = command or issued.command
        try:
            return await asyncio.wait_for(issued.future, timeout=PI_RPC_TIMEOUT)
        except asyncio.TimeoutError:
            raise PiRpcError(f"Pi request timeout: {cmd}")
        finally:
            # F19: pop unconditionally（幂等：_handle_response 成功路径已弹）。
            self._pending_requests.pop(issued.id, None)

    @staticmethod
    async def _write_stdin_line(proc: Optional[subprocess.Popen], line: str) -> None:
        """单行写出（executor 内执行 write+flush，#1438 纪律：不冻事件循环）。

        G29（WP02）：issue() 与 send_ui_response() 的共享写原语 —— 调用方必须
        持有 ``_stdin_write_lock`` 保证整行原子。本地 ``proc`` 句柄由调用方在
        锁外捕获（stop() 并发清场分类为 BrokenPipeError）。
        """

        def _write_and_flush():
            stdin = proc.stdin if proc is not None else None
            if stdin is None:
                # stop() 并发清场 —— 分类为 PiRpcError 而非 AttributeError
                raise BrokenPipeError("Pi process stopped concurrently")
            # Binary Popen (production) needs bytes; a text pipe keeps str.
            payload = line if getattr(stdin, "encoding", None) else line.encode("utf-8")
            stdin.write(payload)
            stdin.flush()

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, _write_and_flush)

    async def send_ui_response(self, response: dict) -> None:
        """G29（WP02）：单向写出 ``extension_ui_response``（原生 UI 子协议）。

        与 :meth:`issue` 的关键差异：**不登记 pending future、不等待回执** ——
        vendor 对 extension_ui_response 没有任何 RPC receipt（rpc-mode.ts
        ``handleInputLine`` 命中 pending 即 resolve 并 return）。调用方据此把
        状态记为「已写出」，续接观察来自扩展 resolve 回调或后续业务事件，
        绝不在这里伪造「上游已确认」。
        """
        if self._process is None or self._process.stdin is None:
            raise PiRpcError("Pi process not started")
        line = json.dumps(response) + "\n"
        proc = self._process
        async with self._stdin_write_lock:
            try:
                await self._write_stdin_line(proc, line)
            except (BrokenPipeError, OSError, ValueError) as e:
                raise PiRpcError(f"Pi pipe error (ui response): {e}")
