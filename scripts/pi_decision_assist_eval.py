#!/usr/bin/env python
"""决策辅助采样账本与成本对账评估入口（GOAL-20261230-P 组 C / ADR-0366）。

语料与传输桩复用 ``tests/unit/chat/test_pi_decision_assist_default_eval.py``
（单一事实源，importlib 路径加载）；区别于阈值回归测试，本入口产出**逐观测
采样账本**：每条决策辅助尝试按 类别 / 候选集 / 触发原因码 / 结论状态 /
置信 / 是否采纳 / 延迟 / token 数 记账，落 JSONL + 汇总 JSON。

口径声明（写死在汇总里）：本评估为**本地回放**（stub 传输脚本化答案），
精度是回放精度；**无线上采样** —— 线上真实分类调用的观测由
``pi_decision_observations`` 账本在运行时累积，本入口不构造任何线上数字。
成本列为价格表本地估算（``estimate_cost_micro_usd``；缺价 → None，不写假值）。

用法::

    python scripts/pi_decision_assist_eval.py                # 默认输出到 planning 快照路径
    python scripts/pi_decision_assist_eval.py --out-dir <dir>
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import statistics
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
EVAL_TEST_PATH = REPO_ROOT / "tests/unit/chat/test_pi_decision_assist_default_eval.py"
DEFAULT_OUT_DIR = REPO_ROOT / "planning/GOAL-20261230-P-PI-V112-INTEGRATION"


def _load_eval_module() -> "object":
    spec = importlib.util.spec_from_file_location("pi_decision_assist_default_eval",
                                                  EVAL_TEST_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["pi_decision_assist_default_eval"] = module
    spec.loader.exec_module(module)
    return module


def _cost_estimate_micro(eval_mod: object, tokens: int) -> int | None:
    """本地价格表估算（缺价 → None；本地回放口径，非线上账）。"""
    try:
        from app.services.chat.model_runtime.usage_ledger import (
            estimate_cost_micro_usd,
        )

        fact = {
            "input": max(0, tokens - 2),
            "output": 2,
            "cacheRead": 0,
            "cacheWrite": None,
            "total_tokens": tokens,
            "model": "stub/classifier",
        }
        return estimate_cost_micro_usd(fact)
    except Exception:  # noqa: BLE001 — 估价缺席诚实降级
        return None


def run_sampling_ledger(out_dir: Path) -> dict[str, object]:
    """跑语料两臂，产出逐观测账本 + 汇总。"""
    from app.services.chat.pi_decision_observations import (
        decision_observation_stats,
        dump_decision_observations_jsonl,
        reset_decision_observations,
    )
    from app.services.chat.pi_decision_wiring import assist_map_request_intent

    eval_mod = _load_eval_module()
    reset_decision_observations()

    from app.services.gis_harness import intent_semantic as semantic

    async def _run_case(name: str, transport, *, enabled: bool) -> dict:
        intent = eval_mod._resolve(name)
        t0 = time.perf_counter()
        _, meta = await assist_map_request_intent(
            name, intent, assist=eval_mod._assist(transport, enabled=enabled),
            scope=f"eval/{name[:40]}")
        wall_ms = int((time.perf_counter() - t0) * 1000)
        return {"case": name, "enabled": enabled, "wall_ms": wall_ms,
                "meta": meta}

    async def _run_all() -> list[dict]:
        runs: list[dict] = []
        for query in eval_mod.REAL_QUERIES:
            winner = semantic.decide_task(query).task
            runs.append(await _run_case(query, eval_mod.ScriptedTransport(choice=winner),
                                        enabled=True))
            runs.append(await _run_case(query, eval_mod.ScriptedTransport(choice=winner),
                                        enabled=False))
        original = semantic.decide_task
        semantic.decide_task = eval_mod._synthetic_tie_decide_task
        try:
            tie_cases = [
                ("合成平级-同胜者", eval_mod.ScriptedTransport(choice="accessibility_analysis")),
                ("合成平级-采纳", eval_mod.ScriptedTransport(choice="change_detection")),
                ("合成平级-越集拒绝", eval_mod.ScriptedTransport(choice="distribution_overview")),
                ("合成平级-低置信回落", eval_mod.ScriptedTransport(choice="change_detection",
                                                                confidence=0.2)),
            ]
            for name, transport in tie_cases:
                runs.append(await _run_case(name, transport, enabled=True))
                runs.append(await _run_case(name, eval_mod.ScriptedTransport(), enabled=False))
        finally:
            semantic.decide_task = original
        return runs

    runs = asyncio.run(_run_all())

    out_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = out_dir / "decision_sampling_ledger.jsonl"
    rows = dump_decision_observations_jsonl(ledger_path)
    stats = decision_observation_stats()

    latency_by_category: dict[str, list[int]] = {}
    for row in (ln for ln in ledger_path.read_text(encoding="utf-8").splitlines() if ln):
        obs = json.loads(row)
        latency_by_category.setdefault(obs["category"] or "unknown", []).append(obs["latency_ms"])
    latency_summary = {
        cat: {"n": len(v), "p50_ms": int(statistics.median(v)),
              "max_ms": max(v)}
        for cat, v in sorted(latency_by_category.items())
    }
    tokens_total = sum(json.loads(row).get("usage_total_tokens", 0)
                       for row in (ln for ln in ledger_path.read_text(encoding="utf-8").splitlines() if ln))

    summary = {
        "口径": "本地回放（stub 传输脚本化答案）= 回放精度；无线上采样",
        "cost_口径": "价格表本地估算（estimate_cost_micro_usd；stub 模型缺价 → None，不写假值）",
        "cases": len(runs),
        "observations": rows,
        "tokens_total": tokens_total,
        "by_status": stats["by_status"],
        "by_reason": stats["by_reason"],
        "applied": stats["applied"],
        "latency_by_category": latency_summary,
        "ledger": str(ledger_path),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    summary_path = out_dir / "decision_sampling_summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="决策辅助采样账本与成本对账（本地回放）")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR,
                        help=f"账本与汇总输出目录（默认 {DEFAULT_OUT_DIR}）")
    args = parser.parse_args(argv)
    summary = run_sampling_ledger(args.out_dir)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
