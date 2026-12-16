# PR: p5(GOAL-20261214-P5): Pi 会话分叉族 v2（逐 turn 检查点 + 任意 turn 真实恢复点 + 分叉族树）+ #2428 #2429 清偿 + 哨兵复跑 + j77（ADR-0344）

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261214-P5 任务书（`/goal-loop` 全自动；ADR-0342 PR_BODY「已知残余」的直接清偿）；`Closes #2428`、`Closes #2429`
- Baseline：`origin/master @ 8e78987a1`（2026-12-14，执行时实测未前移；与任务书快照比对：无漂移）
- Dedup：issues #2428/#2429 执行时均 OPEN 且无关联 PR（`gh issue view` 实测）；12-12 P5（#2420/ADR-0342）为前置已合并；兄弟波边界 = P1 迁移/锁文件/CHANGELOG、P2 prompt/portable 下沉、P3 分片红灯测试、P4 GeoAI 前端，本 PR diff 零接触（逐文件核对）

## 根因与证据（Problem Evidence）

1. **历史检查点物理不保留**：`save_continuation_checkpoint` 对已解析 ref 原地覆写（`app/services/chat/continuation_checkpoint.py` overwrite 路径）+ 别名只有 `continuation-checkpoint:latest` → 历史 turn 检查点序列被抹掉；ADR-0342 分叉对非 latest turn 只能 typed `absent`（`session_fork.py` `checkpoint_absent_for_turn`）——「任意 turn 分叉」无真实恢复点
2. **#2428（Medium）**：`session_cancellation.py:70-74` 只要 `PiBridge.abort` 不抛异常就记 `aborted=True`；桥接三类跳过路径（错会话 `agent_pi_bridge.py:2997`、控制门超时 `:3058`、目标 turn 已交接 `:3067`）返回空字典 `{}`（未发送取消 RPC），接缝把 `{}` 冒充成已中止——Pi 子进程与在飞工具仍继续
3. **#2429（Low，#2390 L1 残留）**：`harness_kernel/settle.py` 收据缓存/turn 锁上限 256 而 `_pending_end_turns` 无硬顶（`:145` 定义、`:545` put），超时键堆积可无限增长
4. **分叉族无读面**：fork meta/index 是单一事实源（ADR-0342），但无族树端点与前端面板；分叉按钮已建（ADR-0342 WP3）但宿主未接线（`chat-tab.tsx` 未传 forkTurnId）——生产不可达
5. **债务**：`session_fork.py` 15 处 `dict[str, Any]`（CI Debt Ratchet dict_str_any 计数面）
6. **哨兵标签漂移**：`scripts/pi_upstream_sentinel.py` 报告四栏裁决硬编码 `v1.7.0`（pin 已 v1.8.0）——报告文案与 gitlink 事实不符

## 改动清单（Architecture & Files）

