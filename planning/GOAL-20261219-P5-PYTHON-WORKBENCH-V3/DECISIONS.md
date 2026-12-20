# DECISIONS — GOAL-20261219-P5-PYTHON-WORKBENCH-V3

## D1 运行锁选型：DB 租约行（不用 distributed_lock.py 的 Redis 锁）
候选：① 复用 `app/services/distributed_lock.py` 的 `session_lock_registry`（Redis SET NX PX + Lua 释放/续约 + 进程内降级）；② 自建 DB 租约行。
选 ②，理由：
1. **key 空间冲突**：`SessionLockRegistry.lock()` 把 key 硬编码为 `webgis:sessionlock:{sid}`（与既变异锁共用）。Python 运行锁持有可达 120s，若复用同 key，会把同会话的 chat 变异（MapSpec 写、artifact 注册等 mutation_session_lock 消费者）全部互斥掉 —— 跨特性误伤。要独立 key 必须改 `distributed_lock.py`（共享基建，不在本波所有权内，并行波冲突风险）。
2. **测试现实**：默认 lane `USE_REDIS=false` → ① 退化为进程内锁，跨实例验收用例（两进程争用）无法在默认 lane 真验证，需 fakeredis 注入 seam（registry 无注入点）。
3. DB 租约行在 SQLite（测试）与 PostgreSQL（生产）双方言可用；条件 UPDATE + rowcount 语义与仓内既有并发范式（`_finalize_row`、`sweep_stale_runs`、jobs/store transition）同款。
4. 零新依赖；单实例行为不变（锁空闲即取得）。
表 `python_exec_session_locks`（迁移 0124）：session_id PK / owner / run_id / lease_until。owner = 进程级 uuid token；接管 = `UPDATE … WHERE lease_until <= now`；丢失检测 = 续约条件更新 rowcount 0。

## D2 指纹复核范围：仅异步 script_path 模式强制
inline 代码随 QueuedPayload 驻留内存，提交→执行间不可能漂移；script_path 指纹取自工作区文件，可能被改。建行时指纹读取失败留空 → 无从比对，诚实放行（行为同 v2，ADR 披露）。复核失败 typed `PYTHON_RUN_FINGERPRINT_MISMATCH`，不运行被改脚本。

## D3 环境声明检查位置：服务进程 importlib.metadata，声明不进沙箱
沙箱与工作台同一解释器前缀（`_sandbox_entry` 由服务进程 spawn），`importlib.metadata.version()` 在服务进程检查等价于沙箱可用性，且：
- 声明文本永不作为代码执行（只做 Requirement 解析 + 版本比较，`packaging==26.4` 已在 requirements.lock）；
- 检查只读（不安装、不写环境）；
- 版本不符/缺失都以结构化清单披露（`missing[{name, declared, installed, reason}]`）。
拒绝时仍落 failed 运行行（`PYTHON_ENV_UNSATISFIED` + result_data），历史与 UI 都诚实可见。

## D4 出版链接入：无 MapSpec 时服务端构建最小 spec；已有 spec 不含 ref 时 typed 422
- 既有出版链（`plan_publication_from_session` → `create_draft` → durable publish job）只消费会话 MapSpec 的 geojson source。工作台 fresh 会话无 MapSpec：服务端构建最小合法 spec（source 引用 `ref:geojson-*`）经 `mapspec_store.save_mapspec` 落盘 —— 全新 additive，无 CAS 冲突。
- 已有引擎管理的 spec 不做原地写入（`save_mapspec` 不带 revision 会破坏引擎 CAS 单调性假设）→ 缺 ref 时 typed 422 `PYTHON_PUBLISH_REQUIRES_MAP_LAYER`，引导先走制图面板。诚实边界，ADR 披露。
- 表格/图表产物无 FC：**不渲染出版按钮**（`ArtifactActions` 对无 `geojson_ref` 的产物早退为「用于制图」禁用提示）——入口不冒充、链路诚实。
- 血缘：工作台产物已在 `collect_and_register_outputs` 登记（inputs=staged refs）；出版后补登记 `publication:{id}` 记录（inputs=[导出 ref, geojson ref]），`artifact_dependency_report` 可查出版边。
- **可投影门 → 精确范围门（review P1-3 → 第二轮 N1）**：本入口跳过既有链的 preview（软性 blocker 的作者披露面），必须自守。第一版用 `plan.publishable`（对全部层求 any）被复核证伪：既有链的 `selected_layer_ids` **不限制快照层**（`build_publication_snapshot` 遍历全部可投影层）——点「出版」一个产物会把整张图出版却用这一个产物的标题 / 许可；所选层源失效而其他层可投影时「过门但缺层」仍返回成功。改为 `_gate_selected_layers`：所选层不可投影 → 透出其自身 blocker 的 reason（422）；spec 还有其他可投影层 → `PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS`（422，引导地图出版面板选范围）。两条路径都在任何写入之前过门。详见 D13。
- **离线预演（review N5）**：fresh 会话的最小 spec 经**真实规划链对未保存的 spec** 求值（`plan_publication_from_session(..., state_hint={"mapspec": spec})`，`get_mapspec` 直供不落盘），再离线调 `build_publication_snapshot`（纯函数）拿到 `create_draft` 内才抛的硬阻断（预算 / 快照红线）——任何建草稿会失败的情形都在落盘之前被拒，不留最小 spec。
- **并发（review 对 P2-6 的评判）**：同一 ref 并发写入的最小 spec 内容相同、覆盖良性；**不同 ref 并发（同一运行的两个 GeoJSON）不是良性**——后写者覆盖 spec 后，先到请求的 `create_draft` 读到的是后者的 spec，会以 A 的标题 / 许可出版 B 的数据（实测：无互斥时 8 次里 6 次错配）。故加会话内互斥 `_publish_gate`（弱值字典），把「落盘 → 对 store 复核精确门 → 建草稿 → 提交任务」做成进程内原子。进门后以 store 为准重判：已有 spec 时按既有 spec 路径处理——并发与顺序提交同一语义（恰一个成功，后到者 422）。双击同 ref 仍会产生两个草稿（与 publications 路由同语义；UI 在途期间禁用按钮）。
- **建草稿后核对（review R3-1）**：精确门与 `create_draft` 之间 spec 仍可能被改（agent 加图层 / 跨实例并发），而 `create_draft` 内部重读 store。在提交任务（首个对外副作用）之前核对「快照层 == 所选层」，不一致 422——此时只留一个私有草稿，无对外副作用。跨实例残余因此降级为只剩「重复草稿」。

