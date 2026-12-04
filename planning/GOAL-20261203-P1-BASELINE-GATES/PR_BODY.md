# PR: p1(planning/GOAL-20261203-P1-BASELINE-GATES): 基线门禁收口与真相回填（manifest 严格门 + xfail 台账 + ADR/文档回填 + CHANGELOG 0.1.5 + 依赖一致性守护）

## 来源（issue / 文档债 / 任务书）

- 目标来源：P1 goal 任务书（2026-12-03，基线门禁收口与真相回填，四工作包 WP1–WP4）。
- **合并顺序说明**：任务书要求声明「先 #2345 再本 PR」——**#2345（fix/master-ci-baseline-20261203）已于 2026-12-04 合入 master（d7c16abef）**，本分支直接基于其后继 `ca20baee6`，无残留顺序依赖。同理 #2343/#2344/#2346 均已合并，无开放 PR 需要排序。
- Baseline：`origin/master @ ca20baee6b044dba27d6ceec58fedb6db475be20`（2026-12-04 拉取实测）。任务书快照 `bf00e4a10` 已前移：按任务书预案「以实际内容为准」重验全部事实后执行（manifest 已 fatal=0、strict 逃生 3→28 处、xfail 33→11 处、ruff 已全绿），漂移明细见 [BASELINE.md](GOAL-20261203-P1-BASELINE-GATES/BASELINE.md)。
- Dedup：`gh pr list --state open` = 空（6 个既有 PR 全部合并）；开放 PR 占用冲突不存在。跨工作流边界维持：不改 requirements*/lock/pyproject、CONTEXT.md Workflow 条目（P4）、PI_UPSTREAM_COMPAT_MATRIX（P5）、test_pi_native_surface.py（P5，台账只标注）、RENDER_EXPORT_PARITY.md 与 raster_cartography_converter.py（P3）、旅程测试断言本体、共享 .goal-loop-ledger.md。详见 [DEDUP_MATRIX.md](GOAL-20261203-P1-BASELINE-GATES/DEDUP_MATRIX.md)。

## 根因与证据（Problem Evidence）

1. **strict 逃生面扩散**：`rg GIS_MANIFEST_STRICT tests/` 在实测基线上有 **28 处命中/25 文件**（22 个 Pi 旅程文件的 `_DRIVER_SOURCE`/env 行、stub_llm 与 composition 的 driver 子进程 env、survey/cors/memory-leaks 的启动降级、9 处过时注释）——manifest 根因已在 #2274 波修掉（platform.py 登记 planned 能力），但逃生口让「启动 strict 门 = 唯一真相」的承诺名存实亡。
2. **manifest 陈旧**：master 提交版 `execution-catalog.manifest.json`（#2316 生成）落后于 `ca20baee6` 的 registry（#2314 新增 12 个 tool 未入账，tool 669→681）；`conformance.fatal` 幸而为 0，但「重生成可复现零 fatal」未被 CI 直接断言。
3. **xfail 无台账**：tests/ 共 11 处 xfail（实测，任务书口径 33 已被 #2345 等清掉大半）无统一 strict/reason 台账；其中 h02 的 `test_python_twin_evaluates_case_expression` 标记已过时（底层缺口 #1726 项 2 已修，`mapspec_to_svg.py:412-425` 表达式求值在库）。
4. **文档失真三处 + ADR 状态滞后**：`renderer-parity-matrix.md:36-37` 称矢量 SVG 不含 chrome（实际 `app/lib/cartography/svg_marginalia` 全套整饰由 Python 孪生渲染）；`技术方案说明书.md` 称「不做组织/配额体系」「用户认证增强规划中」（实际 V8/V9、ADR-0139 已落地，README:316-321 为准）；`gis-harness.md:204` 仍写 `USE_NEW_AGENT=1` opt-in（`app/` 内 0 命中，Pi 为默认运行时、无 worker 时 fail-closed 503）；6 份已落地 ADR（0301/0305/0308/0309/0310/0311）Status 仍为 Proposed。
5. **CHANGELOG 断档**：0.1.4（2026-11-06）后 159 个合并提交未入账。
6. **依赖一致性无守护**：#2345 之前 requirements.txt 与 lock 曾漂移（pypdf）；#1512 bounds 闸只管约束本身，不管「约束 vs lock 钉版一致」。

## 改动清单（Architecture & Files）

