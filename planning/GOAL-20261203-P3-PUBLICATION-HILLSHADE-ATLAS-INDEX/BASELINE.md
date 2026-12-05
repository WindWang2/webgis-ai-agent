# BASELINE — GOAL-20261203-P3 制图出版链（晕渲嵌入 + 图集索引页）

- 基线：origin/master `ca20baee6`（2026-12-04 实测 HEAD；目标书写的 `bf00e4a10` 已前移）
- 分支：`zcode/p3-publication-hillshade-atlas-index-20261203-bf00e4a1`（worktree `../wt-p3`）
- 核对方式：`git diff --stat bf00e4a10..origin/master` 对本目标全部相关文件 **0 改动**，目标书「已核对事实」在 `ca20baee6` 全部继续成立。

## 与目标书的三处实测修正

1. **ADR-0316 已被占用**（`0316-spatial-prediction-workbench.md`，#2318 已合并）→ 本目标改用 **ADR-0322**（分配时为 0317，空闲，2026-12-04 实测 0 命中）。目标书预案「被占用则顺延并记录」即此。
2. **#2316/#2318/#2343/#2344/#2345 已全部合并**，当前无 open PR——占用面冲突清零；`requirements-dev.txt` 的 lock 冲突已随 #2345 消失。
3. **CANCELLATION_COVERAGE.md 是生成物**（文件头明示「由 `python scripts/gen_resource_certification.py` 派生，请勿手改」）→ 更新方式为跑生成器再 diff，不手改。

## 环境事实

- 复用主仓 `.venv`（Python 3.12.15，uv 管理），增量补齐 `pypdf>=7.2.0`（7.1.0→7.2.0）、`fakeredis[lua]>=2.41.0`（2.40→2.41）后与 worktree `requirements*.txt` 语义一致；WeasyPrint 70.0 渲染 smoke 通过（2273 bytes PDF）。
- 主 checkout（另一分支）requirements 与 master 差异仅 7 行版本约束，sqlalchemy/pandas/dateutil 现版本均满足 master 约束。

## 相关文件基线（目标书行号在 ca20baee6 复核为有效）

- `app/services/mixed_map_export.py:133-147`（hillshade 不可嵌入拒绝）
- `app/services/publication_export.py:11-19`（矢量 PDF 栅格省略/WeasyPrint 缺席/帧≤50 页≤A0/50MB 帽）
- `app/services/mapspec_to_svg.py:2241-2249`（`hillshade_not_vectorizable`）
- `app/services/raster_cartography_converter.py:208-211`（Horn 晕渲预渲染）
- `app/services/gis_harness/frame_products/verification.py:21,26`（OBSERVATION_MODES / verify_frame_product）
- `app/services/atlas_batch/qa.py:3-12`（四门）；`app/services/atlas_layout.py:16`（MAX_ATLAS_PAGES=20）
- `app/services/print_layout_authoring/pages.py:107-122`（页码从最终启用页序）
- `docs/cartography/RENDER_EXPORT_PARITY.md:30,62,64`（待修表述）
- `docs/quality/certifications/CANCELLATION_COVERAGE.md:92`（mapspec_to_svg 0/90，且 mixed_map_export 不在表内）
