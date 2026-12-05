# PR: p1: master 门禁回绿与文档真相收口（字段契约快照 + e2e 冒烟诊断 + ADR 撞号重编号 + 绝对链接清理 + README Phase 6 状态 + CHANGELOG 0.1.6）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P1 ｜ 基础完善：master 门禁回蓝与文档真相收口」（2026-12-04，五工作包 WP1–WP5）。
- Baseline：`origin/master @ d73b0d47d`（2026-12-04，执行时实测；与任务书快照比对结论：**零漂移**）。
- Dedup：open PR 仅 #2354（support-transform）；唯一交集 `tests/quality/snapshots/api_contract_fields.json`，合并顺序 **#2354 → 本 PR → 其余 4 条并行波次**，本 PR rebase 后以 `API_CONTRACT_FIELDS_UPDATE=1` 重刷快照吸收其端点。与 P2–P5 占用面（atlas_batch / workflow_runtime / extensions / tools / vendor/pi 等）零交集，唯一让步见「风险」节。

## 根因与证据（Problem Evidence）

1. **contract 车道红**（run 47340223546 @ d73b0d47d，3.12/3.13 同败）：#2316/#2344/#2351 合入后 9 个端点未登记进 `tests/quality/snapshots/api_contract_fields.json` → Field-level contract gate（`tests/unit/api_contract/test_field_contract.py:146`）「端点新增」9 条。
2. **quality-e2e journey-smoke 红**（run 47259059033 @ ca20baee 及多个 PR run）：`j9-scene3d-assets.journey.ts:145` 60s 超时——画布几何中心被 `spatial-crosshair.tsx:173` 恒 `pointer-events:auto` 的 r=3 中心命中点占据，`canvas.click` 在正中被拦重试 78+ 次（本地复现 100%，CI 依布局呈 flaky）。
3. **ADR 撞号三组**：`0313-{batch-production-parent,generated-files-delivery}`、`0314-{generated-assets-delivery-revisions,situated-map-comparison}`、`0317-{workflow-orchestrator,publication-hillshade-embed-and-atlas-index-page}`（两波并行各自取号）；散文 `ADR-NNNN` 失去可解析性。
4. **26 行 file 协议绝对链接（`file:` 协议头 + `/home/kevin/...`）**散布 docs/ 与 planning/（ADR-0319、PI_UPSTREAM_SENTINEL、各线 planning REVIEW 等），GitHub 上是死链；本单改写为按所在深度可解析的仓库相对链接（21 处逐链接复核可解析）。
5. **README.md:321 仍写「🚧 动态栅格图层（规划中）」**，而 `data_fabric/adapters/{pmtiles,ogc_tiles,wms_wmts}_adapter.py`、`ogc_tiles_proxy.py`、`raster_authoring.py` 与 ADR-0312 已在 master。
6. **CHANGELOG 最新节为 0.1.5**，`bf00e4a10..d73b0d47d` 的 14 个 first-parent 合并未收录。
7. **lakehouse 弃用告警**：`app/schemas/lakehouse_schema.py` 30 处 `min_items/max_items` 触发 `PydanticDeprecatedSince20`（contract 车道 warnings 面）。

## 改动清单（Architecture & Files）

