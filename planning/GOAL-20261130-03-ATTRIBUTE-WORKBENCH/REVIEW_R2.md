# REVIEW_R2 — GOAL-20261130-03（R1 修复后的独立复核）

复核对象：R1 冻结提交 `b9ae26d2c`（复核期间工作树包含后续 R2 修复；最终提交见 LEDGER）。
复核人：原 R1 三位独立评审（均未实现修复）。

## R2-A（正确性/GIS 语义）

| 发现 | 严重度 | 处置 |
|---|---|---|
| j53 100k 只等内联 style.height，布局可能仍为旧高度 | P1 | **confirmed → fixed**：改等 `getBoundingClientRect().height` 与容器 `scrollHeight`，再滚动并等目标行渲染。 |
| handle 总数未知时仍开放样本编辑/导出 | P1 | **confirmed → fixed**：`handle_count_exact!==true || count==null || count!==selected_ids.length` 一律禁用并披露。 |
| 选择视图行点击误用主表首屏 id_field | P2 | **confirmed → fixed**：选择视图 `idField` 优先取 `selection.id_field`；回归覆盖 `_wfid` handle。 |

## R2-B（安全/并发/资源）

| 发现 | 严重度 | 处置 |
|---|---|---|
| 第 17 条列条件超预算后 `buildColumnFilter` 返回 undefined，面板与搜索合成时静默降级为无列筛选/仅搜索 | P2 | **confirmed → fixed**：`applyCondition` 先拒绝 `columnAst===undefined`，不再兜底合成；面板级回归验证条件数不变且无新请求。 |
| 未知总数 handle 仍开放样本操作 | P2 | **confirmed → fixed**：同 R2-A；只有已证实全集等于样本才允许。 |

B 复核通过：Decimal 非有限双闸、content_revision_after 静默 reload、contains/startswith parity、date inversion、切层守卫、haystack 缓存均无残余 P1/P2。

## R2-C（UI/旅程/测试盲区）

| 发现 | 严重度 | 处置 |
|---|---|---|
| 未知计数 handle 样本操作 | P1 | **confirmed → fixed**：同 R2-A/B。 |
| DataDeliveryDialog Esc 连锁折叠 Dock | P1 | **confirmed → fixed**：交付对话框 overlay 增加 capture-phase Escape 消费 + onClose；回归验证外层 onKeyDown 不触发。 |
| Portal 列菜单打开/关闭不管理焦点 | P2 | **confirmed → fixed**：打开后聚焦首个可 Tab 控件，Tab 围栏，关闭后焦点归还触发按钮；回归覆盖。 |

## R2 修复后核心回归

- 前端相关套件（串行 `--maxWorkers=1`）：**56 files / 454 tests passed**。
- j53 mock 浏览器旅程（串行）：**3 passed / 2 skipped（real 档按配置跳过）**。
- 主 TypeScript：**0 errors**；ESLint 本线文件：**0 errors / 0 warnings**。
- 后端最终回归：**121 passed**（含 Decimal/非有限回归与 ingest guard）。

## 结论

R2 提出的 P1/P2 已全部修复并补回归。产品代码层面无未解决 P0/P1/P2。
**PR 状态仍为 draft**：real 档两条核心旅程在本机 Pi 子进程环境阻塞下未验证（见 TESTS.md），且仓库既有 map/selection 套件基线红（50=50 平价证据）；按任务规则不以 mock 冒充 real、不谎称 ready。

## 最终确认

R2 修复提交 `a34ea489e` 后，原 R2-A/B/C 三位评审分别复核各自残余项，均回复“通过”。最终无未解决 P0/P1/P2（产品代码）；draft 原因仅为 real 档环境未验证与仓库既有基线红。
