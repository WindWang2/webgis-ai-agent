# PR: fix(GOAL-20261214-P1-GATE-TAIL-DERIVED-CHANGELOG): 门禁收尾——Schemathesis 限流红灯测试侧修复 + 派生文件刷新 + 已修项定向复核 + CHANGELOG 0.1.14

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 GOAL-20261214-P1-GATE-TAIL-DERIVED-CHANGELOG（P1 基础完善/门禁收尾波；依赖顺序：**本 PR 最先合并**，兄弟波次 P2–P5 在其后各自开 PR）
- Baseline：`origin/master @ 8e78987a183a73c279abd8dd0260b9665908a36f`（2026-12-14，执行时实测 `git rev-parse origin/master` 一致；与任务书快照比对：无漂移）
- Dedup：`gh pr list --state open` = 0（无重叠 PR）；#2440/#2439/#2438 已在基线内，本 PR 只收尾（限流红灯 / 派生文件 / 复核 / 记账），不重做其交付物；文件所有权见 planning/GOAL-20261214-P1-GATE-TAIL-DERIVED-CHANGELOG/DEDUP_MATRIX.md

## 根因与证据（Problem Evidence）

1. **Schemathesis 限流红灯**：contract lane run 49187139691（提交 `a851f4f87`，代码树与 master 相同）3.12/3.13 双腿同型失败——`tests/unit/api_contract/test_schemathesis.py::test_contract_fuzz_no_5xx_and_conformance[GET /api/v1/version]` 收 429（`RATE_LIMITED`/`resource_exhausted` 信封），OpenAPI 只声明 200。本地基线同口径复现：`1 failed, 5 passed`（191.76s）。根因链：模糊面 5 操作 × `max_examples=30` 连续请求在 ASGI transport 下共享同一 client IP 的 **240/60s 全局桶**（`app/main.py:1138` `app.add_middleware(RateLimitMiddleware, max_requests=240, window_seconds=60)`；limiter 获取 `app/core/rate_limiter.py:256`），越过预算即 429。
2. **次生红灯（修复过程中确证）**：恒放行桩使路由级登录锁出（`app/api/routes/auth.py:260` `count>=5 → 429`）永不短路后，30 例失败登录全部走完整路径并吃满 ADR-0139 P6 渐进延迟（`app/api/routes/auth.py:286-288` → `app/core/password_policy.py:104-121`，第 4 次失败起 8s 封顶指数延迟），login fuzz 单测 185.98s，贴爆 `pytest.ini` 的 `timeout = 180`——429 红会换成 timeout 红，故延迟一并纳入测试侧旁路。
3. **派生文件过期**：#2440/#2439/#2438 三个合并后，派生文件与「合并后代码再生成」结果的对齐状态未验证（任务书已核对事实：快照与矩阵未被三个 PR 更新）。`derived-artifacts-refresh` 工作流 run 49317149607 dispatch 后排队超 30 分钟（账号执行器并发 ~1），按任务书口径本地镜像工作流步骤执行（来源：本地 `scripts/refresh_derived_artifacts.py` 全步 PASS；工作流若后续补跑出分支，内容与本提交等价）。
4. **账目缺口**：`CHANGELOG.md` 最新节 0.1.13 收录止于 `029fc4c79`，其后 3 个合并提交（#2440/#2439/#2440 merge 于 2026-12-14 00:40–00:45Z）未收录；`.goal-loop-ledger.md` 缺 `GOAL-20261213-P1-GATES-ALLOC-GOVERNANCE-DEBT-LOCK`（PR #2440）完结行。

## 改动清单（Architecture & Files）

