# REVIEW — GOAL-20261219-P5-PYTHON-WORKBENCH-V3

独立对抗 review：general-purpose subagent #3（只读，独立于实现者），10 个对抗面
（并发取消正确性 / 指纹边界 / run_lock 竞态 / env_check 解析面 / publish 门序与
副作用 / 前端恢复竞态 / 迁移 / auth / 测试质量 / 所有权越界）。

## 第一轮结论：FIX-FIRST

计数：**P0 ×2 / P1 ×4 / P2 ×15**。

| 级别 | 编号 | 问题 | 清偿 | 证据 |
|---|---|---|---|---|
| P0 | P0-1 | `execute_queued_run` 的 claim（含 `rowcount==0` 的 return 与 DB 异常）在 try/finally 之前——锁已在本进程手中却不释放；取消竞态下会话被阻塞至租约过期（150s，单实例同样命中） | claim 移入 try，任何出口经 finally 释放 | `test_claim_miss_exit_releases_lock`；`test_run_lock.py` 12 passed |
| P0 | P0-2 | 前端出版请求不带 license，而出版链作者门对空 license 必返 422——WP5 的 UI 端到端死路；单测手工带 license、j91 stub 恒成功，双双绕过该门 | 出版改为**确认表单**（标题 + 必填 license，空值禁用确认）；j91 stub 镜像真门（空 license → 422）并断言请求体；vitest `toEqual` 断言真实请求体 | vitest「出版 → 确认表单」3 例；j91 passed (16.3s)；后端 `test_publish_license_missing_blocked_422` 钉门（DECISIONS D9） |
| P1 | P1-1 | `create_run` 清理路径的 `release_session_run_lock` 未设防——db 会话 pending-rollback 时 release 抛错取代原始异常（与「清理异常取代取消」同家族）；`register_active` 也在保护外 | 两处 release 均 try/except；register 纳入保护 | 代码审视；python_exec 全套通过 |
| P1 | P1-2 | `MAX_REQUIREMENT_LENGTH` 静默截断改变声明语义（`pkg>=1.13` → `pkg>=1.1`） | 超长行 typed 400 拒绝，不截断 | `test_overlong_line_rejected_not_truncated` |
| P1 | P1-3 | 出版链缺「可投影层」门：本入口跳过 preview，软阻断 `SOURCE_DATA_UNAVAILABLE` 不拦 job——零可投影层仍建草稿 + 提交任务 | fresh 路径先 `hydrate_geojson_sources` 核实再落 spec；既有 spec 路径以 `plan.publishable` 为门（软阻断升级 422 `source_data_unavailable`） | `test_publish_fresh_session_unresolvable_ref_422_no_residual_spec`、`test_publish_existing_spec_unprojectable_layer_422` |
| P1 | P1-4 | 恢复「挂载前已终态」分支合成结果 `artifacts: []`——恢复后的运行没有上图/出版/下载按钮（与轮询路径口径分叉） | 抽出 `resultFromDetail`，两条恢复路径共用，终态分支也经 outputs 端点补齐 | vitest「终态恢复同口径补齐」（断言上图/出版按钮 + 缓存内 geojson_refs） |
| P2 | 1 | `idx_python_exec_session_lock_lease` 无查询使用（全部按 session_id PK） | 迁移去掉该索引（downgrade 对称） | alembic 升/降/重升 SQLite 实测；`sqlite_master` 仅 PK 自动索引 |
| P2 | 2 | `acquire` 的 `except Exception` 过宽（连接错误也走 takeover）；「INSERT 失败→持有者恰在此时 release→takeover 零行」返回假 409 | 仅捕 `IntegrityError`；takeover 零行重试一次 INSERT | `test_run_lock.py` 原语 6 例 |
| P2 | 3 | 用户主动 cancel 与锁丢失同时发生时被盖上 `PYTHON_RUN_LOCK_LOST`（误标） | `request_cancel` 置位 `user_cancel_requested`；盖章加守卫 | `test_user_cancel_wins_over_lock_lost_disclosure` |
| P2 | 4 | `env_check.py` 的 `isinstance(SpecifierSet(...), SpecifierSet)` 恒真死防御 | 删除 | 代码审视 |
| P2 | 5 | marker 被忽略且不求值（`pkg>=1.0; python_version<"3.4"` 被误判 missing）；URL 直链静默降级为裸名 | marker 按当前解释器默认环境求值（不适用 = 无约束）；URL 直链 typed 拒绝 | `test_marker_not_applicable_line_is_skipped`、`test_url_direct_reference_rejected` |
| P2 | 6 | fresh 会话 `save_mapspec` 在 `create_draft` 之前——草稿 422 后最小 spec 残留；并发双击各写一个最小 spec | **部分采纳**：可投影核实前移到落盘之前（ref 失效不再残留 spec）；「create_draft 成功后再落 spec」不可行（create_draft 读的就是 store 里的 spec）；并发双击经分析为**良性**——source/layer id 由 geojson_ref 确定性导出，并发写入内容必然一致，双击产生两个草稿与 publications 路由同语义，UI 在途期间禁用按钮——不引入会话内互斥（理由记入 DECISIONS D4） | `test_publish_fresh_session_unresolvable_ref_422_no_residual_spec`；残余披露见下 |
| P2 | 7 | 同步运行的 ≤800ms 发现窗口内取消目标回退到上一次运行的 stale `activeRunId` → 取消打到已终态行 → 409 横幅 | `cancelTargetRunId = pollingRunId ?? syncRunId ?? (busy ? null : activeRunId)`；按钮 `disabled={!cancelTargetRunId}` | vitest「run_id 未发现前取消按钮禁用」 |
| P2 | 8 | 恢复完成后把**跨会话**在途清单写进单一会话键 | `saveInflightRuns` 内部按会话过滤（所有调用方受益） | vitest「saveInflightRuns 只写本会话」 |
| P2 | 9 | 恢复 effect 的防重入检查与 `inflightRef` 写入之间隔着 await（deps 抖动可双开轮询）；卸载不中止已启动的轮询 | **同步占位**（await 之前）防双开；卸载**不中止**而是让完成路径经 `commitRunResultToCache` 直接落缓存——中止反而会把结果丢在已卸载实例里、留下 running 僵尸单元格 | vitest「恢复轮询期间切 tab 后完成：结果落缓存，重挂载直接读回终态」 |
| P2 | 10 | `cancel_run` 重读仍是 queued 却返回 `already_finished`（语义错） | 重读仍 queued 时重试一次翻转；再零行才 409 | 存量 `test_queued_cancel_claim_race_falls_through_to_running_cancel` 通过 |
| P2 | 11 | 声明数量超帽：schema 层 422 与服务层 400 两种 typed 码 | 服务层统一 typed 400（schema 去掉 `max_length=16`） | `test_too_many_declarations_typed_400_service_authoritative`；OpenAPI 快照随之刷新 |
| P2 | 12 | 指纹 `decode(errors="replace")` 把不同非法字节序列折叠成同一 U+FFFD → 改动不可检 | 脚本文件按原始字节 sha256 | `test_fingerprint_byte_exact_for_invalid_utf8` |
| P2 | 13 | `void 0;` / `void restoreSessionId;` 残留 | 删除 | lint 0 |
| P2 | 14 | DECISIONS D4（按钮禁用 vs 实现无按钮）/ D7（端点路径）/ D8（`PYTHON_PUBLISH_NOT_CONFIRMED` vs 实现 `confirmation_required`）与实现不符 | D4/D6/D7/D8 对齐实现；新增 D9-D12 记录本轮决策；PLAN.md 加实现对齐注 | 文档审视 |
| P2 | 15 | `runAll` 仅对 `PYTHON_ENV_UNSATISFIED` fail-fast，网络错误继续跑后续单元格 | 提交类硬失败（无结果返回）同样终止 | vitest「runAll 遇提交类硬失败即停」 |

