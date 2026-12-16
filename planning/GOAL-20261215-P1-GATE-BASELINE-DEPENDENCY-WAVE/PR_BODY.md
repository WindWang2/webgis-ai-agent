# PR: p1(GOAL-20261215-P1-GATE-BASELINE-DEPENDENCY-WAVE): 门禁等价实测与依赖波收口（framer-motion 15 核验、模型目录脚本测试、派生文件对齐、429 可观测、Debt 棘轮收敛）+ CHANGELOG 0.1.15

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 GOAL-20261215-P1-GATE-BASELINE-DEPENDENCY-WAVE（P1 基础完善/门禁基线波；**合并顺序：本 PR 先于其余 4 条兄弟波**，其余 4 条在本 PR 之后各自开 PR）
- Baseline：`origin/master @ 314a441fa5df9c7fd58332680bd2dfd87d179f2a`（2026-12-15，执行时实测 `git rev-parse origin/master` 与 `git ls-remote` 一致；与任务书快照比对：无漂移）
- Dedup：`gh pr list --state open` = 0、`gh issue list --state open` = 0（无重叠）；#2440–#2455 已在基线内，本波只做等价实测与遗留收口，不重做其交付物；文件所有权见 planning/GOAL-20261215-P1-GATE-BASELINE-DEPENDENCY-WAVE/DEDUP_MATRIX.md（P2–P5 占用面零改动）

## 根因与证据（Problem Evidence）

基线 314a441fa **没有可信红灯清单**：Pipeline 自 12-13 起每次合并都被下一次合并取消，最近跑完的非取消 run 是 029fc4c7（12-13）；contract 最近完整成功 run 是 5459babcd。本波按 production.yml / contract.yml 步骤逐项跑只读等价命令（完整 20 行实测表：planning/…/BASELINE.md），**实测出 6 组被取消 Pipeline / 时间耦合闸掩盖的红灯**，全部就地收口：

1. **Ruff 红（4×F401）**：`tests/unit/chat/test_session_fork_tree_endpoint.py:237`、`tests/unit/test_data_fabric_pagination_contract.py:18`、`tests/unit/test_pi_continuation_restore.py:352/400` 未用导入——已合并波次测试交付物残留（ruff 0.16.8 CI 同款 pin 实测 exit 1）。
2. **Debt Ratchet 红（6 组）**：`frontend_explicit_any` layerCommands.test.ts 20>16；`assertless_tests` test_generated_files_journeys.py:242 ×1 + test_data_fabric_pagination_contract.py ×7（65>58）；`dict_str_any` 9538>9530；`god_modules` app/lib/cartography/semantic_checks.py 2717 > 2608+50（#2446 增长无人抬闸）。
3. **Lockfile Freshness 红**：mktemp 从零 `uv pip compile`（CI 同款 uv@0.13.1 + `--python-version 3.12`）选中 **pandas 3.1.2 / python-dateutil 4.0.0 双大版本前移**，celery 5.7.0 因精确钉 `dateutil==2.9.0.post0` 被反向回退 5.6.3——#2449/#2451 的 dependabot 放宽与仓内成文兼容结论（requirements.txt 内注释 + `check_dependency_bounds.py` 的 #1512 政策）直接冲突；bounds 门在 pyproject 侧同步红（pandas `<4.0` 放行击穿版本 3.0.0）。
4. **结构性能门红**：`test_context_schema_bytes_gate[multi_domain_turn]` 39940 > 39467——#2446 新工具 schema 增长，其 Pipeline 被取消导致门禁协议要求的「显式抬基线并在 PR 说明」从未发生。
5. **派生文件 4 项内容漂移**（指纹账本被 --update bless 自洽、真实内容不一致）：execution-catalog-docs、QUALITY_MANIFEST、frontend-behavior、RELEASE_READINESS（#2444–#2446 合并后未重生成）；另发现 `scripts/gen_frontend_behavior.py` 的 800 文件扫描上限被仓库增长（现 **809** 个测试文件）踩破——字典序靠后的 `frontend/tests/behavioral/` 被截断，再生成得 **0 行为（销毁发布证据）**、`--check` 对正确入库文件报假漂移。
6. **WP4 移交缺陷**：`tests/unit/test_model_catalog_drift_check.py:153` `NameError: name 'REPO' is not defined`（#2440 交付物缺陷，「脚本被 git 跟踪」断言自身红）。
7. **P3-3 移交缺口**：限流中间件 429 除信封体外不可归因（OpenAPI 零改动约束下模糊面以测试桩规避，fuzz 面缺诊断信息）。

## 改动清单（Architecture & Files）

