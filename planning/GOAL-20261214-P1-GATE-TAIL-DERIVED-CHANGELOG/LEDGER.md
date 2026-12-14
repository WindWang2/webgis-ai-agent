# LEDGER — GOAL-20261214-P1-GATE-TAIL-DERIVED-CHANGELOG

格式：`第N轮 | 改动 | 验证结果 | 通过/未通过 | 下一步`

第1轮 | 开局：worktree `wt-20261214-p1`（基线 8e78987a1）+ 三读（0 open PR / 13 issues，与任务书一致）+ 复用 `.venv`（3.12.15，抽查与 lock 一致）+ 补装 schemathesis 4.36.0/httpx 0.29.0（uv -c requirements.lock，contract.yml:60 同款）+ dispatch derived-artifacts-refresh → run 49317149607（15:05:50Z，排队） | 命令均退出码 0 | 通过 | WP1 复现
第2轮 | WP1 复现：`pytest tests/unit/api_contract/test_schemathesis.py -q`（CI 口径 JWT_SECRET_KEY=ci-contract-lane-secret） | FAILED [GET /api/v1/version]（429 RATE_LIMITED），1 failed 5 passed，191.76s——与 CI run 49187139691 双腿同型 | 未通过（红灯确证） | 测试侧修复
第3轮 | 修复 v1：`_NoOpRateLimiter`（恒放行 + consults/denials 探针）autouse 夹具替换 `rate_limiter._rate_limiter` 单例；fuzz 内断言 probe 非 None / consults>0 / denials==0 | 验证跑：FAILED [GET /api/v1/health/live]——豁免路径（RATE_LIMIT_EXEMPT_PATHS）在限流入口前短路，consults==0 | 未通过（断言口径错） | 修断言
第4轮 | 断言改口径：denials==0 全路径 + consults>0 仅非豁免路径 | 验证跑：hypothesis Timeout——login fuzz 单测 185.98s 贴爆 pytest.ini timeout=180（诊断 /tmp/st-diag.log：恒放行桩使路由级锁出短路失效，30 例失败登录吃满渐进延迟） | 未通过（429 红换 timeout 红） | 延迟纳入旁路
第5轮 | 夹具并入渐进延迟旁路：patch `app.api.routes.auth.record_login_failure` → 真函数记账 + 延迟归零（D4） | 裸命令（--no-cov -p no:cacheprovider）6 passed 25.32s；第二遍 6 passed 24.13s（两遍一致）；`git diff --stat origin/master...HEAD -- app/main.py app/core/rate_limiter.py` 为空 | 通过 | WP3
第6轮 | WP3 五条定向复核各一次：①alloc_migration --check → OK 111 迁移（exit 0）②governance 10 passed ③model_metadata 3 passed ④model_catalog_drift 1 failed（test_drift_script_is_tracked_not_swallowed_by_scripts_ignore：NameError REPO @ :153）+6 passed ⑤adr_numbering 9 passed | 4 通过 1 失败（失败按任务书原样记录，不修，D8） | 通过（含披露） | WP4
第7轮 | WP4：CHANGELOG 新增 `## [0.1.14] - 2026-12-14`（3 条目 = `git log --merges --first-parent 029fc4c79..origin/master | wc -l` = 3）；`.goal-loop-ledger.md` 追加补账节 + GOAL-20261213-P1 完结行（只追加） | 文件落盘，diff 仅追加 | 通过 | WP2 等待 run 49317149607
