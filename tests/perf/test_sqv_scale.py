"""SQV 规模基准（J3 后半，-m perf 独立 lane）。

100k+ 要素：确定性合成（武侯点簇 + 区外填充），手算 oracle 计数、
分页不漏、首次/重复查询、物化内存与耗时、索引命中（预筛命中比）。
同机同口径：OMP_NUM_THREADS=1（conftest 基线）；无 p95 声明（样本量 1，
只报单次实测值，不冒充统计结论）。
"""
from __future__ import annotations

import json
import resource
import time

import pytest

from app.services.spatial_query_views.contract import definition_from_raw, resolve_definition
from app.services.spatial_query_views.execute import collect_matches, count_matches, page_matches

pytestmark = [pytest.mark.perf, pytest.mark.slow]

WUHOU = {
    "type": "Polygon",
    "coordinates": [[[104.0, 30.6], [104.1, 30.6], [104.1, 30.7], [104.0, 30.7],
                     [104.0, 30.6]]],
}

N_IN = 600          # 区内命中要素（手算 oracle 基准）
N_FAR = 99_400      # 区外填充（预筛拒绝路径）
TOTAL = N_IN + N_FAR


def _big_fc():
    feats = []
    for i in range(N_IN):
        lon = 104.01 + (i % 80) * 0.001
        lat = 30.61 + (i // 80) * 0.001
        feats.append({"type": "Feature",
                      "properties": {"_wfid": f"in-{i}", "学生数": 500 + (i % 300)},
                      "geometry": {"type": "Point", "coordinates": [lon, lat]}})
    for i in range(N_FAR):
        feats.append({"type": "Feature",
                      "properties": {"_wfid": f"far-{i}", "学生数": 500 + (i % 300)},
                      "geometry": {"type": "Point",
                                   "coordinates": [106.0 + (i % 100) * 0.001,
                                                   32.0 + (i // 100) * 0.001]}})
    return {"type": "FeatureCollection", "features": feats}


def _resolved(threshold=600):
    return resolve_definition(definition_from_raw({
        "schema_version": 1, "source_ref": "ref:perf",
        "where": {"field": "学生数", "op": "gte", "value": threshold},
        "spatial": {"kind": "within", "geometry": WUHOU},
    }))


def _rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def test_scale_100k_count_and_pagination_oracle():
    fc = _big_fc()
    resolved = _resolved()
    t0 = time.perf_counter()
    cnt = count_matches(fc, resolved)
    count_s = time.perf_counter() - t0
    # 手算 oracle：区内 600 中 学生数 ≥600 的数量 = Σ(i%300>=100) i∈[0,600)
    expected = sum(1 for i in range(N_IN) if (500 + (i % 300)) >= 600)
    assert cnt["total_exact"] is True
    assert cnt["total_matching"] == expected
    assert cnt["invalid_geometry"] == 0

    # 分页不漏不重：页大小 200，扫完全量。
    t1 = time.perf_counter()
    seen: set = set()
    cursor = None
    pages = 0
    while True:
        page = page_matches(fc, resolved, limit=200, cursor=cursor)
        pages += 1
        for f in page.features:
            seen.add(f["properties"]["_wfid"])
        cursor = page.next_cursor
        if cursor is None:
            break
        assert pages < 200
    paging_s = time.perf_counter() - t1
    assert len(seen) == expected

    # 首次 vs 重复查询（派生缓存命中，重复显著更快或同量级）。
    t2 = time.perf_counter()
    cnt2 = count_matches(fc, resolved)
    repeat_s = time.perf_counter() - t2
    assert cnt2["total_matching"] == expected

    rss = _rss_mb()
    print(f"[sqv-scale] features={TOTAL} count={expected} "
          f"count_s={count_s:.3f} repeat_s={repeat_s:.3f} "
          f"pages={pages} paging_s={paging_s:.3f} rss_mb={rss:.0f}")
    # 预算护栏（同机保守上限，防退化；非统计结论，单样本实测）：
    assert count_s < 30.0, f"100k 计数超预算: {count_s:.1f}s"
    assert repeat_s <= count_s + 0.5, "重复查询不应显著慢于首次（缓存契约）"


def test_scale_collect_materialize_budget():
    """全量收集（物化路径）：手算 oracle + 耗时/内存实测。"""
    fc = _big_fc()
    resolved = resolve_definition(definition_from_raw({
        "schema_version": 1, "source_ref": "ref:perf",
        "where": {"field": "学生数", "op": "gte", "value": 500},
        "spatial": {"kind": "within", "geometry": WUHOU},
    }))
    t0 = time.perf_counter()
    result = collect_matches(fc, resolved)
    elapsed = time.perf_counter() - t0
    expected = N_IN  # 学生数 500-799 全部 ≥500 → 区内全命中
    assert result.evidence["matched"] == expected
    assert result.evidence["prefilter_rejected"] == N_FAR
    rss = _rss_mb()
    print(f"[sqv-scale-collect] matched={expected} elapsed_s={elapsed:.3f} "
          f"rss_mb={rss:.0f}")
    assert elapsed < 60.0
    payload = json.dumps(result.features[:10]).__len__()
    assert payload > 0
