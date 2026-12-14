# DECISIONS — GOAL-20261214-P1-GATE-TAIL-DERIVED-CHANGELOG

| # | 决策 | 理由 | 证据 |
|---|------|------|------|
| D1 | WP1 修复走「`app.core.rate_limiter._rate_limiter` 单例替换」而非逐命名空间 monkeypatch `get_rate_limiter` | `get_rate_limiter` 对非 MemoryRateLimiter 实例早退（rate_limiter.py:259-260），一处替换即覆盖中间件（main.py:36 按值导入 + :1092 请求期解析）与全部路由按值导入入口（grep 实测 ≥20 处）；逐命名空间 patch 面大且脆 | 审计 subagent 报告 + rate_limiter.py 全文 |
| D2 | 中间件本身不摘除 | `tests/test_main.py:23-26` 契约断言要求 RateLimitMiddleware 必须仍注册；摘中间件会打红该测试，且属「弱化检查」 | 审计 subagent 报告 |
| D3 | 恒放行桩带 consults/denials 探针；`denials == 0` 断言全路径生效，`consults > 0` 仅对非豁免路径断言 | `/api/v1/health/live` 在 `RATE_LIMIT_EXEMPT_PATHS`（main.py:1068）于限流入口前短路、天然零咨询——首轮验证实证（health/live fuzz 因 consults==0 断言失败）；任务书要求的「限流器未被触发」断言即 denials==0 | 本轮验证记录 R3/R4 |
| D4 | 失败登录渐进延迟纳入旁路（记账保真、延迟归零，patch `app.api.routes.auth.record_login_failure`） | 恒放行桩下 `count→0` 使路由级锁出（auth.py:260 count>=5 → 429）永不触发，30 例失败登录全部走完整 scrypt+延迟路径，指数延迟（4 次失败起 8s 封顶，password_policy.py:117-121）总和 ≈180s，贴爆 pytest.ini `timeout=180`——429 红会换成 timeout 红（R4 实证 Timeout；诊断跑 login fuzz 185.98s）。延迟是时效性防线不是契约检查，401/429 响应仍逐例受 conformance 校验；auth.py:25 按值导入故 patch 使用方命名空间（test_auth_routes.py:57 注释同款纪律） | R4 Timeout + /tmp/st-diag.log durations |
| D5 | schemathesis/httpx 补装进复用 `.venv`（`uv pip install -c requirements.lock schemathesis httpx`） | venv 无 pip 二进制（uv 布局）；contract.yml:60 即「-c requirements.lock + schemathesis httpx」同款约束；主 checkout `.venv` 抽查与 lock 钉版一致 | BASELINE.md |
| D6 | CHANGELOG 0.1.14 统计口径写「2026-12-14 合入」 | #2438/#2439/#2440 mergedAt 均为 2026-12-14T00:40-00:45Z（gh 实测），0.1.13 收录止于 029fc4c79 | gh pr view 实测 |
| D7 | 总账补行采用「补账」节格式（表头 `| 完结 | 目标 | PR | 明细账 | merge 日期 |`），merge 日期写 2026-12-14 | 沿文件内 1469 行「补账 — 12-09 波…」节先例；#2440 mergedAt 2026-12-14T00:40:56Z；只追加不改写 | .goal-loop-ledger.md 尾部格式 |
| D8 | WP3-4 失败（`test_drift_script_is_tracked_not_swallowed_by_scripts_ignore`：`NameError: name 'REPO' is not defined` @ tests/unit/test_model_catalog_drift_check.py:153）原样记录不修 | 任务书明确「不通过的原样记入 LEDGER，不在本目标内扩大修复面」；该文件属 #2440 交付物，修复归属后续波次（无并行占用者，记为下一波候选） | R6 记录 |
| D9 | 本地命令统一 `--no-cov -p no:cacheprovider`（验收命令保留 CI 同款裸跑口径的两遍记录） | pytest.ini addopts 全局注入 `--cov=app`（39.6 万语句），定向复核用 --no-cov 缩短墙钟；schemathesis 验收两遍均按裸命令（仅 --no-cov -p no:cacheprovider 去噪）通过 | R2-R5 |
| D10 | 对抗 review P2 清偿：删除 `_NoOpRateLimiter.denials` 字段与 `denials==0` 断言，「限流器未被触发」语义由 `consults>0`（非豁免路径）承载 | reviewer 实证：桩无拒绝路径、`denials` 无递增点，断言结构性恒真——死断言制造虚假守护感；`consults>0` 才是「生产限流器零参与」的证据力所在。D3/R4 中「denials==0」表述随之作废（历史提交不改写，以 REVIEW.md 为准） | REVIEW.md 缺陷表 P2 行 + LEDGER 第 15 轮 |
| D11 | 总账补账节按任务书验收「新增 1 行」约束，不记本波自身完结行（偏离 12-10/12-12 P1「本波自身完结行随本 PR 记入」惯例） | 验收清单逐条可验证要求 `.goal-loop-ledger.md` 新增恰好 1 行；偏离在「补账核验」行内显式成文，自身完结行待合并后下一波补记 | REVIEW.md P3-2 清偿 + 总账核验行 |
