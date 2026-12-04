# REVIEW_R1 — GOAL-20261130-03（三项独立评审 + 逐条处置）

评审对象：`66012c10e616b16d1ac97d600a45a31745998c50`（R1 冻结候选；后续修复 commit 追加）。
评审员 A（正确性/架构/GIS 语义）、B（安全/并发/权限/资源）、C（UI/旅程/测试盲区）——均未参与实现，独立读 diff。

## A — 正确性/架构/GIS 语义

| 发现 | 严重度 | 处置 | 证据 |
|---|---|---|---|
| 顶层 id 与 `_wfid` 并存时行/handle 样本身份分裂 | P1 | **confirmed → fixed** | 共享 `resolveRowId` 纳入 `_wfid`（顶层 id 仍优先，与 G14 `identity.resolve_feature_id` 实际语义一致）；新增 `resolveRowIdField` 同序解析；handle 样本用同一解析器，混合身份字段拒绝发布。回归：顶层 id=1 + `_wfid` 并存 → selected_ids=['1']/id_field='$id'。 |
| 时窗未进入 handle/保存视图/导出的过滤范围 | P1 | **confirmed → fixed** | `composedFilterAst` 纳入 `temporalWindowForRef(ref).where`；与分页 hook 同一 `composeWhereAnd`。回归：时窗谓词 `when` 进入 selection handle scope。 |
| j53 100k 翻页后 scrollTop 被旧布局钳制 | P1 | **confirmed → fixed** | 不以计数文本为布局完成信号；新增 `attribute-virtual-spacer`，等真实高度 `400×28` 后再滚动。j53 3 passed。 |
| selection handle stale 静默空表 | P2 | **confirmed → fixed** | stale/error 独立横幅 + 返回全部；错误态数据面为空，绝不回退全表。回归：stale/error 两例。 |
| inline 空串被当缺失，与后端排序不一致 | P2 | **confirmed → fixed** | 字符串桶仅判断 `typeof value==='string'`；空串有效。回归断言改为空串 < 'a'。 |
| 字段详情聚合未绑定表格 revision | P2 | **confirmed → fixed** | `AttributeFieldDetail.revision` 透传 `fetchLayerAggregate({revision})`；回归断言 revision=7。 |

## B — 安全/并发/权限/资源

| 发现 | 严重度 | 处置 | 证据 |
|---|---|---|---|
| 客户端筛选合成不镜像 terms≤16 / 2048B 预算 | P2 | **confirmed → fixed** | 预算下沉 where 域属主 `whereAstWithinBudget`；`buildColumnFilter`、面板动作、`usePagedLayerTable` 实际 fetch 边界三处共用。超预算 typed `badQuery` 且不发请求；422 归 badQuery。回归：17 叶、in 字节超限、10 列条件+12 列搜索。 |
| Decimal→float 放行非有限属性（1e400→inf）毒化读路径 | P2 | **confirmed → fixed** | 上传归一 + **权威 geojson_guard 属性数值叶**双闸（覆盖直连管线）；非有限 typed 拒绝、不铸 ref。回归 3 passed（float 坐标成功 / 非有限属性拒绝 / 无 Decimal）。 |
| 编辑成功后 reload 复用旧 revision，必然 409 | P3 | **confirmed → fixed** | dialog 将 `receipt.content_revision_after` 传 panel；`reload(anchorRevision)` 锚定静默落新数据。回归：onCommitted(8)。 |
| handle 选择集编辑只打 ≤50 样本 | P3 | **confirmed → fixed（安全降级）** | handle 权威数 > 样本数时禁用编辑/导出所选并显式披露；引导「导出过滤结果」或缩小选择。 |
| handle 导出所选只导 ≤50 样本 | P3 | **confirmed → fixed（安全降级）** | 同上禁用；删除 5000 死帽。完整 handle 交付需 data-delivery 支持 handle scope（本线未扩 downloader，记录后续）。 |
| inline contains/startswith 对数值/布尔 String() 强转 | P3 | **confirmed → fixed** | 仅字符串值命中，与服务端 `evaluate_where` 对齐。回归：数值 123 不命中 contains。 |
| date between 缺 from≤to 校验 | P3 | **confirmed → fixed** | 倒置区间 typed 拒绝。回归 added。 |
| busy 期间切层，旧动作发布进新层 | P3 | **confirmed → fixed** | `layerIdRef` 捕获/核对；select-all 与 save-view 均在 await 后核对。 |
| haystack 缓存缺列集维度 | P3 | **confirmed → fixed** | 缓存 `{colsKey,text}`，列集变化不复用旧 haystack。 |
| 死导出 / labelKey 假映射 / 脚本删 DB 竞态 / stub 重复生成 100k | P3 | **部分 fixed / 部分接受** | 删除三个死导出；labelKey 仅保留真实词表（ne/gt/lt 不再伪造映射）；real-stack 脚本等端口释放再删 DB；stub 100k 重建成本属测试工具可接受（不改产品逻辑，记录）。 |

