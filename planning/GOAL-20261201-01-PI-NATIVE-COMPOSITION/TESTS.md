# TESTS — GOAL-20261201-01-PI-NATIVE-COMPOSITION

环境：worktree `.venv`（py3.12, uv）；vendor/pi 已构建（pin fb0fe82, doctor 全 PASS）；
命令均加 `JWT_SECRET_KEY=ci-test-secret-key-32-chars-ok`（与 ci-local 对齐）。

## 已执行（证据）

| 日期 | 命令 | 结果 |
|---|---|---|
| 2026-12-02 | `python scripts/pi_doctor.py`（live probe） | 全 PASS（vendor/build/extension/surface/rpc/env；capabilities 16/16；652 tools；native 7/7；abi v3） |
| 2026-12-02 | `pytest tests/unit/test_pi_composition_tracker.py -q --no-cov` | 40 passed（资格/树/预算/边界/receipts/journal 重建） |
| 2026-12-02 | `pytest tests/unit/test_pi_event_mapper.py -q --no-cov` | 27 passed（含新增 depth/summary 投影） |
| 2026-12-02 | `pytest tests/test_pi_composition_dispatch.py -q --no-cov` | 9 passed（真实 dispatch 接线、nested 拒绝、深度预算、失败重试） |
| 2026-12-02 | `pytest tests/test_pi_composition_adversarial.py -q --no-cov` | 7 passed（跨会话伪造父/预算 env 越权/拒绝洪水/畸形 id/闸序） |
| 2026-12-02 | `python tests/benchmarks/bench_pi_composition_overhead.py` | ceilings_ok=true；20 子调用树 register+complete p50=16.3µs/p95=27.6µs；summary p50=10.5µs；envelope p50=5.3µs；summary=375B；classify=5.5–6.3µs |
| 2026-12-02 | 邻接回归：`pytest tests/unit/test_pi_event_mapper.py tests/unit/test_pi_composition_tracker.py tests/test_pi_composition_dispatch.py tests/test_pi_status_fail_closed.py tests/test_pi_bridge_lock.py tests/test_pi_multipod_contract.py -q --no-cov` | 81 passed |

## 待执行（终验）

- [ ] 前端（subagent B）：message-reducer/tool-call-card vitest + tsc + eslint
- [ ] 旅程（subagent A）：`PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_composition_journeys.py -q --no-cov`
- [ ] `scripts/ci-local.sh --fast`（ruff + mypy + debt ratchet + eslint + tsc + vitest）
- [ ] 相关 full lane：Pi integration 子集（stub journeys / g29 / capability epoch 回归）
- [ ] `git diff --check`；`git status` 清洁（仅预期文件）

## 第二轮证据（2026-12-02，续作后）

| 命令 | 结果 |
|---|---|
| `pytest tests/unit/test_pi_composition_tracker.py tests/unit/test_pi_event_mapper.py tests/test_pi_composition_dispatch.py tests/test_pi_composition_adversarial.py -q --no-cov` | 82 passed（含双源注册/provisional 父/预算嵌套语义） |
| `python tests/benchmarks/bench_pi_composition_overhead.py` | ceilings_ok=true；20 子调用 register+complete p50=16.3µs；summary p50=10.5µs；summary 375B |
| `PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_stub_llm_journeys.py`（独跑） | 1 passed（37s）—— 首次与旅程 subagent 并发跑时端口/线程竞争失败；vendor journey 测试必须串行执行 |
| `pytest tests/test_pi_composition_dispatch.py` 邻接 `test_pi_status_fail_closed/test_pi_bridge_lock/test_pi_multipod_contract` | 81 passed（更早批次）/ 后续 82 通过含新用例 |
| 前端 `vitest run lib/chat/message-reducer.test.ts components/chat/tool-call-card.composition.test.tsx --maxWorkers=1` | 39 passed |
| 前端 eslint（改动 6 文件 + canonical 类型） | exit 0（--max-warnings 0） |
| 前端 `pnpm run typecheck` | 仅既有错误：`e2e/journeys/j28-query-views.journey.ts` 3 处（clean base 复现一致；文件与 origin/master 逐字节相同，最后由 d829c4f36 合入） |

