# PLAN — GOAL-20261215-P3 Python 执行工作台

## 架构决策（也见 DECISIONS.md）

- **单一沙箱入口**：路由层只编排，执行一律走 `run_python_in_session`；不 import `_sandbox_entry.py`，不改 `runner.py`。
- **运行记录表 `python_exec_runs`**（迁移 0121，链 0120）：String(36) PK；列 = session_id、status（running|succeeded|failed|cancelled|timeout 闭词表 CHECK）、script_label、code_sha256(指纹)、code_bytes、input_refs(JSON)、stdout/stderr 有界摘要（Text，64KiB 截断标记）、exit_code、duration_ms、error_code、error_message(脱敏)、correction_hint、created/finished_at、owner_token 投影；索引 (session_id, created_at)。
- **状态机**：POST /runs 同步等待完成（沙箱 timeout ≤120s，HTTP 语义简单、无第二状态机）；cancel 端点对 running 记录标记 cancelled（诚实披露：同步模型下 cancel 是尽力而为的协调动作，若进程已结束返回 409）。运行中锁 `session_workspace_lock` 与 Agent 工具互斥（同一把锁）。
- **端点面**（全部 `/api/v1` 前缀、tag「Python 执行工作台」）：
  - `POST /sessions/{session_id}/python/runs`（require_owned_session）→ 201 运行结果（含 artifacts/downloads/geojson_refs/result_images）
  - `GET  /sessions/{session_id}/python/runs/{run_id}`（require_owned_session）→ 运行详情（有界 stdout/stderr 摘要 + 公开错误）
  - `GET  /sessions/{session_id}/python/runs/{run_id}/outputs`（require_owned_session）→ 产物清单（复用登记结果；含 download_url / geojson_ref / media_type）
  - `GET  /sessions/{session_id}/python/workspace`（require_owned_session）→ 只读文件树（list_files 投影，非递归分页帽 200）
  - `POST /sessions/{session_id}/python/runs/{run_id}/cancel`（require_owned_session）→ 状态收口
  - `GET  /sessions/{session_id}/python/runs`（运行历史列表，WP6）→ 会话级历史（分页帽）
- **产物入库与上图（WP2）**：POST /runs 成功路径已由 `collect_and_register_outputs` 登记（generated_files 血缘 + downloads + geojson session ref）。路由把 artifacts/geojson_refs 原样入响应 + 持久化进 run 记录（outputs JSON 列），GET /outputs 从记录投影。GeoJSON 加入图层复用前端既有挂载入口（WP4/WP5 前端接线）。
- **输入引用（WP3）**：请求体 `input_refs: list[str]` 透传 `stage_inputs`；服务端解析 ref（不接受路径）；越界/越权由 staging/workspace fail-closed。测试覆盖 `..`、绝对路径、symlink、非本人会话、匿名。
- **前端（WP4-WP6）**：`frontend/components/python-workbench/{workbench,cell,outputs,run-status,run-history}.tsx`；API 客户端 `frontend/lib/api/python-exec.ts`；i18n `pythonWorkbench` 命名空间（zh-CN/en-US 同键集，messages.ts 注册 1 行）；MapSpec 草稿复用既有制图面板入口；运行历史「另存为工作流步骤」按 workflow_compiler 参数模板化口径生成步骤草稿（前端构造，不新增后端端点——若审计发现需后端支撑则再评估）。
- **测试（WP8）**：`tests/unit/python_exec/` 新目录（路由测试用 TestClient + dependency_overrides[require_owned_session]，照 tests/unit/api/test_paper_scale_routes.py 纪律；服务级测试直接调 run_python_in_session）。后端 ≥40；前端 vitest ≥18。
- **旅程（WP7）**：j78 / j79 journey 文件 + registry.ts 末尾 2 行。

## 实施顺序（每轮单一改动）

1. 迁移领号（segments 登记 + alloc 0121）→ 迁移文件 → 模型
2. schema（python_exec_schema.py）
3. 运行编排服务（app/services/python_exec/runs.py：create_run/get_run/list_runs/outputs 投影/cancel，复用 runner）
4. 路由（python_exec.py）+ main.py 1 行 include
5. tests/unit/python_exec/（WP1→WP3 用例，≥40）
6. 派生工件刷新（openapi 快照、scope 矩阵、api-docs、field-contract）
7. 前端 API 客户端 → 组件 → i18n → vitest
8. MapSpec 联动 + 运行历史 + 另存工作流步骤
9. j78/j79 + registry
10. 文档（ADR-0345、用户指南、词表、CONTEXT.md）
11. 收尾全量验证 ×2 → review → PR

## 构建节流纪律

- 中间过程只跑单文件定向 pytest/vitest；全量 typecheck/lint/test:ci 各 1 次收尾；pnpm build 1 次；沙箱冒烟 ≤5 条串行；并行度 ≤2。
