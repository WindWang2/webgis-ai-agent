# LEDGER

| 轮次 | 改动 | 验证 | 结果 |
|---|---|---|---|
| 0 | 建立 worktree、初始化 vendor pin v1.8.0、规划落盘 | origin/master=b828b3f90；vendor describe=v1.8.0 | 通过 |
| 1 | build-vendor-pi（缓存播种后唯一一次）、pi_doctor/预算/结构门基线 | 8 域 PASS；预算脚本 OK；结构门 7 passed 1 skipped | 通过 |
| 2 | 开局三读与两个只读审计 | 决策日志/合并/探测路径与参数超限清单明确；路径校正入账 | 通过 |
| 3 | WP1 参数护栏+压缩 | 9 个护栏用例绿；生产超限 22→0；network tier2 余量 1462→1522，multi 1189→1038（adaptive budget 同步扩大）；两道均 ≥1KB | 通过 |
| 4 | WP2 按需激活初版后修正强信号口径 | 裸 fresh 会吃光保留带且 structural 2 case 红；改为 declared/explicit 强信号后 11 个用例绿、structural 7p1s、预算报告余量不降 | 通过 |

## 2026-12-17 WP1/WP2 收口记账（commit 4d83af8a0）
- WP1：参数描述按参数个数分级上限 240/200/160 字符进入 `scripts/pi_tool_description_budget.py --check`；最长 5 个参数描述由 742/442/442/427/416 压缩到 239/239/237/236/234；超限项 0。验证：`tests/quality/test_param_description_guardrail.py` 9 passed；`tests/quality/test_tool_description_guardrail.py` 11 passed。
- WP2：tier-2 尾部候选仅在 declared-domain hit 或显式工具标识命中时按需消耗 reserve 激活；装不下如实 `not_activated` 披露。验证：`tests/unit/test_tool_catalog_on_demand_activation.py` 11 passed；`tests/quality/test_structural_perf_gates.py` 7 passed, 1 skipped，基线值未改。
- 预算后值：no_domain tier2 0/18432、dynamic 31677/32768；network tier2 16910/18432、dynamic 31503/32768；multi tier2 23538/24576、dynamic 31381/32768。证据：`budget.after_wp1.txt`。
- Ruff 注意：本 worktree `.venv` 无 ruff 模块；验收用 `/home/kevin/projects/webgis/webgis-ai-agent/.venv/bin/ruff`。

## 2026-12-17 WP3/WP4/WP5 实施记账（未提交段）
- WP3：新增 `app/services/chat/decision_log_index.py` SQLite 只读索引；fork-merge 两处读取与 portable export 改走索引。验证：`tests/unit/test_decision_log_index.py` 10 passed；`test_export_bundle_shape_and_fingerprint` / `test_roundtrip_fingerprint_stable` / `test_compare_same_family_allowed_and_counts` 3 passed。
- WP4：`artifact_registry.merge_session_artifacts` 增加三原因码与逐件 failures；fork-merge 报告加性 `artifacts_failed/artifacts_failure_counts/artifacts_skipped_conflicts`。验证：`tests/unit/test_fork_merge_artifact_failure_typing.py` 8 passed；`tests/unit/test_session_fork_merge.py` 23 passed（含新增 2 个服务端分型用例）。
- WP5：`record_surface_projection` 接收 session 身份，封闭探测会话不进生产 last-wins；pi_doctor 输出 `probe_samples`。验证：`tests/unit/test_pi_surface_metrics_probe_isolation.py` 6 passed。
- 回归修复：`spawn_subagent` 工具级说明恢复 13 个 role 的紧凑预算表；`test_spawn_tool_description_documents_role_budgets` + 参数/说明护栏 12 passed。
- 既有测试日期炸弹修复：`test_merge_decisions_appended_by_ts_with_source_annotation` 不再假设 fork 披露一定早于硬编码历史 ts，改为断言按 original_ts 升序的不变式。

## 2026-12-17 WP6 哨兵与文档记账
- 哨兵：`python scripts/pi_upstream_sentinel.py --from v1.8.0 --to main`；main=fd7f04d39（v1.10.0-2543，无正式 tag），协议四文档零 diff；隔离构建 PASS 56.84s、pi_doctor PASS（vendor WARN 为预期隔离口径）、契约 23 passed。报告落盘 `sentinel-v1.8.0-to-main-20261217.md`。
- 文档：`docs/PI_UPSTREAM_SENTINEL.md` §12；矩阵只改 C20 行与新增 §4.14；新增 ADR-0351；`PI_RUNTIME_CONTRACT.md` 新增 §24（含 WP1-WP5 契约）。

## 2026-12-17 WP7 验收中段记账
- 新增 pytest 子集第一版 46 用例连续两遍通过；加入 CLI 默认行为回归后为 47 用例，最终两遍证据见 `new-tests-round{1,2}.txt`。
- `tests/quality/test_structural_perf_gates.py`：7 passed, 1 skipped；结构基线值零改动。
- `python scripts/pi_tool_description_budget.py` 默认口径改为 check+report 后 exit 0；`query_local_poi.subtype` 再压缩 28 字符后，canonical network 余量 tier2=1522、dynamic=1293（12-15 波对照 1494/1273，均不更低）。
- `tests/integration/test_pi_vendor_contract.py` + `test_pi_schema_coercion_golden.py`：23 passed。
- `python scripts/pi_doctor.py`：7 域 PASS、runtime mode=native、surface 行含 `probe_samples=1`（首次终态运行早于 subtype 28 字符压缩；压缩只减小 schema，不影响 probe 隔离语义）。
