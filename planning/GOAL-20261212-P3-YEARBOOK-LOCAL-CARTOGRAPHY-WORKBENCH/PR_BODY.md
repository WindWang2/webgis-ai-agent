# PR: p3(GOAL-20261212-P3): 年鉴与本地制图工作台——指标目录/批量查询产品化 + 专题制图模板 + 批量出图 + 质量门 + 审批发布 + 发布回滚（ADR-0340）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书（2026-12-12 P 波次 P3；基线 `origin/master @ 55aff956c`）。前置依赖：#2409/#2410（年鉴批量查询与分级图修复，已合）、#2411（auth 守卫清零，已合）、#2413（ADR-0338 图集 v5 审批流，已合）。
- Baseline：`origin/master @ 55aff956c1bc03ef75fbcb1a3354db8cf2133cac`（2026-12-12 实测，与任务书一致，无漂移）。
- Dedup：open PR/issue 实测为 0。兄弟波次边界：P1 占迁移 0118/CHANGELOG/派生基线（本波新迁移顺延 0119）；P4 占 atlas/workflow 新功能面（本波对 `atlas_batch/**` 与 `atlas_approval` 模型零接触，服务函数只读复用）；P2/P5 不接触。

## 根因与证据（Problem Evidence）

1. 年鉴能力「已建未接」：`app/services/local_yearbook.py`（批量查询/分级图）与 `app/tools/local_stats.py` 只有服务/工具面——`git ls-tree` 对 `app/api/routes`、`frontend/components`、`docs/` 以 yearbook 检索为空（任务书核对实测一致）。县域面板/乡镇卷数据无 REST、无 UI、无发布语义。
2. 发布/回滚缺口：ADR-0338 审批流只覆盖 atlas job 的 8 门发布，产物无版本指针与回滚（`app/services/atlas_batch/approvals.py` publish 为终态、无 rollback 端点——审计确认）。
3. 分级诚实性缺口：既有 `_quantile_breaks` 对全等值集会编造 `[v, v+1]` 假断点（local_yearbook.py:794-810），零方差/空值/极值数据会被「假分级」出图。

## 改动清单（Architecture & Files）

