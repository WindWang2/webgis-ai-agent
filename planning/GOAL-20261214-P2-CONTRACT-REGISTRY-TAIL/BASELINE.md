# BASELINE — P2 契约与注册表收口（2026-12-14）

- 基线提交：origin/master `8e78987a1`（Merge PR #2438），worktree `../wt-20261214-p2`，分支 `zcode/p2-contract-registry-tail-20261214-8e78987a`。
- 失败清单来源：run 49074182547（提交 `d018321bb`，早于 #2438 三个 first-parent 提交）。#2438 是否已修复以本 worktree 定向复核为准。

## 定向复核结果（开局扫描，2026-12-14，均在 wt-20261214-p2）

| 文件 | 结果 | 备注 |
|---|---|---|
| tests/unit/gis_tool_conformance/test_live_registry_audit.py | ❌ 1 failed, 5 passed | `test_live_registry_completeness_ratchet`: binding_unbacked **256 > ceiling 254**（旧值 257>255；#2438 双向下调仍未收敛） |
| tests/unit/gis/test_g02_science_oracles.py | ✅ 22 passed | #2438 已修（旧：算法契约数 255 vs 实际 274） |
| tests/test_import_boundaries.py | ✅ 17 passed | #2438 已修（portable_session 依赖 app.api.routes） |
| tests/test_prompt_tool_name_integrity_438.py | ✅ 4 passed | #2438 已修（input_refs 未注册） |
| tests/unit/test_audit4_catalog_and_discovery.py | ✅ 15 passed | #2438 已修（tier-2 schema 增量 20785>18432）→ WP3 第二项塌缩为复核 |
| tests/unit/test_pi_abi_adversarial.py | ✅ 13 passed | #2438 已修（工具面 vs kill-switch dump） |
| tests/test_critical_auth_hardening.py | ✅ 12 passed | #2438 已修（tier3 400/403） |
| tests/quality/test_findings_ratchet_gate.py | ✅ 14 passed | WP2：43 条 finding（27/11/4/1）已被 #2438 内提交 `412f62cbf` 全部清账，基线 TOOL_UNTESTED 8→0、ALGO_HEAVY_NO_VARIANTS 1→0、min_behavioral_dispatch 163→347。无待办 |
| tests/quality/test_structural_perf_gates.py | ❌ 1 failed, 6 passed, 1 skipped | `multi_domain_turn` **39467 > 39459**（d018321bb 时为 39469，#2438 减 2 字符仍差 8） |
| tests/unit/gis_harness/representation_binding/test_binding_taxonomy.py | ✅ 15 passed | #2438 改 taxonomy.py 已覆盖三 intent 条目 |
| tests/unit/gis_harness/test_workflow_guards.py | ✅ 17 passed | recipes 指纹已一致 |
| tests/unit/test_pi_surface_metrics.py | ✅ 6 passed | 「把地图导出成图片」→ finalize_display 已可达 |
| rg dict[str,Any] portable_session.py | ❌ **11 处** | L145,152,160,173,216,236,277,287,307,388,394 |

## 结论

真正待修三件：WP1 残余（binding_unbacked −2）、WP3（multi_domain_turn −8 字符或按规则刷新）、WP6（11 处类型化）。