## 既有失败基线（clean base `bdda4a03c` 同命令复现，非本线引入）

| 门禁 | clean base 结果 | 本线结果 | 结论 |
|---|---|---|---|
| `ruff check app/ tests/ scripts/ main.py manage.py`（ruff 0.16.8，CI pin） | 25 errors（18 fixable，均为既有测试文件 F401 等） | 25 errors，同一集合 | 既有；本线文件 0 错 |
| `python -m mypy` | 1 error（app/core/tenancy.py:149） | 同 | 既有 |
| `python scripts/debt_ratchet.py check` | exit 1（god_modules registry/remote_sensing/advanced_spatial 超 slack） | 同 | 既有（基线陈旧） |
| `python scripts/check_dependency_bounds.py` | FAIL 5 处（pypdf lock 漂移等） | 同 | 既有 |
| `pytest tests/unit/test_pi_abi_adversarial.py tests/unit/test_pi_surface_metrics.py` | 2 failed（kill-switch dump 漂移 webgis_query_view_delete；golden surface 选择面漂移） | 同 | 既有 |
| import boundaries | print_layout_schema.py 2 处（#2315 引入） | 同 | 既有 |

## 扩展既有失败矩阵（`pytest tests/unit -k pi_` 全批 4 failures，全部 clean-base 同源）

| 测试 | base 结果 | 本线结果 | 定性 |
|---|---|---|---|
| `api_contract/test_response_model_coverage.py::test_all_json_endpoints_have_response_model` | fail | fail | 既有（端点漂移） |
| `test_brief_tools.py`（7 failed 含 PiAdapterChain） | 7 failed | 7 failed，FAILED 集合 diff 为空 | 既有 |
| `test_pi_abi_adversarial.py::test_kill_switch_dump_and_surface_match_master` | fail | fail | 既有（`webgis_query_view_delete` 面漂移） |
| `test_pi_surface_metrics.py::test_golden_surface_quality_gate` | fail | fail | 既有（选择器面漂移） |

批内其余：1181 passed / 6 skipped / 1 xfailed。

## WP09 旅程实测（真实 vendor + stub LLM，`PI_JOURNEY_E2E=1`）

命令：
```
PI_JOURNEY_E2E=1 JWT_SECRET_KEY=ci-test-secret-key-32-chars-ok LLM_API_KEY=test-key-not-real \
.venv/bin/python -m pytest tests/integration/test_pi_composition_journeys.py -q --no-cov
```
结果：`1 passed`（43–65s，含并发负载）；缺失 `PI_JOURNEY_E2E=1` → 显式 skip。

- J1：codemode + buffer_analysis/spatial_stats；子事件 `parent_tool_call_id=call_j1`、`depth=1`；`composition_summary={parents:1,nested_calls:2,nested_ok:2,...}`；oracle `Buffered 3 features by 1000.0m`/`Total features: 3`；真实 ref `ref:geojson-9ebb05af0e9c4122`。
- J2：ref 链（子2消费子1 ref）→ `Total features: 3`；`nested_ok=2`。
- J3：一失败（vendor schema 缺 `distance`）一成功；`nested_failed=1,nested_ok=1,incomplete=false`（脚本 catch 语义，注释说明）。
- J4：嵌套 `webgis_component_update` → `MUTATING_NESTED_REJECTED` + `top level` 指引；MapSpec 前后逐字节相同；`nested_rejected==1`（双源幂等锁定）。
- J5：深度预算（模拟，verdict `simulated=true`；vendor 不能 codemode 嵌 codemode）：真实 HTTP 回调 + 真 turn token + 真 tracker → depth-2 `COMPOSITION_DEPTH_EXCEEDED`，summary `incomplete_reason` 一致。
- J6：跨 turn 复用 J1 ref → `nested_ok=1`、`Total features: 3`。
- 纯文本 turn：`task_complete` 无 `composition_summary`。
- 负面控制：`PI_NATIVE_DISCOVERY=0` → J1 失败（断言非 vacuous）。

