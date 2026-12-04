# feat(raster-cube): 多维栅格动态窗口、跨时相定量探查与制图 Harness (GOAL-20261129-05)

## 概述

以**真实数据版本、地理窗口、解析精度**为权威的多维栅格活图层：随 pan/zoom、
变量/时相切换进行有界窗口/分块读取，量值/时间/nodata/色尺语义保留，用户可
定量比较一个实际区域或像元，并冻结成可复现专题图。区别于 ADR-0141 的一次性
window canvas 与整帧播放器：**可持续导航的多维栅格数据交付 + 视图—分析一致性**。

- 基线 SHA（启动）：`5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7`（#2299 merge）
- PR 前基线（rebase 后）：`3e39658b2dafa1aaf02467ac98e582a4da382c75`（01–04 线
  PR 全部合并后；本线已 rebase，22 commits）
- R1 闭环 `0644a707b`；R2 闭环 `83b1fa0ae`；ADR 改号 `4d454ec6b`（0311→0312）
- vendor/pi pin：`fb0fe823539f6d04850f6e34748c01f01f212e1f`（v1.7.0，未改）
- worktree：`/home/kevin/projects/webgis/webgis-raster-cube-live-window-20261129T164158Z`
- 分支：`zcode/goal-raster-cube-live-window-20261129-20261129T164158Z`

## 用户旅程（真实可走）

1. **活窗口**：数据湖 → 「活窗口」子页签 → 输入 `ref:cube/…` → describe
   （dims/shape/CRS/transform/分辨率/边界/变量 nodata+units 声明态/时相轴/
   chunk 布局）→ 开窗（bbox → extent 像元覆盖读 + typed 回执）→ 帧画布
   （nodata 透明）→ 时相滑条（aria-valuetext + 邻近预取）→ 变量切换 →
   锁定色域（跨时相比较不变，显式标注）→ 上图（既有 HeatmapRasterSource 通道）。
2. **视口跟随**（opt-in）：订阅既有 ViewportContext 结算（300ms 防抖 + 指纹
   去重 + epoch stale）—— pan/zoom 驱动窗口刷新；逐键新鲜度保证迟到旧帧
   绝不覆盖新视图。
3. **点击读数 → 时间序列**：点击像元 → 客户端最近邻读数（显示分辨率诚实
   标注）→ 全时相序列（源像元单 cell 读；缺步 null 不补值；recharts 折线
   connectNulls=false）。
4. **跨时相定量比较**：A/B 时相 + difference/relative_change/ratio → 源分辨率
   差值（差值画布对称域）+ valid/NaN/missing 统计 + 比较尺度披露。
5. **冻结成专题图层**：比较成果 → 物化 GTiff（窗口局部 transform）→
   numeric_raster ref → G20 `commit_expression` 单事务（CAS/幂等/stale 继承）。
6. **Agent 同服务**（`webgis_cube_window_{describe,open,series,compare,freeze}`）：
   与 UI 共享同一服务层；bounded summary + ref，数值网格绝不入 LLM 上下文。

## 非目标

- 不替换 ADR-0141 播放器 / G20 表达 / G39 采样 / 时态播放 / tile/导出通道；
  零基础算子改动（cube_store/cube_schema/geo_raster/raster_authoring 零修改）。
- 不新增 raster engine / 截图系统 / 并行 registry 或 dispatch。
- 反经线窗口不支持（typed 拒绝，全栅格栈无跨经线读原语）。
- zarr cube 无金字塔（降采样在已读窗口上做，IO 有界性由 max_cells 把守）。

## 兼容 / 迁移 / 回退

- 无 schema 变更、无 migration；新端点纯 additive（`/api/v1/cube-window/*`）。
- 共享面 append-only：`app/main.py` +2 行、`app/tools/__init__.py` +1 行、
  `lakehouse-tab.tsx` +1 子页签 +1 渲染分支、`e2e/helpers/registry.ts` +1 条目、
  `messages/*/lakehouse.json` 新 `live.*` 键、`.gitignore` +1 例外。
- 回退 = 删本线新增文件 + 上述 append 行；无行为开关需求（新功能天然加性）。

## 测试（命令 / 退出码 / 结果）

- `pytest tests/unit/cube_window -q` → **70 passed**（contract 24 / routes 8 /
  compare 11 / freeze 3 / tools 8 / acceptance 9 / review-fixes 7）
- `pytest tests/unit/raster_authoring tests/unit/test_raster_tile_service.py -q`
  → 98 passed + 1 failed（`test_png_real_rasterization` —— 基线既有，BASE_SHA
  实测复现，04 线制图导出版面敏感断言）
