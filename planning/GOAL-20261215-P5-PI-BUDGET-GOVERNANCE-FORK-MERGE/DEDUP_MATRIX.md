# DEDUP_MATRIX — GOAL-20261215-P5-PI-BUDGET-GOVERNANCE-FORK-MERGE

核查时间：2026-12-16（基线 `314a441fa`）｜ open PR：#2456（P1）、#2457（P3）｜ open issue：0

| 本目标项 | 既有/并行工作 | 重叠结论 | 处置 |
|---|---|---|---|
| 预算实测 + 工具说明压缩 | 12-10 P5（瘦身上限、tier1→2 剥离）、12-12 P5（tier2 自适应预算，H26/ADR-0342） | 既有先例是**体积下降**方向的先例（sorted tie-break、剥 title/default、9 件 tier1→2）；本目标不重复瘦身，只加**长度护栏 + 压缩超限描述**与实测记账 | 复用 `sorted(fresh)` tie-break 与投影层事实；不改动 12-12 自适应预算公式 |
| pi_doctor 预算字段 | surface 域既有 strict/cache/switch 字段（ADR-0325~0342 各波） | 无 budget 字段（grep 无 budget 占用/余量键）；纯加性 | facts dict 加性键，不动既有键 |
| 前端预算区 | `pi-observability-panel.tsx`（ADR-0339 WP1） | 既有面板无预算区；模式（原生 SVG + 键盘可达 + chat.json 键）直接沿用 | 加性块 + 加性键 |
| fork-merge 端点 | ADR-0342 H24/H25（fork、fork-compare）、ADR-0344（fork-tree） | 12-13 波把「跨分叉族的会话合并」列为**未入选候选**（未见实现）；现有代码无 merge | 全新端点 `POST .../fork-merge`；不碰 fork/fork-compare/fork-tree 既有语义 |
| fork-tree-panel 合并动作 | fork-tree-panel.tsx（ADR-0344 WP3） | 面板只有节点跳转，无合并动作 | 加性按钮 + 摘要；i18n 只新增键 |
| 哨兵复跑 | SENTINEL §10（12-15，main=036562183） | main 持续前移，本波按惯例复跑出 §11 | 新节 §11，不改既有节 |
| ADR-0347 | 最大已用 0344；P3=0345（PR #2457 未合并）、P4=0346（未合入 master，worktree p4 分支存在） | 本目标 0347 不冲突；若 P3/P4 先合入 master 致 0345/0346 占号，编号仍为 0347（0345/0346 已被各自目标声明，DEDUP 记录在案） | 用 **0347** |

## 兄弟目标边界（同批 2026-12-15）

- P1（#2456）：依赖文件、前端全局检查、派生文件基线、Debt Ratchet / Mypy 棘轮基线、`CHANGELOG.md` —— 本目标零接触。
- P2：六分片残余测试与 harness —— 零接触。
- P3（#2457）：`python_exec` 接口与 `frontend/components/python-workbench/**` —— 零接触。
- P4：色带编辑器与审批会签 —— 零接触。
- 本目标独占：`tool_catalog.py`（描述文本与预算治理）、`session_fork.py`（merge 服务）、`session_model_views.py`（仅新增端点）、`session_context_views_schema.py`、`scripts/pi_doctor.py`、`scripts/pi_upstream_sentinel.py`（如需）、`fork-tree-panel*.tsx`（仅新增合并动作）、`frontend/messages/*/chat.json`（仅新增键）、矩阵 C20+§4、SENTINEL 新节、PI_RUNTIME_CONTRACT 新节、ADR-0347。