### 第一轮「查过无发现」面（reviewer 明确声明）

取消/异常传播修复本体；指纹复核三态；run_lock 时区（naive UTC 双方言一致）；publish 翻译与
门序；迁移 0124 downgrade 对称与双方言守卫；路由/auth（publish 不进 allowlist、LOCK_BUSY
409 分流）；测试质量（真断言、无时序脆弱）；文件所有权（禁改文件零命中）。

## 第二轮：清偿复核 —— FIX-FIRST

第一轮 P0-1 / P0-2 / P1-1 / P1-2 / P1-4 清偿有效；P1-3 只清了一半，并确认一条新 P1。

| 级别 | 编号 | 问题 | 清偿 | 证据 |
|---|---|---|---|---|
| P1 | N1 | 可投影门用的 `plan.publishable` 对**全部层**求 any：点「出版」一个产物会把整张图出版（却用这一个产物的标题 / license）；所选层源失效而其他层可投影时「过门但缺层」仍返回成功 | 精确范围门 `_gate_selected_layers`：所选层不可投影 → 透出其自身 blocker；spec 还有其他可投影层 → `PYTHON_PUBLISH_SPEC_HAS_OTHER_LAYERS`（422，引导地图出版面板，DECISIONS D13） | `test_publish_existing_spec_with_other_projectable_layers_422`、`test_publish_selected_layer_unprojectable_is_422_even_if_others_project` |
| P2 | N2 | 清理路径 release 前没先 rollback——PG 上 aborted 事务内 DELETE 必败，锁滞留到租约过期 | 统一 `_release_run_lock`（先 rollback 再 release，均不取代原始结果），四个出口共用 | 代码审视；全套通过 |
| P2 | N3 | acquire 收窄后，等待环内连接类异常被 dispatcher 吞掉、行滞留 queued，15s 后被扫成误导性的「process restart」；同步路径变 500 | 同步：`RunLockUnavailableError` → 503；异步：`_fail_row_quietly` 收口 `PYTHON_RUN_LOCK_UNAVAILABLE` 再上抛 | `test_sync_run_returns_503_when_lock_store_unreachable`、`test_queued_run_fails_typed_when_lock_store_unreachable_while_waiting` |
| P2 | N4 | **我写的守卫测试是空测**：`request_cancel` 置位 cancel_event 后假 runner 立即返回，此时 `lock_lost` 仍为 False，守卫根本没被走到（reviewer 把实现换回旧版，用例照样通过） | runner `ignore_cancel=True` 只等 hold；轮询到 `lock_lost` 为 True **之后**再取消 | 变异检验：守卫改回 `if handle.lock_lost:` 后用例失败（实得 LOCK_LOST） |
| P2 | N5 | fresh 路径仍会残留最小 spec：要素 / 字本预算、快照红线这类 422 在 `save_mapspec` 之后才抛 | 真实规划链对**未保存**的 spec 离线预演（`state_hint` 直供 spec）+ 离线调 `build_publication_snapshot` | `test_publish_fresh_session_preflights_snapshot_budget_no_residual_spec` |
| P2 | N6 | 错误横幅丢掉后端 typed 文案（只剩「API error: 422」） | 四处 catch 改 `describeApiError` | vitest 400 / 422 文本断言 |
| P2 | N7 | 排队等锁的行只有 15s 租约且不续——**持锁实例**上的任意读写会把它扫成 `PYTHON_RUN_EXECUTOR_LOST`，正中「一个运行、另一个排队」 | 等待环每 5s 续 15s 租约（本进程失联则自然过期） | `test_queued_run_heartbeats_lease_while_waiting_for_lock`（变异检验通过） |

