# LEDGER — GOAL-20261207-P3 ATLAS WORKBENCH V3

每轮单一改动 → 亲自验证 → 记账。格式：`第N轮 | 改动 | 验证结果 | 通过/未通过 | 下一步`

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 0 | worktree + 三读 + 3 只读审计 subagent 放出 + BASELINE 落盘 | 基线 pytest 147 passed；docker 不可用（real 车道走回退口径） | 通过 | 等审计结论 → WP1 |
| 1 | WP1 后端：grid_sheeting polygon_wgs84 裁剪（投影面 shapely、格心/0.3 阈值/两拒绝码/诚实邻接/裁剪后预算复判/union_covers_request 多边形分支）+ 10 测试 | test_grid_sheeting 20 passed（含 9 新）；atlas_batch 全量 157 passed；前端 atlas vitest 22 passed | 通过 | WP1 前端绘制 → WP2 |
| 2 | WP2 后端：corridor_sheeting 多排带（排数=ceil(w/across)、排1=+v侧、S-<排>-<seq>、同里程锚点、排间邻接、预算排×列、corridor_width_exceeds_page 收窄为排数溢出、coverage 横向边缘采样、页编译排 r/n）+ 6 测试改写/新增 | corridor 15 passed；atlas_batch 全量 163 passed | 通过 | WP3 标注覆写 |
| 3 | WP3 后端：AtlasPolicy.label_overrides + planner 规划期语义校验/标题应用/指纹投影 + QA 第 7 门 label_overrides_consistent + 页编译 title/subtitle/note 注入 + executor 接线 + REST 放行校验 + 5 测试 | label_overrides 5 passed；atlas_batch 全量 168 passed | 通过 | WP4 预检 |
| 4 | WP4 后端：新 preflight.py（6 项闭合词表 checks：字体/预算/DEM/索引页预告/互斥/数量帽）+ REST /atlas/jobs/preflight + executor 第 8 门 preflight_passed + 6 测试（索引页 <3 沿既有披露语义不阻断） | preflight 6 passed；atlas_batch 全量 174 passed | 通过 | WP5 索引图增强 |
| 5 | WP5 后端：render_grid_index_svg embellish 版面（图例/比例尺 20mm×scale/指北针/双栏清单表）+ index_map 三格式透传 + 4 测试（册内字节不变域保持；PNG 无 rsvg 环境诚实跳过） | 4 passed；atlas_batch 全量 178 passed | 通过 | WP7 隔离+缺键 |
| 6 | WP7：j30 根治（4 处 label 函数误传 tCommon → 改 t + KEYS 表全键改相对键；v2 修复单「补 common 键」是掩盖方案未采纳）+ j7 过期断言两态化（欢迎种子已被建议提示词 UX 取代，count 3→2；DUP-1 不变量全过）+ j61 YAML worker 隔离（grep-invert + 单跑 --workers=1，config 禁改面不动）+ key-completeness 棘轮留痕登记 P4 落库的 2 处拼接点 + lucide 依赖快照重生成（#2372 序列化漂移） | j7 mock 2 passed；j30 1 passed；key-completeness 11 passed；supply/breaker vitest 19 passed；YAML 解析通过、选择 70+3 全覆盖 | 通过 | WP6 real 车道 |
| 7 | WP6：j1/g48 两态口径阈值常量（UPLOAD 45s/COG 90s + setTimeout）+ 取证纠错（失败 HEAD=c8b93d7b4 非 e99fd986；projects 在场）+ mock 同路径证据（j1 mock passed；g48 回归网 60 passed，integration 3 失败=基线同红归 P2） | j1 mock 1 passed；pytest -k georeferencing 60 passed | 通过 | WP8 前端质量 |
| 8 | 前端 WP1/3/4：polygon-draft 纯函数层 + draw_atlas_polygon 工具注册（toolSlice/map-panel 早退）+ 表单绘制三按钮/Escape/草稿叠加/包络回填 + label_overrides 结果面板覆写编辑 + PreflightPanel 显式预检面板（fail-open 门控）+ atlasGrid 两语言键 + api 类型/客户端 + 14 vitest 新用例 | atlas vitest 36 passed（22 既有 + 14 新）；tsc 干净；i18n 守卫 11 passed | 通过 | j66/j67 |
| 9 | WP9：j66（绘制→预览→预检→提交→覆写 payload）与 j67（走廊 2 排带）旅程 + registry 恰 2 行 | j66/j67 Playwright 各 1 passed（真实画布点击驱动） | 通过 | WP8 |
| 10 | WP8 质量收尾验证：test:a11y 四路由 + i18n 动态键守卫 + /p/[code] 深层 tab | 四路由 critical/serious/moderate/minor/color-contrast 全 0（基线全 0 持平，/p deep-tabs=4）；key-completeness 11 passed（本轮代码零新增动态键点） | 通过 | WP10 |
| 11 | WP10 文档：ADR-0333（Status: 已实现）+ 用户指南补 4 节（绘制/多排带/覆写/预检）+ UBIQUITOUS_LANGUAGE 补 4 条 | ADR 六 Decision 与实现逐条对齐（裁剪阈值 0.3 / S-<排>-<序> / digest 边界 / 六项三态 / 恒 200 / fail-open） | 通过 | 终验 |
| 12 | 终验 ruff 修复：api_env/spec_store 挂载到 cartography conftest（同 unit/ 侧模式）替逐文件 import（F811）；删 page_compiler 死变量 sb_len_px（F841） | ruff 全过；受影响 4 文件 24 passed | 通过 | lint/typecheck |
| 13 | lint 收口：删本文件未用类型导入（LabelOverrideEntry）+ 基线遗留 3 处未用导入（comparison-view 两测试文件，P1 遗留跨域最小触碰——master==基线 lint 即红，记 DECISIONS） | pnpm run lint exit 0；typecheck exit 0；回归 spot 16 passed | 通过 | 契约快照 |
| 14 | 契约快照：API_CONTRACT_FIELDS_UPDATE=1 再生成（POST /atlas/jobs/preflight + AtlasPreflightResponse）→ 无 flag 复跑 1 passed；AGENTS.md 为 next dev 自动块随树提交 | 快照 0 删纯增；无 flag 1 passed | 通过 | test:ci |
| 15 | 终验收口：test:ci --maxWorkers=2 第二轮 + build；独立 review（第 3 subagent）审 56 文件 diff → REVIEW.md | run2 exit 0（774 文件 / 7196 passed + 1 expected fail）；build exit 0；**P0/P1 = 0**（P2×5/P3×7 记录级，PR body 披露） | 通过 | rebase + PR |
