# BASELINE — GOAL-20261212-P3 年鉴与本地制图工作台

- 基线提交:origin/master `55aff956c`(2026-12-12 实测,与任务书一致,**无漂移**;含 #2411 auth 守卫清零、#2413 图集 v5 审批流、#2415 测试稳定性)。
- 分支:`zcode/p3-yearbook-local-cartography-workbench-20261212-55aff956`
- worktree:`/home/kevin/projects/webgis/wt-20261212-p3`
- venv:复用主仓 `/home/kevin/projects/webgis/webgis-ai-agent/.venv`(Python 3.12.15),从 worktree 目录跑 pytest(`--no-cov`,基线 collect 58.8s 为 cov 装载开销)。
- 前端:`pnpm install --frozen-lockfile` 已装(exit 0)。
- open PR / issue:0(2026-12-12 实测)。

## 开局三读实测(2026-12-12)

- `git log origin/master --first-parent -15`:顶端 `55aff956c`(#2415),次 `777109433`(#2414)、`ec60e6d24`(#2413 图集 v5)。
- `pytest tests/test_api_auth_required.py -q --no-cov`:后台运行中(预期 42 passed,#2411 已并入)。
- `docs/dev/endpoint-scope-matrix.csv`:969 行,列 `method,path,scope,auth_admin,auth_user`;atlas jobs 行 scope=`gis:read`/`gis:write`。
- ADR 目录 `docs/adr/`:最大编号 0339(本目标用 **0340**)。
- 年鉴现状:`app/services/local_yearbook.py`(929 行)+ `app/tools/local_stats.py`(458 行);`app/api/routes/` 无 local_yearbook.py;`frontend/components`、`frontend/lib`、`docs/` 无 yearbook 面(任务书已核对,实测一致)。
- 复用链:`app/services/atlas_batch/**`(executor 730 / planner 538 / qa 358 / qa_report 280 / submit 114 / page_compiler 475 等);审批流模型见 ADR-0338(atlas_approvals / atlas_approval_events);`app/lib/cartography/mapspec_schema.py`(1996 行)。
- 前端接入面:`frontend/lib/i18n/messages.ts`(352 行,新增 ns = 2 import + interface + zh/en map 各 1 条);`frontend/e2e/helpers/registry.ts`(362 行,j73/j74 末尾 2 行,单行格式同 j62–j72);journey 先例 j71(mock 档 route 拦截 + data-testid)。

## 兄弟波次占用(不影响本目标)

- P1:迁移 0118、local_yearbook.py:887 F601(本基线已含其合并后的状态)、renderer.test.ts、CHANGELOG.md、派生文件基线。
- P4:atlas/workflow 新功能面(atlas_batch 本目标只读消费)。
- P2/P5:分片测试 / Pi 文件——均不接触。