- **WP1 manifest 严格门**：重生成 `docs/catalog/execution-catalog/` 四文件（`python -m app.lib.gis.execution_catalog_docs`，fatal=0、tool 681）；摘除 25 文件 28 处 `GIS_MANIFEST_STRICT`（env 行删除；9 处注释改写为「strict 门真跑（基线 fatal=0）」；survey 文件连带删孤儿 `import os`）；`.github/workflows/production.yml` 新增 `gis-manifest-gate` job（lock 约束安装 → conformance+ledger+consistency 测试 → manifest fatal==0 断言 heredoc）；断言与退出码不触碰任何旅程测试断言本体。runtime 产品代码里的降级开关与文案**保留**（`app/lib/gis/runtime_manifest.py`，超出本 PR 边界，见 DECISIONS D7）。
- **WP2 xfail 台账棘轮**：新增 `scripts/xfail_ledger.py`（纯标准库 AST 扫描 `pytest.mark.xfail`/`pytest.xfail`，生成 `docs/quality/XFAIL_LEDGER.md`（文件:行｜测试｜strict｜reason｜归属），`--check` 逐字节比对棘轮）；新增 `tests/test_xfail_ledger.py` 5 用例（一致/计数/拒绝未登记新增/strict+reason 齐备/P5 标注）；h02 两处 strict=False 补摘标条件、一处 stale xfail 摘除（台账 11→10，只减不增首例）。`tests/unit/test_pi_native_surface.py` 不改，台账标注 P5。
- **WP3 真相回填**：6 份 ADR `**Status:** Proposed` → `**Status:** 已实现（2026-12-03 状态回填）` + 落地证据行（提交 SHA + 承载 PR：#2281/#2288 集成线、#2292 集成线、#2300、#2301、#2303，全部 git --follow 实证）；修正 parity-matrix / 技术方案说明书 / gis-harness 三处（以代码与 README 为准，只改文档）；CHANGELOG 新增 `## [0.1.5] - 2026-12-03`：159 条 = 159 个 first-parent 合并提交（154 PR + 3 集成 + 2 同步），8 主题组、组内 PR 号升序、节首统计；Unreleased-GOAL-20261130-05 段折叠进 #2312 条目（DECISIONS D3）。
- **WP4 依赖一致性守护**：新增 `scripts/check_dependency_consistency.py`（**纯标准库**：contract 车道在 pip install 前调用，不能假设第三方包在场；`check(req_lines, lock_lines) -> list[Issue]` 纯函数 + CLI；PEP 503 规范化 + 简化 PEP 440 排序键 + `~=` 原生前缀）；新增 `tests/test_dependency_consistency.py` 5 用例（tmp_path 一致/冲突/缺钉版/CLI 契约/版本比较边界）；CI 接线 3 处真实调用：production.yml lint job（bounds 闸旁）+ production.yml gis-manifest-gate + contract.yml 安装步之前。不改 requirements*/lock/pyproject。
- **planning**：`planning/GOAL-20261203-P1-BASELINE-GATES/{BASELINE,PLAN,DECISIONS,DEDUP_MATRIX,LEDGER,REVIEW,PR_BODY}.md`。

## 验证命令与输出摘要（Test Evidence）

- `env -u GIS_MANIFEST_STRICT python -m pytest tests/unit/gis/test_capability_binding_conformance.py --no-cov -q` → **13 passed**（8.35s，第一遍）
- `rg -n "GIS_MANIFEST_STRICT" tests/` → **0 命中**（rc=1）
- `rg -o '"fatal":[0-9]+' docs/catalog/execution-catalog/execution-catalog.manifest.json` → **`"fatal":0`**；`python -m app.lib.gis.execution_catalog_docs --check` → rc=0；drift+conformance 16 passed
- `python scripts/xfail_ledger.py --check` → **rc=0（10 条一致）**；`tests/test_xfail_ledger.py` → 5 passed
- `rg -n "Status: Proposed" docs/adr/0301-*.md docs/adr/0305-*.md docs/adr/0308-*.md docs/adr/0309-*.md docs/adr/0310-*.md docs/adr/0311-*.md` → **0 命中**
- 旧措辞检索：`不含 chrome marginalia` / `不做组织/计费/配额体系` / `用户认证增强(权限模型与账号体系完善)` / `USE_NEW_AGENT=1|回退 ChatEngine`（docs/gis-harness.md、docs/PI_RUNTIME_CONTRACT.md、CONTEXT.md、技术方案说明书.md）→ **全部 0 命中**
- CHANGELOG：0.1.5 节 `- PR #` 条目 **159** = `git log --merges --first-parent origin/master --since=2026-11-07 --until=2026-12-04` **159**；核对 subagent 6/6 PASS（数量/完备性/24 标题逐字一致/组内升序/统计行 154+3+2）
- `python -m pytest tests/test_dependency_consistency.py --no-cov -q` → **5 passed**；`rg -c "check_dependency_consistency" .github/workflows/*` → production.yml ×2 + contract.yml ×1 = **3**
- `python scripts/check_dependency_consistency.py`（真实文件）→ **OK：54 个需求全部被钉版满足，rc=0**（只记 BASELINE，不进测试断言）
- `python -m ruff check app/ tests/ main.py manage.py` → **All checks passed（rc=0）**
- 新增/修改 pytest 子集（30 个测试文件，含 22 个旅程文件的 skip 路径）连续两遍：**53 passed, 22 skipped, 2 xfailed**（两遍一致，80–84s）
- `git diff --check origin/master...HEAD` → 通过
- **已知排除（既有本地环境失败，非本 PR 引入）**：`tests/survey_sampling/test_api_routes.py::test_frame_and_survey_flow_via_rest` 401——stash A/B 复现：master 原版同点同错（本地 Redis 16379 拒连 + 无 .env；CI 环境变量下亦然）；CI shard 6 覆盖该文件，以线上为准。
- **旅程本体未在本地运行**：22 个 Pi 旅程文件受 heavy/node/PI_JOURNEY_E2E/vendor 门控按既有 skip 规则跳过（只读审计确认 skip 条件与本次摘除的 env 无关）；py_compile 25 文件 + pytest --co 保证导入面完整，旅程 strict 启动以线上 CI 为准。
- 纪律：本地串行、`--no-cov`、未等线上 CI。