**P2-6 评判修正**：第一轮我把并发双击判为「良性」——只对**同一 ref** 成立。不同 ref 并发（同一
运行的两个 GeoJSON）时，后写者覆盖最小 spec，先到请求会以 A 的标题 / license 出版 B 的数据。
变异检验实测：去掉互斥后 8 次里 6 次错配。已加会话内互斥 `_publish_gate`（弱值字典）并写入
DECISIONS D4；残余跨实例双标签页在 ADR 披露。

## 第三轮：定向复核 —— ACCEPT

第二轮 N1–N7 与 P3 清偿全部有效，无新 P0 / P1。reviewer 以一次性插件把 `_publish_gate` 换成
空锁重跑并发用例：12 次里 8 次失败，确认互斥是必要且被测试覆盖的。

新发现一条 P2 与若干 P3。处置如实如下（R3-2 **未修**，记为残余；其余已清偿并以变异检验或
用例覆盖）；未采纳的第一轮 P3 经 reviewer 评判为可接受（空闲取消按钮是 v2 既有行为且有存量
用例；恢复循环卸载中止窗口极窄）。

| 级别 | 编号 | 问题 | 处置 |
|---|---|---|---|
| P2 | R3-1 | 精确门与 `create_draft` 之间有 await 窗口：期间 MapSpec 被改（如 agent 加图层），快照会带上门没批准的层 | **已修**：建草稿后、提交任务（首个对外副作用）前核对「快照层 == 所选层」，不一致 422（只留一个私有草稿）。`test_publish_verifies_scope_after_draft_when_spec_changes_mid_flight`（变异检验：核对恒通过后用例失败） |
| P3 | R3-2 | 本进程 FIFO 队列里等前一个运行跑完的行同样只有 15s 租约，多实例下会被别的实例扫掉（单实例不受影响） | **未修，记为残余**：完整修复需要新增一类按会话常驻的后台心跳任务——与本波实测过的「清理路径吞取消 → 测试进程挂起」同属一类生命周期风险；收益只覆盖多实例下同一会话连发 ≥3 个异步运行且轮询被路由到别的实例这一组合。已写入 ADR 残余风险与 LEDGER 后置项 |
| P3 | R3-3 | 既有 spec 路径没有任何写入，预演只多花投影 CPU | **已修**：既有 spec 路径只过精确门、不做快照预演（`create_draft` 自带硬阻断） |
| P3 | R3-4 | 503 路径没做按 owner 的条件释放（INSERT 已提交但回执丢了会滞留到租约过期） | **已修**：失联出口经 `_release_run_lock` 补一次 owner 条件释放；用例模拟「已提交但回执丢失」并断言锁行不残留（变异检验通过） |
| P3 | R3-5 | 等待环里第一次瞬时错误就把运行判失败 | **已修**：退避重试 2 次（0.5s / 1s）后才收口为 typed 失败。`test_queued_run_survives_transient_lock_store_error` |
| P3 | R3-6 | 共享 `describeApiError` 的 TypeError 分支硬编码中文（非本波所有权） | **已修**：调用点先判 `TypeError`，用翻译后的 fallback；vitest 断言网络错误不透出硬编码中文 |
| P3 | R3-7 | 守卫用例在 `status == cancelled` 时就读 `error_code`，可能早于盖章事务 | **已修**：等执行器注销该 run（盖章之后）再断言 |
| P3 | R3-8 | fresh 会话不同 ref 并发时两个都成功，顺序提交时第二个却 422 | **已修**：进门后以 store 为准重判，已有 spec 时按既有 spec 路径处理——并发与顺序同一语义（恰一个成功、后到者 422） |

