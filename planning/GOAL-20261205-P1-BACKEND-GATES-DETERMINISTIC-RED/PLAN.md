# PLAN — P1 后端门禁确定性红灯清零（8 WP 顺序）

基线 `fdb208fb4` ｜ worktree `../wt-20261205-p1` ｜ 全部写操作由主 agent 独占

## 依赖图与执行序

1. **WP4**（层边界 signing.py + flag 登记）— 独立，小改
2. **WP3**（迁移 ×2 表 + 1 索引）— 独立；`alembic upgrade head` 以 SQLite 验证
3. **WP6**（methodology event_table）— 待 subagent B 根因
4. **WP2**（xfail 台账）— 待 subagent B；修完顺带处理 sqlite_fk_noop 新表登记（WP3 后）
5. **WP7**（两个路由测试族）— 待 subagent B
6. **WP5**（assertless ×19 文件补断言）— 清单已提取（见 BASELINE）
7. **WP1**（response_model ×22 + 派生快照刷新）— 最大改动，放后；快照刷新（OpenAPI/api-docs/field-contract/scope-matrix）在全部 API 面改动定稿后一次性做
8. **WP8**（CHANGELOG 0.1.7）— 收尾
9. 终验：验收清单逐条跑两遍 + ruff + `git diff --check` + 边界自查 → subagent 对抗 review → 清偿 → push + PR

## WP1 决策预记（据 subagent A 审计）

- 22 端点全部补 response_model；**EXCLUSIONS 只增「真·流式/二进制」**，审计证明 22 个均非流式 → 原则上零新增豁免；若实现中发现确需豁免，逐条附证据。
- 定制 Response 端点（publications 读者面 5、map_comparison ref、cube ×2）挂 docs-only 模型：直接返回 Response 时 FastAPI 跳过 response_model 序列化，字节零风险；ETag/304 语义不破坏。
- 模型去向：print_layout 2 → `print_layout_schema.py`（extra="allow" 镜像）；diagram 3 → 新建 `app/schemas/diagram_symbol_schema.py`；publications 作者面 8 → `ApiResponse`；读者面 5 → `publication_schema.py` 信封/GeoJSON 宽模型；cube 2 → `cube_window_schema.py` 回执模型；model_authoring diff 1 → 路由文件内 route-local（extra="forbid" 惯例）；map_comparison ref → 同文件 `dict[str, object]` 先例。
- 字节稳定性：嵌套动态载荷一律 `Dict[str, Any]`（不建嵌套模型），顶层字段序与 service dict 插入序一致 → 挂模前后响应逐字节一致（print_layout_schema 文件头同款纪律）。

## WP5 口径

- 修 19 文件全部超基线条目（强于 goal 的 11 文件清单）；禁改基线；`check` 输出中 `x assertless_tests` 行数归零为达标线。
- 其余 debt 类别（frontend_explicit_any / except_silent / god_modules / unannotated_defs / dict_str_any）为 10-23 以来陈债（d73b0d47d CI 已红 380 条，取证 run 47507562442），修复面与本波文件所有权冲突（frontend 归 P2；app/tools/registry.py、app/services/chat/** 归 P4/P5）→ 不动，记 D3 + PR body 披露。

## 验证纪律

- 每 WP：改动 → 亲自跑该 WP 验收命令 → 记 LEDGER。
- 关键子集跑两遍；pytest 加 `--no-cov`；并行度 ≤2。
- 快照类改动先 `git diff --stat` 审视再提交。
