# PR: p1(GOAL-20261218-P1): 流水线适配单并发执行器 + 分诊自动化工作流与工具加固 + 头部验证落盘 + 派生文件对齐 + CHANGELOG 0.1.17

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书 `GOAL-20261218-P1-PIPELINE-SINGLE-RUNNER-TRIAGE-AUTOMATION`（P1 基础完善 · CI 流水线；12-17 波六目标 #2463–#2468 与 #2462/#2469/#2471 均已合并，本波为收尾与治理自动化）。合并顺序：**本 PR 先于其余 5 条并行波（P2–P6）**。
- Baseline：`origin/master @ fe917e0448215ec6ab0eb578fcb69e9ecb71db50`（2026-12-18T15:55Z，#2471；执行时实测，较任务书快照 `e0d31b89` 前移 2 个合并 #2469/#2471，已按协议重新核对事实：无开放 PR/issue；WP1 头部读取与 WP7 CHANGELOG 区间随之修正）。
- Dedup：与 P2–P6 兄弟目标零文件交集（验收含 `git diff --name-only origin/master...HEAD` 占用面核对，见下）；#2469/#2471 已合并不再是 open PR，其遗留文件只读引用、不改动。

## 根因与证据（Problem Evidence）

1. **单并发执行器下流水线墙钟 37.6h / 作业耗时 177min**：run 49574512258（`314a441f`，12-15 开始 12-17 结束）29 个 job 条目中 8 个轻量只读闸各仅 0.2–3.4 分钟，却各自重复一次检出与安装（`.github/workflows/production.yml` 改动前 L98/L114/L246/L528/L732/L1176/L1205/L1241 八个独立 job）。
2. **头部验证排队不可见**：`docs/quality/MASTER_CI_STATUS.md` 上一条记录停在 12-18T01:34Z（`b828b3f9`）；本波实测头部 Pipeline run 50331978664 入队 57 分钟 0 个 job 物化、1h44m 时 21 个 job 全部 queued，而同提交 contract run 50331978771 已独立跑完 **success**——容量问题而非代码问题（第 2 次读取记录已落盘）。
3. **分诊工具一次接口错误即整体中止**：`scripts/ci_queue_triage.py` 旧版 `_gh_text` 首错即抛、无重试——12-18 夜 4 次分诊 3 次因 GitHub TLS handshake timeout 中止；`gh run cancel` 对卡排队 run 不落地（12-17 夜 7 条需 force-cancel 补刀，运维记录见 `docs/quality/MASTER_CI_STATUS.md` 12-17 节）。
4. **派生文件漂移在 master 现形**：run 50329322021 的 Backend Tests(2) 失败含 `tests/quality/test_quality_manifest_gate.py::test_committed_manifest_is_current`（QUALITY_MANIFEST.md 过期）；本波 `refresh_derived_artifacts.py --check` 实测 6 项漂移（含 12-17 后上游 3 个 lock pin 窗口内前移）。

## 改动清单（Architecture & Files）

### WP2 流水线作业合并（`.github/workflows/production.yml`，唯一结构性改动）

**合并前后对照**（8 轻量闸 → 3 job，判定命令逐字不变）：

| 合并后 job（key 保留 ✓/新建） | 吸收闸门 | 安装面变化 | timeout | release 语义 |
|---|---|---|---|---|
| `config-gates`（新建） | Validate Compose Configuration + Deploy Transport Config Gate | 零安装组共享 1 次检出 | 25 | 阻塞（原两闸均在 needs） |
| `lint`（key/显示名不变） | Code Quality Check + Security Scan + Dependency CVE Audit | 共享 pnpm/Node/Python setup 与 frontend install；bandit/audit 工具安装 | 45 | lint+bandit 阻塞；审计三步 `continue-on-error` 维持 non-blocking |
| `perf-budget-gate`（key/显示名不变） | GIS Manifest Strict Gate + Performance Budget Gate + DB Migration Gate (PostGIS) | 共享 1 次全量安装（dev-req+httpx+coverage+psycopg2-binary+zarr）+ PostGIS service 迁入 | 45 | perf+db 阻塞；gis 两步 `continue-on-error` 维持非阻塞 |

