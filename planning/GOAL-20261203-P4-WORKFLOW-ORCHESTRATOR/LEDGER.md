# LEDGER — P4 Workflow Orchestrator

| 轮次 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 0 | 重新基线：master 前移至 ca20baee6（#2343/#2344/#2314/#2346 已合并）；建 worktree ../wt-p4 + 分支 zcode/p4-workflow-orchestrator-20261204-ca20baee；pnpm install --frozen-lockfile 通过 | rg 依赖 0 命中；空白地确认；ADR 0317 空闲；漂移测试基线 13 passed | 通过 | 审计 subagent ×2 → PLAN/DECISIONS 落盘 → WP1 |
| 1 | WP1 后端：workflow_compiler/{__init__,from_session}.py + workflow_compiler_schema.py + routes/workflow_compiler.py（POST from-session / GET+PUT workflow）+ main.py 2 行；OpenAPI 三件套重生成 | 纯函数 13 + 路由 5 = 18 pytest 过；gen_api_docs/scope-matrix/--check 过；compat 14 passed；drift 13 passed；ruff 0 | 通过 | WP2 前端 |
| 2 | WP2 前端：types.ts + workflow-compiler.ts（API+纯函数，只读 import model-graph.layeredLayout）+ WorkflowEditorPanel.tsx（SVG 边+HTML 节点+键盘 a11y+参数表单+运行内嵌 inspector slot）+ workflowEditor.json zh/en + messages.ts 4 处注册 + workbench.json 2 键 + chat.json 2 键；hook 加 editor 视图/openEditor/saveEditor/runFromEditor/store 桥；uiSlice+hud-types 加 workflowEditorRequest；project-tab 编辑器分支+「编辑器」入口；plan-proposal-card+chat-tab 固化动作 | typecheck 双遍 0；lint 0（--max-warnings 0） | 通过 | WP3 测试 |
| 3 | 基线红门修复（master 既有）：tsconfig.json exclude e2e（journeys @playwright/test 不可解析，P2 依赖领地）；11 处 *.test.ts/tsx 既有类型错修复（generated-files fixtures/cameraDraft/outbox 注释/pane-selection cast/NODE_ENV→vi.stubEnv/download mock 返回值/postAuthorContext async/rasterize no-this-alias 豁免注释） | typecheck 双遍 0；lint 0；全部 stash 对照证明 master 既有 | 通过 | WP3 vitest+e2e |
| 4 | WP3 测试：WorkflowEditorPanel.test.tsx 6 旅程；j62-workflow-editor.journey.ts（j56 已被占，顺延 j62，DECISIONS D9 更新）+ registry 末尾 1 行；solidifySessionToEditor 抽为可测函数 | vitest 6/6；e2e-lanes drift 37/37；Playwright j62 passed（第一遍） | 通过 | j62 第二遍 + 文档 |
| 5 | **真 bug 修复（e2e 抓出）**：workflow-compiler.ts 对 apiFetch body 传预序列化字符串 → transport 再 stringify = 双重编码（真实后端 PUT 会 422）。改为传对象（transport 契约），vitest ④ 断言同步 | Playwright j62 passed ×2（画布 2 节点 1 边、PUT 载荷 2 步、已保存提示、pageErrors 空） | 通过 | ADR/CONTEXT/UBQ |
| 6 | 文档：docs/adr/0317-workflow-orchestrator.md（状态已实现）；CONTEXT.md Workflow 条目补「可由会话轨迹编译」；UBQ 新增 Workflow Orchestration 节 3 词条；GET 路由加入后重生成 OpenAPI 三件套 | compat 14 passed；drift 13 passed；ADR 撞号失败确认为 master 既有（0313/0314 各两份，0317 唯一） | 通过 | 提交 + 验收矩阵 |
| 7 | 首轮 test:ci（全量 758 文件）暴露 3 失败：i18n×2（master 既有，stash 已证）+ delivery-dialog NaN 用例（单跑 7/7 过 = 负载敏感 flake，waitFor 默认 1s 超时）。修复：该用例显式 LOAD_TIMEOUT 10s；随后独立 review 返场时把 i18n 红一并根因修复（第 9 轮） | 单跑 delivery-dialog 7/7；i18n 修复见第 9 轮 | 通过 | 独立 review |
| 8 | 独立对抗 review（只读 subagent）：**P0×0 / P1×2 / P2×9 / P3×7，ACCEPT-AFTER-FIXES**。P1-1 journal 头窗 vs 尾窗；P1-2 编辑器边↔binding 失一致 | REVIEW.md 落盘 | 通过 | 清偿 P1/P2 |
| 9 | P1/P2 全清偿（commit 354b94a64）：latest_first 尾读+截断 warning；connectSteps 自动绑定首未绑 arg + removeStep/graphOfDocument 悬空 binding 清洗 + metadata 透传；命名参数键 step_id 前缀；ProjectNotWritableError→404；turn_ids 帽 200×128；Delete refocus+清 connectFrom；端口改兄弟按钮；固化失败 alert；后端 18→25 用例 | pytest 25/25；ruff 0；typecheck/lint 0；vitest 6/6；j62 passed；OpenAPI 三件套重生成 + drift 13 passed | 通过 | i18n 红根因修复 |
| 10 | i18n 守门红根因修复（commit 7095f4c9e）：task-supply-panel 的 tCommon=useT()（全键语义）传裸键 → 运行时回落+守门缺失。改 useT('common')（键已在 catalog 两语言齐）；2 处 translateRef 动态引用按守门「登记」路径入 QUOTA 棘轮。未碰禁区 taskSupply.json | key-completeness 10/10 全绿（master 上 2 failed）；workbench 面板 32/32；typecheck/lint 0 | 通过 | test:ci ×2 + build |
| 11 | test:ci 第 1 遍（修复后）：7093/7095 过，唯一失败 = import-workbench「P0-1 勾选成员」（单跑 13/13 过 = 负载 flake，与 delivery-dialog 同型）。同法加固显式 LOAD_TIMEOUT 并提交 | 单跑 import-workbench 13/13；typecheck/lint 未受影响 | 通过 | test:ci 连续两遍绿 |
| 12 | test:ci 第 2 遍 **exit 0（758/758 文件，7094 passed + 1 expected fail）**；第 3 遍 **exit 0（同数）** → 连续两遍绿达成；`pnpm run build` 终验 **exit 0**（Compiled successfully） | /tmp/p4-testci-pass{2,3}.log；/tmp/p4-build.log | 通过 | 截图 + rebase + PR |
| 13 | 编辑器证据截图：j62 临时加 screenshot 行跑一遍（passed）→ planning/editor-j62-mock.png（83KB）→ 还原 journey | j62 passed；png 落盘 | 通过 | rebase + push + PR |
| 14（完结） | push 分支 + 创建 **PR #2351**（state=OPEN, MERGEABLE, base=master；**未合并、未等线上 CI**）。master 仍为 ca20baee6（无需 rebase，#2347 未合）。终验：drift+compiler 38 passed、ruff 0 | PR: https://github.com/WindWang2/webgis-ai-agent/pull/2351 | **目标达成** | — |

