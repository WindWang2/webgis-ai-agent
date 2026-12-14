# LEDGER — GOAL-20261213-P1-GATES-ALLOC-GOVERNANCE-DEBT-LOCK

| 轮 | 改动 | 验证 | 判定 | 下一步 |
| --- | --- | --- | --- | --- |
| 1 | worktree 建立（029fc4c79）+ 开局三读 + 2 个只读审计 agent（atlas 拆分切面 / drift-check 规格） | git log / gh run list / gh pr list=0 / issue=13 | 通过 | WP1 |
| 2 | WP1：.alloc.json 补段位 zcode/p4-workflow-v6-governance:[0119] + zcode/p3-yearbook-local-cartography:[0120]；0119 补登记（脚本拒已存在前缀，D1）；年鉴文件改号 0120（文件名/revision/docstring 三处一致，down=0119_workflow_v6_governance）；脚本领号 0120；ADR-0340 引用同步 | alloc --check=0（111 迁移）；alembic heads=1（0120）；全新 SQLite upgrade head 成功（三表在册、version=0120）；pytest test_alembic_metadata+review_migration_cutover+deploy_migration_wiring=44 passed | 通过 | WP2 |
| 3 | WP2：derived-artifacts-refresh.yml 治理修复（顶层 read/job 级 write/表达式 cancel）；model-catalog-refresh.yml cancel-in-progress 同修（D5）；新建 scripts/model_catalog_drift_check.py（0/2/3 + GITHUB_OUTPUT + body，D6）；tests/unit/test_model_catalog_drift_check.py 6 例；adr-link-baseline 除名（6→5） | pytest drift_check+governance=16 passed；-k referenced_files=2 passed；check_integration_preflight=PASS（migration_watermark 119→120 推进）；真 manifest 冒烟 0/2/3 + GITHUB_OUTPUT 三态实测 | 通过 | WP3 |
| 4 | WP3a：routing.py L95/L498 静默异常改 logger.debug（exc_info），行为语义不变 | debt_ratchet locate：routing.py 无 except_silent；我的文件零违规 | 通过 | WP3b 拆分 |
| 5 | WP3b：atlas_jobs.py 拆出 atlas_jobs_v5.py（1116/1100 行）；main.py + 5 个测试 app 补挂 v5 router；25 处 Dict[str, Any]→Dict[str, object]（D4）+2 注释 | OpenAPI 快照 15 passed（字节一致）；debt_ratchet 我的文件零违规；atlas 路径 25 条齐全 | 通过（子集验证中） | atlas 测试子集 |
| 6 | WP4：refresh_derived_artifacts.py --lock（uv 0.13.1） | refresh+CI 等价复核双 PASS；diff 恰 filelock 4.5.3/soupsieve 4.1.5；CI 等价 diff=0 | 通过 | WP5/WP6 |
| 7 | WP5：GLOSSARY_SECTION_ADRS +0340/+0341；WP6：env.py 补 5 个模型 import | pytest test_adr_numbering+test_model_metadata_registration=12 passed | 通过 | WP7 |
| 8 | WP7：判定守卫为事实方（D7）；skill_api 两例改写（匿名空目录 200 + 无效 Bearer 401 契约）；geocompute metrics 四段断言（+全局 admin seed org_id=NULL） | skill_api=3 passed；geocompute_v6_routes=6 passed(exit 0)；auth_required+scope_matrix=57 passed；generate_endpoint_scope_matrix --check=0 | 通过 | WP8 |
| 9 | WP9：CHANGELOG 0.1.13（9 条 = 合并数）+ 台账补 4 行 + planning 七件套 | 条目计数 9=9；台账 diff 仅 +4 | 通过 | WP8 --check |
