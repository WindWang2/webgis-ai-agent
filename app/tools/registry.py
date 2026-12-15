"""FC 工具注册中心"""
import asyncio
import contextvars
import inspect
import json
import logging
import os
import re
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Literal, Optional, Type, List, Tuple, Union, get_args, get_origin, get_type_hints, Annotated
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, create_model, ValidationError

from enum import Enum

from app.services.session_data import session_data_manager
from app.lib.geo_processor.core import GeoAnalysisResult
from app.lib.gis.scientific_errors import ScientificError

from app.services.jobs.cancellation import OperationCancelled
from app.services.llm_result_formatter import is_error_like_result
from app.tools import argument_normalization as _anorm
from app.tools.argument_normalization import (
    TOOL_NAME_ALIASES as _TOOL_NAME_ALIASES,
    coerce_json_string_lists as _coerce_json_string_lists_pairs,
    normalize_tool_arguments as _normalize_tool_arguments_pairs,
    resolve_tool_name as _resolve_tool_name,
    normalization_report_var,
)
from app.tools.descriptor import (
    SideEffectClass,
    ToolDescriptor,
    ToolStatus,
    descriptor_fingerprint as _descriptor_fingerprint,
    registry_fingerprint as _registry_fingerprint_fn,
    schema_fingerprint as _schema_fingerprint_fn,
    validate_descriptor_fields,
)
from app.utils.best_effort import best_effort

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# ADR-0103（V3）：能力派生回填。
#
# ToolDescriptor.capabilities 的第二真相来源是 AlgorithmRegistry 的
# tool_candidates 声明（app/lib/gis/algorithm_registry.py）—— 工具未显式
# 声明 capabilities/algorithms 时，从既有语义真相**反查派生**（引用，不是
# 新真相），并以 capability_source="derived:algorithm_registry" 溯源。
# 进程级缓存：algorithm registry 是不可变种子，派生结果稳定；
# 查询失败一律静默回空（派生是补强，绝不阻断描述符构造）。
# ---------------------------------------------------------------------------

_DERIVED_CAPABILITY_CACHE: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {}


