# BASELINE — GOAL-20261206-P3 图集出版工作台 v2

基线：`origin/master @ c8b93d7b4`（2026-12-06，#2364 合并点；开局 `git fetch` 实测与任务书快照**无漂移**）。
Worktree：`../wt-20261206-p3`，分支 `zcode/p3-atlas-publication-workbench-v2-20261206-c8b93d7b`。

## WP5 nightly 旅程诊断（2026-12-06/07 本地复现）

### 「Journeys real (backend + LLM stub, nightly)」— 环境受限 + 修复单

**本地复现受阻（环境型）**：本机无 docker（`docker: command not found`），real 车道
需要 redis:7-alpine@6379 + postgis/postgis:15-3.4@5432 + LLM stub(:8767) + uvicorn(:8001)
+ celery worker + next start(:3310) 全栈（workflows quality-e2e.yml:288-365）。无法在
本环境诚实复现 → 按 #2361 两态取证口径交付**可执行修复单**：

1. **j1 upload 腿 22.3s 超时**（`j1-upload-analyze-export.journey.ts:60/62`：
   `dataset-upload-done` 可见 15s / 「已挂载数据集」15s —— 前段 ~7s + 15s = 22.3s 吻合，
   排除 30s 的 expectResultsArrived）：
   - 复现命令（CI 同参）：
     ```bash
     # 按 quality-e2e.yml:288-365 依序起 redis/postgis/LLM stub/uvicorn/celery/next 后：
     E2E_MODE=real E2E_API_URL=http://localhost:8001 E2E_USER=e2e-admin \
     E2E_PASS=journey-admin-pass-2026 REQUIRE_BROWSER=1 CI=1 \
       pnpm exec playwright test e2e/journeys/j1-upload-analyze-export.journey.ts --project=journeys --workers=1
     ```
   - 分诊疑点（按嫌疑排序）：① #2363/#2364 对 `chat/execution_engine.py` /
     `plan_orchestrator.py` 的改动（上传→分析链路经 LLM stub 工具执行）；
     ② upload 接口真实耗时 >15s（e2e 环境冷缓存）。
   - 修复动作：先在失败 commit `e99fd986` 与 `e99fd986^` 两态各跑一遍取证（区分
     回归 vs 长期）；若为 ① 则回滚面在 execution_engine 工具注解；若为 ② 按两态
     口径改断言阈值（显式常量 + 注释环境依据，不以 retries 掩盖）。
   - g48 同法（断点 = `g48-georeferencing.journey.ts:210-212` 的 45s
     「GeoTIFF 已就绪」job 状态等待；46.6s ≈ 前段 1.6s + 45s；嫌疑同上 +
     `georeferencing_tools.py`（#2363 触碰）的 COG 任务队列真执行）。
2. j1/g48 旅程文件本体自 2026-11-05/16 未改（`git log` 实测）—— 旅程脚本不是变量。

### 「Journeys full (mock, nightly)」— 已本地复现 + A/B 取证

复现命令：`E2E_MODE=mock CI=1 pnpm exec playwright test --project=journeys --workers=1`
（2026-12-06 本分支实测 **42 passed / 6 failed / 24 skipped，4.5m**；nightly 无 --workers
差异只影响并发不影响失败集合）。

失败清单与分诊（A/B：`git stash` 回 master 态重跑同 6 个旅程，j30/j7 **原样复现**、
其余 4 个复跑即绿 —— 结论如下）：

| 旅程 | 失败 | 分诊 | 归属 |
|---|---|---|---|
| j30-task-supply | `toContainText` 收到裸键 `状态: common.taskSupply.stateCompleted` | **代码缺陷（i18n catalog 缺键）**，master 态复现 = pre-existing | **P4 修复单**：`common.taskSupply.stateCompleted` 键需补进 `frontend/lib/i18n/messages.ts` 的 common catalog（该文件本目标禁改）；建议补一条「代码引用键 ⊆ catalog」盲区用例（task-supply 面走 `translateRef` 间接，key-refs 扫描器不可判定） |
| j7-chat-stream-resume（第 1 案） | `toHaveCount` 收到 2（预期 1）| **代码缺陷（流式重连气泡重复计数）**，master 态复现 = pre-existing | **P4 修复单**：chat 流 Last-Event-ID 续读路径的气泡去重（`components/chat/**` 面属 P4）；断言本体不算错 |
| j7 第 2 案 / j42 / j51 / j61 | 单独复跑全绿 | **flaky**（环境：本机 WebGL `GPU stall due to ReadPixels` 长帧 + dev server 冷启动抖动；j61 是真实双画布压力旅程） | 环境型：不留代码改动；建议 CI 侧给 j61 单独 worker 隔离（写进 PR body 交 P1，不改 workflows） |
| j1-hotspot `Failed to fetch` | 控制台噪声 | 与 #2361 j9 同款 benign（mock fixture `ref:j1-hotspot` 的 MVT 请求被导航中断），非失败原因 | 无行动 |

### 「Journey smoke (mock, @smoke)」— 本地绿

