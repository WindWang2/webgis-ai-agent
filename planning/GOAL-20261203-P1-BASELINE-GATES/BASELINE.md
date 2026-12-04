# BASELINE — P1 基线门禁收口与真相回填

- 实测基线：origin/master `ca20baee6`（2026-12-04 拉取；**任务书的 `bf00e4a10` 已前移**）
- 任务书 2026-12-03 事实全部按新基线重验，漂移项见下。

## 基线前移带来的事实修正（重要）

| 任务书事实（@bf00e4a10） | 实测（@ca20baee6） | 影响 |
| --- | --- | --- |
| 开放 PR 6 个（#2314/#2316/#2318/#2343/#2344/#2345） | **开放 PR = 0**，#2314/#2316/#2318/#2343/#2344/#2345/**#2346** 全部已合并 | 文件占用边界中「#2343/#2344/#2345 占用」条款失效；#2345 已修 ruff → `ruff check` 直接全绿（实测 rc=0），PR body 无需失败清单 |
| manifest fatal 28（生成于 11-28） | **fatal = 0**（#2316 于 12-02 重生成，`conformance.fatal=0`，warning=312，counts: capability 215 / algorithm 273 / tool 669 / recipe 166） | WP1 的重生成变为「验证可复现 fatal=0」而非「修复 28」 |
| conformance 测试依赖 11-29 根因修复 | 不设 `GIS_MANIFEST_STRICT` 时 **13 passed**（实测 11.67s） | 根因修复（platform.py 登记 planned 能力）已生效 |
| GIS_MANIFEST_STRICT 逃生 3 处/3 文件 | **28 处命中 / 25 文件**（后续旅程测试合并扩散：22 个 Pi 旅程 + stub_llm×2 + composition×2 + survey_sampling×2 + cors_audit + memory_leaks） | 摘除面扩大，验收标准不变（rg 0 命中） |
| xfail 33 处/10 文件 | **11 处/5 文件**（#2345 等合并已清掉大部分）：cartography/test_h02×3、evaluation/test_corpus_registry_gates×5、evaluation/test_corpus_schema_pins×1、test_export_semantic_corpus×1、unit/test_pi_native_surface×1（P5 管） | 台账规模缩小；不改 test_pi_native_surface.py（只在台账标注 P5） |
| CHANGELOG 最新 0.1.4（11-06），行 2 即 0.1.4 | 行 2–4 出现 `## [Unreleased] - GOAL-20261130-05` 段（ADR-0313 有界批次）+ 0.1.4 | 0.1.5 落盘时 Unreleased 段折叠进对应主题条目（决策 D3） |
| 合并窗口提交数（未给出） | **159**（154 条 `Merge pull request #N` + 3 条主题含 #2292/#2293/#2294 + 2 条 pr-2290/pr-2291 内部同步合并） | CHANGELOG 0.1.5 条目数 = 159 |
| 文档冲突 2 处 | 两处均在：`renderer-parity-matrix.md:36-37`（称矢量 SVG 不含 chrome）、`技术方案说明书.md:177,185-188`（不做多租户 / 用户认证增强规划中 vs README ✅） | 按代码与 README 修正 |
| Pi 过时表述（若存在） | `docs/gis-harness.md:204` 仍写 `USE_NEW_AGENT=1` 时走 Pi（app/ 内该变量 0 命中，Pi 为默认路径、无 worker 时 fail-closed 503）；`docs/PI_RUNTIME_CONTRACT.md:110` 的 `fallback` 是 ADR-0286 三态披露的合法取值（保留）；CONTEXT.md 的 fallback 均为 recipe/lock 语义（非运行时模式，不动） | 只修 gis-harness.md:204 一处 |

## manifest 生成与守卫（实测）

- 生成命令（仓库既有，不发明）：`python -m app.lib.gis.execution_catalog_docs`（写入 docs/catalog/execution-catalog/ 六件套）；`--check` 为零漂移断言；守卫测试 `tests/unit/test_execution_catalog_docs_drift.py`（其中 `test_execution_catalog_manifest_shape` 断言 `conformance.fatal == 0`）。
- 启动严格门：`app/lib/gis/runtime_manifest.py` `validate_runtime_manifest_strict`（fatal → RuntimeError，`GIS_MANIFEST_STRICT=0` 降级）。

## 轻量 CI job 可行性探测（实测）

- 仅装 `pytest pydantic pyyaml requests` 的干净 venv 跑 conformance：**失败** —— `ModuleNotFoundError: No module named 'sqlalchemy'`（`app/models/db_model.py` import 链）。
- 结论：新守门 job 采用 contract 车道同款 `-c requirements.lock -r requirements-dev.txt` 安装（任务书括注「只装三件」与「运行 conformance 测试」矛盾，按证据从重），见 DECISIONS D2。

## CI 现状（production.yml / contract.yml）

- production.yml `lint` job 已有 gate 序列：Debt Ratchet / Dependency Bounds (#1512) / Import Boundary / Skills Lock / ADS Source Registry（后者即「pydantic==2.13.5 pyyaml==6.0.3 requests==2.34.2」轻量安装步）。
- test-backend：6 shard 矩阵，安装 `pip install -c requirements.lock -r requirements-dev.txt httpx coverage==7.17.1`。
- contract.yml：矩阵 3.12/3.13，`pip install -c requirements.lock -r requirements-dev.txt -r requirements.txt schemathesis httpx`。

## ADR 落地证据（git 实测，Status 行格式为 `**Status:** Proposed`）

| ADR | 落地提交（--follow 首证） | 经 PR 合入 |
| --- | --- | --- |
| 0301 pi-v161-native-gis-host | 4b89338fa（vendor/pi v1.6.1 submodule 恢复，ADR-0301）等 | 集成线 #2281（codex/pr-integration-preview）→ #2288 |
| 0305 pi-v160-migration | 345052f00 / 9cdad78b1 / 101c22e14 | 同上集成线 #2281 → #2288 |
| 0308 pi-continuation-checkpoint-harness | 95c8ab969 + b9e819c8c（R1 收尾） | **#2301**（goal-pi-evidence-continuity-20261129） |
| 0309 moving-object-trajectory-events | 5407386c4（02 线 ADR+测试矩阵；曾编号 0306，改号见文内沿革） | 集成线 **#2292**（9c6de7ff6，codex/integrate-prs-2290-2294） |
| 0310 temporal-network-accessibility | 454f8ccb7（WP5-WP6 + ADR） | **#2300**（goal-temporal-network-accessibility） |
| 0311 spatial-query-views | 675fbb4ec（ADR+台账） | **#2303**（goal-spatial-query-views-20261129） |

## xfail 11 处明细（WP2 输入）

- `tests/cartography/test_h02_issue_regression_contracts.py:13,27,67` — reason 已带（#1726 item 2 / #1713 item 1 ×2），strict 待逐个核。
- `tests/unit/evaluation/test_corpus_registry_gates.py:125,138,150,171,197` — strict=True，reason 在续行待核。
- `tests/unit/evaluation/test_corpus_schema_pins.py:168` — strict=True。
- `tests/unit/test_export_semantic_corpus.py:416` — reason=publication renderer landing in F14 WP2, strict=True。
- `tests/unit/test_pi_native_surface.py:309` — strict=True（**P5 管辖，不改文件**，台账标 P5）。

## ruff / 环境基线

- `ruff check app/ tests/ main.py manage.py` @ca20baee6：**All checks passed（rc=0）**。
- pytest：仓库 venv pytest 9.2.0；worktree 无 .env（conformance/台账测试不依赖环境键，实测通过）。
