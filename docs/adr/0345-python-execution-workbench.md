# ADR-0345：Python 执行工作台（执行接口产品化 + 单元格工作台 + 产物入库上图 + MapSpec 联动）

**Date:** 2026-12-16（基线 2026-12-15）
**Status:** 已实现
**Branch:** `zcode/p3-python-execution-workbench-20261215-314a441f`
**Baselines:** origin/master `314a441fa` · ADR-0237（工具 schema 最小档）· 既有沙箱面（`app/services/python_exec/*`，见 Context）

## Context

Python 执行能力此前只有 Agent 工具形态：`app/tools/python_tools.py` 的
`execute_python` / `python_workspace` 两个工具（tier-2），底层是
`app/services/python_exec/`（`runner.py` 子进程沙箱 + `_sandbox_entry.py`
隔离入口 + `workspace.py` 路径围栏/配额 + `staging.py` 输入暂存 +
`artifacts.py` 产物登记）。用户不能直接运行代码——每一行 Python 都要
经由对话 agent 代为执行；没有运行记录、没有可视化的输出渲染、产物
（表格/图表/GeoJSON）没有直接上图与制图的入口。

12-13 波已把「Python 执行工作台前端」列为未入选候选；本 ADR 把执行
接口产品化 + 前端工作台一次补齐。

## Decision

1. **单一沙箱入口（WP1）**：新增 HTTP 面
   `app/api/routes/python_exec.py`，执行本体**只**转发
   `app/services/python_exec/runner.py::run_python_in_session`（沙箱语义、
   资源上限、路径围栏、产物登记全部沿用既有实现，**不另建第二沙箱**；
   路由层不 import `_sandbox_entry.py`，不改 `python_tools.py` 工具契约）。
   校验口径与 `execute_python` 一致（code / script_path 二选一、
   save_as 仅配 code、256KiB 尺寸帽，schema 层 max_length 同界拦截）。
   端点六个（全部 `require_owned_session`，404 不泄漏存在性；scope 走
   既有 `sessions` 域规则 GET=session:read / POST=session:write）：

   - `POST /api/v1/sessions/{session_id}/python/runs` —— 同步等待终态
     （沙箱墙钟上限 120s，HTTP 超时预算 150s）；**同步模型是刻意选择**：
     避免第二状态机与轮询面，前端交互即「点运行→等结果」。
   - `GET  …/python/runs/{run_id}` —— 运行详情（stdout/stderr 有界摘要
     + 脱敏公开错误，runner 同源 `_sanitize_public_error`）。
   - `GET  …/python/runs` —— 会话级运行历史（新→旧，200 条帽）。
   - `GET  …/python/runs/{run_id}/outputs` —— 产物清单投影。
   - `POST …/python/runs/{run_id}/cancel` —— 尽力而为收口：`running`
     记录标 `cancelled`；终态记录 typed 409（同步模型下无法中断已开跑
     的进程，诚实披露，不冒充「已终止」）。
   - `GET  …/python/workspace` —— 只读文件树（200 条帽 + 总字节）。

2. **运行记录表（WP1）**：新表 `python_exec_runs`（迁移 **0121**，链在
   `0120_yearbook_local_cartography` 上，`migrations/.alloc.json` 已领号；
   Boolean 列一律布尔字面量 `server_default=sa.false()`）。一行一次运行：
   状态闭词表 CHECK（`running/succeeded/failed/cancelled/timeout`）；
   **代码不落原文**（`code_sha256` 指纹 + `code_bytes`，原文留在工作区
   脚本/调用方）；stdout/stderr 只存有界摘要（runner 已 64KiB 帽）；
   公开错误经 runner 同源脱敏入库；`outputs` JSON 冻结产物投影。
   runner 意外崩溃也收口（`PYTHON_RUN_INTERNAL`，不留 running 尸体）。

3. **产物入库与上图（WP2）**：产物登记沿用 `collect_and_register_outputs`
   （export_storage 持久化 + `ref:export/*` 下载短时引用 +
   `artifact_registry.register_artifact(producer_tool="execute_python")`
   血缘 + 合法 FeatureCollection 自动注册会话 geojson ref）。
   前端「加入图层」复用既有 `useHudStore.addLayer` 入口，**引用式 FC
   source**（`{type:'FeatureCollection', features:[], metadata:{ref_id}}`
   —— 与 `lib/chat/adapters.ts` 的 geojson_ref 挂载同形状），地图运行时
   按 ref 取数，不复制字节到前端。

