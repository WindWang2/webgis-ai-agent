# PLAN — GOAL-20261204-P5-PI-V180-UPGRADE-USAGE

> 基线 origin/master `d73b0d47d`；worktree `../wt-20261204-p5`；建议模式 /goal-loop；ADR-0326。

## WP1 升级 v1.8.0（矩阵 §3 六步）

1. `git -C vendor/pi fetch --tags` → checkout `867444aa6` → 主仓提交 gitlink。
2. 六步逐项留证（构建三情形 / doctor 六域+1.8.0 / 两份契约 / stub 旅程 / 哨兵 C 项复跑 / 发布守卫）→ SENTINEL 新节 + 矩阵 §3 勾选 + §5 pin 表 + 头注。
3. floor 决策 → DECISIONS D1（维持 v1.5.1）。

## WP2 构建可重复性

1. 审计结论（subagent 2）：上游无跳过开关；官方 `build:offline` 通道 + data 目录自带 sha256 manifest + 上游 gitignore data/。
2. 实现：缓存 `vendor-build-cache/models/<agg-sha16>` + SHA256SUMS；默认零联网；缺缓存 → 8s 探针 → 联网一次 → 收割；断网缺缓存 → 非零退出并指明原因；`--refresh-models`/`PI_VENDOR_MODEL_DATA_ONLINE` 显式联网。
3. 计划外：lockfile 过期守卫（pi-images 实证）。
4. `tests/test_build_vendor_pi_script.py` 7 用例。

## WP3 appendUsage 用量记账

1. 扩展 `usage_recorder.mjs`（能力探测/形状校验/幂等/never-throw）+ `index.mjs` ≤5 行。
2. 宿主 `pi_usage_ledger.py`（闭合词表 + 幂等台账）+ mapper（事实块 + entry_appended 路由）+ checkpoint usage 块 + bridge 双挂点 + route `last_usage`。
3. 能力位 `EXTENSION_USAGE_API` min v1.8.0。
4. 测试：单测 6 + 契约 +1 + 能力快照边界。

## WP4 契约隔离

`test_deployed_bundle_loads_extension_without_builder_dependencies` 经 `_vendor_root()`（PI_VENDOR_DIR 优先）。

## WP5 文档

ADR-0326 / SENTINEL 新节 / 矩阵（头+§3+§5）/ PI_RUNTIME_CONTRACT §16 / DECISIONS / DEDUP_MATRIX / LEDGER / PR_BODY。

## 收尾门

ruff=0；新增子集连续两遍；`git diff` 边界核对；独立 review（subagent 3，只读）；rebase origin/master；PR 创建不合并。
