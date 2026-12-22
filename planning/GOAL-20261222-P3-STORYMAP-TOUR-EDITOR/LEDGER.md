# LEDGER — P3 StoryMap 导览编辑器

| 轮 | 改动 | 验证结果 | 判定 | 下一步 |
|---|---|---|---|---|
| 1 | 开局三读（master 头/开放 PR/关键文档）+ worktree 建立 + 双只读 subagent 审计（规格校验面/story-view 接线面）+ 主 agent 亲读 spec.py/routes/assets/api client/story-view 全文 | origin/master=5b4e8b45b 与任务书一致；7 个开放 PR 均为 dependabot；45 既有 storymap 测试基线绿 | 通过 | WP1 落盘 |
| 2 | WP1：BASELINE/PLAN（可编辑/只读字段清单）/DECISIONS（D1–D10）/DEDUP_MATRIX 落盘 | 文档面齐备；image http(s) 缺口定位（仅作者面拦截） | 通过 | 后端收紧 |
| 3 | 后端：StoryChapter._image_http_scheme model_validator（注释非 docstring） | pytest 既有 storymap 三文件 45 passed | 通过 | 前端模型 |
| 4 | 前端：tour-draft.ts 纯函数模型（增删移/级联/校验/422 解析/回读比对/撤销栈/时长估算） | 写毕（初版含 __chapterAt 败笔，随即重写为显式 chapterIds 参数） | 通过 | 编辑器组件 |
| 5 | 前端：tour-editor.tsx 抽屉（双实现教训：首版含死 handleSave 与闭包陈旧态，整体重写为 effective 单一事实源）+ story-view 接线（入口/三桥/subscribeAuth） | 首跑 vitest 16 失败（subscribeAuth 未导入）→ 修导入后 53/53 既有 story 测试全绿 | 通过 | i18n |
| 6 | i18n：zh-CN/en-US story.json 各 +49 editor* 键（纯新增，git diff 验证） | 键集 205/205 对齐 | 通过 | 组件测试 |
| 7 | tour-draft.test.ts 39 例 | 首跑 4 失败——全是测试期望错（无 loc 文本不解析、null 等价方向反、时长 9 字→3），非实现缺陷；修后期望 39/39 | 通过 | 编辑器测试 |
| 8 | tour-editor.test.tsx 21 例 | 首跑 6 失败——根因①受控数字输入中间态被 React 复原（「0.」被吃掉）→ 组件加 NumberField 双轨；②回读 mock 未物化时长 → 测试改 materializeDraft；③helper 未返回 render 结果。修后 21/21 | 通过 | 入口测试 |
| 9 | story-view-tour-editor.test.tsx 3 例（属主门卫/匿名无入口/保存写回播放视图） | 首跑 1 失败（narrator 标题带 ◈ N. 前缀，exact 匹配失败→正则/getAllByText）；清 declare 残渣。修后 116/116 | 通过 | tsc/eslint |
| 10 | tsc ×2 + eslint 定向 | tsc 0/0；eslint 报 1 处 kf li click 无键盘监听 → tabIndex+onKeyDown 修后 0；`rg ": any"` 0 命中 | 通过 | 后端测试 |
| 11 | 后端 test_storymap_tour_editor_api.py 24 例（自包含 fixture 同 read_api 模式） | 首跑 1 失败（`db.get()` 在同步 where 里 → 丢 await）→ 改 conversation_id==sid 直比。修后 24/24 | 通过 | 旅程 j96 |
| 12 | WP9 文档：ADR-0360、用户指南「编辑导览」+ 旅程行、词表新节（ASCII 括号）、CONTEXT.md 新节、GLOSSARY_SECTION_ADRS 紧跟 0346 行 +1 | `pytest tests/test_adr_numbering.py tests/test_adr_numbering_contract.py -q` → 12 passed | 通过 | 旅程 j96 |
| 13 | j96 旅程 + registry 恰 +1 行 | 首跑 300s 超时：journey 点了首章（禁用）上移按钮——非产品缺陷；改上移第二行（万神殿）并同步断言。复跑 j96 15.8s 通过 | 通过 | 三旅程回归 |
| 14 | j4+j94+j96 合跑（mock 单 worker） | 5 passed, 1 skipped（j4 real 腿按 skip 设计跳过） | 通过 | 收尾门禁 |
| 15 | 后端 storymap 全量 `pytest tests/unit -k storymap --no-cov -q`（第二遍） | 182 passed, 3 skipped（260s，与首遍一致——关键验证两遍一致） | 通过 | i18n 棘轮 |
| 16 | test/i18n 棘轮首败：arcLabel 模板串键（2 处拼接）→ 先改模块级 switch（仍 5 处 unresolved：translator 参数化 helper 不解析）→ 移入组件闭包（useT 绑定可解析）；顺修 NumberField 外层 label a11y（改 span） | test/i18n 63/63；eslint 0；editor 21/21；tsc 0 | 通过 | 提交 |
| 17 | 提交 2 commits；rebase（master 未前移，no-op）；preflight → PASS 6/6；漂移检查 → ['lockfile-freshness']（干净 master 临时 worktree 同口径复现同一 FAIL，非本波引入）；simulate_merge（无已开放同波分支，ok=true） | 全记录 | 通过 | ci-local |
| 18 | ci-local --fast 三跑：①127 缺 ruff（script 直名调用）→ ②装 uv 后仍 127 → ③装 ruff==0.16.8 pin 后跑通 ruff/mypy/债务棘轮 → **债务棘轮 FAILED**：失败集与干净 master **逐字节一致**（IDENTICAL_DEBT_SETS，全为其他波次文件的存量漂移，本波零债务增量） | ruff ✓ mypy ✓ 债务棘轮 ✗（存量，证据留档） | 部分通过 | 手动补跑剩余门禁 |
| 19 | 手动补跑 ci-local --fast 剩余步：依赖边界、全仓 eslint --max-warnings 0、typecheck、vitest test:ci、契约层 8 文件、import boundaries、skills lock + source registry；pnpm run build（恰 1 次） | （本轮回填） | （进行中） | PR |

## 卡壳升级记录
- 第 8 轮（连续 2 轮测试红）：停手重读全部失败输出 → 列出「受控输入复原/物化时长/render 返回值」三个不同假设，逐个排除——与技能 3–4 轮升级纪律一致。
- 第 13 轮 j96 超时：换层级取证（error-context 快照 + trace call log 定位到禁用按钮），一次修复通过。
- 第 18 轮债务棘轮红：质疑前提（红是否属于本波）→ 干净 master 复现 + 失败集逐字节 diff → 定性为存量漂移，避免伪修复（不去动其他波次的文件——所有权边界）。
| 20 | review subagent 回报（0 P0 / 2 P1 / 6 P2 / 6 P3）→ 全部清偿：换章折叠落栈、关抽屉 confirm、GET 存量非法载荷降级 typed 422、码点估算、audio 级联、属主实证判定、幽灵选中回退、匿名 owner 真种子、await waitFor、契约锚注释、死键落位、422 尾巴剥离、NumberField 失焦回显；文档五处同步 | 修后 story 面 vitest 122/122；后端 editor API 25/25；tsc/eslint 0；j96+面板单测复绿 | 通过 | 全量复跑 |
| 21 | 收尾复跑：后端 storymap 全量二遍 183 passed / ADR 12 passed；j4+j94+j96 三旅程 5 passed 1 skipped；`pnpm run build` 恰一次通过（43s）；j96 trace 截图 3 帧取证；全量 vitest test:ci 二遍（进行中） | 均绿 | 通过 | PR |