- **WP1 门禁等价实测**：20 行实测表（步骤/命令/退出码/首批错误）落盘 `planning/…/BASELINE.md`；通过项与红灯项、红灯去向（逐项进 WP）全部成文。
- **WP2 依赖波收口**：`requirements.txt` + `pyproject.toml` 同步恢复 `pandas>=2.2.2,<3.0` / `python-dateutil>=2.8.2,<3`（两处声明本应一致的 #1512 口径）；`requirements.lock` 按 CI 口径重编译（mktemp 全新目标 + uv@0.13.1，头注复原），仅剩 7 项 patch/minor 前移入账（cuda-pathfinder 1.10.0 / fastapi 0.168.1 / filelock 4.6.1 / multidict 7.3.0 / platformdirs 4.15.1 / pyyaml 6.0.5 / urllib3 2.8.1）；pandas 2.3.3 / dateutil 2.9.0.post0 / celery 5.7.0 / pytz / six 全部保留。`pnpm-lock.yaml` 零改动（仅校验：`corepack pnpm@10 install --frozen-lockfile --lockfile-only` exit 0，#2455 已恢复 overrides）。
- **WP3 framer-motion 15 核验**：独立调研确认 v15 无 API 移除/改名（`motion`/`AnimatePresence`/`MotionConfig` 全保留）、React 19.3.1 peers 满足；仓库 5 文件使用面全部被测试 mock，真实验证面为四连：**typecheck exit 0（双 tsconfig）→ eslint exit 0（--max-warnings 0）→ test:ci 809 文件 / 7494 tests + 1 expected fail 全绿 → build exit 0**（`optimizePackageImports` 含 framer-motion 通过）。零调用点修改。
- **WP4**：`cwd=REPO` → `cwd=REPO_ROOT`（一行；「脚本必须被 git 跟踪」断言恢复有效）。
- **WP5 派生文件对齐**：按工具打印命令本地镜像刷新（工作流 dispatch 排队 >30 分钟，沿上一波实录，DECISIONS-1）——execution-catalog manifest/summary、QUALITY_MANIFEST.md+json、quality-report.json、frontend-behavior.json、RELEASE_READINESS.{json,md}（诚实 NOT-READY：本地 lane not-run 显式标注）、generated-artifacts.json 指纹账本；`gen_frontend_behavior.py` `_MAX_TEST_FILES` 800→1200（保留不静默截断告警；修后 2 behaviors 与入库版逐字节一致）。
- **WP6 429 可观测**：`app/main.py` 仅 RateLimitMiddleware 429 分支——响应头新增 `X-RateLimit-Bucket`（**只回显桶面别** cpu|data|general，完整桶含 client_ip 不回显，避免把不可信转发头反射进响应头，DECISIONS-6）+ 既有 Retry-After；拒绝路径 `logger.warning` 带结构化 extra（rate_limit_bucket / retry_after / rate_limit_path，JSON 聚合面直接可查询）；新中间件测试断言头与日志字段（tests/unit/core/test_rate_limit_envelope.py +1）。OpenAPI 快照零漂移。
- **WP7 棘轮收敛**（修债不抬闸，基线零上调）：assertless ×8 补**真断言**（offset 分页末页/空页/limit=0 一律 `next_cursor is None`——QueryResult「绝不伪造游标」契约；全排除 bbox 诚实空页探针；读序用例直接断言已完成成员可见）；frontend any 摘冗余回调注解 11 处 + 1 处结构类型 `{ id: string }`（386→374 ≤ 基线 382）；`dict[str, object]` 具名化 ×9（9538→9529 ≤ 9530）；颜色 primitive 簇 9 函数 154 行拆至 **`semantic_checks_color.py`**（仿 ISSUE-044 `semantic_checks_representation` 先例 + re-export 保持调用面不变；2717→2575 ≤ 2658）。
- **WP8 CHANGELOG**：新增 `## [0.1.15] - 2026-12-15`（**9 条 = `git log --merges --first-parent --oneline 5459babcd..origin/master | wc -l`**，依赖更新 8 + 热修 1，附锁文件新鲜度提示）；0.1.14 节补记 **#2441–#2446 六条**（补记后覆盖 `029fc4c79..5459babcd` 全部 9 条）。
- **WP9 台账补账**：`.goal-loop-ledger.md` 尾部追加 12-14 波 **5 行完结记录 + 1 行核验**（新增完结行 5 = planning/ 下无完结行 GOAL 目录数 5：GOAL-20261214-P1 仅在既有节引言署名、P2–P5 零出现；只追加不改写）。
- 新增：`planning/GOAL-20261215-P1-GATE-BASELINE-DEPENDENCY-WAVE/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`、`app/lib/cartography/semantic_checks_color.py`
- 修改：`requirements.txt`（2 行）/ `pyproject.toml`（2 行）/ `requirements.lock`（7 钉版 + 头注）/ `app/main.py`（仅 429 分支段 +17 行）/ `app/lib/cartography/{semantic_checks,semantic_checks_color,label_template}.py` / `app/services/{local_cartography/qa,llm_result_formatter}.py`（注解级）/ `tests/` ×6 / `frontend/lib/map-commands/layerCommands.test.ts` / `scripts/gen_frontend_behavior.py`（1 常量）/ 派生文件 ×7 / `tests/quality/structural_baselines.json` / `CHANGELOG.md` / `.goal-loop-ledger.md`

