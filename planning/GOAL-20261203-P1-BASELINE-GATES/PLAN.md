# PLAN — P1 基线门禁收口与真相回填（基线 ca20baee6）

## WP1 manifest 严格门收口
1. 用仓库既有命令 `python -m app.lib.gis.execution_catalog_docs` 重生成 manifest，确认 `conformance.fatal == 0` 且 `--check` 零漂移（守卫：tests/unit/test_execution_catalog_docs_drift.py）。
2. 摘除 tests/ 全部 28 处 `GIS_MANIFEST_STRICT`（22 个 Pi 旅程文件的环境行 / stub_llm 子进程 env 条目 / composition、survey_sampling、cors_audit、memory_leaks / 注释与 docstring 改写），不改任何断言本体。依据只读审计报告逐文件处理。
3. 本地验证：conformance 13 用例 + 受影响旅程测试文件（按既有 vendor skip 规则）在无该环境变量下通过。
4. production.yml 新增 `gis-manifest-gate` job：lock 约束安装（contract 车道同款）→ conformance 测试（不设逃生）→ manifest fatal==0 断言（读 `conformance.fatal`）→ 依赖一致性脚本。contract.yml 安装步前加依赖一致性调用。

## WP2 xfail 台账与棘轮（实测 11 处/5 文件）
1. `scripts/xfail_ledger.py`：扫描 tests/ 下 `pytest.mark.xfail` / `pytest.xfail(`（AST 解析，取 strict/reason），生成 `docs/quality/XFAIL_LEDGER.md`（文件:行｜测试名｜strict｜reason｜归属）；`--check` 差异退出码 1。纯标准库。
2. 10 处非 P5 文件补齐/核对 reason 与 strict（台账机制按 pytest 语义缺省记 False；本仓政策：新标显式 strict=True，描述已知缺口的保留 strict=False 并写摘标条件）；`tests/unit/test_pi_native_surface.py` 只在台账标 P5。
3. `tests/test_xfail_ledger.py`：`--check` 退出码 0；台账条目数 == 实际扫描数。

## WP3 真相回填
1. 6 份 ADR `**Status:** Proposed` → `**Status:** 已实现（<日期> 经 PR 落地）`，状态行下补落地证据（BASELINE.md 表格已核）。
2. `renderer-parity-matrix.md:36-37` 按 mapspec_to_svg.py 实际行为修正；`技术方案说明书.md:177,185-188` 按 README（认证增强已落地、组织级多租户/配额已落地）修正；`gis-harness.md:204` 按「Pi 默认运行时 + fail-closed 503」修正。
3. CHANGELOG `## [0.1.5] - 2026-12-03`：159 条（154 PR + 5 特殊合并），主题分 8 组，组内 PR 号升序，节首统计；Unreleased-GOAL-20261130-05 段折叠（决策 D3）。

## WP4 依赖一致性守护
1. `scripts/check_dependency_consistency.py`：`check(requirements_lines, lock_lines) -> list[Issue]` 纯函数 + CLI（默认 requirements.txt vs requirements.lock）；packaging 落 dependency 树则用，否则纯标准库解析；不联网、不改 lock/requirements。
2. `tests/test_dependency_consistency.py`：tmp_path 一致/冲突样本 → 退出码 0/1，冲突输出含包名。
3. 真实文件运行结果只记 BASELINE/LEDGER（不进测试断言）。

## 收尾
验收清单逐条两遍 → 独立对抗 review subagent → REVIEW.md → PR_BODY.md（按 docs/dev/pr-body-template.md）→ rebase → push → gh pr create（不合并、不等 CI）。
