# DECISIONS — GOAL-20261204-P3

## D1 模板存储：复用 `workflows` 表 + `created_from_session` 哨兵（零迁移）
- 任务书要求「不新建表族」。候选：V5 store（`workflow_instances`/`workflow_packages`）是 package/instance 域，无 Workflow graph_spec 概念，硬塞会污染两域语义；`template_versions` 表 FK 指向 `cartography_templates`（制图域），不可复用。
- 裁决：模板 = 既有 `workflows` 表的行，`created_from_session = "workflow-template"`（常量 `WORKFLOW_TEMPLATE_SENTINEL`）。真实 session id 是 uuid 形态，冲突概率≈0；`idx_workflow_session` 索引使列表过滤廉价。`list_project_workflows` 加一行排除哨兵（模板不混入工作流列表）。模板行也发布 revision（INV-REV：current_revision_id 永不空）。溯源（source_workflow_id/source_version）存模板行 `graph_spec.metadata.template`（编译溯源 P2-5 同一透传位）。

## D2 diff_runs 作用于 WorkflowRun 域（workflow_id 域），非 V5 instance 域
- 任务书路由形状 `GET /projects/{pid}/workflows/{wid}/runs/compare` 嵌套在 `/workflows/{wid}/` 下 → 数据面是 `WorkflowRun`（`app/models/project.py:150`，含 workflow_id）。V5 `workflow_instances` 无 workflow_id（只有 package_id），无法支撑该路由形状。`diff_runs` 放 `app/services/workflow_runtime/compare.py`（任务书指定路径），实现为纯函数（接受任何带属性/dict 的 run 投影，不 import 引擎，不触 DB）。
- 字段缺失诚实降级：`duration_ms`/`fingerprint` 不可得时置 `unavailable`，不编造。耗时统一整数毫秒（trace `duration_seconds` 为 float 秒）。

## D3 base_revision 409 的落点：`workflow_templates.py` 内新 POST revisions 路由
- 约束张力：WP3-5 要求「更新请求携带 base_revision，过期返回 409」，但既有 `PUT /projects/{pid}/workflows/{wid}` 在 `app/api/routes/workflow_compiler.py` —— 边界明文禁区（不可改），且 `app/main.py` 只许 +2 行 include_router（两个新路由文件已占满）。
- 裁决：在自有 `workflow_templates.py` 增设 `POST /projects/{pid}/workflows/{wid}/revisions`（「条件发布修订」——REST 语义：POST 到 revisions 集合创建新修订）。body `{base_revision, name?, description?, graph_spec?, inputs_schema?}`；服务层比对 `workflow.version != base_revision` → `HTTPException(409, WORKFLOW_REVISION_CONFLICT)`（service 层抛 HTTPException 有仓库先例：`auth_history_bridge.py:50`、`workflow_session_scope.py`）。既有 PUT 路由零改动零冲突（GET /revisions 在 project.py router 是另一方法，Starlette 全匹配优先）。前端保存切至新端点。已知 TOCTOU 窗口（check 与 publish 非同事务）记录为限制：编辑器场景目的是「检测并提示」，非硬事务保证（既有不可变修订兜底不变）。
- 主 PUT 保留兼容（不改行为）；j62 journey stub 同步覆盖新端点。

## D4 对比视图用真 `<table>`（显式 role="table" + caption + th scope）
- run-inspector 现状用 ul/ol；并排两列对比是二维数据 → table 语义最诚实（任务书点名 role="table"）。axe 合规：caption、th scope="col"/"row"、差异行 `data-diff` 属性 + 文案（不只靠颜色）。

## D5 路由测试用 mini FastAPI app + dependency override
- 先例 `test_v6_inspector_api.py:26-78`：不起 app.main（重），直接挂路由模块 + override `get_db`/`get_current_user`。compare/templates 路由测试各 ≥4。

## D6 独立 review 清偿记录（ACCEPT-AFTER-FIXES → 全部 P1/P2 修复）
- P1-1 kill-switch 绕过：模板页签/画廊/`onOpenWorkflow` 全部包 `workflowEditorEnabled()`（否则实例化把视图切进被关闭的编辑器死页）。
- P2-1 revisions 打在模板行 → `is_template` 守卫 → 404（与 save_template 对称）；模板行可被既有 POST run 执行属**既有面**（project.py 非本目标所有），记为已知限制不扩界。
- P2-2 `get_project_context_summary` 两处聚合（count/max_updated + top-5 名称）排除哨兵行。
- P2-3 revisions 持久化改用 `WorkflowGraphSpec.model_validate(...).model_dump()`（与 PUT 同形，避免指纹形态漂移发假修订）。
- P2-4 knowledge indexer `index_workflows` 排除哨兵行（模板不建知识条目）。
- P2-5 测试补齐：revisions-on-template 404、环图 400、save_template-of-template 404、hook 级 409→editorSaveConflict（含 base_revision=3 断言）。
- P3 采纳：list_templates tiebreaker（id.desc）、save_template deepcopy、合并语义护 name（快照双字段）、冲突卡加重载按钮（onReloadConflict→reloadEditor）、with_for_update 行锁、ADR 快照措辞校正。
- P3 记录不改：run_a==run_b 返回 identical（无害，文档化）；peer 选择限首页 runs（可 loadMore 场景属后续）；导出面含模板（project_exchange 属他人所有面）。

## D7 P3-1 合并语义的顺序无关设计（实现期自查发现并修复）
- 初版依赖 `pendingSaveRef`（保存 promise 续延清除标记），真实浏览器下续延（微任务）先于服务端副本触发的 effect 执行 → 标记已清 → 全量重置吞键入（vitest 的 act 刷新顺序掩盖）。终版：快照（doc+name）在保存开始定格、由 reset effect 消费裁决，不依赖任何执行顺序；`workflow.id` 变更走导航重置 effect（先清标记）。