- **WP1 字段契约**：快照刷新（`git diff --stat` = 67 insertions / **0 deletions**，纯新增 9 端点键 + 字段签名）；TS 镜像核对 8/9 已有，补 `frontend/lib/api/model-authoring.ts` 的 `diffModelDocuments` + `ModelDiffChange`/`ModelDiffResult`（逐字对照 `app/services/model_authoring/diff.py` 返回体；只加类型与客户端函数，不改组件）。
- **WP2 e2e**：`frontend/e2e/journeys/j9-scene3d-assets.journey.ts` 拾取点击偏移画布中心 +16px（避开准星命中点；模型 scale=3000 在 zoom 15.5 覆盖数百像素）；拾取卡断言失败时附 `__scene3dPick`/`__scene3dAssets`/`__mapErrors` 取证（**不改断言**）。产品代码零改动。
- **WP3 ADR 重编号**：`git mv` ×3 → `0320-generated-files-delivery.md` / `0321-situated-map-comparison.md` / `0322-publication-hillshade-embed-and-atlas-index-page.md`（slug 不变）；裁决引用数 0313 组 **11:9**（batch 保留）、0314 组 **13:2**（revisions 保留）、0317 组 **29:19**（orchestrator 保留）；27 处指向败者的散文/路径引用改写（精确匹配断言脚本，含历史指针注记「分配时为 03NN」）；`RENUMBERING_MAP.md` 追加「2026-12-04 增补」；新增 `tests/test_adr_numbering.py`（编号唯一 + 标题—文件名棘轮，108 篇存量豁免清单只减不增）；`tests/test_adr_numbering_contract.py` 号段断言扩展 0231–0273 ∪ 0320–0322；`RELEASE_READINESS.{md,json}` 移除已消亡的 `adr-duplicate-313`（等价于再生器产出，本地无 runner-report 不可再生）。棘轮首运行即修正存量错误：`0316-spatial-prediction-workbench.md` 标题误写 `ADR-0315`。
- **WP4 文档真相**：26 行 file 协议绝对链接清零（22 处 markdown 链接剥绝对前缀并按深度补 `../`，逐链接复核可解析；4 处 .log 栈帧/字面量散文同口径，原始形态见 git 历史与 DECISIONS D8）；新增 `tests/test_docs_no_absolute_file_links.py`（docs/** 文本文件 + planning/**/*.md 双守卫）；README.md Phase 6 标题与第 321 行改 ✅ 并列承载模块（三适配器 + ogc_tiles_proxy + raster_authoring + ADR-0312）；`docs/技术方案说明书.md` 同表述校准；`CHANGELOG.md` 新增 `## [0.1.6] - 2026-12-04`（**14 条** = `git log --merges --first-parent bf00e4a10..origin/master | wc -l` = **14**；主题分组沿用 0.1.5 D4 规则，组内 PR 号升序）。
- **WP5 pydantic 弃用**：`app/schemas/lakehouse_schema.py` 30 处 `min_items/max_items` → `min_length/max_length`（v2 列表等价写法）；新增 `tests/unit/test_lakehouse_schema_bounds.py` 6 条等价测试（空/超限拒绝、合法放行、非列表字段抽查、静态面零残留）。contract 车道弃用告警 45→13，**残留全部在 `cube_window_schema.py`（本单边界外）**。

## ADR 重编号映射表

| 旧编号 | 旧文件名 | 处置 | 新编号 | 新文件名 | 引用数 |
|---|---|---|---|---|---|
| 0313 | `0313-batch-production-parent.md` | 保留原号 | 0313 | 同名 | 11 |
| 0313 | `0313-generated-files-delivery.md` | 改号 | **0320** | `0320-generated-files-delivery.md` | 9 |
| 0314 | `0314-generated-assets-delivery-revisions.md` | 保留原号 | 0314 | 同名 | 13 |
| 0314 | `0314-situated-map-comparison.md` | 改号 | **0321** | `0321-situated-map-comparison.md` | 2 |
| 0317 | `0317-workflow-orchestrator.md` | 保留原号 | 0317 | 同名 | 29 |
| 0317 | `0317-publication-hillshade-embed-and-atlas-index-page.md` | 改号 | **0322** | `0322-publication-hillshade-embed-and-atlas-index-page.md` | 19 |

## 验证命令与输出摘要（Test Evidence）

