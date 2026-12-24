# Quality Platform（ADR-0245）

跨子系统的质量基础设施：生成式清单、契约漂移闸、场景语料、混沌与认证。
`QUALITY_MANIFEST.md` / `quality-manifest.json` / `CONTRACT_DRIFT_REPORT.*` /
`QUALITY_REPORT.*` 为生成物；`certifications/` 下的表同样由脚本再生。

## 组成（全部已落地）

| 部分 | 入口 | 闸 |
|---|---|---|
| Quality Manifest（W1） | `scripts/gen_quality_manifest.py` | 字节一致 + 指纹稳定 + findings 词表 |
| 描述符富化闸（ADR-0103/W1） | `scripts/check_tool_descriptor_coverage.py` | 基线棘轮，回退即红 |
| Scenario DSL 与语料（W2/3） | `app/evaluation/case.py`（新字段）+ `app/evaluation/quality_corpus.py` | 语料规模/确定性/全量 replay |
| Contract Drift（W4） | `scripts/gen_drift_report.py` | BLOCKER/MAJOR 清零 |
| Trace 完整性（W5） | `scripts/gen_trace_certification.py` | 行为认证 + 表字节一致 |
| 结构化观测（W6） | `app/lib/observability/` | 词表锁 + 脱敏 + 有界 digest |
| Chaos / 故障注入（W7/8） | `tests/fixtures/chaos.py` | fault 注册表 + 生产零引用扫描 |
| Cancellation / Resource（W9/10） | `scripts/gen_resource_certification.py` | 行为认证 + 表字节一致 |
| 结构性能闸（W11） | `tests/quality/test_structural_perf_gates.py` | fail-closed 基线（STRUCTURAL_UPDATE_BASELINES=1 刷新） |
| Determinism（W12） | `scripts/gen_determinism_certification.py` | 双跑红线 + 声明自洽 |
| 科学/制图回归（W13/14） | `tests/quality/test_scientific_regression.py`、`test_cartographic_regression.py` | 输入对抗 + 语义认证（xfail=已知缺口） |
| 安全回归（W15） | `scripts/gen_security_manifest.py` + `tests/quality/test_security_regression.py` | control→test 清单闸（无孤儿行） |
| API 兼容（W16） | `tests/quality/test_api_compatibility.py` | 快照 + breaking 分类（API_SNAPSHOT_UPDATE=1 刷新） |
| Flaky/夹具（W17/18） | `tests/fixtures/gis_samples.py` | 确定性/小/可检出坏样本 |
| 本地 runner（W19） | `scripts/quality`（`quick/backend/frontend/science/cartography/data/security/quality/perf/full`） | JSON+MD 报告 → `.agent-work/quality-v2/runner-report.*`（gitignored；该目录其余为已入库审计文档） |
| 质量报告（W20） | `scripts/gen_quality_report.py` | 聚合投影，字节一致 |

### 一键刷新（合并前必跑）

上述生成物 + 契约快照（openapi / 字段契约 / realtime）+ api-docs + scope
矩阵（含 #1417 auth flags pytest 半面）+ catalog/science 文档 + 生成物账本
+ 门禁等价命令（Mypy allowlist 棘轮 / Lockfile 新鲜度），全部由一条命令按
依赖顺序再生成 / 复核：

```bash
python scripts/refresh_derived_artifacts.py          # 再生成全部过期派生文件
python scripts/refresh_derived_artifacts.py --check  # 只检查漂移（零写入）
python scripts/refresh_derived_artifacts.py --lock   # 只重编译 requirements.lock（CI 等价复核收尾）
```

- OpenAPI 字节一致快照是**显式闸**：工具只检查；漂移时打印
  `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py`
  由人决定刷新。
- Mypy allowlist 棘轮步 = production.yml 等价命令 `python -m mypy`；钉版
  依赖清单（mypy==2.3.1 + sqlalchemy<2.1 + aiohttp/pydantic/fastapi/httpx/
  PyJWT 钉版）见 workflow 注释，本工具不代装。
