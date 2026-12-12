# ADR-0336：图集出版工作台 v4（模板库 / 版本对比 / QA 报告产品 / 交互式索引图）+ 工作流运行时 v4（from_node 续跑 UI / misfire 历史 / 调度日历 / 工作流包）+ 前端质量全量守卫

**Date:** 2026-12-10
**Status:** 已实现
**Branch:** `zcode/p4-atlas-v4-workflow-v4-frontend-guards-20261209-b89447ec`
**Baselines:** ADR-0333（图集工作台 v3）· ADR-0334（工作流运行时 v3）· ADR-0324（运行对比 / 模板库）· `origin/master` `b89447ec8`

## Context

ADR-0333 交付的图集工作台与 ADR-0334 交付的工作流运行时 v3 各留两块残余
（12-08 PR body 明示）：图集侧无模板库 / 版本对比 / QA 报告产品 / 交互式
索引图；工作流侧 from_node 续跑 API-first 无 UI 入口、台账 `skipped` 状态
词表预留不写行。同时前端质量 lane 停在首轮：a11y 覆盖硬编码 4 路由（无
路由表派生守卫）、i18n 动态键拼接点 99 处 / 56 文件仅「只减不增」未给
own 目录收敛口径。本波补齐「可复用、可对比、可报告、可恢复、可预览、
可迁移」六块能力并把守卫扩到全量。

## Decision

### 图集 v4

1. **图集模板（WP1）**：新表 `atlas_templates`（迁移 `0117_atlas_templates`，
   additive 幂等模板；`app/models/atlas_template.py`）。一行 = 提交预设：
   `policy` JSON（词表与 REST 提交请求块一致 + `classification_scope` /
   `target_dpi` / `title` 三个提交级预设键）+ 可选 `param_schema`
   （workflow templates 的 `inputs_schema` 同形状：properties/required/
   enum/default——参数校验直接复用 `validate_param_values`，与工作流模板
   同一门方言，不设第二套词表）。policy 字符串值可含 `{{param}}` 占位
   标记：整值标记按 schema 类型替换（数值不落字符串）、文本替换用于标题类
   字段、`default` 兜底、替换后残余标记 typed 错误（拒绝把字面标记写进
   spec）。归属 = `created_by` + `owner_token` 双列（durable job 同款 OR
   证明链；无证明恒假）。REST：`/api/v1/atlas/templates`（POST/GET）、
   `/atlas/templates/{id}`（GET/DELETE）、`POST /atlas/templates/{id}/apply`
   —— apply = 参数校验 → 标记替换 → `_policy_from_request` 归一化（与
   提交面同一转换路径）→ `build_atlas_job_spec` 语义校验 → 既有
   `dry_run_plan` 纯规划产出**计划草稿**（不建 job；会话归属守卫同提交面）。
2. **版本对比（WP2）**：`atlas_batch/plan_diff.py::diff_atlas_plans`
   （纯函数；compare.diff_runs 同风格：typed pydantic、列表按键排序、
   同输入 `model_dump()` 逐字节相等）。对比单位 = 两个 atlas job（历史即
   durable job 行；图集计划是确定性重算、无版本表）。四维：图幅集合
   （`index_map_source.sheets` 计划快照面；任一侧缺快照 → 双侧统一降级
   `result_summary.pages` 渲染面，`sheet_set_source` 如实披露，绝不混比
   计划 id 与渲染 id）、标注覆写（`label_overrides` 字段级
   title/subtitle/note 旧→新）、页码、QA（8 门观测面 + violations
   code 增删）。端点 `GET /atlas/jobs/{job_id}/plan-diff?peer_job_id=`
   （双侧属主 404；自比 422；任一侧无 QA 落账 409）。
