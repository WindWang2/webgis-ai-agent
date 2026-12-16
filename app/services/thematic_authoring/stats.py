"""G33 同版本统计与分布预览（WP03）。

单一事实：统计总体 = 提交源（session ref 全量），**绝不**从当前视窗/可见
瓦片推断全域分位数。大数据采用有界步进采样并如实标注 approximate/样本量；
精确类计数与近似分布不得混称（``basis`` 分型披露）。

统一求值器 ``assign_class`` 与 MapLibre ``step`` 语义逐字一致（v ≥ 断点归
上类；首类吸收 −∞、末类吸收 +∞），地图/图例/类计数共享它，杜绝
「图例说一类、地图画另一类」。
"""
from __future__ import annotations

import json
import logging
import math
from collections import Counter, OrderedDict
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

#: 统计合同版本（缓存键组成部分；语义变化时递增使旧缓存全量失效）。
STATS_VERSION = 1

#: 扫描值上限（超过 → 步进采样 + approximate=True；资源纪律 §六）。
MAX_SCAN_VALUES = 250_000
#: 直方图 bin 上限（§六：64–128 → 取 96）。
MAX_HISTOGRAM_BINS = 96
#: 类别 top-N 上限（类别表分页由前端负责）。
MAX_CATEGORY_TOP = 60
#: distinct 扫描帽（超过即返回 None=未知，不伪造）。
MAX_DISTINCT_SCAN = 20_000

_INVALID_KINDS = ("bool", "string", "nan", "inf", "null", "missing")

#: 原始类型 → legend_spec 类别键的类型标记（paint match 类型化用）。
def key_kind_of(raw: Any) -> str:
    if isinstance(raw, bool):
        return "bool"
    if isinstance(raw, (int, float)):
        return "number"
    return "string"


def assign_class(value: float, breaks: Sequence[float]) -> int:
    """统一分类求值器：step 语义（``_graduated_to_step`` / MapLibre step）。

    类 i = [breaks[i], breaks[i+1])；阈值只有 breaks[1..n-1]（末断点是
    图例上界，**不是** step 阈值——``_graduated_to_step`` 的 stops 逐字
    如此）；类 0 吸收 (-∞, breaks[1])，类 n-1 吸收 [breaks[-2], +∞)。
    恰等于断点的值归**上**类。
    """
    cls = 0
    for b in breaks[1:-1]:
        if value >= b:
            cls += 1
        else:
            break
    return cls


def _classify_invalid(raw: Any) -> Optional[str]:
    """原始属性值 → 数值口径无效分型（None = 有效数值）。零是有效值。"""
    if raw is None:
        return "null"
    if isinstance(raw, bool):
        return "bool"
    if isinstance(raw, (int, float)):
        try:
            f = float(raw)
        except OverflowError:  # int 超出 float 上限（>1.8e308）→ 按 inf 分型
            return "inf"
        if math.isnan(f):
            return "nan"
        if math.isinf(f):
            return "inf"
        return None
    return "string"


@dataclass
class FieldScan:
    """一次有界扫描的结果（统计总体锚定 ref 的 content_revision）。"""

    field: str
    total_features: int
    scanned: int                     # 实际见到的数值属性值个数（采样前）
    approximated: bool               # True = 步进采样后的近似统计
    values: List[float]              # 有限数值样本（≤ MAX_SCAN_VALUES）
    invalid: Dict[str, int]          # 数值口径分型无效计数
    category_counts: Counter         # 规范化字符串键 → 计数（str/bool/数值）
    key_kinds: Dict[str, str]        # 文本键 → 主导原始类型（类型化 match 用）
    ambiguous_keys: List[str]        # 同一文本键来自混合类型的键（≤64，作者须消除歧义）
    distinct_capped: bool            # distinct 计数是否越过扫描帽

    @property
    def sample_size(self) -> int:
        return len(self.values)


