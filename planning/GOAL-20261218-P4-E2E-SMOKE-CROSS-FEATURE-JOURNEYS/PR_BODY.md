# PR: test(GOAL-20261218-P4-E2E-SMOKE-CROSS-FEATURE-JOURNEYS): 端到端车道——冒烟修复（j72）+ 跨功能旅程 j87–j89 + full/real 口径

## 来源（issue / 文档债 / 任务书）

- 目标来源：P4 goal 任务书「基础完善（端到端质量）：冒烟车道修复（j72）、跨功能全链路旅程、full 车道、real 车道门控、旅程稳定性」；按 WP1→WP8 顺序执行。
- Baseline：`origin/master @ fe917e0448215ec6ab0eb578fcb69e9ecb71db50`（2026-12-18/19 启动时实测；任务书快照 `e0d31b89` 已前移，按任务书“以实际头部为准”采用 `fe917e044`）。
- Dedup：启动实测 open PR / open issue 均为空；#2469 已合入 master。本 PR 只触碰 `frontend/e2e/**`、两个 README 的旅程车道节与 planning 档案；不碰 P1/P2/P3/P5/P6 占用面，不新增 ADR、不新增前端依赖、不改产品代码。

## 根因与证据（Problem Evidence）

1. **j72 是旅程过期而非产品红灯**：当前头部基线冒烟复现为 `41 passed / 1 failed / 2 skipped`，唯一失败仍指向 `frontend/e2e/journeys/j72-workflow-cost-budget-reimport.journey.ts` 的预算创建断言；ADR-0341 统一预算口径后，客户端 wire 的 `usage_scope` 是必填字段（`frontend/lib/workflow/costs.ts:24`），旅程断言未同步。
2. **跨功能回归缺口**：registry 在基线只到 j86（`frontend/e2e/helpers/registry.ts` 尾部），已有 j84/j85/j81/j82 等单功能旅程分别覆盖自动取景、评估证据、审批、Python/工作流局部契约，但没有一条把「对话→发布」「代码→制图」「调度→通知」串成用户级链路。
3. **j9 稳定性残留计时依赖**：`frontend/e2e/journeys/j9-scene3d-assets.journey.ts` 原先用固定 `waitForTimeout(2500)` 等 flyTo/首帧；且 fly_to 的生产 ACK 后台写路未在 mock 档显式 stub，未命中网络会以 transient retry 噪声污染两态取证。
4. **real 车道在无 docker 执行机不能记绿**：本机 `docker info` exit 127；workflow 已有显式门控（`.github/workflows/quality-e2e.yml:235-269`）：docker 探测失败写 `Journeys real — not_run` 摘要，`journey-real` 仅在 `available == 'true'` 时运行。

## 改动清单（Architecture & Files）

