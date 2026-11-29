"""查询计划与精确执行（WP2）—— session ref FeatureCollection 上的复合谓词扫描。

执行形态（诚实披露，不冒充索引/下推）：
- 源是会话 ref 的 FeatureCollection（fabric 远程源经既有 materialization
  链物化后才进入本面 —— DECISIONS D3）。因此「计划」= 有界单遍扫描：
  bbox 预筛（保守超集）→ 属性 AST（``feature_pages.evaluate_where``
  同一真相）→ 精确空间谓词（:mod:`spatial_eval`，prepared geometry）。
- 每页扫描预算 ``PAGE_SCAN_BUDGET``（与 feature_pages WINDOW_SCAN_BUDGET
  同阶）：扫描停止点即下一页 cursor，稀疏命中只影响页密度不影响正确性；
  ``truncated`` 显式披露页密度被预算削减。
- 全量收集（materialize）走 ``collect_matches``，要素帽
  ``FULL_SCAN_FEATURE_LIMIT``（= TOTAL_EXACT_LIMIT）；更重必须由 durable
  job 承载（store 层保证），本模块不感知调用方。
- 证据：scanned / prefilter_rejected / where_rejected / spatial_rejected /
  invalid_geometry / matched 全计数；``total_matching`` 仅在可证时给出。
- 排序：order 复用 ``feature_pages.sorted_permutation``（缺失恒最后，
  v2 cursor 绑 order digest）。
- 反经线：bbox 预筛复用 ``_feature_intersects_bbox``（w>e 拆箱语义一致）；
  精确空间按平面 lon/lat（编译面已披露）。
"""
from __future__ import annotations

import base64
import json
from typing import Any, Dict, List, Optional, Tuple

from app.services.feature_pages import (
    ORDER_SCAN_LIMIT,
    TOTAL_EXACT_LIMIT,
    FeaturePageError,
    _feature_intersects_bbox,
    evaluate_where,
    order_digest,
    project_feature,
    resolve_feature_stable_id,
    sorted_permutation_cached,
)
from app.services.spatial_query_views.contract import ResolvedQuery, fingerprint_of
from app.services.spatial_query_views.errors import QueryViewError
from app.services.spatial_query_views.spatial_eval import (
    INVALID_GEOMETRY,
    MATCHED,
    NOT_MATCHED,
    PreparedSpatial,
    build_prepared,
    feature_verdict,
    prefilter_envelope,
)

#: 每页扫描预算（要素数）—— 精确几何比纯属性贵一个量级，同阶预算。
PAGE_SCAN_BUDGET = 10_000

#: 全量收集要素上限（对齐 TOTAL_EXACT_LIMIT；超出 typed over_budget）。
FULL_SCAN_FEATURE_LIMIT = TOTAL_EXACT_LIMIT

#: page 一次返回的默认/最大页大小（与 layer_browse Agent 读面一致）。
DEFAULT_PAGE_LIMIT = 20
MAX_PAGE_LIMIT = 200

_CURSOR_VERSION = 1
_CURSOR_VERSION_ORDERED = 2


class ExecutionResult:
    """扫描结果 + 有界证据（绝不携带全量几何出模块 —— 调用方决定投影）。"""

    __slots__ = ("features", "evidence", "next_cursor")

    def __init__(
        self,
        features: List[Any],
        evidence: Dict[str, Any],
        next_cursor: Optional[str] = None,
    ) -> None:
        self.features = features
        self.evidence = evidence
        self.next_cursor = next_cursor

    def to_page(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "features": self.features,
            "evidence": self.evidence,
        }
        if self.next_cursor is not None:
            out["next_cursor"] = self.next_cursor
        return out


# ─── 计划（explain） ────────────────────────────────────────────────────────