- `release-gate` needs **12→9**：`[lint, config-gates, test-backend-gate, test-frontend, test-perf, cartography-smoke, real-services-smoke, contract-gate, perf-budget-gate]`；任何一个被合并的阻塞闸失败 → 承载 job 红 → release-gate 跳过 → build/deploy 不启动（与原逐闸等价；gis 与 dependency-audit 原本就不在 needs，靠步骤级 continue-on-error 维持同一非阻塞语义）。
- 预计节省/run：job 条目 29→24、检出 8→3、setup-python 8→3、全量安装 3→1（省 2 次全量 pip install）；单并发执行器上少 5 个排队槽位。
- 六个后端分片、前端测试、契约门、制图闭环、真实服务冒烟保持独立；`contract.yml` 无结构改动（单 job × py3.12/3.13，无法在不丢 3.13 覆盖前提下再并）。
- **需仓库设置侧一次性同步**（本 PR 不可达）：required-check 名单移除消失的上下文名（Validate Compose Configuration / Deploy Transport Config Gate / Security Scan / GIS Manifest Strict Gate / DB Migration Gate (PostGIS)），新增 `Config Gates (Compose + Transport)`；`Code Quality Check` 与 `Performance Budget Gate` 名不变。

### WP3/WP4 分诊工具加固 + 自动化工作流

- `scripts/ci_queue_triage.py`：gh 读接口有界重试（`_gh_with_retry`，指数退避 1s/2s/4s/8s，至多 5 次，仅瞬时类失败；4xx 语义错误不重试；坏 JSON 重试后收敛进 TriageError 退出码契约）；`cancel_with_landing_check`——`--apply` 每条取消后落地复核（10s×2），未落地自动回退 `POST /repos/{owner}/{repo}/actions/runs/{id}/force-cancel`（仅建议清单内运行，循环结构性保证）；新增 `--rules R1,R2,R3`（逗号分隔/多次出现/缺省全开）；**R2/R3 在途部署保护**：命中且含进行中（未 completed）作业的运行守卫保留并告警，R1 无守卫；40 位哈希校验与头部守卫原样保留。
- 新增 `.github/workflows/ci-queue-triage.yml`（三触发面分级）：
  - **push(master)**：自动执行且只应用 R1 + `--apply`（已合并/已关闭 PR 分支遗留运行，无部署风险）；
  - **workflow_dispatch**：`rules` 输入可选 R1/R2/R3，取消必须显式输入 `APPLY` 确认（同 production.yml rollback_confirm 人工确认模式）；
  - **schedule（每日 03:23 UTC）**：只读，job 无 `actions:write` 结构上不可取消，建议清单写入 `$GITHUB_STEP_SUMMARY`。
  - 治理合规：顶层 `permissions: contents: read`；两 job 均有 `timeout-minutes: 15`；顶层 `concurrency.cancel-in-progress` 仅 `pull_request` 为真；取消 job 显式声明 `actions: write`。
- `tests/test_ci_queue_triage.py`：18→41 个用例，新增三类任务书要求用例——①瞬时失败重试后成功 / 重试耗尽整体中止且不取消任何运行 / 取消命令本身不重试；②常规取消未落地 → force-cancel 回退（单测 + `--apply` 端到端）；③`--rules` 子集与 R2/R3 在途守卫（含 R1 优先、守卫零探测 R1-only 模式）。

### 其余

