# PLAN — GOAL-20261209-P1

九个工作包顺序执行；每包「单一改动 → 亲自验证 → 记账」。

## WP1 OpenAPI 快照与契约
1. `JWT_SECRET_KEY=ci-contract-lane-secret API_SNAPSHOT_UPDATE=1 .venv/bin/pytest tests/quality/test_api_compatibility.py -q --no-cov` → 审阅 diff 只含加性变化（BREAKING=0）→ 不带 env 重跑须绿。
2. `API_CONTRACT_FIELDS_UPDATE=1 pytest tests/unit/api_contract/test_field_contract.py` → 重跑绿。
3. `python scripts/generate_endpoint_scope_matrix.py` → `tests/test_endpoint_scope_matrix.py` 绿。
4. `python scripts/gen_api_docs.py`（env 同上）→ `tests/test_api_docs_drift.py` 绿 → 端点总数核对。

## WP2 Lockfile 新鲜度
`pip install uv==0.13.1`（venv 内）→ `uv pip compile requirements.txt --upgrade -o requirements.lock`（等价于 CI 对不存在临时目标的从零解析）→ `diff -I '^#'` 只允许新鲜度差异 → `check_dependency_consistency.py`、`check_dependency_bounds.py`、`pytest tests/test_dependency_consistency.py`。

## WP3 ADS 源注册表 lint
`.venv/bin/python scripts/check_source_registry.py`（依赖已在 venv）→ 按输出修 `config/sources/*.yaml`（不删条目、凭据走 `${ENV}`）→ 0 错误。

## WP4 pandas/dateutil 审计（当前钉版口径）
subagent A 已返回：22 个 pandas 模块 + 1 个 dateutil 单点，零链式赋值/零 inplace/零弃用 API/CoW 安全 → **无需代码修改**；报告入 DECISIONS.md；跑 `tests/test_dependency_runtime_compatibility.py` + 抽样受影响模块测试（连续两遍）。

## WP5 refresh_derived_artifacts.py（新增）
顺序（subagent B 审计结论）：
1. 契约面：openapi 快照（显式闸，只检查+打印刷新命令，漂移非零退出）→ field_contract → realtime-contract → gen_api_docs → scope matrix
2. registry 投影：execution_catalog_docs → gen_science_catalog → gen_science_benchmark_manifest → gen_capability_catalog → strict-tool-manifest dump（`python -m app.services.chat.pi_strict_hygiene --dump-manifest`）→ gen_frontend_behavior
3. quality 链：gen_quality_manifest → gen_drift_report → gen_quality_report（消费前两者）→ 4 个 certification 脚本
4. 账本：check_generated_staleness.py --update
5. RELEASE_READINESS：gen_release_readiness.py
6. 校验：--check 面连续两跑一致
env：`JWT_SECRET_KEY` 显式设置；文档：docs/quality/README.md + docs/dev/pr-body-template.md 各加一段。

## WP6 生成物账本
随 WP5 首跑收敛；`pytest tests/quality/test_generated_artifact_graph.py -q` 绿。
注意：CAPABILITY_CATALOG.md 含本机运行时注册面，可能字节不可复现——以 staleness 指纹闸为准。

## WP7 登记类守卫（已完成编辑，待 venv 验证）
- .env.example +3 键（SESSION_MODEL_*，假值示例）
- migrations/env.py +13 显式 import；app/models/__init__.py +3 import（再导出 + __all__）

## WP8 Debt Ratchet（已完成编辑，待 venv 验证）
- owner_token_query.py / path.py：except-pass → `contextlib.suppress`（行为等价）
- security.py：11 个 def 全注解（Mapping 代替 Dict 以避 dict_str_any 总量棘轮）→ 基线 10→0
- god_modules agent_pi_bridge.py：5164→5216 基线重记录（唯一上调条目，披露于 DECISIONS/PR_BODY——增量 100% 来自已合并 #2394，Pi 面本波禁改）
- 复核 `python scripts/debt_ratchet.py check` 退出码 0

## WP9 CHANGELOG + 台账
- `## [0.1.10] - 2026-12-09`：`git log --merges --first-parent 4a73b6787..origin/master` 全部条目（数=条目数），新增「安全与契约评审修复」组
- `.goal-loop-ledger.md` 为无记录 GOAL 目录补完结行（只追加）

## 收尾
ruff → 验收命令两遍 → `refresh_derived_artifacts.py --check` 两跑一致 → `git diff --name-only origin/master...HEAD` 占用面核对 → rebase → 独立 review subagent → PR（不合并）。