- **WP1 冒烟修复**：j72 预算创建 oracle 补 `usage_scope: 'workflow_runs'`；预算夹具 wire 同步补同一必填字段（`j72`）。
- **WP2 j87 对话到发布**：新增 `frontend/e2e/journeys/j87-chat-to-atlas-publish.journey.ts`。链路：对话 SSE `step_result` 携带 MapSpec 与 `zoom_to_bbox` → 浏览器 ACK `succeeded` → runtime `turn_closing` 回执 → 五级评估证据与一个 `not_evaluated` 缺失原因 → 网格分幅图集提交 → 两位不同评审者 1/2、2/2 会签 → publish。关键 oracle 是捕获的 ACK 与审批序列，不是纯 UI 自证。
- **WP3 j88 代码到制图**：新增 `frontend/e2e/journeys/j88-python-to-cartography-template.journey.ts`。链路：Python async POST `?mode=async` → detail 轮询 terminal → outputs/workspace/history 可见 → GeoJSON 加入图层并真实 GET `/api/v1/layers/data/ref%3Ageojson-j88` → 对话生成同 ref 专题层 → 分位数 5 级/断点键盘微调/Blues → thematic commit 捕获 `graduated_manual` + 6 个断点 → 保存样式模板。
- **WP4 j89 调度到通知**：新增 `frontend/e2e/journeys/j89-schedule-to-notification-cost.journey.ts`。链路：创建 cron 调度 → run-now 计数 1 → metrics 0→1 → SLA 违约与 50% 环 → 预算阈值/暂停 opt-in/事件 → typed SLA+budget 通知逐条已读、unread 过滤清空 → 成本从 `$0` 无序列点更新为 `$5`/1 点。
- **registry 最小接触面**：`frontend/e2e/helpers/registry.ts` 只在数组末尾追加 j87/j88/j89 三行（diff 为 3 insertions / 0 deletions）。
- **共享 mock 夹具加性增强**：`frontend/e2e/fixtures/api-stubs.ts` 增加 `world.layerData` 按 ref 覆盖 `/layers/data/{ref}` 的能力；缺省行为仍返回 `SAMPLE_GEOJSON`，只有旅程显式播种时改变。这样避免旅程级路由与通用兜底争先后形成“死路由”。
- **WP7 稳定性加固**：j9 删除固定 sleep，改用 scene3d 只读诊断柄 `frameStats`（帧计数 + 相机进入目标邻域）作为条件等待；补 map-action-ack 200 stub。j87 对后台自治 workbench 持久化补确定性 mutation stub，非 workbench intent 返 500 作为防爆漏护栏。
- **夹具契约修正**：j80/j88 `class_table` 使用生产/前端契约的 `index + range`；j72/j89 budget wire 补 `usage_scope`；j87 countersign 审批行补 `detail/created_at`，`map_finalization` 使用 `session_id` 字段。
- **WP8 文档**：`frontend/e2e/README.md` 与 `docs/quality/README.md` 更新 smoke/full/a11y/real 本地命令、单 worker 口径、docker 前置、`j86 smoke:false` 边界、后台自治写路必须 stub 原则与 j87–j89 锚点说明。

### 文件列表

- 新增：`frontend/e2e/journeys/j87-chat-to-atlas-publish.journey.ts`、`j88-python-to-cartography-template.journey.ts`、`j89-schedule-to-notification-cost.journey.ts`、`planning/GOAL-20261218-P4-E2E-SMOKE-CROSS-FEATURE-JOURNEYS/*`
- 修改：`frontend/e2e/helpers/registry.ts`（仅末尾 3 行）、`frontend/e2e/fixtures/api-stubs.ts`（加性 layerData 覆盖）、`frontend/e2e/journeys/j72-workflow-cost-budget-reimport.journey.ts`、`j80-ramp-editor.journey.ts`、`j9-scene3d-assets.journey.ts`、`frontend/e2e/README.md`、`docs/quality/README.md`
- 未修改：产品代码、workflow 文件、后端测试/契约、derived artifacts、`CHANGELOG.md`、`.goal-loop-ledger.md`、P1/P2/P3/P5/P6 占用文件。旅程运行自动重截图的 docs/assets 与 `frontend/e2e/artifacts/j9-scene3d.png` 已恢复，不入本 PR。

## 验证命令与输出摘要（Test Evidence）

> 全部 Playwright 均为 `E2E_MODE=mock CI=1`、单 worker、retries=0；不等线上 CI。

| 命令 | 结果 |
|---|---|
| 基线复现：`cd frontend && E2E_MODE=mock CI=1 pnpm exec playwright test --project=journeys --grep @smoke --workers=1` | **41 passed / 1 failed / 2 skipped（3.2m）**；唯一失败 j72 |
| 终态 smoke（review 清偿后）：同上 | **45 passed / 2 skipped / 0 failed（3.0m）**；j72/j87/j88/j89 全部通过；2 个 skipped 为 real-only 变体 |
| 单旅程修复验证：j72 | 1 passed（2.9s；post-review 5 旅程串行中） |
| full 主套件：`cd frontend && E2E_MODE=mock CI=1 pnpm exec playwright test --project=journeys --grep-invert "journey-61" --workers=1` | **70 passed / 24 skipped / 0 failed（4.6m）** |
| full j61 隔离：`cd frontend && E2E_MODE=mock CI=1 pnpm exec playwright test e2e/journeys/j61-map-comparison.journey.ts --project=journeys --workers=1` | **3 passed / 0 failed（41.5s）** |
| a11y：`cd frontend && pnpm run test:a11y` | **5 passed / 0 failed（14.9s）** |
| review 后受影响 5 旅程串行：j72/j80/j87/j88/j89 | **5 passed（27.2s）** |
| j88 数据面 oracle 复跑 | **1 passed（6.7s/10.8s）**；断言真实 GET `/api/v1/layers/data/ref%3Ageojson-j88` |
| j87 字段校正复跑 | **1 passed（6.3s/9.9s）** |
| `cd frontend && pnpm run lint` | **exit 0** |
| `cd frontend && pnpm exec vitest run tests/e2e-lanes/changed-lanes.test.ts` | **19 passed / 0 failed（704ms）** |
| `cd frontend && pnpm run typecheck` | **exit 0**（`tsc --noEmit && tsc -p tsconfig.test.json --noEmit`） |
| `source .venv/bin/activate && python scripts/refresh_derived_artifacts.py --check` | **exit 1，6 项 P1 派生/锁文件面漂移**（明细见下） |

