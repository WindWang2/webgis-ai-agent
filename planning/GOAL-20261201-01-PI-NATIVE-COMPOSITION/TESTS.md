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
| 2026-12-02 | `python tests/benchmarks/bench_pi_composition_overhead.py` | ceilings_ok=true；20 子调用树 register+complete p50=16.3µs/p95=27.6µs；summary p50=10.5µs；envelope p50=5.3µs；detail=429B；classify=6.3µs |
| 2026-12-02 | 邻接回归：`pytest tests/unit/test_pi_event_mapper.py tests/unit/test_pi_composition_tracker.py tests/test_pi_composition_dispatch.py tests/test_pi_status_fail_closed.py tests/test_pi_bridge_lock.py tests/test_pi_multipod_contract.py -q --no-cov` | 81 passed |

## 待执行（终验）

- [ ] 前端（subagent B）：message-reducer/tool-call-card vitest + tsc + eslint
- [ ] 旅程（subagent A）：`PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_composition_journeys.py -q --no-cov`
- [ ] `scripts/ci-local.sh --fast`（ruff + mypy + debt ratchet + eslint + tsc + vitest）
- [ ] 相关 full lane：Pi integration 子集（stub journeys / g29 / capability epoch 回归）
- [ ] `git diff --check`；`git status` 清洁（仅预期文件）