def scan_field(features: Iterable[Any], field: str) -> FieldScan:
    """对 FeatureCollection 属性做一次有界扫描（数值 + 类别双口径）。

    - total_features 只数 dict 型要素（与 build_graduated_spec 同容错面）；
    - 数值超过 MAX_SCAN_VALUES → 均匀步进采样（确定性），``approximated=True``；
    - 类别键 = str(原始值)；NaN/Inf 不进类别口径（数值垃圾，非类别）。
      数值 1 与文本 "1" 的文本键相同但原始类型不同 → 记入 ambiguous_keys，
      作者计划必须显式消除歧义（拒绝或统一），不得偷偷合并后隐瞒。
    """
    total = 0
    raw_values: List[Any] = []
    invalid: Dict[str, int] = {k: 0 for k in _INVALID_KINDS}
    cat_counts: Counter = Counter()
    key_kinds: Dict[str, str] = {}
    key_kind_sets: Dict[str, set] = {}
    ambiguous: List[str] = []
    distinct_capped = False
    for f in features:
        if not isinstance(f, dict):
            continue
        total += 1
        props = f.get("properties") or {}
        present = isinstance(props, dict) and field in props
        raw = props.get(field) if present else None
        if not present:
            invalid["missing"] += 1
        elif raw is None:
            invalid["null"] += 1
        if present and raw is not None:
            num_kind = _classify_invalid(raw)
            if num_kind is not None:
                invalid[num_kind] += 1
            else:
                raw_values.append(float(raw))
            # 类别口径：NaN/Inf 排除（数值垃圾），其余非 null 值计入
            if num_kind not in ("nan", "inf"):
                key = str(raw)
                kind = key_kind_of(raw)
                if key in key_kind_sets:
                    cat_counts[key] += 1
                    if kind not in key_kind_sets[key]:
                        key_kind_sets[key].add(kind)
                        # 评审 P3-1：cap 5 → 64（作者拒绝面覆盖到实际类表规模；
                        # 仍受 MAX_DISTINCT_SCAN 扫描帽约束，回执有界）。
                        if key not in ambiguous and len(ambiguous) < 64:
                            ambiguous.append(key)
                elif len(key_kind_sets) < MAX_DISTINCT_SCAN:
                    cat_counts[key] = 1
                    key_kind_sets[key] = {kind}
                    key_kinds[key] = kind
                else:
                    # 扫描帽：新键不再收录（cat_counts/key_kinds 有界）；
                    # distinct 已标未知，回执不得伪造精确去重数。
                    distinct_capped = True

    approximated = len(raw_values) > MAX_SCAN_VALUES
    if approximated:
        step = len(raw_values) / float(MAX_SCAN_VALUES)
        values = [raw_values[int(i * step)] for i in range(MAX_SCAN_VALUES)]
    else:
        values = raw_values
    return FieldScan(
        field=field,
        total_features=total,
        scanned=len(raw_values),
        approximated=approximated,
        values=values,
        invalid=invalid,
        category_counts=cat_counts,
        key_kinds=key_kinds,
        ambiguous_keys=ambiguous,
        distinct_capped=distinct_capped,
    )


def histogram(values: Sequence[float], bins: int = MAX_HISTOGRAM_BINS) -> Dict[str, List[Any]]:
    """有限数值直方图（bin 数有界；常数域单 bin；空值空表）。"""
    if not values:
        return {"bin_edges": [], "counts": []}
    lo, hi = min(values), max(values)
    n = max(1, min(bins, len(values)))
    if hi <= lo:
        return {"bin_edges": [lo, hi], "counts": [len(values)]}
    width = (hi - lo) / n
    counts = [0] * n
    for v in values:
        idx = int((v - lo) / width)
        if idx >= n:
            idx = n - 1
        counts[idx] += 1
    edges = [lo + i * width for i in range(n + 1)]
    edges[-1] = hi
    return {"bin_edges": edges, "counts": counts}


def field_distribution(scan: FieldScan) -> Dict[str, Any]:
    """FieldScan → 有界回执（数值 + 类别 + 口径披露）。"""
    vals = scan.values
    invalid_total = sum(scan.invalid.values())
    numeric: Dict[str, Any] = {
        "valid": scan.scanned,
        "invalid": dict(scan.invalid),
        "invalid_total": invalid_total,
        "zero": sum(1 for v in vals if v == 0.0),
    }
    if vals:
        numeric["min"] = min(vals)
        numeric["max"] = max(vals)
        numeric["histogram"] = histogram(vals)
    else:
        numeric["min"] = None
        numeric["max"] = None
        numeric["histogram"] = {"bin_edges": [], "counts": []}

    distinct: Optional[int]
    if scan.distinct_capped:
        distinct = None
    else:
        distinct = len(scan.category_counts)
    top = scan.category_counts.most_common(MAX_CATEGORY_TOP)
    listed = sum(c for _, c in top)
    # 类别口径总数：由无效分型反推（含扫描帽外未收录键）——other 计数守恒，
    # 不随 MAX_DISTINCT_SCAN 截断而少算。
    cat_total = scan.total_features - sum(
        scan.invalid[k] for k in ("missing", "null", "nan", "inf"))
    categorical: Dict[str, Any] = {
        "distinct": distinct,
        "distinct_capped": scan.distinct_capped,
        "top": [{"key": k, "count": c, "key_type": scan.key_kinds.get(k, "string")} for k, c in top],
        "listed": len(top),
        "other_count": cat_total - listed,
        "ambiguous_keys": scan.ambiguous_keys,
    }
    return {
        "field": scan.field,
        "basis": {
            "mode": "sampled" if scan.approximated else "full_scan",
            "total_features": scan.total_features,
            "scanned_values": scan.scanned,
            "sample_size": scan.sample_size,
            "approximate": scan.approximated,
            "stats_version": STATS_VERSION,
        },
        "numeric": numeric,
        "categorical": categorical,
    }


