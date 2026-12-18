# DECISIONS

## D0 初始约束
- 采用独立 worktree；所有写操作由主 agent 执行。
- 上游已发布 v1.9.0/v1.9.1/v1.10.0，因此 WP6 必须包含 v1.9.x 评估报告，但不升 pin、不改 floor。

## D1 路径与事实校正（开局三读后）
- 任务书中的 `app/services/chat/model_runtime/tool_catalog.py` 在当前 master 不存在；tier-2 密集面实际唯一实现为 `app/services/tool_catalog.py`（WP2 在此落地，零触碰禁改 `model_runtime` 其它文件）。
- #2462 open PR 的 60 个文件与本目标拥有/禁改面无重叠；`app/tools/*` 中待压缩文件也未与 #2462 重叠。
- v1.9.0/v1.9.1/v1.10.0 已发布，但其 §3 六步评估义务已在 `docs/PI_UPSTREAM_SENTINEL.md` §7/§8/§10 清偿；本波 WP6 复跑 v1.8.0→main 并在新节如实引用该事实，不重复制造已清偿义务。

## D2 WP1 参数描述分级上限
- 采用审计建议：参数数 n≤5 → 240 字符；6≤n≤10 → 200；n>10 → 160。
- 依据：tier-2 工具说明上限 640 字符（ADR-0347）约为 18KB 单域预算 3.5%；参数描述是同一 schema 字节预算消费者，低 arity 允许一个 typed 合同参数携带形状说明，高 arity 必须更严以防「参数面」成为说明护栏旁路。该分级使单参数文本保持在工具说明上限的 25–37.5% 内，并把当前最大旁路（spawn_subagent.role 742）压回选择语义所需最小事实。

## D3 WP2「意图命中」的强信号裁决
- 裸 fresh 域关键词只决定候选进入密集面，不能单独授权吃保留带：canonical network/multi 首轮必然命中 network/raster 等域，若裸词即激活，保留带会被确定性吃光（实测 network 余量 1522→186、multi 1038→110，structural gate 两case 转红）。
- 因此本实现把 WP2 的「命中」裁为**强当期需求信号**：(a) 计划声明域命中候选所属域，或 (b) query token 精确命中该工具名本身。sticky/surface 只是连续性/阶段上下文，不单独构成当期需求；工具描述中的泛用英文词只可用于既有 rank，不可触发 reserve 激活（独立 review P1 清偿）。
- 激活仍按原 rank 贪心、受同一硬预算约束；装不下写入 `on_demand_activation.not_activated` 并逐项记录工具/原因/所需字节。激活原因写入 `activation_disclosure` / `last_selection_disclosure()`，并 info log 落工具名与 reason。

## D4 WP3 索引实现选型
- 采用 SQLite 派生索引而非 JSON 字典索引：JSON 索引即使按键组织，每次读取仍需解析全文件，不能真正消除 P3-18 的线性读；SQLite `(session_id, round)` / `(session_id, fork_merge_source)` 索引让 fork-merge 与导出只读命中会话行。
- 源 JSONL append-only，因此 freshness 指纹取源文件大小；索引缺席/损坏/落后即全量重建，临时库 + `os.replace` 原子替换。索引是可删除缓存，不是第二事实源。
- 索引只存白名单投影；`fork_merge` 的来源会话/原始 ts 是合并幂等所需的最小结构化事实，自由文本与完整 tool_args 不入索引。

## D5 WP4 产物失败分型语义
- `target_registration_conflict` 与同 id 幂等 skip 必须区分：逐字段一致（除 session_id）才是幂等；任何登记事实不同都不能被 target 静默吞掉。
- `source_artifact_missing` 只阻断血缘边的完整重建，不阻断产物登记复制：来源账本中产物本身仍是事实，缺失的是边的另一端点。
- `lineage_edge_duplicate` 按来源 inputs 中重复边判定；这是唯一能在合并侧确定的重复边事实。重复合并时已存在条目仍参与诊断，失败事实每次如实披露。

## D6 WP5 探测会话名单
- 探测判定用封闭精确名单（`pi-doctor` / `pi-observability` / `budget-report` / `budget-cli`），不用 substring：生产会话可能合法包含 probe 字样，不能被误排除。
- 生产口径排除的是 surface projection 的 last-wins 投影；探测自身仍单列样本数与最近投影，满足「隔离但不隐身」。

## D7 WP1 回归修复（spawn_subagent）
- 压缩说明时不得把 role 名只藏进 role 参数：`test_spawn_tool_description_documents_role_budgets` 要求工具级说明逐角色披露预算，因为模型在选择工具时先读工具级说明。
- 采用紧凑注册表生成表（轮/工/重/墙钟/权）恢复 13 个 role 名与预算，tool description 仍满足 tier-2 ≤640 字符；`doc_crosschecker` 的 `墙钟≤90s` 事实保持显式可见。

## D8 预算 CLI 默认口径与终态余量修正
- `python scripts/pi_tool_description_budget.py`（无 flag）按验收字面默认执行 `--check + --report`；显式 `--check` / `--report` 行为不变。默认值在进入 fresh_catalog 前归一化，禁止递归调用 main。
- 终态对 `query_local_poi.subtype` 再做 28 字符不改语义压缩（例子与约束保持），把 canonical 动态面余量从 1265 提升到 1293，高于 12-15 波 pi_doctor 口径 1273；压缩量刻意低于触发下一件 561 字符候选回填的阈值，不靠减少激活能力换余量。

## D9 ruff 基线红灯的边界裁决
- `ruff check app/ tests/ scripts/ main.py manage.py` 在 CI pin ruff 0.16.8 与本地 0.17.6 下均只剩 1 个失败：`tests/unit/python_exec/test_runs_orchestration.py:314` DTZ001。该失败在干净 `origin/master` 同命令复现，是 #2457/python_exec 占用域的基线残留；并行 P1 PR #2463 的 DEC-7 已作同口径裁决。
- 本目标边界明确禁止 diff `python_exec` 文件，且 DTZ ratchet 注释禁止新增 per-file 豁免；因此本波不改该文件、不新增豁免，PR_BODY 如实披露此项 Oracle 受并行占用面阻塞。本波所有改动文件单文件 ruff 均绿。

## D10 独立 review 清偿裁决
- WP2 激活的 `explicit_tool_intent` 复用既有 tokenization，但标识集合只取工具名；`_explicit_match_count` 的描述技术词口径继续只服务 rank，不授权消耗 reserve。
- 决策日志索引 freshness 升级为 `(size, mtime_ns)`，并实际使用 `(session_id, fork_merge_source)` 辅助索引读取 target 侧二级幂等键；`MergeSourceReport` 补齐 WP4 三个 typed 键。
- review 其余 P2/P3 不阻断：嵌套参数描述为 WP1 顶层口径外残余；`--json` 无 flag 双 JSON 文档为次要 CLI 边界；artifact merge 整体 IO 失败延续 never-raise 空报告纪律，均在 PR_BODY 残余风险披露。
