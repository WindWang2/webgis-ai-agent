# TESTS — GOAL-20261129-01（全部真实执行，2026-11-29/30）

> 环境：worktree `.venv`（Python 3.12.15）；`JWT_SECRET_KEY/ENV/LLM_API_KEY`
> 同 ci-local.sh；`OMP_NUM_THREADS=1`；xdist `-n 2`（单元）；E2E/perf 单 worker。

## 基线（BASE=5c3d95a4f）

| 命令 | 结果 | 退出码 |
|---|---|---|
| `ruff check app/ tests/ scripts/ main.py manage.py`（ruff==0.16.8） | **26 errors（BASE 既有，全在本线 ownership 外）** | 1 |
| `pytest tests/unit/{test_pi_turn_state_machine,test_pi_sse_idempotency,test_pi_runtime_mode_disclosure,test_pi_surface_refresh,test_pi_durable_cancel}.py -n 2` | 56 passed（25.04s） | 0 |
| `python -c compile_runtime_manifest + validate_strict` | **fatal=14（capability_id_dangling）→ 已修复（commit 8b7e697ef）→ fatal=0** | — |
| `pytest tests/unit/test_runtime_v2_manifest.py tests/unit/gis/test_capability_binding_conformance.py` | 2 failed → **20 passed**（修复后） | 0/0 |
| `pytest tests/unit/gis/ -n 2`（stash 对照） | 无改动 56 failed+4 errors / 有改动 53 failed+4 errors（余者 BASE 既有共享故障） | — |

## WP1（vendor/Pi pin 裁决）

| 命令 | 结果 | 退出码 |
|---|---|---|
| `gh api repos/earendil-works/pi/releases/latest` + `git ls-remote --tags` | v1.7.0（fb0fe823，无 prerelease/draft，无 v1.8+）→ **pin 保持** | 0 |
| `bash scripts/build-vendor-pi.sh`（flock 限流） | build OK；manifest pin=fb0fe8235 entry_sha16=129ff9677819a114 | 0 |
| `python scripts/pi_doctor.py` | **六域全 PASS**：vendor（pin/floor/manifest/capabilities 16/16）、build（node v24.21.0）、extension（2 tools）、surface（623 tools；native 7/7；deferred 616）、rpc（事件词表全量 + 活体 handshake/settled）、env；runtime mode=native | 0 |
| `pytest tests/integration/{test_pi_vendor_contract,test_pi_schema_coercion_golden}.py` | **22 passed**（140.95s，含 C23 manual compaction 契约活体验证） | 0 |

## WP2（续作检查点）

| 命令 | 结果 | 退出码 |
|---|---|---|
| `pytest tests/unit/test_pi_continuation_checkpoint.py` | **11 passed**（v1 形状/指纹确定性/步骤投影/存取回环+序列单调/未来版本 typed/save fail-closed/存储不可用 typed/缺席诚实/四态+候选+只读零写入/权威缺席不可恢复/生产点 never-raise） | 0 |
| `pytest tests/unit/{test_pi_post_dispatch_pipeline,test_harness_settle_coordinator,test_g22_recovery_summary,test_pi_turn_state_machine}.py` | **86 passed**（settle seam 挂接无回归） | 0 |

## WP3（压缩证据保持 + token 可见性）

| 命令 | 结果 | 退出码 |
|---|---|---|
| `pytest tests/unit/test_pi_compaction_continuity.py` | **9 passed**（typed 事实/失败诚实/mapper 加性/事件→检查点刷新/序列推进/路由 continuation 块/est-vs-actual 分列） | 0 |
| `pytest tests/unit/{test_session_runtime_view,test_pi_event_mapper,test_pi_continuation_checkpoint}.py`（回归） | **51 passed**（老 compaction 回归按 C23 语义收紧更新） | 0 |

## WP4（安全续作再验证）

| 命令 | 结果 | 退出码 |
|---|---|---|
| `pytest tests/unit/test_pi_continuation_revalidation.py` | **8 passed**（指纹 verdicts/revision 漂移→已完成写永不重执行/无漂移可续/job 终态/用户锁失效/liveness 故障→unknown/absent typed/只读零执行面） | 0 |
| `pytest tests/unit/test_pi_continuation_{checkpoint,revalidation}.py tests/unit/test_pi_compaction_continuity.py` | **28 passed** | 0 |

## WP5（工具 + 路由 flag + UI）

| 命令 | 结果 | 退出码 |
|---|---|---|
| `pytest tests/unit/test_pi_continuation_tools.py` | **5 passed**（注册+既有 capability 绑定/typed blocked/只读零写入/会话隔离/runtime flag 加性块） | 0 |
| `cd frontend && pnpm exec vitest run components/chat/continuation-panel.test.tsx` | **3 passed**（四态摘要/诚实降级/revalidate URL 契约+只读语义） | 0 |
| `pnpm exec eslint <改动文件> --max-warnings 0` | clean | 0 |
| `pnpm run typecheck` | **1 error（BASE 既有，stash 对照 1=1，`lib/interaction/outbox.test.ts` 非本线文件）** | — |
| `pnpm exec vitest run test/changed-lanes-messages.test.ts` | **4 passed**（i18n 双语 parity） | 0 |

## WP6（旅程 + 基准）

| 命令 | 结果 | 退出码 |
|---|---|---|
| `PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_continuation_journeys.py`（flock 限流） | 见 LEDGER 最终记录（KA/KB/KC 全真旅程：真实 compact RPC + SIGKILL respawn + 对抗 fail closed） | 待录 |
| `pytest tests/benchmarks/test_pi_continuation_perf.py -m perf -s` | **3 passed**：small build 0.20ms/inspect 0.13/revalidate 0.15/est 785 tok；medium 0.22/0.13/0.14/2117；large 0.33/0.13/0.16/2120（先测后设阈值——本线不设硬性能闸） | 0 |

## 明确 not_run / 未证明项

- 真实 provider 旅程（`test_pi_real_llm_e2e.py`，PI_REAL_E2E + 真实 key）：**not_run**（无生产凭据；stub 模型已如实记录）
- 浏览器（Chromium + Next）端到端点击面板：**not_run**（组件级 vitest + 后端 HTTP 旅程覆盖投影面；浏览器旅程待 04 线/集成环境）
- 完整仓库 backend lane（`pytest -m "not perf and not cartography..."`）：**not_run**（BASE 既有大面积共享红 + 五线共享资源约束；PR 披露）
- db-migrations / real-services-smoke / deploy-config / runtime-validator lanes：本线无迁移、未复现（ci-local.sh 注记）