def class_counts(
    scan: FieldScan, breaks: Sequence[float],
) -> Dict[str, Any]:
    """用统一求值器数类；同时披露越界（under/over）与无效值。

    under/over：值 < breaks[0] / > breaks[-1] 的个数。step 语义下它们分别
    画成首/末类颜色（现有合同），此处必须显式计数——不得静默落入普通类
    而不告知（§三.4 / 验收 7）。
    """
    counts = [0] * (len(breaks) - 1)
    under = 0
    over = 0
    for v in scan.values:
        if v < breaks[0]:
            under += 1
        elif v > breaks[-1]:
            over += 1
        counts[assign_class(v, breaks)] += 1
    return {
        "counts": counts,
        "under_domain": under,
        "over_domain": over,
        "valid": scan.sample_size,
        "invalid": sum(scan.invalid.values()),
        "total_features": scan.total_features,
        "approximate": scan.approximated,
    }


def category_match_counts(
    scan: FieldScan, categories: Sequence[Dict[str, str]],
) -> Dict[str, Any]:
    """类别表 → 每类计数 + other（未列出）计数 + null/missing 分母披露。"""
    listed = {str(c["key"]) for c in categories}
    per_key = {str(c["key"]): 0 for c in categories}
    for key, cnt in scan.category_counts.items():
        if key in listed:
            per_key[key] += cnt
    # 类别口径总数（含扫描帽外未收录键）：other 守恒，不随截断少算。
    cat_total = scan.total_features - sum(
        scan.invalid[k] for k in ("missing", "null", "nan", "inf"))
    other = cat_total - sum(per_key.values())
    return {
        "counts": [
            {"key": str(c["key"]), "count": per_key[str(c["key"])]}
            for c in categories
        ],
        "other_count": other,
        "matched": sum(per_key.values()),
        "missing_or_null": scan.invalid["missing"] + scan.invalid["null"],
        "total_features": scan.total_features,
        "approximate": scan.approximated,
    }


# ─── 统计缓存（条目 + 字节双上限；content_revision 变化即失效） ─────────────


class _BoundedCache:
    """进程内 LRU：条目 ≤64、序列化字节 ≤2MB。键含源内容版本。"""

    def __init__(self, max_entries: int = 64, max_bytes: int = 2 * 1024 * 1024) -> None:
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._data: "OrderedDict[Tuple[str, int, str, int], Tuple[Dict[str, Any], int]]" = OrderedDict()
        self._bytes = 0
        self.hits = 0
        self.misses = 0

    def get(self, key: Tuple[str, int, str, int]) -> Optional[Dict[str, Any]]:
        entry = self._data.get(key)
        if entry is None:
            self.misses += 1
            return None
        self._data.move_to_end(key)
        self.hits += 1
        return entry[0]

    def put(self, key: Tuple[str, int, str, int], value: Dict[str, Any]) -> None:
        try:
            size = len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))
        except (TypeError, ValueError):
            size = 4_096
        if size > self._max_bytes:
            return
        if key in self._data:
            self._bytes -= self._data[key][1]
            del self._data[key]
        self._data[key] = (value, size)
        self._bytes += size
        while (len(self._data) > self._max_entries or self._bytes > self._max_bytes) and self._data:
            oldest = next(iter(self._data))
            self._bytes -= self._data[oldest][1]
            del self._data[oldest]

    def clear(self) -> None:
        self._data.clear()
        self._bytes = 0


#: 模块级共享缓存（键 = (ref_id, content_revision, field, STATS_VERSION)；
#: 值 = 有界分布回执。原始值样本不缓存——每次预览重新有界扫描，重型分类
#: 遵守公共锁与单任务预算）。
_stats_cache = _BoundedCache()


def cached_distribution(
    ref_id: str, content_revision: int, field: str, features: Iterable[Any],
) -> Dict[str, Any]:
    """带缓存的分布回执（同源同版本同字段只扫一次）。"""
    key = (ref_id, content_revision, field, STATS_VERSION)
    hit = _stats_cache.get(key)
    if hit is not None:
        return hit
    dist = field_distribution(scan_field(features, field))
    _stats_cache.put(key, dist)
    return dist