- **WP1 产品化路由**（新文件 `app/api/routes/local_yearbook.py`，8 端点）：`GET /yearbook/indicators|query|regions` + `POST|GET /yearbook/batch[...]/publish` + `GET|POST /yearbook/publications[...]/rollback`；全部 `Depends(get_current_user)` + 显式 `response_model`；`app/main.py` 仅 +1 行挂载；`scripts/generate_endpoint_scope_matrix.py` 域表 +1 规则（`yearbook: gis:read/gis:write`）；服务层新增 `search_regions`（local_yearbook.py 末尾追加，ESCAPE LIKE 字面量纪律）。
- **WP2 三模板**（新 `app/services/local_cartography/templates.py`）：choropleth（复用既有 quantile class breaks 与 join，`shared_breaks` 批量共享断点）/ share（donut chart_panel）/ ranked（bar，12 类帽）；确定性红线（同输入两次输出逐字节相同，三模板各有专项测试）；零方差/空值/极值披露码而非假分级；编译走既有 `mapspec_to_svg` 链（零新渲染器）。
- **WP4 质量门**（新 `app/services/local_cartography/qa.py`）：`yearbook_qa_report.v1` + 原因码闭词表（`choropleth_zero_variance`/`choropleth_null_dominant`/`choropleth_outlier_dominant`/`label_collision`/`ramp_low_contrast`/`share_total_nonpositive`/`ranked_capped_12`）；severity 闭映射（failure 阻断发布 / warning 披露）；色带门 = WCAG 相对亮度（复用 `palettes.contrast_ratio`）。
- **WP3 批量出图**（新 `app/services/local_cartography/batch.py` + `tasks.py`）：regions≤50 × indicators≤20 × 图数帽 200；`JobKind.yearbook_batch` 纯加性；Celery 薄壳 + `durable_job` 上下文；逐图产物（exports 根原子写 + `.owner` 侧车）+ 批次索引清单；逐图失败记录在案不炸 job；8 门年鉴语义映射（字段 = `approval.QA_GATE_FIELDS` 单一事实源直 import）。
- **WP5 审批接入**：发布端点双门禁（approval published ∧ 8 门同源复核 ∧ yearbook QA 全过）；审批四动作零重造（复用 `/atlas/jobs/{id}/approvals/*`）。
- **WP6 回滚**（新 `app/models/yearbook_publication.py` + 迁移 `0119_yearbook_local_cartography`）：版本指针（`(product_id,version)` 唯一 + `is_current`）+ revert 语义回滚（新版本行 + `rollback_of` 血缘 + append-only 审计事件）；首版回滚 typed 409。
- **WP7 前端**（新 `frontend/components/yearbook/**` 4 组件 + `frontend/lib/api/yearbook.ts`）：指标目录/查询表+原生 SVG 迷你条形图/模板与参数表单/批量进度+QA 报告+审批四动作+发布/回滚；零新依赖；i18n ns=`yearbook`（zh/en 同键集）；挂载 = map-studio-tab 1 个 StudioSection。
- **WP8 旅程**：`j73-yearbook-choropleth`（选指标→查询→分级图→单图出图→QA）+ `j74-yearbook-batch-approve-rollback`（批量→审批流→发布 v1→首版回滚 409→再发布→回滚 revert）；registry.ts 末尾 2 行。
- **WP10 文档**：`docs/adr/0340-yearbook-local-cartography-workbench.md`（Status: 已实现）+ `docs/user-guide/yearbook.md`/`.en.md` + `UBIQUITOUS_LANGUAGE.md` 4 词条 + `CONTEXT.md`（关系图 + 年鉴段）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/test_api_auth_required.py tests/unit/local_cartography tests/unit/yearbook -q --no-cov` → **106 passed**（auth 守卫 42 + local_cartography 46 + yearbook REST 18，含 review 跟进 +6）；PUBLIC_MUTATING_ALLOWLIST 零新增（AST 扫描全 mutating 路由通过）。
- 独立对抗 review 跟进（第二提交 `6aae3716a`）：0 P0；P1 ×2 清零（派生文件门：preflight exit 0 + readiness 快照不动点收敛；工作树修复随本 PR 入账）；P2 ×6 全修（发布文案三元反转 / 并发唯一键冲突 typed 409 / job kind 校验 409 / QA 空集不通过 / 单项长度帽 typed 400 / 索引写失败 download_url 置 None）——逐条登记见 `planning/.../REVIEW.md`。
- 三模板确定性测试（`test_templates_deterministic_two_runs_identical`，parametric ×3）通过；QA 披露码三态测试通过（空值 `choropleth_null_dominant` / 零方差 `choropleth_zero_variance` failure / 极值 `choropleth_outlier_dominant`，样例见 qa.py 测试输出）。
- 审批接入与回滚审计测试通过（`test_publish_and_rollback_full_flow` 等 16 例 REST + 10 例服务级）。
- 前端 `npx vitest run components/yearbook test/i18n/key-completeness.test.ts` → 17 + 12 passed；`pnpm run lint` / `pnpm run typecheck` 退出码 0；`rg -n ": any" frontend/components/yearbook frontend/lib/api/yearbook.ts` → 0 命中。
- Playwright `npx playwright test --project=journeys --grep "journey-(73|74)"` → j73/j74 passed（mock 档）；全量 @smoke lane 回归（挂载面零破坏）见下。
- `python scripts/refresh_derived_artifacts.py`（全量刷新）→ OpenAPI 快照（`API_SNAPSHOT_UPDATE=1` 显式闸）已刷新，BREAKING=0（`tests/quality/test_api_compatibility.py` 14 passed）；scope 矩阵 8 新行。
- `git diff --name-only origin/master...HEAD` 不含 `frontend/package.json`、`pnpm-lock.yaml`；`app/main.py` 仅 1 行追加。
- 关键 Oracle 验证连续两遍一致：后端子集两遍、`pnpm run test:ci --maxWorkers=2` 两遍（结果见「CHANGELOG 条目」上方勾选项）。

## QA 报告样例（WP4 Oracle）

零方差数据（`tests/unit/local_cartography/test_qa.py` 实测输出形状）：

```json
{
  "report_version": "yearbook_qa_report.v1",
  "passed": false,
  "maps": [{"map_id": "m-b", "template": "choropleth", "passed": false,
            "issues": [{"code": "choropleth_zero_variance", "severity": "failure",
                        "detail": "全部 3 个非空值相等（100）——无有效分级，不产假图例", "map_id": "m-b"}]}],
  "summary": {"total_maps": 3, "passed_maps": 2, "failure_issues": 1, "warning_issues": 0}
}
```

空值主导 → `choropleth_null_dominant`（warning，分级基于真值 2 档 `[10.0, 20.0]`）；极值主导 → `choropleth_outlier_dominant`（warning，分级照常产出）。

## 披露（Disclosure）

- **D11 lockfile-freshness 预存漂移**：本波零新增 pip 依赖；`requirements.lock`（P1 占有，不动）与今日索引态新编译唯一差异 `fastapi==0.167.0 → 0.168.0`（约束 `fastapi>=0.140.0`，PyPI 已发 0.168.0）。**干净 master 同口径复现**（uv 0.13.1 pin 复算同差异）——预存索引态漂移，非本波引入。
- **D12 预存缺陷（所有权边界内不修）**：`app/tools/local_stats.py:356-381` 双 `@tool` 装饰器堆叠使 `get_township_center` 名实分离（两名字注册同一 choropleth 实现；基线既有）。REST 面直调服务层不经过 registry dispatch，不受影响。
- `map-studio-tab.tsx` 挂载接触面（1 StudioSection + 1 import）：任务书所有权清单不含挂载点，但 journeys 可达性要求该文件最小编辑（如同 `app/main.py` 1 行惯例），已披露。

## CHANGELOG 条目（草稿，P1 占有 CHANGELOG.md 不落盘）

- yearbook: 年鉴与本地制图工作台（ADR-0340）——指标目录/批量查询/地区搜索 REST（8 端点，全端点 auth-enforcing，scope gis:read/write）、三专题制图模板（分级/占比/排名，确定性 + 披露码）、批量出图 durable job（JobKind.yearbook_batch，逐图产物 + QA + 索引清单）、yearbook_qa_report.v1 质量门（原因码闭词表，failure 阻断/warning 披露）、图集审批流接入（发布双门禁）、发布版本指针与 revert 回滚（迁移 0119，审计事件入账）、前端工作台（零新依赖）与 j73/j74 旅程。

## 边界确认

- 不做自定义色带编辑器、服务端 headless MapLibre、跨组织共享；新端点零 PUBLIC_MUTATING_ALLOWLIST 新增。
- `atlas_batch/**`、`atlas_approval` 模型、迁移 0118、CHANGELOG.md、`.goal-loop-ledger.md`、P2/P5 占用面零改动。
- 不合并 PR，不等待线上 CI。
