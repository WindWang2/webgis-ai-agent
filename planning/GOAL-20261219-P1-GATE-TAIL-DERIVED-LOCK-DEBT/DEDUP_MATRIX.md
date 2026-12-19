# DEDUP_MATRIX — 与 P2–P7 在途占用面的去重

| 本波触及文件/面 | P2 | P3 | P4 | P5 | P6 | P7 | 判定 |
|---|---|---|---|---|---|---|---|
| `requirements.lock` / production.yml 锁文件步骤 | — | — | — | — | — | — | 本波唯一所有者（任务书并行波次 p 声明） |
| 派生文件（refresh 重生成面 + RELEASE_READINESS + 账本） | — | — | — | — | — | — | 本波唯一所有者 |
| `scripts/debt_ratchet_baseline.json`、`scripts/check_generated_staleness.py` | — | — | — | — | — | — | 「派生文件与其生成脚本」归本波 |
| `app/core/auth.py`（+`CurrentUser` 别名） | — | — | — | — | — | — | 不在任何占用面（mypy 面已验证 Success） |
| `app/api/routes/project.py`、`model_authoring.py`、`series_production.py`（注解/别名） | — | — | — | — | — | — | 不在任何占用面；series_production 为任务书 WP3 点名项 |
| `app/schemas/project_schema.py`、`feature_proposal_schema.py`、`session_context_views_schema.py` | — | — | — | — | — | — | 不在任何占用面 |
| `app/services/chat/decision_log_index.py`、`pi_native_surface.py`（except 收窄） | — | — | — | — | — | — | 不在 P6 占用清单（P6= model_runtime/**、pi_decision_*、session_fork.py、scripts/pi_*） |
| `app/services/python_exec/_sandbox_entry.py`、`runner.py`、`runs.py`（except/注解） | — | — | — | **例外** | — | — | 任务书 WP3 点名类；仅注解/探针/debug 日志零行为变更（D9） |
| `app/services/jobs/store.py`（1 个返回注解） | — | — | — | — | — | — | 任务书 WP3 点名项（8 > 7） |
| `app/agent_pi_bridge.py`、`app/pi_bridge_timeouts.py`（新） | — | — | — | — | — | — | 不在 P6 占用清单（纯常量搬运 + 重导出） |
| `app/lib/harness/pi_agent_harness.py`、`retention_projection.py`（新） | — | — | — | — | — | — | 不在 P6 占用清单（#797 纯函数段搬运） |
| `docs/quality/MASTER_CI_STATUS.md`、`CHANGELOG.md`、`.goal-loop-ledger.md` | — | — | — | — | — | — | 本波唯一所有者 |
| **不触及（对照）** | 分片残余测试及其产品修复面 | 闸门失败用例（制图闭环、性能基准、`map-action-handler*`、注册表顺序）及其产品面 | 出站策略文件、安全测试、`ci-queue-triage.yml` | python_exec 行为修复面、工作台前端 | `model_runtime/**`、`pi_decision_*`、`session_fork.py`、`scripts/pi_*` | 工作流通知出站渠道文件 | 零改动 ✔（`git diff --name-only origin/master...HEAD` 终检核对） |

注：`frontend/pnpm-lock.yaml`、`package.json` 零改动（`--lockfile-only` 只校验）。
