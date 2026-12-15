# BASELINE — GOAL-20261215-P1-GATE-BASELINE-DEPENDENCY-WAVE

- 基线：`origin/master @ 314a441fa5df9c7fd58332680bd2dfd87d179f2a`（2026-12-15，实测 `git rev-parse origin/master` 与 `git ls-remote origin refs/heads/master` 一致；与任务书快照比对：无漂移）
- worktree：`/home/kevin/projects/webgis/wt-20261215-p1`（分支 `zcode/p1-gate-baseline-dependency-wave-20261215-314a441f`，自 origin/master 创建）
- Python：复用主 checkout `.venv`（Python 3.12.15；`uv pip install -r requirements-dev.txt -c requirements.lock` 同步到当前锁，pypdf 7.2.0→7.3.1；sniffio 缺失按 lock 补装）
- 开局三读实测（2026-12-16）：
  - `git log origin/master --first-parent --oneline -12`：顶端 314a441fa（#2455）→ #2453/#2454/#2451/#2450/#2449/#2448/#2452/#2447（dependabot 8 条，UTC 12-15 15:05–15:08）→ 5459babcd（#2446）→ #2441–#2445（12-14 波，UTC 12-15 00:33–00:36）
  - `gh run list --branch master --limit 10`：Pipeline 49574512258（#2455）**pending**、contract 49574511513（#2455）**pending**、contract 49571974515（#2453）**queued**——其前每次合并都取消上一次运行；最近一次跑完的非取消 Pipeline 仍是 029fc4c7（12-13）。头部状态如实记录，不等待（协议第 5 条）
  - `gh pr list --state open` = 0；`gh issue list --state open` = 0

## 门禁等价实测表（基线状态，2026-12-16 本地串行/并行≤2）

