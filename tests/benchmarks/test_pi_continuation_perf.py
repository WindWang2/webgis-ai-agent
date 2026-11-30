"""GOAL-20261129-01 WP6 — 续作检查点性能基准（perf lane，三档 context 规模）。

口径（goal §6 WP6：基准至少三种 context 规模，报告组装 token/时间、恢复
耗时；先测后设阈值 —— 本文件只测报告，不设硬性能闸，阈值为后续工作）：

- 小（8 refs / 8 steps）、中（64/64）、大（256 步骤投影上限 16 + 16 refs
  —— 检查点投影自身有界，测的是**权威读取+投影构建**在三档事实量下的
  缩放）；
- 指标：build / inspect / revalidate 墙钟中位数（样本数记录）；
- est_tokens：检查点投影的估算 token（CJK-aware `_estimate_tokens`，
  与 context_budget 同一估算语义）——报告值，非断言。

环境：进程内权威替身（monkeypatch 权威读取面），无 DB/Redis 依赖；
`pytest -m perf` 显式选择（pytest.ini：未过滤全量跑自动跳过 perf）。
"""
from __future__ import annotations

import asyncio
import statistics
import time
from typing import Any, Dict, List

import pytest

from app.services.chat.continuation_checkpoint import (
    build_continuation_checkpoint,
    inspect_continuation,
    revalidate_continuation,
)

pytestmark = [
    pytest.mark.perf,
]

SID = "perf-continuation"

#: SessionPlan.steps 上限 MAX_STEPS+8=56（envelope 校验）—— 大档取 48。
SCALE_SMALL = {"refs": 8, "steps": 8}
SCALE_MEDIUM = {"refs": 32, "steps": 32}
SCALE_LARGE = {"refs": 256, "steps": 48}

SAMPLES = 5


def _make_plan(steps: int):
    from app.services.harness_kernel.models import PlanStep
    from app.services.session_plan import SessionPlan

    plan_steps = [
        PlanStep(
            id=f"s{i}",
            goal=f"成都小学区县统计步骤{i}（密度分析与图例锁定）",
            status="succeeded" if i % 2 == 0 else "pending",
        )
        for i in range(steps)
    ]
    return SessionPlan(
        envelope_id=f"env-{SID}", session_id=SID,
        user_goal="成都小学密度分析并出专题图（长任务上下文连续性基准）",
        steps=plan_steps,
    )


def _install_fake_authorities(monkeypatch, scale: Dict[str, int]) -> None:
    """权威替身：plan/mapspec/refs（in-memory，无 I/O —— 测投影自身缩放）。"""
    import app.services.chat.continuation_checkpoint as cc

    plan = _make_plan(scale["steps"])

    async def _load(session_id, store=None):
        return plan

    async def _mapspec(session_id, state_hint=None):
        return {
            "revision": 7,
            "layers": [{"id": f"l{i}", "layout": {"visibility": "visible"}}
                       for i in range(min(scale["refs"], 32))],
            "workbench": {"lockedLayerIds": ["l0"]},
        }

    async def _durable(session_id, refs_arg=None):
        return {
            "refs": [
                {"ref": f"ref:live:{i}",
                 "fingerprint": f"fp-{i:08d}" * 3}
                for i in range(scale["refs"])
            ],
            "budget": {"deepen": 1, "requalify": 0, "repair": 0, "replan": 0},
        }

    async def _summary(session_id):
        return {
            "invalid_source_refs": [],
            "durable_jobs": [{"id": str(i), "status": "running"}
                             for i in range(min(scale["refs"], 8))],
            "user_constraints": {"locked_layers": ["l0"]},
        }

    async def _journal(session_id, turn_id=""):
        return {"receipts": [], "unsettled": []}

    class _FakeStore:
        def __init__(self):
            self.refs = {}
            self.aliases = {}
            self.writes = 0

        async def resolve_alias(self, sid, alias):
            return self.aliases.get((sid, alias), alias)

        async def store(self, sid, payload, prefix=""):
            self.writes += 1
            ref = f"ref:{prefix}:{self.writes}"
            self.refs[(sid, ref)] = payload
            return ref

        async def set_alias(self, sid, ref, alias):
            self.aliases[(sid, alias)] = ref

        async def get(self, sid, ref):
            return self.refs.get((sid, ref))

        async def overwrite(self, sid, ref, payload, **kw):
            if (sid, ref) not in self.refs:
                return False
            self.refs[(sid, ref)] = payload
            return True

    store = _FakeStore()
    monkeypatch.setattr(cc, "_default_store", lambda: store)
    monkeypatch.setattr(cc, "_load_plan", _load)
    monkeypatch.setattr(cc, "_mapspec_facts", _mapspec)
    monkeypatch.setattr(cc, "_durable_facts", _durable)
    monkeypatch.setattr(cc, "_summary_facts", _summary)
    monkeypatch.setattr(cc, "_journal_facts", _journal)


def _est_tokens(obj: Any) -> int:
    from app.services.chat.context.history_compression import _estimate_tokens

    import json

    return _estimate_tokens(json.dumps(obj, ensure_ascii=False))


@pytest.mark.parametrize("scale,label", [
    (SCALE_SMALL, "small"),
    (SCALE_MEDIUM, "medium"),
    (SCALE_LARGE, "large"),
])
def test_continuation_projection_scaling(monkeypatch, scale, label):
    _install_fake_authorities(monkeypatch, scale)

    from app.services.chat.continuation_checkpoint import (
        save_continuation_checkpoint,
    )

    cp0 = asyncio.run(build_continuation_checkpoint(SID))
    asyncio.run(save_continuation_checkpoint(SID, cp0))

    build_ms: List[float] = []
    inspect_ms: List[float] = []
    reval_ms: List[float] = []
    est = 0
    for _ in range(SAMPLES):
        t0 = time.perf_counter()
        # build 是 async —— 用 asyncio.run 驱动（perf lane 同步用例）。
        cp = asyncio.run(build_continuation_checkpoint(SID))
        build_ms.append((time.perf_counter() - t0) * 1000)

        t1 = time.perf_counter()
        view = asyncio.run(inspect_continuation(SID))
        inspect_ms.append((time.perf_counter() - t1) * 1000)

        t2 = time.perf_counter()
        reval = asyncio.run(revalidate_continuation(SID))
        reval_ms.append((time.perf_counter() - t2) * 1000)
        est = _est_tokens(cp)

    assert view.get("status") == "ok", view
    assert reval.get("status") == "ok", reval
    report = {
        "scale": label,
        "refs": scale["refs"],
        "steps": scale["steps"],
        "samples": SAMPLES,
        "build_ms_median": round(statistics.median(build_ms), 2),
        "inspect_ms_median": round(statistics.median(inspect_ms), 2),
        "revalidate_ms_median": round(statistics.median(reval_ms), 2),
        "checkpoint_est_tokens": est,
    }
    print("CONTINUATION_PERF " + str(report))
    # 报告挂到 pytest 全局记录（先测后设阈值；本文件不设硬闸）。
    records = getattr(test_continuation_projection_scaling, "_reports", [])
    records.append(report)
    setattr(test_continuation_projection_scaling, "_reports", records)
