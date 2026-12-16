# PLAN — GOAL-20261215-P1-GATE-BASELINE-DEPENDENCY-WAVE

- 基线 `origin/master @ 314a441fa`；worktree `../wt-20261215-p1`；九个工作包，单改动-单验证-记账循环；不等待线上 CI；构建节流（typecheck/lint/test:ci/build 各至多 1 次、仅在收尾）。

## 执行序（实际执行与计划一致，除 WP2/WP5 的发现驱动扩展）

1. **环境**：worktree + `uv pip install -r requirements-dev.txt -c requirements.lock`（复用主 checkout `.venv`，pypdf 7.2.0→7.3.1）+ `corepack pnpm@10 install --frozen-lockfile`（50.3s）。
2. **开局三读**：master 前移核对（无前移）、三条工作流头部状态（如实记录 pending/queued，不等待）、上一波 `GOAL-20261214-P1` 的 PR_BODY/BASELINE 移交项（REPO NameError、P3-3 429 可观测、lockfile-freshness、工作流排队）；两个只读 subagent：工作流门禁命令清单、framer-motion 15 破坏性变更对照。
3. **WP1 门禁等价实测**：按 production.yml / contract.yml 步骤逐项跑等价命令 → `BASELINE.md` 实测表（20 行）。红灯进入对应 WP。
4. **WP4**（最小修复先行）：`test_model_catalog_drift_check.py:153` `REPO`→`REPO_ROOT`；7 passed。
5. **WP2 依赖波收口**：consistency ✓；Lockfile Freshness 等价命令（mktemp + `uvx uv@0.13.1` + `--python-version 3.12`）红 → 恢复 pandas<3.0 / dateutil<3（requirements.txt + pyproject 同步，均为 #1512 既有结论）→ 重编译 lock（7 项 patch/minor 前移）→ freshness/bounds/consistency 三绿。
6. **WP7 棘轮收敛**：debt_ratchet 6 组违规逐项清偿（真实断言、any 具名化、god module 拆分）→ exit 0。
7. **WP6 429 可观测**：中间件结构化头（桶面别）+ 结构化日志字段 + 1 条中间件测试；OpenAPI 零漂移复验。
8. **WP5 派生文件对齐**：`refresh_derived_artifacts.py --check` → 4 项漂移按工具打印命令本地镜像刷新（串行遵 DECLARED_ORDER）→ `--update` → 终态 exit 0；附带修复 `gen_frontend_behavior.py` 扫描上限缺陷。
9. **WP8 CHANGELOG 0.1.15**（9 条）+ 0.1.14 补记（6 条）。
10. **WP9 台账补账**：`.goal-loop-ledger.md` 追加 5 完结行 + 1 核验行（只追加）。
11. **WP3 前端核验**：typecheck → lint → test:ci --maxWorkers=2 → build（各 1 次，仅收尾）。
12. **收尾**：ruff 全量终验 + 验收清单逐条复核 + 新改 pytest 子集两遍 + 独立对抗 review（第 3 个只读 subagent）+ rebase + push + PR（不合并）。

## 明确不做

- 不动 P2（分片残余/harness/红灯清单）、P3（python_exec）、P4（色带/审批/atlas+workflow 前端）、P5（Pi 文件）占用面。
- 不做后端全量测试、不跑六个分片、不合并 PR、不等待线上 CI。
- 不升级依赖大版本（pandas 3 / dateutil 4 仍属显式升级评审事项，本波只把闸关回政策口径）。
