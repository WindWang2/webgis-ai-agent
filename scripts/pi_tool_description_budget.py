#!/usr/bin/env python
"""Pi 工具面预算治理脚本（ADR-0347 WP2/WP3 的 CLI 面）。

两道 schema 预算（tier-2 装入预算 / per-turn 动态面预算）的护栏与报告，
测量单一来源 = ``app/services/chat/pi_surface_budget_report.py``（与
pi_doctor surface 域 budget facts、pi-observability 端点、质量闸测试
同源，防漂移）。

用法：
  python scripts/pi_tool_description_budget.py             # 默认：护栏 + 两道预算报告
  python scripts/pi_tool_description_budget.py --check     # 说明长度护栏（违例 exit 1）
  python scripts/pi_tool_description_budget.py --report    # 两道预算占用/余量/挤出报告
  python scripts/pi_tool_description_budget.py --report --json

护栏上限（依据见 pi_surface_budget_report 模块 docstring）：
  tier-1 ≤ 512 字符（必发面；现存最大 propose_plan 的 ~1.2 倍）
  tier-2 ≤ 640 字符（≈ 18KB 预算的 3.5%；ADR-0347 压缩目标线）
  参数描述按参数个数分级：n≤5 ≤240、6–10 ≤200、n>10 ≤160（ADR-0351）

预算余量语义（ADR-0347 WP2）：装入保留带（贪心在 ``预算 − 1KB`` 收口）
→ ``预算 − 实际占用 ≥ 1KB`` 按构造成立（前置条件：前门 + proxy 入账
起点 ≤ 天花板；病理配置 ``预算 ≤ 1024`` 时天花板归零、动态面只剩前门
—— 回滚开关 ``..._RESERVE_KB=0`` 在场）；报告同时如实给出被挤出名单。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.tool_catalog import ToolCatalog

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

CANONICAL_CASES = {
    "no_domain_first_turn": "帮我分析一下当前地图上的数据情况",
    "network_turn": "帮我算一下从 A 到 B 的最短路径，看看开车多久能到",
    "multi_domain_turn": "对比成都各区县的医院分布热点，评估通勤可达性，并结合遥感 NDVI 影像",
}

#: 说明长度护栏的 canonical 面观测查询（与 structural gate 单域代表同源）。
GUARDRAIL_QUERY = CANONICAL_CASES["network_turn"]


def _build_report(catalog: "ToolCatalog") -> dict:
    from app.services.chat.pi_surface_budget_report import (
        description_inventory,
        dynamic_surface_budget_report,
        tier2_budget_report,
    )

    out: dict = {"cases": {}}
    for key, msg in CANONICAL_CASES.items():
        t2 = tier2_budget_report(catalog, msg, session_id="budget-cli",
                                 turn_id=f"t-cli-{key}")
        dyn = dynamic_surface_budget_report(msg, session_id="budget-cli",
                                            turn_id=f"t-cli-{key}")
        out["cases"][key] = {"tier2": t2, "dynamic": dyn}
    inv = description_inventory(catalog.registry)
    inv.sort(key=lambda x: (-x["description_chars"], x["name"]))
    out["description_top"] = inv[:15]
    from app.services.chat.pi_surface_budget_report import (
        param_description_inventory,
    )

    param_inv = param_description_inventory(catalog.registry)
    param_inv.sort(key=lambda x: (-x["description_chars"], x["name"], x["param"]))
    out["param_description_top"] = param_inv[:15]
    return out


def _format_param_violation(violation: dict) -> str:
    """参数护栏违例的单行可读提示（哪个工具的哪个参数、超出多少）。"""
    return (
        f"OVER  {violation['name']}.{violation['param']} "
        f"(tier-{violation['tier']}): "
        f"{violation['description_chars']} chars > limit {violation['limit_chars']} "
        f"→ 截断到 {violation['limit_chars']}（超 {violation['over_by_chars']}）"
    )


def _guardrail_check(catalog: "ToolCatalog") -> tuple[int, list[str]]:
    from app.services.chat.pi_surface_budget_report import (
        description_guardrail_violations,
        param_description_guardrail_violations,
        tier2_budget_report,
    )

    violations = description_guardrail_violations(catalog.registry)
    param_violations = param_description_guardrail_violations(catalog.registry)
    lines: list[str] = []
    for v in violations:
        lines.append(
            f"OVER  {v['name']} (tier-{v['tier']}): "
            f"{v['description_chars']} chars > limit {v['limit_chars']} "
            f"→ 截断到 {v['limit_chars']}（超 {v['over_by_chars']}）")
    lines.extend(_format_param_violation(v) for v in param_violations)
    if violations or param_violations:
        rep = tier2_budget_report(catalog, GUARDRAIL_QUERY,
                                  session_id="budget-cli",
                                  turn_id="t-cli-guard")
        if rep.get("available"):
            evicted = rep.get("evicted", [])[:8]
            lines.append(
                "RISK  canonical 面当前被挤出（说明继续变长会扩大挤出面）："
                + (", ".join(evicted) if evicted else "（无）"))
    return (1 if violations or param_violations else 0), lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="说明长度护栏（违例 → 非零退出 + 可读提示）")
    parser.add_argument("--report", action="store_true",
                        help="两道预算的占用/余量/被挤出名单报告")
    parser.add_argument("--json", action="store_true",
                        help="--report 以 JSON 输出（前端可直接读取）")
    args = parser.parse_args()
    if not args.check and not args.report:
        # 验收/手工默认调用不带 flag：给出最有用的只读事实面（护栏 +
        # 两道预算报告），而不是只打印帮助后 exit 2。显式 flag 行为不变。
        args.check = True
        args.report = True

    from app.services.chat.pi_surface_budget_report import fresh_catalog

    catalog = fresh_catalog()
    rc = 0
    guardrail_doc: dict | None = None
    if args.check:
        rc, lines = _guardrail_check(catalog)
        if args.json:
            from app.services.chat.pi_surface_budget_report import (
                description_guardrail_violations,
                param_description_guardrail_violations,
            )

            guardrail_doc = {
                "ok": rc == 0,
                "violations": description_guardrail_violations(
                    catalog.registry),
                "param_violations": param_description_guardrail_violations(
                    catalog.registry),
            }
        # ADR-0355 WP5：JSON 模式下 stdout 只能是机器文档；护栏的
        # 人类可读诊断/状态不丢弃，统一改道 stderr。非 JSON 形态不变。
        human_out = sys.stderr if args.json else sys.stdout
        if lines:
            print("\n".join(lines), file=human_out)
        print("description guardrail: "
              + ("FAIL" if rc else "OK (tier1<=512, tier2<=640; param<=240/200/160 chars)"),
              file=human_out)
        if not args.report:
            if args.json and guardrail_doc is not None:
                print(json.dumps(guardrail_doc, ensure_ascii=False, indent=2))
            return rc
    if args.report:
        report = _build_report(catalog)
        if args.json:
            # 机器可读输出恒为**单个** JSON 文档（ADR-0353 WP6②）：check+report
            # 同时启用（显式或默认无 flag）时合并为 {ok, violations,
            # param_violations, report}，不再先后打印两段 JSON。
            if guardrail_doc is not None:
                print(json.dumps({**guardrail_doc, "report": report},
                                 ensure_ascii=False, indent=2))
            else:
                print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            for key, case in report["cases"].items():
                t2, dyn = case["tier2"], case["dynamic"]
                if t2.get("available"):
                    print(f"[{key}] tier2   used={t2['used_chars']:>6}/"
                          f"{t2['budget_chars']} headroom="
                          f"{t2['headroom_chars']:>6} packed={t2['packed_count']} "
                          f"evicted={t2['evicted_count']}")
                if dyn.get("available"):
                    print(f"[{key}] dynamic used={dyn['used_chars']:>6}/"
                          f"{dyn['budget_chars']} headroom="
                          f"{dyn['headroom_chars']:>6} dropped={dyn['dropped_count']}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
