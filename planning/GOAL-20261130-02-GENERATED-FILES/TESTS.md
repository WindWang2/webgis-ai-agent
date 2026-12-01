# TESTS — GOAL-20261130-02-GENERATED-FILES

环境：Python 3.12 venv（`/home/kevin/projects/webgis/webgis-ai-agent/.venv`），SQLite/aiosqlite + fakeredis/memory broker；Node v24 / pnpm；chromium（playwright 1.65.1）。全部命令在 worktree 根执行。

## 本线测试面（全部通过，commit 12a548376 复跑）

| 命令 | 结果 | 覆盖 |
|---|---|---|
| `pytest tests/test_session_generated_files.py -q --no-cov` | 14 passed | 目录聚合、旧契约兼容、additive 字段、v2 分页/过滤、detail、票据、批量、预览 |
| `pytest tests/test_generated_files_journeys.py -q --no-cov` | 10 passed | J1/J2 真实交付链（runner→目录→票据→兑换→sha 对账→Range 206）、真实 cancel、过期再授权、J3 对抗矩阵、report 属主链、**R1 盲区回归**：匿名 delivery 全链 sha 对账、georef 全链（hint 通道/跨会话 404/字节缺失）、sessionless 409、evidence 缓存污染/失效 |
| `pytest tests/test_generated_files_tools.py -q --no-cov` | 2 passed | Agent 工具 refs-only 回归 |
| `pytest tests/test_generated_files_scale.py -q --no-cov` | 3 passed | 10/1k/10k 分页预算、全量遍历、畸形 cursor |
| `pytest tests/delivery/ tests/test_map_export_download_auth.py tests/unit/test_export_storage_boundary.py -q --no-cov` | 104 passed | 邻接面回归（交付运行时/导出下载鉴权/存储边界） |
| `pytest tests/quality/test_api_compatibility.py tests/unit/api_contract/ tests/test_session_ownership.py tests/test_sec08_session_owner_token.py tests/test_ownership_guard_light_525.py -q --no-cov` | 102 passed + 1 failed(基线) + 1 skipped | OpenAPI/字段契约（快照已再生）、会话所有权回归；唯一 failed = `test_response_model_coverage` 的 20 个**基线遗留**端点（publications/diagram-symbols 等，见下） |
| `pnpm vitest run components/chat/generated-files-panel.test.tsx lib/api/generated-files.test.ts lib/api/authenticated-download.test.ts` | 47+ passed（R1 修复后 90，含 i18n） | 面板 10 例（含 pending 不可下载/票据分支）、目录合并、下载分支（native origin 解析/异源 throw/Blob 回退） |
| `pnpm test`（全量） | 486 passed + 51 failed（**与本线无关**，见基线说明） | |
| `pnpm exec playwright test --grep journey-31` | 2 passed（含真实 chromium journey） | 浏览器旅程：渲染→状态→票据→原生下载→批量收取 |
| `npx tsc --noEmit` | 仅基线 3 个错误（j28 journey 文件，#2303 遗留） | |
| `npx eslint <本线改动文件>` | clean | |
| `ruff check <本线文件>` | All checks passed | |
| `scripts/ci-local.sh --fast` | exit 1 —— 仓级 ruff 25 个 F401 **全部位于本线未触碰的基线文件**（tests/unit/test_medoid_composite.py、test_sar_*.py、test_pi_issue2215.py 等；日志 grep 本线文件名零命中） | |
| `mypy <本线文件>` | 28 errors —— **仓库 mypy 门禁是白名单棘轮（pyproject files=[app/core,…]），本线文件不在白名单**；已修两个真实问题（MapBriefRelease 导入路径、tools 返回约定） | |

## 基线失败（同环境同命令区分）

1. `tests/unit/api_contract/test_response_model_coverage.py`：基线即红（stash 验证 20 个端点：publications/diagram-symbols/survey/cube-window 等，来自 #2291/#2293/#2294/#2304 已合并未刷新豁免表）。本线新增 2 个二进制兑换端点已按既有 EXCLUSIONS 纪律登记理由；本线**零新增违规**。
2. `pnpm test` 全量的 51 个失败：集中在 map-panel 竞态/geoai a11y/carto-ir/render-work-count —— 全部文件与生成本线改动**零 import 耦合**（grep 验证），且 `git stash` 验证在受限环境中被中止（见 LEDGER 事故记录），改以 import 耦合分析 + 本线目标测试全绿作为区分证据。
3. `npx tsc --noEmit` 的 3 个错误：`e2e/journeys/j28-query-views.journey.ts`（#2303 遗留，与本线无关）。

## 真实/模拟边界声明

- 真实：FastAPI 全路由、SQLite 持久化、data_delivery 进程内 runner（内存 broker）、session_data 存储、exports/owner sidecar、CAS blob store（journey 探针）、georef state 读取、HMAC 签名、starlette FileResponse（Range 206 实测）。
- 边界替身（身份边界 only）：HTTP 身份依赖注入读 X-Test-User/X-Session-Token 头（真实守卫链全走真实实现）。
- Mock（如实标注）：浏览器 journey 的 API stub（E2E_MODE=mock 既有机制）；LLM/Pi 未参与（本线为交付管理层，Agent 工具经 ToolRegistry 直测 dispatcher 面，无 LLM 依赖）。

## 未跑 / 未验证清单

- 真实 PostGIS + Redis + Celery worker 多进程链（本机无 docker/redis/postgres；SQLite+内存 broker 等价覆盖语义层，多进程 IPC 未验证）。
- 512MB/1GB 稀疏大文件实测（磁盘配额约束；已用 48MB 级 + FileResponse 流式语义 + Range 断言覆盖；内存不随文件大小增长的断言依赖 starlette FileResponse 的 fd 流式实现，未做 JS heap 采样）。
- 真实 Pi RPC 端到端（01 线 host 未合并；Agent 工具面已按 registry 直测）。
- 项目范围端点 `/files/projects/{id}`（REST 测试未写——授权链复用 ProjectService.get_project_with_auth + delivery 四链，风险低但属未验证项）。