- Lockfile 新鲜度步 = production.yml 等价命令；refresh 面显式
  `--python-version 3.12` 且先删旧 lock（uv 对已存在目标复用旧钉版的
  #1734 坑）。**无参 refresh 会顺带重编译 requirements.lock**——时间耦合
  闸（上游 PyPI 发版即红是设计语义）意味着无关 PR 也会吸收当时窗口内的
  版本上移；只想验证不想重编译用 `--check`，只想对齐 lock 用 `--lock`。
- 账本（DECLARED）生成物按输入指纹只重生 stale 条目——无变化不落盘，
  避免本机运行时态（如 CAPABILITY_CATALOG 的 modelops 注册面）污染提交面。
- `import app.main` 的步骤需要 `JWT_SECRET_KEY`（缺省按 CI contract lane）。

跨波集成：`tests/quality/test_system_scenarios.py`（全链
plan→tools→MapSpec→verify→trace 认证）。

## CI 不可用时的本地完整验证流程（12-23 P1）

CI 队列不可用时，发布级验证可以完全在本地自证。backend 车道支持与
production.yml 六分片同口径的显式分片模式（`--backend-sharded`，默认关闭时行为不变）：

```bash
# ① 快反馈闸（质量红线 + 漂移 + 生成物一致性）
python scripts/quality_runner.py quick

# ② 单独跑分片 backend 全量（六片串行，片内 pytest -n 2 --dist loadfile；
#    单片帽 90 分钟；每片 record，六片全绿后 combine 并套用 75% 覆盖率下限）
python scripts/quality_runner.py backend --backend-sharded

# ③ 发布级完整验证：同一份 runner 报告同时包含 quick 与 backend 证据。
#    接在 ①/② 之后可加 --backend-resume 核验并复用未变化的分片工件，避免重跑。
python scripts/quality_runner.py quick,backend --backend-sharded --backend-resume

# ④ 本地就绪度判定（READY 需 quick 与 backend 均 pass）。
#    非 check 模式会改写 docs/integration/RELEASE_READINESS.{json,md}；
#    入库快照保持 NOT-READY，取证后按需 git checkout 还原。
python scripts/gen_release_readiness.py \
  --runner-report .agent-work/quality-v2/runner-report.json
```

② 与 ③ 是两种使用方式：只需要 backend 证据时用 ②；需要发布级判定（同时要求 `quick`
与 `backend` 证据）时用 ③ 一次生成两车道报告，不要在已有有效分片工件时不加 `--backend-resume`
重复全量。分片工件位于 `.agent-work/quality-v2/backend-shards/backend-coverage-<N>/`（原始
`.coverage`、`coverage-manifest.json`、每片 `coverage.xml`），每片 JUnit 为
`.agent-work/quality-v2/junit-shard-<N>.xml`。车道判定 fail-closed：缺片、重复片、
单片失败/超时、JUnit 工件缺失、覆盖率门未运行或低于 75%，任一命中即失败。

中断恢复使用 `--backend-resume`：复用前重新生成并核验分片清单，检查 manifest 身份/结果、
`.coverage` SHA-256、JUnit 计数，以及保守全局输入指纹。指纹遍历当前仓库全部相关文件（含未跟踪
源码），仅排除运行时缓存、依赖安装目录、构建产物与非输入型本地证据工件；任一输入新增、删除或编辑
都会使所有旧片重跑。本轮启动、每片启动与每片结束的指纹必须一致，否则该片失败并拒绝混入
PASS 报告。`--backend-rerun-shards 3,4` 可在恢复模式下强制重跑指定片。分片子进程在
未显式设置时固定 `PYTHONHASHSEED=0`（显式数值 seed 原样保留），避免同树不同 hash seed
被误复用。状态文件 `.agent-work/quality-v2/backend-shard-state.json` 与 combine 的严格
artifacts 集合分离。
环境使用 Python 3.12（与 lock 编译口径一致）；若锁内 torch wheel 触发
`elf_machine_rela_relative` loader 断言，按 12-19 波结论在 venv 侧改装
`torch==2.16.0+cu132`，仓库依赖文件零改动。

## CI 队列分诊（过期运行清理，12-17）

