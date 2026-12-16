# PLAN — GOAL-20261210-P3 测试稳定性与 nightly 车道

执行序（依赖驱动）：WP1 基线先行（最长杆），WP2 脚本与 WP4/WP5 取证并行等待；修复按 WP1→WP3（共享根因一次修）；WP7/WP8 收尾（依赖全部结果）；终验 + review + PR。

## WP1 分片 4 负载型 flaky 根治

1. 基线：CI 命令本地 `-n 2` 口径连跑三遍，junitxml 记录失败集，确认翻转组（对照 P2 证据：project_api×5 / project_runtime×4 / geocompute_v6×8 / data_fabric×5）。
2. 根因审计（subagent 只读）：共享状态 / 临时目录 / 事件循环 / 时间依赖 / 超时阈值，逐组证据。
3. 修复：只改测试与夹具（独立 tmp_path、独立事件循环、monkeypatch.setenv、模块级独立 SQLite、稳定化等待）。产品文件零改动。
4. 终验：修复后连续三遍失败数 0 且三遍失败集一致为空。

## WP2 顺序独立性

- 新增 `scripts/check_shard_order_independence.py`：同分片默认序 vs 逆序各跑一遍，junitxml 失败/错误集比对（skips 不计）；`--compare-only` 支持对既有两份报告裁定。
- 证据：WP1 修复后分片 4 正向三遍空集 + 逆向一遍空集 → 两种顺序结果一致（脚本输出）。
- 不改分片数与 marker 口径。

## WP3 flaky 10 例 + SQLite fixture

- 逐例：pi_issue2210×4、workflow_run_transactions、runtime_chaos_plan_mode、template_versions_v9、georeferencing_render_pub、round2 A4、pi_surface_metrics、test_quality_engine_api（SQLite fixture 模块级独立库/去重）。
- 验收：每例单跑 + `-n 2`（同文件所在最小集）各两遍一致通过。

## WP4 real 旅程（j1/g48）

- 本机无 docker（实测 `docker info` 失败、无 podman）→ 任务书授权回退：修复单逐项证据（12-07 BASELINE §WP6：UPLOAD_DONE_TIMEOUT_MS / COG_JOB_TIMEOUT_MS 两态阈值 + 环境型裁决）+ mock 同路径本地通过 + 如实披露 not_run。
- mock j1：`E2E_MODE=mock pnpm exec playwright test j1-upload-analyze-export.journey.ts --project=journeys --workers=1`。
- g48 后端回归网：`pytest -k georeferencing`（unit/cartography 面）；integration 401 残余归属核对。

## WP5 j30/j7 + full 车道

- j30/j7 修复（c82396bba）已在 master：核查缺键 = 0（key-completeness 守卫）。
- full 车道本地：`E2E_MODE=mock CI=1 pnpm exec playwright test --project=journeys --workers=1`（主套件）+ j61 单跑 `--workers=1`（CI 同构）+ axe（test:a11y）。

## WP6 车道配置

- gate 已上游落地：YAML 解析验证 + 契约逐条核对（docker 可用即跑 / 不可用显式 skip + `$GITHUB_STEP_SUMMARY` 写 not_run 与原因）。

## WP7 SHARD_RED_LIST 三阶段总账

- 重写总账：12-06 基线（c8b93d7b4，298 failed）→ 12-07 旧账（历史存档）→ 12-09 P2 终验（分片 1/3/4）→ 本波（分片 4 残余 0；他片未复测/引用 + 1 例新披露）。
- 分片 1/5/6 引 P2 PR 结果；分片 4 本波三遍空集；派生物类引 P1；环境型 skip 逐条证据。
- 方法学段落保留，更新日期与基线 sha（6c8d87af5）。

## WP8 车道文档

- `docs/quality/README.md` 新增「旅程车道」节：smoke / full / real 本地命令、前置依赖、判定口径（两态取证、retries=0）。

## 风险与止损

- 分片 4 单遍 ~15–25 min：三遍基线 + 修复后三遍 + 逆向一遍 ≈ 7 遍全程，是时间预算主体；修复必须一次成型（subagent 审计先行）。
- 翻转组若含「外部域本地红」确定性失败（GDAL 版本面）：单文件全绿的 P2 证据表明负载依赖成立，按负载根因修；若实测确定性红则逐例披露归属并按环境型 skip 口径处理（附证据）。
