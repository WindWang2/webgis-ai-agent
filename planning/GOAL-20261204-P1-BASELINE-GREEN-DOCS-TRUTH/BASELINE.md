# BASELINE — P1 master 门禁回绿与文档真相收口（2026-12-04）

## 基线与漂移

- 基线：`origin/master @ d73b0d47d`（2026-12-04，与任务书快照一致，**零漂移**）。
- 开放 PR：仅 #2354（support-transform，39 文件）；与本单唯一交集 `tests/quality/snapshots/api_contract_fields.json`（快照），按任务书口径「rebase 后重新刷新快照」解决。
- 三条工作流在 d73b0d47d 的线上结论（`gh run list --branch master` 实测）：
  - contract run 47340223546：**failure**（3.12/3.13 同败于 Field-level contract gate，本单 WP1 修复面）；
  - CI/CD Pipeline run 47340223453：in_progress（自 ca20baee 起连续被取消/排队，不作红绿依据，不等待）；
  - quality-e2e：最新 master push 无 run；ca20baee 时代 run 47259059033 journey-smoke failure（本单 WP2 诊断面）。

## 本机环境

- Python：系统仅 3.14（超 `requires-python <3.14`）→ 用 `uv venv --python 3.12` 建 3.12.15 venv；`uv pip install -r requirements-dev.txt -c requirements.lock` 全绿。
- ruff 不在 requirements 内：复用主仓 `.venv/bin/ruff`（0.17.6，pyproject 同配置）。
- 前端：node 22 / pnpm 10.34.9，`pnpm install --frozen-lockfile` 绿；chromium-1254/1255 已在 `~/.cache/ms-playwright`。
- 资源纪律：pytest 单文件分批、playwright `--workers=1`、vitest `--maxWorkers=2`、全串行（内存占用低，未触发降档）。

## WP1 字段契约（实测）

- 刷新前基线：`test_field_contract.py` 红，`端点新增` 恰 9 条（与任务书逐字一致，含 map-comparison refs——该端点虽返回裸 Response，OpenAPI 仍产出 `__type__: unknown` 签名）。
- `API_CONTRACT_FIELDS_UPDATE=1` 刷新后：`git diff --stat` = **67 insertions, 0 deletions**（纯新增；9 个端点键 + 49 行字段签名）。
- 刷新后不带环境变量：**1 passed**；`test_api_compatibility.py`：**15 passed**。
- TS 镜像核对：8/9 已有客户端（`map-comparison.ts` candidateRefUrl、`workflow-compiler.ts` compile/detail/save、`model-authoring.ts` validate-execution/reusable-models/trace-promotions×2）；缺 `POST .../models/{model_slug}/diff` → 已在 `frontend/lib/api/model-authoring.ts` 补 `diffModelDocuments` + `ModelDiffChange`/`ModelDiffResult` 类型（逐字对照 `diff.py` 返回体）；`pnpm run typecheck` 绿。

## WP2 e2e 冒烟诊断（本地复现实录）

按 quality-e2e.yml 原命令本地复现（`E2E_MODE=mock CI=1 pnpm exec playwright test --project=journeys --grep @smoke --workers=1`）：

- **run1（修复前）**：17 passed / 1 failed / 2 skipped，2.9m。失败 = `j9-scene3d-assets.journey.ts:145` Test timeout 60000ms，`canvas.click` 被拦重试 78+ 次 —— 拦截元素 `spatial-crosshair.tsx:173` 中心 r=3 圆点（恒 `pointer-events:auto`，见其 169–172 行审计注释：刻意取舍）。与 CI PR run（a76e9fb10/710fc88cf/9851f6ce1）的失败签名一致。
- **确定性缺陷 → 修复**：画布几何中心恰被 6px 命中点占据，是否相撞取决于亚像素布局 → journey 改偏移 +16px 点击（模型 scale=3000 在 zoom 15.5 覆盖数百像素，偏移稳落拾取面），不改产品代码（准星命中点是产品刻意行为）。
- **残留（环境型）**：修复后 run2/run3/run4 点击已落地，但拾取卡仍不出现。取证（经新增的失败取证输出）：资产 `mounted`、`hasRenderFrame:true`、相机在锚点（zoom 15.5/pitch 60/**bearing 20**——fly_to 请求 0，未生效），四个偏移点（±16/±40/±80）`pick.hit` 全 `null`；pitch 0 探针同样全 miss 且相机 pitch 仍 60（fly_to pitch/bearing 未按参数应用）。本机（软件 GL）与 CI PR run 同签名；同基建上 ccb71268a PR run 曾全绿 → **射线拾取在特定环境/时序下 miss，环境型**。
- **结论口径**：①确定性缺陷已修（journey 层，产品代码零改动）；②环境型残留按任务书写明证据 + 修复单（见下），本地 `smoke` 非全绿（17/18），PR body 如实披露。
- **修复单（可执行，非本单范围）**：
  1. 给 `Scene3dManager` 暴露 dev-only `window.__scene3dManager`（或等价诊断柄），使 journey 能直接断言 `pick()` 射线与 `lastMvp` 一致性；
  2. 排查 `rayFromPixel` 使用的 `lastMvp` 与 fly_to 后实际相机不同步（实测 fly_to 后 pitch/bearing 未应用——`view` 参数部分生效疑与 spec-camera 桥时序有关）；
  3. CI journey-smoke 加 `--retries=1` 仅对 j9（或把拾取断言改为「拾取卡或 hit:null 取证」二态），先消除 flaky 再归因。
- 其余 smoke journeys（j1/j4/j5/j8 等 17 条）本地全绿；Performance budget gate 与 Chaos smoke 任务书已记为线上绿，本单未复跑（无 docker compose 栈）。

## WP3/WP4/WP5 基线实测

- ADR 引用数（±110 字符消歧后）：0313 组 11:9、0314 组 13:2、0317 组 29:19（范围 docs/app/frontend/tests/scripts/planning/CHANGELOG/CONTEXT/README，不含 `.goal-loop-ledger.md`）；0320/0321/0322 未被占用。
- file 协议绝对链接（file 冒号 + 三条斜线形态）：master 上 26 行（docs 14 + planning 12）；清理后验收 grep（同形态模式，`-- docs planning`）**0 命中**。
- lakehouse 弃用告警：`min_items/max_items` 30 处（非任务书所记 5 行——同文件同类告警一并清）；contract 车道 `PydanticDeprecatedSince20` 计数 45→13，**残留全部来自 `app/schemas/cube_window_schema.py`（WP5 边界外，本单不动）**。
- CHANGELOG：`git log --merges --first-parent bf00e4a10..origin/master | wc -l` = **14**；0.1.6 节条目 = **14**。