def cache_stats() -> Dict[str, int]:
    return {
        "entries": len(_stats_cache._data),
        "bytes": _stats_cache._bytes,
        "hits": _stats_cache.hits,
        "misses": _stats_cache.misses,
    }


# ─── 类成员摘要 ──────────────────────────────────────────────────────────

#: 取作要素名称的属性键（顺序即优先级），都缺席时退回首个短字符串属性。
_NAME_KEYS = ("name", "NAME", "Name", "名称", "county", "adname", "district", "title", "label")
_NAME_MAX_CHARS = 48


def feature_label(feature: Any, index: int) -> str:
    """要素的人读名称：常见名称键 → 首个短字符串属性 → 要素 id / 序号。"""
    if isinstance(feature, dict):
        props = feature.get("properties")
        if isinstance(props, dict):
            for key in _NAME_KEYS:
                value = props.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()[:_NAME_MAX_CHARS]
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    return str(value)
            for value in props.values():
                if isinstance(value, str) and 0 < len(value.strip()) <= _NAME_MAX_CHARS:
                    return value.strip()
        feature_id = feature.get("id")
        if feature_id is not None and not isinstance(feature_id, (dict, list)):
            return str(feature_id)[:_NAME_MAX_CHARS]
    return f"#{index}"


def _category_key(raw: Any) -> str:
    if isinstance(raw, bool):
        return "true" if raw else "false"
    if isinstance(raw, (int, float)):
        try:
            number = float(raw)
        except OverflowError:
            return str(raw)
        return str(int(number)) if number.is_integer() else repr(number)
    return str(raw)


def _brief(value: float) -> float:
    return float(f"{value:.6g}")


def class_members(
    features: Sequence[Any], field: str, legend_spec: Dict[str, object], *,
    per_class: int = 3,
) -> List[Dict[str, object]]:
    """每类的要素数与按值靠前的要素（名称 + 值）——有界的类成员摘要。

    类表只给断点与计数；「最高一档是哪几个区」此前只能靠模型画完图再去读
    表（视觉闭环 QA Case 10 r7：成图后连读 11 次表）。分级按与渲染同源的
    step 求值器（``assign_class``）归类；类别按规范化键归类；连续/发散色域
    给全体的前若干名。
    """
    breaks = legend_spec.get("breaks") if isinstance(legend_spec, dict) else None
    categories = legend_spec.get("categories") if isinstance(legend_spec, dict) else None
    if isinstance(breaks, list) and len(breaks) >= 2 and all(
        isinstance(b, (int, float)) and not isinstance(b, bool) for b in breaks
    ):
        buckets: List[List[Tuple[float, str]]] = [[] for _ in range(len(breaks) - 1)]
        for index, feature in enumerate(features):
            props = feature.get("properties") if isinstance(feature, dict) else None
            if not isinstance(props, dict) or _classify_invalid(props.get(field)) is not None:
                continue
            value = float(props[field])
            buckets[assign_class(value, breaks)].append((value, feature_label(feature, index)))
        out: List[Dict[str, object]] = []
        for i, members in enumerate(buckets):
            members.sort(key=lambda item: (-item[0], item[1]))
            out.append({
                "index": i, "count": len(members),
                "top": [{"name": name, "value": _brief(value)} for value, name in members[:per_class]],
            })
        return out

    if isinstance(categories, list) and categories:
        wanted = [c for c in categories if isinstance(c, dict) and c.get("key") is not None]
        keys = {_category_key(c["key"]) for c in wanted}
        groups: Dict[str, List[str]] = {key: [] for key in keys}
        other: List[str] = []
        for index, feature in enumerate(features):
            props = feature.get("properties") if isinstance(feature, dict) else None
            if not isinstance(props, dict) or props.get(field) is None:
                continue
            key = _category_key(props[field])
            label = feature_label(feature, index)
            (groups[key] if key in groups else other).append(label)
        out = [{
            "key": c["key"], "label": c.get("label") or c["key"],
            "count": len(groups[_category_key(c["key"])]),
            "top": groups[_category_key(c["key"])][:per_class],
        } for c in wanted]
        if other:
            out.append({"key": "__other__", "label": "other", "count": len(other),
                        "top": other[:per_class]})
        return out

    ranked: List[Tuple[float, str]] = []
    for index, feature in enumerate(features):
        props = feature.get("properties") if isinstance(feature, dict) else None
        if not isinstance(props, dict) or _classify_invalid(props.get(field)) is not None:
            continue
        ranked.append((float(props[field]), feature_label(feature, index)))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [{
        "index": None, "count": len(ranked),
        "top": [{"name": name, "value": _brief(value)} for value, name in ranked[: per_class * 2]],
    }]
