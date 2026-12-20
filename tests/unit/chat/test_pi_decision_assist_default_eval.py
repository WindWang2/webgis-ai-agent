"""WP5 决策辅助缺省值离线对照评估（ADR-0353）。

任务书判据（预设阈值，评估结论随数据写进 docs/PI_RUNTIME_CONTRACT.md §15）：
- **一致率**不低于关闭传输时 —— 操作化为两条：
  (a) 规则回归 = 0：开启传输后的最终任务，要么等于确定性胜者，要么是其
      ``(specificity, span)`` 全序平级同伴（``apply_task_choice`` 闸语义的
      经验验证）；
  (b) 朴素任务一致率（开关两侧最终任务逐案相同）如实报告。
- **回落率**不高于既定上限（本评估取 ≤ 0.20）：``decision_assist_unavailable``
  计数 / 出题数；失败注入子集单列（构造上 100% 回落，诚实通道验证）。
- **额外耗时有界**（本评估取 p95 ≤ 200 ms，stub 延迟 30/60 ms；生产传输
  另有 10s 硬截止）。

语料（真实查询 = wiring 测试同源 + canonical/journey 同源；合成全平级 =
规则表刻意特异、真实查询无全平级的补充桶）：
- 15 条真实查询（WP1 成本边界后均不应出题：7 条 ≥2 候选但规则可裁决 /
  6 条唯一胜者 / 2 条零候选）
- 4 条合成全平级（monkeypatch ``decide_task``）：同胜者 / 平级采纳 /
  越集拒绝 / 低置信回落
- 4 条失败注入（malformed / exception / unavailable / 低置信）落在合成
  全平级决策点（真实查询按设计零调用，不能作为注入分母）

对照臂：A = ``enabled=False``（现状缺省：传输不装配、零触达）；B =
``enabled=True`` + 行为化 stub 传输。两臂同事件循环顺序执行，逐案计时。

数据快照落盘：``planning/GOAL-20261218-P6-PI-V1-10-UPGRADE/decision_assist_eval.json``
（由同一 :func:`run_evaluation` 生成，测试断言阈值，文档引用数据）。
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from app.services.chat import pi_decision as pd
from app.services.chat.pi_decision_wiring import assist_map_request_intent
from app.services.gis_harness.intent import resolve_map_request_intent

REPO_ROOT = Path(__file__).resolve().parents[3]

# ── 语料 ────────────────────────────────────────────────────────────

#: 真实查询（decide_task 实证分布见 DECISIONS.md WP5 节探针表）。
REAL_QUERIES: list[str] = [
    # ≥2 候选但规则可裁决（WP1 起不出题；成本边界阴性对照）
    "某区域学校可达性与服务范围变化分析",
    "成都各区小学密度每平方公里，有哪些风险",
    "对比成都各区县的医院分布热点，评估通勤可达性，并结合遥感 NDVI 影像",
    "找出洪水高风险区并给出疏散路线",
    "查一下这个流域的降雨量和径流变化趋势",
    "标记出所有在建工地并评估噪声影响范围",
    "对比两个商圈的人流量和业态构成",
    # 唯一胜者（候选 <2 → 不出题 not_applicable）
    "成都小学分布",
    "北京小学分布",
    "帮我算一下从 A 到 B 的最短路径，看看开车多久能到",
    "展示这十年间该区域的地表覆盖变化",
    "评估新地铁站对周边居民出行的影响",
    "生成区域人口密度分级专题图",
    # 零候选（不出题）
    "帮我分析一下当前地图上的数据情况",
    "分析城市热岛效应与绿地覆盖的关系",
]

TIE_A = ("r_a", "accessibility_analysis", 30, 3)
TIE_B = ("r_b", "change_detection", 30, 3)  # 与 A 全平级（同 spec 同 span，异任务；
# 任务值取真实字面量 —— MapRequestIntent.task 是封闭词表，合成候选只造
# (spec, span) 平级，不造词表外任务）


def _synthetic_tie_decide_task(query: str):
    """全平级合成裁决（真实规则表刻意特异，全平级只能合成构造）。"""
    from app.services.gis_harness.intent_semantic import TaskDecision

    return TaskDecision(task="accessibility_analysis", fallback=False,
                        matched_rules=["r_a"], candidates=[TIE_A, TIE_B])


# ── 行为化 stub 传输 ────────────────────────────────────────────────

class ScriptedTransport:
    """确定性 stub：按 case 脚本回固定答案，延迟可配。"""

    def __init__(self, *, choice: str = "accessibility_analysis", confidence: float = 0.9,
                 latency_s: float = 0.03, behavior: str = "ok") -> None:
        self.choice = choice
        self.confidence = confidence
        self.latency_s = latency_s
        self.behavior = behavior
        self.calls = 0

    async def classify(self, model_ref, context):
        self.calls += 1
        if self.latency_s:
            await asyncio.sleep(self.latency_s)
        if self.behavior == "exception":
            raise RuntimeError("stub transport exploded")
        if self.behavior == "unavailable":
            raise pd.DecisionTransportUnavailable("stub unavailable")
        questions = context["questions"]
        (key, question), = questions.items()
        if question["type"] == "choice":
            answer: dict[str, Any] = {"type": "choice", "choice": self.choice,
                                      "probabilities": {self.choice: self.confidence},
                                      "confidence": self.confidence}
        else:
            answer = {"type": "bool",
                      "probability": self.confidence}
        payload = {"stopReason": "stop",
                   "answers": {key: answer},
                   "responseId": f"resp-eval-{self.calls}",
                   "usage": {"totalTokens": 7}}
        if self.behavior == "malformed":
            payload = {"stopReason": "stop", "answers": {}}  # 缺答案键
        return payload


def _assist(transport, *, enabled: bool) -> pd.DecisionAssist:
    return pd.DecisionAssist(transport, enabled=enabled,
                             model_ref="stub/classifier")


def _resolve(query: str):
    return resolve_map_request_intent(query, record_metrics=False)


def _run_case(query: str, *, transport, enabled: bool,
              monkeypatch_decide=None) -> dict[str, Any]:
    intent = _resolve(query)
    t0 = time.perf_counter()
    new_intent, meta = asyncio.run(assist_map_request_intent(
        query, intent, assist=_assist(transport, enabled=enabled)))
    wall_ms = (time.perf_counter() - t0) * 1000.0
    entry = meta["assists"][0] if meta["assists"] else None
    return {
        "query": query,
        "deterministic_task": intent.task,
        "final_task": new_intent.task,
        "wall_ms": round(wall_ms, 2),
        "status": (entry or {}).get("status"),
        "reason_code": (entry or {}).get("reason_code"),
        "applied": bool((entry or {}).get("applied")),
        "unavailable": "decision_assist_unavailable" in (entry or {}),
        "asked": entry is not None and entry.get("reason_code") != pd.REASON_NOT_APPLICABLE,
        "transport_calls": int(getattr(transport, "calls", 0)),
    }


def _viable_tied_tasks(candidates) -> set[str]:
    """decide_task 候选中规则前两元无法区分的最高键任务集。"""
    best: dict[str, tuple[int, int]] = {}
    order: list[str] = []
    for _rule_id, task, spec, span in candidates:
        if task not in order:
            order.append(task)
        key = (int(spec), int(span))
        if task not in best or key > best[task]:
            best[task] = key
    if not best:
        return set()
    top = max(best.values())
    return {task for task in order if best[task] == top}


def run_evaluation() -> dict[str, Any]:
    """跑完整对照（两臂），返回指标 dict（测试断言阈值，文档引用数据）。

    ADR-0355 起真实语料是**成本边界阴性对照**：当前规则表可裁决/唯一/
    零候选，预期真实分类调用为 0。健康、失败注入与延迟指标因此必须落
    在合成全平级决策点（唯一应真实 classify 的形态）上，否则分母为 0
    会把「没有发生调用」误读成「没有回落」。
    """
    real_b: list[dict[str, Any]] = []
    real_a: list[dict[str, Any]] = []
    from app.services.gis_harness import intent_semantic as semantic

    for query in REAL_QUERIES:
        winner = semantic.decide_task(query).task
        transport = ScriptedTransport(choice=winner)
        real_b.append(_run_case(query, transport=transport, enabled=True))
        real_a.append(_run_case(query, transport=ScriptedTransport(choice=winner),
                                enabled=False))

    # 合成全平级桶：monkeypatch decide_task（wiring 函数内 import module，
    # 属性查表发生在调用时 → 补丁模块属性即生效）。
    original = semantic.decide_task
    semantic.decide_task = _synthetic_tie_decide_task
    try:
        healthy_tie_cases = [
            ("合成平级-同胜者", ScriptedTransport(choice="accessibility_analysis")),
            ("合成平级-采纳", ScriptedTransport(choice="change_detection")),
        ]
        safety_tie_cases = [
            ("合成平级-越集拒绝", ScriptedTransport(choice="distribution_overview")),
            ("合成平级-低置信回落", ScriptedTransport(choice="change_detection",
                                                     confidence=0.2)),
        ]
        tie_cases = healthy_tie_cases + safety_tie_cases
        tie_b: list[dict[str, Any]] = []
        tie_a: list[dict[str, Any]] = []
        for name, transport in tie_cases:
            tie_b.append(_run_case(name, transport=transport, enabled=True))
            tie_a.append(_run_case(name, transport=ScriptedTransport(),
                                   enabled=False))

        # 失败注入桶（WP1 起必须落在合成可裁决缺失点；真实查询按设计零调用，
        # 若继续用真实查询会把 not_applicable 误计成「未回落」）。
        inj_cases = [
            ("注入-malformed", ScriptedTransport(behavior="malformed")),
            ("注入-exception", ScriptedTransport(behavior="exception")),
            ("注入-unavailable", ScriptedTransport(behavior="unavailable")),
            ("注入-低置信", ScriptedTransport(choice="accessibility_analysis",
                                             confidence=0.2)),
        ]
        inj_b = [_run_case(name, transport=t, enabled=True)
                 for name, t in inj_cases]
    finally:
        semantic.decide_task = original

    asked_real_b = [c for c in real_b if c["asked"]]
    real_classification_calls = sum(c["transport_calls"] for c in real_b)
    by_query_a = {c["query"]: c for c in real_a}
    by_tie_a = {c["query"]: c for c in tie_a}

    # (a) 规则回归 = 0：B 的最终任务必须仍在规则最高键闭集内（确定性胜者
    # 或其 (spec,span) 全平级同伴）。真实桶按真实 decide_task 重算；合成桶
    # 的合法闭集就是 TIE_A/TIE_B。
    regressions: list[str] = []
    for c in real_b:
        decision = semantic.decide_task(c["query"])
        allowed = _viable_tied_tasks(decision.candidates) or {c["deterministic_task"]}
        if c["final_task"] not in allowed:
            regressions.append(
                f"{c['query']}: {c['deterministic_task']} -> {c['final_task']}")
    synthetic_allowed = {TIE_A[1], TIE_B[1]}
    for c in tie_b:
        if c["final_task"] not in synthetic_allowed:
            regressions.append(
                f"{c['query']}: {c['deterministic_task']} -> {c['final_task']}")

    naive_consistency = sum(
        1 for c in real_b
        if c["final_task"] == by_query_a[c["query"]]["final_task"]) / len(real_b)
    applied_changes_real = [c["query"] for c in real_b if c["applied"]]
    applied_changes_tie = [c["query"] for c in tie_b if c["applied"]]

    healthy_b = tie_b[:len(healthy_tie_cases)]
    healthy_unavailable = [c for c in healthy_b if c["unavailable"]]
    inj_unavailable = [c for c in inj_b if c["unavailable"]]

    real_latency_deltas = sorted(
        c["wall_ms"] - by_query_a[c["query"]]["wall_ms"] for c in real_b)
    decision_latency_deltas = sorted(
        c["wall_ms"] - by_tie_a[c["query"]]["wall_ms"] for c in healthy_b)

    def _pct(p: float, xs: list[float]) -> float:
        if not xs:
            return 0.0
        i = min(len(xs) - 1, max(0, int(round(p * (len(xs) + 1))) - 1))
        return round(xs[i], 2)

    return {
        "corpus": {"real": len(REAL_QUERIES),
                   "asked": len(asked_real_b),  # 历史口径：真实查询出题数
                   "real_asked": len(asked_real_b),
                   "real_classification_calls": real_classification_calls,
                   "synthetic_tie": len(tie_b),
                   "synthetic_healthy": len(healthy_b),
                   "injected": len(inj_b)},
        "consistency": {
            "regressions": regressions,
            "naive_task_identity": round(naive_consistency, 4),
            "applied_changes_real": applied_changes_real,
            "applied_changes_synthetic_tie": applied_changes_tie,
        },
        "fallback": {
            "healthy_unavailable": len(healthy_unavailable),
            "healthy_rate": round(len(healthy_unavailable) / len(healthy_b), 4)
            if healthy_b else 0.0,
            "healthy_denominator": len(healthy_b),
            "injected_unavailable": len(inj_unavailable),
            "injected_rate": round(len(inj_unavailable) / len(inj_b), 4),
        },
        "latency_ms": {
            # 兼容历史字段：p50/p95/max 是「可真实 classify 的决策点」相对
            # A 臂的额外耗时；real_* 是 WP1 后真实语料残余开销（应近零）。
            "p50": _pct(0.5, decision_latency_deltas),
            "p95": _pct(0.95, decision_latency_deltas),
            "max": round(max(decision_latency_deltas), 2)
            if decision_latency_deltas else 0.0,
            "real_p50": _pct(0.5, real_latency_deltas),
            "real_p95": _pct(0.95, real_latency_deltas),
            "measurement": "synthetic_full_tie_decision_points",
            "stub_latency_s": 0.03,
        },
        "real_query_detail": [
            {"query": c["query"], "asked": c["asked"], "status": c["status"],
             "reason_code": c["reason_code"], "final_task": c["final_task"],
             "unavailable": c["unavailable"],
             "transport_calls": c["transport_calls"]}
            for c in real_b
        ],
        "synthetic_tie_detail": [
            {"query": c["query"], "asked": c["asked"], "status": c["status"],
             "reason_code": c["reason_code"], "final_task": c["final_task"],
             "unavailable": c["unavailable"], "applied": c["applied"],
             "transport_calls": c["transport_calls"]}
            for c in tie_b
        ],
        "injected_detail": [
            {"query": c["query"], "asked": c["asked"], "status": c["status"],
             "reason_code": c["reason_code"], "final_task": c["final_task"],
             "unavailable": c["unavailable"],
             "transport_calls": c["transport_calls"]}
            for c in inj_b
        ],
    }


# ── 阈值断言（预设判据；数据快照由 scripts 侧同一函数落盘） ──────────

THRESHOLDS = {
    "regressions": 0,          # 规则回归必须为 0
    "healthy_fallback_rate": 0.20,
    "injected_fallback_rate": 1.0,   # 失败注入必须 100% 回落（诚实通道）
    "added_latency_p95_ms": 200.0,
}


def test_decision_assist_offline_ab_evaluation() -> None:
    metrics = run_evaluation()

    # (a) 一致率：规则回归 = 0
    assert metrics["consistency"]["regressions"] == [], (
        f"rule regressions must be empty: {metrics['consistency']['regressions']}")
    # 出题口径的朴素一致率（当前规则表无全平级 → 应为 1.0；若规则表演进
    # 产生全平级，此值可 <1.0，但 regressions==0 恒为闸语义下界）
    assert metrics["consistency"]["naive_task_identity"] >= 1.0

    # WP1 成本边界：真实语料（规则可裁决/唯一/零候选）必须零真实分类调用。
    assert metrics["corpus"]["real_asked"] == 0
    assert metrics["corpus"]["real_classification_calls"] == 0

    # (b) 回落率：健康 stub ≤ 上限；失败注入 = 100%（诚实回落）
    assert metrics["fallback"]["healthy_rate"] <= THRESHOLDS["healthy_fallback_rate"]
    assert metrics["fallback"]["injected_rate"] == THRESHOLDS["injected_fallback_rate"]

    # (c) 额外耗时：p95 有界
    assert metrics["latency_ms"]["p95"] <= THRESHOLDS["added_latency_p95_ms"], (
        f"p95 {metrics['latency_ms']['p95']}ms > {THRESHOLDS['added_latency_p95_ms']}ms")

    # 已知事实（当前规则表）：真实查询零采纳翻转（全平级不存在，闸按设计
    # 拒绝/恒等）；合成全平级桶的采纳路径应恰好 1 例（平级采纳 case）——
    # 记录性断言，规则表演进时由 DECISIONS.md 同步修订
    assert metrics["consistency"]["applied_changes_real"] == []
    assert metrics["consistency"]["applied_changes_synthetic_tie"] == ["合成平级-采纳"]

    # 数据快照（文档引用的受管事实）：**仅在缺席时落盘**（ADR-0353 review
    # P1-2）—— 计时数字天然抖动，仓库内快照是提交时点的证据，测试重复
    # 运行不得覆写（否则文档引用数字与快照漂移）。刷新 = 删除文件后重跑。
    snapshot = REPO_ROOT / ("planning/GOAL-20261219-P6-PI-DECISION-COST-EGRESS-INDEX/"
                            "decision_assist_eval.json")
    if not snapshot.exists():
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        snapshot.write_text(json.dumps(
            {"thresholds": THRESHOLDS, "metrics": metrics},
            ensure_ascii=False, indent=1), encoding="utf-8")