## 验证命令与输出摘要（Test Evidence）

本地串行、并行 ≤2；pytest 统一 `.venv`（Python 3.12.15 + `requirements.lock` 约束同步）；`--no-cov -p no:cacheprovider` 为去噪面。不等线上 CI。

| 门禁 | 命令（原样可复跑） | 结果 |
|---|---|---|
| 依赖一致性 | `python scripts/check_dependency_consistency.py` | exit 0（55 需求全部钉版满足） |
| 依赖上界 | `python scripts/check_dependency_bounds.py` | exit 0（修复前红：pyproject pandas `<4.0` 击穿 #1512） |
| Lockfile Freshness | `tmp=$(mktemp -d) && uvx uv@0.13.1 pip compile requirements.txt --python-version 3.12 -o "$tmp/f.lock" && diff -I '^#' requirements.lock "$tmp/f.lock"` | exit 0（修复前红：pandas/dateutil 大版本前移 + celery 反向） |
| pnpm 冻结校验 | `corepack pnpm@10 install --frozen-lockfile --lockfile-only` | exit 0、pnpm-lock 零 diff |
| 迁移领号 | `python scripts/alloc_migration.py --check` | exit 0（111 迁移） |
| Ruff | `ruff check app/ tests/ scripts/ main.py manage.py`（uvx ruff@0.16.8） | exit 0（修复前 4×F401） |
| Mypy 棘轮 | `python -m mypy`（CI lint lane 7-pin 最小 venv 复现） | exit 0（41 files，基线零动） |
| Debt Ratchet | `python scripts/debt_ratchet.py check` | exit 0（dict 9529≤9530、god 19/19；修复前 6 组违规） |
| OpenAPI 快照 | `JWT_SECRET_KEY=ci-contract-lane-secret pytest tests/quality/test_api_compatibility.py -q` | 15 passed（WP6 前后各一遍，零漂移） |
| 字段契约 / scope 矩阵 / api-docs / realtime | 单命令逐条（BASELINE 表 #7–#10） | 1 / 15(+脚本 ok) / 3 / 12 passed |
| api_contract 目录 + fuzz | `pytest tests/unit/api_contract -q --ignore=…schemathesis.py`；`pytest tests/unit/api_contract/test_schemathesis.py -q` | 62 passed；6 passed（27.76s） |
| 结构性能门 | `pytest tests/quality/test_structural_perf_gates.py -q --no-cov` | 7 passed 1 skipped（修复前 1 failed） |
| 生成物账本 | `python scripts/check_generated_staleness.py`；`python scripts/refresh_derived_artifacts.py --check` | up to date；**exit 0 全 fresh**（16 PASS；修复前 4 项漂移） |
| 质量账本图 | `pytest tests/quality/test_generated_artifact_graph.py tests/quality/test_quality_manifest_gate.py -q --no-cov` | 18 passed |
| WP4 | `pytest tests/unit/test_model_catalog_drift_check.py -q` | 7 passed（修复前 1 failed 6 passed） |
| WP6 | `pytest tests/unit/core/test_rate_limit_envelope.py -q`；`pytest tests/test_main.py -q` | 3 passed；9 passed |
| WP7 回归 | `pytest tests/test_heatmap_native.py tests/unit/test_symbology_consistency_matrix.py tests/unit/test_676_flip_red.py -q`；`pytest tests/quality/test_cartographic_regression.py -q` | 36 passed；16 passed |
| 前端 | `pnpm run typecheck`；`pnpm run lint`；`pnpm run test:ci --maxWorkers=2`；`NEXT_TELEMETRY_DISABLED=1 pnpm run build` | exit 0 ×2；**809 文件 / 7494 passed + 1 expected fail**；build exit 0 |
| 子集两遍 | 修改过的 pytest 子集合跑第二遍 | 49 passed（58.09s；第一遍逐轮见 LEDGER） |
| 越界/空白 | `git diff --check origin/master...HEAD`；`git diff --name-only origin/master...HEAD` 对照占用面 | 通过；零交集 |

