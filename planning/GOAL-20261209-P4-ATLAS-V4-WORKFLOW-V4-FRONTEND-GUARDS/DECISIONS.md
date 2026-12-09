# DECISIONS — GOAL-20261209-P4

## D1 图集模板 = 新表 `atlas_templates`（非 workflows 哨兵行）
图集与工作流是不同域；模板含 policy 投影 + 参数 schema，形状与 Workflow 哨兵行不相容。迁移 `0117_atlas_templates`（down_revision=`0116_workflow_schedule_runs_run_lineage`，幂等 create_table 模板同 0116）。模型放新文件 `app/models/atlas_template.py`；注册需在 `app/models/__init__.py` 追加 1 行 import（该文件在 P1 open PR #2404 占用清单——追加行纯增量，rebase 双方保留，DEDUP_MATRIX 已记）。

## D2 模板端点：atlas_jobs.py 内第二 router `/atlas/templates` + main.py 1 行 include
main.py 的既有惯例是每个路由文件/路由器一行 include（ADR-0324/0331 先例，main.py 不在并行波占用清单）。端点：POST/GET `/atlas/templates`、GET/DELETE `/atlas/templates/{id}`、POST `/atlas/templates/{id}/apply`。归属：`created_by` + `owner_token` 双列（atlas jobs 同款 user/owner_token 三元组纪律），非属主 404。

## D3 参数 schema 沿用 workflow templates 的 inputs_schema 形状与错误词表
`{type:"object", properties:{...}, required:[...]}`；校验复用 `validate_param_values` 同款词表（required/type_string/type_number/type_integer/type_boolean/enum/unknown）。模板 policy JSON 内以 `"{{param}}"` 标记占位（字符串值内）；save 时校验标记 ⊆ schema properties；apply 时先校验 param_values 再深度替换标记 → 产出 policy → 走既有 dry-run 纯规划 → 计划草稿响应（不建 job）。apply 端点挂 `@exempt_from_declared_write_scopes`？—— 不挂：apply 只做纯规划无持久化，但需 session 归属（committed spec 数据访问），与 preview-grid 的「无会话访问」豁免理由不同 → apply 用会话归属守卫、不写任何状态，标注普通端点即可。

## D4 版本对比单位 = 两个 atlas job（同 owner）
图集计划无版本表（确定性重算）；历史 = durable job 行（params + result_summary）。diff 输入：job params（policy 投影：grid/corridor/label_overrides）+ result_summary（pages 页集与页码 + qa）。结构仿 compare.py：pydantic typed、列表按键排序、同输入 model_dump 逐字节相等、summary.identical。端点 GET `/atlas/jobs/{job_id}/plan-diff?peer_job_id=`；双方 owner 校验（非属主 404）；任一 job 未完成（无 result_summary.qa）→ 409 `ATLAS_JOB_NOT_COMPLETED`。

## D5 QA 报告产品 = exports 根落盘 + record_export_lineage
`atlas_batch/qa_report.py::export_qa_report(job_id, fmt)`：报告体 = job 元数据 + spec 投影 + 持久化 qa（8 门）+ 重跑 run_preflight 的逐项 check + 页清单 + artifacts。JSON 串行写；PDF 走 report_service 先例（Jinja2 字符串模板 + WeasyPrint + safe_url_fetcher，WeasyPrint 缺席 → typed 503/422 诚实降级）。文件名 `atlas_qa_report_{job_id}_{stamp}.{ext}`；`_write_owner_sidecar` + `record_export_lineage` 进 ref:export 台账（与 index-map 端点同款）；端点 POST `/atlas/jobs/{job_id}/qa-report {fmt}`。

## D6 misfire-skip 台账：认领事务内写 skipped 行
`_ledger_insert` 加 `status`/`error_code` 参数；tick 的 skip 分支（applied=="skip"）同事务写 `status=skipped, error_code=misfire_skipped, run_id=None, slot=被认领到期时刻`。run_once 分支不变（pending→triggered）。幂等由既有 (schedule_id, slot) 唯一约束兜底。