账号级自托管执行器实际并发约 1：合并多个 PR 后，已合并/已关闭分支的运行、
被新提交取代的 master 运行、同工作流同提交的重复运行会占住队列，头部的
验证排不上队。工作流并发组只会取消 pull_request 运行（治理契约
`tests/test_ci_workflow_governance_contract.py` 锁定：master push 与 schedule
不受 cancel-in-progress 影响），所以过期运行只能靠人工/工具分诊清理。
**先分诊、再等结果**——合并一波 PR 后先跑一次，再盯头部运行的结论：

```bash
python scripts/ci_queue_triage.py             # 只读：打印过期运行建议清单
python scripts/ci_queue_triage.py --json      # 机器可读（stale_ids 等）
python scripts/ci_queue_triage.py --apply     # 确认清单后执行取消（只取消清单内运行）
pytest tests/test_ci_queue_triage.py -q       # 分诊规则回归（固定夹具，不触网）
```

三条过期规则：R1 运行所属 PR 分支的最新 PR 已合并/关闭；R2 默认分支上的
运行提交不是当前 origin 头部（schedule 运行 head_branch 恒为默认分支，只能
按 SHA 判新度）；R3 同工作流同提交的重复运行只保留最早一条。提交比较一律
完整 40 位哈希（短哈希拒绝比较并保留）。头部提交的运行至少保留一条（重复
时按 R3 留最早）；头部验证结论落盘见 `MASTER_CI_STATUS.md`。

**自动化工作流（12-18 接入，12-20 扩权，`.github/workflows/ci-queue-triage.yml`）**：分诊已接入
三种触发面，权限与确认分级——push 到 master 自动跑 `--rules R1,R3 --r3-events push`
并 `--apply`（R1 已合并/已关闭 PR 分支的遗留运行 + R3 同工作流同提交同事件的重复
运行保留最早一条；R3 经 `--r3-events push` 限定事件域：dispatch 运行携带操作员
输入（两次 dispatch 输入可不同，如补发的回滚确认）、schedule 是新鲜 nightly，
无人值守自动「取消最新」会丢最新意图，故只对 push 事件去重）；
手动 `workflow_dispatch` 规则可选（`rules` 输入），取消必须显式输入 `APPLY` 确认
（同 production.yml 的 rollback_confirm 模式），且只读触发同样跑合并完整性守卫；
定时（每日 03:23 UTC）只读，job 无 `actions:write` 结构上不可取消，建议清单
+ **合并完整性守卫**（`scripts/check_merged_prs_on_master.py`，最近 7 天 merged PR
是否真正到达主干，丢失项让作业失败并在摘要列出——12-20 P1 WP6 接入，此前守卫
只在 push 时跑）写入作业摘要。R2（被新头部取代的 master 运行）保持人工确认：
与新 push 的头部判定存在竞态，12-18 的保守决策不变。工具侧同步加固：gh 读接口有界重试
（指数退避 ≤5 次，12-18 夜 4 次分诊 3 次 TLS 中止的根因）、`--apply` 取消后
落地复核 + force-cancel 自动回退（见下坑）、R2/R3 命中且含进行中作业的运行
守卫保留（在途部署保护，R1 不守卫）。规则子集用 `--rules R1,R2,R3`。

**已知运维坑（12-17 实测）**：`gh run cancel` 对「残留 queued job 卡死」的 run
可能被 API 接受但不落地（run 仍 queued，updatedAt 变化）——`--apply` 现已自动
回退 force-cancel；手工补刀用：

```bash
gh api -X POST repos/<owner>/<repo>/actions/runs/<run_id>/force-cancel
```

## CI/CD Pipeline 作业分层与排队（12-20 P1 口径）

**分层图**（`production.yml`，20 job；`needs` 边是唯一的真实先后约束）：

```
快门层（depth 0，同刻整批派发）
  Ruff Quick Check（~2min，仅 ruff 一个 pip 安装面）
  Independent Production Image Build（仅 PR）
  Cartography & Harness Closed-Loop Gate（redis service）
  Config Gates / lint / Backend Tests ×6 / Real Services Smoke（postgis+redis+迁移门）
  API Contract Gate / Performance Budget Gate / Performance Regression Gate / Frontend Tests
depth 1  Backend Tests 聚合 ←分片；nightly 三 job ←lint（快门）
depth 2  Release Gate（10 项 needs：原 9 项全保留 + ruff-quickcheck）
depth 3  Build Docker Image
depth 4  Deploy Preview(PR) / Deploy to Production(push)
```

