# PROGRESS — 目标级明细账（goal-loop ledger）

格式：`第N轮 | 改动 | 验证结果 | 通过/未通过 | 下一步`。只列真差距与真结果；不虚报消耗。

| 轮 | 改动 | 验证结果 | 通过否 | 下一步 |
|---|---|---|---|---|
| 1 | WP02：`lib/map-comparison/binding.ts`（PaneBinding v1 闭合守卫 + 稳定 view_id + 有界摘要）、`scene-reducer.ts`（纯 reducer：绑定/交换/维度/时相/整场景，fail-closed）、`workbenchSlice` 加性字段与 6 个动作 | vitest binding + slice 场景 + 既有 slice：3 files / 65 passed | 通过 | WP03/05 |
| 2 | WP03/WP05：`resolveSyncPairByDims`（与旧函数 64 点网格等价）、`resolve-pane-spec.ts`（linked/independent 时相、typed unavailable、refs-only 证据）、ComparisonView 改用解析器 + 五维同步 + 右窗格状态披露；**红测证实 parity 缺陷**（副图层 filter 为 undefined）→ 绿 | comparison 目录 4 files / 32 passed；resolver + dims 单测绿；i18n 键完整性/no-raw-cjk 守卫绿；tsc 仅余 BASE 既有 3 个 j28 错误（待 clean BASE 复核） | 通过 | 提交第 1 批 |
| 3 | WP06 后端：`app/services/map_comparison/{contracts,candidate_preview}.py` + 路由（候选预览 / 受约束 ref）+ `app/main.py` 注册 | pytest `tests/unit/map_comparison/test_candidate_preview.py` 7 passed；`tests/unit/test_map_comparison_routes.py` 4 passed（含未覆盖鉴权 fail-closed） | 通过 | 提交第 1 批 → WP06 前端 |
| 0 | A1 基线：remote/worktree/#2314 清单/Pi pin 核实；worktree + 分支建立；前端依赖安装；WP01 审计（comparison-view/sync/export registry/exporter/map-panel/workbenchSlice/frames/temporal/selection/IR/scenario_harness/whatif/view_history/gis_situation/工具注册/命令清单/CI 脚本） | `git rev-parse origin/master`=`bdda4a03c`；`app.__file__` 解析到本 worktree；BASE vitest 93/93 绿 | 通过 | WP02 红测 |

## Oracle（完成条件）

1. 自有分支 PR 已创建，base=最新 master，diff 不含 #2314 主权文件。
2. 本线目标回归（pytest / vitest / 双 tsconfig / lint / 可执行 Playwright 旅程）有真实命令 + 退出码 + 数量。
3. 既有失败经 clean BASE 同命令对照证明零引入。
4. R1 → Fix → R2 → 终审完成，P0/P1/P2 清零或记录理由。
5. 关键数值有独立 oracle。
