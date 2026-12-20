# ADR-0354：Python 执行工作台 v3（异步投影 + 执行时指纹复核 + 跨实例运行锁 + 环境声明单元格 + 产物直接出版）

**Date:** 2026-12-19（基线 2026-12-19）
**Status:** 已实现
**Branch:** `zcode/p5-python-workbench-v3-20261219-d8cd4102`
**Baselines:** origin/master `d8cd41025` · ADR-0348（工作台 v2）· 既有沙箱面（`app/services/python_exec/*`，`_sandbox_entry.py` 隔离语义零改动）

## Context

v2（ADR-0348）明确留给后续的四项与一个残余风险：

1. 异步运行的暂存输入、新建文件与被修改文件投影缺失（同步响应有、
   异步 detail 无 —— outcome 随协程消亡未落库）；
2. 异步 script_path 运行从提交到执行之间脚本可能被改动，无复核；
3. 多进程 / 多实例部署下，同会话串行与取消是尽力而为
   （`executor.submission_lock` 是进程内 asyncio 锁）；
4. 同步模式的取消按钮交互（busy 期间禁用）与切 tab / 刷新后的轮询恢复；
5. 残余风险：跨实例互斥缺口（busy 检查在 DB、执行互斥在进程内，两把锁
   不在同一域）。

同时补三块产品能力：环境声明单元格（只检查不安装）、产物直接出版
（走既有出版链）、旅程 j91。

## Decision

### WP1 输入与产物投影（异步与同步同一口径）

`python_exec_runs` 新增三个 JSON 列（迁移 **0124**）：`staged_inputs`
（StagedInput.to_dict 列表）、`created_files` / `modified_files`
（工作区相对路径列表）。`_finalize_with_outcome` 在终态收口时落库
（同步路径与执行器路径同一函数，口径天然一致）；失败 / 取消 / 超时的
outcome 三项天然空表（诚实缺席）。`GET /runs/{run_id}`（detail）、
`GET /runs/{run_id}/outputs`、`GET /runs`（历史列表）读同一列 ——
v2 的 `outputs_view` 硬编码空表与前端 `pollRunUntilTerminal` 的空投影
同步修正。detail 对旧形状 / 畸形 staged 条目逐条容错（不冒充、不 500）。

### WP2 执行时指纹复核

提交面与复核面共用 `_script_fingerprint`（inline 用代码文本；
script_path 读工作区脚本文件并**按原始字节**做 sha256 ——
`decode(errors="replace")` 会把不同的非法 UTF-8 序列折叠成同一替换符，
改动不可检）。`execute_queued_run` 在认领成功后、
调 runner 前重算指纹与行上 `code_sha256` 比对：不一致 → 条件收口
`failed` + typed `PYTHON_RUN_FINGERPRINT_MISMATCH`（不运行被改过的
脚本，runner 不被调用）；correction_hint 引导重新提交。边界（诚实）：
inline 代码随内存 payload 不漂移（重算必然一致）；建行时指纹读取失败
的行（指纹缺席）无从比对，放行（行为同 v2，ADR 披露）。同步路径无复核
语义变化。

### WP3 跨实例会话级运行锁（DB 租约行）

新模块 `app/services/python_exec/run_lock.py` + 新表
`python_exec_session_locks`（迁移 0124：session_id PK / owner / run_id /
lease_until）。**选型 = DB 租约行，不复用 `distributed_lock.py` 的
Redis 锁**，理由：

1. `SessionLockRegistry.lock()` 把 key 硬编码为 `webgis:sessionlock:{sid}`
   （与既变异锁共用 key 空间）—— Python 运行锁持有可达 120s，复用会把
   同会话的 chat 变异全部互斥掉（跨特性误伤）；独立 key 需要改共享基建
   （并行波冲突面）。
2. 默认测试 lane `USE_REDIS=false` → Redis 锁退化为进程内锁，跨实例
   验收无法在默认 lane 真验证。
3. DB 租约行在 SQLite（测试）与 PostgreSQL（生产）双方言可用，条件
   UPDATE + rowcount 与仓内既有并发范式同款；零新依赖。

语义：`acquire` = INSERT，占用时按租约过期接管（持有者进程退出 / 租约
过期后锁被释放，不产生僵尸任务）；`renew` = 持有者条件续约（rowcount 0
= 丢失）；`release` = 幂等删除。编排集成：

