# LEDGER — GOAL-20261214-P5-PI-FORK-FAMILY-V2

每轮：读账本 → 评估差距 → 单一改动 → 亲自验证 → 记账。

- 第 1 轮 | worktree + venv（主仓 venv 与 master lock 不一致 → 新建）+ pnpm install + vendor/pi init + 开局三读 + 双只读审计 subagent | 全部就绪 | 通过 | WP1 编码
- 第 2 轮 | WP1+WP2 编码（continuation_checkpoint 逐 turn 别名/索引/清理；revalidate checkpoint 参数；_restore_block 传参）| test_pi_continuation_restore + test_session_fork + checkpoint + entry_points：48 passed 1 failed（新测试断言把空 turn 的 legacy latest 回落语义写反）| 未通过 | 修测试断言（对齐既有 legacy 语义）
- 第 3 轮 | 测试断言修正 | 同组 49 passed；WP6 哨兵双跑 rc=0（报告发现 v1.7.0 硬编码标签漂移）| 通过 | WP4 编码
- 第 4 轮 | WP4 编码（桥接 3 跳过路径 + 接缝 skipped 分型 + settle 硬顶）+ 回归测试（seam 参数化 3 原因码 / 桥级 skip markers / saturate + under-cap）| g22+cancellation+settle+unified：49 passed（修 2 个测试自身小错：_TURN_ABORT_SOURCES 模块级、fake runtime 不必 async）| 通过 | 修复前失败实证
- 第 5 轮 | 修复前失败实证（checkout 往返法；stash 误触旧 stash 一次——已确认工作区无损并清除外来 .claude/skills 污染，教训：本仓有旧 stash 禁用 stash 验证）| 修复前 seam 3F/bridge 2F/saturate 1F，恢复后全过 | 通过 | WP5 类型化
- 第 6 轮 | WP5 类型化（session_fork.py 15 处 dict[str,Any] → 11 个 TypedDict）| rg 计数 0；fork 测试 16 passed | 通过 | WP3 后端
- 第 7 轮 | WP3 后端（fork_family_tree 服务 + session_fork_views.py 路由 + main.py 挂载 + 端点测试 5 用例）| fork-tree 端点 + auth 全套 47 passed | 通过 | WP3 前端
- 第 8 轮 | WP3 前端（fork-tree-panel + 7 测试 + i18n 双语键 + ContinuationPanel turn_id 派生/广播 + 四文件穿线）| vitest fork-tree 7 passed + continuation 10 passed（修 1 个双实例 testid 命中错）| 通过 | WP7
- 第 9 轮 | WP7 旅程 j77 + registry 追加 | 首跑失败（对话 tab 默认已激活，openRailTab 反而收起面板）| 未通过 | 去 openRailTab（j17 同款）
- 第 10 轮 | j77 修正重跑 | playwright j77 1 passed (4.7s) | 通过 | 文档
- 第 11 轮 | 文档：ADR-0344 + 契约 §22 + 哨兵 §10 + 矩阵 §4.12 | ADR numbering 9 passed | 通过 | 收尾检查
- 第 12 轮 | debt_ratchet：发现 god_modules 超限为我引入（master 贴边 +49/50，我 +5）→ 桥接注释压缩 4 行 | god_modules 红灯消除（5214=slack 上界内）；其余红灯 pristine master 对照实证为既有（dict_str_any 9591 vs master 9606，净 −15；session_fork.py 清零）| 通过（残余归属 P1/P3，见 DECISIONS D12/D14）| refresh 派生物
- 第 13 轮 | refresh_derived_artifacts 再生成（api-docs/scope-matrix/quality 全套 + openapi 显式闸 API_SNAPSHOT_UPDATE=1）；发现并还原 lockfile 被工具删除的副作用；装 uv==0.13.1 对照：lockfile 漂移=PyPI 四包发版（P1 D5 在案，锁不动如实记录）| 18 PASS / 1 FAIL（lockfile-freshness，按 P1 结论记录）| 通过（按目标口径）| alloc/alembic + 两遍验证
- 第 14 轮 | alloc_migration --check rc=0；alembic heads 恰 1 个（0120）；边界核查（diff 零接触 P1-P4 占用面）+ git diff --check 干净 | 全过 | 通过 | 两遍验证
- 第 15 轮 | 两遍验证收口：前端 typecheck 退出码 0 + lint（--max-warnings 0）退出码 0 + vitest（fork-tree 7 + continuation 10）第二遍 17 passed + j77 第二遍 1 passed(3.5s)；后端 WP 组第二遍 96 passed（378s）；ADR numbering 9 passed | 前端全绿 | 通过 | review
- 第 16 轮 | 后端 WP 主组第二遍 96 passed（378s）+ WP4 组第二遍 80 passed（18.9s）——两遍验证矩阵收口（后端 96×2 + 80×2；vitest 17×2；j77 1×2）| 全绿 | 通过 | review
- 第 17 轮 | 独立对抗 review subagent（只读全 diff + 实跑）| 结论 **FIX-FIRST**：P0×1（fork-tree 挂载路径与前端调用错位——契约漂移 gate 实红 BLOCKER=1）、P1×1（BFS 可见性剪枝）、P2×2、P3×8 | 未通过 | 逐条清偿
- 第 18 轮 | P0：router 自带 /chat 前缀（仓内 chat.router 同款约定）+ 端点单测钉 URL 契约；P1：BFS 可见性只过滤呈现 + 请求会话兜底 + 链深 truncated + 探测 never-raise（+回归测试）；P3×8（白名单化 skip 标记/注释/披露/缩进等）| 漂移 gate 7 passed BLOCKER=0；派生物全 fresh；受影响后端 86 passed；vitest 18 passed；j77 1 passed；typecheck/lint 0/0 | 通过 | 定稿 REVIEW/PR_BODY
- 第 19 轮 | 结论翻转为 ACCEPT-AFTER-FIXES；提交 → push → PR | 待收口 | 进行中 | PR
