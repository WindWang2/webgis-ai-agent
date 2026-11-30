# REVIEW — GOAL-20261129-05（独立 review 记录）

Reviewer：独立 agent（角色 C，未参与被审实现；实现由主 Agent 完成）。
评审对象：`5c3d95a4f..HEAD` 全 diff（后端服务/路由/工具/前端/测试/文档）。

## R1（首轮独立 review）

结论：**BLOCKED**。发现 1×P0 + 4×P1 + 5×P2 + P3 若干；reviewer 对每个数值层
bug 做了真实复现（非静态阅读）。

### P0

| ID | 问题 | 复现证据（reviewer 实测） | 修复 |
|---|---|---|---|
| P0-1 | V6 cube 的 nodata 写在 band 数组 attrs、group attrs 不携带；compare/point-series 只读 root → 哨兵值当数据 | 差值出现 -10021；序列报 -9999 "测量值"；`nodata_masked_pixels: 0` | `_valid_mask`/`cube_point_series` 增加 V6 合成投影 nodata 回退（逐变量 → group → 投影）；5 条回归 |

### P1

| ID | 问题 | 修复 |
|---|---|---|
| P1-2 | compare 假设 time 恒为第 0 轴；`(band,time,y,x)` 变量把 band 0/1 当两期 | 按变量自身 dims 定位 time 轴（np.take）；无 time 轴 typed 拒绝 |
| P1-3 | point-series 对无 time 轴变量 reshape 崩 → 500 | dims 检查 typed 拒绝 + 主体包 ValueError/KeyError/IndexError → typed |
| P1-4 | freeze 多变目只物化第一个变量但回执声称全部 | 单变量契约（多变目 typed 拒绝）；删 dead `band_labels` |
| P1-5 | Pi `webgis_cube_window_open` 恒降采样（描述承诺源分辨率） | `decimate: bool = False` 显式开关，缺省源分辨率 |

### P2

| ID | 问题 | 修复 |
|---|---|---|
| P2-6 | 工具用本地 `_sid()`，绕过仓库 session 校验惯例 | `_resolve_session_id`（runtime context 已校验 id；LLM 提供不一致即拒） |
| P2-7 | 前端同键在途合并被全局 seq 误判过期 → 丢帧 | 逐键 `latestKey` 新鲜度 + 2 条回归测试 |
| P2-8 | freeze commit 失败留孤儿 GTiff（无界累积） | try/except → unlink → re-raise |
| P2-9 | REST freeze 用 `trusted_dispatch=True` | 路由传 `trusted_dispatch=False`（owner_token 路径） |
| P2-10 | 测试残留 `prefetchTimes` 致 tsc test project 红 | 删除 |

### P3（部分处理，其余明示延期）

已处理：CRS 别名归一（裸 `4326`）、all-NaN RuntimeWarning 抑制、no-op
conditional 清理、series ≤64 步上限、compare 回执 touched_chunks 负值钳制、
open 回执索引钳制 warning。
延期（PR 正文披露）：缓存共享可变 ndarray、缓存键原始浮点重复、decimate
实际达成边长未入回执、series 路由未过 cube_json_response（已有 64 步闸）、
读数→序列经显示网格的近似性（UI 已披露）、`CUBE_COMPARE_UNITS_INCOMPATIBLE`
死代码。

### R1 同时确认无问题的面

extent 数学（13 例边界测试）、CRS 只动四至（无网络外联）、状态权威
（无绕过 dispatch/CAS/ref lifecycle）、隔离（owner 守卫同构）、并行
ownership（共享文件 append-only）、测试诚实性（无 mock 伪装真实证据）。

## R2（修复验证轮）

见 REVIEW_R2.md（R1 闭环后由同一独立 reviewer 验证）。

## 门禁证据

- `pytest tests/unit/cube_window -q` → 68 passed（R1 后，含 6 条新回归）
- `pytest tests/unit/raster_authoring tests/unit/test_raster_tile_service.py` → 98 passed + 1 基线既有失败（mixed_map_export，04 线）
- `ruff check`（本线文件）→ 0；仓库级基线债务（rs_cube E741×5、tests/** 20 项）未动
- 前端：`vitest`（lakehouse + engine）66 passed；`tsc --noEmit` 0；`eslint --max-warnings 0` 0
- `playwright e2e/journeys/j31-cube-live-window.journey.ts` → 1 passed（mock 档实测）
- 前端全量：6476 passed / 52 failed（基线 53；失败集合 = 基线集合 − import-workbench 抖动）
- Pi 真运行时旅程：本地环境阻塞（无 Redis + 本地 DB schema），对照实验（G39 同环境同败）证实非本线缺陷；opt-in 门控保留供 nightly lane
