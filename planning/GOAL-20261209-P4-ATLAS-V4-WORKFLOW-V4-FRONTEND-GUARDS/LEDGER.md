# LEDGER — GOAL-20261209-P4-ATLAS-V4-WORKFLOW-V4-FRONTEND-GUARDS

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 0 | worktree 创建（b89447ec8）+ pnpm install + venv 验证（app 解析到 worktree）+ 三读 + subagent×2 审计启动 + planning BASELINE/PLAN/DEDUP_MATRIX 落盘 | pytest --collect-only 723 例；alembic head=0116_workflow_schedule_runs_run_lineage；app/ 仅 4 page.tsx；a11y 基线已全 0 | 通过 | 等审计结果 → WP1 后端 |
| 1 | WP1 图集模板后端：atlas_templates 模型+迁移 0117+服务（CRUD/参数校验复用 workflow 词表/标记替换）+ /atlas/templates 5 端点 + main.py include + models/__init__ 注册 | pytest test_atlas_templates.py **10 passed**（≥6 ✓）；alembic upgrade head → 0117 单 head；信封断言按 ADR-0138 data.code 修正；字符串数值参数按 workflow 词表 422（测试先错后修，10/10 两遍） | 通过 | WP2 版本对比 |
| 2 | WP2 版本对比：plan_diff.py 纯函数（compare.diff_runs 同风格：typed pydantic、列表排序、确定性 dump）+ GET /{job_id}/plan-diff 端点（双侧属主 404/自比 422/未完成 409） | pytest test_plan_diff.py **12 passed**（≥6 ✓）；取数面双侧一致化修复（混合快照/渲染面统一走 pages） | 通过 | WP3 QA 报告 |
| 3 | WP3 QA 报告产品：qa_report.py（atlas_qa_report.v1 组装 + JSON/PDF 落盘 + report_service 域 WeasyPrint）+ POST /{job_id}/qa-report 端点（现场重跑预检、血缘 ref:export、artifacts 回填） | pytest test_qa_report.py **9 passed**（≥4 ✓）；PDF 页数按真实计数（count_pdf_pages fallback=1）进血缘 | 通过 | WP6 misfire 台账 |
| 4 | WP6 misfire 台账：_ledger_insert 加 status/error_code；tick skip 分支落 skipped 行（slot 幂等靠既有唯一约束）| test_p4_misfire_history.py **5 passed**；test_p4_schedules 18 全过；test_p4_schedule_durable 既有断言按新契约更新（skip 落账）后 **24 passed** | 通过 | WP7 调度日历 |
| 5 | WP7 调度日历：schedules.py::preview_next（n 钳 1..20、时区感知、纯读面）+ describe_schedule 结构化字段 + GET schedules/{id}/preview 端点（本地 response_model） | test_p4_schedule_calendar.py **7 passed**（时区推进/interval/钳制/只读面/词表错误/REST 成功+404） | 通过 | WP8 导入导出 |
| 6 | WP8 工作流包：portable.py（export/import bundle v1、三冲突策略、webhook 摘要红线、调度段重算 next_run_at）+ workflow_portable.py 路由 + main.py include | test_p4_portable.py **11 passed**（往返指纹一致✓/skip/rename/overwrite/红线/形状校验/REST） | 通过 | 前端 WP4 |
| 7 | WP4+图集前端：index-map-interactive.tsx（SVG roving tabindex）/atlas-template-panel.tsx/atlas-job-extras-panel.tsx + client 扩展 + atlasGrid.json 4 新段（两语种）+ GET detail 加 index_map_source additive | vitest **17 passed**（索引图 6/模板 5/extras 6）；键集两语种一致 | 通过 | WP5 续跑 UI |
| 8 | WP5 续跑 UI：resumeWorkflowRun 可选 fromNode（project.ts 1 处）+ workspace resume 透传 + RecoveryActions 失败节点选择流 + RunInspector/project-tab 双入口接线（编辑器 slot + run 视图）+ sidebar.json 3 新键×2 | ——（typecheck 全绿；vitest 断言入后续用例）| 通过 | 调度日历前端 |
| 9 | WP7 前端：ScheduleCalendar.tsx（列表时间线 + SVG 轴 + 人话行）+ SchedulePanel 第三 tab + schedules.ts preview client + workflowSchedule.json calendar 段×2 + RunCompareView 动态键改静态映射（WP10 own 目录清零） | vitest ScheduleCalendar **4 passed**；pnpm typecheck 退出码 0 | 通过 | WP9 a11y 全路由 |
| 10 | WP9 a11y 全路由：smoke.axe.ts 路由表派生（enumerateAppRoutes + ROUTE_FIXTURES）+ 派生守卫用例（未纳管即红）+ color-contrast 显式清零门 + 基线元数据更新 | `pnpm run test:a11y` **5 passed**（守卫+4 路由；全部 critical/serious=0、color-contrast=0、deep-tabs=4；路由清单 /、/geoai、/story、/p/[code]→夹具 a11ysmoke01） | 通过 | WP10 i18n |
| 11 | WP10 i18n：RunCompareView 动态键→静态映射表；DYNAMIC_QUOTA 删行 + 55 文件逐条理由；own 三目录清零专用用例 | vitest key-completeness **12 passed**（含 own 目录清零断言） | 通过 | WP11 旅程 |
| 12 | WP11 旅程：j69（模板→草稿→对比→QA 报告→索引图点击）/j70（失败→UI from_node 续跑→日历→导出包）+ registry 末尾 2 行 | Playwright journeys **j69 passed (8.0s) / j70 passed (7.3s)**（修复：j69 缺制图 tab 切换 + aria-disabled 格不可点击断言改属性；j70 补 run 列表入口 + ConfirmAction 250ms 间隔 + back 导航） | 通过 | 契约快照 + WP12 文档 |
| 13 | WP12 文档：ADR-0336 + docs/user-guide/{atlas-workbench-v4,workflow-runtime-v4}.md + UBIQUITOUS_LANGUAGE 8 词 + CONTEXT.md Workflow v4 段 | 文件落盘（Status: 已实现）；词表/CONTEXT 锚定既有格式 | 通过 | 契约快照 |
| 14 | 契约：API_SNAPSHOT_UPDATE=1 刷 OpenAPI（+1496 行）+ API_CONTRACT_FIELDS_UPDATE=1 刷字段契约（+68）；endpoint-scope-matrix 10 新行（auth_user 漂移 4 行按测试修正） | 契约测试 **20 passed** + matrix **15 passed** | 通过 | 全量验收 |