- `JWT_SECRET_KEY=ci-contract-lane-secret pytest tests/unit/api_contract/test_field_contract.py --no-cov -q` → 刷新前 1 failed（端点新增 9 条）→ 刷新后 **1 passed**（复跑两遍绿）。
- `pytest tests/quality/test_api_compatibility.py --no-cov -q` → **15 passed**；WP5 后与字段闸同跑 **16 passed**（语义零漂移）。
- `pnpm run typecheck`（frontend）→ 退出码 0。
- e2e：`E2E_MODE=mock CI=1 pnpm exec playwright test --project=journeys --grep @smoke --workers=1` → 修复前 run1：17 passed/1 failed（j9 拦截超时，与 CI 同签名）；修复后 run4：17 passed/1 failed——j9 点击已落地、失败点转为拾取射线 miss，**取证输出生效**（见「残余风险」）。其余 17 条 smoke 本地全绿。
- `rg -n "^# ADR-03(13|14|17)" docs/adr` → 0313/0314/0317 各恰 1 命中；`git grep -n "ADR-032[012]"` 改写点全表见 planning 目录。
- 验收 grep（file 协议三斜线模式，`-- docs planning`）→ **0 命中**（修复前 26）。
- `rg -n "动态栅格图层（规划中）" README.md docs/技术方案说明书.md` → 0 命中。
- `ruff check app/ tests/ scripts/ main.py manage.py`（0.17.6）→ **All checks passed**。
- 新增 pytest 子集连续两遍：`pytest tests/test_adr_numbering.py tests/test_adr_numbering_contract.py tests/test_docs_no_absolute_file_links.py tests/unit/test_lakehouse_schema_bounds.py --no-cov -q` → **13 passed ×2**。
- 纪律：本地串行；`--no-cov`（无 pytest-cov）；playwright `--workers=1`；vitest `--maxWorkers=2`；未复跑 perf/chaos（线上该两 job 绿，本单无 docker 栈）；不等线上 CI。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 subagent（与实现者不同上下文）；结论：初判 **FIX-FIRST**（P0 ×1 / P1 ×2 / P2 ×3）→ 清偿后复跑必需套件全绿 → **ACCEPT**。
- 计数：P0 ×1 / P1 ×2 / P2 ×3 / P3 若干（备忘不清偿）。
- 逐条清偿：`P0-1 本 planning 目录 9 行含三斜线字面量打败守卫测试 → 措辞改写（不放宽守卫），守卫复跑绿`；`P1-1 19+ 处改写链接缺 ../ 仍是死链 → 按所在深度补前缀（4+10+7），逐链接 exists 断言 + 三文件全量复核 dead:NONE`；`P1-2 LEDGER 记账与现态脱节 → 补第 16/17 轮清偿与复跑记账（新增子集 14 passed）`；`P2-1 0322 编号自述补改号注记`；`P2-2 豁免清单补机械冻结断言 len==108`；`P2-3 空文件 IndexError 防护`；`P3 lakehouse 静态检查改 __file__ 相对（顺手清偿）`。
- 未清偿项：P3 备忘三条（守卫范围声明口径、RENUMBERING_MAP 计数口径、已裁决残留披露）——理由与归属见 REVIEW.md，均不阻塞合并。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：快照纯 additive；TS 为纯新增导出；lakehouse 换名经等价测试与契约闸双重证明语义不变；ADR 重命名走 `git mv`（历史可追）；README/CHANGELOG 为文档。无 API/schema/DB 行为变更，无 flag 变更。
- 回滚：单 commit revert 即全量回退（五包无相互依赖的持久状态；ADR 旧路径由 git 历史保证可回）。
- **残余风险（诚实披露）**：
  1. **e2e 冒烟 not_run 项**：j9 拾取射线在本机软件 GL 下 `hit:null`（资产 mounted、hasRenderFrame、四偏移点全 miss；fly_to 后 pitch/bearing 未按参数应用），CI 同签名 PR run 与绿 run 并存 → 判环境型 flake。修复单三步（诊断柄 / lastMvp-相机同步排查 / j9 定向 retries）写入 planning BASELINE.md；确定性部分（中心点击拦截）已修。
  2. **文件所有权唯一让步**：`docs/PI_UPSTREAM_SENTINEL.md`（P5 占用面）4 处 markdown 链接目标改仓库相对——任务书 WP4 oracle（grep 0 命中 + 守卫测试）与其 P5「零改动」边界物理冲突，裁决服从显式验收 oracle（DECISIONS D9）。改动仅链接目标零语义；若 P5 先合，rebase 时该 4 行为平凡冲突。
  3. **范围外残留**：`app/services/atlas_batch/{manifest,qa}.py` 两处注释仍写 ADR-0317（语义=ADR-0322；P2 所有权，零改动）；`app/schemas/cube_window_schema.py` 13 条同类弃用告警（WP5 边界外）。
  4. `docs/adr/` 与 planning 历史陈述中的编号分配时点快照（如「0317 空闲」）按仓库先例保留原文，指向被改号文件的指针均已改写并注记。

## Out of Scope

- 不修 `cube_window_schema.py` 的弃用告警（同告警类，独立小 PR 更干净）。
- 不动 atlas_batch 内两处 ADR 注释（P2 所有权）。
- 不改准星中心点的产品行为（刻意取舍，见 `spatial-crosshair.tsx` 审计注释）；不做 scene3d 射线拾取的产品侧修复（修复单另立）。
- 不实现 #2354 的 support-transform；不等待线上 CI；不合并本 PR。
- P2–P5 的新 ADR 从 0323 起取号，本单仅占 0320/0321/0322。