def _derive_capability_backfill(tool_name: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(capabilities, algorithms) 的派生回填；无来源返回 ((), ())。"""
    if tool_name in _DERIVED_CAPABILITY_CACHE:
        return _DERIVED_CAPABILITY_CACHE[tool_name]
    caps: tuple[str, ...] = ()
    algos: tuple[str, ...] = ()
    try:
        from app.lib.gis.algorithm_registry import get_algorithm_registry

        ar = get_algorithm_registry()
        cap = ar.tool_to_capability().get(tool_name, "")
        caps = (cap,) if cap else ()
        algos = tuple(ar.tool_to_algorithms().get(tool_name, ()))
    except Exception:  # noqa: BLE001 — 派生失败不阻断（诚实回 none 溯源）
        logger.debug("[descriptor-v3] capability derivation failed for %s", tool_name,
                     exc_info=True)
    result = (caps, algos)
    if len(_DERIVED_CAPABILITY_CACHE) > 4096:
        _DERIVED_CAPABILITY_CACHE.clear()
    _DERIVED_CAPABILITY_CACHE[tool_name] = result
    return result


# SEC-F1: tier-3 (destructive / RCE-class) tools may only be dispatched through
# an execution context that explicitly confirmed them. Route-level checks
# (chat /tools/execute confirm_destructive, Pi-bridge rejection) are NOT a
# chokepoint: workflow execution, subagents and plan-mode steps all reach
# registry.dispatch directly. Default False → those paths are refused here.
_allow_tier3_var: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "allow_tier3_tools", default=False
)

# #1402: descriptor security fields enforced at the dispatch chokepoint.
# Default empty → tools declaring requires_credentials / required_permission
# are refused unless the calling context granted them (mirrors confirm_tier3).
_granted_permissions_var: contextvars.ContextVar[frozenset] = contextvars.ContextVar(
    "tool_granted_permissions", default=frozenset()
)
_present_credentials_var: contextvars.ContextVar[frozenset] = contextvars.ContextVar(
    "tool_present_credentials", default=frozenset()
)


# Review F6: one-shot tool-scoped tier-3 grant (see confirm_tier3_once).
_tier3_once_var: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar(
    "tier3_once_grant", default=None
)


def tier3_confirmed() -> bool:
    """Whether the current execution context carries an explicit tier-3 confirmation."""
    return _allow_tier3_var.get()


def granted_permissions() -> frozenset:
    return _granted_permissions_var.get()


def present_credentials() -> frozenset:
    return _present_credentials_var.get()


# V3 data foundation：参数级血缘捕获（ref_lifecycle 之外的只读证据通道）。
# dispatch 方在调用 registry.dispatch 前开启捕获，结束后读取本次调用
# 参数实际消费的规范 ref 集合，写入产物账本的 inputs —— 会话血缘图因此
# 覆盖最大的 dispatch 接缝（审计 Agent C 缺口 #1）。纯增值：不设置时
# 解引用路径零行为变化。
_arg_lineage_refs: contextvars.ContextVar[Optional[set]] = contextvars.ContextVar(
    "tool_arg_lineage_refs", default=None
)


@contextmanager
def capture_arg_lineage_refs():
    """Capture canonical input refs consumed by ref resolution in this scope.

    Must wrap the await of dispatch() in the same asyncio task — ContextVar
    tokens propagate into coroutines but not across create_task boundaries.
    """
    sink: set = set()
    token = _arg_lineage_refs.set(sink)
    try:
        yield sink
    finally:
        _arg_lineage_refs.reset(token)


@contextmanager
def confirm_tier3():
    """Grant tier-3 dispatch rights for the enclosed (synchronous) scope.

    WARNING (review F6): ``asyncio.create_task`` and ``asyncio.to_thread``
    COPY the current context, so every task/thread spawned inside this scope
    inherits the grant for its whole lifetime (including nested dispatches).
    Prefer :func:`confirm_tier3_once` when granting a specific tool.
    """
    token = _allow_tier3_var.set(True)
    try:
        yield
    finally:
        _allow_tier3_var.reset(token)


@contextmanager
def confirm_tier3_once(tool_name: str) -> Iterator[dict]:
    """Review F6: one-shot, tool-scoped tier-3 grant.

    Tasks created inside this scope may dispatch exactly ONE tier-3 call, and
    only for ``tool_name`` (alias-resolved). The grant object is shared by all
    context copies, so the first matching dispatch consumes it — nested
    dispatches, siblings and later calls get no tier-3 authority.
    """
    grant = {"tool": _TOOL_NAME_ALIASES.get(tool_name, tool_name), "used": False}
    token = _tier3_once_var.set(grant)
    try:
        yield grant
    finally:
        _tier3_once_var.reset(token)


def _consume_tier3_once(tool_name: str) -> bool:
    grant = _tier3_once_var.get()
    if not grant or grant.get("used") or grant.get("tool") != tool_name:
        return False
    grant["used"] = True
    return True


@contextmanager
def grant_tool_permissions(*permissions: str):
    """Grant descriptor ``required_permission`` rights for this scope (#1402)."""
    merged = frozenset(granted_permissions()) | frozenset(
        str(p) for p in permissions if p)
    token = _granted_permissions_var.set(merged)
    try:
        yield
    finally:
        _granted_permissions_var.reset(token)


@contextmanager
def present_tool_credentials(*credential_ids: str):
    """Mark credential ids as present for descriptor checks (#1402)."""
    merged = frozenset(present_credentials()) | frozenset(
        str(c) for c in credential_ids if c)
    token = _present_credentials_var.set(merged)
    try:
        yield
    finally:
        _present_credentials_var.reset(token)


class ToolExecutionPolicy(str, Enum):
    INLINE = "inline"    # <5ms, immediate execution in event loop task (state mutation/meta/UI JSON response)
    ASYNC = "async"      # Genuine non-blocking async I/O (httpx, session_data_manager, async DB)
    THREAD = "thread"    # Sync blocking file I/O or fast CPU/Shapely operations via asyncio.to_thread + semaphore
    CELERY = "celery"    # USE_REDIS 时投递 run_sync_tool_isolated；无 broker 仍 THREAD。GIS_CELERY_REQUIRED=1 禁止回落。


_CELERY_FALLBACK = object()

# #996: 工具成本先验 —— 注册契约的一部分。light = 常规元数据/廉价查询；
# medium = 常规空间计算/一次外部 API；heavy = 栅格级计算、内部投递 Celery 的
# 重工具（调用前 LLM/调度器可据此权衡，wave 并发可按档分桶）。默认 light，
# 存量 156 个未标注工具零改动兼容。
ToolCost = Literal["light", "medium", "heavy"]
_VALID_TOOL_COSTS = ("light", "medium", "heavy")

# 同步工具并发上限（见 _dispatch_impl 的 to_thread 路径）。GIL 下 CPU-bound
# 工具超过核数无收益；给足核数余量 + 小缓冲，避免并行工具波互相拖累。
_TOOL_THREAD_LIMIT = max(4, min(16, (os.cpu_count() or 4) + 4))
# Wave 6 竞态审计修复：信号量按运行中事件循环惰性创建（LLMHttpClientRegistry
# 同款 loop-aware 先例）。此前模块级 `asyncio.Semaphore(...)` 在首次 acquire 时
# 绑定到当时的循环 —— pytest 函数级循环/多循环嵌入场景下，后续循环的每次
# THREAD 工具执行都抛 "bound to a different event loop"（真实缺陷，竞态测试
# 捕获）。既有测试 monkeypatch `_tool_thread_semaphore` 注入自定义限额的 seam
# 保持兼容（见 _get_tool_thread_semaphore）。
_tool_thread_semaphore: Optional[asyncio.Semaphore] = None


def _get_tool_thread_semaphore() -> asyncio.Semaphore:
    """review R1 INFO：去掉写后不读的 _tool_thread_semaphore_loop 全局 ——
    绑定判定直接内省 asyncio.Semaphore 的私有 ``_loop``（无该属性的信号量
    —— 含测试 monkeypatch 注入的新建信号量 —— 视为未绑定，原样复用）。
    已知权衡：循环轮转后各自循环持独立信号量，全局上限短暂按循环计。"""
    global _tool_thread_semaphore
    loop = asyncio.get_running_loop()
    sem = _tool_thread_semaphore
    if sem is not None:
        bound = getattr(sem, "_loop", None)
        if bound is None or bound is loop:
            return sem
    _tool_thread_semaphore = asyncio.Semaphore(_TOOL_THREAD_LIMIT)
    return _tool_thread_semaphore

# 单次工具执行的墙钟预算（秒）。默认 300s，TOOL_TIMEOUT_S 环境变量可覆盖；
# 注册时工具声明了 timeout 元数据则优先于此处（见 _dispatch_impl）。注意
# INLINE 同步工具直接在事件循环上执行，真挂死时预算也无法抢占（循环被
# 阻塞）——该限制是既有约束，INLINE 只允许 <5ms 的超轻量工具。
_TOOL_TIMEOUT_S = float(os.environ.get("TOOL_TIMEOUT_S", "300"))

# to_thread 的 worker 线程无法被终止：调用方被取消/超时后线程仍会跑完。
# 这类「比调用方活得更久」的线程计数（诊断 + 测试断言用）。信号量槽位由
# done 回调在线程真实结束时归还（见 _execute_sync_in_thread），不在此计数。
_tool_thread_leaked_count = 0

VALID_GEOMETRY_TYPES = {
    "Point", "MultiPoint",
    "LineString", "MultiLineString",
    "Polygon", "MultiPolygon",
    "GeometryCollection",
}
VALID_GEOJSON_TYPES = VALID_GEOMETRY_TYPES | {"Feature", "FeatureCollection"}


# #677: node-budgeted estimator — width-unbounded payloads (100k features)
# would otherwise visit every leaf on the event loop (~1M nodes, ~0.7s).
# Budget caps total visited nodes; once exhausted the walker samples the
# average cost of visited items and extrapolates the remainder, so large
# payloads return an approximate byte estimate in O(budget) time. Exact
# for small/medium payloads, approximate (but traceable via budget) for
# huge ones — metrics use only, correctness never depends on it.
# E-3（#894）：估算器已下沉 app/lib/json_size.py（公有 API），此处保留
# 私有别名兼容本模块内部引用。
from app.lib.json_size import (  # noqa: F401
    ESTIMATE_MAX_NODES as _ESTIMATE_MAX_NODES,
    ESTIMATE_SIZE_LIMIT as _ESTIMATE_SIZE_LIMIT,
    arg_size_hint_var as _arg_size_hint_var,
    estimate_json_bytes as _estimate_json_bytes,
)


_ALIAS_LOOKUP_MAX_DISTINCT = 1024

# #2150：aiohttp ClientResponseError / requests HTTPError 的 str() 携带完整
# URL（含 amap key= / baidu ak= / tianditu tk= query），回执进 LLM 上下文
# = 把地图服务密钥回传给模型。错误文本进回执前剥离所有 http(s) URL 的
# query（保留 scheme://host/path 以便定位）。只作用于回执文本，不改日志。
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s\"'<>)]+")


def _redact_error_text_for_llm(text: str) -> str:
    """剥离错误文本中所有 URL 的 query 部分（含 fragment）。"""
    if not isinstance(text, str) or "http" not in text:
        return text
    def _strip(m: "re.Match[str]") -> str:
        url = m.group(0)
        for sep in ("?", "#"):
            idx = url.find(sep)
            if idx != -1:
                url = url[:idx]
        return url
    return _URL_IN_TEXT_RE.sub(_strip, text)



# ---------------------------------------------------------------------------
# ADR-0237 Wave 2：参数归一化已下沉 app/tools/argument_normalization.py
# （声明式规则表 + 修复证据）。此处保留私有兼容别名 —— 既有测试与内部
# 引用不经改写继续工作；行为契约由声明表逐字迁移并有测试钉住。
# ---------------------------------------------------------------------------

_is_list_annotation = _anorm._is_list_annotation


def _coerce_json_string_lists(arguments: dict, model):
    """兼容包装：返回归一化后的 dict（修复证据走 ContextVar/trace）。"""
    out, _repairs = _coerce_json_string_lists_pairs(arguments, model)
    return out


def _normalize_tool_arguments(
    name: str, arguments: dict, model=None
) -> dict:
    """兼容包装：返回归一化后的 dict（修复证据丢弃 —— dispatch 路径请用
    ``_normalize_with_report`` 以保留 trace 证据）。"""
    out, _repairs = _normalize_tool_arguments_pairs(name, arguments, model)
    return out


def _normalize_with_report(name: str, arguments: dict, model=None):
    """dispatch 内部入口：归一化并返回 (args, repairs)。"""
    return _normalize_tool_arguments_pairs(name, arguments, model)


_TYPEADAPTER_CACHE: dict[tuple[type, str], "TypeAdapter"] = {}


def field_type_adapter(model: type, fname: str, ann: Any, metadata: tuple) -> "TypeAdapter":
    key = (model, fname)
    adapter = _TYPEADAPTER_CACHE.get(key)
    if adapter is None:
        from typing import Annotated as _Annotated
        field_ann: Any = ann
        if metadata:
            field_ann = _Annotated[ann, *metadata]
        adapter = TypeAdapter(field_ann)
        _TYPEADAPTER_CACHE[key] = adapter
    return adapter


def annotation_is_any(ann: Any) -> bool:
    """True when a field annotation is (Optional/Annotated) Any — large carriers."""
    if ann is Any:
        return True
    origin = get_origin(ann)
    if origin is Annotated:
        args = get_args(ann)
        return bool(args) and annotation_is_any(args[0])
    if origin is Union:
        non_none = [a for a in get_args(ann) if a is not type(None)]
        return len(non_none) == 1 and annotation_is_any(non_none[0])
    # PEP 604 unions (X | Y) on 3.10+
    try:
        from types import UnionType
        if origin is UnionType:
            non_none = [a for a in get_args(ann) if a is not type(None)]
            return len(non_none) == 1 and annotation_is_any(non_none[0])
    except ImportError:
        pass
    return False


def is_args_oversized(arguments: Any) -> bool:
    """#699 + #677：超大 args 的统一预算化门（Pydantic 旁路与 GeoJSON 校验共用）。

    实证结论：pydantic-core 的 SchemaSerializer.to_python/model_dump 持 GIL 做
    整树深拷贝（100k 要素 FC 实测 dump ~104ms、validate ~0ms；cProfile 累计
    ~220ms），to_thread 实测 tick 仍 ~139ms 未释放 GIL，故选 (b) 大载荷旁路
    而非 (a) 线程化。hints 复用 #677 的单次预算化估计，阈值与
    _ESTIMATE_SIZE_LIMIT 对齐。
    """
    _hint = _arg_size_hint_var.get()
    if _hint is not None:
        _hint_bytes, _hint_over = _hint
        if _hint_over:
            return True
        # hint 小但经 ref 展开后可能膨胀 —— 对当前 arguments 预算化复核
        _cur_budget: list[int] = [_ESTIMATE_MAX_NODES]
        _cur_est = _estimate_json_bytes(arguments, _budget=_cur_budget)
        return _cur_budget[0] <= 0 or _cur_est > _ESTIMATE_SIZE_LIMIT
    _nb: list[int] = [_ESTIMATE_MAX_NODES]
    _ne = _estimate_json_bytes(arguments, _budget=_nb)
    return _nb[0] <= 0 or _ne > _ESTIMATE_SIZE_LIMIT


# Back-compat private aliases (ARCH-19): services-layer callers now use the
# public names; existing in-module call sites and any external private
# consumers keep working.
_field_type_adapter = field_type_adapter
_annotation_is_any = annotation_is_any
_is_args_oversized = is_args_oversized


def validate_geojson_structure(obj: Any) -> None:
    """GeoJSON 结构校验辅助函数 (BE-AUDIT-08)。
    在调用空间分析等工具函数前校验参数中的 GeoJSON 几何/要素/要素集合结构。
    """
    if not isinstance(obj, (dict, list)):
        return

    if isinstance(obj, list):
        for item in obj:
            validate_geojson_structure(item)
        return

    if isinstance(obj, dict):
        obj_type = obj.get("type")
        if isinstance(obj_type, str) and obj_type in VALID_GEOJSON_TYPES:
            if obj_type == "FeatureCollection":
                if "features" not in obj:
                    raise ValueError("GeoJSON FeatureCollection 缺少必需的 'features' 字段")
                if not isinstance(obj["features"], list):
                    raise ValueError("GeoJSON FeatureCollection 的 'features' 字段必须为列表 (list)")
                for feat in obj["features"]:
                    validate_geojson_structure(feat)
            elif obj_type == "Feature":
                geom = obj.get("geometry")
                if geom is not None:
                    validate_geojson_structure(geom)
            elif obj_type == "GeometryCollection":
                if "geometries" not in obj:
                    raise ValueError("GeoJSON GeometryCollection 缺少必需的 'geometries' 字段")
                if not isinstance(obj["geometries"], list):
                    raise ValueError("GeoJSON GeometryCollection 的 'geometries' 字段必须为列表 (list)")
                for geom in obj["geometries"]:
                    validate_geojson_structure(geom)
            else:
                if "coordinates" not in obj:
                    raise ValueError(f"GeoJSON Geometry '{obj_type}' 缺少必需的 'coordinates' 字段")
                coords = obj["coordinates"]
                if not isinstance(coords, (list, tuple)):
                    raise ValueError(f"GeoJSON Geometry '{obj_type}' 的 'coordinates' 字段必须为列表或元组")

        for key, val in obj.items():
            if key not in ("features", "geometries", "geometry"):
                validate_geojson_structure(val)


# review R1 MAJOR：扫描预算必须**覆盖全部非 oversized 实参树**（oversized 门
# 本身 ≤ _ESTIMATE_MAX_NODES 节点）—— 此前 4096 节点静默截断会让预算耗尽后的
# NaN 漏检；且去掉 [:64] 广度截断（截断 = 漏检 = 安全面失效）。
_NONFINITE_SCAN_MAX_NODES = _ESTIMATE_MAX_NODES * 2
_NONFINITE_POS = float("inf")
_NONFINITE_NEG = float("-inf")


def _find_nonfinite_numbers(obj: Any, max_nodes: int = _NONFINITE_SCAN_MAX_NODES) -> Tuple[list, bool]:
    """扫描实参树中的 NaN / ±Infinity。返回 (命中路径至多 5 个, 是否扫描不完整)。

    review R1 MAJOR：**不允许静默截断** —— 预算耗尽时 incomplete=True，调用方
    拒绝（漏检 = 安全面失效）。默认预算 2× oversized 节点门，覆盖全部非
    oversized 实参树；无广度截断（截断同样漏检）。
    """
    budget = [max_nodes]
    incomplete = [False]
    found: list = []
    import itertools as _itertools

    def _walk(node, path):
        if len(found) >= 5 or incomplete[0]:
            return
        if budget[0] <= 0:
            incomplete[0] = True
            return
        budget[0] -= 1
        if isinstance(node, float):
            if node != node or node == _NONFINITE_POS or node == _NONFINITE_NEG:
                found.append(path or "$")
            return
        if isinstance(node, dict):
            for k, v in _itertools.islice(node.items(), None):
                _walk(v, f"{path}.{k}" if path else str(k))
        elif isinstance(node, list):
            for i, v in _itertools.islice(enumerate(node), None):
                _walk(v, f"{path}[{i}]")

    _walk(obj, "")
    return found, incomplete[0]


#: ref 游标参数的命名约定：``ref`` / ``*_ref`` / ``*_refs`` / ``ref_id`` /
#: ``ref_ids``。与既有硬编码豁免名单（ref_id / layer_ref / before_ref …）
#: 同一套语义，这里按名字通用识别，新工具不必再改 registry 核心。
_CURSOR_NAME_RE = re.compile(r"^(ref|.*_refs?|ref_ids?)$")


def _is_cursor_typed(annotation: Any) -> bool:
    """注解是否只能承载引用 ID（str / List[str]，允许 Optional）——
    ``Union[str, Dict]`` 等联合载体类型不算。"""
    if annotation is str:
        return True
    origin = get_origin(annotation)
    if origin is list:
        return get_args(annotation) == (str,)
    if origin is Union:
        rest = [a for a in get_args(annotation) if a is not type(None)]
        return len(rest) == 1 and _is_cursor_typed(rest[0])
    return False


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, Callable] = {}
        self._models: dict[str, Type[BaseModel]] = {}
        self._schemas: list[dict] = []
        # #1062: schema 序列化字节缓存。schema 启动后不可变（唯一 mutator 是
        # register 同名覆盖 / update_args_model，两处都会失效对应条目），字节
        # 大小无需每轮在预算闸里重新 json.dumps。
        self._schema_sizes: dict[str, int] = {}
        # P3 perf：注册后函数签名/协程标注不可变 —— dispatch 热路径复用该缓存，
        # 避免每次 dispatch 都 inspect.signature（~10µs/次）与重复判函数类型。
        # 键为工具名，register 覆盖 / unregister 时失效。
        self._call_shapes: dict[str, tuple[tuple[str, ...], bool, bool]] = {}
        # 工具分层元数据。无标注的工具默认 tier=1 (always-on)，确保向后兼容。
        # tier: 1 = 总在 catalog 中 (foundational / high-frequency)
        #       2 = 仅当本轮用户消息触发或最近 N 轮命中相应 domain 时载入
        #       3 = 仅在 LLM 显式 list_available_tools 后才看见 (rare / heavy)
        # domains: tier 2 工具属于哪些主题，用于关键词触发
        self._metadata: dict[str, dict[str, Any]] = {}
        # ADR-0237: 描述符/指纹缓存（register / update_args_model 时失效）。
        self._descriptor_cache: dict[str, ToolDescriptor] = {}
        self._schema_fp_cache: dict[str, str] = {}
        self._descriptor_fp_cache: dict[str, str] = {}
        self._registry_fp: Optional[str] = None

    def tool(self, name: str, description: str,
             param_descriptions: Optional[dict[str, str]] = None,
             args_model: Optional[Type[BaseModel]] = None,
             tier: int = 1,
             domains: Optional[List[str]] = None,
             execution_policy: Optional[ToolExecutionPolicy | str] = None,
             timeout: Optional[float] = None,
             version: str = "1.0",
             contract_version: int = 1,
             cost: ToolCost = "light",
             **kwargs: Any) -> Callable:
        """装饰器：注册工具到此 registry 实例（描述符扩展字段见 register）。"""
        def decorator(func: Callable):
            self.register(
                name, description, func,
                param_descriptions=param_descriptions,
                args_model=args_model,
                tier=tier,
                domains=domains,
                execution_policy=execution_policy,
                timeout=timeout,
                version=version,
                contract_version=contract_version,
                cost=cost,
                **kwargs,
            )
            return func
        return decorator

    # ADR-0237：描述符扩展字段（全部可选，缺省派生；存量工具零改动兼容）。
    # 未知 kwarg 一律注册期显式失败 —— 此前 **kwargs 静默吞掉拼写错误，
    # 声明了半天字段实际没生效，是描述符契约最大的隐性漂移源。
    # ADR-0103（V3）：新增 I/O 工件契约 / 会话态 / 资源分级 / 安全权限 /
    # 示例与失败类型字段；capability_source 是构造期溯源，不是注册 kwarg。
    _DESCRIPTOR_KWARGS = (
        "status", "summary", "deprecation_of",
        "side_effect", "requires_credentials",
        "capabilities", "algorithms", "provider_dependencies", "tags",
        "output_semantic_type", "produced_refs", "accepts_ref_types",
        "network", "deterministic", "result_size_policy",
        # V3
        "input_artifacts", "required_context", "map_mutations", "data_mutations",
        "latency_class", "memory_class", "scale_class",
        "crs_semantics", "unit_semantics", "idempotent",
        "security_tier", "required_permission",
        "examples", "anti_examples", "failure_modes", "fallback_tool",
    )
    _KNOWN_REGISTER_KWARGS = frozenset(_DESCRIPTOR_KWARGS) | {
        "parameters", "field_extras",
    }

    def register(self, name: str, description: str, func: Callable,
                 param_descriptions: Optional[dict[str, str]] = None,
                 args_model: Optional[Type[BaseModel]] = None,
                 parameters: Optional[dict] = None,
                 field_extras: Optional[dict[str, dict]] = None,
                 tier: int = 1,
                 domains: Optional[List[str]] = None,
                 execution_policy: Optional[ToolExecutionPolicy | str] = None,
                 timeout: Optional[float] = None,
                 version: str = "1.0",
                 contract_version: int = 1,
                 cost: ToolCost = "light",
                 **kwargs: Any):
        """注册一个工具函数

        field_extras（Pi 兼容/V4）：参数名 → json_schema_extra dict —— 签名
        推导模型（无显式 args_model）也能携带声明式 extras（如
        ``{"ref_cursor": True}`` / ``{"capture_ref_of": "data"}``），不必为
        声明一个 extra 重建整套 pydantic 模型。显式 args_model 优先（其
        自带 extras 生效，此处忽略）。

        描述符扩展字段（ADR-0237，全部可选）：
        status / summary / deprecation_of / side_effect / requires_credentials /
        capabilities / algorithms / provider_dependencies / output_semantic_type /
        produced_refs / accepts_ref_types / network / deterministic /
        result_size_policy —— 语义见 app/tools/descriptor.py。
        """
        unknown = set(kwargs) - self._KNOWN_REGISTER_KWARGS
        if unknown:
            raise ValueError(
                f"工具 {name} 注册时传入了未知的描述符字段: {', '.join(sorted(unknown))}。"
                f"合法扩展字段: {', '.join(sorted(self._KNOWN_REGISTER_KWARGS))}"
            )
        status = str(kwargs.get("status") or ToolStatus.STABLE.value)
        side_effect = str(kwargs.get("side_effect") or SideEffectClass.UNCLASSIFIED.value)
        result_size_policy = str(kwargs.get("result_size_policy") or "unknown")
        deprecation_of = kwargs.get("deprecation_of")
        summary = str(kwargs.get("summary") or "")
        desc_errors = validate_descriptor_fields(
            name=name, status=status, deprecation_of=deprecation_of,
            side_effect=side_effect, result_size_policy=result_size_policy,
            summary=summary,
            capabilities=kwargs.get("capabilities"),
            algorithms=kwargs.get("algorithms"),
            produced_refs=kwargs.get("produced_refs"),
            accepts_ref_types=kwargs.get("accepts_ref_types"),
            requires_credentials=kwargs.get("requires_credentials"),
            provider_dependencies=kwargs.get("provider_dependencies"),
            domains=domains,
            tags=kwargs.get("tags"),
            input_artifacts=kwargs.get("input_artifacts"),
            required_context=kwargs.get("required_context"),
            map_mutations=kwargs.get("map_mutations"),
            data_mutations=kwargs.get("data_mutations"),
            latency_class=str(kwargs.get("latency_class") or "unknown"),
            memory_class=str(kwargs.get("memory_class") or "unknown"),
            scale_class=str(kwargs.get("scale_class") or "unknown"),
            idempotent=kwargs.get("idempotent"),
            security_tier=kwargs.get("security_tier"),
            examples=kwargs.get("examples"),
            anti_examples=kwargs.get("anti_examples"),
            failure_modes=kwargs.get("failure_modes"),
            fallback_tool=kwargs.get("fallback_tool"),
        )
        if desc_errors:
            raise ValueError("; ".join(desc_errors))
        # #996/P3：非法 cost 必须在任何 _tools/_models/_schemas 写入之前失败 ——
        # 否则注册抛错后仍留下「工具在表、无 _metadata」的半注册条目（dispatch
        # 按 tier=1/THREAD 放行、descriptor() 抛 KeyError）。
        if cost not in _VALID_TOOL_COSTS:
            raise ValueError(
                f"工具 {name} 声明了非法 cost={cost!r}，合法值: {', '.join(_VALID_TOOL_COSTS)}"
            )
        if name in self._tools and self._tools[name] is not func:
            # #1062: 此前静默覆盖同名工具 —— 两个模块撞名（或 skill 热重建
            # re-register）会无声替换一个活工具。显式告警留痕；显式更新走
            # update_args_model（有语义契约）。
            logger.warning(
                "工具 %s 重复注册：覆盖既有实现（旧 %s -> 新 %s）",
                name,
                getattr(self._tools[name], "__module__", "?"),
                getattr(func, "__module__", "?"),
            )
        self._tools[name] = func
        self._call_shapes.pop(name, None)
        if parameters:
            # 优先使用显式提供的 parameters (OpenAI 格式)
            properties = parameters.get("properties", {})
            required = parameters.get("required", [])
            # #1059: 显式 parameters 只声明 LLM-facing schema；校验模型仍按
            # 函数签名生成（与 parameters-less 路径同一管线），使未知参数
            # 拒绝、类型收敛与 JSON-string-list 宽容解码对两路一致。此前该
            # 分支从不写 _models[name]，这批工具的 dispatch 完全跳过校验，
            # 未知参数以原生 TypeError 形态漏出（#945 误关闭的回归）。
            self._models[name] = (
                args_model
                if args_model is not None
                else self._generate_model(name, func, param_descriptions, field_extras=field_extras)
            )
        else:
            # 如果没有显式提供 parameters 或 model，则根据函数签名自动推导
            if args_model is None:
                args_model = self._generate_model(name, func, param_descriptions, field_extras=field_extras)

            self._models[name] = args_model

            # 使用 Pydantic 生成 JSON Schema
            schema_json = args_model.model_json_schema()

            properties = schema_json.get("properties", {})
            # 将 description 注入到 properties 中（OpenAI 格式需要）
            if param_descriptions:
                for p_name, p_desc in param_descriptions.items():
                    if p_name in properties:
                        properties[p_name]["description"] = p_desc
            required = schema_json.get("required", [])

        properties = {key: value for key, value in properties.items() if key != "session_id"}
        required = [key for key in required if key != "session_id"]

        schema = {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                }
            }
        }
        # 移除已存在的同名 schema，确保唯一性
        self._schemas = [s for s in self._schemas if s["function"]["name"] != name]
        self._schemas.append(schema)
        self._schema_sizes.pop(name, None)

        # 校验并确定执行策略
        if execution_policy is None:
            if inspect.iscoroutinefunction(func):
                policy = ToolExecutionPolicy.ASYNC
            else:
                policy = ToolExecutionPolicy.THREAD
        else:
            policy = ToolExecutionPolicy(execution_policy)
            if inspect.iscoroutinefunction(func) and policy in (
                ToolExecutionPolicy.THREAD,
                ToolExecutionPolicy.CELERY,
            ):
                # 审计修复 #374:async def 工具配 THREAD/CELERY 时,策略分支会
                # 在线程里「同步」调用它——返回未 await 的 coroutine,下游
                # json.dumps 抛 TypeError。按函数类型自动路由到 ASYNC:
                # async 工具自己 await 其内部 I/O/线程卸载,无需外层线程池。
                # (iscoroutinefunction 会解包 functools.partial/__wrapped__。)
                logger.warning(
                    "工具 %s 以 async def 注册却声明 %s 策略,自动改用 ASYNC",
                    name, policy.value,
                )
                policy = ToolExecutionPolicy.ASYNC

        # 记录分层元数据与执行策略
        # version / contract_version: 工具实现指纹（INV-TOOL，规范 §12）。
        # declared version 是作者声明的人类可读版本；contract_version 是结果契约
        # （result shape）版本——二者拼接形成稳定指纹，供 lineage/run manifest 记录
        # 「当时执行的工具是哪一个版本」。绝不把 git SHA 塞进每个 tool schema。
        # timeout: 单次执行墙钟预算（秒），覆盖模块级 _TOOL_TIMEOUT_S。
        # cost (#996): 成本先验（light/medium/heavy），默认 light 全库兼容；
        # 非法值与 execution_policy 同门在注册期显式失败。

        def _str_tuple(key: str) -> tuple:
            val = kwargs.get(key)
            return tuple(val) if val else ()

        # ADR-0237：描述符字段与 tier/domains 同源存入 _metadata（单一存储，
        # descriptor() 只是投影构造器）。tier>=3 强制 destructive 副作用类，
        # 未标注也不许低于 destructive —— 安全分类不允许「忘了标就是纯读」。
        effective_side_effect = side_effect
        if int(tier) >= 3 and effective_side_effect != SideEffectClass.DESTRUCTIVE.value:
            effective_side_effect = SideEffectClass.DESTRUCTIVE.value
        self._metadata[name] = {
            "tier": tier,
            "domains": list(domains or []),
            "execution_policy": policy,
            "timeout": timeout,
            "version": str(version or "1.0"),
            "contract_version": int(contract_version or 1),
            "cost": cost,
            "status": status,
            "summary": summary,
            "deprecation_of": deprecation_of,
            "side_effect": effective_side_effect,
            "requires_credentials": list(kwargs.get("requires_credentials") or []),
            "capabilities": list(kwargs.get("capabilities") or []),
            "algorithms": list(kwargs.get("algorithms") or []),
            "provider_dependencies": list(kwargs.get("provider_dependencies") or []),
            "tags": list(kwargs.get("tags") or []),
            "output_semantic_type": kwargs.get("output_semantic_type"),
            "produced_refs": list(kwargs.get("produced_refs") or []),
            "accepts_ref_types": list(kwargs.get("accepts_ref_types") or []),
            "network": kwargs.get("network"),
            "deterministic": kwargs.get("deterministic"),
            "result_size_policy": result_size_policy,
            "required_fields": sorted(str(k) for k in (required or [])),
            # ADR-0103（V3）
            "input_artifacts": list(kwargs.get("input_artifacts") or []),
            "required_context": list(kwargs.get("required_context") or []),
            "map_mutations": list(kwargs.get("map_mutations") or []),
            "data_mutations": list(kwargs.get("data_mutations") or []),
            "latency_class": str(kwargs.get("latency_class") or "unknown"),
            "memory_class": str(kwargs.get("memory_class") or "unknown"),
            "scale_class": str(kwargs.get("scale_class") or "unknown"),
            "crs_semantics": kwargs.get("crs_semantics"),
            "unit_semantics": kwargs.get("unit_semantics"),
            "idempotent": kwargs.get("idempotent"),
            "security_tier": kwargs.get("security_tier"),
            "required_permission": kwargs.get("required_permission"),
            "examples": list(kwargs.get("examples") or []),
            "anti_examples": list(kwargs.get("anti_examples") or []),
            "failure_modes": list(kwargs.get("failure_modes") or []),
            "fallback_tool": kwargs.get("fallback_tool"),
        }
        # ADR-0237 Wave 6：注册期执行策略审计（warning 级留痕不阻断；
        # error 级发现由 tests/unit/test_execution_policy_audit.py 对活注册表钉零）。
        try:
            from app.tools.policy_audit import audit_registration

            for _f in audit_registration(name, func, policy, cost, timeout):
                if _f.severity.value == "error":
                    logger.error("[policy-audit] %s: %s (%s)", _f.tool, _f.detail, _f.code)
                elif _f.severity.value == "warning":
                    logger.warning("[policy-audit] %s: %s (%s)", _f.tool, _f.detail, _f.code)
                else:
                    logger.info("[policy-audit] %s: %s (%s)", _f.tool, _f.detail, _f.code)
        except Exception as _audit_exc:  # noqa: BLE001
            # review R1 minor：审计器自身缺陷不得静默吞掉（审计是 warning 级
            # 不阻断注册，但审计器坏了必须留痕）。
            logger.warning("[policy-audit] audit_registration failed for %s: %s",
                           name, _audit_exc)
        # 描述符 / 指纹缓存失效（同 schema_size 失效语义）
        self._descriptor_cache.pop(name, None)
        self._schema_fp_cache.pop(name, None)
        self._descriptor_fp_cache.pop(name, None)
        self._registry_fp = None

    @staticmethod
    def _declared_ref_cursor_keys(model: Optional[Type[BaseModel]]) -> set[str]:
        """#1004: 从 args model 提取声明式 ref 游标字段名集合。

        字段带 json_schema_extra={"ref_cursor": True} 时，该参数按引用
        游标语义直传工具（registry 解引用阶段跳过，不把整个 FeatureCollection
        内联进参数）。仅支持 dict 形态的 json_schema_extra（callable 形态
        无法静态检视，不参与识别）。无 model / 无声明返回空集。
        """
        if model is None:
            return set()
        keys: set[str] = set()
        for fname, finfo in model.model_fields.items():
            extra = finfo.json_schema_extra
            if isinstance(extra, dict) and extra.get("ref_cursor"):
                keys.add(fname)
        return keys

    @staticmethod
    def _cursor_named_string_keys(model: Optional[Type[BaseModel]]) -> set[str]:
        """按「游标命名 + 字符串类型」约定识别 ref 游标参数（硬编码名单的通用化）。

        参数名声明 ref 游标语义（``ref`` / ``*_ref`` / ``*_refs`` / ``ref_id`` /
        ``ref_ids``）且类型只能承载引用 ID（str / List[str]）时，值是引用而
        不是数据：透明解引用只会把整份载荷塞进 str 字段（校验必然失败），
        工具永远收不到它文档里写的 ref（全量扫描 15 个工具同病）。联合类型
        （``Union[str, Dict]`` 等既收 ref 又收内联载荷的载体字段）不在此列
        —— 它们正是解引用的目标。
        """
        if model is None:
            return set()
        keys: set[str] = set()
        for fname, finfo in model.model_fields.items():
            if _CURSOR_NAME_RE.match(fname) and _is_cursor_typed(finfo.annotation):
                keys.add(fname)
        return keys

    @staticmethod
    def _declared_cursor_capture_fields(model: Optional[Type[BaseModel]]) -> dict:
        """Pi 兼容审查（V4）：提取声明式「解引用游标捕获」字段 → 源参数名。

        字段带 json_schema_extra={"capture_ref_of": "data"} 时：若 LLM 未
        显式提供该字段、且源参数（"data"）在透明解引用阶段被 ref: 替换为
        载荷，则把**原始 ref 游标字符串**注入该字段。工具因此能区分
        「数据本体」与「数据从哪个 ref 来」—— generate_chart 的
        layer_id 自动解析（ADR-0091 §15）在解引用后本不可能看到 ref
        字符串，此机制让它真正可达。仅支持 dict 形态 extra。
        """
        if model is None:
            return {}
        out: dict[str, str] = {}
        for fname, finfo in model.model_fields.items():
            extra = finfo.json_schema_extra
            if (
                isinstance(extra, dict)
                and isinstance(extra.get("capture_ref_of"), str)
                and extra["capture_ref_of"]
            ):
                out[fname] = extra["capture_ref_of"]
        return out

    def _generate_model(
        self, name: str, func: Callable, param_descriptions: Optional[dict[str, str]],
        field_extras: Optional[dict[str, dict]] = None,
    ) -> Type[BaseModel]:
        """根据函数签名动态推导 Pydantic Model"""
        sig = inspect.signature(func)
        fields = {}

        # ADR-0325：`from __future__ import annotations` 的工具模块里，
        # signature 注解是**字符串**——直接交给 create_model 会成为前向引用，
        # 而解析命名空间是本模块（registry）而非工具模块，工具文件里导入的
        # strict 投影别名（OptNumListArg 等）不可见 → "not fully defined" →
        # 整族工具注册失败。字符串注解统一经 get_type_hints(func) 用工具
        # 模块自身的 globals 解析（include_extras=True 保留 Annotated 投影
        # 元数据）；解析失败回退 Any（宁宽勿崩，与空注解同语义）。
        if any(isinstance(p.annotation, str) for p in sig.parameters.values()):
            try:
                hints = get_type_hints(func, include_extras=True)
            except Exception:  # noqa: BLE001 —— 重依赖缺失时不阻断注册
                hints = {}
        else:
            hints = {}

        for p_name, param in sig.parameters.items():
            if p_name == "self":
                continue

            # Type derivation: uses inspect.Parameter.annotation directly.
            # Complex types (Union, Optional, nested models) are passed through
            # as-is; the LLM-facing description does not decompose them.
            p_type = param.annotation if param.annotation != inspect.Parameter.empty else Any
            if isinstance(p_type, str):
                p_type = hints.get(p_name, Any)
            default = param.default if param.default != inspect.Parameter.empty else ...

            extra = (field_extras or {}).get(p_name)
            if isinstance(extra, dict) and extra:
                fields[p_name] = (p_type, Field(default, json_schema_extra=extra))
            else:
                fields[p_name] = (p_type, default)

        # #1059: 函数本身接受 **kwargs 时，模型必须 extra="allow" —— 否则
        # 签名推导的零/少字段模型会把函数有意接受的任意参数当未知参数拒绝
        # （#828 的未知参数闸只应拦截 LLM 幻觉，不应拦截作者声明的弹性签名）。
        has_var_keyword = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if has_var_keyword:
            return create_model(
                f"{name}_args", __config__=ConfigDict(extra="allow"), **fields
            )
        return create_model(f"{name}_args", **fields)

    def get_schemas(self) -> list[dict]:
        return self._schemas

    def has(self, name: str) -> bool:
        """扩展平台投影（ADR-0243）：注册前碰撞检查用；只读。"""
        return name in self._tools

    def get(self, name: str) -> Optional[Callable]:
        """已注册实现；不存在返回 None。停用回滚用它确认仍是本扩展的投影。"""
        return self._tools.get(name)

    def tool_names(self) -> list[str]:
        """扩展平台投影（ADR-0243）：引用存在性检查用；确定性排序。"""
        return sorted(self._tools.keys())

    def unregister(self, name: str) -> bool:
        """ADR-0243：扩展卸载回滚用——把一次 register 的全部痕迹清干净。

        只服务扩展投影的 undo；核心工具从不调用。清理面与 register 的
        写入面一一对应（_tools/_models/_schemas/_schema_sizes/_metadata +
        三个描述符缓存 + 全库指纹），避免留下「schema 还在、工具没了」的
        僵尸条目。目标不存在返回 False（幂等）。
        """
        if name not in self._tools:
            return False
        self._tools.pop(name, None)
        self._models.pop(name, None)
        self._call_shapes.pop(name, None)
        self._schemas = [s for s in self._schemas if s["function"]["name"] != name]
        self._schema_sizes.pop(name, None)
        self._metadata.pop(name, None)
        self._descriptor_cache.pop(name, None)
        self._schema_fp_cache.pop(name, None)
        self._descriptor_fp_cache.pop(name, None)
        self._registry_fp = None
        return True


    def update_args_model(self, name: str, args_model: Type[BaseModel]) -> None:
        """Replace a registered tool's args model and rebuild its schema in place,
        preserving the tool description / tier / domains metadata.

        #556: ``list_available_tools`` registers before the network/temporal/
        data_fabric modules, so its domain vocabulary (derived from the live
        registry) was an incomplete snapshot. After ALL modules register,
        init_tools calls refresh_list_available_tools_args → this method so the
        published schema reflects the final domain set (single source of truth).
        """
        if name not in self._tools:
            raise KeyError(f"tool {name!r} not registered")
        self._models[name] = args_model
        self._schema_sizes.pop(name, None)
        schema_json = args_model.model_json_schema()
        new_params: dict[str, Any] = {
            "type": "object",
            # 与 register（678-679 行）同门：session_id 是服务端私有字段，
            # 绝不能出现在 LLM 可见 schema 里。
            "properties": {
                key: value
                for key, value in schema_json.get("properties", {}).items()
                if key != "session_id"
            },
            "required": [
                key
                for key in schema_json.get("required", [])
                if key != "session_id"
            ],
        }
        for s in self._schemas:
            if s["function"]["name"] == name:
                s["function"]["parameters"] = new_params
        # ADR-0237：schema 变更 → 入参指纹/描述符/全库指纹全部失效
        self._schema_fp_cache.pop(name, None)
        self._descriptor_cache.pop(name, None)
        self._descriptor_fp_cache.pop(name, None)
        self._registry_fp = None

    def get_schemas_subset(self, names: set[str]) -> list[dict]:
        """按名称白名单返回 schema 子集；用于 ToolCatalog 分层选择。"""
        return [s for s in self._schemas if s["function"]["name"] in names]

    def schema_size(self, name: str) -> Optional[int]:
        """该工具 schema 的 ``len(json.dumps(..., ensure_ascii=False))`` 字节数。

        #1062：注册后 schema 不可变，字节大小缓存一次；同名覆盖 /
        update_args_model 时失效。未注册返回 None（调用方自行兜底）。
        """
        cached = self._schema_sizes.get(name)
        if cached is not None:
            return cached
        schema = next(
            (s for s in self._schemas if s["function"]["name"] == name), None
        )
        if schema is None:
            return None
        size = len(json.dumps(schema, ensure_ascii=False))
        self._schema_sizes[name] = size
        return size

    def args_model(self, name: str) -> Optional[Type[BaseModel]]:
        """工具的权威参数模型（只读公开访问器，ADR-0253 D3）。

        Pi 边界 pre-dispatch 校验闸与 dispatch 内部用**同一个** Pydantic
        model —— 语义零漂移的唯一途径就是共享模型对象本身，而不是任何
        二次描述。未注册 / 无模型工具返回 None（调用方按「无校验」处理，
        与 _dispatch_impl 的 model=None 分支同义）。
        """
        return self._models.get(self.resolve_name(name))

    def metadata(self, name: str) -> dict[str, Any]:
        """获取单个工具的分层元数据；未注册时返回 tier=1 兜底。"""
        return self._metadata.get(
            name,
            {"tier": 1, "domains": [], "version": "1.0", "contract_version": 1,
             "cost": "light"},
        )

    def tool_version(self, name: str) -> str:
        """稳定实现指纹：``"{declared_version}#cv{contract_version}"``。

        未注册的工具回退到 ``"1.0#cv1"``。供 ArtifactLineage.tool_version 与
        run manifest 记录「当时执行的工具版本」——替代以前硬编码的 "1.0"。

        audit #829 纪律：全库工具当前均为默认 "1.0"/cv1（历史从未 bump）。
        今后任何改变工具 RESULT 契约的提交（如 to_llm_response 形状、
        ref 剥离语义）必须同时 bump 该工具的 contract_version=，否则
        lineage 指纹永远无区分度。tests/unit/test_tooling_audit824_831.py
        锁定显式声明的版本必须贯穿 dispatch。
        """
        meta = self._metadata.get(name)
        if not meta:
            return "1.0#cv1"
        return f"{meta.get('version', '1.0')}#cv{int(meta.get('contract_version', 1) or 1)}"

    def all_metadata(self) -> dict[str, dict[str, Any]]:
        """获取全部工具的元数据快照。"""
        return dict(self._metadata)

    # ------------------------------------------------------------------
    # ADR-0237: ToolDescriptor V2 投影与指纹
    # ------------------------------------------------------------------

    @staticmethod
    def resolve_name(name: str) -> str:
        """入向工具名别名折叠为 canonical 名（dispatch 同款语义，公开只读）。"""
        return _resolve_tool_name(name)

    def aliases_for(self, name: str) -> list[str]:
        """指向 canonical 工具 ``name`` 的全部入向别名（含自反时排除自身）。"""
        return sorted(a for a, target in _TOOL_NAME_ALIASES.items() if target == name)

    def descriptor(self, name: str) -> ToolDescriptor:
        """构造（并缓存）工具描述符 —— 从注册元数据 + schema 派生的只读投影。

        未注册工具 raise KeyError（调用方先用 list_tools/contains 判定）。
        """
        canonical = self.resolve_name(name)
        cached = self._descriptor_cache.get(canonical)
        if cached is not None:
            return cached
        meta = self._metadata.get(canonical)
        if meta is None:
            raise KeyError(f"tool {canonical!r} not registered")
        schema = next(
            (s for s in self._schemas if s["function"]["name"] == canonical), None
        )
        required_fields: tuple[str, ...] = ()
        if schema is not None:
            required_fields = tuple(sorted(schema["function"]["parameters"].get("required", [])))
        try:
            status = ToolStatus(meta.get("status", ToolStatus.STABLE.value))
        except ValueError:
            status = ToolStatus.STABLE
        try:
            side_effect = SideEffectClass(meta.get("side_effect", SideEffectClass.UNCLASSIFIED.value))
        except ValueError:
            side_effect = SideEffectClass.UNCLASSIFIED
        declared_capabilities = tuple(meta.get("capabilities") or ())
        declared_algorithms = tuple(meta.get("algorithms") or ())
        derived_caps, derived_algos = _derive_capability_backfill(canonical)
        if declared_capabilities:
            capability_source = "declared"
        elif derived_caps:
            capability_source = "derived:algorithm_registry"
        else:
            capability_source = "none"
        desc = ToolDescriptor(
            name=canonical,
            description=next(
                (s["function"]["description"] for s in self._schemas
                 if s["function"]["name"] == canonical),
                "",
            ),
            summary=str(meta.get("summary") or ""),
            version=str(meta.get("version", "1.0")),
            contract_version=int(meta.get("contract_version", 1) or 1),
            status=status,
            deprecation_of=meta.get("deprecation_of"),
            tier=int(meta.get("tier", 1)),
            domains=tuple(meta.get("domains") or ()),
            cost=str(meta.get("cost", "light")),
            execution_policy=(
                meta["execution_policy"].value
                if isinstance(meta.get("execution_policy"), ToolExecutionPolicy)
                else str(meta.get("execution_policy", "thread"))
            ),
            timeout=meta.get("timeout"),
            side_effect=side_effect,
            requires_credentials=tuple(meta.get("requires_credentials") or ()),
            capabilities=declared_capabilities or derived_caps,
            algorithms=declared_algorithms or derived_algos,
            provider_dependencies=tuple(meta.get("provider_dependencies") or ()),
            tags=tuple(meta.get("tags") or ()),
            output_semantic_type=meta.get("output_semantic_type"),
            produced_refs=tuple(meta.get("produced_refs") or ()),
            accepts_ref_types=tuple(meta.get("accepts_ref_types") or ()),
            required_fields=required_fields,
            network=meta.get("network"),
            deterministic=meta.get("deterministic"),
            result_size_policy=str(meta.get("result_size_policy", "unknown")),
            aliases=tuple(self.aliases_for(canonical)),
            # ADR-0103（V3）
            input_artifacts=tuple(meta.get("input_artifacts") or ()),
            required_context=tuple(meta.get("required_context") or ()),
            map_mutations=tuple(meta.get("map_mutations") or ()),
            data_mutations=tuple(meta.get("data_mutations") or ()),
            latency_class=str(meta.get("latency_class") or "unknown"),
            memory_class=str(meta.get("memory_class") or "unknown"),
            scale_class=str(meta.get("scale_class") or "unknown"),
            crs_semantics=meta.get("crs_semantics"),
            unit_semantics=meta.get("unit_semantics"),
            idempotent=meta.get("idempotent"),
            security_tier=meta.get("security_tier"),
            required_permission=meta.get("required_permission"),
            examples=tuple(meta.get("examples") or ()),
            anti_examples=tuple(meta.get("anti_examples") or ()),
            failure_modes=tuple(meta.get("failure_modes") or ()),
            fallback_tool=meta.get("fallback_tool"),
            capability_source=capability_source,
        )
        self._descriptor_cache[canonical] = desc
        return desc

    def descriptors(self) -> dict[str, ToolDescriptor]:
        """全部已注册工具的描述符（canonical 名 → 描述符）。"""
        return {name: self.descriptor(name) for name in self._tools}

    def schema_fingerprint(self, name: str) -> Optional[str]:
        """工具入参契约指纹（描述变更不敏感）。未注册返回 None。"""
        canonical = self.resolve_name(name)
        cached = self._schema_fp_cache.get(canonical)
        if cached is not None:
            return cached
        schema = next(
            (s for s in self._schemas if s["function"]["name"] == canonical), None
        )
        if schema is None:
            return None
        fp = _schema_fingerprint_fn(schema)
        self._schema_fp_cache[canonical] = fp
        return fp

    def descriptor_fingerprint(self, name: str) -> Optional[str]:
        """完整描述符指纹（契约字段 + schema 指纹）。未注册返回 None。"""
        canonical = self.resolve_name(name)
        cached = self._descriptor_fp_cache.get(canonical)
        if cached is not None:
            return cached
        schema_fp = self.schema_fingerprint(canonical)
        if schema_fp is None:
            return None
        fp = _descriptor_fingerprint(self.descriptor(canonical), schema_fp)
        self._descriptor_fp_cache[canonical] = fp
        return fp

    def registry_fingerprint(self) -> str:
        """全库内容指纹（顺序无关；register/update_args_model 失效）。

        供 Surface 投影缓存、eval catalog 与 replay 兼容性判定做「注册表
        是否变过」的廉价判定。
        """
        if self._registry_fp is None:
            self._registry_fp = _registry_fingerprint_fn(
                (name, self.schema_fingerprint(name) or "")
                for name in self._tools
            )
        return self._registry_fp

    def fingerprints(self) -> dict[str, tuple[str, str]]:
        """全部工具的 (schema_fingerprint, descriptor_fingerprint) 映射。"""
        return {
            name: (self.schema_fingerprint(name) or "", self.descriptor_fingerprint(name) or "")
            for name in self._tools
        }

    async def dispatch(self, name: str, arguments: dict | str, session_id: Optional[str] = None) -> Any:
        """执行工具，包含 Pydantic 校验与透明解引用。

        外层装饰：自动落 tool_metrics 一行 JSONL（含 cache_hit、错误类、时延）。
        cache_hit 通过 ContextVar 从 @cached_tool 装饰器传上来——同一 asyncio.Task
        内 ContextVar 自动跨 await 边界传播，无需 copy_context()。
        """
        import time as _time

        from app.services import tool_metrics
        from app.lib.tool_cache import cache_hit_var

        # #1218（audit3 A-2）：入口即折叠别名（与 _dispatch_impl 同一映射）——
        # 此前外层指标用原始名查元数据：别名调用的策略上报恒 THREAD/UNKNOWN、
        # 指标按别名分裂，recent_failure_hints 的失败降权对别名调用失效。
        name = _TOOL_NAME_ALIASES.get(name, name)

        token = cache_hit_var.set(False)  # 重置 — 每次 dispatch 都从未命中开始
        start = _time.perf_counter()
        error_cls: Optional[str] = None
        active_exc: Optional[BaseException] = None
        result: Any = None
        # #677: single traversal — one budget-limited walk for arg_bytes, gate
        # and cache. Share via ContextVar so _dispatch_impl / make_cache_key
        # reuse without re-walking the same large args dict 2-3 times.
        _arg_budget = [_ESTIMATE_MAX_NODES]
        arg_bytes = _estimate_json_bytes(arguments, _budget=_arg_budget)
        _arg_approx = _arg_budget[0] <= 0
        # Approximate estimates are conservatively treated as oversized for
        # cache/validation gates (avoid false-small on huge payloads).
        _arg_is_oversized = _arg_approx or arg_bytes > _ESTIMATE_SIZE_LIMIT
        _hint_token = _arg_size_hint_var.set((arg_bytes, _arg_is_oversized))

        requested_policy = self._metadata.get(name, {}).get("execution_policy")
        req_policy_str = requested_policy.value if requested_policy else "THREAD"

        tool_func = self._tools.get(name)
        if not tool_func:
            actual_mode = "UNKNOWN"
        elif requested_policy == ToolExecutionPolicy.INLINE:
            actual_mode = "INLINE"
        elif inspect.iscoroutinefunction(tool_func):
            # async def 工具一律直接 await——即使声明了 THREAD/CELERY 策略
            # （#374，注册期已自动路由，此处兜底）。如实上报实际执行模式。
            actual_mode = "ASYNC"
        else:
            actual_mode = "THREAD"
        # #2156 P3：dispatch 的 session_id 是可信服务端上下文。HTTP 链路在
        # 路由层已 bind RuntimeContext，但子代理 / harness / Celery 适配器等
        # 内部调用方直接 dispatch(session_id=...) —— 未绑上下文时补绑，使
        # _resolve_session_id 的会话所有权校验对「带可信会话的正常调用」
        # 放行；裸调工具函数且携带 LLM 提供的 id 仍 fail closed。
        _rt_cm = None
        if session_id is not None:
            from app.lib.runtime.context import (
                bind_runtime_context as _bind_rt,
                current_runtime_context as _cur_rt,
            )
            if getattr(_cur_rt(), "session_id", None) is None:
                _rt_cm = _bind_rt(session_id=session_id)
                _rt_cm.__enter__()
        try:
            result = await self._dispatch_impl(name, arguments, session_id)
        except Exception as e:  # noqa: BLE001
            error_cls = type(e).__name__
            active_exc = e
            raise
        finally:
            if _rt_cm is not None:
                _rt_cm.__exit__(None, None, None)
            duration_ms = int((_time.perf_counter() - start) * 1000)
            # #529: {"error": <str>} normal-return failures must be classified
            # as errors in the metrics row too (not silently "no error class").
            if isinstance(result, dict) and (
                result.get("success") is False or is_error_like_result(result)
            ):
                error_cls = (
                    error_cls
                    or result.get("error_type")
                    or result.get("code")
                    or "tool_error"
                )
            # PERF-01: avoid a second full json.dumps of large tool results
            # (e.g. a 10k-feature GeoJSON) purely to record a byte metric. The
            # dispatch service already serializes for the LLM payload; here we
            # use a cheap structural estimate that is accurate to within a few
            # percent for typical JSON, never materializing the full string.
            # #677: budget-capped so 100k-feature results cost O(budget) on
            # the event loop, not O(features). Exact for small/medium, approx
            # for huge — approximation is traceable via result_bytes_approx
            # flowing into tool_metrics (budget exhaustion is the marker).
            _result_budget = [_ESTIMATE_MAX_NODES]
            result_bytes = (
                _estimate_json_bytes(result, _budget=_result_budget) if result is not None else 0
            )
            result_bytes_approx = result is not None and _result_budget[0] <= 0
            cache_hit = cache_hit_var.get()
            # design-v3 §6 observability（additive）：只在 plan_store 进程缓存命中时
            # 附带 plan_id/plan_revision；失败时附 failure_class/recovery_action。
            plan_id = plan_revision = step_id = failure_class = recovery_action = None
            if session_id:
                # #1549：plan 归属投影失败 → 指标行缺 plan_id/step_id；
                # 经 best_effort 可见降级（账本归因缺席不再无痕）。
                with best_effort(
                    "tool-metrics-plan-projection",
                    "tools-registry-metrics-plan-projection-best-effort",
                    ctx={"session": session_id},
                ):
                    from app.services.planning.store import plan_store as _plan_store
                    _canon = _plan_store.peek(session_id)
                    if _canon is not None:
                        plan_id = _canon.plan_id
                        plan_revision = _canon.revision
                        # P2-10(a)：计划里有 running / 匹配本工具的步骤时填 step_id
                        # （running = 正在执行的步骤；tool 匹配 = 已绑定的步骤）。
                        from app.services.planning.models import StepStatus as _StepStatus
                        for _cs in _canon.steps:
                            if _cs.status == _StepStatus.running or _cs.tool == name:
                                step_id = _cs.id
                                break
            if error_cls is not None:
                # #1549：失败分类失败 → 指标行缺 failure_class/recovery_action；
                # 经 best_effort 可见降级（恢复语义账缺席不再无痕）。
                with best_effort(
                    "tool-metrics-failure-classify",
                    "tools-registry-metrics-failure-classify-best-effort",
                    ctx={"tool": name},
                ):
                    from app.services.planning.recovery import (
                        classify_error as _classify_error,
                        recovery_action_for as _recovery_action_for,
                    )
                    if active_exc is not None:
                        # P2-10(b)：异常路径直接分类异常——OperationCancelled 等
                        # 才能被正确分到 cancelled，而不是落到默认 internal。
                        _fc = _classify_error(exception=active_exc)
                    else:
                        _code = result.get("code") if isinstance(result, dict) else None
                        _etype = result.get("error_type") if isinstance(result, dict) else None
                        _emsg = result.get("message") if isinstance(result, dict) else None
                        _fc = _classify_error(code=_code, error_type=_etype, message=_emsg)
                    failure_class = _fc.value
                    recovery_action = _recovery_action_for(_fc).value
            # #691：result 为 MapSpec 产物时补 revision/fingerprint（无遍历，取即有字段）
            _mapspec_revision = _mapspec_fingerprint = None
            if isinstance(result, dict):
                _mapspec_revision = result.get("mutation_revision")
                if _mapspec_revision is not None:
                    # #1549：revision 强转失败按 None（账本字段缺席）；
                    # 经 best_effort 可见降级。
                    _rev_raw = _mapspec_revision
                    _mapspec_revision = None
                    with best_effort(
                        "mapspec-revision-coerce",
                        "tools-registry-mapspec-revision-best-effort",
                        ctx={"tool": name},
                    ):
                        _mapspec_revision = int(_rev_raw)
                _mapspec_fingerprint = result.get("mapspec_fingerprint")
                if not isinstance(_mapspec_fingerprint, str) or not _mapspec_fingerprint:
                    _mapspec_fingerprint = None
            tool_metrics.record_tool_call(
                tool=name,
                arg_bytes=arg_bytes,
                result_bytes=result_bytes,
                duration_ms=duration_ms,
                cache_hit=cache_hit,
                error=error_cls,
                session_id=session_id,
                requested_execution_policy=req_policy_str,
                actual_execution_mode=actual_mode,
                compute_ms=duration_ms if not cache_hit else 0,
                arg_bytes_approx=_arg_approx,
                result_bytes_approx=result_bytes_approx,
                plan_id=plan_id,
                plan_revision=plan_revision,
                step_id=step_id,
                failure_class=failure_class,
                recovery_action=recovery_action,
                mapspec_revision=_mapspec_revision,
                mapspec_fingerprint=_mapspec_fingerprint,
            )
            # Runtime observability: record this actual tool execution into the
            # live turn's evidence (single chokepoint — registry.dispatch is the
            # only path that reaches real tool execution on BOTH the Pi and
            # legacy engines, and deduped calls return before here). Recorded
            # AFTER tool_metrics so a failure here never suppresses the metrics
            # row.
            # #1549：turn 证据记账失败绝不阻断；经 best_effort 可见降级。
            with best_effort(
                "turn-evidence-tool-call",
                "tools-registry-turn-evidence-best-effort",
                ctx={"tool": name},
            ):
                from app.lib.runtime.evidence import current_turn_evidence
                _tev = current_turn_evidence()
                if _tev is not None:
                    _tev.add_tool_call(duration_ms=duration_ms,
                                       failure_class=failure_class)
            cache_hit_var.reset(token)
            # #1549：hint var 复位失败绝不阻断；经 best_effort 可见降级。
            with best_effort(
                "arg-size-hint-reset",
                "tools-registry-arg-size-hint-reset-best-effort",
            ):
                _arg_size_hint_var.reset(_hint_token)

        return result

    async def _dispatch_impl(self, name: str, arguments: dict | str, session_id: Optional[str] = None) -> Any:
        """执行工具，包含 Pydantic 校验与透明解引用"""
        from app.tools._utils import std_error_response

        # ADR-0237 Wave 2：每次 dispatch 开始先清报告（last-dispatch-wins，
        # dispatch 返回后调用方可读取本次修复证据 —— trace/pipeline 消费）。
        normalization_report_var.set(())

        # 别名解析：支持常见大模型工具名变体与同义词映射
        real_name = _TOOL_NAME_ALIASES.get(name, name)
        tool_func = self._tools.get(real_name)
        if tool_func is None:
            return std_error_response(f"未知工具: {name}", code="UNKNOWN_TOOL")
        meta = self._metadata.get(real_name, {})
        model = self._models.get(real_name)
        name = real_name

        # ADR-0237：PLANNED = 占位声明、未实现 —— 绝不可执行（别名也不可借道）。
        if meta.get("status") == ToolStatus.PLANNED.value:
            return std_error_response(
                f"工具 {name} 状态为 planned（尚未实现），不可执行",
                code="TOOL_NOT_EXECUTABLE",
                error_type="ToolNotExecutable",
            )

        # SEC-F1: the dispatch chokepoint refuses tier-3 tools unless the
        # calling context carried an explicit confirmation (see confirm_tier3).
        # Workflow steps, subagent catalogs and plan-mode execution reach this
        # method directly — without this gate they bypass every route-level
        # confirm_destructive / tier check.
        if (
            int(meta.get("tier", 1)) >= 3
            and not tier3_confirmed()
            and not _consume_tier3_once(name)
        ):
            return std_error_response(
                f"工具 {name} 为 tier-3（危险/破坏性）操作，需要显式确认后经由管理员通道执行",
                code="TIER3_CONFIRMATION_REQUIRED",
                error_type="Tier3ConfirmationRequired",
            )

        # #1402: enforce ToolDescriptor security fields at the chokepoint.
        # H05：判定逻辑收敛到 lib 层统一 capability policy 入口
        #（evaluate_capability_policy）—— 内置工具闸与扩展 broker 走同一
        # 裁决面；消息与错误码逐位保持既有闸契约（回归网 = 既有测试）。
        required_creds = [
            str(c) for c in (meta.get("requires_credentials") or []) if c]
        required_perm = str(meta.get("required_permission") or "").strip()
        if required_creds or required_perm:
            from app.lib.capability_policy import (
                CapabilityPolicyFact,
                evaluate_capability_policy,
            )

            _decision = evaluate_capability_policy(CapabilityPolicyFact(
                required_credentials=tuple(required_creds),
                credentials_present=tuple(present_credentials()),
                required_permission=required_perm,
                granted_permissions=tuple(granted_permissions()),
            ))
            if not _decision.allowed:
                if _decision.error_code == "CREDENTIALS_REQUIRED":
                    missing = [
                        c for c in required_creds
                        if c not in present_credentials()]
                    return std_error_response(
                        f"工具 {name} 需要凭证 {missing}，当前执行上下文未提供",
                        code="CREDENTIALS_REQUIRED",
                        error_type="CredentialsRequired",
                    )
                return std_error_response(
                    f"工具 {name} 需要权限 '{required_perm}'，当前执行上下文未授权",
                    code="PERMISSION_DENIED",
                    error_type="PermissionDenied",
                )

        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                # #2156 P3：原始参数串不回显全文（MB 级载荷会灌进 LLM 上下文），
                # 只留可诊断头部。
                _raw_head = str(arguments)[:200]
                return std_error_response(
                    f"工具参数 JSON 格式错误: {_raw_head}",
                    code="VALIDATION_ERROR",
                    error_type="JSONDecodeError",
                )

        # The hidden session field is server-owned. Remove caller input before
        # validation, then inject trusted context when present. Without context,
        # model defaults remain available and required fields still fail closed.
        if isinstance(arguments, dict):
            arguments = {key: value for key, value in arguments.items() if key != "session_id"}
            if session_id is not None and model is not None and "session_id" in model.model_fields:
                arguments["session_id"] = session_id

        if isinstance(arguments, dict):
            arguments, _norm_repairs = _normalize_with_report(name, arguments, model)
        else:
            _norm_repairs = ()

        # 注意：排除某些特殊字段（如 ref_id, layer_ref, layer_id, plan_id），
        # 这些字段本身就是为了接收引用 ID，绝不应被自动解引用为 GeoJSON 数据。
        if session_id and isinstance(arguments, dict):
            try:
                # audit #824: 与 Pydantic 旁路同门的预算探测提前到解析之前 ——
                # oversized 内联载荷的字符串叶是数据不是别名，别名查表直接降级。
                _oversized_for_resolver = _is_args_oversized(arguments)
                # Pi 兼容审查：chartRef/tableRef 是组件绑定的 ref 游标（嵌套
                # 在 options dict 里也会命中本集合 —— dict 分支按 key 跳过），
                # imageRef 是磁盘栅格游标（从不在 session store）—— 三者都
                # 不应被透明解引用成载荷。
                skip_keys = {
                    "ref_id", "layer_ref", "layer_id", "plan_id", "before_ref",
                    "chartRef", "tableRef", "imageRef",
                }
                # #1004: 参数级声明式 ref 游标通道 —— args model 字段声明
                # json_schema_extra={"ref_cursor": True} 即以游标语义传参
                # （跳过解引用）。新工具接 ref 游标不再需要改 registry 核心
                # 加「工具名+字段名」硬编码；下方既有硬编码名单保留兼容
                # （存量不迁移）。
                skip_keys |= self._declared_ref_cursor_keys(model)
                # 游标命名约定（上述硬编码名单的通用化）：str / List[str] 类型的
                # ref / *_ref(s) / ref_id(s) 参数按引用 ID 直传，不透明解引用。
                skip_keys |= self._cursor_named_string_keys(model)
                # MapSpec ingestion preserves the source ref as provenance and
                # resolves it inside the session-aware tool. Generic transparent
                # resolution would erase that identity before the tool sees it.
                if (
                    name == "webgis_layer_upsert"
                    and isinstance(arguments.get("source_data"), str)
                ):
                    skip_keys.add("source_data")
                # GIS Harness product assembler receives ref cursors by design
                # (fetches descriptor + data itself); transparent resolution
                # would inline full FeatureCollections into tool arguments.
                if name == "webgis_map_product":
                    skip_keys.update({"primary_ref", "overlay_refs"})
                # G15 frame_product_update 的 patch 是 MapSpec 产品契约载荷
                # （嵌套 data.ref/where/time_window 是声明，不是数据请求）——
                # 与 webgis_map_product 同门：工具自身经 session_data 解析。
                if name == "frame_product_update":
                    skip_keys.update({"ref", "where", "time_window"})
                # 显示收尾钩子的 show_refs 是引用列表（ref/别名/名称混合）——
                # 工具自身经 resolve_layer_ref 逐个解析；transparent resolution
                # 会把列表里的 ref: 元素解成整个 FeatureCollection 载荷。
                if name == "finalize_display":
                    skip_keys.add("show_refs")
                # G30 技能作业：bindings 是「角色 → ref 身份」声明（prepare 服务
                # 自行解析 ref 并抽取绑定事实/内容 digest —— 透明解引用会把
                # ref 展开成整份 FeatureCollection，破坏身份与幂等键语义）。
                if name == "gis_skill_job_prepare":
                    skip_keys.add("bindings")
                # G38 数据关联：source/plan 内嵌的 ref 是「源锚身份」声明
                # （service 经 G18 resolver 解析+鉴权，指纹入幂等键）——
                # 透明解引用会把 ref 展开成整份 FeatureCollection/rows，
                # 破坏源身份与计划 digest 语义。
                if name in ("webgis_data_join_describe",
                            "webgis_data_join_plan_upsert"):
                    skip_keys.update({"source", "plan"})
                # G18 数据交付：spec.source.ref 是「源锚身份」声明（service
                # 经 G18 resolver 解析+鉴权，源指纹入幂等键）—— 与 G38 同门；
                # 透明解引用会把嵌套 ref 展开成整份 FeatureCollection，破坏
                # DeliverySpec 校验与幂等键语义（G42 goal repair 经派发执行
                # run_delivery 时同样命中）。
                if name in ("preview_data_delivery", "submit_data_delivery"):
                    skip_keys.add("spec")
                # Pi 兼容（V4）：capture_ref_of 注入面 —— 记录源参数的原始
                # ref 游标（解引用后注入声明字段，工具由此知道数据来源）。
                capture_fields = self._declared_cursor_capture_fields(model)
                cursor_sink: dict = {}
                arguments = await self._resolve_references(
                    session_id,
                    arguments,
                    skip_keys=skip_keys,
                    oversized_hint=_oversized_for_resolver,
                    cursor_sink=cursor_sink,
                    cursor_track_keys=set(capture_fields.values()),
                )
                if capture_fields and cursor_sink:
                    for field, source_arg in capture_fields.items():
                        if field not in arguments and cursor_sink.get(source_arg):
                            arguments[field] = cursor_sink[source_arg]
            except ValueError as e:
                error_msg = str(e)
                return std_error_response(
                    error_msg,
                    code="VALIDATION_ERROR",
                    error_type="ValueError",
                    correction_hint=f"Reference Resolution Error: {error_msg}"
                )

        # Pydantic 语义校验
        # #699：超大内联 GeoJSON（>256KB / 预算耗尽）走大载荷旁路 ——
        # tool 函数本就以 `dict` 收参 + 会话层已有 descriptor 覆盖，跳过
        # 同步的 deep validate+dump（持 GIL 的 O(features) 深拷贝，100k 实测
        # ~104ms dump / tick ~163ms；to_thread 仍 ~139ms，见探针结论）。
        # 小/中载荷完整校验语义不变；是否旁路由预算化 hint 判定（与 GeoJSON
        # 校验同门，避免不同门径语义漂移）。
        # #699：单次预算化探测，Pydantic 旁路与 GeoJSON 校验门共用（两次调用
        # 会在无 hint 路径双重遍历——#677 的既有测试以顶层预算调用计数钉住）。
        _args_oversized_now = _is_args_oversized(arguments)
        if model:
            _pydantic_bypass = False
            if isinstance(arguments, dict) and _args_oversized_now:
                # 保守：仅对 `Any` 载体字段做旁路；若顶层缺失必填或类型硬错误
                # 仍应走校验（否则非法调用静默通过）。Any 字段永远通过，旁路只
                # 省掉昂贵的 deep dump。
                _has_hard_error = False
                # #1549：探针自身故障 → 不旁路（保守走完整校验）；经
                # best_effort 可见降级。
                with best_effort(
                    "pydantic-bypass-probe",
                    "tools-registry-pydantic-bypass-probe-best-effort",
                ):
                    # 轻量探针：只验必填/类型表层（不触发深拷贝）—— 用 model_fields
                    # 做最小门；此处先以“无必填缺失”作为旁路准入，结构错误由下游
                    # 工具自检/错误面兜底（大载荷本就是透传给 session 层的）。
                    for fname, finfo in model.model_fields.items():
                        if finfo.is_required() and fname not in arguments:
                            _has_hard_error = True
                            break
                        if fname in arguments and fname != "source_data":
                            # 非载体字段做一次轻量类型探针（失败则不旁路）
                            ann = finfo.annotation
                            val = arguments[fname]
                            # 仅对 str/int 等标量做极简检查，避免重走 Pydantic
                            if ann is str and not isinstance(val, str):
                                _has_hard_error = True
                                break
                    if not _has_hard_error:
                        _pydantic_bypass = True
            if _pydantic_bypass:
                # dict 直通：工具以 dict 形态收参，无需 normalize；跳过
                # model_dump 的 O(features) 深拷贝。
                # #1113 P3-3: still validate non-Any fields (ge/le/Literal etc.)
                # — scalar TypeAdapter cost is tiny vs deep dump of carriers.
                try:
                    for fname, finfo in model.model_fields.items():
                        if fname not in arguments:
                            continue
                        ann = finfo.annotation
                        if _annotation_is_any(ann):
                            continue
                        adapter = _field_type_adapter(model, fname, ann, tuple(finfo.metadata))
                        adapter.validate_python(arguments[fname])
                except ValidationError as e:
                    error_msgs = []
                    for error in e.errors():
                        # 裸 TypeAdapter 的错误 loc 为空 —— 字段名只能来自循环变量
                        # （丢了名字模型无从改参：Case 5 r7 连错 3 次「参数 '' 校验失败」）。
                        loc = ".".join(str(i) for i in error["loc"])
                        msg = error["msg"]
                        error_msgs.append(
                            f"参数 '{fname}{('.' + loc) if loc else ''}' 校验失败: {msg}")
                    message = "\n".join(error_msgs)
                    return std_error_response(
                        message,
                        code="VALIDATION_ERROR",
                        error_type="ValidationError",
                        correction_hint=(
                            f"Validation Error: {message}. Please check the tool "
                            "definition and ensure all required parameters are "
                            "provided with correct types."
                        ),
                    )
            else:
                # audit #828: 未知参数此前被 extra=ignore 静默丢弃 —— LLM 幻觉
                # 出的参数无声失效。显式拒绝并列出合法参数集，走自愈通道。
                _model_extra = getattr(getattr(model, "model_config", None), "get", lambda *_: None)("extra")
                if _model_extra != "allow" and isinstance(arguments, dict):
                    _allowed = set(model.model_fields.keys())
                    _unknown = [k for k in arguments.keys() if k not in _allowed]
                    if _unknown:
                        _msg = (
                            f"工具 {name} 不接受参数: {', '.join(sorted(_unknown))}。"
                            f"合法参数: {', '.join(sorted(_allowed))}。"
                        )
                        return std_error_response(
                            _msg,
                            code="VALIDATION_ERROR",
                            error_type="ValidationError",
                            correction_hint=(
                                f"Unknown parameter(s) {sorted(_unknown)} — remove them and "
                                f"retry with only the documented parameters."
                            ),
                        )
                try:
                    # LLM 常把 list 参数编码成 JSON 字符串（webgis_map_product
                    # 的 layer_ids/overlay_refs 连错 3 轮触发无进展终止）——
                    # 校验前先做宽容解码，解码不了仍走 pydantic 原错误。
                    arguments, _list_repairs = _coerce_json_string_lists_pairs(arguments, model)
                    validated_args = model.model_validate(arguments)
                    arguments = validated_args.model_dump()
                    _norm_repairs = _norm_repairs + _list_repairs
                except ValidationError as e:
                    # 构造友好的错误信息，帮助 LLM "自愈"
                    error_msgs = []
                    for error in e.errors():
                        loc = ".".join(str(i) for i in error["loc"])
                        msg = error["msg"]
                        error_msgs.append(f"参数 '{loc}' 校验失败: {msg}")

                    message = "\n".join(error_msgs)
                    return std_error_response(
                        message,
                        code="VALIDATION_ERROR",
                        error_type="ValidationError",
                        correction_hint=f"Validation Error: {message}. Please check the tool definition and ensure all required parameters are provided with correct types."
                    )

        # ADR-0237 Wave 9（§40 载荷安全）：非有限浮点（NaN/±Infinity）在
        # JSON 标准里不存在，但 Python json.loads 默认接受 —— 下游
        # json.dumps(strict)/前端/DB 全会炸，且错误在远离注入点的位置爆发。
        # 预算化扫描（与 GeoJSON 校验同门：oversized 载荷跳过深扫，交给
        # 工具自检 —— 大载荷本就走旁路）。
        if isinstance(arguments, dict):
            if _args_oversized_now:
                # oversized 载荷走旁路是既有性能契约 —— 但安全门不因此完全
                # 失明：仍对 depth-1 标量做廉价扫描（顶级实参最可能是 LLM 注入
                # 的数值形态）；深层 GeoJSON 数字交给 GeoJSON 规范与工具自检。
                _nonfinite, _nf_incomplete = _find_nonfinite_numbers(
                    {k: v for k, v in arguments.items()
                     if isinstance(v, (int, float))},
                    max_nodes=4096,
                )
            else:
                _nonfinite, _nf_incomplete = _find_nonfinite_numbers(arguments)
            if _nf_incomplete:
                _nonfinite = _nonfinite[:5] + ["<scan incomplete>"]
            if _nonfinite:
                return std_error_response(
                    f"参数含非法数值 NaN/Infinity: {', '.join(_nonfinite[:5])}",
                    code="VALIDATION_ERROR",
                    error_type="ValueError",
                    correction_hint=(
                        "NaN/Infinity are not valid JSON numbers. Remove or "
                        "replace them with finite values and retry."
                    ),
                )

        # GeoJSON 几何结构校验 (BE-AUDIT-08)
        # PERF-F2 + #699 + #677：与上节 Pydantic 旁路同门（_is_args_oversized）。
        # #911: oversized 载荷此前跳过校验 — 恶意/非法 GeoJSON 静默进入工具。
        # 保留浅层叶校验（只验顶层 type/features 形状，预算化 O(1)）：
        # 深层要素枚举仍跳过以释放 100k 载荷的 ~100ms dump 预算。
        try:
            if not _args_oversized_now:
                validate_geojson_structure(arguments)
            else:
                # Lightweight leaf probe for oversized: only top-level FC shape
                _args_geo = arguments.get("geojson") if isinstance(arguments, dict) else None
                if isinstance(_args_geo, dict) and _args_geo.get("type") == "FeatureCollection":
                    if "features" not in _args_geo:
                        raise ValueError("GeoJSON FeatureCollection 缺少必需的 'features' 字段（大载荷浅层校验）")
                    if not isinstance(_args_geo.get("features"), list):
                        raise ValueError("GeoJSON FeatureCollection 的 'features' 字段必须为列表")
        except ValueError as e:
            return std_error_response(
                str(e),
                code="VALIDATION_ERROR",
                error_type="ValueError",
                correction_hint=f"GeoJSON Validation Error: {str(e)}"
            )

        # ADR-0237 Wave 2：归一化修复证据暴露给 trace（dispatch() finally 中复位）。
        normalization_report_var.set(_norm_repairs)

        # 执行函数
        # The third dispatch argument is trusted context. Do not overwrite a
        # validated model/function default with None when context is absent.
        # P3 perf：签名注册后不可变 —— 首次 dispatch 构造后缓存，热路径不再
        # 每次 inspect.signature。
        shape = self._call_shapes.get(name)
        if shape is None:
            sig = inspect.signature(tool_func)
            shape = (
                tuple(sig.parameters),
                any(
                    p.kind == inspect.Parameter.VAR_KEYWORD
                    for p in sig.parameters.values()
                ),
                inspect.iscoroutinefunction(tool_func),
            )
            self._call_shapes[name] = shape
        param_names, has_var_keyword = shape[0], shape[1]
        if "session_id" in param_names and session_id is not None:
            arguments["session_id"] = session_id
        elif "session_id" not in param_names and not has_var_keyword and isinstance(arguments, dict) and "session_id" in arguments:
            # Drop injected session_id if the tool doesn't accept session_id or **kwargs
            arguments = {k: v for k, v in arguments.items() if k != "session_id"}

        try:
            policy = meta.get("execution_policy", ToolExecutionPolicy.THREAD)
            # 每工具墙钟预算：注册元数据 timeout 优先，否则模块级默认
            # （TOOL_TIMEOUT_S 环境变量可覆盖）。预算覆盖线程卸载路径——
            # 同步工具挂死时 to_thread worker 无法被终止，预算先放弃等待并
            # 返回超时错误结果，线程槽位由 done 回调在真实结束时归还。
            timeout = meta.get("timeout") or _TOOL_TIMEOUT_S
            async with asyncio.timeout(timeout):
                result = await self._execute_tool(name, policy, tool_func, arguments)

            if isinstance(result, GeoAnalysisResult):
                return result.to_llm_response()

            return result

        except TimeoutError:
            # #406:超时不是工具逻辑错误——单独归类，LLM 可据此收缩数据范围
            # 重试，而不是被当作 TOOL_ERROR 反复重试同一份输入。
            logger.warning("[registry] Tool '%s' timed out after %.0fs", name, timeout)
            return std_error_response(
                f"工具 {name} 执行超时（>{timeout:.0f}s），已放弃等待并回收执行槽位",
                code="TOOL_TIMEOUT",
                error_type="TimeoutError",
                correction_hint="工具耗时超过预算，请缩小数据范围或参数规模后重试。",
            )
        except ScientificError as e:
            # G02：科学失败的 typed 面必须穿透 dispatch —— 此前落入
            # ValueError 分支被扁平化为 VALIDATION_ERROR，scientific_code/
            # guidance/ref（H06 evidence）全部丢失，LLM/最终制品无法对账
            # 科学拒绝原因。错误信封 additive 扩展（scientific_code 等
            # 只增不改既有键语义）。
            resp = std_error_response(
                str(e),
                code=e.scientific_code,
                error_type=type(e).__name__,
                correction_hint=getattr(e, "correction_hint", "") or "",
            )
            sci = e.to_dict()
            for key in ("guidance", "ref"):
                if sci.get(key):
                    resp[f"scientific_{key}"] = sci[key]
            resp["scientific_detail"] = sci.get("detail", str(e))[:400]
            return resp
        except ValueError as e:
            return std_error_response(
                str(e),
                code="VALIDATION_ERROR",
                error_type="ValueError",
                correction_hint=f"Error: {str(e)} Please check the tool parameters and try again."
            )
        except TypeError as e:
            # audit #828: 显式 parameters 注册的工具多传参数时以裸 TypeError
            # 落入 TOOL_ERROR —— 归类为参数校验错误并给出自愈提示。
            # audit #846: 仅参数绑定形态的 TypeError（unexpected keyword /
            # missing required / positional argument）走校验分类；工具体运行
            # 中的 TypeError 仍按 TOOL_ERROR 处理，否则 LLM 会被误导去删参数。
            _msg = str(e)
            _binding_error = any(
                marker in _msg
                for marker in (
                    "unexpected keyword argument",
                    "missing a required argument",
                    "missing 1 required",
                    "positional argument",
                    "too many positional arguments",
                )
            )
            if _binding_error:
                return std_error_response(
                    _msg,
                    code="VALIDATION_ERROR",
                    error_type="TypeError",
                    correction_hint=(
                        f"Argument mismatch: {e}. Check the tool's documented "
                        "parameters and retry with exactly those."
                    ),
                )
            logger.exception(f"Tool execution failed with TypeError: {name}")
            return std_error_response(
                _msg,
                code="TOOL_ERROR",
                error_type="TypeError",
                correction_hint=(
                    "An unexpected error occurred during tool execution. "
                    "Please review the error message and parameters."
                ),
            )
        except KeyError as e:
            return std_error_response(
                str(e),
                code="NOT_FOUND",
                error_type="KeyError",
                correction_hint=f"Error: Key {str(e)} not found. Please check the tool parameters and the layer attributes."
            )
        except FileNotFoundError as e:
            return std_error_response(
                str(e),
                code="NOT_FOUND",
                error_type="FileNotFoundError",
                correction_hint=f"Error: File {str(e)} not found. Please ensure the path is correct."
            )
        except OperationCancelled:
            # ADR-0052：用户取消不是「工具坏了」。这里必须上抛，否则通用兜底会把它
            # 变成一个 TOOL_ERROR 结果 —— 工具管道的取消分支永远不会触发，LLM 会
            # 收到「工具执行异常」而不是「已被用户取消」，且取消有可能被当作可重试
            # 的失败对待。
            raise
        except Exception as e:
            logger.exception(f"Tool execution failed: {name}")
            return std_error_response(
                _redact_error_text_for_llm(str(e)),
                code="TOOL_ERROR",
                error_type=type(e).__name__,
                correction_hint="An unexpected error occurred during tool execution. Please review the error message and parameters."
            )

    async def _execute_tool(self, name: str, policy: ToolExecutionPolicy,
                            tool_func: Callable, arguments: dict) -> Any:
        """按执行策略运行工具函数（不含校验/解引用等前置步骤）。

        #374:async def 工具在 THREAD/CELERY 策略下也必须 await。to_thread 只能
        同步执行——把 coroutine 当普通对象调用会原样返回未 await 的
        coroutine，dispatch 结果无法 JSON 序列化。注册期已把 async+THREAD/
        CELERY 自动路由到 ASYNC；此处再按函数类型兜底，策略元数据与函数
        实现不符（旧数据/直接改 _metadata）时仍正确执行。
        """
        # P3 perf：协程标注复用 dispatch 侧注册缓存（缺失时兜底探测）。
        _shape = self._call_shapes.get(name)
        is_coroutine = (
            _shape[2] if _shape is not None
            else inspect.iscoroutinefunction(tool_func)
        )
        if policy == ToolExecutionPolicy.INLINE:
            # 超轻量工具 (<5ms)：直接在当前 Task 执行，不占用线程池信号量
            if is_coroutine:
                return await tool_func(**arguments)
            return tool_func(**arguments)
        if policy == ToolExecutionPolicy.ASYNC and is_coroutine:
            # 纯非阻塞 async I/O：直接 await
            return await tool_func(**arguments)
        if is_coroutine:
            # THREAD/CELERY × async def：绕过线程路径直接 await（见注释头）
            return await tool_func(**arguments)
        if policy == ToolExecutionPolicy.CELERY:
            isolated = await self._execute_sync_via_celery(name, arguments)
            if isolated is not _CELERY_FALLBACK:
                return isolated
        return await self._execute_sync_in_thread(tool_func, arguments)

    async def _execute_sync_via_celery(self, name: str, arguments: dict) -> Any:
        """CELERY 策略：broker 在场时进程外执行；否则标记回落 THREAD。

        Worker 侧直接调已注册函数，不再走 dispatch，避免递归投递。
        """
        from app.core.config import settings as _settings

        require = os.environ.get("GIS_CELERY_REQUIRED", "").strip().lower() in (
            "1", "true", "yes",
        )
        if not _settings.USE_REDIS:
            if require:
                raise RuntimeError(
                    f"tool {name} requires Celery (GIS_CELERY_REQUIRED) but USE_REDIS is false"
                )
            logger.debug("[registry] CELERY policy for %s without broker — THREAD", name)
            return _CELERY_FALLBACK
        task = None
        try:
            from app.services.spatial_tasks import run_sync_tool_isolated

            timeout = 300.0
            meta = self._metadata.get(name) or {}
            if meta.get("timeout"):
                timeout = float(meta["timeout"])
            from app.services.jobs.celery_origin import origin_headers

            task = run_sync_tool_isolated.apply_async(
                kwargs={"tool_name": name, "arguments": arguments},
                headers=origin_headers(),
            )
        except Exception as exc:
            # 未投递成功（broker 不可达/连接被拒）——worker 侧不可能有副作用，
            # 此时回落 THREAD 是安全的（require 模式下如实失败）。
            if require:
                raise
            logger.warning(
                "[registry] CELERY submit failed for %s (%s); THREAD fallback",
                name, type(exc).__name__,
            )
            return _CELERY_FALLBACK
        try:
            return await asyncio.to_thread(task.get, timeout=timeout)
        except (Exception, asyncio.CancelledError) as exc:
            # 投递成功后的任何失败（task.get 超时、结果后端抖动、worker 失联），
            # 以及外层 asyncio.timeout/调用方取消注入的 CancelledError（#2149：
            # 外层 timeout 与 task.get 共用预算但起点更早，会先注入
            # CancelledError；`except Exception` 捕不到 BaseException 系的它，
            # 导致已投递任务永不 revoke）——任务可能仍在 worker 上执行
            # （acks_late）。绝不能回落 THREAD 原地重算 —— 同一工具并发双跑、
            # 写型副作用重复、API 进程内存被本应隔离的重计算击穿（恰是
            # #1388 想解决的问题）。revoke 并诚实失败（与 spatial.py
            # heatmap 的 Celery 纪律同口径）。CancelledError 捕获后必须
            # 重抛，不吞掉取消语义。
            if task is not None:
                try:
                    task.revoke(terminate=True)
                except Exception as revoke_exc:  # noqa: BLE001 — revoke 尽力而为
                    logger.warning(
                        "[registry] revoke failed for task %s: %s",
                        getattr(task, "id", None), revoke_exc,
                    )
            if isinstance(exc, asyncio.CancelledError):
                raise
            logger.error(
                "[registry] CELERY execution failed for %s (%s: %s) — no THREAD fallback",
                name, type(exc).__name__, exc,
            )
            raise RuntimeError(
                f"tool {name} via Celery failed "
                f"({type(exc).__name__}: {exc})"
            ) from exc

    async def _execute_sync_in_thread(self, tool_func: Callable, arguments: dict) -> Any:
        """在隔离线程池中安全运行同步工具，并完整传递 cache_hit_var ContextVar。

        取消/超时语义（#406）：asyncio.to_thread 的 worker 线程无法被终止——
        调用方被取消或超时后线程仍会跑完。若在 await 处归还信号量，槽位就
        不再反映真实线程占用：一批挂死的工具会在 _TOOL_THREAD_LIMIT 之外
        继续累积线程，默认 executor 同时服务 Pi reader 与 context assembly，
        跨子系统互相拖累。因此槽位绑定到线程真实结束（done 回调归还），
        shield 防止取消把 CancelledError 注入 to_thread 任务本身；放弃等待
        的调用计入 _tool_thread_leaked_count（诊断/测试断言用）。
        """
        from app.lib.tool_cache import cache_hit_var

        def _run_sync_with_cache_var():
            res = tool_func(**arguments)
            return res, cache_hit_var.get()

        semaphore = _get_tool_thread_semaphore()
        await semaphore.acquire()
        try:
            thread_task = asyncio.create_task(asyncio.to_thread(_run_sync_with_cache_var))
        except BaseException:
            semaphore.release()
            raise
        # 槽位在线程真实结束时归还（回调在事件循环中执行）
        thread_task.add_done_callback(lambda _t: semaphore.release())
        try:
            result, thread_cache_hit = await asyncio.shield(thread_task)
        except asyncio.CancelledError:
            global _tool_thread_leaked_count
            _tool_thread_leaked_count += 1
            raise
        cache_hit_var.set(thread_cache_hit)
        return result

    async def _resolve_references(
        self, session_id: str, arguments: Any,
        skip_keys: Optional[set[str]] = None,
        oversized_hint: bool = False,
        cursor_sink: Optional[dict] = None,
        cursor_track_keys: Optional[set[str]] = None,
    ) -> Any:
        """递归解析参数中的数据引用 ref:xxx 或 别名（批量版）。

        原先每个字符串参数都 await 一次 resolve_alias —— 一次 Redis HGET
        round-trip；N 个字符串参数 = N 次串行 RTT。现在先收集全部字符串
        叶节点，用一次 resolve_aliases（单个 HMGET）批量判定别名，再递归
        替换，每次 dispatch 固定 1 次 RTT。

        audit #824: 大内联 GeoJSON 参数（20k 要素 ≈ 10 万字符串叶）曾把全
        部叶子（含重复的 "Feature"/"Point"）塞进一条 HMGET 并整树重建。
        现在：(a) 字符串叶去重后再查别名；(b) oversized 载荷或去重后仍超
        ``_ALIAS_LOOKUP_MAX_DISTINCT`` 时降级为仅解析显式 ``ref:`` 前缀
        （内联载荷里的普通字符串是数据不是别名）；(c) 重建按恒等短路 ——
        子树无任何解析命中时原样返回原节点，不再 O(tree) 拷贝。
        """
        if skip_keys is None:
            skip_keys = set()

        if not session_id:
            return arguments

        # 有序去重（dict.fromkeys 保持首次出现顺序）—— 批查的字段序确定，
        # 与旧 list 收集的行为契约一致（test_ref_resolution_batching 锁定）。
        ordered: dict[str, None] = {}
        if isinstance(arguments, str):
            ordered[arguments] = None
        elif isinstance(arguments, (dict, list)):
            if oversized_hint:
                # audit #824: an oversized payload needs NO alias walk at all —
                # _resolve below only attempts explicit ``ref:`` cursors, so
                # the 100k-leaf collection pass is skipped entirely.
                # audit #848: depth-1 direct argument values still get alias
                # resolution (O(#args)) — the practical mixed case is a big
                # inline payload plus one alias/ref-like scalar argument.
                for v in (
                    arguments.values() if isinstance(arguments, dict) else arguments
                ):
                    if isinstance(v, str):
                        ordered[v] = None
                if len(ordered) > 64:
                    ordered = {}  # degenerate arg lists stay cheap
            else:
                def _collect(node) -> None:
                    if isinstance(node, str):
                        ordered[node] = None
                    elif isinstance(node, dict):
                        for k, v in node.items():
                            if k in skip_keys:
                                continue
                            _collect(v)
                    elif isinstance(node, list):
                        for v in node:
                            _collect(v)

                _collect(arguments)
        else:
            return arguments
        distinct_strings = ordered.keys()

        # audit #824: alias lookup degradation — an oversized inline payload's
        # strings are data, not references. Resolve explicit ref: cursors only.
        # audit #848: oversized 载荷仍解析 depth-1 直接参数的别名（上方收集）。
        aliases: dict[str, str] = {}
        if len(distinct_strings) <= _ALIAS_LOOKUP_MAX_DISTINCT:
            aliases = await session_data_manager.resolve_aliases(
                session_id, list(distinct_strings)
            )
        elif not oversized_hint:
            logger.debug(
                "_resolve_references: %d distinct strings exceed the alias "
                "lookup cap (%d) — resolving explicit ref: cursors only "
                "(audit #824)",
                len(distinct_strings), _ALIAS_LOOKUP_MAX_DISTINCT,
            )

        async def _resolve(node):
            if isinstance(node, str):
                # /review P3-5: "is this a ref or a known alias?" — when the
                # batch lookup returns something different from the input, the
                # input was a registered alias for this session.
                _resolved = aliases.get(node, node)
                if node.startswith("ref:") or _resolved != node:
                    # P-1（#874）：解引用热路径走共享只读读取（进程内 payload
                    # 缓存 / 存储对象本体），链式分析 turn 内同 ref 不再重复
                    # 全量 GET + json.loads。只读约定：工具不得就地改 payload。
                    data = await session_data_manager.get_shared(session_id, node)
                    if data is not None:
                        # V3 data foundation：血缘证据捕获 —— 记录本次调用
                        # 参数级消费的规范 ref（别名归一）。增值旁路：无
                        # 捕获者时零开销（一次 contextvar.get）。
                        _lineage = _arg_lineage_refs.get()
                        if _lineage is not None:
                            _token = _resolved if str(_resolved).startswith("ref:") else node
                            if str(_token).startswith("ref:"):
                                _lineage.add(str(_token))
                        # PERF-F2: the dereferenced payload is OPAQUE — refs
                        # live in the ARGUMENTS, not inside stored data. The
                        # old code recursed into the whole payload (rebuilding
                        # a 100k-feature tree node-by-node on the event loop,
                        # ~1s) re-resolving strings that merely HAPPENED to
                        # match aliases. Return by reference.
                        return data

                    # 解引用失败：构造详细错误信息引导 AI 自愈
                    available_refs = await session_data_manager.list_refs(session_id)
                    from app.services.session_plan import public_data_refs
                    available_refs = public_data_refs(available_refs)
                    ref_info = "\n".join([f"- {rid} ({alias})" if alias else f"- {rid}" for rid, alias in available_refs.items()])
                    error_msg = f"无法找到引用数据或别名: '{node}'。"
                    if available_refs:
                        error_msg += f" 当前会话中可用的引用 ID 如下，请检查名称是否正确，并确保在同一次会话生命周期内使用:\n{ref_info}"
                    else:
                        error_msg += " 当前会话中没有任何可用的数据引用。可能是因为页面刷新导致后端会话重置，请通过查询工具重新获取数据。"

                    raise ValueError(error_msg)

                # 如果没找到且不是 ref: 格式，保持原样（可能是普通字符串参数）
                return node

            if isinstance(node, dict):
                changed = False
                new_args = {}
                for k, v in node.items():
                    if k in skip_keys:
                        new_args[k] = v
                    else:
                        r = await _resolve(v)
                        if r is not v:
                            changed = True
                            # Pi 兼容（V4）：跟踪键的字符串值被替换为载荷 →
                            # 记录原始 ref/别名游标（capture_ref_of 注入依据）。
                            if (
                                cursor_sink is not None
                                and cursor_track_keys
                                and k in cursor_track_keys
                                and isinstance(v, str)
                                and not isinstance(r, str)
                            ):
                                cursor_sink[k] = v
                        new_args[k] = r
                # audit #824: identity short-circuit — a subtree with no
                # resolution hits returns the ORIGINAL node (no O(tree) copy).
                return new_args if changed else node

            if isinstance(node, list):
                changed = False
                new_items = []
                for v in node:
                    r = await _resolve(v)
                    if r is not v:
                        changed = True
                    new_items.append(r)
                return new_items if changed else node

            return node

        return await _resolve(arguments)

    def list_tools(self) -> list[str]:
        return list(self._tools.keys())


def tool(registry: ToolRegistry, name: str, description: str,
         param_descriptions: Optional[dict[str, str]] = None,
         args_model: Optional[Type[BaseModel]] = None,
         tier: int = 1,
         domains: Optional[List[str]] = None,
         execution_policy: Optional[ToolExecutionPolicy | str] = None,
         timeout: Optional[float] = None,
         version: str = "1.0",
         contract_version: int = 1,
         cost: ToolCost = "light",
         **kwargs: Any):
    """装饰器：注册工具到 registry.

    tier / domains 见 ToolRegistry.register 文档。未提供时默认 tier=1 always-on。
    version / contract_version 提供稳定实现指纹（见 ToolRegistry.tool_version）。
    cost (#996): 成本先验 light/medium/heavy，默认 light（见 ToolCost）。
    """
    def decorator(func: Callable):
        registry.register(
            name, description, func,
            param_descriptions=param_descriptions,
            args_model=args_model,
            tier=tier,
            domains=domains,
            execution_policy=execution_policy,
            timeout=timeout,
            version=version,
            contract_version=contract_version,
            cost=cost,
            **kwargs,
        )
        return func
    return decorator