- 同步 `create_run`：busy 检查后 acquire；另一实例持有 → typed 409
  `PYTHON_RUN_LOCK_BUSY`（路由消息区分「另一实例持有运行锁」）；
- 异步 `execute_queued_run`：认领前有界等待 acquire（轮询 + 重读行状态
  尊重取消；帽 `RUN_LOCK_WAIT_MAX_S=600s` 超出收口 `PYTHON_RUN_LOCK_BUSY`）；
  等待期行保持 `queued`（清扫白名单 `_INFLIGHT` 覆盖）—— 两实例争用同
  会话时只有一个在运行、另一个排队；
- **排队心跳**：排队行的 `lease_until` 只有建行时的 15s 宽限，而**持锁
  实例**的清扫器看不到本进程的 `_INFLIGHT` —— 不续约会在 15s 后被它的
  任意读写扫成 `PYTHON_RUN_EXECUTOR_LOST`。等待环每 5s 给 queued 行续
  15s 租约；本进程等待中失联则心跳停止、租约自然过期（孤儿仍可被扫）；
- 续约看门狗 `_watch_run_lock`：每 `RUN_LOCK_RENEW_INTERVAL_S=30s` 续约；
  失败（他人接管 / 行消失）→ 置位 `ActiveRun.lock_lost` + cancel_event
  （runner 杀沙箱子进程树）→ 行收口 `cancelled` + typed
  `PYTHON_RUN_LOCK_LOST` 披露；
- **取消安全纪律（review 实测的挂起根因）**：清理路径（cancel 收口、
  watcher 收尾、锁释放）不得以异常取代取消 —— `_drain_session` 吞掉取消
  后继续排空队列 + 泄漏锁行 + 600s 等待环 = 测试进程挂起。所有清理
  try/except，`_drain_session` 显式重抛 `CancelledError`。
- **任何出口释放锁，且先 rollback 再释放**：异步认领（claim）本体在
  try/finally 内 —— 「认领零行」（取消端点在取锁与认领之间收口了行）与
  claim 的 DB 异常都走 finally 释放；否则锁行残留至租约过期，会话被阻塞
  150s（单实例同样命中）。同步路径建行失败的清理同样设防（清理异常不得
  取代原始异常）。释放前先 `rollback`：PostgreSQL 上语句失败后事务处于
  aborted 态，不回滚则 release 的 DELETE 必败、锁行滞留到租约过期。
- **用户取消优先**：`request_cancel` 置位 `user_cancel_requested`，
  收口路径仅在非用户取消时盖 `PYTHON_RUN_LOCK_LOST`——用户主动取消与
  锁丢失同时发生时不误标（锁先丢、用户后取消时同样标 `PYTHON_RUN_CANCELLED`：
  两者对用户都是「已取消」）。
- **锁存储失联 ≠ 锁被占用**：`acquire` 只捕唯一冲突 `IntegrityError`
  （takeover 零行时重试一次 INSERT），连接类 `DBAPIError` 上抛 —— 同步
  路径回滚并做一次 owner 条件释放后翻译 503（`PYTHON_RUN_LOCK_UNAVAILABLE`，
  不建行不进沙箱）；异步等待环内失联先退避重试 2 次，仍失败才把行收口成
  typed 失败（否则 15s 后被清扫成误导性的「process restart」）。
- **残余（如实，review R3-2）**：排队心跳只覆盖锁等待环。本进程 FIFO 队列
  里排在前一个运行之后、尚未出队的行仍只有 15s 租约 —— 多实例下若该会话
  的轮询被路由到别的实例，会被它的清扫器扫成 `PYTHON_RUN_EXECUTOR_LOST`
  （单实例不受影响：本进程清扫白名单覆盖）。完整修复需要一类按会话常驻的
  后台心跳任务，风险与本波实测过的挂起同类，后置。

单实例行为不变：锁空闲即取得、终态后 finally 释放（第二次运行不因残留
锁被拒）。锁持有期间的续约是后台 best-effort（DB 工厂缺席的测试环境
看门狗静默退出，行为同 v2）。

### WP4 环境声明单元格（只检查不安装）

`kind='env'` 单元格声明本工作簿需要的第三方包与版本范围（pip 风格行）。
新模块 `env_check.py`：`packaging.requirements.Requirement` 解析（与 pip
同一解析器，无求值语义；非法行 typed `PYTHON_ENV_DECLARATION_INVALID`
400）+ `importlib.metadata.version` 只读可用性检查 + SpecifierSet 版本
比较（`packaging==26.4` 已在 requirements.lock）。**检查位置在服务进程**
—— 沙箱由服务进程以同一解释器前缀 spawn，服务进程元数据检查与沙箱可用
性等价；声明文本永不作为代码执行；检查绝不安装 / 升级 / 联网（测试以
subprocess 全拦截断言）。