## D7 调度日历 preview_next：compute_next_run 逐点循环 + 结构化人话字段
`schedules.py::preview_next(row, n)`（n 钳 1..20）：从 now 起逐点 `compute_next_run(kind, expr, tz, cursor)`（天然时区感知）；返回 slot（naive UTC ISO）+ 本地时刻 ISO。人话解释 = 结构化字段（cron 五字段集合 + all-* 布尔 / interval 秒数），由前端 i18n 组装本地化文案（后端不出中英文句子）。端点 GET `/{workflow_id}/schedules/{schedule_id}/preview?n=` 挂 workflow_schedules.py 既有 router。

## D8 工作流包 workflow_bundle.v1：secret 红线 + 三冲突策略 + 指纹往返
`portable.py::export_bundle(project_id, workflow_ids=None)`：workflows[]（key/name/description/graph_spec/inputs_schema/is_template/graph_fingerprint=compute_graph_fingerprint(graph_spec)）；templates = 哨兵行同段携带（is_template=true）；schedules[]（workflow_key/kind/expr/timezone/misfire/inputs/enabled，运行时状态 next_run_at 等不导出）；webhooks[]（workflow_key/algo/enabled——**token/secret 摘要均不导出**，属凭证非元数据）。import：conflict_policy ∈ {skip, rename, overwrite}，冲突键 = 目标项目内同名工作流；skip 跳过并报告；rename 后缀 ` (imported N)`；overwrite 原位改写 graph_spec/inputs_schema/description（保留 id 与既有调度/钩子）。调度导入经 parse_schedule 校验、next_run_at 按导入时刻重算；钩子导入 = 重建凭证（generate_hook_credentials，明文一次性随导入响应返回，与创建语义同）。往返测试：导出 → 导入新项目 → canonical 指纹逐一相等。端点：GET `/projects/{p}/workflows/export?ids=`、POST `/projects/{p}/workflows/import`，新文件 `workflow_portable.py` + main.py include（同 D2 惯例）。复用 `project_exchange` 的有界投影/冲突语义为参照（不复用其 ZIP 管线）。不改 reuse.py/fingerprints.py 语义（只调用 `app/services/provenance/fingerprint.py::compute_graph_fingerprint` 与既有词表）。

## D9 a11y 全路由：测试构建期从 frontend/app 目录派生路由集
Playwright 测试文件运行于 node：walk `frontend/app/**/page.tsx` → 路由字符串（动态段 `[code]` → 夹具映射 `/p/a11ysmoke01`）；断言「枚举集合 == 实扫描集合」（新路由未纳管即红）；显式断言 color-contrast = 0 并写入基线 lockedAt（当前基线 moderate/minor 桶已全 0，contrast=0 是收口确认而非新修复）。

## D10 i18n 动态键：own 目录清零 + 白名单逐条理由
清 `components/workflow/editor/RunCompareView.tsx` 的 1 处拼接点；`key-completeness.test.ts` 的 DYNAMIC_QUOTA 每条目补理由注释（三类：封闭枚举驱动/映射表间接化/历史遗留，方向=收敛）；新增断言 own 三目录（components/atlas、components/workflow、lib/workflow）拼接点=0。components/sidebar、chat 等非本波所有权面不在本波改动（保留棘轮配额）。

## D11 WP5 续跑 UI 的落点与所有权
run inspector 本体在 `components/sidebar/workflow/{run-inspector,recovery-actions}.tsx`（WP5 文字明示目标）；`components/workflow/editor/RunCompareView.tsx` 被其复用。落点取「最小越界面」：`lib/api/workflow-runtime.ts`（own）加 from_node 续跑 client；`RecoveryActions` 增可选 from-node 选择流（WP5 明示目标，改动最小化并保持既有无锚点按钮语义不变）；编辑器侧（own）WorkflowEditorPanel 节点菜单入口。project-tab 的 onResume 接线若必须扩展，加可选 prop 缺省不传（既有调用零变化）。DEDUP_MATRIX 记录 sidebar/workflow 两个文件的跨面使用理由。

## D12 契约与 scope
新端点全部 response_model；scope 口径沿用各域现状——atlas：纯函数端点 `@exempt_from_declared_write_scopes(reason)`，其余会话/属主守卫；workflow：ProjectService auth 守卫（无 OAuth scope，既有纪律）。OpenAPI 快照刷新 `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py`；字段契约 `API_CONTRACT_FIELDS_UPDATE=1 pytest tests/unit/api_contract/test_field_contract.py`；`docs/dev/endpoint-scope-matrix.csv` 登记新行。