- **WP1 逐 turn 检查点保留**：latest 指针语义不变；同一载荷另落**独立新 ref** + 逐 turn 别名 `continuation-checkpoint:<turn_id>`（独立 ref 是保留语义的物理前提——latest 原地覆写会抹历史）；保留索引 `continuation-checkpoint:index` 按写入顺序记账，每会话保留最近 **8** 个，第 9 个写入从最旧端 `delete_ref` 清理（删 ref 连带删别名）；别名保留字守卫（latest/index/空 turn_id 不落逐 turn 别名）；全链 never-raise。修改：`app/services/chat/continuation_checkpoint.py`
- **WP2 任意 turn 真实恢复点**：`load_continuation_checkpoint_at_turn` 先查逐 turn 别名再回落 latest 匹配（既有会话兼容）；`revalidate_continuation` 加性可选 `checkpoint` 参数——分叉核验**分叉点时刻的检查点**（修 latest 与分叉点漂移时的张冠李戴）；`_restore_block` 传入继承载荷。修改：`continuation_checkpoint.py`、`app/services/chat/session_fork.py`
- **WP3 分叉族树**：服务层 `fork_family_tree`（meta 链上行定族根 [环防护 32] + fork index BFS 下行；创建时快照披露；成员可见性 = `verify_session_owner` 同谓词且只过滤呈现不剪子树 + 请求会话兜底；触界 64 / 链深 32 → `truncated=true`）+ 新文件 `app/api/routes/session_fork_views.py`（`GET /chat/sessions/{id}/fork-tree`，router 自带 `/chat` 前缀，`require_owned_session`+`get_current_user`+`get_owner_token`，独立路由文件以避开 P2 正在下沉的 `session_model_views.py`）+ `app/main.py` 挂载（import+include 各 1 行）。前端：新文件 `frontend/components/chat/fork-tree-panel.tsx`（零新依赖；非分叉族/失败整卡隐藏；节点点击走宿主 `onOpenSession`）+ `fork-tree-panel.test.tsx`；`continuation-panel.tsx`（`turn_id` 字段 + 分叉 turn 派生 + 成功广播 `webgis:fork-tree-changed`）；穿线 `chat-tab.tsx`（挂载+prop）→ `context-panel.tsx`（prop+双挂载点）→ `streaming-chat-host.tsx` → `app/page.tsx`（`handleSelectSession`）；i18n `chat.json` 双语 `forkTree` 键（各 +11 行）
- **WP4 #2428**：桥接三类跳过路径返回 `{"skipped": true, "reason_code": abort_skip_wrong_session | abort_skip_gate_timeout | abort_skip_turn_handed_over}`（不改 RPC 协议与成功路径）；接缝区分「已发送取消 RPC 并确认」（非 skipped → `aborted=True`）与「桥接跳过」（→ `aborted=False` + `skipped` + `reason_code`）。修改：`agent_pi_bridge.py`（净 +1 行——god_modules slack 贴边约束，见 DECISIONS D12）、`session_cancellation.py`
- **WP4 #2429**：`_PENDING_END_TURNS_MAX = 256`（与收据/锁同量级）；超限**拒绝新挂起**（取消本次 end_turn 任务 + `pending_end_turns_saturated` 失败收据），已挂起 Future 一律不驱逐；同键重试不触发拒绝。修改：`harness_kernel/settle.py`
- **WP5 类型化与文档**：`session_fork.py` 15 处 `dict[str, Any]`/`Dict[str, Any]` → 11 个 TypedDict（对外 JSON 形状不变；`rg` 计数 0）；`docs/PI_RUNTIME_CONTRACT.md` §22「会话分叉族 v2」；新文件 `docs/adr/0344-pi-session-fork-family-v2.md`
- **WP6 哨兵复跑**：`pi_upstream_sentinel.py --from v1.8.0 --to main` 与 `--to v1.10.0` 双跑（隔离构建/pi_doctor/双契约测试全 PASS；报告落 `planning/GOAL-20261214-P5-PI-FORK-FAMILY-V2/sentinel-*.md`）；脚本标签改为 gitlink 实测派生；`docs/PI_UPSTREAM_SENTINEL.md` §10 + `docs/PI_UPSTREAM_COMPAT_MATRIX.md` §4.12；**pin 保持 v1.8.0（gitlink `867444aa6`）、floor 保持 v1.5.1 不动**
- **WP7 旅程 j77**：新文件 `frontend/e2e/journeys/j77-pi-session-fork-tree.journey.ts`（mock 档：检查点定位 turn-2 分叉 → resumed → 族树 2 节点 → 跳转分叉会话）；`frontend/e2e/helpers/registry.ts` 末尾 1 行
- 派生物再生成（机械产物）：`docs/api-docs.md`、`docs/dev/endpoint-scope-matrix.csv`、`docs/quality/*`、`tests/quality/snapshots/{openapi,api_contract_fields}.json`（新端点 OpenAPI 面；`API_SNAPSHOT_UPDATE=1` 显式闸）
- 新增：`session_fork_views.py`、`fork-tree-panel.tsx`(+test)、`j77-*.journey.ts`、`tests/unit/chat/test_session_fork_tree_endpoint.py`、ADR-0344、planning 目录
- 修改：见上；`app/main.py` 仅 2 行（import+include，仓内既有紧邻挂载模式）

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/test_pi_continuation_restore.py tests/unit/test_session_fork.py tests/unit/test_pi_continuation_checkpoint.py tests/unit/test_pi_restore_entry_points.py tests/unit/chat/test_session_fork_tree_endpoint.py tests/test_api_auth_required.py -q --no-cov` → **96 passed**（含逐 turn 三情形、分叉三类 turn、fork-tree 形状/404/401/越权成员跳过/深链；auth AST 面自动覆盖新端点，`PUBLIC_MUTATING_ALLOWLIST` 零新增）
- `pytest tests/unit/test_pi_turn_isolation_g22.py tests/unit/test_session_cancellation.py tests/unit/test_harness_settle_coordinator.py tests/unit/test_pi_cancellation_unified.py -q --no-cov` → **80 passed / 86 passed**（两遍；#2428 三跳过路径 + 正常取消 + 非 skipped 空结果锚点；#2429 饱和拒绝 + 未满载不变）
- `pytest tests/quality/test_contract_drift_gate.py -q --no-cov` → **7 passed**（BLOCKER=0；review P0 的 FRONTEND_CALL_NO_BACKEND_ROUTE 已清偿）
- **修复前失败实证**（checkout origin/master 三文件往返）：seam skip 3 failed / bridge skip 2 failed / saturate 1 failed；恢复后全过
- `python scripts/debt_ratchet.py check` → session_fork.py dict_str_any **不再出现**；dict_str_any 总量 9591（pristine master 对照 9606，净 −15）；god_modules agent_pi_bridge 5214（slack 上界内）；残余红灯（except_silent/assertless/unannotated）经 pristine master 对照实证为 master 既有，归属 P1（重锚）/P3（红灯修复），本 PR 不动基线（DECISIONS D12/D14）
- `pnpm run typecheck` 退出码 0；`pnpm run lint`（--max-warnings 0）退出码 0（review 清偿后复跑同过）；`vitest run components/chat/{fork-tree-panel,continuation-panel}` → **18 passed**（两遍：17 → 18 含新增派生单测）
- `pnpm exec playwright test --project=journeys journeys/j77 --workers=1` → **1 passed (4.7s)**
- `python scripts/alloc_migration.py --check` → rc=0（111 迁移领号/唯一性/单头 OK）；`alembic heads` 恰 1 个（0120）——本目标不新增迁移
- `python scripts/refresh_derived_artifacts.py --check` → 18 PASS / 1 FAIL（`lockfile-freshness`）：uv==0.13.1 对照复编译 diff = filelock 4.5.3→4.6.0 / platformdirs 4.14.10→4.15.0 / redis 8.2.0→8.2.1 / uvicorn 0.56.0→0.57.0——上游 PyPI 发版时间耦合闸（P1 GOAL-20261210-P1 DECISIONS D5 在案）；锁文件属 P1 占用面，本 PR 不动、如实记录
- `pytest tests/test_adr_numbering.py -q --no-cov` → 9 passed（ADR-0344 编号/命名合规）
- 关键 Oracle 两遍一致：后端 WP 主组（96+96）、WP4 组（80+86 覆盖 review 清偿后复跑）、前端四件（vitest 17→18 / j77 两遍 1 passed / typecheck+lint 清偿后复跑 0/0）；逐 turn 三情形两遍均绿
- 纪律：本地串行；单命令 ≤10 分钟；未跑全量后端测试/Playwright 全量/完整构建（构建节流）；未等待线上 CI

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读全 diff + 实跑测试）；原始结论 **FIX-FIRST**（P0×1/P1×1/P2×2/P3×8）→ 清偿后 **ACCEPT-AFTER-FIXES**
- P0（路径错位）：fork-tree 挂载 `/api/v1/sessions/...` 与前端 `/api/v1/chat/...` 不匹配（契约漂移 gate 实红 BLOCKER=1）→ router 自带 `/chat` 命名空间前缀（chat.router 同款仓内约定），派生物重再生成 → 漂移 gate **7 passed / BLOCKER=0**
- P1（BFS 剪枝）：不可见中间节点剪掉可见子树 → 可见性只过滤呈现、子节点一律入队 + 请求会话兜底 + 链深触界 truncated 披露 + 探测异常 never-raise → 新增回归测试（族根行删除场景）
- P2：`turn_id` 派生补单测（vitest 11 passed）；j77 依赖漂移 gate 结构性防线（重跑 1 passed）
- P3×8：同键覆写注释 / 匿名 401 口径披露 / `_member_visible` never-raise / 链深 truncated / 索引与孤儿 ref 契约披露 / skip 标记白名单化（`abort_skip_` 前缀）/ 缩进对齐 / 缺 delete_ref 披露
- 未清偿项：无 P0/P1 残留（逐条表见 `REVIEW.md`）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：latest 指针语义、恢复词表（`RESTORE_OUTCOMES`）、拒绝词表、分叉响应形状全部不变；fork-tree 为纯加性端点；`revalidate_continuation(checkpoint=)` 可选加性；前端 ContinuationPanel 分叉入口首次生产可见（走既有 `POST /fork` owner+登录守卫链）；派生物为机械再生成
- 风险点：①LRU/TTL 压力下逐 turn 保留数 < 8（typed absent 如实降级，不冒充）；②#2429 饱和时 kernel end_turn 被取消 = turn 未 finalize（失败收据 `pending_end_turns_saturated` 显式可见——饱和本身是异常态，诚实失败优于静默增长）；③saturation 前提（256 个不同 turn 同进程堆积）在正常路径不可达，回归测试以直接造数钉住
- 回滚：单 PR revert 即可；无迁移、无配置变更、无 flag 新增；逐 turn 别名/索引是加性数据（回滚后残留别名由既有 LRU/TTL/悬空自愈兜底，无清理义务）

## 变更对等语料与黄金（Golden）

- 不触及变更对等语料黄金与测试阈值；本目标未改 prompt/schema 投影/制图面

## CHANGELOG 草稿（由 P1 收录）

- `feat(chat): 会话分叉族 v2——逐 turn 检查点保留（最近 8 个）+ 任意 turn 真实恢复点 + GET /chat/sessions/{id}/fork-tree 分叉族树读面与前端面板（ADR-0344）`
- `fix(chat): #2428 取消接缝在桥接跳过路径如实报告未中止及原因（aborted=False + reason_code）；#2429 harness settle _pending_end_turns 硬顶 256（超限拒绝新挂起，不驱逐已挂起）`
- `chore(pi): 上游哨兵复跑 v1.8.0→main/v1.10.0（零协议 diff，pin v1.8.0/floor v1.5.1 不动）；哨兵报告版本标签改为 gitlink 实测派生`
