# DECISIONS — 设计决策与共享权威

## D1 手势 = 现有 operation 组合，不新增 op
`operations.OPS`（17 个封闭操作）已覆盖手势语义。交互提交经 `diffPlans`
得到最小 op 集（同值分组批量），不可表达时退 `replace_plan`（仍一次 CAS +
锁收口）。理由：不扩攻击面、不与 Pi 工具词表分叉、provenance 如实。

## D2 毫米单一持久坐标 + 起点基准换算
`mm = (client − rect)/scale`，pointerdown 拍快照、每帧单次换算、μm 舍入。
绝不逐帧累加、绝不持久化 client px。scale 只由 zoom 决定（0.25–4），
DPR 无关（getBoundingClientRect 是 CSS px）。

## D3 手势事务四段式
pointerdown 拍快照（gesture-begin）→ move 只发 ghost（rAF 合帧，draft/后端
零写入）→ up 终局几何（无位移=点击）→ gesture-commit 一次原子写 draft（含
undo 记录）。Esc/pointercancel/lostcapture/缩放变化/卸载 = 五个显式取消口，
经稳定 `cancelRef`（**生产 bug 教训**：cleanup 依赖不稳定回调会让任何重渲染
取消手势——测试先行抓到）。

## D4 提交显式化：手势只写草稿，Apply 才 CAS
MapSpec mutation 是可审计事实（provenance/undo/checkpoint）；每手势自动
提交会污染历史且放大并发冲突。草稿级 undo/redo（≤50，有界）提供试错；
提交后撤销走系统机制（agent_undo/checkpoint），不建第二全局栈。

## D5 草稿预览在服务端（唯一真实渲染器）
`preview(plan_override)` 复用同一安全编译面：validate_print_layout →
只读编译 → `plan_source=draft` + plan_fingerprint；零持久化、不占 CAS。
默认路径字节不变。前端 ghost 与 committed SVG 同时可见且职责分明
（ghost=交互形状；SVG=已提交版式），不互相冒充。

## D6 作者上下文 = 显式发布、有界、易失
UI 经 `POST /print-layout/author-context` 发布（page/selected ≤32/
revision_seen/draft_dirty 布尔），进程内有界注册表（256 会话 FIFO），
读取时对 committed 计划复核（未知 id 披露），absent=None。Agent 只读
（inspect 段 + situation `print_authoring` 事实）；草稿内容永不上传。

## D7 页作用域手势
非主计划页上的手势写该页 overrides（`set_pages` op 通道，后端已有），
基础版式与其他页不动；页集合变化不可最小表达 → replace_plan 兜底。
undo/redo 记录带作用页。前端 `applyPageOverrides` 镜像后端优先级，
后端 validator/编译器仍权威。

## D8 锁 UX 前门 + 后端权威双保险
locked 组件可选中（看属性）不可手势改写（拖动直接不启动、显示 🔒 原因）；
任何绕过在 `_assert_locks_preserved` 整笔拒绝（零写入，含页 override 旁路）。
skip_locked 显式语义仅供 op 级使用，UI 手势不用。

## D9 迟到/并发纪律
CAS 基线 = inspect 回的 revision（非全局 cursor）。外部提交（SSE revision）
→ drift 横幅：本地草稿保留、用户可选 rebase（diff 出 op 以新 revision 一次
CAS）或刷新。SetLayoutIntent 无 collab doc 推送（现状），对账靠 revision 重取——
如实记录为现状边界，不在本线扩 collab 通道。

## D10 不重复的边界
不重做模板库/成图验收/发布/atlas scheduler（#2278/#2295/#2302/G15/G34 既有）；
repair 用既有 visual_repairs 集群（任务书里的 `cartography_remediation.py`
实际不存在，已核实）；下载/目录新增归 02 线，本线只登记既有 refs。
