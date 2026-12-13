# PLAN — GOAL-20261212-P5-PI-SESSION-FORK-ATTRIBUTION-ADAPTIVE-TIER2

基线 origin/master `55aff956c` · vendor pin v1.8.0（gitlink `867444aa6`）· ADR-0342

## 工作包 → 文件 → 测试

| WP | 交付 | 文件 | 测试 |
|---|---|---|---|
| WP1 | provider 切换归属链（显式参数 > RuntimeContext > 带外作用域 > 空串）+ 台账三桶 + attributed_ratio | `app/services/chat/model_runtime/routing.py`、`session_model_views.py`（pi-observability 加性键）、`scripts/pi_doctor.py`（surface 域 JSONL 扫描） | `tests/unit/chat/test_pi_provider_switch_attribution.py`（5）+ `test_pi_observability_endpoint.py` 断言扩展 |
| WP2 | 决策摘要分页全量（pages 游标链）+ 导入游标校验 + truncated 仅显式限制 | `app/services/chat/portable_session.py` | `tests/unit/chat/test_decision_summary_full_scan.py`（12） |
| WP3 | POST /chat/sessions/{id}/fork：检查点继承 + revalidate + 用量起点清零 + 决策日志分叉点 + 幂等 | `app/services/chat/session_fork.py`（新）、`continuation_checkpoint.py`（at_turn/_fork_inherited_payload/第 4 入口/inspect turn_id）、端点 + schema | `tests/unit/test_session_fork.py`（9） |
| WP4 | GET .../fork-compare：族判定 + 决策/用量成本/检查点差异 | 同上 | `tests/unit/test_session_fork.py`（4） |
| WP5 | tier2 预算按相关域自适应（base + (n-1)×2KB ≤ +6KB；双 env 回退） | `app/services/tool_catalog.py`（仅预算逻辑） | `tests/unit/test_tool_catalog_adaptive_tier2.py`（6）+ 结构门重锚（仅 multi_domain chars 36210→39459） |
| WP6 | chaos 五类 ×3→×11 + armed 线上样本落盘用例 | `fallback_signal_corpus.py`、`tests/integration/test_continuation_real_provider.py` | `test_fallback_signal_precision.py`（10）+ armed 门 offline skip |
| WP7 | 哨兵复跑 v1.8.0→main + →v1.10.0（六步评估；pin/floor 不动） | `docs/PI_UPSTREAM_SENTINEL.md` §8 + planning 两份报告原文 | 哨兵内置隔离构建/doctor/契约 23 passed |
| WP8 | doctor fork_seam + attributed_ratio；矩阵 C20+§4.11；ADR-0342；契约 §21；哨兵 §9 | `scripts/pi_doctor.py`、三份 docs、ADR | pi_doctor 六域 PASS 实测 |

## 前端

- `continuation-panel.tsx`：fork 动作（forkTurnId prop → POST /fork；结果 typed 呈现）；
- `pi-observability-panel.tsx`：归属率行 + unknown 明示；
- i18n：`frontend/messages/{zh-CN,en-US}/chat.json` 各 +8 键；
- vitest：两面板测试文件 +5（全量套件 7331 绿）。

## 验收命令映射（Oracle）

见目标验收清单；全部在本 worktree 实跑，结果见 PR_BODY 与 LEDGER。
