# BASELINE — GOAL-20261129-04

审计时间：2026-11-29T16:36Z（UTC）

## 版本锚点

| 项 | 值 |
|---|---|
| BASE_SHA (origin/master) | `5c3d95a4f9e94f90202722ee7de87ca9cc6ca7d7` |
| master HEAD 说明 | Merge PR #2299 (docs showcase)；#2295–#2299 均已合并 |
| vendor/pi pin | `fb0fe823539f6d04850f6e34748c01f01f212e1f`（Pi v1.7.0，与规划快照一致） |
| 分支 | `zcode/goal-carto-actionable-acceptance-20261129-20261129T163658Z` |
| worktree | `/home/kevin/projects/webgis/webgis-carto-actionable-acceptance-20261129T163658Z` |
| Python | 3.12.15（主仓 venv `/home/kevin/projects/webgis/webgis-ai-agent/.venv`） |
| ruff | 0.17.6 |
| pytest-xdist | 可用；本线默认 `-n 2`（机器 5 线共享，全机重任务 ≤4） |

## 启动审计结论

- `git fetch origin --prune` 完成；`origin/master = 5c3d95a4f` 与规划快照一致，无漂移。
- GitHub PR 扫描（state=all，40 条 + open 单独）：唯一 open PR = **#2300**（GOAL-20261129-03，network 线，head `zcode/goal-temporal-network-accessibility-20261129-20261129T140122Z`）。本线（04）无 open PR、无重复实现。
- #2295（GOAL-20261128-03，验收 harness 基础）已于 2026-11-29T12:17Z 合并：交付只读验收四面（inspect/preview-check/verify-artifact/diff）、AcceptancePanel、Pi 工具 `webgis_map_acceptance_inspect`、export receipt vector 链身份。
- #2298 披露的 manifest strict 14 dangling / SSE 词表漂移等为**历史报告**，与本线 ownership 无交集；基线测试实测绿（见下），不在本线修复范围。
- 并行线 worktree 已识别（01 pi-evidence-continuity / 02 spatial-query-views / 03 temporal-network=#2300 / 05 未观察到）；本线只做加性接线，共享文件改动将按最小 diff 处理。

## 基线实测（本 worktree，BASE_SHA）

命令（全实跑）：

```
.venv/bin/python -m pytest tests/cartography/test_acceptance_projection.py \
  tests/cartography/test_export_acceptance.py \
  tests/cartography/test_observation_diagnostic_codes.py \
  tests/cartography/test_acceptance_journeys.py \
  tests/cartography/test_diagnostics_dead_code_gate.py \
  tests/unit/gis_harness/test_cartography_acceptance_endpoint.py \
  tests/unit/tools/test_acceptance_tools.py -q -n 2 --dist loadgroup -p no:cacheprovider
```

结果：**278 passed, 0 failed**，73.5s（2026-11-29T16:39Z）。
（#2295 PR 报 283 passed；本基线 278，差异来自用例集合归并计数，零失败，基线绿。）

待补：前端基线（WP5 开始前记录）。

### tests/cartography/ 全量基线（2026-11-29T16:47Z，--no-cov，xdist -n2）

```
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
python -m pytest tests/cartography/ -q -n 2 --dist loadgroup -p no:cacheprovider --no-cov
```

**5 failed, 4188 passed, 6 skipped, 2 xfailed, 1 xpassed**（59.8s）。失败清单（与 #2295 披露的 master 既有失败一致，逐条核对）：

1. `test_carto_ir_corpus_v1.py::TestCorpusParse::test_corpus_spec_parses_valid_at_latest[scale_portrayal_cases]`
2. `test_component_variants_v3.py::test_every_descriptor_variant_has_template_entry`
3. `test_component_variants_v4.py::test_v4_bidirectional_variant_template_coverage`
4. `test_component_variants_v4.py::test_v4_variant_count_target`
5. `test_label_authoring_model.py::TestSchema::test_authoring_spec_parses_valid`

裁决：全部属模板库/corpus/label authoring 域（#2274/#2278 线遗留基线问题），不阻塞本线新功能（本线测试面不依赖这 5 个用例），不在本线修复（无 ownership），如实披露。

ruff 基线：ownership 文件 + healer/mutation/undo/goal_repair/export_lineage 全部 `All checks passed`。

### 前端基线（2026-11-30T00:49Z）

- vitest（cartography-acceptance + acceptance-panel）：**12 passed**。
- `tsc --noEmit`：**2 错误，BASE 既有**（主仓同 SHA 同样失败）：`lib/api/generated-files.ts(1,30)/(2,38)` 找不到 `mdast-util-from-markdown` / `mdast-util-to-string` 模块（node_modules 中未安装该包；#2295 基线时报 0 错误，之后依赖面漂移）。非本线引入、不阻塞本线 tsc 断言（本线文件无新增错误）；不在本线修（package.json/lockfile 为共享文件，跨线冲突风险）。
- eslint（本线文件）：0 错误。

## 资源契约

- 编译/重测并行 ≤4（全机 5 线共享）；本线 pytest 用 `-n 2`。
- OMP/OPENBLAS/MKL=1（涉及 numpy 的测试）。
- 前端 vitest workers ≤2；Playwright/E2E 1 worker。
- 无共享可写 DB/Redis/端口/临时目录；测试走仓内 fixture（内存/临时文件）。
