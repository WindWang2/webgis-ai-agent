# PLAN — GOAL-20261219-P5-PYTHON-WORKBENCH-V3（九个工作包）

基线 origin/master `d8cd41025`；worktree `../wt-20261219-p5`；迁移 0124 已领号。

## WP1 异步运行的输入与产物投影（与同步同一口径）
- 后端（subagent 实测结论）：
  - `python_exec_runs` 加 3 个 JSON 列：`staged_inputs` / `created_files` / `modified_files`（迁移 0124）。
  - `_finalize_with_outcome` 落库三项（staged_inputs=[item.to_dict()]；失败/取消/超时 outcome 天然空表，语义自洽）。
  - `_detail_response` 增补三字段；`outputs_view` 去掉硬编码空表改读列。
- 前端：`PythonRunDetail` 类型加三字段；`pollRunUntilTerminal` 合成结果从 detail 读取（替换硬编码 []）；api client 注释更新。
- 测试：异步终态 detail/outputs 携带三项投影且与同步响应同形状（≥6 用例）。

## WP2 执行时指纹复核
- `_build_run_row` 的指纹读取逻辑抽成 `_script_fingerprint(session_id, code, script_path)`。
- `execute_queued_run` 认领成功后、调 runner 前复核：inline 用 payload.code、script_path 读工作区文件重算，与行上 `code_sha256` 比对；不一致 → 条件收口 `failed` + `PYTHON_RUN_FINGERPRINT_MISMATCH`（correction_hint 指回脚本改动）；指纹缺席（建行时读失败）→ 不复核（诚实边界，行为同前）。
- 测试（≥6）：inline 不复核不误伤；script_path 未改动照常执行；改动后拒绝执行（不产生沙箱输出、error_code 正确、状态 failed）；指纹缺席放行；同步路径不受影响。

## WP3 跨实例会话级运行锁（DB 租约行；选型理由见 DECISIONS D1）
- 新模块 `app/services/python_exec/run_lock.py`：
  - 表 `python_exec_session_locks`（session_id PK / owner / run_id / lease_until）。
  - `instance_owner()`（进程内唯一 token）；`acquire(db, session_id, run_id, owner, lease_s)`（INSERT，占用即 takeover：`UPDATE … WHERE lease_until <= now` rowcount 判定）；`renew(db, session_id, owner, lease_s) -> bool`（条件 UPDATE，rowcount 0 = 丢失）；`release(db, session_id, owner)`。
  - 续约看门狗 `_watch_lock(...)`：每 `renew_interval_s` 续约一次；失败 → 置 cancel_event + lost 标记；DB 工厂缺席时静默退出（单实例退化）。
- 集成：
  - 同步 `create_run`：busy 检查后 acquire 共享锁；失败 → `RunBusyError`（路由 409，消息区分「另一实例持有运行锁」）；执行期看门狗；lost → 收口 `cancelled` + `PYTHON_RUN_LOCK_LOST`。
  - 异步 `execute_queued_run`：认领前有界等待 acquire（轮询 + 重读行状态尊重取消；帽 `RUN_LOCK_WAIT_MAX_S` 可注入）；等待期间行留在 `queued`（清扫白名单 `_INFLIGHT` 覆盖）；认领后同同步路径。
  - 单实例行为不变：锁空闲即取得，释放于 finally。
- 测试（≥8）：互斥（第二实例 409/排队）；等待→锁释放后执行；持有者不释放→租约过期被接管（无僵尸 queued/running）；renew 丢失→cancel_event 置位+typed 披露；释放幂等；过期时间计算；行取消时等待循环提前退出。

## WP4 环境声明单元格（只检查不安装）
- 后端：
  - 新模块 `app/services/python_exec/env_check.py`：`parse_requirement(line)`（`packaging.requirements.Requirement`，非法行 typed 错误）；`check_requirements(specs) -> EnvCheckResult{ok, missing:[{name, declared, installed?, reason: missing|version_mismatch}]}`（`importlib.metadata.version`；检查在服务进程进行——沙箱同解释器前缀，声明文本不进沙箱、不执行任何安装）。
  - `PythonRunCreateRequest` 加 `env_requirements: Optional[List[str]]`（≤16 条、单条 ≤256 字符）；`create_run` / `_create_run_async_locked` 在建行前检查；不满足 → 落 `failed` 行 + `PYTHON_ENV_UNSATISFIED` + result_data 携带结构化缺失清单 + correction_hint；不进沙箱。异步路径同样拒绝（queued 行直接 failed 收口）。
  - schema：`PythonEnvCheckView` / `PythonEnvMissingItemView`；`PythonRunResultResponse.env_check`。
- 前端：`CellKind` 加 `'env'`（环境声明单元格：声明行 `name>=1.2,<2`）；运行代码单元格时收集其上方 env 声明随请求发送；`runAll` 遇 `PYTHON_ENV_UNSATISFIED` 停止后续单元格（拒绝运行后续代码单元格）；输出区渲染结构化缺失清单；notebook 导出/工作流保存跳过 env 单元格。
- 测试（后端 ≥8）：缺失包拒绝；版本不符拒绝；满足放行且沙箱确实执行；非法声明行 typed 400/结构化错误；不安装（导入检查只读）；异步路径拒绝；result_data 形状；上限校验。