3. **QA 报告产品（WP3）**：`atlas_batch/qa_report.py` ——
   `atlas_qa_report.v1` = job 元数据 + spec 投影 + 执行期落账的 8 门 QA
   + 现场重跑 `run_preflight` 的逐项 checks（committed spec 不在时
   `unavailable` 诚实降级）+ 页清单 + 产物清单。`POST
   /atlas/jobs/{job_id}/qa-report {fmt: json|pdf}`：JSON 串行写；PDF 走
   `publication_export.assemble_pages_pdf`（与索引图同一 WeasyPrint 域；
   报告内容长度驱动页数，血缘按 `count_pdf_pages` 真实页数记账）。
   产物落 exports 根 → `record_export_lineage` 进 `ref:export` 台账 +
   `result_summary.artifacts["qa_report"]` 回填（generated_files atlas
   适配器成员行投影可见）。未完成 409；WeasyPrint 缺席 typed
   `atlas_qa_report_pdf_unavailable`。
4. **交互式索引图（WP4）**：`components/atlas/index-map-interactive.tsx`
   —— 原生 SVG 按 `index_map_source` 计划快照的 row×col 格位渲染（与
   索引页渲染器同一空间口径，不重投影 wgs84 bounds）；逐格
   `role="button"` + aria-label（图幅 id / 页码 / 禁用态）+ roving
   tabindex（方向键在格网空间移动焦点、跳过禁用格；Enter/Space 打开
   成员页产物——跳转语义由调用方回调持有）。`GET /atlas/jobs/{job_id}`
   响应 additive `index_map_source` 投影（非分幅提交 / 旧 job 为 null）。

### 工作流 v4

5. **from_node 续跑 UI（WP5）**：`resumeWorkflowRun` 加可选 `fromNode`
   （body 扩 `from_node`；缺省无锚点恢复语义逐位不变）；workspace
   `resume(fromNode?)` 透传（跳转新 run 仍由 withActionLock 承担）；
   `RecoveryActions` 新增「从此节点续跑」流（`failedStepsOf(run)` 从
   run_manifest 落账面取失败步骤候选 → select + 两段式确认 →
   `onResumeFromNode(stepId)`）；编辑器内嵌 runInspector slot 与独立
   run 视图两处接线。既有无锚点「续跑」按钮并存、语义不变。
6. **misfire 历史（WP6）**：12-07 v3 残余实装——tick 的 skip 收敛在认领
   事务内写 `workflow_schedule_runs` 行：`status=skipped`、
   `error_code=misfire_skipped`、`run_id=NULL`、`slot`=被认领（丢失）的
   到期时刻。幂等由既有 `(schedule_id, slot)` 唯一约束兜底（重复收敛
   只可能一行）。run_once 补跑与正常触发的 pending→triggered 通路不变；
   历史面板（既有 `GET …/schedules/{id}/runs`）自然可见 skipped 行。
7. **调度日历（WP7）**：`schedules.py::preview_next(row, n)`（n 钳
   1..`PREVIEW_MAX_N`=20）——逐点 `compute_next_run` 推进（与 tick 同一
   计算面，无第二解析器；天然时区感知），返回 naive UTC slot + 调度时区
   本地时刻；`describe_schedule` 产出**结构化**人话字段（cron 五字段排序
   值集合 + `*_all` 全域布尔；interval 秒数）——后端不出句子，文案组装
   属前端 i18n。端点 `GET …/schedules/{schedule_id}/preview?n=`（纯读面，
   不推进 `next_run_at`）。前端 `ScheduleCalendar`：列表式时间线（可达性
   主体）+ 原生 SVG 时间轴（装饰、aria-hidden）+ 人话行。