`j63/j65`（本目标新增面）+ 既有 smoke 集通过；与 nightly 已绿结论一致。

## WP6 前端质量后续 — 前后计数

### 对比度（深层扫描暴露面）

- **修复前**（`/p/[code]` 深层 tab 扫描，WP6-3 新增覆盖）：`color-contrast` **serious ×2 节点**
  （`<td class="py-3 text-center opacity-60">当前筛选条件下没有要素。</td>` 表格空态 +
  同级 opacity-60 状态文本 —— opacity 调光在沉底面把 4.41:1 文本拖到线下）；moderate 桶 0。
- **修复**（主题变量层，不改组件语义）：`reader-view.tsx` 25 处 `opacity-60/70` 调光文本
  统一 → AA 令牌 `text-ink-muted`（`--text-muted` ≈5.7:1）；工作台表单错误文本
  `text-red-500`（3.8:1）→ `text-[color:var(--critical)]`。
- **修复后**：四路由 `color-contrast=0`、serious/critical=0、moderate/minor=0
  （`pnpm run test:a11y` 4 passed；`/p/` deep-tabs=4）。
- **收敛口径**：深层扫描暴露的对比度违规 2/2 修复 = **100% 收敛 ≥50%** ✓；
  moderate 基线维持空对象（修复前实测即 0 —— 无可登记存量，棘轮只减不增保持）。

### i18n 动态键拼接守卫（WP6-2）

- 扫描器扩展（`test/i18n/key-refs.mjs`）：模板串键 `t(\`ns.${x}\`)` 调用点枚举为
  `missed`（translator 绑定感知；非裸 grep）。
- **基线（2026-12-06 实测）**：**99 处 / 56 文件**（naive grep 153 处含非 translator 误命中）；
  配额棘轮入 `key-completeness.test.ts`（只减不增；三类合法理由入注释）。
- 本目标新增代码（components/atlas/**）**零拼接点**（全静态键 + 静态映射表）。
- `pnpm vitest run test/i18n/key-completeness.test.ts` → **11 passed**（10 既有 + 1 新棘轮）。

### /p/[code] 深层 a11y（WP6-3）

- `smoke.axe.ts`：reader 页逐 tab 激活扫描（默认态 + 各 tab 态全页扫描按
  (ruleId, target) 去重联合）；**≥3 tab 硬断言**（实测 4：legend/table/stats/about）。
- 基线文件 `a11y-baseline.json` 无需登记新条目（深层扫描后实测全 0，空对象 = 最严基线）。


## 已核对事实（实测）

1. `_ALLOWED_POLICY_KEYS`（`app/api/routes/atlas_jobs.py:92`）= `{driver, layerId, categoryProperty, featuresPerPage, pageBudget, includeCover, atlasTitle, grid_sheeting}`，**不含 `includeIndex`**。
2. 索引页请求字段 = `AtlasPolicy.include_index`（`app/lib/cartography/publication_ir.py:100`）；生成判据 `publication_ir.py:656`（`include_index and len(members) >= 3`）；QA 第 5 门 `verify_index_page`（`qa.py:149`）。
3. `grid_sheeting.py` 纯函数/拒绝码/`expected_neighbors`/`union_covers_request` 与任务书描述逐条一致。
4. `corridor|strip.?map` 在 `app/services/atlas_batch` 与 `app/lib/cartography` **0 命中**。
5. 前端 `frontend/components/atlas/` 5 文件 + 2 测试；i18n 命名空间 `atlasGrid` 已在 `frontend/lib/i18n/messages.ts` 注册（前轮 #2360）→ 本轮零改动 messages.ts，只加 JSON 键。
6. e2e：`j63-atlas-grid.journey.ts` 存在；journeys 最大编号 j63；registry.ts 待读（subagent 审计中）。
7. a11y 基线 `frontend/e2e/a11y/a11y-baseline.json`：4 路由 `moderated: {}` 全空（最严基线，无存量 moderate 记录）。
8. nightly 失败（run 47639661195，e99fd986）：real j1 22.3s 超时、g48 46.6s 失败；full mock 失败清单待本地复现（subagent 分诊中）。

## 环境

- Python：复用主仓 venv `/home/kevin/projects/webgis/webgis-ai-agent/.venv`（pytest 9.2.0 / ruff 0.17.6 / pyproj 3.8.0 / weasyprint / pypdf 全可用；worktree cwd 下 `import app` 解析到 worktree——实测）。
- 前端：`pnpm install --frozen-lockfile` 完成（exit 0）。
- 系统依赖：librsvg2-bin / poppler-utils / gdal-bin 待按需核对。

## 验收 Oracle（终验清单的命令基线）

见任务书验收清单；本文件记录「改动前」的可对照读数：
- `pytest tests/unit/atlas_batch tests/cartography/atlas_batch --no-cov -q`：**101 passed**（前轮 PR_BODY 记录；本轮开局复跑核对）。
- `pnpm run test:a11y`：4 路由 serious/critical=0、moderate=0（最严基线）。