def explain_plan(resolved: ResolvedQuery, feature_count: Optional[int] = None) -> Dict[str, Any]:
    """有界计划回执：执行形态、预筛、预算、预计成本档（不执行）。"""
    steps: List[Dict[str, Any]] = []
    if resolved.spatial is not None:
        prepared = build_prepared(resolved.spatial)
        envelope = prefilter_envelope(prepared)
        steps.append({
            "step": 1,
            "op": "bbox_prefilter",
            "envelope_wsen": list(envelope) if envelope else None,
            "semantics": "保守超集粗筛（包络相交），绝不漏",
        })
        steps.append({
            "step": 2,
            "op": f"exact_spatial:{resolved.spatial['kind']}",
            "crs": ("EPSG:4326 planar lon/lat" if resolved.spatial["kind"] != "distance_within"
                    else f"UTM {prepared.epsg} planar meters"),
            "distance_m": resolved.spatial.get("distance_m"),
        })
    if resolved.where is not None:
        steps.append({
            "step": 3,
            "op": "attribute_ast",
            "engine": "feature_pages.evaluate_where（同 REST /layers/data 真相）",
        })
    cost_class = "bounded_scan"
    if feature_count is not None and feature_count > PAGE_SCAN_BUDGET:
        cost_class = "paged_scan"
    return {
        "fingerprint": resolved.fingerprint,
        "execution": "in_process_scan(session FeatureCollection)",
        "pushdown": "none（源为会话 FC；fabric 远程源请先经既有物化链落 ref）",
        "steps": steps,
        "budgets": {
            "page_scan": PAGE_SCAN_BUDGET,
            "full_scan_feature_limit": FULL_SCAN_FEATURE_LIMIT,
        },
        "feature_count": feature_count,
        "cost_class": cost_class,
        "warnings": list(resolved.warnings),
    }


# ─── 扫描内核 ───────────────────────────────────────────────────────────────


class _Scanner:
    """编译谓词一次、逐要素判定（页面/全量共用同一内核）。"""

    __slots__ = ("prepared", "envelope", "where", "prefilter_bypassed")

    def __init__(self, resolved: ResolvedQuery) -> None:
        self.prepared: Optional[PreparedSpatial] = (
            build_prepared(resolved.spatial) if resolved.spatial is not None else None)
        self.envelope = (
            prefilter_envelope(self.prepared) if self.prepared is not None else None)
        # 反经线守卫（R1 P1）：包络不可保守构造 → 预筛旁路（全量精确判定），
        # 证据面显式披露，绝不冒充 exact。
        self.prefilter_bypassed = (
            self.prepared is not None and self.envelope is None)
        self.where = resolved.where

    def explain(self, feature: Any) -> Tuple[str, str]:
        """→ (verdict, reason)；verdict ∈ MATCHED/NOT_MATCHED/INVALID_GEOMETRY。

        reason 单遍归因：prefilter / where / spatial（预筛在先，归属按
        首个拒绝段 —— 预筛保守超集，被预筛拒绝的要素必然 also 被精确
        谓词拒绝，不产生假阴性）。带空间谓词时，**缺几何/null 几何属
        invalid_geometry**（不参与预筛归因 —— 诚实计数优先于预筛开销）。"""
        if self.prepared is not None:
            geom = feature.get("geometry") if isinstance(feature, dict) else None
            if not isinstance(geom, dict) or "coordinates" not in geom:
                # 无几何/null 几何/无坐标：invalid（R1 P3 归因修正 ——
                # 不落进 prefilter_rejected 的保守超集语义）。
                return INVALID_GEOMETRY, "invalid_geometry"
        if self.envelope is not None and not _feature_intersects_bbox(feature, self.envelope):
            return NOT_MATCHED, "prefilter"
        if self.where is not None and not evaluate_where(self.where, feature):
            return NOT_MATCHED, "where"
        if self.prepared is not None:
            verdict = feature_verdict(feature, self.prepared)
            return (verdict, "spatial" if verdict == NOT_MATCHED else verdict.lower())
        return MATCHED, "no_predicate"

    def verdict(self, feature: Any) -> str:
        return self.explain(feature)[0]


def _extract_features(fc: Any) -> List[Any]:
    features = fc.get("features") if isinstance(fc, dict) else None
    if not isinstance(features, list):
        raise QueryViewError("unsupported", "源 ref 不是 FeatureCollection")
    return features