## D5 同步取消通道：前端经运行历史发现 run_id（轮询，零后端改动）
候选：① 响应头 `X-Python-Run-Id`（需 StreamingResponse 提前发头）——同步 POST 改流式后，submission_lock 竞态的 RunBusyError 无法再翻译为 409（headers 已发出），破坏既有并发 409 契约与测试；② 前端在同步 POST 在途时轮询既有 `GET /runs?status=running` 发现本会话 running 行 → 拿 run_id 发起取消。
选 ②：零后端改动、复用既有端点与可中断取消语义（cancel 端点 + executor 注册表）。同步 POST busy 时本就 409，running 行语义无歧义。ADR 披露：取消入口有 ≤1s 发现延迟。review P2-7：发现窗口内（≤800ms）**不**回退到上一次运行的 stale id（会打到已终态行 → 409 横幅），按钮禁用至 run_id 发现。

## D6 轮询恢复：cache 持久化在途 run，恢复只轮询不重提交
`workbench-cache` 增 `inflightRuns: {runId, cellId, sessionId}[]`（记录自带会话 id——整页刷新后面板 sessionId 短暂为 null 时兜底）；挂载时逐个 GET detail：queued/running → 接回 `pollRunUntilTerminal`；终态 → 合成结果写回对应单元格。永不重新 POST —— 不重复提交。review 对齐（P1-4 / P2-8 / P2-9）：
- 两条恢复路径（轮询 / 挂载前已终态）共用 `resultFromDetail`，产物同经 outputs 端点补齐——同一数据面；
- 恢复前**同步占位**再发请求（deps 抖动不双开轮询）；`saveInflightRuns` 只写本会话记录（跨会话清单不串写）；
- 完成结果经 `commitRunResultToCache` 直接落模块缓存——切 tab（卸载）期间完成的轮询不丢结果、不留 running 僵尸单元格（异步与同步运行的完成路径同款）。

## D7 新增端点与 auth
唯一新增 mutating 端点 `POST /sessions/{sid}/python/runs/{run_id}/publish`（body 传 `ref_id`；`Depends(require_owned_session)` 与其他 python 端点同纪律）；不进 PUBLIC_MUTATING_ALLOWLIST。

## D8 复核 reason_code 词表（闭集）
`PYTHON_RUN_FINGERPRINT_MISMATCH` / `PYTHON_RUN_LOCK_LOST` / `PYTHON_RUN_LOCK_BUSY`（同步 409 / 异步等待超帽 failed）/ `PYTHON_RUN_LOCK_UNAVAILABLE`（同步 503 / 异步等待期 failed，见 D14）/ `PYTHON_ENV_UNSATISFIED` / `PYTHON_ENV_DECLARATION_INVALID`（400）/ `PYTHON_PUBLISH_UNSUPPORTED_KIND` / `PYTHON_PUBLISH_REQUIRES_MAP_LAYER` / `PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS`（422，见 D13）；未确认复用 publications 词表的 `confirmation_required`（400）而非另造 `PYTHON_PUBLISH_NOT_CONFIRMED`；可投影门复用所选层自身的 blocker reason（典型 `source_data_unavailable`，422）；license 缺失复用 `license_unknown`（422）；预算 / 红线复用 `snapshot_budget_exceeded` / `snapshot_forbidden_content`。

## D9 出版的 license 由作者显式声明（review P0-2）
既有出版链的作者门 `license_blocker_if_missing` 对空 license 必返 422。候选：① 后端为工作台入口伪造默认 license（违反「版权不明不可发布」的链级不变量，且把作者责任转移给系统）；② 前端出版改为**确认表单**（标题 + 必填 license，空值禁用确认）。选 ②：与地图出版面板同语义，入口不绕过作者门。三层测试闭环——后端用例钉住「无 license → 422 / 有 → 200」；vitest 断言真实请求体含非空 license；j91 的 publish stub **镜像真门**（空 license → 422），UI 不过门即旅程失败（原旅程 stub 恒成功是 review 指出的盲区）。