8. **工作流包（WP8）**：`workflow_runtime/portable.py` ——
   `workflow_bundle.v1` = workflows[]（key/name/description/graph_spec/
   inputs_schema/is_template/graph_fingerprint=`compute_graph_fingerprint`
   canonical sha256）+ schedules[]（kind/expr/timezone/misfire/inputs/
   enabled；运行时状态不导出）+ webhooks[]（**algo/enabled 元数据——
   token/secret 摘要不导出**：摘要即凭证，导出即泄露）。`import_bundle`
   三冲突策略（冲突键 = 目标项目内同名工作流）：`skip`（连其调度/钩子段
   一并跳过，不附着到语义可能不同的既有行）；`rename`（` (imported N)`
   槽位探测）；`overwrite`（原位改写定义，保留 id / version / 既有调度
   与钩子）。调度导入经 `parse_schedule` 校验（非法披露进 `skipped` 不
   静默）、`next_run_at` 按导入时刻重算；钩子导入 = 既有 `create_hook`
   重建全新凭证（明文一次性随导入响应返回，与创建语义同）。事务性 =
   **逐项尽力**（工作流/调度段一次 commit；钩子段经 create_hook 逐个
   落库——其自带 commit 与创建端点同语义），失败项在回执逐条披露，不做
   静默半包。往返一致：导出→导入→canonical 指纹逐字节相等（测试钉扎）。端点
   `GET /projects/{p}/workflows/export?ids=`、`POST …/workflows/import`。
   形状/冲突语义参照 `project_exchange` 的有界投影先例（不复用其 ZIP
   管线）；不改 `reuse.py` / `fingerprints.py` 语义（只读调用既有指纹
   函数）。

### 前端质量全量守卫

9. **a11y 全路由（WP9）**：`smoke.axe.ts` 从 `frontend/app` 路由表**派生**
   全部可静态访问路由（`enumerateAppRoutes`：page.tsx 即叶子、`(group)`
   段不进路径）；动态段经 `ROUTE_FIXTURES` 夹具映射（`/p/[code]` →
   publication stub）。派生守卫用例：路由表全集必须可解析为可扫描 URL
   （新路由未配夹具/就绪信号即红；枚举规模下限防枚举器失灵）。
   **color-contrast 显式清零门**（违规即红，不再仅依赖 moderate 基线桶；
   基线 JSON 的 moderated 桶全 0 是持久化形态）。基线锁点 2026-12-10。
10. **i18n 动态键（WP10）**：`RunCompareView` 的 `t(`compare.kind.${kind}`)`
    拼接点改静态映射表（封闭词表 ↔ catalog 一一对应，扫描器可静态验证）；
    `DYNAMIC_QUOTA` 删行（99→98 处 / 56→55 文件）且逐条理由标注（①封闭
    枚举驱动 / ③历史遗留，收敛方向=静态键或映射表）；新增 own 三目录
    （components/atlas、components/workflow、lib/workflow）拼接点 = 0
    专用用例（本波新增代码零拼接点）。
11. **旅程（WP11）**：j69（图集：提交 → 模板列表/参数化 apply → 计划
    diff → QA 报告导出 → 索引图点击 + aria-disabled 灰显）与 j70（工作流：
    失败 run → UI 从此节点续跑（两段确认）→ 调度日历预览 → 工作流包导出
    fetch 腿 + secret 红线断言）；registry 末尾追加 2 行。

## Consequences

- **边界内**：不做跨项目共享模板市场（模板归属创建者）；不做 SLA 告警、
  OAuth 回调型 webhook；不改 Workflow 执行语义（续跑 UI 只是既有
  `from_node` 通路的入口）；不建第二调度器/第二解析器（preview 与 tick
  同一面）；导入导出不改指纹语义（只读复用 canonical 指纹函数）。
- **兼容性**：`GET /atlas/jobs/{job_id}` 响应加性 `index_map_source`
  （None = 无快照）；台账新增 skipped 行是既有词表的实装（消费方按
  status 渲染，无 schema 变化）；导出 bundle 的 webhook 段从设计上不含
  凭证字段（无迁移面）。OpenAPI / 字段契约快照已刷新（BREAKING=0），
  endpoint-scope-matrix 登记新行。
- **测试**：atlas_batch 38 例新增（模板 10 / 对比 12 / QA 报告 9 / 前端
  组件 17 见 vitest 面）；workflow_runtime 新增 23 例（misfire 5 / 日历
  7 / portable 11）；`test_tick_misfire_skip_durable_no_dispatch` 断言按
  新契约更新（skip 落账）——这是本波有意的语义变更点，非回归。