接入：`PythonRunCreateRequest.env_requirements`（数量帽 16 行、单条
≤256 字符，均由服务层统一 typed 400 `PYTHON_ENV_DECLARATION_INVALID`
—— 同一违例不设 schema 422 与服务层 400 两种码）。解析从严：超长行
拒绝而**不截断**（截断会把 `pkg>=1.13` 改写成 `pkg>=1.1`）；URL 直链
（`pkg @ https://…`）无法只读核实 → 拒绝；环境 marker 按当前解释器
默认环境求值，不适用 → 整行无约束（不误判 missing）；行尾注释按 pip
同一规则剥离（`pandas>=2.0  # 生产用` 是 pip 合法写法）。
同步与异步路径在建行前
检查：不满足 → 落 `failed` 行 + `PYTHON_ENV_UNSATISFIED` +
`result_data.env_check` 结构化缺失清单（name/declared/reason: missing |
version_mismatch/installed），**不进沙箱、不取运行锁**；异步路径直接落
failed 终态（不排队）。前端：env 单元格（badge / 无运行按钮 / 全部运行
跳过 / notebook 导出与工作流保存排除——nbformat 无此单元类型）；运行代码
单元格时收集其**上方** env 声明随请求发送（空 = 不携带键，请求面保持 v2
形状）；`runAll` 遇 `PYTHON_ENV_UNSATISFIED` fail-fast（拒绝运行后续代码
单元格）；输出区渲染缺失清单 + hint。

### WP5 产物直接出版（转发既有出版链，不新建第二套流程）

端点 `POST /sessions/{sid}/python/runs/{run_id}/publish`（body：ref_id /
title / confirm / license / attribution / purpose）。链面全部复用：
`plan_publication_from_session` → `create_draft`（同一产物登记与血缘）
→ `publish_blockers` + `license_blocker_if_missing` 快速门 →
`submit_durable_job`（`publication_publish` / `JobKind.map_publication` /
idempotent，`asyncio.to_thread` 同 F-21 纪律）。

工作台特有三件事：

1. 校验：run 必须 succeeded、ref 必须在该 run 的 outputs 且带
   `geojson_ref`；表格 / 图表产物 typed 422
   `PYTHON_PUBLISH_UNSUPPORTED_KIND`（出版链物化的是地图图层 —— 诚实
   边界：前端对无 `geojson_ref` 的产物不渲染出版按钮，链路不冒充）。
2. MapSpec 面：会话无 MapSpec → 构建最小合法 spec（source 引用
   `ref:geojson-*` + 单 circle 图层），**先离线预演再落盘**——用真实规划
   链对未保存的 spec 求值（`plan_publication_from_session(...,
   state_hint={"mapspec": spec})`，不读 store、不落盘）并离线调
   `build_publication_snapshot`，把 `create_draft` 内才抛的硬阻断（预算 /
   快照红线）前移：任何建草稿会失败的情形都在落盘之前被拒，不在用户会话
   残留最小 spec。已有引擎管理的 spec **不原地写入**（`save_mapspec`
   不带 revision 会破坏引擎 CAS 单调性假设）→ 源未含该图层时 typed 422
   `PYTHON_PUBLISH_REQUIRES_MAP_LAYER`，引导先走制图面板。
3. **精确范围门**：本入口「出版这一个产物」且没有预览，出版范围必须
   **恰为所选层**。既有链的 `selected_layer_ids` 并不限制快照层
   （`build_publication_snapshot` 遍历全部可投影层，`plan.publishable`
   对全部层求 any）—— 不过门会把整张图出版却用这一个产物的标题 /
   license，或所选层源失效时「过门但缺层」仍返回成功。门在任何写入之前：
   所选层不可投影 → 透出它自身 blocker 的 reason（典型
   `source_data_unavailable`，422）；spec 还有其他可投影层 → typed 422
   `PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS`，引导到地图出版面板选范围
   （范围选择的唯一权威面，工作台不新建第二套选择 UI）。
   并发：会话内互斥让「落盘 → 对 store 复核精确门 → 建草稿 → 提交任务」
   在本进程内原子——不同 ref 并发时后写者覆盖最小 spec，无互斥会以 A 的
   标题 / license 出版 B 的数据（实测 8 次里 6 次错配）；进门后以 store 为
   准重判，并发与顺序提交同一语义。建草稿后、提交任务（首个对外副作用）
   之前再核对一次「快照层 == 所选层」：门与建草稿之间 spec 仍可能被改
   （agent 加图层 / 跨实例并发），不一致 422，只留一个私有草稿。