def page_matches(
    fc: Any,
    resolved: ResolvedQuery,
    *,
    limit: int = DEFAULT_PAGE_LIMIT,
    cursor: Optional[str] = None,
    cache_key: Optional[Tuple[str, str]] = None,
) -> ExecutionResult:
    """稳定序（自然序或排序序）分页收集匹配要素（有界扫描，不漏）。

    cursor 语义与 feature_pages 同族：v1 自然序 / v2 排序序（绑 order
    digest）；畸形 cursor typed ``bad_definition``。
    """
    if limit < 1 or limit > MAX_PAGE_LIMIT:
        raise QueryViewError(
            "bad_definition", f"limit 需 1-{MAX_PAGE_LIMIT}", limit=limit)
    features = _extract_features(fc)
    n = len(features)
    order_tuple: Optional[Tuple[str, int]] = None
    if resolved.order:
        if n > ORDER_SCAN_LIMIT:
            raise QueryViewError(
                "over_budget",
                f"order 不支持 feature_count > {ORDER_SCAN_LIMIT}（请用自然序）")
        from app.services.feature_pages import parse_order_param

        try:
            order_tuple = parse_order_param(resolved.order)
        except FeaturePageError as e:
            raise QueryViewError("bad_definition", f"order 非法: {e}") from e
    scanner = _Scanner(resolved)

    if order_tuple is not None:
        perm = sorted_permutation_cached(features, order_tuple, cache_key)
        position = _decode_cursor(cursor, order_tuple)
    else:
        position = _decode_cursor(cursor, None)

    out: List[Any] = []
    positional_ids = 0
    counts = {
        "scanned": 0,
        "prefilter_rejected": 0,
        "where_rejected": 0,
        "spatial_rejected": 0,
        "invalid_geometry": 0,
        "matched": 0,
    }
    i = position
    scan_cap = min(n, position + PAGE_SCAN_BUDGET)
    while i < scan_cap and len(out) < limit:
        idx = perm[i] if order_tuple is not None else i
        f = features[idx]
        i += 1
        counts["scanned"] += 1
        verdict, reason = scanner.explain(f)
        if verdict == MATCHED:
            counts["matched"] += 1
            pid: Optional[int] = None
            if resolve_feature_stable_id(f) is None:
                pid = idx + 1
                positional_ids += 1
            out.append(project_feature(f, resolved.fields, pid))
        elif verdict == INVALID_GEOMETRY:
            counts["invalid_geometry"] += 1
        else:
            counts[f"{reason}_rejected"] += 1
    has_more = i < n
    truncated = len(out) < limit and i >= scan_cap and i < n
    evidence: Dict[str, Any] = {
        "feature_count": n,
        "fingerprint": resolved.fingerprint,
        "scan_budget": PAGE_SCAN_BUDGET,
        "truncated": truncated,
        "positional_ids": positional_ids,
        "prefilter_bypassed": scanner.prefilter_bypassed,
        **counts,
    }
    if not has_more and not truncated:
        # 全扫描完成：matched 即精确总数（其中 invalid 已单列）。
        evidence["total_matching"] = counts["matched"]
        evidence["total_exact"] = True
    else:
        evidence["total_matching"] = None
        evidence["total_exact"] = False
    next_cursor = None
    if has_more:
        next_cursor = _encode_cursor(i, order_tuple)
    return ExecutionResult(out, evidence, next_cursor)


def collect_matches(
    fc: Any,
    resolved: ResolvedQuery,
    *,
    max_features: int = FULL_SCAN_FEATURE_LIMIT,
    cache_key: Optional[Tuple[str, str]] = None,
) -> ExecutionResult:
    """全量收集匹配要素（materialize 用；durable job 上下文调用）。

    超 ``max_features`` typed ``over_budget``（扫描到帽即停并计数）；
    order 时输出按排序序（缺失恒最后），否则自然序。
    """
    features = _extract_features(fc)
    n = len(features)
    if n > FULL_SCAN_FEATURE_LIMIT:
        raise QueryViewError(
            "over_budget",
            f"feature_count {n} 超出全量扫描上限 {FULL_SCAN_FEATURE_LIMIT}",
            feature_count=n)
    order_tuple: Optional[Tuple[str, int]] = None
    if resolved.order:
        if n > ORDER_SCAN_LIMIT:
            raise QueryViewError(
                "over_budget", f"order 不支持 feature_count > {ORDER_SCAN_LIMIT}")
        from app.services.feature_pages import parse_order_param

        try:
            order_tuple = parse_order_param(resolved.order)
        except FeaturePageError as e:
            raise QueryViewError("bad_definition", f"order 非法: {e}") from e
    scanner = _Scanner(resolved)
    indices = (
        sorted_permutation_cached(features, order_tuple, cache_key)
        if order_tuple is not None else range(n)
    )
    out: List[Any] = []
    positional_ids = 0
    counts = {
        "scanned": 0,
        "prefilter_rejected": 0,
        "where_rejected": 0,
        "spatial_rejected": 0,
        "invalid_geometry": 0,
        "matched": 0,
    }
    for idx in indices:
        f = features[idx]
        counts["scanned"] += 1
        verdict, reason = scanner.explain(f)
        if verdict == MATCHED:
            counts["matched"] += 1
            if len(out) >= max_features:
                raise QueryViewError(
                    "over_budget",
                    f"匹配数超出物化上限 {max_features}（请收窄谓词）",
                    matched_so_far=len(out), max_features=max_features)
            pid = None
            if resolve_feature_stable_id(f) is None:
                pid = idx + 1
                positional_ids += 1
            out.append(project_feature(f, resolved.fields, pid))
        elif verdict == INVALID_GEOMETRY:
            counts["invalid_geometry"] += 1
        else:
            counts[f"{reason}_rejected"] += 1
    evidence: Dict[str, Any] = {
        "feature_count": n,
        "fingerprint": resolved.fingerprint,
        "complete_scan": True,
        "total_matching": counts["matched"],
        "total_exact": True,
        "positional_ids": positional_ids,
        "prefilter_bypassed": scanner.prefilter_bypassed,
        **counts,
    }
    return ExecutionResult(out, evidence, None)