### full 车道结果表

| full 段 | passed | failed | skipped | 时长 | 归属/说明 |
|---|---:|---:|---:|---:|---|
| mock 主套件（排除 j61） | 70 | 0 | 24 | 4.6m | 通过；j72 在内通过 |
| j61 隔离单跑 | 3 | 0 | 0 | 41.5s | 通过；第二遍 3 passed（39.9s） |
| axe a11y | 5 | 0 | 0 | 14.9s | 四路由 critical/serious/contrast 全 0 |

### real 车道结论

**not_run（不是通过）**。本机无 docker：`docker info` exit 127。按 workflow 同脚本取证，`journey-real-gate` 在探测失败时写 `available=false` 与作业摘要「Journeys real — not_run / 原因：执行机 docker 不可用 / 口径：显式 skip（不是绿通过）」；`journey-real` 仅在 `needs.journey-real-gate.outputs.available == 'true'` 时运行（`.github/workflows/quality-e2e.yml:235-269`）。因此本 PR 不把 real 记成通过，也不需要修改 workflow。

### 关键 Oracle 连续两遍一致

- j9：固定 sleep 移除 + ACK stub 后，独立连跑 **2/2 passed**（pass1 4.2s/8.2s；pass2 4.1s/7.9s）。
- j61：full 隔离第一遍 3 passed（41.5s），第二遍 3 passed（39.9s）。
- j87：稳定性最终版 **2/2 passed**（6.3s/10.8s；6.7s/10.2s）；review 字段清偿后再 1 passed（6.3s/9.9s）。
- j88：最终夹具版 **2/2 passed**（6.8s/10.1s；7.9s/11.4s）；review 数据面 oracle 后再 1 passed（6.7s/10.8s）。
- j89：第 2/2 遍 passed（5.1s/8.9s）；review 清偿后在 5 旅程串行中通过。
- j54：终态 smoke 第一轮 `Target crashed` 后单旅程取证连跑 **2/2**（每次 2 passed）；崩溃取证见残余风险。

### 旅程暴露的产品缺陷清单

**无已确认产品缺陷。**

已分诊为非产品缺陷/不越界处理的事项：

1. j72 失败 = 旅程过期断言（已修旅程）。
2. `class_table`/`usage_scope`/per-ref 图层数据 = mock 夹具保真度缺口（已修测试侧）。
3. mock 恢复/story 页偶见 React duplicate-empty-key 警告：mock 历史消息可缺 `id`，但生产会话 detail 永远输出 `"id": str(m.id)`（`app/api/routes/chat.py:1880`）；归为既有 mock 夹具保真度债，不作为产品缺陷入账，也未在本 PR 扩大共享恢复夹具语义。
4. workbench 持久化 / map-action ACK 未 stub 噪声 = mock 档接口覆盖缺口（已在相关旅程修）。

### derived artifacts 检查与归属

`python scripts/refresh_derived_artifacts.py --check` 通过 OpenAPI/field-contract/realtime/api-docs/endpoint-scope/execution-catalog/mypy 等面，但 exit 1。漂移项如下；本分支未触碰这些输入/产物，按边界归 P1，不在本 PR 越界刷新：

