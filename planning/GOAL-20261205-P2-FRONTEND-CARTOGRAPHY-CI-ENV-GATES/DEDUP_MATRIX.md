# DEDUP_MATRIX — 并行波次占用面避让（本单零越界）

任务书并行面（P1/P3/P4/P5 所有权）与本单实际改动逐项对照：**交集为空**。

| 面 | 所有者 | 本单是否触碰 | 实证 |
|---|---|---|---|
| `app/api/**` | P1 | 否 | `git diff --name-only origin/master...HEAD` 无 |
| `migrations/**` | P1 | 否 | 同上 |
| `CHANGELOG.md` | P1 | 否 | 同上 |
| `tests/unit/api_contract/**` | P1 | 否 | 同上 |
| `scripts/debt_ratchet*` | P1 | 否 | 同上 |
| P1 的 11 个 assertless 测试文件（cartography/multiscale、data、data_fusion_authoring、gis、gis_harness 等） | P1 | 否 | 本单只动 test_carto_ir_corpus_v1.py / test_component_variants_v4.py / test_data_fabric_adapters.py / temporal_media test_routes.py，均不在其列 |
| `app/api/routes/atlas_jobs.py` | P3 | 否 | 同上 |
| `frontend/components/atlas/**` | P3 | 否 | 同上 |
| `frontend/messages/*/atlasGrid.json` | P3 | 否 | 同上 |
| `frontend/lib/i18n/messages.ts` | P3 | 否（i18n 缺键在基线上不存在，无需补键） | 同上 |
| `frontend/e2e/journeys/j63-*.ts` | P3 | 否 | 同上 |
| `frontend/e2e/helpers/registry.ts` | P3 | 否 | 同上 |
| `app/services/chat/**`、`app/tools/**` | P4/P5 | 否 | 同上 |
| `app/extensions/**`、`scripts/pi_doctor.py` | P4/P5 | 否 | 同上 |
| `frontend/package.json`、`pnpm-lock.yaml`、`eslint.config.mjs`、`playwright.config.ts` | 本单零依赖变更 | 否 | 同上 |

## 本单实际改动面（git diff --name-only origin/master...HEAD）

**产品代码（4）**：
- `frontend/lib/hooks/use-dialog-focus.ts`
- `frontend/lib/map-kit/scene3d/asset-manager.ts`
- `frontend/lib/map-kit/scene3d/scene-camera-bridge.ts`（新）
- `frontend/lib/map-kit/terrain-governance.ts`
- `frontend/components/map/map-panel.tsx`

**测试（8）**：
- `frontend/lib/hooks/use-dialog-focus.integration.test.tsx`
- `frontend/lib/map-kit/scene3d/scene-camera-bridge.test.ts`（新）
- `frontend/lib/map-kit/scene3d/scene3d-manager.test.ts`
- `frontend/lib/map-kit/terrain-governance.test.ts`
- `frontend/components/data-delivery/delivery-dialog.test.tsx`
- `tests/cartography/test_carto_ir_corpus_v1.py`
- `tests/cartography/test_component_variants_v4.py`
- `tests/unit/test_data_fabric_adapters.py`
- `tests/unit/temporal_media/test_routes.py`

**生成文档/后端生成器（7）**：
- `app/lib/cartography/catalog_docs.py`
- `app/lib/cartography/component_templates.py`
- `docs/cartography/renderer-parity-matrix.md`（0 diff，`--check` 锚定）
- `docs/cartography/component-catalog.md`（生成更新：模板 +3）

**CI / 文档 / 台账**：
- `.github/workflows/production.yml`
- `planning/GOAL-20261204-P1-BASELINE-GREEN-DOCS-TRUTH/REVIEW.md`（1 行）
- `.goal-loop-ledger.md`（纯追加）
- `planning/GOAL-20261205-P2-FRONTEND-CARTOGRAPHY-CI-ENV-GATES/**`（本目录）

（最终以 `git diff --name-only origin/master...HEAD` 终验输出为准；如 rebase 后 master 前移，先重核本表。）
