# 25 案视觉 QA 战役——终审报告与处方教义（2026-12）

本文档沉淀 25 场景视觉 QA 战役的终审判决、平台缺陷立案与处方级教义。原始取证（截屏/trace/层簿快照）体积庞大未入仓，存于开发机 `.qa_artifacts/`；本档为自包含的知识层。

## 一、战役方法论

- **fixture-first 决定论**：全部外部数据源预制为 fixture 上传注入，根除网络天气死因（execute_python 沙箱无网络系设计使然）
- **强制像素裁决**：DOM/API 证据不足凭——每案必开终图+层簿对勘，多案「契约全通但视觉崩坏」实证此纪律必要性
- **对照实验定罪**：同 fixture 同 spec 单变量轮次对照，分离平台 bug 与 agent 执行方差
- **driver 取证基建**：`--activate-frames`（帧激活）/`--drag-slider`（滑块重算）/hide-scaffolding（决策浮层拍摄前隐藏）三件套

## 二、终审判决总表（19/25 PASS 系）

| 等级 | 案 | 关键证据 |
|---|---|---|
| VISUAL_PASS | case10（慕尼黑地铁拓扑） | 官方色线网+图例+车站统计图；r3 FAIL→r4 PASS 产品封禁对照决定性 |
| PASS-minus ×5 | case07（能源饼图）/case08（互联网 VbA）/case11（巴黎双业态椭圆）/case16（SF 绿地公平）/case19（UNESCO 时空） | 全要素在案，交互未像素验证或轻微残留减分 |
| PASS 结转 ×13 | case01-06/13/14/18/21/22/23/25 | 前战役终审 |
| 部分（强）×2 | case09（东亚降水 small multiples）/case12（大阪 DBSCAN） | 能力链实证但平台缺陷绞杀（#2569/#2570） |
| 部分（中）×3 | case17（海底光缆）/case20（慕尼黑情境）/case24（曼哈顿风暴潮） | 要素渐进但核心链路断裂 |
| 部分（弱）×1 | case15（慕尼黑 TSP） | OSRM 路由结构性阻塞（execute_python 无网络+原生路由未熟） |

## 三、平台缺陷立案

### #2569 frame_product 渲染层断裂
small multiples 场景：活帧（LIVE）内零数据渲染（帧视窗仅底图）；UI 直接点击「点击激活」按钮不生效（driver 连点 5 次×22s 驻留按钮恒不消）；warmup 快照轮播在 agent 驱动会话从未完成填充。后端契约链（bind/deep-merge/active_frame/CAS）已证无罪——嫌疑聚焦帧内 ref 水合/preserveDrawingBuffer/外部 mutation 响应三处。六轮熔断取证。

### #2570 产品模板 heatmap 主表达压制用户 spec
三级共谋：(1) recipe 规划层向 dense point spec 注入 kde_contours 密度步骤；(2) `product_templates.py` distribution 类产品 primary LayerRoleSpec 即 heatmap；(3) 表达钉选层 `visual_heatmap` 固化为当前方案。聚类身份（categorical cluster_id）与密度面语义互斥，共现即视觉毁灭。五轮复现（case12×3/case10/case20），agent 零 heatmap 调用铁证——100% 平台自主投影。

### 横断模式（未单独立案）
- **spec→style 物化断裂**：committed spec 层 paint/visibility 全正确但 maplibre style 全缺——case12/case17 双案复现，vector tile 通道时序疑云
- **空响应/预算暴毙**：300s turn 预算在重 execute_python 链下频繁暴毙（三案实证）
- **recipe planner 语义断裂**：展示型 spec 谬配分析型配方（station_field_interpolation 配 UNESCO 点位展示极端实证）

## 四、处方级教义（对照实验决定性验证）

按证据强度排序——每条均有单变量对照轮次支撑：

### 1. 计划抗命授权（最强）
处方明示「recipe 谬配步骤一律无视，直接按 spec 执行」。对照：case19 r3（无授权，劫持暴毙零渲染）→ r4（有授权，PASS-）；case11 r2→r3 同型复验。**展示型 spec 处方标配**。

### 2. 产品通道封禁
dense point/线路类 spec 禁 `webgis_map_product` 通道，全手工 `webgis_layer_upsert` 构图。对照：case10 r3（产品热斑淹没 FAIL）→ r4（零热图全要素 VISUAL_PASS）——同 fixture 唯一变量。

### 3. 参数名铁律
`param_slider` 的 `baseArgsJson` 必须用原生工具契约参数名（`eps_m`/`min_pts`），严禁 sklearn 名（`eps`/`min_samples`/`n_clusters`）。对照：case12 r6（sklearn 名滑块死渲）→ r7（原生名滑块渲染）。**注意此为 agent 执行谬误非平台 bug**——但平台侧应考虑渲染死绑定时的诚实披露而非静默无渲染。

### 4. fixture 缝合预处理
join 键怪癖（Natural Earth ISO_A3_EH=-99）在 fixture 制备期缝合——case08 WB mrnev 参数取最新非空值，169/177 国命中，根除运行时 join 失败类。

### 5. 深合并语义
`frame_product_update` 按 frame_id 深合并（092fc9a53 修复）——标题修订不再销毁数据绑定，实战验证通过。

## 五、已验证修复清单

master 已落地修复在 rerun 中的实战验证：
- `generate_chart` 多序列（92e4e3f3）：case24 潮位双线图渲染实证
- frame_product 深合并（092fc9a53）：case09 标题修订保绑定实证
- pseudo-ref 守卫（8085fa375）：全战役零 pseudo-ref 死因复发
- Pi spawn catalog 自愈（#2568）：全程零 catalog-poisoning 事故

## 六、修复优先级建议

**#2570 > #2569 > spec→style 物化断裂 > recipe planner 语义层**

#2570 影响面最广（一切 dense point spec），且处方级绕过（产品封禁）以牺牲产品化通道能力为代价——治本需产品决策：categorical 数据禁 density 主表达/recipe 密度步骤 opt-in/finalize 自动隐藏非专题 automount/设计方案浮层 finalize 后自闭合。

## 七、遗留事项

- case07 popup 交互补验（低成本专项）
- Phase 2 全量视觉回归+lint/typecheck/test/build 未启动
- 原生 bivariate 链（case08）STALE_PREVIEW 闭环未竟——手工表达式回退路径已验证可用
