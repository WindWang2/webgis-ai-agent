# PLAN — GOAL-20261205-P2（执行记录式）

六个工作包顺序执行；每包「单一改动 → 亲自验证 → 记账」。以下为各包的最终改动面与验证口径。

## WP1 Vitest（delivery-dialog NaN + i18n）

- `frontend/lib/hooks/use-dialog-focus.ts`：延迟初始聚焦加容器内焦点守卫（根因修复，DECISIONS #1）。
- `frontend/lib/hooks/use-dialog-focus.integration.test.tsx`：+1 fake-timers 回归。
- `frontend/components/data-delivery/delivery-dialog.test.tsx`：+5 形态参数化用例（NaN/Infinity/负数/小数/字母）。
- i18n 缺键：本基线不存在（`7095f4c9e` 已修），零改动。
- 验证：该两文件 17 passed；delivery-dialog 连续 6 遍全绿（修复前 flake ~1/6）；全量 `test:ci --maxWorkers=2` 见终验。

## WP2 文档死链

- `planning/GOAL-20261204-P1-BASELINE-GREEN-DOCS-TRUTH/REVIEW.md`：1 行改写（守卫 oracle 自述去字面量）。
- 验证：`pytest tests/test_docs_no_absolute_file_links.py` 2 passed；file 协议绝对链接 grep 0 命中。

## WP3 制图闭环门

- `app/lib/cartography/catalog_docs.py`：脚注与 docs 真值同步（#1726 svg_marginalia 事实）→ 再生成后 5 doc 零漂移、`--check` 绿（component-catalog.md 因新增模板合法更新：113 变体模板行 + exploration_chart_panel 节）。
- `app/lib/cartography/component_templates.py`：+3 ComponentTemplate（default/category/range）。
- `tests/cartography/test_component_variants_v4.py`：计数 23→24 + 注释。
- `tests/cartography/test_carto_ir_corpus_v1.py`：排除集 + scale_portrayal_cases.json（G27 语料，勿动）。
- 验证：catalog_docs + v3 + v4 + corpus + scale_portrayal_corpus_parity = 40 passed。

## WP4 CI 环境

- `.github/workflows/production.yml`：test-backend / cartography-smoke / nightly-matrix / order-randomization 四处 apt 扩 `librsvg2-bin poppler-utils gdal-bin`（沿用既有步骤写法）。
- `tests/unit/test_data_fabric_adapters.py`：real-services PostGIS 用例 profile 显式 `allow_private=True`（DECISIONS #12）。
- `tests/unit/temporal_media/test_routes.py`：fixture 角色 user→editor（DECISIONS #13）。
- 验证：YAML safe_load ×3 OK；ruff 0；环境型四套件 164 passed / 1 skipped；SSRF 安全用例 74 passed（1 既有基线红与本次无关）；SSRF 两态机制实证。

## WP5 j9 e2e（三步修复单全落地）

1. 诊断柄：`asset-manager.ts` 挂 dev-only 只读 `window.__scene3dManager`（describe/pick/lastMvp/eye/frameStats/budgetUsage）。
2. 根因：`scene-camera-bridge.ts`（新）+ `terrain-governance.ts` `applySpecTerrain3D`（新）+ map-panel 两挂载点 + `asset-manager.ts` settle 补帧。vitest 回归：scene-camera-bridge.test.ts（4 用例）、terrain-governance.test.ts（+4）、scene3d-manager.test.ts（+1）、scene3d 全套 135 passed。
3. journey：两态取证断言（DECISIONS #9），retries 保持 0。
- 验证：j9 单跑 ×2 绿（7.9s/7.2s）；smoke 全套 ×2（见终验）。

## WP6 共享台账补账

- `.goal-loop-ledger.md` 文末追加「补账 — 2026-11-26 → 2026-12-04 波次」节：40 完结行 + 节头 + 核验行 = 52 行纯插入；PR 号经 `gh pr list --state merged` 权威映射。
- 验证：新增行数 40 = 无记录目录数 40；`git diff` 零改写既有行。

## 终验清单（Oracle 逐条）

见 PR body「验收命令与结果」；关键验证（test:ci、smoke）各跑两遍。
