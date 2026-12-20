"""JSON 字节量估算器（E-3 / #894 分层收口：私有成员公有化）。

`_estimate_json_bytes` / `_ESTIMATE_*` / `_arg_size_hint_var` 原先定义在
app/tools/registry.py 的私有命名空间，被 app/lib/tool_cache.py 跨模块消费
——私有成员被外部消费即成事实公共契约，registry 内部重构会无告警破坏
cache 的 oversized 门。上移到 lib（叶子层），registry 与 tool_cache 共同
依赖（依赖方向 tools→lib 正确）。实现原样搬移，公有命名不带下划线。
"""
from __future__ import annotations

import contextvars
from itertools import islice
from typing import Any, Callable

ESTIMATE_MAX_NODES = 20_000
ESTIMATE_SIZE_LIMIT = 262_144  # 256 KB — the cache/validation gate threshold
# Sibling extrapolation (see estimate_json_bytes): containers up to this many
# entries share the budget fairly and are walked in full; wider ones sample
# until the budget is spent, then probe this many evenly spaced unsampled
# siblings for their structural weight and spread the sampled byte rate over
# the rest in proportion to it.
ESTIMATE_SMALL = 32
ESTIMATE_WEIGHT_PROBES = 64
ESTIMATE_FULL_PROBES = 256  # unsampled siblings below this are all probed
_QUICK_VISITS = 64  # sub-containers visited per structural-weight probe
#: 深度上限：与 estimate_json_bytes 的 ``_depth > 12`` 对齐。_visits 只限宽
#: （每层子容器数），单子链（2000 层 ``[[[…]]]``）每层只减 1，限不住深度 ——
#: 没有这道上限，深嵌套参数会让 _quick_weight 递归到解释器上限（RecursionError），
#: make_cache_key 对深参数的「跳过缓存」契约就变成抛错（b24eeebb9 引入的回归）。
_QUICK_MAX_DEPTH = 12
_CONTAINER_TYPES = (dict, list, tuple)
_NESTED_TYPES = (dict, list, tuple, str)

# ContextVar to share the single args-size probe between registry and the
# cached_tool wrapper (tool_cache.make_cache_key), so the same large args
# dict is not walked 2-3 times per dispatch. Set in dispatch(), read in
# make_cache_key(); fallback to a fresh walk when not set.
arg_size_hint_var: contextvars.ContextVar[tuple[int, bool] | None] = (
    contextvars.ContextVar("arg_size_hint", default=None)
)


