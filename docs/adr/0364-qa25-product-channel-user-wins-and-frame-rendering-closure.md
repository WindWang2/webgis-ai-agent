# ADR-0364：QA-25 平台级功能闭合——#2570 产品通道 user-wins、#2569 frame_product 渲染闭环、spec→style 物化对账与诚实披露

**Date:** 2026-12-31
**Status:** 已实现（本波六组中组 A/B/C 全部落地并带定向测试证据）
**Branch:** `zcode/a-20261230-b2494b95b`
**Baselines:** origin/master `b2494b95b` · QA-25 战役文档 `docs/qa/visual-qa-25-campaign-2026-12.md`（PR #2571）

## Context

QA-25 战役（25 案终审）立案两平台缺陷与三项横断模式：

- **#2570 产品模板 heatmap 主表达压制用户 spec**（五轮熔断，case12×3/case10/case20）：agent 全程零 heatmap 工具调用，热图 100% 平台自主产出。三层共谋——(1) recipe 规划层向展示型 spec 注入 kde_contours；(2) `product_templates.py` distribution 族 primary LayerRoleSpec 硬编码 heatmap；(3) `analysis_cartography_converter` 把平台构图热图 pin 成「当前方案」且 finalize 后不自闭合。
- **#2569 frame_product 渲染层断裂**（六轮熔断，case09）：活帧仅底图；点击「点击激活」不消；warmup 快照轮播永不填充。后端契约链无罪。
- **横断**：spec→style 物化断裂（committed spec 层正确而 maplibre style 全缺，case12/case17）；参数死绑定静默无渲染（param_slider baseArgsJson 用错名零反馈）。

战役处方（第 6 节）给出台账级绕过（产品通道封禁）但以牺牲产品化通道为代价——本 ADR 落地平台级修复，四条产品决策全部实现。

## 关键事实纠正

QA 战役文档「参数名铁律」称原生契约名为 `eps_m/min_pts`。基线代码实测：`spatial_cluster` 真实签名为 `eps/min_samples`（`app/tools/spatial_stats.py:159-161`，单位米），全仓无 `min_pts` 参数名，qa-deep5 分支同签名且 rerun 路由无别名翻译层。本波所有参数校验按**工具 schema 真名通用交叉校验**实现，不硬编码任何名字。

## 决策

### 1. 数据语义 × 主表达兼容矩阵（#2570 决策 1）

`product_templates.py` 新增纯函数裁决面：`data_semantics_conflict`（categorical × 密度族表达 → 冲突）、`template_primary_conflict`（模板 primary 角色 × 语义）、`data_semantics_from_query`（query 显式措辞 → categorical/continuous_density 信号；双信号 categorical 优先）。`TemplateSelector.select_product(data_semantics=...)` 硬排除冲突模板，排除进 `decision.excluded_data_semantics` 证据（非静默跳过）。语义未知（""）不裁决——存量行为零变化。

### 2. recipe 密度步骤 opt-in（#2570 决策 2）

planner 的 `optional_analysis` 注入点新增密度门：`kde_density`/`hotspot` 仅当 query 显式点名密度语义时注入；被跳过能力显式记录进 `plan.skipped_capabilities`（审计面，C4 跳过步骤回执）。密度身份配方（`point_density`，密度能力在 preferred_analysis）不受门约束。

### 3. user-wins 表达钉选与组件存活（#2570 决策 3/4）