- 新增：`.github/workflows/ci-queue-triage.yml`、`planning/GOAL-20261218-P1-PIPELINE-SINGLE-RUNNER-TRIAGE-AUTOMATION/{BASELINE,PLAN,DECISIONS,LEDGER,REVIEW,PR_BODY}.md`。
- 修改：`docs/quality/MASTER_CI_STATUS.md`（追加 12-18/19 波读取记录两轮，不改历史）、`docs/quality/README.md`（CI 节补自动化工作流与工具加固口径）、`.github/workflows/production.yml`、`scripts/ci_queue_triage.py`、`tests/test_ci_queue_triage.py`、三个耦合契约测试的最小适配（`test_deploy_migration_wiring.py`、`test_deploy_db_state.py`、`test_redis_entrypoint_runtime.py`——key 换合并承载 job，断言意图逐条保留并加严：alembic 步骤不得 continue-on-error）、派生文件 10 个（见 WP5）、`CHANGELOG.md`（新增 0.1.17 节）、`.goal-loop-ledger.md`（追加 19 行，0 删除）。

### WP5 派生文件对齐

- `refresh_derived_artifacts.py --check` 首测 6 项漂移 → 按工具口径刷新：quality 链（QUALITY_MANIFEST/quality-manifest.json/QUALITY_REPORT）、认证（DETERMINISM/RESOURCE_SAFETY→CANCELLATION_COVERAGE）、`docs/science/ALGORITHM_CATALOG.md`（274→276 算法，加性）、发布就绪快照重生成（verdict 维持 NOT-READY 的诚实口径）、账本 `--update`；`requirements.lock` 重编译——仅 3 个上游窗口内前移 pin（python-multipart 0.0.36→0.0.37、starlette 1.10.0→1.11.0、typer 0.29.4→0.29.5）；OpenAPI 快照闸 PASS（零改动、BREAKING 0）。

### WP7 CHANGELOG 0.1.17

`## [0.1.17] - 2026-12-18`：收录 `b828b3f90..origin/master` 全部合并提交——**`git log --merges --first-parent b828b3f90..origin/master | wc -l` = 9**，节内 PR 条目数 = **9**（12-17 波 6 条 + 公开 API 1 条 + 安全热修 2 条，按主题分组）。两数字相等。

### WP8 台账补账

`.goal-loop-ledger.md` 追加「补账 — 12-17 波」节：GOAL-20261217-P1…P6 六条完结记录（PR #2463/#2467/#2468/#2465/#2466/#2464，均 2026-12-18 merge）+ 1 行补账核验；`git diff` 19 insertions / **0 deletions**（纯追加，不改写任何既有行）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/test_ci_workflow_governance_contract.py tests/test_ci_release_gate_contract.py -q` → **15 passed**（含新 ci-queue-triage.yml 被治理测试全量扫描）
- `pytest tests/test_ci_queue_triage.py -q` → **46 passed**（原 18 + 新 28：重试 4、耗尽中止 1、取消不重试 1、回退单测 3 + CLI 端到端 2、--rules 4、守卫 7、R3 键含 event 对抗 1、瞬时分类 1、jq 形态钉住 1；含 review P0/P2 修复的回归）
- 耦合面回归：`pytest tests/test_deploy_migration_wiring.py tests/test_deploy_db_state.py tests/test_redis_entrypoint_runtime.py tests/test_ci_local_gate_contract.py tests/test_ci_locked_install_contract.py tests/test_ci_playwright_lane.py tests/test_ci_backend_coverage_aggregation.py tests/test_real_services_ci_wiring.py tests/test_ci_order_randomization_contract.py -q` → **109 passed**；其余引用 production.yml 的 9 个测试文件 → **107 passed**
- `python scripts/refresh_derived_artifacts.py --check` → 退出码 **0**；`python scripts/check_generated_staleness.py --check` → 退出码 **0**（提交树上复核）
- `ruff check app/ tests/ scripts/ main.py manage.py` → 退出码 **1**（头部既有唯一错误：`tests/unit/test_job_stale_heartbeat_fence.py:36 DTZ001`，#2469 引入、归并行 P3，越界不修——干净归属记录见 BASELINE.md WP6 表）
- WP6 其余：`check_dependency_consistency.py` → **0**；`corepack pnpm@10 install --frozen-lockfile --lockfile-only`（frontend）→ **0**（pnpm v10.34.9）；`python -m mypy` → **0**（Success: no issues in 41 source files）；`debt_ratchet.py check` → **1**（超额全部来自已合并 #2462/#2469 产品代码与 pi_* 巨型模块，归 P3/P6/#2462 面，逐项写明 BASELINE.md）
- `git diff --name-only origin/master...HEAD` → 25 个文件，**零 P2–P6 占用面**（frontend/e2e、quality-e2e.yml、#2469/#2470 文件、pi_*/model_runtime、PMTiles 元数据逐一核对）；`git diff --check origin/master...HEAD` → 通过
- 关键 Oracle 连续两遍一致：治理+发布门 15 passed ×2、triage 46 passed（review 修复前后各两遍）、两派生检查 0 ×2（曾遇 lockfile-freshness 子闸网络瞬断 exit 1，复跑即 0——该子闸含 uv 联网重编译，属已知瞬态）
- 纪律：全程本地串行、`--no-cov`、单命令 ≤10 分钟；未构建前端、未跑后端全量测试；不等线上 CI、无 `--watch`/后台监视。

