# DEDUP_MATRIX — P4 工作流运行时 v6

| 面 | 本波动作 | 平行波归属 | 冲突处置 |
|---|---|---|---|
| `migrations/versions/0118_atlas_v5_workflow_v5.py` | 不改（Boolean 教训只借鉴） | P1 #2416 修复 `is_latest=1` | 我方新迁移 0119 只依赖 0118 的 revision 链；P1 若改 0118 内容不影响 down_revision |
| `CHANGELOG.md` | 不改 | P1（0.1.12） | 零接触 |
| `requirements.lock` / lockfile | 不改 | P1 | 零接触 |
| `.goal-loop-ledger.md` | 不改（用本 planning 目录 LEDGER.md） | P1 | 零接触 |
| 派生文件基线（docs/quality/**、docs/integration/**、tests/quality/snapshots/**） | 只按 `refresh_derived_artifacts.py` 命令再生成 | P1 基线刷新 | rebase 后按其命令重刷（BREAKING=0） |
| 六分片测试 harness | 不改 | P2 #2417 | 零接触 |
| `app/main.py` | 恰 +1 行 `include_router(workflow_notifications_routes...)`（P3 同文件 +1 行 `local_yearbook`） | P3 #2418 | 不同行位（P3 在 batch_runs 行后，我方在 workflow_schedules 行附近）；rebase 保留双方 |
| `frontend/e2e/helpers/registry.ts` | 末尾追加 j75/j76 两行（P3 追加 j73/j74） | P3 | 我方行在 P3 之后；rebase 时手工保留双方 4 行 |
| `frontend/components/yearbook/**`、`local_yearbook.py`、`app/services/local_cartography/**` | 零接触 | P3 | — |
| `frontend/lib/i18n/messages.ts` | 零改动（键进既有命名空间 json） | P3（改了 messages.ts） | 零接触 |
| `frontend/messages/*/workflowSchedule.json`、`atlasGrid.json` | 只增键 | P3 改 yearbook.json（无冲突） | rebase 后复查键集一致 |
| `CONTEXT.md` / `UBIQUITOUS_LANGUAGE.md` | 各加本波词条（追加式） | P3 加年鉴词条 | 追加不同条目，rebase 保留双方 |
| `app/services/chat/**`、Pi 文件 | 只读消费（SQL 直查 `chat_turn_runtime`/`chat_usage_records`/`session_source_policies`，不改实现） | P5 | 零改动 |
| `app/services/atlas_batch/template_market.py` | 仅订阅跟踪挂点（subscribe 落行 +2 行；publish/create_version 发通知各 +2 行） | 无平行波占用 | 任务书把订阅跟踪宿主写作 `atlas_templates.py`；实测订阅/发布宿主实为 `template_market.py`（`atlas_templates.py` 是 CRUD 基座，订阅函数不在其中）——按「仅订阅跟踪」口径作用于实际宿主文件，改动面等同披露 |
| `app/api/routes/atlas_jobs.py` | 仅订阅相关新端点（清单/开关/升级）+ WP3 审批四端点角色闸 | 无平行波占用 | WP3 明确要求图集审批动作按角色限定；审批端点宿主在本文件——最小 diff（`_approval_target` 非属主分支 + 四端点 `ensure_approval_role`），DEDUP 披露 |
| `workflow_engine.py` | 零接触（SLA 挂读路径） | — | 「不改 Workflow 执行语义」红线 |
| ADR 编号 | 0341 | P3=0340（#2418 已含） | 无冲突 |
