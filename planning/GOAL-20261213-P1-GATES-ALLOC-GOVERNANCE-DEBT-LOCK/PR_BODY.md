## Summary

P1 基础完善波（门禁与流程合规）：把 `029fc4c79` 上「让门禁必红、但与业务逻辑无关」的流程与债务问题清零，九个工作包：

1. **WP1 迁移领号与重编号**：`.alloc.json` 登记两个段位（`zcode/p4-workflow-v6-governance:[0119]`、`zcode/p3-yearbook-local-cartography:[0120]`）；0119 补登记（脚本拒已存在前缀，直接编辑 JSON——DECISIONS D1）；年鉴迁移改号 `0120_yearbook_local_cartography`（文件名/revision/docstring 三处一致，`down_revision=0119_workflow_v6_governance`）；ADR-0340 引用同步。**本地库 stamp 指引：若已应用旧修订号 `0119_yearbook_local_cartography`，先 `alembic stamp 0120_yearbook_local_cartography` 再 `alembic upgrade head`。**
2. **WP2 CI 工作流治理与缺失脚本**：`derived-artifacts-refresh.yml` 顶层 `contents: read` + refresh job `contents: write` + `cancel-in-progress: ${{ github.event_name == 'pull_request' }}`；`model-catalog-refresh.yml` 同不变量顺带修复（D5：schedule/dispatch 触发下表达式恒 false，语义等价）；新建 `scripts/model_catalog_drift_check.py`（ADR-0339 WP6 口径：exit 0/2/3、`--github-output` 追加 drifted、只报告不升 pin；本地无参等价命令可跑），6 例夹具自测（0/2/3 + 输出面 + flag 关闭面）；`adr-link-baseline.json` 除名悬空条（6→5）。
3. **WP3 债务棘轮（本波负责面）**：`routing.py` L95/L498 静默异常改 `logger.debug`（行为语义不变）；`atlas_jobs.py`（2161 行）拆出 `atlas_jobs_v5.py`（1116/1100 行，均 <2000），对外 URL 路径集合不变（OpenAPI 快照字节一致），共享助手单一来源；文件内 `dict[str, Any]`/`Dict[str, Any]` 25 处 + 2 注释清零（`Dict[str, object]`，D4：JSON schema 与 round-trip 实证逐字节一致）。**其余 dict_str_any 由 P2（portable_session 11）、P3（templates 20 / batch 15 / local_yearbook 13）、P5（session_fork 15）清偿，全部合并后 `python scripts/debt_ratchet.py check` 应回到退出码 0。**
4. **WP4 锁文件新鲜度**：按 `refresh_derived_artifacts.py --lock` 口径重编译（uv 0.13.1、`--python-version 3.12`、先删旧 lock）；diff 恰两处 `filelock==4.5.3`、`soupsieve==4.1.5`；CI 等价 diff 命令退出码 0。
5. **WP5 术语表归属矩阵**：`GLOSSARY_SECTION_ADRS` 补 `Yearbook & Local Cartography Workbench: 0340`、`Workflow Runtime v6: 0341`。
6. **WP6 迁移环境模型注册**：`migrations/env.py` 补 5 个模型模块 import（atlas_approval / workflow_budget / workflow_governance / workflow_notifications / yearbook_publication）。
7. **WP7 鉴权期望对齐**（守卫为事实方，改测试——D7）：`test_skill_api.py` 两例改为「匿名 200 元数据投影 + 无效 Bearer 401 不软降级不泄露」契约（#2388 M3 语义）；`test_geocompute_v6_routes.py` metrics 改四段断言（匿名 401 / editor 403 / org admin 403 with c3a9cad47 文案 / 全局 admin 200+形状），seed 增 org_id=NULL 全局 admin。scope 矩阵字节闸不变（--check 0）。
8. **WP8 派生文件复核**：`refresh_derived_artifacts.py --check` 退出码 0（见验收）。另记录：`derived-artifacts-refresh` 工作流首次实跑（run 49074212046）推送的分支 `chore/derived-artifacts-refresh-1`（`2fb82e10e`）与 master 上 #2437 的提交 `f91c014fb` 树相同，该分支已无保留价值；本波不删除远端分支。
9. **WP9 CHANGELOG 0.1.13 与台账补账**：新增 `## [0.1.13] - 2026-12-13` 节（条目数 9 = `git log --merges --first-parent 55aff956c..origin/master --oneline | wc -l`），含 WP1 stamp 指引；`.goal-loop-ledger.md` 追加 4 行 GOAL-20261212-P* 完结记录（只追加）。

## 合并顺序

**本 PR 最先合并**（迁移重编号 0120 是新链头；其余波次 PR 基于同一 `029fc4c79`，合并顺序按波次协调）。

## real-provider nightly armed 状态

以仓库 secret 名称为准（`gh secret list`，不读取值）：若存在可用的 `LLM_API_KEY` secret，则 real-provider nightly armed；本波未改动任何 workflow 的 secret 消费面。

## Test plan

- [x] `python scripts/alloc_migration.py --check` 退出码 0；`alembic heads` 恰 1 个（`0120_yearbook_local_cartography`）；全新 SQLite `alembic upgrade head` 成功
- [x] `pytest tests/test_alembic_metadata.py tests/unit/test_review_migration_cutover.py tests/test_deploy_migration_wiring.py -q` → 44 passed
- [x] `pytest tests/test_ci_workflow_governance_contract.py -q` 通过（Pass 1：与迁移三件套合跑 60 passed）
- [x] `pytest tests/unit/test_model_catalog_drift_check.py -q` → 6 passed（0/2/3 + 输出面）
- [x] debt_ratchet：`routing.py` except_silent、`atlas_jobs*.py` dict_str_any 与 god_modules 均不再出现；两文件 1116/1100 行；OpenAPI 快照字节一致（15 passed）
- [x] `requirements.lock` 差异恰两处；CI 等价 diff 退出码 0
- [x] `pytest tests/test_adr_numbering.py tests/test_model_metadata_registration.py -q` → 12 passed
- [x] `pytest tests/integration/test_skill_api.py tests/unit/test_geocompute_v6_routes.py tests/test_api_auth_required.py tests/test_endpoint_scope_matrix.py -q` 全绿；`generate_endpoint_scope_matrix.py --check` 0
- [x] `python scripts/refresh_derived_artifacts.py --check` 退出码 0（「全部派生文件 fresh ✓（--check：零写入）」）
- [x] 新增/修改 pytest 子集连续两遍通过
- [x] `git diff origin/master...HEAD` 不含 P2/P3/P4/P5 所有权文件
