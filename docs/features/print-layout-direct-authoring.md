# 纸面版式直接交互工作台（G34 + GOAL-20261130-04）

面向两类读者的单一文档：**使用者**（纸面编辑怎么做、每个动作背后发生了什么）
与**维护者**（模块地图、坐标纪律、不变量、回归资产）。

## 用户指南：纸面上直接编辑

打开：地图工作台 → 制图模式 → 「制图」标签 → 版式子页 → 「打开版式工作台」。

### 你能做什么

| 动作 | 操作 | 背后发生什么 |
|---|---|---|
| 选择 | 点击组件框；Shift+点击加选/减选；空白处拖框选 | 只更新本地选中态，零网络 |
| 移动 | 拖动组件框 | 逐帧只画本地 ghost；松手写入**草稿** |
| 缩放 | 选中后拖 8 个方向把手（无旋转——版式模型没有旋转字段） | 同上；对侧边/角固定 |
| 微调 | 选中后方向键（0.5mm）；Shift+方向键（5mm） | 一次原子草稿编辑 |
| 对齐/等距 | 选中 ≥2（等距 ≥3）后用属性栏按钮 | 与后端 `align`/`distribute` op 同语义的本地预览 |
| 层次 | 「置顶/置底」 | reorder 语义（z 归一化），锁定组件不可重排 |
| 撤销草稿 | Ctrl+Z / Ctrl+Shift+Z 或按钮 | 只撤**未提交**草稿；提交后的撤销走系统机制 |
| 吸附 | 纸面左上「吸附开/关」 | 组件边/中心、页边/页心、安全区对齐提示 |
| 预览 | 「预览」按钮 | 草稿在手=预览**草稿**（徽标显示「草稿（未提交）」）；否则预览已提交版 |
| 提交 | 「应用」按钮 | 最小 operation 经 propose 校验 → 一次 CAS 写入；失败零写入并显示原因 |
| 导出 | PDF/SVG/PNG 按钮 | 真实出版渲染（rsvg/WeasyPrint），成品进既有交付链 |

### 多页纪律

页面列表切换当前页。**在页上拖动 = 写该页的页级覆写**（override），
其他页与基础版式不受影响；「主计划页」的编辑改基础版式。锁定组件
（🔒，来自用户锁）可选中查看但不可手势改写——任何绕过尝试都会被
后端整笔拒绝（零写入）。

### 与 Agent 协作

- 你在 UI 的当前页与选中组件会**显式发布**给后端（有界、可随时消失——
  缺席不代表没人编辑），Agent 据此理解「把刚才选中的图例放右下」。
- Agent 的修改走同一服务、同一 CAS、同一锁规则；其提交出现在你的
  「已提交版本」中。若它在你编辑期间提交，面板显示冲突横幅：
  你的草稿**不会**被覆盖，可「以新版本重套我的改动」或刷新。
- Agent 的提交可以撤销（用户可撤销 Agent 提交段；有并行用户编辑时
  拒绝撤销以保护你的改动）。

### 文字与组件能力边界

文本内容/字体/字号/行距/对齐/字重、图例列数、地图槽适配（contain/crop）
只在组件**实际拥有**该字段时显示编辑项。文字溢出、图例放不下、字体缺字
以 typed 诊断显示（不静默截断）；导出格式的能力边界如实披露。

## 维护者指南

### 模块地图

| 文件 | 职责 |
|---|---|
| `frontend/lib/print-layout/paper-geometry.ts` | 屏幕↔mm 纯函数（起点基准换算、μm 舍入、吸附、框选、对齐/等距镜像） |
| `frontend/lib/print-layout/plan-diff.ts` | committed↔draft → 最小 operation（同值分组批量；z 归一化 reorder；不可表达退 replace_plan） |
| `frontend/lib/print-layout/contracts.ts` | 状态机：gesture-* 事务（ghost 只渲染）、页作用域提交、有界草稿 undo/redo、external-drift |
| `frontend/components/workbench/print-layout-overlay.tsx` | 手势层（pointer capture、把手、框选、参考线、tooltip、键盘） |
| `frontend/components/workbench/print-layout-panel.tsx` | 面板组装：最小 op apply、防抖 propose 校验、drift 横幅+rebase、author-context 发布、草稿预览 |
| `app/services/print_layout_authoring/author_context.py` | 有界编辑现场注册表（UI 发布、只读投影、absent=None） |
| `app/services/print_layout_authoring/service.py` | inspect 作者上下文段；preview(plan_override) 只读草稿编译 |
| `app/services/gis_situation/{contract,compiler,projection}.py` | `MapContext.print_authoring` additive 事实 + `<print_authoring>` 投影行 |

