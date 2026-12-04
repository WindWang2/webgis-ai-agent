# REVIEW — P3 Workflow Run Compare + Templates + Editor Debt（独立对抗 review）

- Reviewer：独立只读 subagent C（general-purpose，与实现者隔离；通读全部分支改动（修改 20 文件 + 新增 13 文件）+ 关键依赖源码，逐文件边界核对）
- 结论：**ACCEPT-AFTER-FIXES**（P0 ×0 / P1 ×1 / P2 ×5 / P3 ×8）→ P1 与全部 P2 已在本分支清偿，P3 采纳 6 项、记录 3 项。

## P1 清偿表

| 编号 | 问题 | 修复 | 验证 |
|---|---|---|---|
| P1-1 | kill-switch 被模板库页签绕过：`WORKFLOW_EDITOR=0` 时模板 tab/画廊仍可见，实例化成功会把视图切进被关闭的编辑器（死页） | project-tab 页签 tablist、TemplateGallery 渲染、`onOpenWorkflow` 回调全部包 `workflowEditorEnabled()` | vitest 域回归 + lint；「隐藏全部编辑器入口」契约恢复 |

## P2 清偿表（5/5）

| 编号 | 修复 |
|---|---|
| P2-1 | revisions 路由加 `is_template` 守卫（模板行 → 404，与 save_template 对称）；测试 `test_conditional_revision_rejects_template_row` |
| P2-2 | `get_project_context_summary` 两处聚合（workflow count/max_updated、top-5 名称）排除哨兵行（与 list_project_workflows 同谓词，NULL 三值逻辑显式放行） |
| P2-3 | revisions 持久化改 `WorkflowGraphSpec.model_validate(...).model_dump()`（与既有 PUT 同形；raw dict 直存会指纹形态漂移 → 假修订）；测试断言 `row.graph_spec == expected` |
| P2-4 | knowledge indexer `index_workflows` 排除哨兵行（模板不建知识条目）；knowledge 域 39 用例回归通过 |
| P2-5 | 测试缺口补齐：revisions-on-template 404、环图 400（不发修订断言）、save_template-of-template 404、hook 级 409→`editorSaveConflict`（`use-workflow-workspace.test.tsx`，含 base_revision=3 载荷断言） |

## P3 处置（8 项）

| 编号 | 处置 |
|---|---|
| P3-1 TOCTOU | 采纳：revisions 路由 workflow SELECT 加 `with_for_update()`（SQLite no-op；生产 PG 闭合窗口） |
| P3-2 list_templates 排序 | 采纳：补 `Workflow.id.desc()` tiebreaker |
| P3-3 浅共享可变结构 | 采纳：save_template `copy.deepcopy` 图与 inputs_schema |
| P3-4 合并语义不护 name | 采纳：快照改双字段（doc+name），任一漂移都保留本地两者 |
| P3-5 409 后无面板内重载 | 采纳：冲突卡加 `workflow-editor-conflict-reload` 按钮（`onReloadConflict`→`reloadEditor`） |
| P3-6 ADR 快照声明不实 | 采纳：ADR 措辞校正（快照 +14 条目 = 本目标 5 + 基线漂移 9，0 删除 0 修改） |
| P3-7 run_a==run_b / 模板可被执行 | 记录不改：identical diff 无害（路由 docstring 已注明语义）；模板可经既有 POST run 执行属 project.py 既有面（非本目标所有，扩界即违规），记 DECISIONS D6 已知限制 |
| P3-8 peer 限首页 runs | 记录不改：loadMore 场景留后续；首页面已可满足「对比最近运行」主路径 |

## Review 过程中的实现期自查修复（非编号项）

- **P3-1 合并语义顺序竞态**（实现者在 review 返回前自查发现）：初版 `pendingSaveRef` 在保存 promise 续延中清标记，真实浏览器下续延（微任务）先于服务端副本触发的 effect 执行 → 标记已清 → 全量重置吞键入；vitest 的 act 刷新顺序掩盖了它。终版快照由 effect 消费裁决（顺序无关）+ `workflow.id` 导航重置 + ref 模式过 exhaustive-deps。详见 DECISIONS D7。

## 边界纪律核查（reviewer 复核）

- 禁区全扫 0 命中（package.json/pnpm-lock/eslint.config/playwright.config/workflow_compiler routes+services/replay/pi_post_dispatch/workflow_runtime{service,registry,estimate,store}/registry.ts/supportTransform/messages.ts/app/page.tsx/CHANGELOG/README）；`app/main.py` 恰 +2 行 include_router（+2 行 inline import，既有 security_admin 同款模式）。
- 披露项（均在边界允许内）：`project_service.py`（list 过滤 + context summary 谓词，哨兵方案必要配套）、`project_knowledge/indexer.py`（同）、`task-supply-panel.tsx`（master 既有红修复，#2351 同款先例）、派生契约物三件（重生成，见 ADR §边界）。