- 邻域大回归（raster_authoring + rs_cube + lakehouse + geo_raster + tile）→
  232 passed + 同上 1 基线失败
- 前端：`vitest`（engine 9 / api 3 / panel 4 / 既有 lakehouse 50）= **66 passed**；
  全量 6476 passed / 52 failed（失败集合 = 基线集合，见 TESTS.md）；
  `tsc --noEmit` 0；`eslint --max-warnings 0` 0
- `playwright e2e/journeys/j31-cube-live-window.journey.ts` → **1 passed**（mock 档实测）
- `ruff check`（本线文件）0；仓库级基线债务（rs_cube E741×5、tests/** 20 项）
  未动；本线所有权邻域 `raster_tile_service.py` F401 已清
- 已知门禁红（**新 master 基线同败**，非本线引入；均经 base worktree 实测）：
  `endpoint-scope-matrix` 余 368 条他线债务（本线 5 条已登记）；
  `api_compatibility` OpenAPI 快照漂移（`mapspec/mutations` 的
  `apply_trajectory_product` —— 02 线已合并代码未刷快照；本线 additive 未碰
  共享快照）；`capability_registry_parity` 26 条（无一涉及本线工具）；
  前端 `tsc` 2 处错误在 02 线 `j28-query-views.journey.ts`（其合并债务）；
  `mixed_map_export::test_png_real_rasterization` 仍红（04 线制图导出版面
  敏感断言，新旧 base 同败）。

## 基准（J2，同机同数据同配置，样本 N=3 <10 → 仅中位数）

36 时相 × 64×64（chunk 8×8）labeled cube，4 视口序列：

| 路径 | median | cells | 峰值 RSS |
|---|---|---|---|
| 旧（全窗口 index 读） | 474.69ms | 16384 | 0.52MB |
| 新（viewport + 缓存 + 768 decimate） | 247.25ms | 226 | 0.29MB |

cells 为旧路径 1.38%、墙钟 1.92×；证据 `planning/.../benchmark_results.json`。
未验证边界：不对全量卫星档案声称已验证。

## Review 轮次

- **R1**（独立 agent C，未参与实现）：BLOCKED —— 1×P0（V6 nodata 被当数据，
  reviewer 实复差值 -10021 / 序列 -9999 假测量）+ 4×P1（time 轴假设 /
  point-series 500 / freeze 多变目静默丢弃 / Pi open 恒降采样）+ 5×P2。
- **R1 修复**（`0644a707b`）：全部 P0/P1/P2 关闭 + 5 条新回归；P3 部分处理
  （CRS 别名 / RuntimeWarning / series ≤64 步 / 负值钳制 / 索引钳制披露），
  余项在 REVIEW.md 明示延期。
- **R2**（验证轮）：MERGEABLE_WITH_FIXES —— 1 个必修（P1-2 回归测试原为
  vacuous：dims 写在 time 0 轴，pre-fix 也过 → 改为真 `(band,time,y,x)`，
  已在 pre-fix 树实测 5/5 回归失败）+ 3 个建议项（point-series CRS 别名、
  多 band typed 拒绝、freeze 拒绝前置）全部关闭（`83b1fa0ae`）。
- **R3 final**：70 passed / 邻域 98 过 + 1 基线败 / 前端 66 绿 /
  tsc+eslint 0 / J31 E2E 1 passed。详见 REVIEW_R2.md。

## 并行冲突 / 协调点

- ADR-0312（本线）；0307–0310 已被 01/02/03/04 线占用（含两处编号撞车，
  非本线造成）。
- OpenAPI 快照漂移属 02 线已合并代码；本线未刷新共享快照（避免抢写），
  建议由 02 线或集成方统一刷新。
- endpoint-scope-matrix 余量为多线历史债务；本线 5 条已登记。

## 残留风险 / 未验证边界

- **Pi 真运行时旅程本地 not_run**（环境阻塞：无 Redis server，writer gate
  `fail_on_degraded=True` 拒 turn；对照实验——既有 G39 旅程同环境同败于
  本地 SQLite schema）。测试保留 opt-in 门控（`PI_JOURNEY_E2E=1` + vendor
  构建 + node），nightly lane（redis service container）具备执行条件；driver
  含服务端成果核对（MapSpec 层 + 物化文件 + 数值 oracle），非 transcript 断言。
- 前端活窗口的浏览器 real 档未接（j31 为 mock 档；Pi 旅程覆盖后端真实链路）。
- 跨 cube 比较仅支持 labeled 对齐对（V6 对 typed 拒绝）。
- 缓存为进程内字节有界 LRU（重启全失重读，绝不僵尸）；跨 session 键隔离。

CI 未等待（按仓库惯例不 gate on CI；PR 自动触发的检查结果不影响本说明）。
