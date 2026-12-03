"""Bounded measured-label workload regression (100 / 1k / 10k)."""
from __future__ import annotations

import math
import time

import pytest

from app.lib.cartography.font_metrics import get_bundled_font_profile
from app.lib.cartography.label_engine import LabelEngineInput, LabelFeature, solve_labels

pytestmark = pytest.mark.perf


@pytest.mark.parametrize(
    ("count", "p95_budget_ms", "serialization_budget"),
    [(100, 1_000, 64_000), (1_000, 2_000, 256_000), (10_000, 10_000, 2_000_000)],
)
def test_measured_label_workload_is_bounded(count: int, p95_budget_ms: int, serialization_budget: int):
    side = math.ceil(math.sqrt(count))
    features = [
        LabelFeature(
            id=f"feature-{index:06d}",
            text=f"合成地名{index:06d}",
            kind="point",
            priority=index % 100,
            geometry=[[float(index % side) * 20.0, float(index // side) * 20.0]],
            font_size=12.0,
        )
        for index in range(count)
    ]
    payload = LabelEngineInput(
        features=features,
        viewport=[-50.0, -50.0, side * 20.0 + 50.0, side * 20.0 + 50.0],
        typography_profile="bundled-noto-v1",
    )
    samples = []
    result = None
    for _ in range(3):
        started = time.perf_counter()
        result = solve_labels(payload)
        samples.append((time.perf_counter() - started) * 1000.0)
    p95 = sorted(samples)[-1]
    assert result is not None
    assert p95 < p95_budget_ms, (count, p95, samples)
    assert len(result.model_dump_json().encode("utf-8")) < serialization_budget
    cache = get_bundled_font_profile()._authority.cache_info()
    assert cache["measurements"] <= cache["measurement_limit"]
    assert cache["graphemes"] <= cache["grapheme_limit"]
