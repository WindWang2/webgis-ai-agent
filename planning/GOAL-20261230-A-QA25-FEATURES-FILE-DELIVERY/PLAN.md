# PLAN — GOAL-20261230-A QA25 功能闭合与文件交付全链路

按组推进；每组内先依赖后实现；每轮单一改动 + 定向验证 + 记账。

## 组 A｜#2570 产品模板与 recipe 用户优先（ADR-0364 载体之一）

- A1 ✅ 证据已固定（见 BASELINE.md「组 A 三层共谋证据固定」）。
- A2 数据语义兼容矩阵：`app/services/gis_harness/product_templates.py` 模板选择面增加「数据语义 × LayerRoleSpec」兼容裁决——categorical 簇 id / 分类属性 → 禁 density/heatmap 主表达，改 categorical 分色（cluster palette）；连续数值 → density 可用。矩阵以纯函数 + 常量表落 product_templates.py，配单测正例（确需密度→density 模板）。
- A3 recipe 密度步骤 opt-in：recipes.py poi_distribution_overview 的 `optional_analysis=["kde_density","hotspot"]` 改为 opt-in 门（用户显式密度意图词/显式指定时才注入；展示型 spec + 分析型配方错配 → 拦截 + 跳过步骤显式记录回执审计字段）；落点 planner `_resolve_capabilities` 或 recipe 定义层 + executor skip 传播已自洽，需封 tool_dispatch 旁路的提示性披露（不改 dispatch 全局语义，最小侵入）。
- A4 user-wins 表达钉选：converter `_pin` 判定（analysis_cartography_converter.py:937-946）加守卫——spec 已 authored 聚类/categorical 专题层（cluster_hint_active 已有）时禁止 visual_heatmap pin 覆盖；design_candidates overlay 在 finalize_display 后自闭合（layer_manager.py finalize 批提交处补 pin 清除/候选关闭 + agent 关闭通路 tool_map_design_select 已有 select/deselect 面）。
- A5 组件存活校验：param_slider 生成后不立即被吞——补生成前后组件集合差异测试（components 快照 vs 产品 spec.components）；禁止终局 components=0；修复 components.py 生成链中 distribution 模板吞聚类滑块的路径（若存在）。
- A6 对照回归：pytest 定向回归（模板选择矩阵 + pin 守卫 + finalize 自闭合 + 组件存活）+ j97 旅程（registry.ts 末尾追加）。
- A7 文档：ADR-0364 承载 #2570+#2569 产品决策；UBIQUITOUS_LANGUAGE.md / CONTEXT.md 锚点插入。

## 组 B｜#2569 frame_product 渲染层（ADR-0364 载体之二）

- B1 复现判据已固定（BASELINE.md「#2569 渲染层基线」）。
- B2 ref 水合链：帧视窗与主图同为 injectResolvedRefSources；排查 frame-viewport 内 MapSpecRuntime 对已解析 ref 源的消费差异（effectiveSpec 数据 revision 传递），确保四帧共享 ref 水合真实几何。
- B3 快照与 warmup：capture 前强制 `map.once('idle')`+显式 render 触发（或触发式 redraw 后同步读）；warmup 轮播捕获非空字节校验（dataURL 长度下限），失败帧 typed 披露（snapshot_store error 条目），不静默空帧。
- B4 激活状态机：activateFrame 幂等收敛——已激活帧重复点击零副作用；409 superseded 不静默丢弃 UI 态（回灌 revision 已有，补按钮消解）；settledClean 补 dataRevision 比较；warmup deps 补 refSourcesGeneration。
- B5 revision 一致性：frame-viewport.tsx:166 resolved 事实改实测（读 runtime applied 状态/reconcile 结果），徽标不再回填 desired；frame_product_update 深合并回归测试保持。
- B6 像素验收：vitest 定向（frame-grid/viewport/registry）+ j98（插在 j96 行之前）；jsdom 环境下以单元级替代像素级（真实像素证据经 journey mock 档覆盖）。
- B7 文档：ADR-0364、CONTEXT.md。

## 组 C｜spec→style 物化对账与诚实披露

- C1 物化对账器：runtime-evidence.ts 对账输出缺失层 id 清单（typed 缺层原因：add_failed/style_not_ready/source_missing），compiled=True 只能由全部期望层物化成功派生（后端 mapspec_store is_compiled 联动前端对账证据的回传通道——最小 additive：observation 增 missing_layers 字段）。
- C2 addLayer 吞错治理：runtime.ts:1646-1655 失败升级为结构化记录（layerAddFailures 列表进 observation + typed error 事件回传宿主），reconcile 汇总进 lastError 语义不丢。
- C3 参数死绑定披露：analysis_rerun.py dispatch 前校验 arguments 键 ⊆ registry schema 参数名（typed 422 + 可操作提示列有效名）；前端 param-slider bound 判定同款前检双保险。
- C4 recipe 语义分级：展示型 spec 不注入分析型配方步骤（与 A3 同一门）；跳过步骤入回执审计（skipped_steps 显式记录）。
- C5 遗留闭环：case07 popup——popup 渲染既有单测/组件验证补强；case08 STALE_PREVIEW——tests/unit/bivariate_reliability 已有测试面保住手工表达式回退，补 typed 状态断言。
- C6 回归：runtime-evidence / compiler 定向 vitest + j99（插在 j95 行之前）。
- C7 文档：ADR-0364 补节、UB/CONTEXT 插入。

