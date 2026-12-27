# PR: feat(p3-storymap-tour-editor): StoryMap 导览编辑器——章节与相机关键帧可视化编辑（ADR-0360）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P3 ｜ 增加功能（制图叙事）：StoryMap 导览编辑器」（旅程 j96，九个工作包 WP1–WP9）；依赖顺序独立（无前置目标）。
- Baseline：`origin/master @ 5b4e8b45b`（2026-12-22，执行时实测 `git log origin/master --first-parent -1` 与任务书快照一致，无漂移；收尾 rebase 二次核对仍为 `5b4e8b45b`）。
- Dedup：收尾实测开放 PR 含同波 P2（本地车道/旅程）、P4（通知渠道，ADR-0361）、P5（Pi v1.11，ADR-0362）及 7 个 dependabot 依赖升级；逐分支 `simulate_merge.py` 均为 `ok: true`（13 轴 checked / 0 unknown）。本波与 P2/P4/P5 文件所有权按任务书划分，三处同文件不同锚点均为追加式。ADR 最大编号 0359，本波预分配 0360（ADR-0357「交互式导览编辑器留作后续」在本波兑现）。

## 根因与证据（Problem Evidence）

1. 导览创作只有 `storymap_author` 工具一次落成（`app/lib/storymap/tour_spec.py:106`），`/story` 页只有只读播放视图——章节、配图、相机关键帧无人工编辑入口（`frontend/app/story/story-view.tsx` 基线上无任何编辑面，ADR-0357 边界明确留作后续）。
2. 配图 http(s) 口径只拦在作者面（`app/lib/storymap/tour_spec.py:61` `_norm_image_url`），保存面模型只有长度上限（`app/lib/storymap/spec.py:179` `max_length=2048`）——保存接口可落 `ftp://`/`data:` 配图，口径不一致。
3. 规格保存接口已具备覆盖式保存 + revision 单调 +1 + 严格校验（`app/api/routes/storymap.py:104`、`app/services/storymap/assets.py:23`），前端 `saveSessionStorySpec`/`loadSessionStorySpec` 已有（`frontend/lib/api/storymap.ts:105,120`）但「保存成功」无回读验证——落库内容漂移会静默。

## 改动清单（Architecture & Files）

- **编辑范围成文**（WP1）：PLAN.md 可编辑/只读字段清单（`planning/GOAL-20261222-P3-STORYMAP-TOUR-EDITOR/PLAN.md`）。可编辑：章节顺序/增删（≥1 章）、title/narrative/duration_hint_s、image（http(s) ≤2048）/image_alt（≤512）、visible_layer_ids（≤32）、关键帧 t/center/zoom/pitch/bearing/easing；只读：linked_widgets 数据（级联仅摘 chapter_id）、audio_narrative、metadata、arc_role、keyframe.scene；未知键经全量 JSON 草稿无损 round-trip。
- **草稿模型**：`frontend/app/story/tour-draft.ts`（新）——纯函数：增删移/级联/校验（后端同上下限）/422 逐字段解析/回读比对（规范化剥 `asset_revision`/null、两侧同补契约默认）/撤销栈（帽 50）/时长估算（与后端 `estimate_duration` 同式）。
- **编辑器抽屉**：`frontend/components/story/tour-editor.tsx`（新）——BriefPanel 同构；「当前视角设为关键帧」（读真实 maplibre 实例，无帧新建 t=0 落点帧）、「跳到这一帧」（既有 `fly_to` 命令通道）、配图预览、图层多选（`map.getStyle().layers` 滤 background）、撤销/重做（Ctrl+Z / Ctrl+Shift+Z + 按钮）、脏徽标 + beforeunload、保存三段（先行校验 → 既有 POST → GET 回读逐字段比对，不一致按失败处理、草稿保留可重试；422 定位到具体输入框）。
- **story-view 接线**（最小接触面）：属主入口按钮（owner 令牌 `requestStoryOwnerToken`，或登录态且当前凭证成功读取到已保存资产——GET spec 与 POST 同挂归属守卫，读取成功即属主实证；compile 兜底不产生证据）、三座桥（getTourCamera/getTourLayerIds/flyTourCamera）、`onSaved` 把回读规格写回播放视图。播放链路零改动。
- **后端收紧（唯一模型改动）**：`app/lib/storymap/spec.py` `StoryChapter._image_http_scheme` model_validator——保存面与作者面同门；说明放注释不放 docstring（OpenAPI description 零字节漂移）；无新字段/无新端点/`PUBLIC_MUTATING_ALLOWLIST` 零新增/无迁移。
- **旅程**：`frontend/e2e/journeys/j96-storymap-tour-editor.journey.ts`（新，mock @smoke：开编辑器→新增一站→当前视角设为关键帧→上移一章→保存→刷新回读一致）；`frontend/e2e/helpers/registry.ts` 末尾恰 +1 行。
- **测试**：`tests/unit/test_storymap_tour_editor_api.py`（新，25 例，全经既有保存/读取接口）+ 前端 vitest 69 例（tour-draft 41 + tour-editor 24 + story-view 门卫/写回 4；含 review 清偿回归）。
- **文档**：`docs/adr/0360-storymap-tour-editor.md`（新，首行 `# ADR-0360：`，Status: 已实现）；`docs/user-guide/storymap-tour.md` 增「编辑导览」一节与 j96 旅程行；`UBIQUITOUS_LANGUAGE.md` 新节 `## StoryMap Tour Editor (ADR-0360)`（插在 `## Python 执行工作台 v3（ADR-0354）` 之前）；`CONTEXT.md` 新节（插在 `## Public API batch-2 closeout (ADR-0357)` 之前）；`tests/test_adr_numbering.py` `GLOSSARY_SECTION_ADRS` 紧跟 `"Ramp Editor & Approval Countersign": "0346",` 后 +1 条；i18n `frontend/messages/{zh-CN,en-US}/story.json` 仅新增 `editor*` 键（两语言键集一致，各 +50）。
- **新增文件**：上列 7 个（2 源码 + 3 测试 + 1 旅程 + 1 ADR + planning 4 册）。
- **修改文件**：spec.py（+13 行）、story-view.tsx（接线 ~90 行）、registry.ts（恰 1 行）、story.json ×2（纯新增键）、三处文档、test_adr_numbering.py（+5 行）。

