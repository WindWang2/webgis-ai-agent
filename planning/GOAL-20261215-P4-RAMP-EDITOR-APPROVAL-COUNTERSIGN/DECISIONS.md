# DECISIONS — GOAL-20261215-P4

- **D1 分级算法复用**：四种自动方法直接调用 `app/lib/cartography/classify.py::classify_values`（权威实现，Fisher-Jenks DP + 降采样纪律已在库内）；本波服务层只补 `manual`（校验调用方 breaks）与计数/空级披露包装。不重写算法，零口径漂移。
- **D2 palette 语义**：MapSpec `palette` 是**名字引用**（StrictStr，目录键）；自定义色带的 hex 列表只出现在编辑器 API/模板存层面与 `legend_spec.palette_colors` 派生面。编辑器「自定义色带」存为模板内嵌 colors，写回 MapSpec 时映射到最近目录名或在模板面保存（不发明 MapSpec 新字段——红线：不改 mapspec_schema.py 字段定义）。
- **D3 k 域**：编辑器 API k∈[2,16]（目标书口径，breaks≤17）；`validate` 面按写回目标披露 SharedExpressionConfig 的 k≤9 约束（告警面），容器约束 2–17 硬校验。
- **D4 会签挂接**：不改动既有四动作转移表；会签 = `approval_mode='countersign'` 下 approve 的**记账式**扩展（达到阈值才翻转 approved，同事务），publish 增前置门禁 typed 409。单人 approve 路径零行为变化（存量数据 approval_mode NULL = single）。
- **D5 委派审计**：不扩 `atlas_approval_events` 的 action CHECK（非加性迁移风险）；委派/撤回以 `approval_delegations` 行态（active/withdrawn + created/withdrawn 审计列）作为 append 式台账，行不删。
- **D6 工作流域落点**：工作流模板无独立审批状态机（ADR-0341 = RBAC 面），会签以 `domain='workflow'` 的共享三表挂 template_id；publish 路由（workflow_templates.py）在调 `publish_workflow_template` 前调本波 gate（≤5 行接线）。workflow_templates.py 的审批段接线计入本波审批段所有权（header 所有权清单的「工作流模板审批段」）。
- **D7 迁移号 0122**：P3 已本地领 0121（其 PR 未开放）；本波领 0122，down_revision=0120（本 worktree master head）。rebase 时若 0121 已上 master → down_revision 改链 0121，保持 heads=1；若本波先合，P3 需自行顺延（DEDUP_MATRIX 记录）。
- **D8 水位上抬**：`_MANAGED_WATERMARK` 0119→0122（atlas_approvals 加列对存量 SQLite 必须走迁移；0120/0121 相应被纳入升级链，0121 在 rebase 后存在）。同步 test_review_migration_cutover.py 两处断言。
- **D9 i18n**：`rampEditor` 新命名空间（zh-CN/en-US 同键集）；messages.ts 按 1 命名空间 5 处物理行注册（目标书「1 行注册」= 1 命名空间口径，P3 同款）。atlasGrid.json / workflow*.json 只新增键。
- **D10 预览零突变**：POST preview 走 `compile_mapspec_to_svg_detailed` 纯编译（候选 doc 不落会话存储），产物字节入会话生成文件目录的只读预览引用（artifact ref），复用既有渲染链、零新渲染器；无 rsvg 环境诚实 503 typed（与导出面同码）。