## D10 环境声明解析从严（review P1-2 / P2-5 / P2-11）
- 超长行（>256）**typed 400 拒绝**，不截断——静默截断会把 `pkg>=1.13` 改写成 `pkg>=1.1`；
- URL 直链（`pkg @ https://…`）无法只读核实 → typed 拒绝，不降级为裸名存在性检查；
- 环境 marker 按当前解释器默认环境求值，不适用 → 整行无约束（不误判 missing）；
- 数量帽（16 行）由服务层统一 typed 400（schema 层不再设 422 帽——同一违例不设两种码）；
- 行尾注释按 pip 同一规则（`(^|\s+)#.*$`）剥离——`pandas>=2.0  # 生产用` 是 pip 合法写法，`packaging` 本身不剥注释（review P3）。

## D11 script_path 指纹按字节（review P2-12）
`decode(errors="replace")` 会把不同非法 UTF-8 序列折叠成同一 U+FFFD → 改动不可检。脚本文件改为对原始字节做 sha256（提交与复核同源）；inline 仍按 UTF-8 文本。

## D12 用户取消优先于锁丢失披露（review P2-3）
`request_cancel` 置位 `ActiveRun.user_cancel_requested`；收口路径仅在非用户取消时盖 `PYTHON_RUN_LOCK_LOST`——用户主动取消与锁丢失同时发生时不误标。时序边界（如实）：**锁先丢、用户后点取消**时行同样标成 `PYTHON_RUN_CANCELLED`（看门狗已置位的取消与用户取消在同一事件上汇合，无法也无需区分「谁先」——两者对用户都是「已取消」）。配套：`execute_queued_run` 的 claim（含 rowcount=0 出口与 DB 异常）移入 try/finally，任何出口都释放运行锁（review P0-1：取消竞态下锁残留会把会话阻塞至租约过期）。守卫测试必须**等到 `lock_lost` 置位之后**再发用户取消才有分辨力（第一版在置位前就返回，是空测——复核指出后重写，并以变异检验确认）。

## D13 清理路径「先 rollback 再释放」+ 排队心跳 + 锁存储失联的诚实码（review N2 / N7 / N3）
- **先 rollback 再 release**：PostgreSQL 上语句失败后事务处于 aborted 态，同一会话的下一条语句必败——不先 rollback，release 的 DELETE 被吞、锁行滞留到租约过期（150s 内该会话持续 `PYTHON_RUN_LOCK_BUSY`）。统一 `_release_run_lock`（rollback 与 release 均吞异常，不取代主流程的原始结果），四处清理出口共用。
- **排队心跳**：排队等待他实例持锁的行，`lease_until` 只有建行时的 15s 宽限；**持锁实例**的清扫器看不到本进程的 `_INFLIGHT`，15s 后任意读写都会把它扫成 `PYTHON_RUN_EXECUTOR_LOST`——正中「一个运行、另一个排队」的目标场景。等待环每 5s 给 queued 行续 15s 租约；本进程等待中失联则心跳停止、租约自然过期（孤儿仍可被扫）。
- **锁存储失联 ≠ 锁被占用**：`acquire` 只捕唯一冲突 `IntegrityError`，连接类 `DBAPIError` 上抛——同步路径回滚后翻译 503（`PYTHON_RUN_LOCK_UNAVAILABLE`，不建行不进沙箱），并补一次 owner 条件释放（INSERT 可能已提交而回执丢失，不释放会滞留到租约过期）；异步等待环内失联先退避重试 2 次再收口成 typed 失败（否则 15s 后被清扫成误导性的「process restart」；第一次瞬时错误就判失败过于激进）。旧实现把连接故障吞成假 409「锁被占用」。
- **未修的残余（review R3-2）**：心跳只覆盖锁等待环。本进程 FIFO 队列里排在前一个运行之后、尚未出队的行仍只有 15s 租约——多实例下若该会话的轮询被路由到别的实例，会被它的清扫器扫成 `PYTHON_RUN_EXECUTOR_LOST`（单实例不受影响：本进程清扫白名单覆盖）。完整修复需要一类按会话常驻的后台心跳任务，生命周期风险与本波实测过的「清理路径吞取消 → 进程挂起」同类；收益只覆盖「多实例 + 同会话连发 ≥3 个异步运行 + 轮询跨实例路由」这一组合，记入 LEDGER 后置。

## D14 工作台入口不加图层选择器（精确范围门的取舍）
候选：① 在工作台确认表单里加图层多选，让作者在多图层 spec 上选范围；② spec 还有其他可投影层时 typed 422，引导到既有地图出版面板（那里已有预览 + 图层选择 + 字段白名单）。选 ②：地图出版面板是范围选择的唯一权威面，工作台入口只服务「把这一个产物出版」的单层场景——不新建第二套范围选择 UI；多图层需求由既有面板承接。