## 前端全量 test:ci 与 clean-base 对照

- 本线（两轮，一次并发、一次独占）：`Test Files 12 failed | 713 passed`，
  `Tests 52 failed | 6661 passed | 1 expected fail`。
- clean base（同 12 个失败文件单独跑）：`11 failed | 1 passed（12 files）`，
  `51 failed | 73 passed`；唯一差异 `test/maplibre-mock-surface.test.ts`
  在 base 通过、在本线全量中 33.7s 超时 —— 单独复跑本线 5.3s 全过（并发负载
  超时，非代码差异）。其余 11 文件失败集合与 base 完全一致（map-panel 系、
  geoai、topology、carto-ir golden、changed-lanes `j51-batch-run` 未登记等，
  均为既有 master 漂移）。

### 前端全量终判（同命令 `pnpm run test:ci`，clean base vs 本线）

- base `bdda4a03c`：`Test Files 12 failed | 712 passed (724)`，
  `Tests 52 failed | 6655 passed | 1 expected`。
- 本线 `272ebba56`（第三次空闲机重跑）：`12 failed | 713 passed (725)`，
  `52 failed | 6661 passed | 1 expected`。
- `diff` 失败文件集合 → **完全相同**（map-panel×6、geoai、topology、
  carto-ir golden、maplibre-mock-surface(coverage 下 15s 超时)、
  map-render-work-count、changed-lanes j51 未登记 —— 均既有）。
- 测试数差 +6 = 本线新增 reducer/组件用例 6 项；通过数差 +6，无既有测试回归。

## `scripts/ci-local.sh --fast`（2026-12-02，本线 HEAD）

EXIT=1，止于第一步 ruff —— 25 个既有错误（与 clean base `bdda4a03c` 同命令
同集合：tests/unit/lib/test_medoid_composite.py 等 F401/未使用导入；本线文件 0 错）。
后续步骤单独执行记录：mypy（既有 tenancy 1 error）、debt ratchet（既有）、
dependency bounds（既有）、eslint（0）、typecheck（仅既有 j28）、vitest
（52 failed / 6661 passed；失败集合 ≡ clean base，新增 6 测试全过）。

## 邻接真实 vendor 旅程回归

- `test_pi_capability_epoch_journey.py` + `test_pi_g29_runtime_interaction_journeys.py`
  （`PI_JOURNEY_E2E=1`，串行）：**2 passed / 39.9s** —— 邻接交互与代际线无回归。
- `test_pi_stub_llm_journeys.py`（独跑）：**1 passed / 37.4s**。
- `test_pi_continuation_journeys.py`：本线 FAILED（KA 自动压缩断言：
  `sse_compaction_lines=0` 且 compaction_facts 空）。**clean base 同命令复现失败**
  （`LLM_CONTEXT_WINDOW=24000 LLM_MODEL=stub-model PI_JOURNEY_E2E=1`，
  `/tmp/base-check-20261202-b`，338s，同一断言同一 `checkpoint_id` 前缀）→ 既有
  master 失败（自动压缩阈值未触发，与数据集/估算体量相关），非本线引入；
  CI 不跑该 opt-in 车道。本线改动不触碰 compaction/context 路径。

## R1 修复后回归（9f25a0f98）

- 组合批：97 passed（tracker/mapper/dispatch/adversarial/continuation/checkpoint）。
- 真实 vendor 组合旅程：1 passed（41.6s；J1-J6+纯文本+负面控制）。
- 邻接：stub / capability-epoch / g29 三套 3 passed（64.3s，串行）。
- 新增测试：代理身份解析、blocked typed 原因、节点帽逐出与顶层豁免、
  超长 id 链接、settled journal 语义、输入闸早退完成记账。

## R2 修复后回归（d7dcd6fb1）

- 组合批：86 passed；bench `ceilings_ok=true`（summary_max_bytes=375，
  20 子调用树 register+complete p50≈16µs）。
- 真实 vendor 组合旅程：1 passed（40.2s）。
- 新增：事件泵 legacy 别名归一测试；bench 不再引用已删除 API。
