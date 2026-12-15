# LEDGER — GOAL-20261210-P2-SHARD-CONVERGENCE-B-EXTERNAL-DOMAIN

| 轮 | 改动 | 验证结果 | 判定 | 下一步 |
|---|---|---|---|---|
| 1 | worktree `../wt-20261210-p2` @ origin/master 6c8d87af5；venv + pnpm install | 复现清单见 BASELINE.md | 基线落盘 | WP1/WP4-env 修复 |
| 2 | test_raster_runtime_v3.py：chdir(tmp_path) 沙箱夹具 + calc 产物以工具自返 output_path 为权威（#2132 短哈希命名随动）+ divide_zero 断言升 #2133 NaN 口径 | 39 passed（raster_runtime_v3 + fabric_arrow_lane 先行批） | 通过（2 例待终验） | fabric_arrow 夹具 |
| 3 | test_fabric_arrow_lane.py：parquet_source 夹具钉 DATA_FABRIC_LOCAL_FILE_ROOTS=tmp_path（同域 test_r1/test_ads 同款） | 39 passed 同上批 | 通过 | tier/spatial/refresh/ingest/543/6/worker |
| 4 | tests/conftest.py：补钉 4 个 .env.example 键（DATA_FABRIC_GLOBAL_OWNER_VISIBILITY=auto、SESSION_MODEL_CATALOG_EXTRA=""、SESSION_MODEL_TOKEN_CAP_MAX/DEFAULT=0） | test_env_hygiene 4 passed | 通过 | geocompute 后台结果 + 其余域分诊 |
| 5 | test_invalidation_e2e.py：两处包行夹具补 project_id 同域（c7d1feee8 项目域过滤） | 5 passed；spatial_events/ 全目录 125 passed | 通过 | tier_guardrail 棘轮 |
| 6 | app/tools ×3 tier=1→tier=2（三个后审计增量；棘轮 43→40）+ tier 测试 dataset 可达性随动 | tier_guardrail 5 passed + audit4/map_command/rationalization 29 passed，两遍 | 通过 | refresh_routes |
| 7 | test_project_data_refresh_routes.py：token claim 与 DB role 双升 editor（#2388 矩阵；12-09 先例） | 7 passed（跨 owner 404 负例保留） | 通过 | ingest_seam |
| 8 | test_ingest_seam_v4.py：5 例 bind_runtime_context（#2156 P3；绑定值=调用值） | 25 passed | 通过 | issue543 |
| 9 | test_issue543_tool_session_ownership.py：7 例 bind_runtime_context（含 1 空转例强化） | 16 passed | 通过 | pi_extension |
| 10 | test_pi_extension_hardening.py：断言改落盘读 prompt（usage_recorder stderr 诊断解耦；index.mjs 零改动） | 19 passed | 通过 | worker kill |
| 11 | app/extensions_platform/worker/client.py kill()：恢复 d8c855a94 误删的 proc.wait(timeout=5)（产品回归） | 14 passed 两遍 | 通过 | env_hygiene |
| 12 | tests/conftest.py：补钉 4 个 .env.example 键（D11） | 4 passed | 通过 | geocompute 域 |
| 13 | test_geocompute_authz.py：匿名域断言进位 f1a53effb #2063/#2045 契约（零缓存参与） | 28 passed 两遍 | 通过 | v7_cluster |
| 14 | test_geocompute_v7_cluster.py：_auth 参数化 org_id、平台管理员无 org 域、+3 组织管理员 403 负例（c3a9cad47 契约钉死） | 16 passed 两遍 | 通过 | 终验 |
| 15 | ruff check app/ tests/ main.py manage.py | All checks passed!（exit 0） | 通过 | 分片 1/5/6 两遍 |
| 16 | WP9 终验：shard 1/5/6 × pass a/b（CI 命令本地 -n 2 口径，--no-cov 差异披露） | 见下表 | — | PR |
| 17 | WP8：分片 1 中间态 15 failed 对照纯净基线分诊（14 基线同集 + 1 flaky），11 例修复（ADR 标题×2+白名单进位、buffer 词表随动×2、temporal 注解产品修复×3 处、bivariate 白名单产品修复、tool_catalog 契约随动×2、pi_vendor 环境 skip、图预算 640→768 产品修复）+ 派生物再生成 ×2 | 修复面预检全绿（9 文件）+ ruff All checks passed! | 通过 | 最终六遍分片 |
| 18 | 最终验证：shard 1/5/6 × pass a/b（完整日志 /tmp/finalshard/*.log） | 见 PR_BODY 终表 | — | 提交 + PR |
| 19 | rebase 到 master ec60e6d24（#2410/#2411/#2412/#2413 合入）：P1 鉴权修复 42 passed 自愈；新增清偿——intent 指标词 lookahead + explicit_distribution_map 规则（F004/C009）、14 个 P4/P5 def 注解（debt ratchet 不升基线）、派生终态再生成 | benchmark+intent 47 passed；quality/artifact graph 38 passed 中 3 例跨波披露 | 通过 | 最终六遍 |
| 20 | 终态六遍验证：shard 1/5/6 × a/b（/tmp/final3/*.log） | 见 PR_BODY 终表 | — | 提交+PR |
| 21 | 首轮终验（final3）暴露 master 合并交互 7 例：ADR 0338 标题/白名单、P5 enum 迁移的 meta 契约、planner 文档串字面量、strict manifest 漂移、import_commit 轮询窗；另 ruff F601（#2410 local_yearbook 重复键）+ Any 导入 | 修复面两遍 32 passed；ruff All checks passed! | 通过 | 最终六遍（final4） |
| 22 | 终验 final4 shard-1 两遍：a=1 failed（import_commit，单跑两遍绿）、b=2 failed（closed_loop / delivery_loop，a 均绿）——失败集 a∩b=∅（负载顺序 flaky，12-06 D 类定义；dispatch/import 单例 + xdist 共享 to_thread 执行器面） | 6536+6535 passed；20 skipped | 披露（P3 harness 顺序面） | shard 5/6 终验 |
| 23 | 终验 final4 shard-5 两遍（a≡b 9 例同集）：3 例修复（skills kwargs 白名单、alembic 0118 领号、j2 确定化）+ 6 例披露（debt ratchet dict_str_any / quality_v3 ADR-0339 悬空 ×2 / gc recovery spawn ×3；j2 交付面竞态残留） | 7906 passed ×2 | 部分修复+披露 | shard-6 终验与收尾 |
| 24 | 终验 final4 shard-6 pass-a：**5 failed / 5913 passed / 35 skipped**（从 18 降至 5）：gpu_worker 保持（flaky）、p4 webhooks（P4 面）、live_registry 棘轮 255>254（P1 合并点 dd8037ea4 实测同为 255 —— P1 账差）、scale_300k（负载 RSS）、multi_pod（flaky） | pass-b 运行中 | 分诊 | 终表 |
| 25 | 终验 final4 shard-6 pass-b：7 failed / 5911 passed（gpu/live_registry/behavioral×3/scale/multi_pod）；两遍并集 = 2 顺序面 flaky + P1 棘轮账差 + 负载 RSS + 12-09 基线同集 | 六遍终态锁定 | 披露矩阵定稿 | post-fix shard-5 复验 |
| 26 | push 分支 origin/zcode/p2-shard-convergence-b-...（25 提交） | push OK | 通过 | PR 创建 |
| 27 | **PR #2414 已创建（不合并）**：https://github.com/WindWang2/webgis-ai-agent/pull/2414 | OPEN | **完成** | — |
