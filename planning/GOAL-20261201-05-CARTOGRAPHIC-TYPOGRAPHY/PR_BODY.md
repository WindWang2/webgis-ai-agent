# PR: feat(cartography): measured multilingual typography, annotation layout and cross-format publication harness

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261201-05 专业地图文字排版、注记与跨格式出版 Harness。
- Baseline：`origin/master @ bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`（2026-12-02 复核，无漂移）。
- Dedup：最终 fetch 后 open PR 为 #2314、#2316、#2317、#2318、#2319、#2320。#2314 的属性表文件全部回避；#2316 的诊断词表/目录/exporter 与 #2317/#2320 的 OpenAPI 快照均为 additive 重叠，已记录 mechanical-union 边界；#2318/#2319 无本线生产文件重叠。未修改、关闭或合并其他 PR。

## 根因与证据（Problem Evidence）

1. `app/services/design_specs/preview.py` 以错误签名调用 `font_resource_status(font_id)`，design-spec 的 typography 没有进入真实纸面 CAS。
2. `app/lib/cartography/label_typography.py` 与 `frontend/lib/label-geometry.ts` 仍用 CJK 1em/其他 0.6em 估算，缺字、组合字符、CJK 数字单位与真实字体 advance 没有统一权威。
3. `frontend/lib/export/pdf-font.ts` 曾仅凭 TTF magic 缓存字体，cmap 有效但不可注册的字节会毒化整场导出。
4. `app/lib/cartography/export_acceptance.py` 的严格门禁曾接受空白/截断 PNG、无绘制 PDF、未使用图片资源与空 SVG。
5. G34 图例、标题、比例尺、指北针和注记的 halo、letter spacing、ascent/descent、overflow 与诊断没有完整进入同一 preview/export 语义。

## 改动清单（Architecture & Files）

- 新增固定字体权威：SHA-256 pin、cmap/hmtx 实测、OFL 许可、bounded LRU、16k 文本/4MiB 字体上限、可复现前后端 advance manifest。
- Python/TS 实测排版孪生：grapheme、CJK 标点、数字单位、多行、最小字号、ellipsis、baseline、halo、rotation、letter spacing、线性 packing 与 typed `invalid_metrics`。
- 既有 `layout.labels` 确定性碰撞通道接入实测度量，保留 legacy 默认；补 priorities/locks/obstacles/hidden/stale 与 missing-glyph 统计。
- design-spec → print-layout propose/apply 桥接修复；标题、副标题、图例、比例尺、指北针、数据来源与 Atlas 页面共用 inspect/preview/apply/undo/CAS。
- PDF 字体完整性校验、真实注册回执、footer 缺字披露与失败重试；SVG/PDF/PNG 严格非空/内容验证。
- 注册 `invalid_metrics` 权威诊断；纸面 preview/export 与浏览器 SVG 对 error 诊断明确阻断。
- 三个既有 print-template save/apply 排版档案真实跑通 preview + SVG/PDF/PNG。
- 新增共享 manifest、字体/排版/碰撞/安全/旅程/性能测试、浏览器旅程与文档；刷新 13 行 additive OpenAPI 快照。

关键不变量：MapSpec、ToolRegistry、PublicationIR、renderer、acceptance/remediation、CAS/locks/undo 仍为唯一权威；不新增 renderer、LabelPlan、模板库或验收引擎。

## 验证命令与输出摘要（Test Evidence）

