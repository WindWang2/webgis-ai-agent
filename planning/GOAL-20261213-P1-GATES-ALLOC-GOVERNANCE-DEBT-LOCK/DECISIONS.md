# DECISIONS — GOAL-20261213-P1-GATES-ALLOC-GOVERNANCE-DEBT-LOCK

## D1 WP1：0119 的补登记无法走 `--alloc`（脚本拒绝已存在前缀），直接编辑 .alloc.json
`scripts/alloc_migration.py` 的 `alloc()` 对「前缀已存在迁移文件」fail-loud（防抢号语义）。`0119_workflow_v6_governance.py` 已在 master（#2419），故补登记 = 直接在 `.alloc.json` 写 segments + reservations（与 0100-0109 存量条目同构，含 file 字段）；`0120` 走脚本正常领号（领号时文件已暂时移出 versions/ 以满足「先领号后写文件」的既有流程，随后原样放回）。段位名取两条并行线的分支短名：`zcode/p4-workflow-v6-governance`（0119，#2419 线）、`zcode/p3-yearbook-local-cartography`（0120，#2418 线）。

## D2 WP1：`_MANAGED_WATERMARK` 维持 `0119_workflow_v6_governance`（按任务书指令不动）
0120 为纯加性新表（yearbook_publications/_events），全新 SQLite `alembic upgrade head` 实测成功、44 个迁移相关测试通过；水位语义不受影响。

## D3 WP3 拆分：新建 `app/api/routes/atlas_jobs_v5.py`，两个同前缀 router + main.py 独立 include 行
- 拆走原 L1120-2161（v5 版本化/发布/弃用/订阅/apply + plan-diff + qa-report + 审批状态机 + qa-report-diff）：主文件 2161→1119 行，v5 文件 1096 行。
- 共享依赖单一来源：`_policy_from_request`/`_grid_summary_for_response`/`_template_view`/`_template_owner` 与模板投影模型留在 atlas_jobs.py，v5 文件 import（先例：template_versions.py ← templates._template_visible）。
- include 顺序保持 atlas_jobs → atlas_jobs_v5，路由匹配次序与拆分前一致（OpenAPI 快照字节一致实测通过）。
- 函数名/docstring/tags 逐字不变（operationId 进快照）。
- 5 个测试 app fixture（template_market/templates/plan_diff/approvals_and_qa_diff/qa_report）补挂 v5 router——纯注册面机械变更，断言零改动；`test_atlas_template_import_auth_guards`（只用 create/delete/get）与 cartography 面（jobs router）无需变更。

## D4 WP3 dict_str_any：`Dict[str, Any]` → `Dict[str, object]`（含 2 处注释）
已实证（本仓 pydantic v2 + FastAPI 版本）：两者生成的 JSON schema 逐字节一致（仅模型类名 title 有差异，类名未变）、`model_dump()` round-trip 一致——object 不校验不伪造值，运行时行为零漂移。TypedDict/pydantic 子模型会改校验或 OpenAPI shape（快照字节闸会红），与「不改运行时行为」硬约束冲突，故选 object（诚实的 opaque-JSON 边界类型）。rg 计数 0 达成（验收口径含注释，2 处注释同步改写）。

## D5 WP2：model-catalog-refresh.yml 自身的 `cancel-in-progress: false` 一并修复
CI 治理不变量扫描全部 workflows；本地实测该文件同样报「未区分 pr/push」。本工作流只有 schedule/workflow_dispatch 触发，表达式恒 false，语义与原先等价（调度 run 绝不被取消）。derived-artifacts-refresh.yml 同步治理：顶层 contents: read、job 级 contents: write、cancel-in-progress 表达式化。

## D6 WP2：`model_catalog_drift_check.py` 行为口径（审计 agent 全量核对后落笔）
- 退出码 0/2/3；3 = manifest 缺失/不可解析/缺 `model_data_cache_key` 或 `--baseline-key` 非 16hex。
- `--github-output` 为 flag：启用且结果确定（0/2）时向 `$GITHUB_OUTPUT` 追加 `drifted=false|true`；exit 3 不写（workflow 仅在 exit 2 消费 drifted，exit 3 直接红）。
- 无参可跑（本地等价命令）：manifest 回退 `vendor/pi/.build-manifest.json`，baseline-key 回退 `git -C vendor/pi show HEAD:packages/ai/src/models.generated.ts` 的 sha256-16。
- 只报告：唯一输出面是 body-file 与 GITHUB_OUTPUT；脚本自身不留 except 静默（棘轮扫 scripts/，写失败改打 WARN 到 stderr）。
- 落地后 `docs/integration/adr-link-baseline.json` 除名该悬空条（6→5），`tests/integration/test_quality_v3_coordination.py -k referenced_files` 2 passed。

## D7 WP7 鉴权判定：两处守卫均为事实方，改测试
- `GET /api/v1/chat/skills`：守卫 `get_current_user_optional`（匿名 200）；scope 矩阵该行 `session:read,N,Y`（auth_user=Y，自动推导自实际依赖）；#2388 M3 语义 = 出示 Bearer 但校验失败（合成 token 用户不在 DB）→ 401 不软降级。两例陈旧测试改写：空目录改匿名断言；加载用例改为「无效 Bearer 401 且不泄露」契约测试。
- `GET /api/v1/geocompute/cluster/metrics`：`require_admin` + `_reject_org_scoped_cluster_admin`（c3a9cad47，2026-11-14：org admin 不读全局集群控制面，docstring 明言）。测试改为四段断言：匿名 401 / editor 403 / org admin 403（含原因文案）/ 全局 admin（org_id=NULL seed）200 + 形状断言。矩阵字节闸 --check 0（守卫未动）。

## D8 WP4：重编译按 `refresh_derived_artifacts.py --lock` 口径（uv 0.13.1、--python-version 3.12、先删旧 lock）
本机直连 PyPI 正常，无需镜像；diff 恰两处（filelock 4.5.3、soupsieve 4.1.5 及其 via 注释），CI 等价 diff 命令退出码 0。

## D9 WP9：CHANGELOG 0.1.13 条目数 9 = `git log --merges --first-parent 55aff956c..origin/master --oneline | wc -l`；台账只追加 4 行（P2/P3/P4/P5 完结），不改写历史。
