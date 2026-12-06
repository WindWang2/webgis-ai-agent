# REVIEW — GOAL-20261206-P3 图集出版工作台 v2

- Reviewer：只读对抗 review subagent（独立于实现者；逐文件 diff + 实测探针：
  pytest 复跑 147 passed 对拍 / merge-reject 探针 / split 帽探针 / 边界逐文件核对）。
- 审查对象：commit `0a6841193`（单 commit on `origin/master c8b93d7b4`）。
- 结论：**ACCEPT-after-fixes**（P2-1/P2-2 须在下个提交修复——均已清偿，见下）。
- 计数：**P0 ×0 / P1 ×0 / P2 ×3 / P3 ×6**。

## 逐条清偿

| # | 级别 | 发现 | 处置 |
|---|---|---|---|
| P2-1 | P2 | REST `grid_summary` 不重放 `grid_edits`（提交编辑后响应摘要仍是编辑前值，toast/摘要行失真；j63 因面板改用 editedSheets 被掩盖） | **已修复**：抽 `planner.apply_grid_edits` 共用重放函数，`_grid_summary_for_response` 同源重放；`sheet_count` 语义 = 生效（启用）幅数；REST 测试加固（disable 后断言摘要 5）。覆盖：`test_grid_edits_disable_reflects_in_plan` |
| P2-2 | P2 | 方向键只 `setFocusedId` 不移 DOM 焦点——焦点留在已变 `-1` 的原格，真实浏览器连续方向键卡死；旧测试只断言 tabindex 属性（假绿） | **已修复**：`handleCellKeyDown` 对 `[data-sheet-id=nextId]` 实调 `.focus()`；测试改为断言 `document.activeElement` 真实移动。覆盖：`方向键移动真实 DOM 焦点` 用例 |
| P2-3 | P2 | `role="grid"` 直接含 `role="gridcell"` 无 `role="row"`——ARIA 结构违规（axe `aria-required-children`，serious；当前冒烟只扫默认态未拦截） | **已修复**：容器降级为 `role="listbox" aria-multiselectable="true"`，格 `role="option"`（aria-selected/aria-disabled 均合法支持）。lint 通过 |
| P3-1 | P3 | 包络覆盖对任意单格禁用均失明（docstring「整条边行/列才 fail」表述过强） | **已修复（表述）**：`union_covers_request` docstring 改为如实声明包络级保守判据语义（洞由 disabled + disabled_sheet_count 披露；门 6 成员页集合一致性另证）；行为不变（设计如此，诚实披露非假绿） |
| P3-2 | P3 | `atlas_index_map_fmt_invalid` typed 400 不可达（FastAPI 422 pattern 先拦） | **保留（死键无害）**：双保险词表语义；前端 `EXPORT_ERROR_KEYS` 该键为兜底映射，测试口径 `in (400,422)` 如实。不为消除死键放松 REST 形状防线 |
| P3-3 | P3 | index-map 回填 blind UPDATE 并发丢更新 | **保留（记录）**：单用户交互流（导出按钮）并发概率极低；真原子合并需行级 JSON merge（超本波最小接触面）。已知限制如实披露 |
| P3-4 | P3 | `_op_split` 后缀探测截断塌缩可无界 while | **已修复**：n<64 有界 + 塌缩 typed `grid_edit_invalid`（指引先重命名父格） |
| P3-5 | P3 | 走廊/网格分派靠 `total_length_m` 结构探针（将来演化静默翻分支） | **已修复**：两计划模型加 `plan_kind: Literal["grid","corridor"]` 显式标记；planner/executor 分派改读 `plan_kind` |
| P3-6 | P3 | `_validate_line` 不拒相邻重复点（零长段 Geod.inv 方位角 NaN 污染）；`_sheet_rectangle` 未用参数；`GridPlanEditOp` extra 键仅模型层生效 | **部分修复**：零长段逐段 typed 拒绝（`corridor_invalid_line`，测试补相邻重复点用例）；未用参数与 extra 键为低危风格项，不追改（REST 校验器白名单已拦未知键） |

## 正向确认（review 复核无误）

走廊里程公式（ceil+EPS/起点锚定/末幅外插/clamped 中心）、覆盖率采样、
0/0.2/大重叠邻接判定（对角被满覆盖条件正确排除）、includeIndex 与互斥
双面守卫、门 6 启用格数与 <3 索引页披露语义一致、redaction 白名单形状
检查 + `centerline` 唯一生产者 + 双帽兜底、前后端词表逐字一致、边界零违规、
测试均为真断言。

## 未清偿项

无（P2 全清偿；P3-2/P3-3/P3-6 余项为有意保留的低危项，理由如上）。