4. 血缘补边：出版后向 artifact_registry 登记
   `artifact_id=publication:{id}` / `artifact_type="map_publication"` /
   `producer_tool="python_workbench_publish"` / inputs=[导出 ref,
   geojson ref] —— `artifact_dependency_report` 可查「工作台产物 →
   出版物」边（工作台产物本身在 `collect_and_register_outputs` 已按
   `producer_tool="execute_python"` 登记，inputs=staged refs）。

confirm=false → 400 `confirmation_required`（与 publications 路由同
语义，且先于任何副作用）；license 缺失 → 422 `license_unknown`（同门）。
**前端出版入口是确认表单**：点击「出版」→ 内联表单（标题 + 必填
license，空值禁用确认）→ 提交 `{ref_id, title, confirm: true, license}`。
作者门是出版链的真实不变量（版权不明不可发布）——由作者显式声明，
后端不为工作台入口伪造默认 license。出版结果（publication_id / version /
status / job）在工作台 hint 区披露；失败时出版链的引导文案（「请先加入
图层」「spec 还包含其他可投影图层」）原样透出到错误区（`describeApiError`
取 FastAPI `detail.message`，不是「API error: 422」；网络层 TypeError 用翻译后的
兜底文案）。残余（如实）：跨实例双标签页并发出版没有共享互斥——建草稿后的
核对把后果降为「后到者 422 + 可能多出一个私有草稿」；双击同一产物会产生两个
草稿（与 publications 路由同语义，UI 在途期间禁用按钮）。

### WP6 界面收尾

- **同步取消**：同步 POST 阻塞期间响应体尚未到达，run_id 无法从响应
  获得。候选的响应头方案（`X-Python-Run-Id` + StreamingResponse 提前发
  头）会破坏既有并发 409 契约（流内异常无法改状态码），弃用；改为前端
  在同步 POST 在途时轮询既有 `GET /runs?status=running` 发现本会话
  running 行（≤800ms 延迟，ADR 披露）→ 取消按钮可用 → 走既有 cancel
  端点与可中断取消语义（零后端改动）。发现窗口内按钮**禁用**（不回退
  到上一次运行的 stale id —— 那会取消已终态行并弹出 409）。
- **轮询恢复**：在途异步运行 `{runId, cellId, sessionId}` 进程内 ref +
  **sessionStorage** 双写（模块级 Map 在整页刷新后丢失，sessionStorage
  按 tab 存活恰好同语义）。挂载时合并两来源：仍 queued/running → 以
  记录自带的 sessionId 恢复轮询（面板 sessionId 整页刷新后短暂为 null，
  记录自带会话 id 兜底）；已终态 → 直接合成结果（不轮询、不重新提交）。
  两条恢复路径共用同一结果合成函数——产物同经 outputs 端点补齐（上图 /
  出版 / 下载按钮不因恢复路径而缺席）。恢复前同步占位（deps 抖动不双开
  轮询）；在途存储只写本会话记录。**完成结果直接落模块缓存**：切 tab
  （组件卸载）期间完成的轮询不丢结果、不留 running 僵尸单元格（同步与
  异步运行的完成路径同款）。恢复完成 / 失败即清在途清单。单元格流本身
  跨整页刷新不恢复（v2 既有边界：模块级缓存只覆盖 tab 切换），恢复的
  结果落在孤儿键不冒充可见单元格 —— 历史面板（会话重建后）是权威视图。

## 端点与契约变更清单

| 端点 | 变更 |
|---|---|
| `POST /python/runs` | 请求体新增 `env_requirements?: string[]`（数量 / 长度帽由服务层 typed 400 统一）；响应（含异步拒绝面）新增 `env_check?: PythonEnvCheckView` |
| `GET /python/runs/{run_id}` | detail 新增 `staged_inputs` / `created_files` / `modified_files`（WP1 口径统一） |
| `GET /python/runs/{run_id}/outputs` | `created_files` / `modified_files` 从运行行列读取（v2 硬编码空表修正） |
| `POST /python/runs/{run_id}/publish` | **新增**（WP5；require_owned_session；不进 PUBLIC_MUTATING_ALLOWLIST）。body：`ref_id` / `title` / `confirm` / `license`（必填，作者显式声明）；`confirm=false` → 400 `confirmation_required`、license 缺失 → 422 `license_unknown`、零可投影层 → 422 `source_data_unavailable` |

