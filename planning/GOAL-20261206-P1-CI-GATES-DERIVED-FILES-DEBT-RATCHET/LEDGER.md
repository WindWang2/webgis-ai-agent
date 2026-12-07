# LEDGER — GOAL-20261206-P1-CI-GATES-DERIVED-FILES-DEBT-RATCHET

格式：`第N轮 | 改动 | 验证结果 | 通过/未通过 | 下一步`

- 第1轮 | worktree + venv（py3.12.15）+ 开局三读 + 本地复现全部红灯（WP1/2/3/4/5/6/8 全部复现；WP2 实测 3 个未接线 perf 文件、真因为 #2123 分片而非 #2361 apt） | 证据入 BASELINE.md | 通过 | WP1-WP5/WP8/WP9 逐包修复
- 第2轮 | WP2：3 个 perf 文件登记 nightly-only + 新增 `_backend_lane_discovered_modules()` 穷举发现断言替换两条失真子串 | pytest tests/test_ci_perf_coverage_contract.py = 43 passed | 通过 | WP3
- 第3轮 | WP3：SEC-RT-01 锚点迁 report_service.validate_report_path + import 别名锚点 + 重生成 SECURITY_CONTROLS.md | pytest tests/quality/test_security_regression.py = 46 passed | 通过 | WP1
- 第4轮 | WP1：API_SNAPSHOT_UPDATE=1 刷新 openapi.json（+116 行、0 删除、仅 preview-grid）；generate_endpoint_scope_matrix 补 1 行；字段契约/api-docs UPDATE 重写为字节一致（12-05 P1 已刷） | 全部对应测试绿（15 passed / 10 passed / 1 passed） | 通过 | WP4
- 第5轮 | WP4：gen_science_catalog + gen_science_benchmark_manifest 重生成（205→215 能力、269→274 算法；diff 仅注册表投影） | tests/unit/gis/test_foundation_v2_infra.py = 60 passed | 通过 | WP5
- 第6轮 | WP5：g05 pin 重钉（1 行：f29-03-summary note，baeb9deda 诚话术修复的投影） | test_contracts 15 passed + acceptance cartography 51 passed | 通过 | WP8
- 第7轮 | WP8：pg_indexes 查询移入 with 块（#2362 引入的作用域缺陷） | tests/test_deploy_migration_wiring.py = 26 passed；alembic heads = 1 | 通过 | WP9
- 第8轮 | WP9：CHANGELOG 0.1.8（5 条=5 merges）+ 共享台账补账（5 行追加、0 改写） | grep 复核无残留无记录目录 | 通过 | WP6/WP7（等 subagent 审计）
- 第9轮 | WP6：结构性能门两手段真实收敛——tool_catalog analysis 域去裸词「分析」（窄化为结构化短语）、tier2 schema 预算 24KB→22KB | tests/quality/test_structural_perf_gates.py = 7 passed；STRUCTURAL_UPDATE_BASELINES 未动（未抬基线） | 通过 | WP7
- 第10轮 | WP7 收敛：前端测试文件类型化（-51 explicit any，maplibre mock 接口化）、except_silent 补 debug 日志 61 处、dict[str, Any]→dict[str, object] 1422 处（37 文件）、unannotated_defs 补注解 ~261 处（AST 引导批量）、god 模块拆分×4（geo_analysis/gwr.py、session_redis_shared.py、mapspec/mutation_handlers_temporal.py、api/routes/_project_route_helpers.py；测试 patch 目标同步迁移） | measure 五类+god 全降；spatial 68 / mutation 113+1skip / redis 27 / project 路由与 master 逐失败一致 / 前端 typecheck+vitest 绿 / ruff 绿 | 通过 | 重锚
- 第11轮 | WP7 重锚：debt_ratchet_baseline.json 一次性重写（434→383 / 503→442 / 22→19 god / 2445→2184 / 9.58%→8.55% / 12191→10769 / 61832→55630 行）| check 退出码 0；每类 ≤ 重锚前×0.9 验算见 DECISIONS D8 | 通过 | 全量回归两遍
- 第12轮 | 全量回归第一遍：combo1(WP1) 29 / combo2(WP2+3+4) 149 / combo3+4(WP6+8) 33+1skip / WP5 pin 15 / DEBT-CHECK=0 / alembic heads=1 / ruff All checks passed / CHANGELOG 0.1.8=5 条 / 台账 +5 行 / git diff --check=0 / 边界扫描禁区 0 命中 | 全绿 | 第二遍回归 + 独立 review + PR
- 第13轮 | 关键验证第二遍：combo1 29 / combo2 149 / combo3+4 33+1skip / pin 15（与第一遍逐项相同）；DEBT-CHECK=0（七项全落新基线）；alembic heads=1；CI 同口径 ruff（app/ tests/ scripts/ main.py manage.py）All checks passed + 本 PR 90 个 .py 全绿；前端 typecheck exit0 + 19 套件 244 passed；P2 既有红灯 13 条 node ID 两遍一致；边界禁区 0 命中 | 全绿两遍一致 | review 结论 + REVIEW/PR_BODY 定稿 + PR
- 第14轮 | 独立对抗 review 回报：P0×0 / P1×1 / P2×6。清偿 P1-1（gwr.py 持 `GWR_FULL_SURFACE_MAX_N=20000` 副本破坏 `sr.*` monkeypatch 接缝 → backend 分片车道确定性红灯）：删副本与 MGWR 重复定义，新增全注解 `_full_surface_max_n()` 调用期经 sr 模块属性解析（D9）；PR_BODY Review 节按实际结论定稿 | benchmark 契约 16 passed（修复前 FAIL）+ spatial 53 + 合并复跑 69（两遍）；debt check exit0（2184 不变）；ruff 绿；REVIEW.md 终态「无未处理 P0/P1」 | 通过 | commit + rebase + push + PR
- 第15轮 | 收尾：单提交 d8c855a94（126 文件，显式路径 staging、0 环境噪音；重锚一次性由提交史可证）→ rebase origin/master（仍 c8b93d7b4，无漂移）→ push → PR #2365 创建（base master，未合并、未等 CI） | PR: https://github.com/WindWang2/webgis-ai-agent/pull/2365 | 通过 | 合并顺序：本 PR 先于其余 4 条并行 PR；合并后其余波次以新债务基线为起点