## 字段清单（WP1）

- **可编辑**：章节顺序 / 增删（至少保留一章）；章节标题、正文、时长提示；章节配图 URL（http(s) ≤2048）与替代文本（≤512）；本章可见图层（当前地图图层多选 ≤32）；相机关键帧时刻 t（0–1）、中心、缩放（0–18）、俯仰（0–60）、方位（−180–180）、缓动（linear / ease_in_out）；「当前视角设为关键帧」「跳到这一帧」。
- **只读**：`linked_widgets` 数据（删章级联仅摘除失效 `chapter_id` 引用，数据保留）、`audio_narrative`（删章时该章词条随章同删）、`metadata` 引擎字段、章节 `arc_role` / `source_stage_ids` / `highlight_refs` / `linked_widget_ids`、关键帧 `scene`；`schema_version` 与未知键经全量 JSON 草稿原样 round-trip；故事简报面板数据面零改动。

## CHANGELOG 条目草稿（不改 CHANGELOG.md）

- PR #2501 p3: StoryMap 导览编辑器——会话属主可视化编辑章节顺序/标题/正文/时长、配图与可见图层、相机关键帧与「当前视角设为关键帧」，既有规格接口保存并回读逐字段比对；匿名回放保持只读（ADR-0360，旅程 j96）。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit -k storymap --no-cov -q` → **183 passed, 3 skipped**（首遍 182 passed 于 review 清偿前；清偿新增 legacy 降级用例后二遍 183 passed——关键验证两遍均绿）（其中本波新增 25 例：test_storymap_tour_editor_api.py；「贴分布」：422 越界族 9、归属面 4、保存/回读/级联 6、载荷面 4、roundtrip 保真 1、损坏恢复 2）。
- `pytest tests/unit/test_storymap_tour_read_api.py tests/unit/test_storymap_spec_boundaries.py tests/unit/test_storymap_tour_author.py -q --no-cov` → 45 passed（既有 storymap 测试在 image http(s) 收紧后零回归）。
- 前端 vitest：`pnpm vitest run app/story/ components/story/ lib/i18n` → **122 passed**（本波新增 69 例 ≥22 要求）；`pnpm vitest run test/i18n` → 63 passed（zh-CN/en-US story 键集一致 + 动态键棘轮零新增 + CJK 值闸）。
- Playwright（mock 档、单 worker）：`E2E_MODE=mock pnpm exec playwright test e2e/journeys/j4-storymap-share.journey.ts e2e/journeys/j94-storymap-tour.journey.ts e2e/journeys/j96-storymap-tour-editor.journey.ts --workers=1` → **5 passed, 1 skipped**（j4 real 腿 mock 档按 test.skip 跳过；j4/j94 原样通过，j96 通过）。
- `pnpm exec tsc --noEmit && pnpm exec tsc -p tsconfig.test.json --noEmit` → 退出码 0；`pnpm exec eslint`（本波全部新增/修改前端文件）→ 0 错 0 警。
- `rg -n ": any"` 对本波新增/修改前端文件 → **0 命中**。
- 环境对齐：仓库 `.python-version=3.12`、`uv==0.13.1`（派生工具显式钉版）、`ruff==0.16.8`；实测 Python 3.12.15。此前使用宿主 3.14 的解释器已纠正并重建 venv。
- `bash scripts/ci-local.sh --fast` → **退出码 1，中止于债务棘轮**；ruff、mypy 均通过。债务测量 JSON 与干净 `origin/master @ 5b4e8b45b` **逐字节一致**（`DEBT_MEASURE_IDENTICAL_TO_MASTER`），证明本波零债务增量。失败项全部为基线未登记的既有 P2/P4/P5 文件：`tests/unit/python_exec/test_runs_queued_lease_renewer.py`（+2 assertless）、`app/services/python_exec/replay.py`（+2 unannotated）、`app/services/python_exec/run_compare.py`（+5）、`app/services/workflow_runtime/notification_delivery.py`（+1），全局 dict[str, Any] +3。`scripts/debt_ratchet_baseline.json` 属 P1 质量运行器/基线占用面，本波按边界**未修改**，因此该 Oracle 未达成（如实披露，不伪绿）。
- `ci-local --fast` 中止后的剩余门禁已逐项手动补跑：依赖边界 OK；全仓 eslint `--max-warnings 0` OK（新增/修改文件复验 0 错 0 警）；完整 `pnpm run typecheck`（app + test）退出码 0；全量 `pnpm run test:ci` 二遍 **839 文件 / 7872 passed / 1 expected fail / exit 0**；契约层 8 文件 **101 passed**；import boundaries OK；skills lock OK；source registry OK。
- `pnpm run build` → **退出码 0**（恰 1 次；Compiled successfully in 43s）。
- `pytest tests/test_adr_numbering.py tests/test_adr_numbering_contract.py -q` → **12 passed**。
- `python scripts/check_integration_preflight.py` → **PASS（退出码 0，6 项全 ok）**。
- `python scripts/refresh_derived_artifacts.py --check` → 漂移清单 = **['docs/integration/RELEASE_READINESS.json', 'generated-artifacts.json', 'lockfile-freshness']**。①前两项由本波 review 清偿修改 `app/api/routes/storymap.py` / `app/lib/storymap/spec.py` 后触发，按任务书要求只记录、不重生成；②lockfile 在 uv 0.13.1 + `--python-version 3.12` 下仅 `cuda-pathfinder 1.10.1→1.10.2`、`pygments 2.21.0→2.21.1` 两个上游补丁版本差异（锁文件昨晚生成后发布），与本波无关。未重生成任何派生文件。
- `python scripts/simulate_merge.py --branches <本分支>,origin/<B> --stdout` 对每个已开放同波分支分别执行：P2 / P4 / P5 **均 `ok: true`**（各 13 轴 checked / 0 unknown）。
- `git diff --check origin/master...HEAD` → 退出码 0；`git diff --name-only origin/master...HEAD` 不含 frontend/package.json、pnpm-lock.yaml、requirements*、.github/workflows/**、frontend/lib/i18n/messages.ts、迁移文件、新增 mutating 端点。
- 关键 Oracle 验证连续两遍一致：backend storymap 全量两遍均绿（182 → 183 passed，增量=清偿新用例）；story 面 vitest 122 passed 两遍一致；全量 vitest 二遍 7872 passed；j96 旅程修复后多轮通过（含显式截图取证轮）。

## Review 意见与清偿（Independent Review）

完整 review 台账与 P1 基线补丁草案：`planning/GOAL-20261222-P3-STORYMAP-TOUR-EDITOR/REVIEW.md`。

- Reviewer：独立只读对抗 review subagent（与实现者分离；逐文件审权限/契约/React 正确性/级联/越界六个维度）。结论：**ACCEPT-AFTER-FIXES**。
- 计数：P0 ×0 / P1 ×2 / P2 ×6 / P3 ×6。
- 逐条清偿（commit `c49b842ce`，全部落地并有回归覆盖）：
  - `P1-1 换章丢弃未提交文本` → `selectChapter` 切换前把 pending 编辑折叠落栈（identity 变更才进栈）+ vitest「切走切回不丢」用例。
  - `P1-2 脏草稿关抽屉无确认` → `close` 在 dirty 时 `window.confirm`（新键 `editorCloseDirtyConfirm` zh/en）+ vitest 用例（拒绝→不关，确认→关闭）。
  - `P2-1 存量非法载荷 GET 500 风险` → GET 路由在 response_model 重校验前显式降级 typed 422 `story_asset_corrupt`（不放宽、不伪造、重新保存可恢复）+ 后端新用例（legacy ftp 配图资产 → 422 typed → 覆盖恢复 200）；ADR/CONTEXT 的「存量不受影响」表述同步更正。
  - `P2-2 时长估算码元/码点漂移` → `estimateNarrationDuration` 改 `Array.from` 码点计数（与 Python `len()` 同口径）+ vitest 扩展 B 汉字用例。
  - `P2-3 audio_narrative 级联遗漏` → `deleteChapter` 同删该章解说词条（章节是解说唯一锚点）+ vitest 级联用例；词表/ADR/CONTEXT 同步。
  - `P2-4 登录非属主可见入口` → 入口判定改为「owner 令牌 ||（登录态 && 当前凭证成功读取到已保存资产）」（GET 与 POST 同挂 `require_owned_session`，读取成功即属主实证；compile 兜底不产生证据）+ story-view vitest 用例（compile-only → 无入口）；词表/用户指南同步。
  - `P2-5 撤销幽灵选中` → 守卫 effect 回退第一章并**同步复位待提交文本**（防删章 pending 编辑折叠到回退章节——比 reviewer 建议多堵一个衍生洞）+ vitest 用例。
  - `P2-6 匿名 owner 通道空断言` → 种子会话写入 `owner_token` 列，断言收紧为 `== 200` + 回读字段校验。
  - `P3-1 waitFor 未 await` → 已修（连带补 async 签名）。
  - `P3-2 422 断言契约锚` → 测试节加注释锚定「loc 行 = 前端 parseSpecValidationError 的契约面，pydantic 升级双侧同改」。
  - `P3-3 死键` → `editorDurationAuto` 落为时长输入下的提示文案、`editorIssuesTitle` 落为问题条 aria-label（零删键）。
  - `P3-4 pydantic 尾巴透出` → 解析剥 `\[type=.*$`。
  - `P3-5 NumberField 清空视觉/数据不一致` → 必填数值清空为「待编辑」中间态、失焦回显草稿值（比初版 revert-on-clear 方案多保住「全选重输」主路径——初版曾令越界校验用例回归，已随本提交修复并复绿）。
  - `P3-6 j96 地图就绪 flaky 源` → 接受现状（30s 等待 + j4/j94 同缝已缓解；`pageErrors` 全局断言为仓内既有口径）。
- 未清偿项：无（P3-6 为「接受并披露」，非缺陷）。


## 风险与回滚（Compatibility & Rollback）

- 兼容性：StoryMapSpec schema 无新字段（validator 仅收紧 value 域，OpenAPI 字节零漂移——编号/契约测试通过）；存量非 http(s) 配图资产在 GET 重校验前显式降级 typed 422 `story_asset_corrupt`（不 500、不放宽、重新保存可恢复）；前端 DTO 零改动；迁移零。
- 回滚开关：无 flag——回滚 = revert 本分支提交系列；播放器主链路 diff 仅「入口按钮 + 抽屉挂载」两段插入，可独立摘除。
- 残余风险：①`ci-local --fast` 的债务棘轮在干净 master 已红（本波零增量），需 P1 质量基线所有者后续登记存量；本分支不越界修改。②派生漂移按任务书不重生成，合并前由派生文件所有者处理。③可见图层多选的数据源是 `map.getStyle().layers`（含底图风格图层 id）；`visible_layer_ids` 的播放期应用语义沿用现状（本波不引入消费方变化）；回读比对对后端未来新增的「内容型默认」（如时长估算变化）理论上会误报不一致——按保存失败处理（草稿保留），不落错误数据。

## Out of Scope

- 协作实时编辑 / 多人草稿合并、关键帧插值预览轨道（播放端取样语义不变）、拖拽排序（按钮+键盘承载，零新依赖）、metadata / audio_narrative 编辑、`storymap_author` 工具契约改动、`index.mjs`、迁移、mutating 端点、CI——均为任务书边界明文排除项。
- P1（质量运行器）、P2（既有测试与旅程）、P4（通知面）、P5（pi 面）文件零触碰（DEDUP_MATRIX.md 逐项比对）。

## 未使用 CI 声明

**未使用 CI，验收全部来自本地命令**：本波未读取任何 CI 运行结果或 PR 检查状态（无 `gh run`/`gh pr checks`/statusCheckRollup），未修改 `.github/workflows/**`；全部验收命令与输出摘要见上节。

## 截图

旅程 j96（mock 档真浏览器）在三个明确动作点直接输出的 Playwright 元素截图，存于本仓库分支
`planning/GOAL-20261222-P3-STORYMAP-TOUR-EDITOR/screenshots/`：

1. `j96-editor-keyframes.png` —— 编辑器抽屉打开、章节列表三站、相机关键帧区（含「当前视角设为关键帧」按钮）。
2. `j96-editor-after-save.png` —— 保存后（脏徽标消失、POST/GET 回读闭环完成）。
3. `j96-reload-readback.png` —— 刷新重开故事页后再次打开编辑器的回读态（与保存前一致）。
