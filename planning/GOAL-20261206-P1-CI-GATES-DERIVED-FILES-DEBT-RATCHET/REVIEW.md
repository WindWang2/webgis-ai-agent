# REVIEW — GOAL-20261206-P1-CI-GATES-DERIVED-FILES-DEBT-RATCHET

- Reviewer：独立只读对抗 review subagent（与实现者分离；约束：只读——禁改文件/禁 checkout/禁网络；手段：diff 全量审读 + debt_ratchet measure/check 实测 + 抽样测试复跑 + master 逐点对照）。
- 审查范围：`git diff origin/master`（工作树全量）+ 4 个新增拆分模块 + planning 文档。
- 结论：**ACCEPT-AFTER-FIXES** —— P1 ×1 已修复并复验，P2 ×6 全部为已披露事项或流程性记录，P0 ×0，无未处理 P0/P1。

## 七维度核查结论（reviewer 实测）

1. **越界**：diff 对全部 P2/P3/P4/P5 禁区模式 grep **0 命中**；未跟踪新文件仅 4 个拆分模块 + planning 目录（均非禁区）。
2. **门禁**：`test_structural_perf_gates.py`、`test_security_regression.py`、`tests/unit/api_contract/`、`scripts/debt_ratchet.py` **零改动**；`test_ci_perf_coverage_contract.py` 改动为**加强**（子串断言 → 经 backend_test_shards 穷举发现的模块级断言 + 3 个 nightly-only 条目补披露理由；43 passed 实测）。
3. **派生快照**：openapi.json +116 行纯为 AtlasGridPreview* 增量（master 上 #2360 合入后快照未再生成的欠账）；`validate_security_manifest()` 实测 0 issues、指纹同步 —— 均为生成器投影性修复，非手改；消费方测试（api_compat 15 / foundation 60）实测通过。
4. **债务重锚**：`check` 实测各指标与新基线**逐一相等**（383/442/68/2184/8.55/10769/19）→ 基线=活体测量，非手调压低；五类收敛率与 D8 自洽，frontend any / except_silent / dict_str_any 的收敛动作抽查属实。
5. **拆分完整性**：4 组 re-export 均在并抽查可 import；mutation_registry 经 re-export 绑定不受影响；`project_mod.SessionLocal` 经 `_session_factory` 调用期解析保住 #565 monkeypatch 面；`test_spatial_stats_v3`（gwr_mod.MGWR_MAX_N 迁移语义等价）实测通过。
6. **账目**：CHANGELOG 0.1.8 = 5 条 = `git log --merges fdb208fb4..c8b93d7b4` 实测 5 个 merge（任务书写的 `c8b93d7b4..origin/master` 为空区间，实义区间为 fdb208fb4..c8b93d7b4）；`.goal-loop-ledger.md` diff 删除行数 = 0，纯追加。
7. **行为等价**：security_manifest/report_service/wiring 测试/tool_catalog 各改动逐一核对；wiring 修复为真 bug 修复（加强）；tool_catalog 两处为已披露的真实行为变更（见 P2-3）。

## 发现与清偿

### P1 ×1（已修复 + 复验）

- **P1-1 GWR 拆分破坏 `GWR_FULL_SURFACE_MAX_N` monkeypatch 接缝**：gwr.py 自持 `20000` 副本而 sr 保留旧值 `2000` 成死代码，`gwr_regression_narrated` 读 gwr 模块全局 → `tests/benchmarks/test_backend_scale_decisions.py::test_gwr_full_surface_degrades_above_cap` 的 `monkeypatch.setattr(sr, "GWR_FULL_SURFACE_MAX_N", 40)` 失效，实测 FAILED（该文件被 backend 分片穷举命中、mark=unit → test-backend 车道确定性红灯）。
  **清偿**：app 侧修复（不动 tests/benchmarks/**）——gwr.py 删除 `MGWR_MAX_N` 重复定义与 `GWR_FULL_SURFACE_MAX_N = 20000` 副本；新增全注解 `_full_surface_max_n()` 经 spatial_regression 模块属性**调用期解析**（与 `_project_route_helpers._session_factory` 同款模式，延迟导入避免 re-export 回环）；4 处读点全部改走该 helper；sr 侧常量补属主/接缝披露注释。
  **复验（两遍）**：`test_backend_scale_decisions.py` 16 passed（修复前确定性 FAIL）；`test_spatial_stats_v3 + test_geo_analysis_p3_review_fixes` 53 passed；两套合并复跑 69 passed；`debt_ratchet.py check` exit 0（新 helper 全注解，unannotated_defs 2184 不变）；ruff 三文件 All checks passed。

### P2 ×6（均为已披露事项 / 流程记录，无代码改动）

- **P2-1 三类基线净宽于旧门禁**（dict_str_any 7086→10769、unannotated_defs 1788→2184、god 行数 50108→55630）：重锚理由与旧基线失效证据已在 D8 如实披露（旧基线 2026-10-23 未刷新、实测 370 条红）；记录口径：收敛率分母为重锚时点实测（12191/2445/61832），非旧基线。
- **P2-2 session_data_redis 拆分成色最弱**（仅挪 46 行、仍 2029 行在册 god；新基线另收录 mapspec_to_svg 3667）：D8 的 19/55630 如实记录，不夸大叙事；进一步拆分留后续波次。
- **P2-3 tool_catalog 两处为真实用户可见行为变更**（「分析」裸词激活收窄、tier2 预算 24→22KB）：D7 已逐条披露副作用与结构基线证据；`STRUCTURAL_UPDATE_BASELINES` 未动，结构门 7 passed。
- **P2-4 map_product_lifecycle_v2 3 例失败归属**：reviewer 只读约束下无法自行 checkout master 复跑；以实现者早前 cp 交换法 master 同口径比对记录为准（D8「project 路由与 master 逐失败一致」+ LEDGER 第 12/13 轮：13 条红灯 node ID 两遍逐项一致，失败路径不经过任何被改动符号）。
- **P2-5 「重锚一次性」在提交史上暂不可证**：审查时点全部变更驻留工作树（分支 0 新提交），单一状态自洽（check==measure==baseline）；一次性以 PR 单提交（squash）落地后由提交史验证。
- **P2-6 工作树混入 60+ 未跟踪 `.claude/skills/*` 环境噪音**：非本目标产物；提交采用显式路径（`git add -u` + 4 个新模块 + planning 目录），禁用 `git add -A`，提交后以 `git show --stat` 复核无噪音文件。

## 终态

- P0 ×0；P1 ×1 → 已清偿（P1-1，修复 + 两遍复验）；P2 ×6 → 已披露/已记录，无需代码改动。
- **无未处理 P0/P1。**
