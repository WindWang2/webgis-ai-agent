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
