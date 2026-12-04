# OWNERSHIP — GOAL-20261129-01（01 线：Pi 原生 GIS 长任务上下文连续性与可验证续作）

## 本线独占（可变更）

- `app/services/chat/` 中 Pi/turn-context/context assembly 接线：
  `pi_turn_context.py`、`context_assembler.py`、`context_budget.py`、
  `context_projections.py`、`recovery_summary.py`、`turn_recovery.py`、
  `pi_post_dispatch.py`、`agent_pi_bridge.py`（compaction/usage 投影相关）
- `app/extensions/webgis-tools/` 必要的原生 hook（compaction/session 生命周期监听、续作工具 descriptor）
- `app/services/context_assembly/`
- `app/services/harness_kernel/` 的小型**续作投影**（不重写 journal/settle 权威，只加投影消费）
- `vendor/pi` gitlink、Pi build/doctor/compat 矩阵（`docs/PI_UPSTREAM_COMPAT_MATRIX.md`、`scripts/build-vendor-pi.sh`、`scripts/pi_doctor.py`、`app/services/chat/pi_compat.py`）——**仅本线可变更**；无新 stable 或无必要兼容改动时 pin 保持 v1.7.0
- 本线专属测试（`tests/unit/test_pi_continuity_*`、`tests/integration/` 本线车道）、
  `docs/agent-runtime/context-continuity.md`（新文档）、本 planning 目录

## 只读消费（不得重写）

- `app/services/turn_journal/`（turn 台账权威）
- `app/services/gis_context/`、`app/services/gis_memory/`
- `app/services/mission_runtime/`（recovery 分类只读消费）
- MapSpec CAS、durable jobs、授权 refs、既有 lineage（各自权威）
- #2297 view history（只经公开投影消费）
- #2290 attempt/预算记账（不重复记账）
- ToolRegistry/ToolDispatchService（唯一执行入口，不建第二 registry）

## 共享文件（最小加性接线，保持邻线可独立合并）

实际改动登记（R1 P3-3）：
- `app/api/routes/session_model_views.py`：runtime 路由加性 `continuation`
  块 + `?revalidate=1` flag（WP3/WP5 HTTP 面）
- `app/schemas/session_context_views_schema.py`：SessionRuntimeResponse 加性
  `continuation` 字段（extra=allow 模型加性键）
- `app/lib/gis/capabilities/platform.py`：5 条 planned capability 登记共享
  文件
- `docs/adr/0309-moving-object-trajectory-events.md`（自 0306 重编号）

- `app/main.py`、`app/tools/__init__.py`、manifest/catalog、API generated docs、
  i18n root、前端导航、测试旅程 registry：仅必要加性接线，不重排/不格式化全文
- 新 ADR：先查 `docs/adr/` 最高编号与在途线，按仓库规则分配

## 明确不做（其他线领域）

- 02 线：持久空间查询视图；03 线：network 时变分析；04 线：制图验收修复/成图反馈；
  05 线：多维栅格动态窗口
- 不引入 LiDAR/SAR、不换框架、不做通用平台重构、不做"升级 Pi/模型列表/普通重试/通用 tool search"重复建设

## 变更纪律

- 每个 WP：可运行纵向切片 commit；共享文件改动在 PR 中单列说明集成点
- PR 前刷新 file overlap 检查（`git diff --stat origin/master...HEAD` 对照本文件）