**v2 存量用例的调度竞态（非 review 项，自查发现）**：`test_async_run_detail_polling_shows_lifecycle`
在 POST 返回后立刻 GET detail 并断言状态 ∈ {queued, running}，而 `controllable_runner` 默认只持
20ms——负载下 GET 的 SELECT 会晚于 dispatcher 的整条收口链，读到 `succeeded`（全量约 1/6 概率
失败）。我最初误判为「瞬时 DBAPIError 被等待环放大」，加重试后仍复现才定位到真因。已改为
确定性写法：让该运行持锁、等 runner 启动后再读（必为 `running`）、再放行；改动仅此一个用例
（+9/−2），修后全套连跑多遍稳定。

## 清偿过程中自引入并修掉的问题（如实记录）

1. **cancel_run 缩进错位**：P2-10 的一次 Edit 把 `if status == "queued":` 写成 8 空格缩进，
   嵌进了 `if status in _TERMINAL_STATUSES:` 的 return 之后——整个 queued 取消分支变成死
   代码，3 个存量用例回归（取消 queued 行 → 409）。经 `git diff` 整体复核本轮改动定位并
   修正；教训：改动后必须用 diff 复核结构，不能只看 Edit 成功回执。
2. **三条自写用例的竞态写法**（WP8 遗留，负载下暴露）：
   - `test_async_script_unchanged_executes`、`test_async_run_detail_carries_same_projections`：
     异步 POST 返回后立刻 GET detail、不等 dispatcher（实得 running/queued 均非用例语义）
     → 改为有界轮询到终态；
   - `test_watchdog_cancels_run_and_discloses_when_lock_lost`：只等 `status==cancelled` 就
     断言 `error_code`，而盖 `PYTHON_RUN_LOCK_LOST` 是收口之后的**独立事务**，负载下抢在
     盖章提交前读到 outcome 自带的 `PYTHON_RUN_CANCELLED` → 轮询条件改为等盖章码。
   修复后全套连跑 10 遍 171 passed（含高负载窗口）。
3. **一次 Edit 吞掉了存量用例的函数头**：给 `test_runs_publish.py` 追加用例时，old_string 以
   `test_publish_cross_session_not_visible` 的 def 行结尾而 new_string 没带回——函数体成了新
   用例的尾巴（语法合法、能编译、甚至能通过），等于静默丢了一个用例。靠「改动后核对结构」
   （数 test 函数个数）发现并恢复。
4. **一条自写测试是空测**（第二轮复核发现，见 N4）：「用户取消优先于 LOCK_LOST」
   的守卫用例在 `lock_lost` 置位前假 runner 就返回了，守卫从未被走到。重写为强制时序，并以
   变异检验确认；此后新增的每条守卫 / 并发 / 心跳用例都做了变异检验。