## 分诊工作流只读触发摘要

GitHub 平台约束：`workflow_dispatch` 要求工作流文件已在**默认分支**（HTTP 404: workflow ci-queue-triage.yml not found on the default branch），PR 未合并前无法从 Actions 真实触发。已按等价口径本地复演两条触发面（与 CI 完全同命令、真实仓库只读 API 调用，2026-12-18T17:5xZ）：

- **dispatch 只读模式**（`python scripts/ci_queue_triage.py --rules R1,R2,R3`，退出码 0）：

  ```
  == CI 队列分诊：只读（加 --apply 才会取消） ==
  仓库 WindWang2/webgis-ai-agent ｜ 默认分支 master ｜ origin/master 头部 fe917e044821…
  活动运行（queued/pending/waiting/in_progress）共 2 条：
    [过期] run 50331933329  CI/CD Pipeline  pull_request  hotfix/restore-worldbank-boundary-ssrf-20261218@1feba25227eb…  创建 2026-12-18T15:55:09Z
           └ R1 分支 hotfix/restore-worldbank-boundary-ssrf-20261218 的 PR #2471 已合并
    [保留] run 50331978664  CI/CD Pipeline  push  master@fe917e044821…  创建 2026-12-18T15:55:23Z
  建议取消 1 条：gh run cancel 50331933329 --repo WindWang2/webgis-ai-agent
  ```

- **schedule 摘要路径**（`GITHUB_STEP_SUMMARY` 写入复演）：产出作业摘要表格（活动运行 2 条 / 建议取消 1 条 / R1 判定行），格式见 `ci-queue-triage.yml` schedule step。
- **合并后触发步骤**：Actions → CI Queue Triage → Run workflow（rules 默认 `R1,R2,R3`、apply_confirm 留空 = 只读）；建议合并后立即触发一次并把 job 日志摘要与上表比对。

## 头部验证记录摘要（WP1）

