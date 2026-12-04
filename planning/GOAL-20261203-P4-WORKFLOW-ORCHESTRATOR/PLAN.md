# PLAN — P4 WebGIS 可视化工作流编排器

目标：会话轨迹 → Workflow 草稿 → 可编辑 DAG → 既有 workflow_runtime；不新增前端依赖。
分支：`zcode/p4-workflow-orchestrator-20261204-ca20baee`（基线 ca20baee6）。

## 波次

### WP1 后端（先行）
1. `app/services/workflow_compiler/__init__.py` + `from_session.py`：
   - 输入 `session_id` + 可选 `turn_ids`；读成功非取消工具调用序列。
   - 变换：① 连续同工具同参重复合并；② 参数模板化（`ref:` → 上游输出输入绑定；用户原文 → 命名输入参数；其余字面默认）；③ 依赖边按 ref 流推导，无 ref 关系按调用序保留独立节点；④ 产出 Workflow 草稿（version 1 / draft）→ 调 `workflow_runtime/estimate.py` 估验；校验失败逐条结构化返回。
2. `app/api/routes/workflow_compiler.py`：`POST .../workflows/from-session`（前缀与守卫以审计为准），响应 `{workflow, estimate, warnings}`；只加必要 import/include。
3. `tests/unit/workflow_compiler/` ≥8 用例（链式边 / 无伪边 / 排除失败取消 / 重复合并 / ref 绑定+字面保留 / 非本人会话拒绝 / estimate 失败结构化 / 幂等指纹）。
4. 禁改：workflow_runtime/*、replay/*、pi_post_dispatch.py、model_authoring.py。
5. OpenAPI：`scripts/gen_api_docs.py` + `scripts/generate_endpoint_scope_matrix.py` 再生成；drift 两测试过。

### WP2 前端（与 WP1 并行）
1. `frontend/lib/workflow/types.ts`（判别联合，无 `: any`）+ `workflow-compiler.ts`（API 边界 + 纯函数：节点/边模型、自动分层布局、参数表单 schema 投影）；只读 import `model-graph.ts` 可复用纯函数。
2. `frontend/components/workflow/editor/WorkflowEditorPanel.tsx`：SVG 边 + HTML 节点；打开/编辑参数（schema 驱动表单，复用既有控件）/删节点/连边/保存（既有更新路由）/运行（既有 WorkflowRun 路由）→ 嵌入既有 run-inspector。
3. a11y：Tab/方向键选中、Delete 删、Enter 开参数表单；`role="application"` + aria-label；焦点可见。
4. i18n：新命名空间 `workflowEditor`（zh-CN/en-US 同键集）。
5. 入口：sidebar workflow 面板组「编辑器」标签；会话/结果卡片「固化为工作流」动作。
6. 开关：`WORKFLOW_EDITOR=0` 关闭入口（ADR-0317 回退）。

### WP3 测试与文档
1. vitest ≥6：渲染节点边数 / 保存载荷 / 删节点同步边 / 固化动作调编译接口 / 键盘 Delete / 运行调 run 路由显 inspector。
2. Playwright 冒烟 `j56-workflow-editor.journey.ts`（既有 smoke project 零配置改动）+ registry 末尾 1 行。
3. ADR-0317（决策/边界/回退）+ CONTEXT.md Workflow 条目补一句 + UBQ 词表两词条。

## 验证矩阵（Oracle 映射）

| 命令 | 期望 |
|---|---|
| `pytest tests/unit/workflow_compiler --no-cov -q` | ≥8 passed，含幂等指纹 |
| `pnpm vitest run components/workflow/editor`（或 test:ci 过滤） | ≥6 passed |
| Playwright smoke（--workers=1） | j56 1 条 passed |
| i18n key-completeness | passed；workflowEditor zh/en 键集一致 |
| `rg -n ": any" <editor/lib 目标>` | 0 命中 |
| `git diff --name-only origin/master...HEAD` | 不含禁区文件（见 DEDUP_MATRIX） |
| `pnpm run lint` / `typecheck` / `test:ci --maxWorkers=2`×2 / `build`×1 | 退出码 0 |
| `ruff check app/ tests/` | 退出码 0 |
| drift 两测试 | passed |

迭代预算 15 轮；每轮单一改动 + 亲自验证 + 记账。