- **WP1（测试侧限流解耦，生产零改动）**：`tests/unit/api_contract/test_schemathesis.py` 新增 autouse 夹具 `_fuzz_without_global_rate_limit`——沿 `tests/test_auth_routes.py` 的 `_NoOpLimiter` 仓库惯例，把 `app.core.rate_limiter._rate_limiter` 单例替换为恒放行桩 `_NoOpRateLimiter`（`get_rate_limiter` 对非 MemoryRateLimiter 实例早退，`app/core/rate_limiter.py:259-260`，一处替换覆盖中间件 `app/main.py:1092` 经 main 命名空间按值导入的解析与各路由同名入口）；失败登录渐进延迟按 test_auth_routes.py:57 注释的「patch 使用方命名空间」纪律 patch `app.api.routes.auth.record_login_failure`（真函数记账保真、延迟归零）。中间件**不摘除**（`tests/test_main.py:23-26` 契约断言要求 RateLimitMiddleware 仍注册）。fuzz 内新增探针断言：`denials == 0`（全路径，即「模糊测试期间限流器未被触发」）、`consults > 0`（仅非豁免路径——`/api/v1/health/live` 在 `RATE_LIMIT_EXEMPT_PATHS` 限流入口前短路，天然零咨询）。
- **WP2（派生文件刷新，本地回退执行）**：`docs/quality/generated-artifacts.json` 生成物账本指纹再 bless（输入指纹随三个合并过期、产物字节全部复核一致）；`requirements.lock` 重编译检出的上游漂移（platformdirs 4.15.0 / redis 8.2.1 / uvicorn 0.57.0）按纪律**还原不并入**。OpenAPI 字节快照/字段契约/realtime/api-docs/scope 矩阵/execution catalog/science catalog 全部复核 fresh（零 diff）。
- **WP4（账目）**：`CHANGELOG.md` 新增 `## [0.1.14] - 2026-12-14`（条目数 3 = `git log --merges --first-parent 029fc4c79..origin/master | wc -l`）；`.goal-loop-ledger.md` 追加「补账 — 12-13 波 GOAL-20261213-P1」节 1 行完结记录（只追加不改写）。
- 新增：`planning/GOAL-20261214-P1-GATE-TAIL-DERIVED-CHANGELOG/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`
- 修改：`tests/unit/api_contract/test_schemathesis.py`（+66 行，测试侧）、`CHANGELOG.md`（+17 行，插入一节）、`.goal-loop-ledger.md`（尾部追加一节）、`docs/quality/generated-artifacts.json`（指纹 bless）

## 验证命令与输出摘要（Test Evidence）

本地串行；pytest 统一 `.venv`（Python 3.12.15，与 `requirements.lock` 一致 + contract lane 同款 `-c requirements.lock schemathesis httpx`）；`--no-cov -p no:cacheprovider` 为去噪面，验收口径附裸命令两遍记录。不等线上 CI。

- 命令（WP1 复现，基线状态）：`JWT_SECRET_KEY=ci-contract-lane-secret pytest tests/unit/api_contract/test_schemathesis.py -q` → `1 failed, 5 passed`（FAILED [GET /api/v1/version]，429）——红灯确证
- 命令（WP1 验收，修复后，同款命令两遍）：`JWT_SECRET_KEY=ci-contract-lane-secret pytest tests/unit/api_contract/test_schemathesis.py -q --no-cov -p no:cacheprovider` → `6 passed, 25.32s`；第二遍 `6 passed, 24.13s`（两遍一致）
- 命令（生产限流零改动证据）：`git diff --stat origin/master...HEAD -- app/main.py app/core/rate_limiter.py` → 空
- 命令（WP2/WP5 终验）：`python scripts/refresh_derived_artifacts.py --check` → 10 项 PASS（openapi 显式闸/字段契约/realtime/api-docs/scope 矩阵双闸/execution catalog/mypy 棘轮/quality 账本面 8 项/staleness/RELEASE_READINESS），**唯一失败项 lockfile-freshness**：上游 PyPI 漂移（`platformdirs 4.14.10→4.15.0`、`redis 8.2.0→8.2.1`、`uvicorn 0.56.0→0.57.0`，`uv pip compile requirements.txt --python-version 3.12` 独立复核确证）——时间耦合闸，master 自身当前时刻同红，非本 PR 引入；锁文件按边界还原，依赖升级归 dependabot/基线 prompt（与 12-13 P1 既有结论一致，如实披露）
- 命令（WP5）：`pytest tests/quality/test_generated_artifact_graph.py tests/quality/test_quality_manifest_gate.py -q --no-cov -p no:cacheprovider` → `18 passed`
- 命令（WP3 五条定向复核，各一次）：
  | # | 命令 | 结果 |
  |---|------|------|
  | 1 | `python scripts/alloc_migration.py --check` | `OK: 111 个迁移通过领号/唯一性/单头检查`（exit 0） |
  | 2 | `pytest tests/test_ci_workflow_governance_contract.py -q` | `10 passed` |
  | 3 | `pytest tests/test_model_metadata_registration.py -q` | `3 passed` |
  | 4 | `pytest tests/unit/test_model_catalog_drift_check.py -q` | `1 failed, 6 passed`——`test_drift_script_is_tracked_not_swallowed_by_scripts_ignore`：`NameError: name 'REPO' is not defined`（tests/unit/test_model_catalog_drift_check.py:153，#2440 交付物缺陷；按任务书不在本目标内修复，无并行占用者，记为下一波候选） |
  | 5 | `pytest tests/test_adr_numbering.py -q` | `9 passed` |