## 完结快照（Oracle 终态）

| 验收项 | 结果 |
|---|---|
| `pytest tests/unit/workflow_compiler --no-cov -q` | **25 passed**（≥8 ✓；幂等指纹含路由级两次编译相等，跑两遍一致） |
| 编辑器 vitest | **6 passed**（六条验收旅程一一对应） |
| Playwright 冒烟 | **j62 1 passed ×3**（连续两遍绿要求覆盖） |
| key-completeness | **10 passed**（workflowEditor zh/en 同键集+占位符一致；顺带修复 master 既有 2 failed） |
| `rg -n ": any"`（editor + workflow-compiler.ts + types.ts） | **0 命中** |
| diff 白名单 | 禁区 0 命中；registry.ts 恰 1 行追加；`git diff --check` 过 |
| lint / typecheck | 均 exit 0 |
| `test:ci --maxWorkers=2` | **连续两遍 exit 0**（758/758 文件，7094 passed + 1 expected fail） |
| `build` | 终验 exit 0（Compiled successfully） |
| `ruff check app/ tests/` | exit 0 |
| OpenAPI drift | api-docs/scope-matrix/openapi.json 重生成；compat 14 passed + drift 13 passed（终验 38 passed 含 compiler） |
| ADR-0317 / CONTEXT.md / UBQ | 已更新（ADR 状态：已实现）；ADR 编号闸红为 master 既有 0313/0314 重复 |
| 独立 review | P0×0；P1×2 + P2×9 **全部清偿**（P3×7 记录在案） |
| PR | [#2351](https://github.com/WindWang2/webgis-ai-agent/pull/2351) OPEN，**未合并** |