## WP5 产物直接出版（复用既有出版链）

> 实现对齐（见 DECISIONS D4 / D7 / D9）：端点落地为 `POST /sessions/{sid}/python/runs/{run_id}/publish`（ref_id 走请求体）；表格/图表产物不渲染出版按钮；前端入口为确认表单（标题 + 必填 license）；建草稿前加可投影门。

- 新模块 `app/services/python_exec/publish.py` + 端点 `POST /sessions/{sid}/python/runs/{run_id}/artifacts/{ref_id}/publish`（require_owned_session；auth-enforcing Depends）：
  1. 行必须 succeeded；ref_id 必须在该 run outputs 且带 `geojson_ref`（表格/图表产物 typed 422 `PYTHON_PUBLISH_UNSUPPORTED_KIND`，诚实边界：出版链物化地图图层）。
  2. MapSpec 面：会话无 MapSpec → 构建最小合法 spec（source=`ref:geojson-*` 引用会话数据 + 单 circle 图层）经 `mapspec_store.save_mapspec` 落盘（全新会话 additive，无 CAS 冲突）；已有 MapSpec → 源已含该 ref 才继续（缺 → typed 422 `PYTHON_PUBLISH_REQUIRES_MAP_LAYER`，引导先走制图面板；不写引擎管理的既有 spec，避免 CAS 破坏）。
  3. `create_draft(...)`（同一产物登记与血缘）→ `publish_blockers`/`license_blocker_if_missing` 快速门 → `submit_durable_job`（`PUBLICATION_TASK_TYPE`，`JobKind.map_publication`，idempotent）——不新建第二套出版流程。
  4. 血缘补边：`register_artifact(artifact_id=f"publication:{id}", artifact_type="map_publication", producer_tool="python_workbench_publish", inputs=[导出 ref, geojson ref])`。
- 前端：`ArtifactActions` 加「出版」按钮（GeoJSON 启用；表格/图表禁用 + hint）；新 api client `publishPythonRunArtifact`；出版结果（publication_id/版本/状态/job）在工作台 hint 区显示。
- 测试（≥4）：fresh 会话发布成功（publication 行 + durable job 提交 + 血缘边可查）；ref 不在该 run → 404/422；无 geojson_ref → 422；confirm=false → 400；既有 MapSpec 不含 ref → 422。

## WP6 界面收尾
- 同步取消：路由在沙箱执行前 `response.headers["X-Python-Run-Id"] = run_id`；前端 `createPythonRun` 经 `onResponse` 捕获 → busy 期间取消按钮可用（走既有可中断取消语义）。
- 轮询恢复：workbench cache 持久化 `pollingRunId` + 关联 cell id；挂载时若有在途异步运行 → GET detail：仍 queued/running → 恢复轮询（不重复提交）；已终态 → 直接合成结果写回。单元格状态守卫防重复提交。

## WP7 j91 旅程
`frontend/e2e/journeys/j91-python-env-async-publish.journey.ts`（mock 档）：env 单元格声明不可用包 → 运行被拒（缺失清单）→ 修正声明 → 异步运行 → 刷新页面轮询恢复到完成 → GeoJSON 产物出版。`registry.ts` 末尾追加 1 行（smoke: true，owner: p5-python-workbench-v3）。

## WP8 测试
- 后端 `tests/unit/python_exec/`：投影 ≥6、指纹 ≥6、运行锁 ≥8、环境声明 ≥8、出版 ≥4、守卫上限 ≥2（合计 ≥34；文件按主题拆分）。
- 前端 vitest ≥14：env 单元格渲染/收集、缺失清单渲染、runAll fail-fast、同步取消按钮态、轮询恢复、publish 按钮态与结果显示。
- `tests/unit/test_python_exec_adversarial.py` 原样通过（不改其文件）。

## WP9 文档
- ADR-0354（Status: 已实现）：投影口径、指纹复核语义、运行锁与租约（DB 租约行选型 + 丢失披露）、环境声明边界（不安装/不进沙箱/服务进程检查≈沙箱环境）、出版血缘（既有链复用 + 表格/图表诚实禁用）；边界：不做交互式内核常驻、不做协作编辑、不提供包安装接口。
- 用户指南（docs/ 下既有 python 工作台章节）、`UBIQUITOUS_LANGUAGE.md`（环境声明单元格 / 运行锁）、`CONTEXT.md`。

## 收尾门禁（全量各 1 次，仅收尾）
alembic upgrade head（SQLite）+ heads 恰 1 + alloc check；ruff 全量；pytest auth + adversarial；pytest 新增子集两遍；refresh_derived_artifacts --check；前端 typecheck/lint/test:ci/build 各 1 次；rg ': any' 零命中；diff 文件清单核对；独立 review；PR。
