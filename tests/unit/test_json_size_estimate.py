"""estimate_json_bytes：节点预算耗尽后的外推按结构权重分摊，而不是兄弟平均值。

视觉闭环 QA Case 4 r6：286 所学校的合并环带实测 2.1MB，旧估算器在预算耗尽后
把「第一个面的大小 × 剩余面数」逐层相乘，给出 63.4MB —— 结果被 50MB 会话
单产物上限误杀，同一个数字还喂给了会话存储的 LRU 字节账。
"""
from __future__ import annotations

import json
import math
import random

import pytest

from app.lib.json_size import ESTIMATE_MAX_NODES, _quick_weight, estimate_json_bytes


def _ring(cx: float, cy: float, r: float, n: int) -> list:
    return [
        [cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)]
        for i in range(n)
    ]


def _real(obj) -> int:
    """估算器的口径：码点数、紧凑分隔符。"""
    return len(json.dumps(obj, separators=(",", ":")).encode())


def _dumped(obj) -> int:
    """存储的口径：encoded_size 的默认分隔符（逗号/冒号后带空格）。"""
    return len(json.dumps(obj).encode())


def _fc(geometries) -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"id": i, "distance_m": 500.0 * (i + 1)},
             "geometry": {"type": geom_type, "coordinates": coords}}
            for i, (geom_type, coords) in enumerate(geometries)
        ],
    }


def _merged_ring_parts(seed: int, big_vertices: int, small_parts: int) -> list:
    """仿合并环带：一个面带巨长外环 + 若干小洞，其余面都只有 ~200 个顶点。"""
    rnd = random.Random(seed)
    big = [_ring(104.0, 30.6, 0.02, big_vertices)]
    big += [_ring(104.0 + rnd.random() * 0.03, 30.6 + rnd.random() * 0.03, 0.001, 12) for _ in range(40)]
    small = [[_ring(104.0 + rnd.random(), 30.6 + rnd.random(), 0.001, 200)] for _ in range(small_parts)]
    return [big] + small


def test_skewed_multipolygon_is_not_inflated():
    # 两个环带：500 m 合并面（150 个部分，第一个独占 ~9000 顶点）与 1000 m 环
    payload = _fc([
        ("MultiPolygon", _merged_ring_parts(seed=7, big_vertices=9000, small_parts=150)),
        ("MultiPolygon", _merged_ring_parts(seed=11, big_vertices=6000, small_parts=60)),
    ])
    real = _real(payload)
    budget = [ESTIMATE_MAX_NODES]
    est = estimate_json_bytes(payload, _budget=budget)
    assert budget[0] <= 0, "载荷必须耗尽预算，否则测不到外推路径"
    assert abs(est - real) / real < 0.15, f"est={est} real={real}"
    # 旧实现在同一载荷上放大 ~30 倍；这里钉住「不再逐层放大」
    assert est < real * 1.15


def test_short_sibling_list_samples_every_feature():
    # 只有 2 个要素：预算必须公平分配，第二个要素不能拿第一个的尺寸外推，
    # 也不能因为第一个吃光预算而只剩结构回退（约为真实值的一半）
    payload = _fc([
        ("Polygon", [[_ring(104.0, 30.6, 0.02, 30000)]]),
        ("Polygon", [[_ring(104.1, 30.6, 0.02, 3000)]]),
    ])
    real = _real(payload)
    second = _real(payload["features"][1])
    est = estimate_json_bytes(payload)
    assert abs(est - real) / real < 0.15, f"est={est} real={real}"
    assert est > real - second * 0.25, "第二个要素基本被按真实尺寸计入"