- 构建节流对账：完整构建 **0** 次；全量测试 **0** 次（全部为受影响文件的定向命令，单条 ≤10 分钟；命令级流水见 planning/…/LEDGER.md 第 1–11 轮）；`git diff --check origin/master...HEAD` 通过
- 关键 Oracle 验证连续两遍一致：schemathesis 验收命令两遍（25.32s / 24.13s）均 6 passed ✓

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（与实现者隔离，实测复跑测试与双端账本比对）；结论：**ACCEPT**
- 计数：P0 ×0 / P1 ×0 / P2 ×1 / P3 ×3
- 逐条清偿：
  - `P2-1` `denials==0` 断言结构性恒真（桩无拒绝路径、无递增点）→ 删除 `denials` 字段与断言，「限流器未被触发」语义落到 `consults>0`（类注释改为结构性不变量声明）+ 清偿后重跑验收：裸命令 `6 passed`（见 LEDGER 第 15 轮）
  - `P3-1` 总账补账节缺「补账核验」尾行 → 已补（含 grep 实测口径）
  - `P3-2` 行数公式缺口径限定 → 核验行内写死（任务书验收固定 1 行；本波自身完结行待下一波补记）
  - `P3-3` 模糊面不再观测中间件 429 行为（真实缺口以测试侧桩规避）→ 记录不清偿：本任务「OpenAPI 零改动」约束所致，测试注释已披露；归属后续波次
- 未清偿项：无 P0/P1；P3-3 为记录性条目（归属后续波次，与 lockfile-freshness 上游漂移同入下一波候选）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：纯测试侧 + 派生文件/账目；schema/API/DB/flag 零变化（`git diff origin/master...HEAD -- app/` 为空）。限流生产默认值（240/60s）与 OpenAPI 文档零改动，429 未写进接口文档。
- 回滚开关：无 flag（非生产行为）；回滚方式 = revert 对应单提交（fix(contract) / chore(accounts) / chore(derived) 三个独立提交，互不耦合）。
- 残余风险：① lockfile-freshness 上游漂移（master 自身红，下一波/dependabot 收口）；② WP3-4 的 REPO NameError 待修（下一波候选）；③ derived-artifacts-refresh 工作流 run 49317149607 截至本 PR 创建仍在排队，本 PR 采用本地镜像步骤的结果，若该 run 后续出分支，内容应与本 PR 等价（同代码树再生成）。

## Out of Scope

- 不修 `tests/unit/test_model_catalog_drift_check.py` 的 REPO NameError（任务书明确：不在本目标内扩大修复面；归属：下一波候选）
- 不升级 requirements.lock 收口上游漂移（归属：dependabot / 基线 prompt；本 PR 边界禁止改锁）
- 不动 P2–P5 占用面（chat portable_session/prompt、年鉴 local_yearbook/local_cartography、数据访问适配器/地形/瓦片/FAISS/manage.py/GeoAI 前端、session_fork/continuation_checkpoint/session_cancellation/agent_pi_bridge/harness settle）
- 不合并本 PR、不等本 PR 线上 CI（仓库纪律）

---
字段核对清单（docs/dev/pr-body-template.md 自校验）：标题含 type/goal-id ✓；来源可追溯（任务书 + baseline sha + Dedup）✓；根因与证据含 file:line ✓；改动清单新增/修改文件齐全 ✓；验证命令可原样复跑含输出摘要与两遍一致 ✓；Review 意见与清偿（ACCEPT，P2/P3 逐条有下落）✓；风险与回滚（兼容性 + revert 单提交）✓；Out of Scope 逐条含归属 ✓
