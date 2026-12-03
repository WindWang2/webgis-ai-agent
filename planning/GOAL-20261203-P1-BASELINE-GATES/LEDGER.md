# LEDGER — goal-loop 记账（本目录私有，不改共享 .goal-loop-ledger.md）

| 轮 | 改动 | 验证 | 结果 | 下一步 |
| --- | --- | --- | --- | --- |
| 1 | 开局：fetch + worktree `../wt-p1` @ca20baee6；三读（master log / gh pr list=空 / 相关文档）；事实全量重验（基线前移，manifest 已 fatal=0、strict 逃生 28 处、xfail 11 处、ruff 全绿、合并窗口 159） | conformance 无逃生 env 13 passed；轻量 venv 探测暴露 sqlalchemy 依赖 | ✅ | 落盘 BASELINE/DEDUP/PLAN 后进 WP1 |
| 1 | planning/{BASELINE,DEDUP_MATRIX,PLAN,LEDGER}.md 落盘 | — | ✅ | WP1：重生成 manifest |
| 2 | WP1a：`python -m app.lib.gis.execution_catalog_docs` 重生成 | `"fatal":0`；`--check` rc=0；drift+conformance 16 passed；吸收 #2314 新工具面（tool 669→681，master 提交版已陈旧） | ✅ | WP1b：摘 28 处 strict 逃生 |
| 3 | WP1b：审计 subagent 返回 28 处分类（A/B/C/D/E + 7 文件需连带注释）| — | ✅ | 执行摘除 |
| 4 | WP1b：17 文件 sed 单行删 + 8 文件手工 Edit（注释改写/删、孤儿 `import os` 删） | `rg GIS_MANIFEST_STRICT tests/` = **0 命中**（rc=1）；py_compile 25 文件 OK；旅程文件 --co 8 collected；cors+memory_leaks+survey 26/27 passed | ✅（1 失败为既有环境问题，见下轮） | 归因 survey 失败 |
| 5 | 归因：`survey_api_routes::test_frame_and_survey_flow_via_rest` 401 | **stash A/B：master 原版同样 401**（`/survey/create` 的 `require_owned_session` 会话归属，本地 Redis 16379 拒连 + 无 .env）；CI env 同样失败 → 既有环境面失败，与本改动无关；CI shard 6 覆盖该文件，线上为准 | ✅ 已归因 | WP1c：CI job |
| 6 | WP1c：production.yml 新增 `gis-manifest-gate` job（lock 约束安装 + conformance/台账/依赖一致性/manifest fatal 断言四步）；contract.yml 安装前加依赖一致性调用 | workflow 内 `check_dependency_consistency` 4 处命中（production 2 + contract 1 + 注释 1）；脚本未落地前 CI 命令本地不可跑，转 WP4 后统一验证 | ✅ | WP2 |
| 7 | WP2：scripts/xfail_ledger.py（AST 扫描 + 台账生成 + --check 棘轮）；修复访客双重计数缺陷；tests/test_xfail_ledger.py 5 用例 | 首版 11 条与扫描一致；--check rc=0；5 passed | ✅ | h02 摘标 |
| 8 | WP2 棘轮首次生效：h02 `test_python_twin_evaluates_case_expression` XPASS 3/3 稳定，代码已修（mapspec_to_svg.py:412-425 #1726 项 2 表达式求值）→ 摘 xfail（测试保留为常规通过）；另两处 strict=False 补摘标条件；期间一次误删函数体已当场修复（diff 复核干净） | 台账 10 条；--check rc=0；h02+ledger 6 passed + 2 xfailed | ✅ | WP3 真相回填 |
| 9 | WP3a：6 份 ADR `**Status:** Proposed` → `**Status:** 已实现（2026-12-03 状态回填）`+落地证据行（提交 SHA + 承载 PR #2281/#2288/#2292 线/#2300/#2301/#2303，均 git 实证）；WP3b：parity-matrix（Python 孪生有 chrome：svg_marginalia 全套原语 + #1726 项 2 表达式求值）、技术方案说明书（多租户/认证增强对齐 README V8/V9）、gis-harness.md:204（Pi 默认运行时 + fail-closed 503 + opt-in 开关退役） | `rg "Status: Proposed"`（6 ADR）0 命中；三处旧措辞 0 命中 | ✅ | WP3c CHANGELOG |
| 10 | WP3c：159 合并提交 → 157 PR 号（gh 全量拉题）+ #2290/#2291 = 159 条；8 主题组（关键词规则 + 12 条显式裁定）；替换 Unreleased-GOAL-20261130-05 段（并入 #2312 条目）；核对 subagent 6/6 PASS（数量/完备性/24 标题逐字/排序/统计），采纳 2 处错分修正（#2126→Pi、#2288→评审修复统一整合口径）重拼 | 0.1.5 节条目 159 = git 合并提交 159；8 组小计 159；组内升序 | ✅ | WP4 |
| 11 | WP4：scripts/check_dependency_consistency.py（纯标准库；check() 纯函数 + CLI；PEP503 规范化 + 简化 PEP440 排序键 + ~= 原生前缀）；修复 main NameError、rc 版本排序、~= 尾零前缀三个缺陷；tests/test_dependency_consistency.py 5 用例 | 10 passed（WP2+WP4 测试）；真实文件 rc=0（54 需求全满足，#2345 pypdf 修复确认） | ✅ | 全量验收 |
| 12 | CHANGELOG subagent 返回：机械核对 6/6 PASS（159=159、集合 diff 空、24 标题逐字、升序、统计 154+3+2）；采纳 2 处错分（#2126→Pi、#2288→评审修复）重拼 | 重拼后仍 159/8 组/159 | ✅ | 独立 review |
| 13 | 全量 Oracle 两遍：conformance 13 passed ×2；strict 0 命中 ×2；fatal:0 ×2；台账 10 条一致 ×2；ADR 0 命中 ×2；旧措辞 0 命中 ×2（修正否定句「回退 ChatEngine」字面残留）；CHANGELOG 159 ×2；dep 测试 passed + CI 3 命中 ×2；ruff All checks passed ×2；yaml 合法；diff --check 过；子集 30 文件连续两遍 53 passed/22 skipped/2 xfailed（survey 401 既有环境失败 deselect，A/B 已归因） | 全部 ✅（两遍一致） | ✅ | REVIEW/PR_BODY → PR |
| 14 | 独立对抗 review subagent 返回：**P0×1 / P1×0 / P2×1 / P3×8**，ACCEPT-AFTER-FIXES；P0-1 为真雷（`.gitignore /scripts/*` 把两个新脚本拦在暂存区外，`git add -A` 不生效） | reviewer 独立复跑交叉确认全部无问题项 | ✅ | 清偿 |
| 15 | 清偿全部 10 项：P0-1 force-add 落库（ls-files 验证）；P2-1 扫描器补裸装饰器匹配 + `_describe` 无参分支 + 仓库外路径回退 + 2 个回归测试（期间修 2 个测试自身缺陷：relpath ValueError、Attribute 无 keywords）；P3×8 全修（断言拆分/口径分离/docstring 范围+argv 守卫/通配钉版/边界披露/UTC 注记/入库/注释对齐） | ledger+dep 12 passed；--check rc=0（10 条）；ruff scripts/+tests/ 全绿；conformance 13 passed；通配与 argv 守卫合成验证过 | ✅ | 提交 PR |
| 16 | 完结：提交 fb309360d（54 文件，+1349/−86）→ rebase origin/master（已最新）→ push → **PR #2347 创建（未合并、未等线上 CI）** | Oracle 终态全绿（见 REVIEW.md §4 两遍对照表） | ✅ | goal-loop 完结 |