def count_matches(fc: Any, resolved: ResolvedQuery) -> Dict[str, Any]:
    """精确计数（不产出要素；n ≤ TOTAL_EXACT_LIMIT 才可证，否则诚实 None）。"""
    features = _extract_features(fc)
    n = len(features)
    if n > TOTAL_EXACT_LIMIT:
        return {"total_matching": None, "total_exact": False, "feature_count": n}
    scanner = _Scanner(resolved)
    matched = invalid = 0
    for f in features:
        verdict = scanner.verdict(f)
        if verdict == MATCHED:
            matched += 1
        elif verdict == INVALID_GEOMETRY:
            invalid += 1
    return {
        "total_matching": matched,
        "total_exact": True,
        "feature_count": n,
        "invalid_geometry": invalid,
        "prefilter_bypassed": scanner.prefilter_bypassed,
        "fingerprint": resolved.fingerprint,
    }


# ─── cursor（feature_pages 同族语义，独立词表避免跨模块混用） ────────────────


def _encode_cursor(index: int, order: Optional[Tuple[str, int]]) -> str:
    if order is None:
        raw = json.dumps({"v": _CURSOR_VERSION, "i": int(index)}, separators=(",", ":"))
    else:
        raw = json.dumps(
            {"v": _CURSOR_VERSION_ORDERED, "o": order_digest(order), "i": int(index)},
            separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode_cursor(token: Optional[str], order: Optional[Tuple[str, int]]) -> int:
    if token is None or token == "":
        return 0
    try:
        padded = token + "=" * (-len(token) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
        if not isinstance(payload, dict):
            raise QueryViewError("bad_definition", "cursor payload 必须是 object")
        version = payload.get("v")
        idx = payload["i"]
        if isinstance(idx, bool) or not isinstance(idx, int) or idx < 0:
            raise QueryViewError("bad_definition", "cursor index 必须是非负整数")
        if version == _CURSOR_VERSION and order is None:
            return idx
        if version == _CURSOR_VERSION_ORDERED and order is not None:
            if payload.get("o") != order_digest(order):
                raise QueryViewError("bad_definition", "cursor order 摘要不匹配（换序后请重新翻页）")
            return idx
        raise QueryViewError("bad_definition", f"cursor 版本/排序不匹配: {version!r}")
    except QueryViewError:
        raise
    except (ValueError, KeyError, TypeError) as e:
        raise QueryViewError(
            "bad_definition", f"cursor 畸形: {type(e).__name__}") from e


def digest_of_execution(canonical: Dict[str, Any]) -> str:
    """执行签名（调用方幂等键的组成件；canonical 已含谓词与源钉版）。"""
    return fingerprint_of(canonical)


__all__ = [
    "DEFAULT_PAGE_LIMIT",
    "FULL_SCAN_FEATURE_LIMIT",
    "MAX_PAGE_LIMIT",
    "PAGE_SCAN_BUDGET",
    "ExecutionResult",
    "collect_matches",
    "count_matches",
    "digest_of_execution",
    "explain_plan",
    "page_matches",
]