新 typed 词表：`PYTHON_RUN_FINGERPRINT_MISMATCH` / `PYTHON_RUN_LOCK_LOST`
/ `PYTHON_RUN_LOCK_BUSY` / `PYTHON_RUN_LOCK_UNAVAILABLE`（同步 503；异步
等待期 failed）/ `PYTHON_ENV_UNSATISFIED` / `PYTHON_ENV_DECLARATION_INVALID`
/ `PYTHON_PUBLISH_UNSUPPORTED_KIND` / `PYTHON_PUBLISH_REQUIRES_MAP_LAYER` /
`PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS`。复用既有 publications 词表（不另造
第二套）：`confirmation_required`（400）/ `license_unknown` /
`source_data_unavailable` / `snapshot_budget_exceeded` /
`snapshot_forbidden_content`（422）。

## 迁移

0126（`0126_python_workbench_v3`，down = 0124_notification_subscriptions_deliveries）：
python_exec_runs 加
`staged_inputs` / `created_files` / `modified_files`（JSON nullable）+
新表 `python_exec_session_locks`。additive 幂等 DDL（0121/0123 同款
守卫），两方言等价，无数据回填。迁移号已领（`.alloc.json` 段位
`zcode/p5-python-workbench-v3-20261219-d8cd4102`）。

## 测试

后端 `tests/unit/python_exec/` 新增 67 用例：投影 7（口径一致 / outputs
列读取 / 失败空表 / 历史携带 / 畸形容错）、指纹复核 8（含字节级指纹）、
运行锁 16（原语 6 + 编排 10：互斥 409 / 排队等待 / 释放后执行 / 看门狗
丢失取消 / 认领零行出口释放锁 / 用户取消优先于 LOCK_LOST / 锁存储失联
503 / 等待环失联收口 / 瞬时错误重试 / 排队心跳）、环境声明 19（解析 12 +
编排 7）、出版 16（端到端 / 草稿落库 / typed 边界 / 精确范围门两条路径 /
离线预演不残留 spec / 跨 ref 并发不错配 / 建草稿后核对 / 跨会话不可见）；
迁移/模型列护栏扩展到 0124（`test_migration_python_exec_runs.py`）。关键
守卫 / 并发 / 心跳用例均以变异检验确认有分辨力（去掉对应代码后用例失败）。
一条 v2 存量用例改为确定性写法（`test_async_run_detail_polling_shows_lifecycle`：
原写法在 POST 后立刻 GET，负载下与 dispatcher 收口竞态）。前端 vitest
新增 26 用例（env 单元格 / 收集与请求体 / 缺失清单 / fail-fast / 导出排除 /
出版确认表单与真实请求体 / 422 与 400 文案透出 / 表单不跨会话 / 同步取消
发现与发现窗口禁用 / 轮询恢复不重复提交 / 终态恢复同口径 / 环境拒绝还原 /
卸载期间完成落缓存 / 提交硬失败即停 / 在途存储按会话隔离 / 网络错误文案）。
沙箱对抗用例原样通过；auth 面零新增 allowlist。

旅程 j91（mock 档）：环境拒绝 → 修正声明 → 异步出版（确认表单 + 必填
license；publish stub 镜像真后端作者门：空 license → 422）→ 第二次异步
运行刷新页面后轮询恢复到完成（不重复提交；完成信号 = sessionStorage
在途
清单清除）。

## 边界（明确不做）

- 不提供包安装接口（环境声明只检查不安装）；
- 不做交互式内核常驻、不做协作编辑（沿 v2 边界）；
- 不改 `_sandbox_entry.py` 隔离约束与 `python_tools.py` 工具契约；
- 不新建第二套出版流程（表格 / 图表产物不冒充可出版）；
- 单元格流跨整页刷新不恢复（模块级缓存只覆盖 tab 切换 —— 恢复的结果
  落孤儿键，历史面板为权威视图）；
- 新端点不进入 PUBLIC_MUTATING_ALLOWLIST。
