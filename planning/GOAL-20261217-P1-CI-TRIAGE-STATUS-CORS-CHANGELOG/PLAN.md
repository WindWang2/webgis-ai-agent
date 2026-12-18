# PLAN — GOAL-20261217-P1-CI-TRIAGE-STATUS-CORS-CHANGELOG

基线 `b828b3f9`，六个工作包顺序执行；单文件定向命令、10 分钟超时、不构建前端、不跑后端全量测试、不等线上 CI。

## WP1 过期 CI 运行分诊工具

- 新增 `scripts/ci_queue_triage.py`：`gh run list --json` 列 queued/pending/waiting/in_progress 活动运行；三规则 R1（PR 分支最新 PR 已合并/关闭）/ R2（默认分支运行提交 ≠ origin 头部，schedule 同规）/ R3（同工作流同提交重复保留最早）；完整 40 位哈希校验（`FULL_SHA_RE`，位数不足拒绝比较并保留）；默认只读打印建议清单，`--json` 机器可读，`--apply` 才取消（只取消清单内运行）。
- 新增 `tests/test_ci_queue_triage.py`：固定 gh JSON 夹具（monkeypatch 薄封装，不触网）覆盖三类过期规则、头部运行不误判（push@tip / schedule@tip / OPEN PR / 无 PR 分支）、前缀哈希不误等、短哈希拒绝比较、--apply 只取消清单。
- `docs/quality/README.md` 增「CI 队列分诊」节：账号级执行器约 1 并发、合并多个 PR 后先分诊再等结果。

## WP2 头部验证结果落盘

- 新增 `docs/quality/MASTER_CI_STATUS.md`：run 49756620547（CI/CD Pipeline push @ b828b3f9）与 run 49809795630（quality-e2e schedule）的 run id、提交、读取时间、各 job 结论、失败步骤与首批错误行；未完成如实标注；收尾轮第 2 次单次 `gh run view` 重读追加（不做后台监视）。

## WP3 429 响应头浏览器可读（12-15 P1 遗留项 P3-3）

- `app/main.py` CORS 配置段 `expose_headers` 加入 `Retry-After` 与 `X-RateLimit-Bucket`（只改 CORS 段）。
- `tests/test_main.py::TestMiddleware` 补实际 GET 响应断言（CORSMiddleware 只在真实响应回 expose 头，预检不回）。
- 契约流程：跑 `tests/quality/test_api_compatibility.py` + `tests/unit/api_contract/test_field_contract.py`（快照零漂移即 BREAKING=0）+ `refresh_derived_artifacts.py --check` exit 0；不手改派生快照。

## WP4 依赖与锁文件复核

- `check_dependency_consistency.py`、`corepack pnpm@10 install --frozen-lockfile --lockfile-only` 各一次（只校验不改文件）。
- `refresh_derived_artifacts.py --check` 漂移项按工具打印命令刷新；结果写入 BASELINE.md。

## WP5 CHANGELOG 0.1.16

- `## [0.1.16] - 2026-12-17` 收录 `314a441fa..origin/master` 全部 6 个合并提交（#2456/#2460/#2457/#2458/#2459 + #2461）；#2461 按「视觉闭环 V2」单独成条并注明 Case 9/10 未完全达标；条目数与 `git log --merges --first-parent | wc -l` 贴数比对。

## WP6 台账补账

- `.goal-loop-ledger.md` 追加「12-15 波 GOAL-20261215-P1…P5 合并未记账」节：5 行完结 + 1 行补账核验（沿 12-13/12-14 先例）；只追加不改写。

## 收尾

- 验收清单逐条执行；新增 pytest 子集连跑两遍；独立对抗 review（1 个只读 subagent）→ P0/P1 清偿；review 通过后 `--apply` 执行一次（只针对 PR body 内清单）；rebase origin/master → `refresh_derived_artifacts.py --check` → push → `gh pr create`（不合并、不等 CI）。
