# TESTS — GOAL-20261129-04（全部本地实跑）

环境：worktree `/home/kevin/projects/webgis/webgis-carto-actionable-acceptance-20261129T163658Z`，
主仓 venv Python 3.12.15，pytest-xdist `-n 2`，`OMP/OPENBLAS/MKL=1`。
前端 vitest（worktree 独立 pnpm 安装）、tsc、eslint；Playwright Chromium（~/.cache/ms-playwright）。

## 后端（退出码 0 = 全部通过）

| 命令（工作目录 = worktree 根） | 结果 | 时间 |
|---|---|---|
| `pytest tests/cartography/`（全量，--no-cov，xdist -n2） | **4239 passed / 5 failed（= master 基线，见 BASELINE.md）/ 6 skipped / 2 xfailed / 1 xpassed** | 91s |
| `pytest tests/cartography/test_remediation_planning.py tests/cartography/test_acceptance_required_components.py` | 31 passed | 4–8s |
| `pytest tests/cartography/test_remediation_service.py` | 9 passed | 4.5s |
| `pytest tests/cartography/test_remediation_export_loop.py` | 5 passed（含真实 dispatcher→pdf→verify→lineage→verified 链） | 8s |
| `pytest tests/cartography/test_remediation_journeys_chengdu.py` | **6 passed（J1 全链/J2 锁与 undo/J3 对抗）** | 9s |
| `pytest tests/cartography/test_acceptance_projection.py … test_acceptance_tools.py`（#2295 七件套回归） | 278 passed（WP1 后）/ 302 passed（WP4 后，含 visual_repair 回归） | 8–10s |
| `pytest tests/unit/tools/test_acceptance_tools.py tests/unit/gis_harness/test_cartography_acceptance_endpoint.py` | 17 passed | 5.4s |

## 前端

| 命令（工作目录 = worktree/frontend） | 结果 |
|---|---|
| `vitest run components/sidebar/project/acceptance-panel.test.tsx` | 12 passed |
| `vitest run lib/api/cartography-acceptance.test.ts` | 9 passed |
| `vitest run lib/cartography/frame-observation.test.ts` | 10 passed |
| `vitest run tests/e2e-lanes/changed-lanes.test.ts`（journey registry 门） | 19 passed |
| `tsc --noEmit` | 0 新错误（2 个 BASE 既有 mdast-util 模块缺失错误，见 BASELINE.md） |
| `eslint`（本线全部触及文件） | 0 错误 0 警告 |

## 真实栈旅程（浏览器 + 后端 + Chromium）

- 后端：worktree HEAD 代码，`uvicorn app.main:app --port 8011`，`DATABASE_URL=sqlite:////tmp/wt04-backend.db`，`USE_REDIS=false`，**`GIS_MANIFEST_STRICT=0`**（见下「基线披露」），health 200。
- 种子（全部经真实 HTTP）：admin 登录 → `webgis_project_init` → `webgis_layer_upsert`×2（学校点/区级统计 legend_spec）→ `POST /chat/sessions/{sid}/mapspec/mutations` patch_component×3（title/north_arrow/scale_bar 同槽位）→ 会话 `cdu-e2e-0001` rev 6，验收 blocking=`layout:required_component:legend`。
- j19 真实浏览器旅程：Playwright Chromium → Next 前端 → 真实 API。结果与编译问题见下方披露。

## 性能有界证据（J1 journey 内实测断言）

- plan（128 层规模外真实成都 5 组件 spec）< 10s（实测亚秒级）；apply（2 个顺序 CAS 提交）< 20s。
- mutation 数有界：一次 apply 的提交数 = 可执行候选数 ≤ MAX_CANDIDATES=12；计划数 ≤4 FIFO；决策 ≤16。

## 基线披露（非本线问题，如实记录）

1. `GIS_MANIFEST_STRICT=1` 时后端**无法启动**：14 条 dangling capability（paper_scale×3 / diagram_symbol×4 / scenario×7）——与 #2298 PR 正文披露完全一致，当前 HEAD 实测仍在。均属他线 capability（scenario=情境线、diagram_symbol=#2287 线、paper_scale=.scale 线），不在本线 ownership。浏览器旅程用文档化逃生门 `GIS_MANIFEST_STRICT=0` 启动；**这不构成生产 strict 口径的通过声明**。本线单元/集成测试不受该门影响（pytest conftest 环境）。
2. Pi bundled rpc-entry 未构建（vendor/pi dist 缺失）→ 后端 chat 路径 fail-closed。j19 旅程不依赖 Pi runtime；Pi 面（webgis_map_remediation_plan/apply 经真实 ToolRegistry.dispatch）由 tests/unit/tools 覆盖（真 registry/dispatcher，无 Pi host 进程）。