`docs/quality/MASTER_CI_STATUS.md` 新增 12-18/19 波两轮读取（追加式，不改历史）：第 1 次（16:52Z）Pipeline 50331978664 pending 0 job 物化、contract 50331978771 queued、quality-e2e 同变更 PR run 50331933322 success；第 2 次（17:39Z）contract **success**、Pipeline 21 job 全 queued（1h44m）、对照 run 50329322021 终局 failure（失败集含 ruff DTZ001、Backend Tests(2)–(6)、制图闭环，首批错误行逐条落盘并标注 P2/P3/P4 归属）。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（独立上下文，程序化逐块比对 + 180 项契约测试干净环境实跑 + 对抗推演）；结论：**ACCEPT-AFTER-FIXES**
- 计数：P0 ×1 / P1 ×1 / P2 ×3 / P3 ×6（逐条见 planning/.../REVIEW.md）
- 逐条清偿（全部在本波修复，含回归测试）：
  - `P0-1` ci-queue-triage.yml 三处 gh 调用缺 `GH_TOKEN`（runner 不注入凭据，上线即红）→ 三步补 `GH_TOKEN: ${{ github.token }}`（仓库先例 model-catalog-refresh.yml 同款），YAML 结构断言 + 治理测试复验
  - `P2-1` 在途守卫把 queued 也当「在途」→ 对工具主打场景失效 → jq 改 `select(.status == "in_progress")`（只有真正执行中的 job 构成进行中作业），新增 jq 形态钉住测试
  - `P2-2` R3 去重键缺 event 维度（PR run 与合并后 push run 共享 merge-commit SHA，会误杀头部 push run）→ 键改 `(workflow, head_sha, event)`，新增对抗测试（仅 PR run 按 R1 过期、头部 push run 保留）
  - `P2-3` 落地复核空状态误判已落地 / force-cancel 后不复核 / 空元组边界 → 空状态按未落地保守处理 + 取消后即时一查 + force-cancel 后再查（仍活动只告警不误报失败），新增空状态与 force 失败退出码测试
  - `P3-1..6` 重试口径 docstring 如实化、job 级 if 消除空转暴露面、timeout 注释措辞、jobs 查询 int 解析收敛进退出码契约、403+限流分类测试、`check_generated_staleness.py` 无 `--check` 旗标的措辞修正 → 全部随手清
- 未清偿项（非代码、有归属）：
  - `P1-1` **合并窗口 checklist（仓库设置侧，本 PR 不可达）**：分支保护 required-check 名单移除 6 个消失上下文名（Validate Compose Configuration、Deploy Transport Config Gate、Security Scan、GIS Manifest Strict Gate、DB Migration Gate (PostGIS)、Dependency CVE Audit (non-blocking)），加入 `Config Gates (Compose + Transport)`；不做则合并即死锁后续 PR
  - 分诊工作流的 Actions 真实 dispatch 触发需待本 PR 合并（GitHub 要求工作流在默认分支，详见上方只读触发摘要节）

## 风险与回滚（Compatibility & Rollback）

- 兼容性：无 schema/API/DB 变更；release DAG 语义等价（gis/audit 非阻塞靠步骤级 continue-on-error 显式维持）；`gis-manifest-gate` 失败的 run 级可见性由「run 红」变为「步骤红 + 注解」（合并 8→3 的必然结果，DECISIONS.md 已显式记录权衡）。
- 回滚开关：无 flag——revert 单 commit 即回滚（本 PR 各 WP 独立成 commit：`ff7035cd5` 仅流水线、`1712cddb2` 仅工具、`32a7ec31a` 仅工作流，可独立 revert）。
- 残余风险：①required-check 名单需仓库设置同步（合并后一次性动作，DECISIONS.md 附清单）；②push 触发的分诊 run 在队列堵塞时自身排队（+1 轻量 job 槽位，收益为自动清理前波遗留）；③lock 3 pin 前移进入生产安装面，由 contract 车道在线上验证。

## Out of Scope

- 不改 `.github/workflows/quality-e2e.yml` 与 `frontend/e2e/**`（P4）；不改 P2 的分片残余测试与产品修复面（含 platform_capabilities / quality_manifest_gate / chaos_v3 / python_exec sandbox 的红灯修复）；不改 #2469/#2471 引入的文件与安全测试（P3，含 ruff DTZ001 所在文件）；不改数据访问契约与 PMTiles 元数据（P5）；不改 vendor pin、`scripts/pi_*`、`model_runtime/**`、strict 工具清单（P6）。
- 不合并 PR；不等待线上 CI；debts 棘轮基线只减不增的红灯项全部归属并行面（见 BASELINE.md）。
