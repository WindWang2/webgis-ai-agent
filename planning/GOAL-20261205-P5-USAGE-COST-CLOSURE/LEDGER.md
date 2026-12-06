# LEDGER — GOAL-20261205-P5-USAGE-COST-CLOSURE

goal-loop 记账（本波次专用；不改共享 `.goal-loop-ledger.md`）。

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 0 | worktree `../wt-20261205-p5` + 分支 `zcode/p5-usage-cost-closure-20261205-fdb208fb`（基线 fdb208fb4 实测未前移）；开局三读（master log / open PR #2360 #2361 / ADR-0326 + §16 + 五个核心文件全文）；venv 安装（后台） | git rev-parse = fdb208fb4 ✅ | 通过 | subagent 审计 |
| 1 | subagent A（宿主侧调用点全量审计，7 点清单）+ subagent B（两账本字段对齐/消费方/约束审计）返回；关键硬约束确认：`ck_ctr_status` 闭词表 → 带外记录只落 chat_usage_records；UsageEntry cost 无 totalFromProvider → Pi 侧标 estimated（DECISIONS D1/D2） | 两报告交叉核对 ✅ | 通过 | WP1/WP2 实现 |
| 2 | WP1+WP2 实现：usage_ledger 带外族（out_of_band_turn_id/build_out_of_band_fact/persist_out_of_band_record/record_out_of_band_call/out_of_band_usage_totals）+ session_usage_summary 合流（merged totals/cost_sum/cost_source 闭合四态/披露块）；pi_usage_ledger 成本累计；mapper cost_from_provider 加性提取；transport ContextVar + classify 入账挂点；wiring 绑定；planner/title 两调用点接入；pi_rpc_client WP3 分类器 + typed 投影；runtime continuation.usage_summary | py_compile 9 文件 OK ✅（唯一 warning 为既有代码） | 待跑测 | venv 就绪后跑测试 |
| 3 | 测试首跑：新套件 test_usage_cost_closure.py（15 用例）+ 既有 test_pi_usage_ledger.py（6）→ 18 过 3 败 | 失败根因：①out_of_band_usage_totals 的 `COALESCE(SUM,0)` 把全缺价（NULL）显示成 0（违反「不写假值」）→ 去 coalesce，None 语义保留；②runtime 测试漏挂 price_table fixture（期望值按有价表写）→ 补 fixture | 修复后 21 passed ✅ | 回归集 |
| 4 | 回归：tests/unit/chat/ + test_pi_decision* + test_pi_turn_runtime_attempts（109 过）+ tests/test_g37_session_model_runtime.py（49 过）；ruff 全仓 | 109+49 passed ✅；ruff 报 2 处：1 处自己测试 F841（改断言修复）、1 处 tests/unit/workflow_runtime F401 —— stash 复测确认为**基线红**（clean master 同报）→ 顺带清 1 行 unused import | 全绿 ✅ | api_contract |
| 5 | api_contract 套件（61 过 1 败）：败者 test_response_model_coverage 列出的端点（print-layout/publications-shared/cube-window/model-authoring/map-comparison）全部非本目标产物 → stash 复测干净 master **同败**（继承基线红，与上波 P5 PR_BODY 记录的处理一致：如实记录不越界修复）；字段契约闸 test_field_contract **通过** → `git diff --stat -- tests/quality/snapshots` 为空（零漂移）✅ | 基线红复测 ✅ + 快照零漂移 ✅ | 通过 | 关键子集第二遍 |
| 6 | 关键子集第二遍：21 passed（两遍一致）✅；自查发现 turn_id 全局唯一约束 vs 幂等键缺 session 维度 —— 行为异常 provider 跨会话重用响应 id 会把第二会话误判重放 → 哈希输入加入 session_id（幂等域 = (session, caller, event_id)）+ 新增跨会话隔离断言 | 21 passed + ruff 0 ✅ | 通过 | 独立 review |
| 7 | 补端到端用例 `test_usage_recorder_block_reaches_runtime_diagnostics`（usage_recorder 块经 runtime 路由 vendor_diagnostics 透出、自由文本不出进程）→ closure 文件 16 用例；PR_BODY 计数同步（22 passed）；worktree 自有 venv 安装完成后以**本仓 venv** 权威复跑 Oracle 子集 | 22 passed（own venv）+ ruff 0 ✅；commit amend 至 0b0451fa9 | 通过 | review 结论回填 + PR |
| 8 | 独立 review 终版：**ACCEPT-AFTER-FIXES**（P0×0/P1×1/P2×1/P3×6）。清偿：P1-1 Pi 缺价伪造 0（cost_entries 计数门 + 断言锁定）；P2-1 TOCTOU（IntegrityError=幂等命中）；P3-1 requested_model 入 usage_json；P3-2 projection 纯读防 LRU 污染（88 邻接测试过）；P3-3 日志去重；P3-4 粘连行拆分；P3-5 count 窗口语义注释；P3-6 记录项（以最终 HEAD 合并） | 22 passed + ruff 0（每轮清偿后复跑）✅ → 清偿后 ACCEPT；REVIEW.md 落盘；commit amend 至最终 HEAD | 通过 | rebase + PR |