12-20 实证（run 50377399420 / 50600881215）：同层 job 由调度器**同刻整批派发**
（16 个首批 job 的 startedAt 为同一秒），实际启动先后由 runner 分配动态决定
——**不要**用「调整 YAML 里 job 书写顺序」来控制执行优先级，那不是调度
语义；要控制先后只能加 `needs` 边（代价是真实串行）。

**排队治理与预计变化**（静态推算，尚无线上 run 可对照）：12-20 P1 后每条 run
少 1 个 PostGIS 拉起与 1 次全量安装（迁移门并入 Real Services Smoke，估 −3~5
分钟）、Ruff 与 lint 安装链解耦（快门作业被派发后 ~2min 出结论），同提交的
push 事件重复运行由分诊 R3 自动清理；跨提交取代（R2）仍走人工 dispatch 确认。

**执行器事实（12-21 续读，只读接口）**：上文沿用的「账号级自托管执行器并发≈1」
是前序波次的口径，12-21T10:00Z 的读数与之不符——仓库没有已注册的自托管
runner，历史 job 跑在 GitHub 托管 runner 上，头部 run 约 19 小时未被分配。
成因在账号/平台侧，workflow 文件不可达；读数与边界见 `MASTER_CI_STATUS.md`
12-20/21 波「执行器诊断」。另一个未被现有三条规则覆盖的形态：开放 PR 的
**旧提交**运行排在队首时，同分支新提交的运行只能 pending（PR 并发组的
cancel-in-progress 要等旧运行进入 in_progress 才触发）。

**必检名单现状与待办**（详见 `MASTER_CI_STATUS.md` 12-20/21 波节）：名单仍为
Backend Tests / Frontend Tests / Code Quality Check / Security Scan；`Security Scan`
上下文已随 #2472 作业合并消失（bandit 保留为 Code Quality Check 的阻塞步骤），
需管理员从名单移除，否则每个 PR 该必检永久等待；本起新增的可选上下文为
`Ruff Quick Check`（在 release-gate.needs 阻塞链上，不加名单亦安全）。

## 旅程车道（quality-e2e，ADR-0146）

journey E2E 三档车道的本地运行口径（lane 定义见
`.github/workflows/quality-e2e.yml`；旅程注册表与模式契约见
`frontend/e2e/README.md`）。

### 本地命令

```bash
cd frontend
# 冒烟档（mock，无后端，PR 快门）：
E2E_MODE=mock CI=1 pnpm exec playwright test --project=journeys --grep @smoke --workers=1
# full 档（mock，nightly 主套件；j61 双画布压力旅程按 ADR-0333 隔离单跑）。
# 本地取证/验收固定单 worker；CI 主套件为 runner 时长用 --workers=2。
E2E_MODE=mock CI=1 pnpm exec playwright test --project=journeys --grep-invert "journey-61" --workers=1
E2E_MODE=mock CI=1 pnpm exec playwright test e2e/journeys/j61-map-comparison.journey.ts --project=journeys --workers=1
pnpm run test:a11y
# real 档（真实后端栈，nightly）：先起依赖栈再跑，见下方前置依赖。
E2E_MODE=real REQUIRE_BROWSER=1 pnpm exec playwright test --project=journeys
```

### 前置依赖

- **mock / smoke / a11y**：无后端（`page.route` 应答全部产品 API）；需要
  chromium（`pnpm exec playwright install chromium`）与字体（CJK 渲染断言
  依赖 `fonts-noto-cjk`）。
- **real**：docker 栈（redis + postgis，见 quality-e2e.yml `journey-real`
  的 services 定义）、确定性 LLM stub（`frontend/e2e/tools/llm-stub.mjs`）、
  `manage.py create-admin` 预置 `E2E_USER/E2E_PASS`、PostGIS fabric fixture
  （`frontend/e2e/tools/seed-fabric-source.py`）、celery solo worker、
  `pnpm build` + `next start`。执行机无 docker 时 CI 的 `journey-real-gate`
  显式 skip 并在作业摘要写明 `not_run` 与原因（不是绿通过）。

