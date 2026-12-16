# REVIEW — GOAL-20261214-P5-PI-FORK-FAMILY-V2

- Reviewer：独立对抗 review subagent（只读全 diff + 实跑测试，与本实现者隔离）
- 原始结论：**FIX-FIRST**（P0 ×1 / P1 ×1 / P2 ×2 / P3 ×8）
- 清偿后结论：**ACCEPT-AFTER-FIXES（已全部清偿）**

## 逐条清偿

| # | 级别 | 发现（一句话） | 清偿方式 | 验证证据 |
|---|---|---|---|---|
| 1 | **P0** | fork-tree 挂载路径与前端调用错位（`/api/v1/sessions/...` vs `/api/v1/chat/...`）——feature 上线即死，契约漂移 gate 实红（BLOCKER=1） | router 自带 `/chat` 命名空间前缀（chat.router 同款仓内约定：router 携带命名空间、main.py 只拼 /api/v1；drift 扫描按模块级 prefix 枚举，前缀必须在 router 上）；端点单测挂载改同口径并在单测层钉 URL 契约 | 契约漂移 gate `test_contract_drift_gate.py` **7 passed**、报告 total=0/BLOCKER=0；openapi 快照/api-docs/scope-matrix 重再生成后路径一致（`/api/v1/chat/sessions/{session_id}/fork-tree`）；端点测试 6 passed |
| 2 | **P1** | BFS 可见性过滤在子节点入队前 continue——不可见中间节点剪掉整棵可见子树；族根行被删时请求会话缺席自己的族树 | 可见性只过滤成员呈现、子节点一律入队；新增请求会话兜底（索引断链时按 meta 链计深度如实呈现自身，端点守卫已证可见）；链深触界改为 truncated=True 披露（P3-8 同批）；探测异常 never-raise 降级（P3-7 同批） | 新增回归 `test_fork_tree_invisible_middle_node_keeps_visible_descendants`（族根行删除 → root 不在 members、可见分叉仍在账、family_root 仍如实）——端点组 6 passed |
| 3 | P2 | `forkTurn = forkTurnId \|\| view?.turn_id` 派生无单测；旧测试「无 forkTurnId 不渲染」语义过时 | 新增 `turn_id` 派生单测（无宿主 prop → 分叉按钮在账 → 点击走 POST {turn_id: view.turn_id}）；旧测试改名并注明 FULL 夹具刻意无 turn_id | vitest continuation-panel：**11 passed**（10+1） |
| 4 | P2 | j77 mock 自洽遮住 P0 | P0 修复后前端 URL 即后端真实路由，journey mock 与真实路径一致；契约漂移 gate 本身就是「mock 自洽」的结构性防线（已回归零漂移） | drift gate 7 passed + j77 重跑 1 passed |
| 5 | P3 | `_pending_end_turns` 同键重试覆写既有 Future（既有语义保留） | 代码处 2 行注释明示（旧 Future 由 `_background_cleanup_tasks` 保活自然完成） | settle 组测试 passed |
| 6 | P3 | fork-tree 对匿名 + X-Session-Token 恒 401（与 fork-compare 的 optional 守卫不同） | 端点 docstring 披露口径差异及理由（分叉面强制登录 → 族树无匿名消费面） | 文档面，无行为变化 |
| 7 | P3 | `_member_visible` 只捕 HTTPException，DB 异常会 500 | 补 `except Exception` never-raise 降级为不可见 | 与 #2 同批；端点组 passed |
| 8 | P3 | 上行链触 32 上限截断不披露 truncated | chain_truncated 并入 truncated 披露 | 与 #2 同批 |
| 9 | P3 | 保留索引读-改-写无锁可丢条目 / 同 turn 重存孤儿 ref | 契约 §22.1 增补「已披露的有界降级」段（方向均为超量保留/兜底清理，无假缺席） | 文档面 |
| 10 | P3 | 后端缺 delete_ref 时保留数可超 8 | 已在 §22.1 同段披露（docstring 原有 + 契约补充） | 文档面 |
| 11 | P3 | 接缝以 `result.get("skipped")` 判跳过，vendor 响应同键字段会误分 | 改为闭合词表前缀白名单（`skipped is True` 且 `reason_code` 以 `abort_skip_` 开头才分型为跳过） | seam 测试组 passed（3 原因码参数化仍绿） |
| 12 | P3 | context-panel 第二挂载点缩进错位（纯格式） | 对齐 | lint --max-warnings 0 退出码 0 |

## 清偿后验证（复跑证据）

- `pytest tests/unit/chat/test_session_fork_tree_endpoint.py tests/unit/test_session_cancellation.py tests/unit/test_harness_settle_coordinator.py tests/unit/test_pi_cancellation_unified.py tests/unit/test_pi_turn_isolation_g22.py -q --no-cov` → **86 passed**
- `pytest tests/quality/test_contract_drift_gate.py -q --no-cov` → **7 passed**（BLOCKER=0）
- `pytest tests/quality/test_api_compatibility.py`（API_SNAPSHOT_UPDATE=1 后无旗标复跑）→ 14 passed 1 skipped
- `pnpm run typecheck` / `pnpm run lint` → 退出码 0 / 0；`vitest run components/chat/{fork-tree-panel,continuation-panel}` → **18 passed**；j77 → 1 passed (3.5s)
- `scripts/refresh_derived_artifacts.py --check` → 全部 fresh（lockfile-freshness 按 P1 结论记录，见 PR_BODY）
- `scripts/debt_ratchet.py check` → session_fork.py dict_str_any 不出现；god_modules 无本波新增

## 未清偿项

- 无 P0/P1 残留。P3-9/#10 的「索引无锁 / 孤儿 ref」按 review 建议以披露清偿（增值面 never-raise，方向安全）。