## Review 意见与清偿（Independent Review）

- Reviewer：独立对抗 review subagent（只读，独立于实现者）；另配 CHANGELOG 机械核对 subagent（6/6 PASS）与 GIS_MANIFEST_STRICT 摘除安全审计 subagent（28 处逐文件分类 + 风险标注）。
- 计数：P0 ×1 / P1 ×0 / P2 ×1 / P3 ×8 → **全部清偿**（ACCEPT-AFTER-FIXES，终态）
- 关键清偿：
  - `P0-1 .gitignore /scripts/* 拦截新脚本`（推送后 5 处 CI 接线与 2 个新测试必红）→ `git add -f` force-add（同目录 85 脚本先例），`git ls-files` 验证；
  - `P2-1 xfail 扫描器裸装饰器/别名漏报` → 扫描器补裸 Attribute 匹配 + 2 个回归测试 + docstring 披露边界；
  - P3×8：断言优先级拆分、strict 政策口径与机制分离、脚本 docstring 范围收窄 + argv 守卫、`==2.*` 通配钉版前缀比较、qualname 局限披露、CHANGELOG 统计行 UTC 注记、REVIEW/PR_BODY 一并入库、gate 注释与 D7 措辞对齐。
- 逐条清偿明细：见 [REVIEW.md](GOAL-20261203-P1-BASELINE-GATES/REVIEW.md) 清偿表
- 未清偿项：无

## 风险与回滚（Compatibility & Rollback）

- 兼容性：无 schema/API/DB 变更；CI 新增 job 与 3 处脚本调用均为 additive；测试侧摘除的是「降级逃生」而非断言，语义上让断言更严（strict 门已在基线全绿）。
- 回滚开关：无新 env/flag。回滚 = revert 本 PR 单 commit；manifest 生成与 conformance/依赖闸均为独立脚本，可单独禁用（从 workflow 删步骤）。
- 残余风险（如实披露）：① 旅程测试的 strict 启动行为本地未跑（vendor 门控），首次线上 CI 若暴露旅程 VERDICT fail，修复面在旅程断言外的启动链路（g26/g37 历史上曾有 fatal 漂移，审计已点名）；② `check_dependency_consistency` 的简化 PEP 440 比较器只覆盖 lock 实际形态（带 local 段/复杂 epoch 的版本按保守解析），误报方向是「多报」而非「漏报」，fail-safe；③ survey 401 为既有本地环境失败，线上为准。

## Out of Scope

- `app/lib/gis/runtime_manifest.py` 的降级开关移除与文案清理（D7，后续单独决策）；
- `tests/unit/test_pi_native_surface.py` 的 xfail 治理（P5）；`docs/PI_UPSTREAM_COMPAT_MATRIX.md`（P5）；`CONTEXT.md` Workflow 条目（P4）；`RENDER_EXPORT_PARITY.md`/`raster_cartography_converter.py`（P3）；
- docs/adr 里非目标 6 份的 `Status: Proposed`（0206/0215/0197/0201 四份历史 ADR 未在任务书范围）；
- PR 不合并、不等线上 CI。