B 核查通过：筛选注入/allowlist、编辑越权、Pi/事件通道、hook 迟到响应、资源帽均无新增安全路径。

## C — UI/旅程/测试盲区

| 发现 | 严重度 | 处置 | 证据 |
|---|---|---|---|
| Esc 关闭菜单/对话框连锁折叠 Dock | P1 | **confirmed → fixed** | 菜单 document capture 消费 Escape；对话框 overlay capture 先于 Dock React bubble 消费并关闭。回归：外层 onKeyDown 不触发。 |
| 计数行重复「· 共 · 共 N」 | P2 | **confirmed → fixed** | `countsLine` 四片段拼接；回归整串 `显示 1 · 共 120`。 |
| 仅看选中 stale/error 静默回退全表 | P2 | **confirmed → fixed** | 同 A：独立横幅 + 空数据面 + 返回全部。 |
| handle 选择集导出/编辑静默收窄 | P1 | **confirmed → fixed（安全降级）** | 禁用两个动作 + 同屏原因；不静默按 50 行交付。 |
| 列菜单被矮 Dock overflow 裁剪 | P2 | **confirmed → fixed** | Portal 到 body + 固定定位 + 右缘钳制/自动上翻。回归：menu.parentElement===body。 |
| role=grid 声明不完整键盘/ARIA 契约 | P2 | **confirmed → fixed（最小方案）** | 改用仓库既有 `role="table"`；补 rowheader/cell/columnheader、aria-rowindex（表头=1，数据从 2）、rowcount/colcount；保留 Enter/Space 行选择。 |
| 对话框 aria-modal 无焦点陷阱 | P2 | **confirmed → fixed** | 复用 `useDialogFocus`（初始焦点/Tab 围栏/Esc/焦点归还）；overlay 改 fixed 全视口。 |
| 关键路径未覆盖 + DeliveryPreview mock 不完整 | P2 | **confirmed → fixed** | 补 selection stale/error、handle 操作边界、Esc、revision、重复提交、菜单 Portal、时窗、预算、动态 i18n 键族；DeliveryPreview mock 补完整 `source/requested_format/formats/...`。 |
| 分支 map/selection 既有测试红 | P2 | **disproved-as-regression（基线已有）** | 同一 10 文件子集在 pristine 316d8d159 同样 **50 failed / 10 files**；全量 6587 passed / 50 failed，失败文件本线未触碰。见 TESTS/LEDGER 基线平价证据。 |
| 动态 i18n 键族不在静态扫描器覆盖内 | P3 | **confirmed → fixed** | 新增 `i18n-keys.test.ts` 钉住 `edit.type_*`/`invalid_*`/`colMenu.op*` 中英文键族。 |

## 处置汇总

- P1：6 项全部 fixed（A3 + C3）。
- P2：11 项全部 fixed 或有基线证据排除为本线回归。
- P3：9 项全部 fixed；2 项测试工具/后续 handle-delivery 能力明确记录（非产品静默降级）。
- R1 修复后回归：后端 **121 passed**；前端相关 **449 passed**；j53 浏览器 **3 passed**；主 tsc 0 errors；eslint 0/0。