- 构建节流对账：完整构建 1 次（build）；typecheck / lint / test:ci 各 1 次（typecheck 首跑因本波 L392 自身引入隐式 any 红、诚实化后第 2 次 exit 0，见 LEDGER 第 29 轮）；后端全量测试 0 次（全部定向）；单命令 10 分钟超时纪律全程遵守。
- 关键 Oracle 验证连续两遍一致：修改 pytest 子集（49 passed ×2）、api_compatibility（15 passed ×2）、debt_ratchet/ruff/mypy（终态各复跑一致）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（与实现者隔离，逐项 a–i 复核 + 全闸实测复跑：debt_ratchet/consistency/bounds/ruff exit 0，pytest 五组 10+13+30+8+52 passed，api_compatibility 15 passed 零漂移复证）；结论：**ACCEPT**
- 计数：P0 ×0 / P1 ×0 / P2 ×0 / P3 ×3
- 逐条清偿：
  - `P3-1` 结构基线披露口径（初版「单键抬/两键降」实际 bless 重写 6 键、漏报 schema_count 52→55）→ DEC-4/BASELINE #15 改为 6 键实况完整披露（抬升 2 键同源 #2446 +3 qa 工具；下调 4 键同源 finalize_display 描述收紧），纯披露更正
  - `P3-2` DEDUP_MATRIX 未覆盖后置 F401 提交的 2 个测试文件 → matrix 补一行（含 reviewer 对 `test_pi_*` 不落 P5 产品面 glob 的独立结论）
  - `P3-3` `X-RateLimit-Bucket`/`Retry-After` 不在 CORS expose_headers（浏览器 JS 不可读，后者系既有）→ 记录不清偿：DEC-6 目标面是模糊/压测客户端不受影响；补 expose_headers 属 API 可见面变更须走契约面，归属后续波次
- 未清偿项：P3-3（记录性条目，归属后续波次候选）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：schema/API/DB/flag 零变化；`app/` 改动 = 注解级 ×4 文件 + main.py 429 分支段（新增响应头 `X-RateLimit-Bucket` 为 additive，信封体与 Retry-After 契约不变）；lock 7 项 patch/minor 前移随 CI 安装面生效（`-c requirements.lock` 约束内）；派生文件为证据快照再生成（RELEASE_READINESS 诚实 NOT-READY，与 CI 工作流本地口径等价）。
- 回滚开关：无 flag；10 个逻辑提交互不耦合，可按 `fix(deps)` / `fix(agent)` / `test(debt)` / `test(frontend)` / `refactor(cartography)` / `feat(contract)` / `chore(derived)` / `chore(accounts)` / `fix(lint)` 逐提交 revert。
- 残余风险：① pandas 3 / dateutil 4 大版本升级仍欠显式升级评审（本波只关闸，开闸须过真实 DST 回归）；② 结构基线随 #2446 内容显式重写 6 键（2 抬 4 降，DEC-4 全披露），若上游再膨胀将按门禁协议显式抬键；③ frontend-behavior 扫描上限 1200 下一次触顶仍会告警（显式失败面）；④ `derived-artifacts-refresh` 工作流若补跑出分支，内容应与本提交等价（同代码树再生成）；⑤ `X-RateLimit-Bucket` 未加入 CORS `expose_headers`（review P3-3，浏览器 JS 不可读，诊断面为服务端/压测侧；补录须走契约面）。

## Out of Scope

- 不修六个后端分片的残余测试 / harness / `docs/quality/SHARD_RED_LIST.md`（P2 占用）；`python_exec` 接口与前端（P3）；色带/审批/atlas+workflow 前端（P4）；Pi 文件（P5）——`git diff --name-only` 与占用 glob 零交集已复核。
- 不做 pandas 3 / dateutil 4 / framer-motion 后续行为级升级验证（runtime 视觉面建议下一波真机核验：toast popLayout 异步 chunk、退出元素 inert 属性）。
- 不合并本 PR、不等本 PR 线上 CI（仓库纪律）。

---
字段核对清单（docs/dev/pr-body-template.md 自校验）：标题含 type/goal-id ✓；来源可追溯（任务书 + baseline sha + Dedup）✓；根因与证据含 file:line ✓；改动清单新增/修改文件齐全 ✓；验证命令可原样复跑含输出摘要与两遍一致 ✓；Review 意见与清偿（ACCEPT，P3 ×3 逐条有下落）✓；风险与回滚（兼容性 + revert 单提交）✓；Out of Scope 逐条含归属 ✓