def _quick_weight(obj: Any, _visits: list[int] | None = None, _depth: int = 0) -> float:
    """Structural byte estimate of ``obj`` from lengths alone (no full walk).

    Two uses — the weight that spreads a sampled byte rate over unsampled
    siblings, and the fallback for nodes the budget no longer reaches — so it
    only has to track *relative* size: vertex counts for coordinate arrays
    (GeoJSON size is dominated by the deepest numeric lists), code points for
    strings. Scalar lists cost O(1); deeper nesting is summed over its
    sub-containers while ``_QUICK_VISITS`` lasts (that is where geometry is
    skewed — an exterior ring against its holes), then eight evenly spaced
    subs stand in for the rest, so a probe stays bounded whatever the depth.
    Recursion is additionally capped at ``_QUICK_MAX_DEPTH`` so pathological
    nesting cannot blow the interpreter stack.
    """
    if _visits is None:
        _visits = [_QUICK_VISITS]
    if _depth >= _QUICK_MAX_DEPTH:
        # 超深：按标量长度估，不再递归（深嵌套的精确权重对「相对大小」无意义）。
        return float(_scalar_bytes(obj))
    kind = obj.__class__
    if kind is str:
        return len(obj) + 2
    if kind is list or kind is tuple or isinstance(obj, (list, tuple)):
        n = len(obj)
        if n == 0:
            return 2
        seps = n + 1  # brackets + commas
        first = obj[0]
        first_kind = first.__class__
        if first_kind is float or first_kind is int:
            return seps + n * 8
        if not isinstance(first, _NESTED_TYPES):
            return seps + n * 6  # bool / null / mixed scalars
        if _is_scalar_list(first):
            # A ring of positions: every position prices like the first.
            return seps + n * _quick_weight(first, _visits, _depth + 1)
        if _visits[0] <= 0 or n > _visits[0]:
            # Too wide (or the visit budget is spent): a few evenly spaced subs
            # stand for all of them.
            probes = [first] if n < 8 else [obj[i * n // 8] for i in range(8)]
            _visits[0] -= len(probes)
            return seps + sum(_quick_weight(sub, _visits, _depth + 1) for sub in probes) * (n / len(probes))
        _visits[0] -= n
        return seps + sum(_quick_weight(sub, _visits, _depth + 1) for sub in obj)
    if isinstance(obj, dict):
        if not obj:
            return 2
        peek = list(islice(obj.items(), max(1, min(_QUICK_VISITS, _visits[0]))))
        _visits[0] -= len(peek)
        total = sum(len(str(k)) + 4 + _quick_weight(v, _visits, _depth + 1) for k, v in peek)
        return 2 + total * (len(obj) / len(peek))
    return float(_scalar_bytes(obj))


def _is_scalar_list(obj: Any) -> bool:
    return (
        isinstance(obj, (list, tuple))
        and len(obj) > 0
        and obj[0].__class__ in (float, int)
    )


def _scalar_bytes(obj: Any) -> int:
    if obj is None:
        return 4
    if obj is True:
        return 4
    if obj is False:
        return 5
    if isinstance(obj, (int, float)):
        return len(str(obj))
    # Fallback: stringify (rare; non-JSON-native types default-str in dumps).
    try:
        return len(str(obj))
    except Exception:
        return 32


def estimate_json_bytes(
    obj: Any, _depth: int = 0, _budget: list[int] | None = None
) -> int:
    """Cheap structural estimate of the JSON byte length of ``obj``.

    PERF-01: ``json.dumps`` of a large tool result (e.g. a 10k-feature
    GeoJSON FeatureCollection) just to record a byte metric duplicates the
    serialization the dispatch path already performs. This walker estimates
    the serialized size without materializing the full string — accurate to
    within a few percent for typical JSON and bounded by ``_depth`` to avoid
    pathological cycles.

    #677: additionally bounded by a total node budget (default
    ``ESTIMATE_MAX_NODES``). When the budget is exhausted the walker stops
    visiting new nodes, so a 100k-feature payload costs O(budget) rather than
    O(features). If the caller passes an explicit ``_budget`` list,
    ``_budget[0] <= 0`` after the call indicates the result is an
    approximation (budget hit). What happens to the unvisited part:

    - small containers (≤ ``ESTIMATE_SMALL`` entries) are still walked in
      full, the budget shared fairly between their container entries, so a
      short sibling list is never estimated from one starved sample;
    - wide containers extrapolate the unsampled siblings weight-proportionally
      (``_quick_weight``), never as a flat average — geometry is skewed (a
      merged buffer's big part holds nearly all vertices) and a flat average
      re-applied at every nesting level turned a 2 MB school buffer into a
      63 MB estimate (visual-loop QA Case 4 r6): it tripped the 50 MB session
      artifact cap and fed the same figure to the store's LRU byte accounting;
    - a node the budget no longer reaches falls back to ``_quick_weight``.
    """
    if _budget is None:
        _budget = [ESTIMATE_MAX_NODES]
    if _budget[0] <= 0:
        return int(_quick_weight(obj))
    _budget[0] -= 1
    kind = obj.__class__
    if kind is float or kind is int:
        return len(str(obj))
    if kind is str:
        # +2 for the quotes; escape overhead is minor for typical strings.
        return len(obj) + 2
    if _depth > 12:
        return int(_quick_weight(obj))  # deep nested: lengths only
    if kind is dict or isinstance(obj, dict):
        n = len(obj)
        if n > ESTIMATE_SMALL:
            return _sampled(list(obj.items()), _depth, _budget, keyed=True)
        # {"k":v,...} → 2 braces + per-entry overhead (4: `","` and `:`).
        total = 2 + max(n - 1, 0)
        containers = sum(1 for v in obj.values() if isinstance(v, _CONTAINER_TYPES))
        for k, v in obj.items():
            head = len(str(k)) + 4
            if isinstance(v, _CONTAINER_TYPES):
                share, child = _share(_budget, containers)
                containers -= 1
                total += head + estimate_json_bytes(v, _depth + 1, child)
                _budget[0] -= share - child[0]
            else:
                # 标量叶子内联（PERF #2462 后 CI 余量收紧）：等价于
                # estimate_json_bytes(v) 的标量分支（预算仅在被访问且 >0 时
                # -1 —— 与入口早退分支一致；估计值逐字节相同），只省掉每次
                # 递归调用的帧开销 —— dispatch 闸门热路径每要素 6 个标量叶子，
                # 采样阶段占 walker 全部耗时的大头。
                if _budget[0] > 0:
                    _budget[0] -= 1
                vk = v.__class__
                if vk is str:
                    total += head + len(v) + 2
                elif vk is float or vk is int:
                    total += head + len(str(v))
                else:
                    total += head + _scalar_bytes(v)
        return total
    if kind is list or kind is tuple or isinstance(obj, (list, tuple)):
        n = len(obj)
        if n > ESTIMATE_SMALL:
            return _sampled(obj, _depth, _budget, keyed=False)
        total = 2 + max(n - 1, 0)
        containers = 0
        for item in obj:
            if isinstance(item, _CONTAINER_TYPES):
                containers += 1
        for item in obj:
            if isinstance(item, _CONTAINER_TYPES):
                share, child = _share(_budget, containers)
                containers -= 1
                total += estimate_json_bytes(item, _depth + 1, child)
                _budget[0] -= share - child[0]
            else:
                # 标量叶子内联（同 dict 分支：预算仅在被访问且 >0 时 -1，
                # 估计值不变）。
                if _budget[0] > 0:
                    _budget[0] -= 1
                ik = item.__class__
                if ik is str:
                    total += len(item) + 2
                elif ik is float or ik is int:
                    total += len(str(item))
                else:
                    total += _scalar_bytes(item)
        return total
    return _scalar_bytes(obj)


def _share(_budget: list[int], containers: int) -> tuple[int, list[int]]:
    """A container entry's slice of the remaining budget (``budget / containers``).

    The subtree spends from its own slice; whatever it leaves unused stays
    with the caller, so a 2-feature FeatureCollection samples both features
    instead of letting the first one starve the second.
    """
    share = _budget[0] // containers if containers > 0 else 0
    return share, [share]


def _sampled(entries: list, _depth: int, _budget: list[int], *, keyed: bool) -> int:
    """Sample entries while the budget lasts, then extrapolate by weight."""
    n = len(entries)
    cost = 0
    sampled = 0
    for entry in entries:
        if _budget[0] <= 0:
            break
        if keyed:
            cost += len(str(entry[0])) + 4 + estimate_json_bytes(entry[1], _depth + 1, _budget)
        else:
            cost += estimate_json_bytes(entry, _depth + 1, _budget)
        sampled += 1
    total = 2 + cost + max(sampled - 1, 0)
    remaining = n - sampled
    if remaining <= 0:
        return total
    sampled_weight = _probe_weight(entries[:sampled], 0, _entry_weight, keyed)
    if sampled_weight > 0:
        total += cost / sampled_weight * _probe_weight(entries, sampled, _entry_weight, keyed) + remaining
    elif sampled > 0:
        total += cost / sampled * remaining + remaining
    else:
        # 宽容器以 budget==1 进入（自减后 0）→ 一条都没采样，cost/sampled 会
        # 除零（HEAD 上即存在的潜在崩溃，等价性语料实证）。无字节率可推 ——
        # 结构权重直接充当未采样部分的字节贡献（_quick_weight 的兜底语义），
        # 与兄弟分支一样补 ``+ remaining`` 分隔符余量（review P3-1）。
        total += _probe_weight(entries, 0, _entry_weight, keyed) + remaining
    return int(total)


def _entry_weight(entry: Any, keyed: bool) -> float:
    if keyed:
        return len(str(entry[0])) + 4 + _quick_weight(entry[1])
    return _quick_weight(entry)


def _probe_weight(
    seq: Any, start: int, weight_of: Callable[[Any, bool], float], keyed: bool = False
) -> float:
    """Total weight of ``seq[start:]``.

    Every sibling is probed up to ``ESTIMATE_FULL_PROBES``; wider ranges take
    evenly spaced probes — always including the first unsampled and the last
    sibling, where a summary entry or a dominant part tends to sit — and
    scale their mean, so the pass stays bounded whatever the width. A single
    outlier outside the probe grid can still be missed or amplified; the
    store's exact confirmation keeps that from rejecting a result.
    """
    remaining = len(seq) - start
    if remaining <= 0:
        return 0.0
    if remaining <= ESTIMATE_FULL_PROBES:
        return float(sum(weight_of(item, keyed) for item in seq[start:]))
    last = len(seq) - 1
    indices = sorted(
        {start, last}
        | {start + i * remaining // ESTIMATE_WEIGHT_PROBES for i in range(ESTIMATE_WEIGHT_PROBES)}
    )
    return sum(weight_of(seq[i], keyed) for i in indices) / len(indices) * remaining


# audit #824: 别名批量查表的去重后字段上限 —— 超限（或 oversized 载荷）降级为
# 仅解析显式 ref: 前缀，避免把内联大 GeoJSON 的海量字符串叶塞进一条 HMGET。
