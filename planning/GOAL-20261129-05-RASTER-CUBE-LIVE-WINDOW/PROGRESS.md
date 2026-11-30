# PROGRESS（LEDGER）— GOAL-20261129-05

格式：`轮次 | 改动 | 验证 | 判定 | 下一步`。上下文恢复先读本文件 + git log/status。

- R1（2026-11-29T16:41–30T01:10 UTC）| 启动审计 + worktree/分支 + venv + 双探索 agent 后端/前端全图 + 基线门禁 | ruff 26 基线既有；scoped pytest 18F+6E 基线既有（pyarrow 缺席×15、版面敏感断言×1、manifest strict 14 dangling×启动）；typecheck+scoped vitest 回填中 | 审计完成，无重复线 | 写台账 → 提交 → VS1
- 预算：基线/设计 ≈12M（A1 6.6M + A2 2.3M subagent + 主线探索）；核心契约未开。token 总量平台不可读 = unknown。

## 恢复检查点

- worktree：`/home/kevin/projects/webgis/webgis-raster-cube-live-window-20261129T164158Z`（快捷 `/home/kevin/wt05`）
- 分支：`zcode/goal-raster-cube-live-window-20261129-20261129T164158Z`（BASE=origin/master 5c3d95a4f）
- venv：`.venv`（py3.12.15，requirements.lock+dev+ruff0.16.8）；frontend pnpm frozen 已装
- 环境变量：JWT_SECRET_KEY/ENV/LLM_API_KEY 测试值；GIS_MANIFEST_STRICT=0 仅旅程启动用

- R2（11-30T02:10）| VS1 后端 viewport 契约（c782f6cc4，24+5 测试绿）+ VS2 前端引擎/面板（f8c959899，63 vitest 绿，eslint0/tsc 过）| done | VS3 跨时相比较
- VS1 要点：extent 像元覆盖语义（整数 bbox 精确覆盖）、反经线 typed、max_cells 双闸、chunks 回退注入 zarr 元数据、V6 band attrs 的 nodata/units 投影
- VS2 要点：engine 防抖/seq 丢弃/合并/LRU/预取；requestNow 亦为预取参照；panel 7 子页签第 6 位；ImageData 走 createImageData 降级（jsdom 纪律）
- zarr 本地装（3.4.2，CI 同既有 lakehouse 档 importorskip）；pytest 80s 主因 --cov 插桩

- R3（11-30T10:50）| VS6 提交（6aa228998：验收矩阵/ADR-0312/基准/J31 E2E）+ j31 registry 登记（4d094125f）| 后端 cube_window 62 绿；前端全量 6476 passed / 52 failed（基线 53，失败集合与基线一致 + import-workbench 抖动转绿；changed-lanes 曾因新旅程未登记转红 → 已修）；j31 Playwright mock 旅程实测通过；tsc/eslint 0 | done | 独立 review R1
- Pi 真运行时旅程状态（诚实记录）：vendor Pi 已构建（pin fb0fe82，entry=bundle，v1.7.0）；本地无 Redis → writer gate（fail_on_degraded=True）拒绝 → driver 增加进程内锁 seam（与 test_chat_api 对同一 registry 的 monkeypatch 惯例一致）；seam 后 warmup 通过（真实 Pi bridge 活），但 stub 返回的 tool_search 调用未被 vendored agent 回传执行（turn 以 content "done" step_count 0 结束）。对照实验：既有已知良好的 G39 旅程在同环境同样失败（本地 SQLite schema 缺列 → 持久化 INSERT 失败，execute_completed 之后全红）。结论：完整 Pi 旅程在本机不可完成（环境阻塞：无 Redis + 本地 DB schema 与 app 期望不符），非本线代码缺陷；旅程测试保留 opt-in 门控（PI_JOURNEY_E2E=1 + vendor 构建 skip），供 nightly lane（有 redis service container）执行。
- 基准证据（J2，样本 3 <10 → 仅中位数）：旧全窗口 median 474.69ms / 16384 cells / 峰值 0.52MB；新视口 median 247.25ms / 226 cells / 4 缓存命中 / 峰值 0.29MB；cells 比 1.38%，墙钟 1.92x。

- R4（11-30T11:30）| R1 独立 review 闭环（0644a707b + 3b53e5e33）| P0-1（V6 nodata 掩膜，reviewer 实复的 -10021/-9999 假数据已修）+ P1-2（time 轴按 dims）+ P1-3（无 time 轴 typed 拒 + ValueError 防线）+ P1-4（freeze 单变量契约）+ P1-5（Pi open 缺省源分辨率）+ P2-6（_resolve_session_id）+ P2-7（前端逐键新鲜度）+ P2-8（孤儿 GTiff 清理）+ P2-9（REST owner_token）+ P2-10（tsc test 残留）+ P3 部分（CRS 别名/RuntimeWarning/series ≤64 步/负值钳制/索引钳制披露）| tests/unit/cube_window 68 绿（新增 6 条 R1 回归 + 1 条 freeze 路由）；前端 66 绿；tsc/eslint 0；raster_tile_service 基线 F401 顺带清理（tests 仅基线 mixed_map_export 红）| R1 CLOSED 待 R2 验证
- R5（11-30T12:10）| 补 freeze REST 路由测试（d6421a331，R1 trust 模式变更的路由层验证）+ 矩阵登记补提交 + EOF 空白修复 + 文档计数同步 | 68 绿；J31 E2E 复跑 1 passed；前端 scoped 66 绿；tsc 0 | done | 待 R2 复审结论

- R6（11-30T13:00，终结）| rebase 至新 master 3e39658b2（01–04 线已全部合并；唯一冲突 = registry.ts 尾部双方 append，保留双方条目）；ADR 改号 0311→0312（02 线 #2303 占用）；门禁复跑：cube_window 70 绿、前端 scoped 103 绿、J31 E2E 1 passed、eslint 0；j28 tsc 2 错误实证为新 master 基线债务（02 线）；push + **PR #2304 已创建**（base master，head 本分支，22 commits）。不 merge、不删 worktree（按任务约定）。