- `tool_map_product` 聚类探测升级：`_has_cluster_semantics` 识别 `style.cluster`/`paint.cluster`/`metadata.cluster`/`provenance.producer_tool=spatial_cluster` 四类 typed 信号（不再只认 representation 窗口），且未被产品绑定但**同数据**（源 ref 命中 primary/overlay）的可见聚类层同样压制 heatmap。
- converter 对 `algorithm=webgis_map_product` 的平台构图热图**不再固化 visual_heatmap user pin**（表达计划照算，grammar-face 不冻结）；用户显式热图工具的 pin 不变。
- 组件存活：E-7 保留白名单补 `param_slider`——case12 终局 components=0（聚类重算滑块被吞）的实证缺口修复，回归测试锁定「生成前后组件集合差异 ≥ 0」不变式。
- 浮层自闭合：`design_candidates.close_design_candidates_overlay`（layout_set 摘除缝）+ `finalize_display` 收口成功后自闭合（`design_overlay_closure` 收据）+ `webgis_map_design_select action="dismiss"`（agent 关闭通路）。重复 dismiss typed `overlay_absent` 不谎报。

### 4. #2569 渲染闭环

- **B2 根因**：帧网格 `hudOwnedRefs` 与主图同判据（`hasUsableHudRefPayload` 过滤）——此前不可用 payload 的 ref 被误判「已挂靠」，ref-source-resolver 对 owned ref 既不注缓存也不拉取，帧数据源永缺 → 活帧仅底图。
- **B5 根因**：帧视窗 resolved 事实改为**实测**（runtime `lastError`/patch 在途/期望层 vs `getAppliedSpec` 物化差集三道门），不再回填 desired——r27/r4 徽标漂移的构造性根源；缺层帧 typed `materialization_incomplete`。
- **B4**：settledClean 补数据代际比较；已是活帧的激活点击经 `requestReconcile()` 收敛（幂等，零副作用）；激活 CAS 409 不静默丢 UI 态。
- **B3**：快照捕获失败 typed 记账（`FrameSnapshotStore.recordCaptureFailure` + stats.captureFailures 进观察行）；空字节拒绝语义（`rejected_empty`）既有不变。

### 5. spec→style 物化对账与诚实披露（横断一/三）

- runtime 新增逐层失败账本（`getLayerAddFailures`，成功挂载即除名，style wipe 清账）——addLayer 错误级失败不再只是一个会被下一次成功抹掉的字符串。
- 观察载荷新增 `materialization` 块：期望层 vs `map.getLayer` 逐层对账（typed 缺层原因 `add_failed`/`style_not_ready`/`source_missing`/`unknown`，有界 ≤32），零调用方改动。
- rerun 路由参数交叉校验：`arguments` 键 ⊆ 工具 schema 参数名（失配 typed 422 + 有效参数名清单）——参数死绑定诚实披露，不再静默无渲染。

## 后果

- 产品通道保持可用（未用封禁绕过）；聚类/分类数据不再被密度主表达淹没；展示型 spec 不再被分析型配方劫持。
- 帧网格的活帧/快照/错误三态全部由实测事实驱动；快照缺席与失败如实披露。
- 参数名漂移类事故（case12 r6 形态）从「静默死渲染」变为「可操作 typed 422」。
- 保留边界：语义信号只认显式措辞与 typed 块（无隐式推断）；未知语义/未知 schema 一律跳过裁决（fail-open 于既有行为，fail-closed 于安全属性）。

## 证据

定向测试（全部本地命令，未使用 CI）：`tests/unit/gis_harness/test_template_catalog.py`（33 passed，含语义矩阵/选择门/密度 opt-in）、`tests/unit/test_map_product_cluster_user_wins.py`（5 passed，含真实 dispatch 抑制热图 + 密度正例不回归）、`tests/unit/test_converter_product_heatmap_pin_guard.py`（3 passed）、`tests/unit/test_design_overlay_closure.py`（2 passed）、`tests/unit/test_plan_graph.py`（20 passed）；前端 `frame-grid/viewport/runtime-stores/runtime-evidence/runtime`（10/9/8/12/45 passed，含 B2 拉取调度 e2e、B5 实测事实、C2 账本、C1 对账）、`hover-tooltip-overlay.test.tsx`（3 passed，case07 popup 补验）、`tests/unit/bivariate_reliability/test_service.py`（29 passed，case08 闭环）。