- `.venv/bin/python -m pytest tests/cartography -o addopts= -q` → **5 failed, 4373 passed, 6 skipped, 2 xfailed, 1 xpassed**（151.26s）。5 个失败均在干净 `origin/master` archive 逐条复现：scale corpus 缺 `spec`、component variant v3/default、v4 count 24 vs 23、v4 bidirectional coverage、label-authoring 2.3 vs 2.1。
- Frozen HEAD 后端专项 → **314 passed ×2**（14.28s / 14.17s）。
- Frozen HEAD 前端专项 → **161 passed ×2**（10.17s / 9.76s）。
- 三模板真实 preview + SVG/PDF/PNG 旅程 → **3 passed**。
- `tests/unit/design_specs tests/integration/test_g34_direct_authoring_journey.py` → **110 passed**。
- `tests/quality/test_api_compatibility.py` → **15 passed**；唯一快照增量是 `SetLayoutIntent.labels`，0 breaking changes。
- `PI_JOURNEY_E2E=1 ...test_pi_g34_print_layout_journey.py` → **1 passed / 24.23s**（真实 vendor Pi、受控 LLM、HTTP、真实 SVG/PDF/PNG）。
- `pnpm exec playwright test e2e/journeys/j54-print-layout-direct.journey.ts --workers=1` → **2 passed**（明/暗 mock-API 浏览器车道）。
- `pnpm exec vitest run --maxWorkers=1` → **53 failed, 6709 passed, 1 expected fail**。唯一分支新增失败是默认图例框加大后 overlay 测试仍期待旧 y=186；改为 y=155 后该文件 **18 passed**。其余 **52 failures / 12 files** 与 untouched baseline 一致。
- `pytest tests/benchmarks/test_typography_perf.py -m perf --no-cov -q` → **3 passed**。100/1k/10k p50/p95：14.19/104.25ms、163.54/197.80ms、2165.53/2219.28ms；10k JSON 1,220,093 bytes；font cache 256/256。
- 独立 reviewer 在 frozen `fdf96ac99` 上复跑：后端 **367 passed**、前端 **90 passed**；16k wrapping 约 Python 251ms / TS 521ms。
- `python scripts/generate_cartographic_font_metrics.py --check` → exit 0，两份 manifest 均 92,433 bytes。
- Changed-file Ruff、ESLint、`git diff --check` → exit 0。
- `bash scripts/ci-local.sh --fast` → exit 1，仍是基线已有 26 条无关 Ruff（5 E741、19 F401、2 F841）。
- `python -m mypy` → exit 1，仍是基线 `app/core/tenancy.py:149` 缺注解。
- `pnpm run typecheck` 与 `NEXT_TELEMETRY_DISABLED=1 pnpm build` → webpack 编译成功（27.9s），随后 exit 1/2，仅 #2314 所属 `j28-query-views.journey.ts:26,31,32` 的 3 个既有类型错误。
- 关键 Oracle 连续两遍一致：frozen 后端 314 passed ×2、前端 161 passed ×2。

## Review 意见与清偿（Independent Review）

- Reviewer：独立 `general-purpose` subagent，非实现者；frozen HEAD `fdf96ac990709fadbd3c4e2cdbd5ab3029aceb10`；结论 **SHIP**。
- 计数：**P0 ×0 / P1 ×0 / P2 ×0 / P3 ×1**。
- R1/R2 全部 P0/P1/P2 已修复并复验，覆盖 blank artifact、overflow、browser measured profile、PDF cache/coverage、token parity、text bounds、legend cap、halo/vertical metrics、quadratic wrapping、strict PNG/PDF、TTF registration、keycap fallback、metric validation、diagnostic vocabulary 与 preview/export blocking。
- 未清偿 P3：Python/TS 直接 `measureLabelLayout("A\r\nB")` 的 metadata/visibleText 对 CRLF 归一化不同；生产 wrapping 已正确归一化，不影响出版输出。 frozen SHIP 后不再改代码，记录 follow-up：Python explicit lines 使用 `re.split(r"\r\n|\r|\n", text)` 并补孪生回归。
- 已接受限制：live MapLibre 仍默认远程 demo glyph URL；离线确定性覆盖固定纸面/SVG/PDF 路径。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：`layout.print_layout`、`layout.labels` 与 measured profile 均为 additive/opt-in；旧 MapSpec 与无 profile 调用保持 legacy 路径及 frozen goldens。无 DB migration。
- 回滚方式：revert 本线 feature commits；不要删除 bundled font/OFL，不要回滚用户 MapSpec、locks、checkpoints 或 artifact ledger。measured profile 不启用时自动回到旧估算路径。
- 残余风险：不做完整 OpenType shaping/kerning 或完整 UAX #29；live glyph 离线服务未实现；基线 CI/typecheck 红项与 #2316/#2317/#2320 的 additive 合并冲突需在集成时机械合并。

## Out of Scope

- 不改纸面直接编辑手势、模板库、LabelPlan、地图 renderer、成图验收引擎。
- 不改属性表/#2314 文件、Pi host、文件下载/交付、算法或数据就绪主权。
- 不改 vendor/pi tracked 内容，不修改 CI，不自动 merge，不等待线上 CI。

CI: not_waited
