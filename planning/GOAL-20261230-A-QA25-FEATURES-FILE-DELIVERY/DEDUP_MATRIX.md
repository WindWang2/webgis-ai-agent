# DEDUP_MATRIX — GOAL-20261230-A

逐条说明本波工作与既有 F 编号 / 另两条同波 prompt 的去重关系。

## 与既有审查编号（R5/R6）的去重

- **F355（损坏 PNG warning 升格 ok）**：已由 PR #2528 修复单点。本波 F2 把「typed corrupt 一致判定」推广到全部预览格式（PNG/JPEG/PDF/GeoJSON/manifest）并加逐格式契约测试——不重复修 F355 单点，只继承其不变式。
- **#1008 / PR #2565（addLayer 静默吞错 / options.props 扁平化）**：#2565 已修 line-cap/line-join rebucket 与 props 扁平化。本波 C2 在同一「不静默吞错」纪律上补**逐层失败账本**（getLayerAddFailures）与物化对账（C1），是增量不是重修。
- **#1068(E-7) 组件保留白名单**：本波 A6 在其白名单上**补 param_slider 一项**（case12 components=0 的实证缺口）——同缝增量。
- **#784/#781（need_heatmap has_cluster_plan 守卫）**：本波 A2 把守卫判据从 representation 窗口单判据扩展为四类语义信号 + 同数据未绑定层——守卫语义增强，不改既有分支。
- **F292–F426（R6）**：报告文件不在基线仓（已转 issue 并清偿）；本波不重复其编号，仅按提示词指名继承「超 64MB 证据语义不升格」（D4）等条款。
- **case08 STALE_PREVIEW**：既有 b27/b27b/b27c 测试钉住防篡改底线。本波 b27d 补「拒绝可操作披露 + 回退路径立即可用」的闭环断言——不重复其语义。

## 与另外 2 条同波 prompt 的去重

- **Prompt 1（ADR-0363，QA-deep5 核心功能线）**：本波组 A/B/C 是 #2570/#2569/横断三模式的**平台级修复**（产品决策落地），Prompt 1 的 deep-5 功能增量（重算白名单/valhalla 写回等，见主 checkout 分支历史）不与本波文件重叠。潜在共享面：`analysis_rerun.py`（本波 C3 在 rerun 路由加参数校验）——主 checkout 分支已见 rerun 相关提交，simulate_merge 必须覆盖该分支；若 BLOCKED，C3 校验点移到 dispatch 内（registry 校验器）消除行冲突。
- **Prompt 3（ADR-0366）**：按 README 预分配取迁移 0134、旅程余量；本波只用 0133 + j97/j98/j99/j103/j104/j105（j97 追加于 registry 末尾、j98/j99/j103/j104/j105 按锚点行插入）——registry 行级冲突由锚点表隔离。
- **共享文件锚点**：UBIQUITOUS_LANGUAGE.md / CONTEXT.md 尾部按「## Section (ADR-NNNN)」ASCII 括号段追加（本波 0364/0365 各一段）；migrations/.alloc.json 仅写 A1 段位 0133。
- **零改动红线交叉确认**：requirements.txt / requirements.lock / frontend/package.json / pnpm-lock.yaml / .github/workflows/** / scripts/ci-local.sh / CHANGELOG.md 本波零改动（pnpm-lock 曾被 install 改写，已恢复并验证）。

## 与既有测试面的归属

- 新增测试全部落「上述各组相关测试」所有权位：tests/unit/test_map_product_cluster_user_wins.py、test_converter_product_heatmap_pin_guard.py、test_design_overlay_closure.py（新建）；test_template_catalog.py / test_plan_graph.py / test_bivariate_reliability/test_service.py（扩展）；frontend frame-*/runtime-evidence/runtime/hover-tooltip-overlay（新建/扩展）；generated-files 组测试见组 D/E/F 轮次。
