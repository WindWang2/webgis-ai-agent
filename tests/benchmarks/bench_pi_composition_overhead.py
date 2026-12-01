"""Host-side composition overhead bench (GOAL-20261201-01 WP10).

Standalone (mirrors bench_pi_bridge_pool_soak.py): measures the **host-side**
additive cost of the composition harness — admission (register_call), completion
accounting, summary and envelope projection — with 1 / 5 / 20 nested children
per composition, plus receipt serialization size. No vendor, no network, no DB.

What this does and does not prove:
- DOES prove the host layer stays microsecond-scale and bounded (no hidden
  quadratic blowup, no unbounded envelope growth).
- DOES NOT measure end-to-end turn latency (vendor/LLM dominate that; journey
  tests cover real end-to-end behaviour). Numbers are reported as host cost.

Usage:
    .venv/bin/python tests/benchmarks/bench_pi_composition_overhead.py [--json PATH]

Exit code 1 when a ceiling is exceeded:
- register+complete median > 0.5 ms/op (single call)
- summary median > 2 ms (any composition size)
- envelope_for > 1 ms
- resultAbi composition serialization > 1024 bytes (budget-conscious cap; the
  envelope itself is capped at 4 KB by pi_result_abi)
- summary/receipt JSON > 2 KB
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from app.services.chat.pi_composition import (  # noqa: E402
    CompositionBudget,
    CompositionTracker,
    classify_tool,
    composition_detail,
)
from app.services.chat.pi_composition.receipts import (  # noqa: E402
    attach_composition_to_response,
)
from app.tools.descriptor import SideEffectClass  # noqa: E402


class _Desc:
    def __init__(self, side_effect=SideEffectClass.CACHEABLE_READ, tier=1):
        self.side_effect = side_effect
        self.tier = tier
        self.effective_security_tier = 0
        self.model_visible = True
        self.status = type("S", (), {"value": "stable"})()


class _Registry:
    def descriptor(self, name: str):
        return _Desc()


class _Resp:
    def __init__(self) -> None:
        self.details = {"resultAbi": {"abi": "pi_result.v1", "status": "ok"}}


def _pct(samples: list[float], p: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = min(len(ordered) - 1, int(round(p * (len(ordered) - 1))))
    return ordered[idx]


def _build(children: int) -> tuple[CompositionTracker, list[str]]:
    reg = _Registry()
    tracker = CompositionTracker(
        "bench", "turn", CompositionBudget(max_depth=8, max_children=128,
                                           max_output_bytes=10 * 1024 * 1024,
                                           max_wall_s=10_000),
    )
    tracker.register_call("root", "bench_read", reg)
    ids = ["root"]
    for i in range(children):
        cid = f"root/{i + 1}"
        tracker.register_call(cid, "bench_read", reg)
        ids.append(cid)
    return tracker, ids


def run(iterations: int = 300) -> dict:
    results: dict = {"host_cost_only": True, "iterations": iterations}
    ceilings_ok = True

    for n_children in (1, 5, 20):
        reg = _Registry()
        register_us: list[float] = []
        complete_us: list[float] = []
        summary_us: list[float] = []
        envelope_us: list[float] = []
        receipt_bytes: list[int] = []

        for it in range(iterations):
            tracker, ids = _build(n_children)

            # per-call admission+completion cost (child 0 rerun in fresh tree)
            t0 = time.perf_counter_ns()
            tracker.register_call("extra", "bench_read", reg)
            tracker.complete_call("extra", ok=True, output_bytes=100)
            register_us.append((time.perf_counter_ns() - t0) / 1000.0)

            t0 = time.perf_counter_ns()
            tracker.complete_call("root/1", ok=True, output_bytes=100)
            complete_us.append((time.perf_counter_ns() - t0) / 1000.0)

            t0 = time.perf_counter_ns()
            tracker.summary()
            summary_us.append((time.perf_counter_ns() - t0) / 1000.0)

            t0 = time.perf_counter_ns()
            tracker.envelope_for("root")
            envelope_us.append((time.perf_counter_ns() - t0) / 1000.0)

            resp = _Resp()
            attach_composition_to_response(resp, tracker, "root")
            receipt_bytes.append(len(json.dumps(
                resp.details["resultAbi"].get("composition", {}),
                ensure_ascii=False).encode("utf-8")))

        median_reg = statistics.median(register_us)
        median_complete = statistics.median(complete_us)
        median_summary = statistics.median(summary_us)
        median_envelope = statistics.median(envelope_us)
        results[f"children_{n_children}"] = {
            "register_plus_complete_us": {
                "p50": round(median_reg, 2),
                "p95": round(_pct(register_us, 0.95), 2),
            },
            "complete_us": {
                "p50": round(median_complete, 2),
                "p95": round(_pct(complete_us, 0.95), 2),
            },
            "summary_us": {
                "p50": round(median_summary, 2),
                "p95": round(_pct(summary_us, 0.95), 2),
            },
            "envelope_us": {
                "p50": round(median_envelope, 2),
                "p95": round(_pct(envelope_us, 0.95), 2),
            },
            "receipt_max_bytes": max(receipt_bytes),
        }
        ceilings_ok &= median_reg < 500.0
        ceilings_ok &= median_summary < 2000.0
        ceilings_ok &= median_envelope < 1000.0
        ceilings_ok &= max(receipt_bytes) <= 1024

    # journal-detail projection bound (kernel detail 2KB budget)
    tracker, ids = _build(20)
    detail = composition_detail(tracker, call_id="root", tool_name="bench_read",
                                event="tool_succeeded")
    detail_bytes = len(json.dumps(detail, ensure_ascii=False).encode("utf-8"))
    results["journal_detail_bytes"] = detail_bytes
    ceilings_ok &= detail_bytes <= 2048

    # classification cost (per admission)
    reg = _Registry()
    t0 = time.perf_counter_ns()
    for _ in range(1000):
        classify_tool(reg, "bench_read")
    classify_us = (time.perf_counter_ns() - t0) / 1000.0 / 1000.0
    results["classify_us_per_call"] = round(classify_us, 2)
    ceilings_ok &= classify_us < 200.0

    results["ceilings_ok"] = bool(ceilings_ok)
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", default="")
    parser.add_argument("--iterations", type=int, default=300)
    args = parser.parse_args()
    report = run(iterations=args.iterations)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.json:
        Path(args.json).write_text(text + "\n", encoding="utf-8")
    return 0 if report["ceilings_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