### 判定口径

- **retries=0**（ADR-0146）：flaky 即红，不用重试掩盖；失败面漂移按
  「两态取证」定位（mock 与 real / 干净与负载两态对照），阈值分档必须
  显式常量 + 环境依据注释（如 `UPLOAD_DONE_TIMEOUT_MS`/`COG_JOB_TIMEOUT_MS`）。
- **两态取证**：real-only 旅程（如 g48）无 mock 双胞胎时，以同域后端回归网
  （如 `pytest -k georeferencing`）+ real 车道运行输出为准；mock 车道
  同 UI 路径通过只作为辅助证据，不得替代 real 结论。
- real 车道本地未跑（如开发机无 docker）时，PR 必须如实披露 `not_run`
  并给出上述替代证据链，不得以 mock 通过冒充 real 通过。

### 当前已知未运行项与边界（2026-12-22 口径）

- **real**：本机/执行机无 docker 时是 `not_run`，证据链为 `docker info`
  失败、workflow `journey-real-gate` 输出 `available=false`、作业摘要写明
  「Journeys real — not_run」与原因；workflow 不需要为无 docker 机器改动。
  12-22 本地全档实测机同样无 docker（`docker info` = command not found），
  real 档按 `not_run` 披露；j24 的 real 浏览器全链腿同口径。
- **j86**：注册为 `smoke: false` 的按需定向视觉冒烟，不属于 PR 冒烟快门；
  它不出现在 smoke 计数里不是跳过缺陷。
- **full**：主套件与 j61 隔离单跑是两段互补命令；本地验收固定单 worker，
  CI 主套件为控制时长可用 `--workers=2`，但 retries=0 与失败判定口径不变。
  12-22 起 registry 为 74 条（73 条 j 前缀 + real-only g48；`@smoke` 47 条）。
- **跨功能锚点**：j87/j88/j89 是 mock 档 `@smoke` 全链路旅程，分别覆盖
  对话到发布、代码到制图、调度到通知；j92/j93（通知订阅/投递健康）、
  j94（StoryMap 导览）、j95（Python 比对回放恢复，#2500 加固）同为
  mock 档 `@smoke`；它们不替代 real 车道结论。
- **固定 sleep 棘轮（12-22 收口）**：`frontend/e2e` 的
  `page.waitForTimeout` 清零（j24 重试退避改 UI 转闲信号、j61 静息窗改
  sceneSyncs 收敛轮询、j70 双击保护窗改用 ConfirmAction 的
  `data-confirm-guard-passed` DOM 信号）；`no-fixed-sleep-budget.json`
  基线降至 0/0，新增固定 sleep 即红；单元测试真实固定延时（非零 ms
  setTimeout、非假定时器文件）由 `unit-fixed-delay-budget.json` 棘轮锁定
  （2026-12-22 基线 83 处 / 41 文件，只减不增）。
- **负载敏感口径（12-22 波实测补充）**：全量 vitest / 冒烟档在多波并行
  高负载窗口存在「零共享模块 UI 交互测试」单点失败形态（12-20 P5 波
  三次全量各挂 1 个、隔离运行两环境全过）；判定按「干净窗口决定性读数
  + 隔离复跑」两态取证，本波全部读数附 loadavg 窗口标注。

## 原则

1. **派生优先**：registry 与测试套件是唯一事实源；本平台一切产物可再生，
   配 drift test。
2. **线索不是判决**：静态发现（未引用、缺声明）是复核线索；行为正确性
   由各 lane 的真测试保证。
3. **生产零开关**：故障注入只存在于测试进程（fixture 层），生产代码
   不含 quality 分支（chaos 注册表有结构扫描锁）。
4. **资源有界**：runner 车道串行、pytest timeout 兜底；语料 replay
   离线零 LLM。
5. **诚实披露**：认证表区分 runtime-populated / contract-only、TESTED /
   KNOWN-GAP，不为缺口伪造 passed。