## 组 D｜权威覆盖与证据闭环（ADR-0365 载体之一）

- D1 覆盖矩阵：BASELINE.md 已列 9 类权威；落 docs/features/generated-files-delivery-ops.md 覆盖矩阵节（File ID/生命周期/证据/授权链逐项）。
- D2 atlas manifest 投影测试（stem 点号：目录行 + detail focused member + preview kind=manifest + owner sidecar 下载链）；temporal 血缘：temporal_detail provenance 增源数据 refs（从 load_plan 读 source/frames 摘要，additive，不改权威状态机）。
- D3 temporal 显式截断：producers.py 用 store 公开导出（media_root/owner_key/read_json）计数全部可读 job → `truncated = count > 50`，撤 len>=50 启发式（ownership 内，不触 store.py）。
- D4 证据分级：verified_outcome=None（超预算）schema/服务/前端一致表达契约测试；未知不升格。
- D5 组展开不变式：四类组 id 授权/去重/typed skip 契约测试补齐（严禁整包放宽授权）。
- D6 回归：旧端点字节兼容对照 + v2 分页/过滤 + j103（插在 j91 行之前）。
- D7 文档：ADR-0365、ops 覆盖矩阵更新。

## 组 E｜下载传输可靠性（ADR-0365 载体之二）

- E1 八条路径契约测试基线（登录/匿名、铸造/兑换、Range/206/416/ETag、401 刷新、过期、owner rotate、批包一次性）——多数已有，缺的补齐并全绿。
- E2 TTL 语义：过期/字节身份变化 typed 409/410 已有（409 实证）；补 410 gone 语义与一键重铸前端入口（面板下载失败 → 自动重铸一次）。
- E3 批量可观测：batch-collection 响应逐项拒绝原因已 typed（manifest.json skipped）；前端面板显示成员状态与取消入口（fetch AbortController）。
- E4 Blob 阈值审计：≥32MiB 零 apiFetchBlob 静态断言测试 + Content-Disposition/nosniff/CSP 头齐全断言。
- E5 票据零泄漏：路由无 logger（实证）；补 uvicorn access log sig 脱敏 filter（app 侧 logging filter，additive）+ 跨主体重放/owner rotate 恒 404 测试（已有，复核）。
- E6 i18n：generatedFiles.json（zh-CN/en-US）下载错误码文案 + j104（插在 j90 行之前）。
- E7 文档：ADR-0365、ops 故障排查节。

## 组 F｜预览安全与保留语义（ADR-0365 载体之三）

- F1 svg/html 永不 inline 契约测试 + 截断标注与预算常量一致测试。
- F2 损坏字节 typed corrupt：PNG/JPEG/PDF/GeoJSON/manifest 损坏样本逐格式测试（零 warning 升格）。
- F3 有界预览扩展：geoparquet/gpkg/flatgeobuf/tiff → typed 仅下载（preview=None），零新依赖。
- F4 Agent 文件工具增强：check_download_eligibility + retention/expiry 查询（refs-only，不返回 URL/票据/路径/字节）。
- F5 保留语义文档化：ops 文档逐权威 GC 出口与投影表现矩阵；零新增 GC/删除端点。
- F6 契约回归 + j105（插在 j89 行之前）。
- F7 文档：ADR-0365、ops 安全语义节与格式矩阵。

## 基础设施

- 迁移 0133：`scripts/alloc_migration.py --alloc 0133 --branch zcode/a-20261230-b2494b95b --revision 0133_<slug> --down 0131_workflow_schedule_run_running_status`；内容=组 A 产品表达决策审计表（product_expression_audit：记录 categorical→density 拦截/pin 覆盖/finalize 自闭合事件，供回执审计）——若论证为纯内存审计则迁移承载 C4 跳过步骤持久审计。upgrade/downgrade 实跑输出贴 PR body。
- 旅程：j97（A6）/j98（B6）/j99（C6）/j103（D6）/j104（E6）/j105（F6）+ registry.ts 锚点行。
- ADR-0364（qa25 平台功能闭合：#2570+#2569+spec→style）；ADR-0365（生成文件交付全链路：D+E+F）。
- 同波合并模拟：对 B 两条分支各跑 simulate_merge.py --stdout。

## 已知决策（详见 DECISIONS.md）

1. eps_m/min_pts 名与真实契约相反 → 通用 schema 交叉校验。
2. temporal store 显式标志在 producers 层以公开导出精确计数实现（store.py 非所有权文件）。
3. 零新增 HTTP 端点 → ownership.json 无需新登记（F4 为 Agent 工具面）。
4. B6 像素验收在 vitest 层以单元级 + journey mock 档承担（无头浏览器像素断言不在本波命令预算内，如实披露）。