| 项 | 结果 | 归属 |
|---|---|---|
| `docs/quality/QUALITY_MANIFEST.md` / `quality-manifest.json` | stale | P1 派生文件面 |
| `docs/quality/certifications/CANCELLATION_COVERAGE.md`（报告 `RESOURCE_SAFETY.md` stale） | stale | P1 派生文件面 |
| `docs/quality/certifications/DETERMINISM.md` | stale | P1 派生文件面 |
| `generated-artifacts.json` | stale（上述 manifest 输入变化） | P1 派生文件面 |
| `docs/integration/RELEASE_READINESS.json/md` | stale | P1 派生文件面 |
| lockfile freshness | 首次因 venv 缺 `uv` 失败；安装本地 venv `uv==0.13.1` 后按等价命令复核仍有时间性漂移：`python-multipart 0.0.36→0.0.37`、`starlette 1.10.0→1.11.0`、`typer 0.29.4→0.29.5` | P1 lockfile/derived 面 |

## Review 意见与清偿（Independent Review）

- Reviewer：`ec1500d9`（独立只读对抗 review subagent，独立于实现者）；结论：**ACCEPT-AFTER-FIXES**
- 计数：P0 ×0 / P1 ×0 / P2 ×3 / P3 ×4
- 逐条清偿：
  - P2-1 j88 `/layers/data` 旅程级路由是死路由 → 改为共享 `world.layerData` 按编码 ref 覆盖 + j88 断言真实 GET 路径；j88 1 passed。
  - P2-2 j80/j88 `class_table` 字段偏离 `ClassRow` → 改为 `index + range`；j80/j88 复跑通过。
  - P2-3 j72/j89 budget wire 缺 `usage_scope` → 已补；j72/j89 复跑通过。
  - P3-1 j87 非 workbench mutation 返 500 → 接受为防爆漏护栏并披露。
  - P3-2 countersign 审批行缺 `detail/created_at` → 已补；j87 复跑通过。
  - P3-3 `map_finalization` 字段语义 → 改为 `session_id`；j87 复跑通过。
  - P3-4 smoke 时长预算 → 接受；三条新链路实测合计约 16s。
- 未清偿项：无 P0/P1；P3-1/P3-4 为有理由接受，不阻断。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：本 PR 不改产品 schema/API/DB/flag；全部是 e2e 测试、mock 夹具、文档与 planning 档案。共享 `world.layerData` 是 additive，缺省行为不变。
- 回滚方式：revert 本 PR 单 commit 即可恢复基线测试面；无运行时开关。
- 残余风险：
  - 终态 smoke 第一次完整验证中 j54 出现 `Target crashed`；`systemd-coredump` 同时刻记录 Playwright `chromium_headless_shell-1259 --type=renderer` Signal 11/SEGV，宿主内存与 `/dev/shm` 充足，j54 单旅程独立连跑 2/2。判定为浏览器二进制环境型崩溃，不用 test retry 掩盖；post-review 终态结果见上表。
  - mock 档仍有历史消息缺 id 导致的 React duplicate-empty-key 警告噪声（非断言失败，非生产契约路径）；未在本 PR 扩大修复面。
  - 三条跨功能旅程进入 `@smoke` 会增加 PR 快门时长，但任务书要求如此；实测终态 smoke 总时长仍在约 3–4 分钟量级。

## Out of Scope

- 不修改产品代码；若后续确认产品缺陷，按归属另开目标。
- 不刷新/改写 P1 派生文件、`requirements.lock`、workflow（`quality-e2e.yml` 也未改）、`CHANGELOG.md`、`.goal-loop-ledger.md`。
- 不处理 P2 后端红灯、P3 #2469/#2470 安全测试、P5 数据访问契约/PMTiles/数据源面板、P6 vendor pin/PI strict 面。
- 不构建后端镜像、不运行 real 车道、不等待线上 CI、不合并 PR。

## 字段核对清单

- [x] 标题含 `<type>(<goal-id>)`；本 PR 不新增 ADR
- [x] 来源：任务书可追溯，baseline sha + 前移结论，Dedup 结论
- [x] 根因与证据：含 `file:line` 级证据
- [x] 改动清单：新增/修改文件齐全，关键契约成文
- [x] 验证命令：可原样复制复跑，含输出摘要与两遍一致结论
- [x] Review 意见与清偿：P0/P1 全清偿，逐条可追溯
- [x] 风险与回滚：兼容性结论 + 回滚方式
- [x] Out of Scope：边界成文