| # | 门禁 | 等价命令（本地口径） | 基线退出码 | 首批错误 / 结果 | 本波处置 |
|---|------|----------------------|-----------|------------------|----------|
| 1 | 依赖一致性 | `python scripts/check_dependency_consistency.py` | 0 | 55 个需求全部被钉版满足 | 通过（WP2 终验复跑仍 0） |
| 2 | 迁移号领号 | `python scripts/alloc_migration.py --check` | 0 | 111 个迁移通过领号/唯一性/单头检查 | 通过 |
| 3 | Ruff | `ruff check --output-format=github app/ tests/ scripts/ main.py manage.py`（CI 同款 pin，经 `uvx ruff@0.16.8`） | **1** | 4 × F401 未用导入（`test_session_fork_tree_endpoint.py:237`、`test_data_fabric_pagination_contract.py:18`、`test_pi_continuation_restore.py:352/400`——已合并波次的交付物残留） | WP7 面：`ruff --fix` 清偿，涉改 3 个测试文件定向 pytest 32 passed；终态 exit 0 |
| 4 | Mypy 棘轮 | `python -m mypy`（CI lint lane 最小 pin 环境复现：`mypy==2.3.1 sqlalchemy<2.1 aiohttp==3.14.5 pydantic==2.13.5 fastapi==0.156.4 httpx==0.28.1 PyJWT==2.15.1`，uv 独立 venv） | 0 | Success: no issues found in 41 source files | 通过（基线 files 白名单零动） |
| 5 | Debt Ratchet | `python scripts/debt_ratchet.py check` | **1** | 6 组违规：frontend_explicit_any `layerCommands.test.ts` 20>16；assertless `test_generated_files_journeys.py:242` ×1 + `test_data_fabric_pagination_contract.py` ×7（65>58）；dict_str_any 9538>9530；god_modules `semantic_checks.py` 2608→2717（slack 50） | WP7 面：逐项收敛（真实断言补齐 ×8、mock 回调 any 注解摘除 11 处、`dict[str, object]` 具名化 ×9、颜色 primitive 簇拆至 `semantic_checks_color.py` 仿 `semantic_checks_representation` 先例）；终态 exit 0（dict 9529≤9530） |
| 6 | OpenAPI 快照 | `JWT_SECRET_KEY=ci-contract-lane-secret pytest tests/quality/test_api_compatibility.py -q`（无更新变量） | 0 | 15 passed | 通过；WP6 中间件改动后复跑仍 15 passed（零漂移） |
| 7 | 字段契约 | `pytest tests/unit/api_contract/test_field_contract.py -q` | 0 | 1 passed | 通过 |
| 8 | scope 矩阵 | `python scripts/generate_endpoint_scope_matrix.py --check` + `pytest tests/test_endpoint_scope_matrix.py -q` | 0 / 0 | ok / 15 passed | 通过 |
| 9 | api-docs 漂移 | `pytest tests/test_api_docs_drift.py -q` | 0 | 3 passed | 通过 |
| 10 | realtime 契约（contract.yml 独有步） | `pytest tests/quality/test_realtime_contract.py -q` | 0 | 12 passed | 通过 |
| 11 | api_contract 目录（除 fuzz） | `pytest tests/unit/api_contract -q --ignore=tests/unit/api_contract/test_schemathesis.py` | 0 | 62 passed | 通过 |
| 12 | Schemathesis fuzz | `JWT_SECRET_KEY=ci-contract-lane-secret pytest tests/unit/api_contract/test_schemathesis.py -q` | 0 | 6 passed（27.76s；12-14 波测试侧限流桩仍有效） | 通过；P3-3 可观测缺口由 WP6 收口 |
| 13 | 生成物账本（指纹面） | `python scripts/check_generated_staleness.py`（默认即 --check） | 0 | up to date（指纹账本自洽） | 通过；但指纹 bless ≠ 内容一致，真实比对见 #14 |
| 14 | 生成物账本（内容面，refresh 全闸） | `python scripts/refresh_derived_artifacts.py --check` | **1** | 4 项漂移：execution-catalog-docs（summary.md + manifest）、QUALITY_MANIFEST.md + quality-manifest.json、frontend-behavior.json（@behavior 标签漂移）、RELEASE_READINESS.json | WP5 面：按工具打印命令本地镜像刷新（工作流 dispatch 排队 >30 分钟沿上一波实录，选择本地镜像，见 DECISIONS-1）；终态 exit 0 全 fresh。附带发现并修复 `gen_frontend_behavior.py` 800 文件扫描上限被仓库增长（现 809）踩破的缺陷（0 行为 = 销毁发布证据；上限上调 1200） |
| 15 | 结构性能门 | `pytest tests/quality/test_structural_perf_gates.py -q --no-cov` | **1** | `test_context_schema_bytes_gate[multi_domain_turn]` 39940 > 39467 chars（#2446 新工具 schema 增长 +473；其 Pipeline 被取消导致无人看到红灯、也无人按门禁协议显式抬基线） | 基线 bless（工具按当前实测整体重写 6 键，review P3-1 披露口径）：抬升 2 键（chars multi_domain +473、schema_count multi_domain 52→55，同源 = #2446 +3 qa 工具）；下调 4 键（network/no_domain chars 各 −1029、两处 count 各 −1，同源 = #2446 finalize_display 描述收紧 bcdd7ff37，棘轮收紧方向）；终态 7 passed 1 skipped |
| 16 | Lockfile Freshness（WP2） | `tmp=$(mktemp -d) && uvx uv@0.13.1 pip compile requirements.txt --python-version 3.12 -o "$tmp/requirements.lock.fresh" && diff -I '^#' requirements.lock "$tmp/requirements.lock.fresh"`（CI 同款 uv pin + 不存在的临时目标） | **1** | 15 行漂移：pandas 2.3.3→3.1.2、python-dateutil 2.9.0.post0→4.0.0（双大版本前移）、celery 5.7.0→**5.6.3 反向**（celery 5.7.0 精确钉 dateutil==2.9.0.post0 与 dateutil 4 冲突被回退）、patch/minor 7 项 | WP2 面就地修复：恢复 `pandas<3.0` / `python-dateutil<3`（requirements.txt 内注释本就如此声明，#2449/#2451 放宽与 #1512 门禁意图冲突）；重编译 lock 后仅剩 7 项 patch/minor 前移入账；终态 exit 0 |
| 17 | 依赖上界政策 | `python scripts/check_dependency_bounds.py` | **1** | pandas（pyproject）`<4.0` 放行击穿版本 3.0.0（#1512 实测 3.0.6）——#2451 放宽 pyproject 未过该政策闸（Pipeline 被取消掩盖） | 同步收紧 pyproject `pandas<3.0`、`python-dateutil<3`；终态 OK |
| 18 | lint job 其余脚本门 | `check_import_boundaries.py` / `verify_skills_lock.py` / `check_source_registry.py` | 0 / 0 / 0 | OK / OK / OK | 通过 |
| 19 | pnpm 冻结校验 | `corepack pnpm@10 install --frozen-lockfile --lockfile-only` | 0 | Done in 394ms；`pnpm-lock.yaml` 零 diff | 通过（#2455 热修后 overrides 块已恢复） |
| 20 | WP4 模型目录脚本测试 | `pytest tests/unit/test_model_catalog_drift_check.py -q` | **1** | `test_drift_script_is_tracked_not_swallowed_by_scripts_ignore`：`NameError: name 'REPO' is not defined`（:153，#2440 交付物缺陷） | `cwd=REPO` → `cwd=REPO_ROOT`（同文件 :17 已定义）；终态 7 passed |

- **红灯结论**：基线 314a441fa 的可信红灯清单 = 上表 6 个红项（#3/#5/#14/#15/#16/#17/#20），全部为「合并时 Pipeline 被取消、无人看到红灯」或「时间耦合闸」类；不属于分片残余面（分片归 P2）。
- **CI 观察**（不等待）：Pipeline/contract 在 #2455 头部 pending、#2453 contract queued；本 PR 的门禁结论以本地等价命令为准。
- framer-motion 15 核验依据（WP3）：独立调研确认 v15 无 API 移除/改名、React 19.3.1 peers 满足、仓库仅 `motion`/`AnimatePresence`/`MotionConfig` 3 API / 5 文件使用且全部被测试 mock——类型/lint/单测/构建四连为真实验证面。
