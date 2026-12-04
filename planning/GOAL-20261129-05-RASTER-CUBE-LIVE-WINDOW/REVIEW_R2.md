# REVIEW_R2 — GOAL-20261129-05（R1 修复验证轮 + R3 final）

Reviewer：同一独立 agent（角色 C）；验证对象 `5c3d95a4f..83b1fa0ae`。

## R2 结论：MERGEABLE_WITH_FIXES → 已全部关闭

### P0/P1（R1 发现）——全部 CLOSED，且均经 live repro + 回归测试双向验证

reviewer 在 pre-fix 树（`6aa228998`）实测：5 条 R1 回归**全部失败**；在
修复后树全部通过 —— 真实守卫，非装饰。

| ID | 验证证据 |
|---|---|
| P0-1 V6 nodata | compare `nodata_masked_pixels: 1`、nodata 像元 NaN（曾 -10021）；series `[22.0, None, 222.0]` + `nodata: -9999.0`（曾报 -9999 测量值） |
| P1-2 time 轴 | 真 `(band,time,y,x)` repro：band0/band1 各得 100/200（正确时间差）；pre-fix 错拿 band 0/1 当两期 |
| P1-3 500 | 无 time 轴变量 typed 拒绝（`CUBE_WINDOW_BBOX_INVALID`），不再 500 |
| P1-4 多变目 freeze | typed 拒绝 + 单变量照常提交；`test_freeze_revision_cas_typed` 的 `variables=["temp"]` 变更经 reviewer 确认**诚实**（不削弱断言） |
| P1-5 Pi open | dispatch 实测：缺省 `decimated: None` / source_shape [24,24]；显式 decimate 生效 |

### P2 ——全部 CLOSED

P2-6（dispatch chokepoint 剥离 caller session_id；直调 mismatched/no-context
→ MISSING_SESSION fail-closed）、P2-7（逐键 latestKey；回归测试在 pre-fix
引擎上失败、修复后通过；预取独立缓存链不干扰当前帧）、P2-8（CAS 失败 0 个
孤儿 tif）、P2-9（路由 owner_token 路径 + reviewer live REST freeze 验证）、
P2-10（tsc test project 仅剩基线 outbox 错）。

### R2 新发现 → 修复（`83b1fa0ae`）

| ID | 问题 | 修复 |
|---|---|---|
| P2（测试诚实，**必修**） | P1-2 回归测试 vacuous（dims 写成 time 0 轴，pre-fix 也过） | 改为真 `(band,time,y,x)`；pre-fix 树实测 5/5 回归失败 |
| P3-2 | point-series CRS 别名未归一 | `_normalize_crs` 接入 warp |
| P3-3 | 多 band point-series 静默读 band0 | typed 拒绝（选单 band 或用 compare） |
| P3-4 | freeze 多变目拒绝发生在读之后 | 拒绝前置到读之前 |
| P3-5 | `warnings` 模块名被局部变量遮蔽 | 局部改名 `receipt_warnings` |

连带修正：V6 per-band 数组 dims 应为 `(time,y,x)`（band 是跨数组维）——
修正前多 band 闸误拒 V6 point-series（R2 修复引入、当轮自查发现并修）。
文档不实：`cube_compare` 单位纪律措辞（mismatch 检测不存在，不冒充）。

### R3 final

- `pytest tests/unit/cube_window -q` → **70 passed**（+2 条 R2 回归）
- `pytest tests/unit/raster_authoring tests/unit/test_raster_tile_service.py -q`
  → 98 passed + 1 基线既有失败（mixed_map_export；base 实测同败）
- 前端 scoped 66 passed；`tsc --noEmit` 0；eslint 0；ruff 本线文件 0
  （余 5 条 rs_cube E741 为基线债务，未动）
- J31 Playwright mock 旅程 1 passed（R1 后复跑）
- 边界说明：`3b53e5e33` 对 `app/services/raster_tile_service.py` 的一行
  lint 清理已在本线所有权边界内申报（OWNERSHIP.md 明示可顺带清理），
  commit message 披露；如集成方希望剥离，可单独 revert 该 commit，不影响
  本线功能。

## 遗留（诚实披露，不阻塞）

- Pi 真运行时旅程本地 not_run（环境阻塞：无 Redis + 本地 DB schema；G39
  对照实验同败）——opt-in 门控供 nightly lane。
- 延期 P3：缓存共享可变 ndarray、缓存键原始浮点重复、decimate 实际达成
  边长未入回执、series 路由未过 cube_json_response（已有 64 步闸）、
  读数→序列经显示网格的近似性（UI 已披露）。