### 不变量（改代码前先读）

1. **毫米是唯一持久坐标**。屏幕换算永远 `mm = (client - rect)/scale`，
   以 pointerdown 快照为基准单次换算，μm（0.001mm）舍入；绝不逐帧累加
   delta，绝不持久化 client px。缩放只改 scale。
2. **手势零后端写**。move 期间只有本地 ghost（rAF 合帧）；提交 =
   显式 Apply → propose（权威校验）→ apply（一次 CAS）。无效操作零写入。
3. **单一事实源**。committed = `MapSpec.layout.print_layout`；草稿只在
   面板内存；无 localStorage 第二作者文档；撤销分两层——草稿级（reducer
   栈，≤50，未提交）与提交后（系统 undo/checkpoint/agent_undo）。
4. **锁是后端权威**。前端 locked 投影只做 UX 前门；任何绕过在
   `operations._assert_locks_preserved` 整笔拒绝（含页 override 旁路）。
5. **页作用域**。非主计划页上的手势写该页 overrides（`set_pages` op），
   基础版式不动；页集合变化不可最小表达 → `replace_plan` 兜底（仍 CAS+锁收口）。
6. **cancel 稳定句柄**。overlay 的取消只能来自五个显式入口（Esc/
   pointercancel/lostpointercapture/缩放变化/卸载），经 `cancelRef`——
   父组件重渲染（含 ghost 引发的）绝不能经 effect cleanup 取消手势。
7. **absent ≠ 空**。作者上下文未发布 = `None`；Agent 不得把缺席当成
   「无人编辑」，UI 草稿内容永不上传。

### 回归资产

| 层 | 资产 | 命令 |
|---|---|---|
| 几何/diff/reducer | `frontend/lib/print-layout/*.test.ts` | `pnpm vitest run lib/print-layout` |
| 手势交互 | `frontend/components/workbench/print-layout-overlay.test.tsx` | 同上（jsdom pointer，见文件头说明） |
| 面板回归 | `frontend/components/workbench/print-layout-panel.test.tsx` | 同上 |
| 性能门禁 | `frontend/lib/print-layout/paper-geometry.perf.test.ts` | `pnpm vitest run paper-geometry.perf`（争抢显式 SKIP 纪律见文件头） |
| 后端作者上下文/草稿预览/投影 | `tests/cartography/test_g34_direct_authoring.py` | `pytest tests/cartography/test_g34_direct_authoring.py` |
| 页作用域/导出 oracle | `tests/cartography/test_g34_paper_production.py` | `pytest tests/cartography/test_g34_paper_production.py` |
| 真实服务旅程 J1/J3 | `tests/integration/test_g34_direct_authoring_journey.py` | `pytest tests/integration/test_g34_direct_authoring_journey.py`（重阶段锁内跑媒体编码） |
| 浏览器旅程 J4 | `frontend/e2e/journeys/j54-print-layout-direct.journey.ts` | `pnpm exec playwright test j54`（registry: `goal-carto-direct-authoring`） |
| 既有 G34 产物 oracle | `tests/cartography/test_g34_print_layout_authoring.py` 等 | 见 `planning/GOAL-20261130-04-CARTO-DIRECT-AUTHORING/TESTS.md` |

### 设计取舍记录

- **为什么不造新 op**：`operations.OPS` 已覆盖手势语义（set_frame/align/
  distribute/reorder/set_visibility/set_pages…）；新增 op 会扩攻击面且与
  Pi 工具面分叉。手势 = 最小 op 组合。
- **为什么 Apply 是显式的**：MapSpec mutation 是可审计事实（provenance/
  undo/checkpoint 全在链上）；每手势自动提交会污染历史且与并发编辑
  （CAS/SUPERSEDED）交互更差。草稿级撤销提供无代价试错。
- **为什么草稿预览在服务端**：唯一真实渲染器在编译器；前端 HTML 模拟
  会冒充成图。`preview(plan_override)` 复用同一安全编译面，零持久化，
  回执 `plan_source=draft` 与 committed 明确区分。
- **已知边界**：无旋转（schema 无字段）；z-order 只提供置顶/置底
  （reorder 语义）；进程重启后编辑现场缺席（诚实语义，UI 重新发布）。