4. **输入引用（WP3）**：请求体 `input_refs` 透传 `stage_inputs`——
   服务端解析 ref（`ref:*` 会话资产 / `upload:N` 上传），拒绝未知 /
   失效 / 非本人会话的引用；文件名与路径全部服务端解析，前端永远不传
   路径（越界路径由 `resolve_workspace_path` fail-closed：`..`、绝对
   路径、symlink/junction 越界、`_inputs` 写禁均既有实现覆盖）。

5. **前端工作台（WP4）**：`frontend/components/python-workbench/**`
   （workbench / cell / outputs / run-status / run-history）。单元格流
   （新增/上移/下移/删除/运行单个/全部运行，Ctrl+Enter 键盘可达）；
   代码编辑用受控 textarea + 既有零依赖高亮组件 `CodeBlock`（tokenizer
   原生支持 Python）做预览，**不引入任何编辑器依赖**（package.json 零
   变更）；输出区渲染文本 / 记录表格（result_data 记录数组）/ 图像
   （result_images data URI）/ 产物清单。i18n 命名空间 `pythonWorkbench`
   （zh-CN / en-US 同键集，key-completeness 闸覆盖）。

6. **MapSpec 联动（WP5）**：GeoJSON 产物（带 geojson_ref）提供
   「加入图层」与「用于制图」——后者 = 挂图层草稿 + `setActiveLeftTab
   ('export_layout')` 打开既有制图面板（MapStudioTab）。**表格产物的
   制图入口诚实降级为禁用态**（表格需先转换为 GeoJSON 才有空间锚，
   不给假入口）；用户 mutation 词表本就没有「带数据加层」的 intent
   （`mapspec_mutation_schema.py` 20 intent 闭集合），不新增。

7. **运行历史与复用（WP6）**：会话级运行历史列表；「另存为工作流步骤」
   前端生成 **WorkflowStepSpec 形状**草稿（复用 `workflow_compiler/
   from_session.py` 的参数模板化口径：字面默认进 `args_template`、
   能力语义进 `capability="python_code_execution"`、不发明第二格式），
   展示 + 复制，不新增后端端点。

8. **旅程（WP7）**：j78（写单元格 → Ctrl+Enter 运行 → 表格输出 → 产物
   入库）与 j79（GeoJSON 产物 → 加入图层 → 用于制图打开制图面板），
   registry 末尾 2 行。

## 边界（不做）

- **不引入新的编辑器依赖**（textarea + CodeBlock 预览）、**不做协作
  编辑**、**不做交互式内核常驻**（每 POST 一个全新沙箱子进程，会话级
  workspace 是唯一的跨运行状态）、**不做包安装接口**（沙箱依赖面固定）。
- 新端点零进入 `PUBLIC_MUTATING_ALLOWLIST`；`app/main.py` 仅 +2 行
  （inline import + include_router，照 local_yearbook 先例）。
- `runner.py` / `_sandbox_entry.py` / `python_tools.py` 零改动（只读复用）。

## 验收（本 PR 证据）

- `pytest tests/unit/python_exec --no-cov -q`：**48 passed**（编排 24 +
  鉴权 7 + 输入引用 7 + 沙箱 e2e 4 + 迁移 6）；越界路径 / 非本人会话 /
  匿名三类拒绝用例通过。
- `alembic upgrade head` 成功、`alembic heads` 恰 1（0121）；
  `python scripts/alloc_migration.py --check` 111 个迁移通过。
- `pytest tests -k "python_exec or execute_python"`：73 passed 0 新失败；
  `tests/test_api_auth_required.py`：42 passed，ALLOWLIST 零新增。
- 前端 vitest **25 passed**；`rg ": any"` 工作台目录 0 命中；
  Playwright j78 / j79 通过；`registry.ts` 恰 +2 行。
- `refresh_derived_artifacts.py --check` 退出码 0，OpenAPI BREAKING=0。
