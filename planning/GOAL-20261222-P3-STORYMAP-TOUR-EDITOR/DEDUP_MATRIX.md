# DEDUP_MATRIX — P3 与同波分支的占用面比对

同波占用面：P1（质量运行器/红灯清单/债务基线/派生文件/CHANGELOG/.goal-loop-ledger；本地分支 `zcode/p1-local-ready-backend-lane-20261222-5b4e8b45` 与 master 同点、尚无 PR）、P2（前端既有测试与旅程、tests/quality|benchmarks|cartography|perf；已开放 PR）、P4（notification 模型/路由/面板/迁移 0129/词表另一插入位/test_adr_numbering.py 另一处插入；已开放 PR）、P5（vendor/pi、scripts/pi_*、model_runtime、webgis-tools 扩展；已开放 PR）。收尾对 P2/P4/P5 分别执行 `simulate_merge.py`，均为 `ok: true`（13 轴 checked / 0 unknown）。

| 本波路径 | P1 | P2 | P4 | P5 | 判定 |
|---|---|---|---|---|---|
| app/lib/storymap/spec.py | — | — | — | — | 本波独占 |
| tests/unit/test_storymap_tour_editor_api.py（新） | — | — | — | — | 本波独占（test_storymap_* 族归本波） |
| frontend/app/story/**、frontend/components/story/** | — | —（既有测试与旅程不含 story 地图文件） | — | — | 本波独占 |
| frontend/lib/api/storymap.ts | — | — | — | — | 本波独占 |
| frontend/messages/{zh-CN,en-US}/story.json（仅新增键） | — | — | — | — | 本波独占 |
| frontend/e2e/journeys/j96-*.ts（新） | — | — | — | — | 本波独占 |
| frontend/e2e/helpers/registry.ts（末尾恰 +1 行） | — | P2 触碰既有旅程行但不动 registry（占用面为「既有测试与旅程」文件本体） | — | — | 追加式，冲突面=0（同波模拟复核） |
| docs/adr/0360-*.md（新） | — | — | —（0361 预分配） | — | 本波独占 |
| docs/user-guide/storymap-tour.md | — | — | — | — | 本波独占 |
| UBIQUITOUS_LANGUAGE.md（WP9 指定插入位） | — | — | P4 另一插入位（同文件不同位置） | — | 追加式，模拟复核 |
| CONTEXT.md（WP9 指定插入位） | — | — | — | — | P4 未占 CONTEXT.md；模拟复核 |
| tests/test_adr_numbering.py（GLOSSARY_SECTION_ADRS 紧跟 0346 行后 +1 条） | — | — | P4 另一处插入位置 | — | 同文件不同锚点，模拟复核 |
| CHANGELOG.md | P1 独占 | — | — | — | 本波不改（条目草稿进 PR body） |

结论：无同文件同位置冲突；三处同文件不同锚点（registry/词表/numbering 测试）均为纯追加。P2/P4/P5 逐分支合并模拟全部 `ok: true`。P1 本地分支尚无提交，债务基线存量红项按所有权留给 P1，不在本波修改。