def test_trailing_small_mapping_is_not_priced_like_the_geometry():
    # feature 的键序是 type → geometry → properties：geometry 吃光预算后，
    # 小小的 properties 不能按 geometry 的每键均价外推
    feature = {
        "type": "Feature",
        "geometry": {"type": "MultiPolygon",
                     "coordinates": _merged_ring_parts(seed=3, big_vertices=9000, small_parts=150)},
        "properties": {"id": 1, "name": "x" * 30},
    }
    real = _real(feature)
    est = estimate_json_bytes(feature)
    assert abs(est - real) / real < 0.15, f"est={est} real={real}"


def test_wide_homogeneous_list_stays_within_10pct():
    payload = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"id": i, "name": f"pt-{i}", "v": float(i)},
             "geometry": {"type": "Point", "coordinates": [116.0 + i * 0.001, 39.0]}}
            for i in range(20_000)
        ],
    }
    real = _real(payload)
    budget = [ESTIMATE_MAX_NODES]
    est = estimate_json_bytes(payload, _budget=budget)
    assert budget[0] <= 0
    assert abs(est - real) / real < 0.10, f"est={est} real={real}"


def test_budget_exhausted_node_falls_back_to_structural_size():
    ring = [[104.0 + i * 1e-6, 30.6] for i in range(5_000)]
    assert estimate_json_bytes(ring, _budget=[0]) == int(_quick_weight(ring))
    # 结构回退与真实值同量级（坐标对的字节数由采样率校正，这里只钉数量级）
    assert 0.3 * _real(ring) < _quick_weight(ring) < 1.5 * _real(ring)


def test_small_payload_stays_exact():
    assert estimate_json_bytes(None) == 4
    assert estimate_json_bytes(True) == 4
    assert estimate_json_bytes(False) == 5
    assert estimate_json_bytes(42) == 2
    assert estimate_json_bytes("hello") == 7
    assert estimate_json_bytes([1, 2, 3]) == _real([1, 2, 3])
    assert abs(estimate_json_bytes({"a": 1}) - _real({"a": 1})) <= 2  # 每键固定开销的近似
    assert estimate_json_bytes({}) == 2
    assert estimate_json_bytes([]) == 2
    budget = [ESTIMATE_MAX_NODES]
    estimate_json_bytes({"a": [1, 2, 3], "b": {"c": "x"}}, _budget=budget)
    assert budget[0] > 0


@pytest.mark.asyncio
async def test_store_confirms_an_over_cap_estimate_with_an_exact_serialization(monkeypatch):
    """估算声称超限 → 精确序列化复核后再决定；没超就照常入库、账记精确值。"""
    import app.lib.json_size as json_size
    from app.services.session_data import MemorySessionStore

    monkeypatch.setenv("SESSION_STORE_MAX_BYTES", "100000")
    real_estimate = json_size.estimate_json_bytes
    monkeypatch.setattr(
        json_size, "estimate_json_bytes",
        lambda obj, _depth=0, _budget=None: real_estimate(obj) * 1000,
    )
    store = MemorySessionStore(capacity=8)
    payload = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"id": i}, "geometry": {"type": "Point", "coordinates": [104.0, 30.6]}}
        for i in range(20)
    ]}
    ref = await store.store("confirm-session", payload, prefix="geojson")
    try:
        assert await store.get("confirm-session", ref) == payload
        assert store._ref_sizes["confirm-session"][ref] == _dumped(payload)
    finally:
        await store.clear_session("confirm-session")


@pytest.mark.asyncio
async def test_store_still_rejects_a_genuinely_oversized_payload(monkeypatch):
    from app.services.session_data import MemorySessionStore, SessionPayloadBudgetExceeded

    monkeypatch.setenv("SESSION_STORE_MAX_BYTES", "2000")
    store = MemorySessionStore(capacity=8)
    payload = {"pad": "x" * 20_000}
    with pytest.raises(SessionPayloadBudgetExceeded) as ei:
        await store.store("reject-session", payload, prefix="geojson")
    assert ei.value.max_bytes == 2000
    assert ei.value.payload_bytes == _dumped(payload)
    await store.clear_session("reject-session")
