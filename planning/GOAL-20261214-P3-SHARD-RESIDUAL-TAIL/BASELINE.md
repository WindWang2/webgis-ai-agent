# BASELINE — GOAL-20261214-P3-SHARD-RESIDUAL-TAIL

- 基线提交：origin/master `8e78987a1`（2026-12-14，merge of #2438）
- 分支：`zcode/p3-shard-residual-tail-20261214-8e78987a`
- worktree：`/home/kevin/projects/webgis/wt-20261214-p3`
- 开局时 open PR 数：0（`gh pr list --state open` = `[]`）
- CI 参照 run：`49074182547`（提交 `d018321bb`，#2437 合并后、#2438 合并前），六分片 job：
  shard1=150992635486、shard2=150992635406、shard3=150992635490、shard4=150992635605、
  shard5=150992635593、shard6=150992635589。WP7 取数以「最近一次完整跑完的 pipeline」为准（开局时即该 run，WP7 时复核是否有更新）。

## 预计仍红的失败项（未被执行协议三读推翻前按此作业）

| # | 测试 | 失败症状 | 工作包 |
|---|---|---|---|
| 1 | tests/cartography/test_g34_apply_chain.py::test_t33_missing_glyph_measures_with_controlled_fallback | missing glyphs must borrow the fallback advance, not a 0.6em guess | WP2 |
| 2 | tests/cartography/test_g34_print_layout_authoring.py::test_t08_missing_glyph_and_unavailable_weight_are_explicit | assert 'normal' == 'bold' | WP2 |
| 3 | tests/unit/temporal_media/test_jobs.py::test_video_codec_probe_does_not_open_undeployed_formats | KeyError: 'deployment_enabled' | WP3 |
| 4 | tests/unit/test_data_query_issue_regressions.py::test_large_ring_self_intersection_is_not_skipped_and_batch_is_fast | assert (913.37 - 896.76) < 5.0（耗时差超 5ms） | WP3 |
| 5 | tests/test_docs_no_absolute_file_links.py::test_planning_markdown_has_no_absolute_file_links | planning/GOAL-20261205-P2-.../PR_BODY.md:69 file 协议三斜杠绝对链接字面 | WP4 |
| 6 | tests/integration/test_quality_v3_coordination.py::test_referenced_files_ratchet_no_new_dangling_on_master | 存量悬空 6（应为 5） | WP4 |
| 7 | tests/integration/test_quality_v3_coordination.py::test_preflight_full_pass_on_master | preflight 未全绿 | WP4（依赖 P1 派生文件；未合并则如实记录） |
| 8 | tests/unit/test_pi_bridge_leak.py::test_no_retained_objects_or_memory_growth[deferred-gc] | tracemalloc current=4542879 after 50 sessions | WP6 |

## WP1 复核清单（#2438/#2439 触碰过的 10 个测试文件）

1. tests/test_pdf_export_auth.py
2. tests/unit/test_review_export_harness_5f.py
3. tests/unit/gis_context/test_revalidation_scenarios.py
4. tests/unit/test_planning_v3_scenarios.py
5. tests/unit/test_gc_process_recovery_review.py
6. tests/unit/test_simulation_runtime.py
7. tests/test_generated_files_journeys.py
8. tests/unit/local_cartography/test_batch.py
9. tests/data_operations/test_scale.py
10. tests/unit/test_local_stats_data.py（测试文件未动，被测 app/tools/local_stats.py 动过）

## 年鉴债务基线（任务书实测口径）

- app/api/routes/local_yearbook.py：8 个函数缺类型注解（L128/L146/L243/L366/L435/L492/L512/L530）
- app/services/local_cartography/batch.py:156 静默 except
- `dict[str, Any]` / `Dict[str, Any]`：local_yearbook.py 13、templates.py 20、batch.py 15（合计 48）

## 环境决策

- `.venv` = symlink → 主仓 `.venv`（机器既有模式；fastapi 0.167.0 vs lock 0.168.0 的 patch 漂移
  为既有状态，兄弟波次同一处理；不安装 → 构建节流：安装 0 次）
- pytest 单文件命令：WP1 用 CI lane 的 marker 过滤（`-m "not perf and not cartography and not real_services" --no-cov`）；
  WP2–WP6 按任务书验证命令原样（`-q`）
