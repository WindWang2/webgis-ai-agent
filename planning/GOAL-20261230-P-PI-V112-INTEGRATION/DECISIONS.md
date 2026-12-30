# DECISIONS — GOAL-20261230-P-PI-V112-INTEGRATION

## D1（2026-12-30）：网络故障开局的环境处置

- 事实：开局 github.com DNS 污染（`2001:2::94` / fake-IP）+ 本地代理节点失联，
  `git fetch`/`gh`/pip/npm 全部 TLS EOF；worktree 内 `pip install -r
  requirements-dev.txt` 失败。后台探针 3 轮后网络恢复，fetch 与 gh 四读补做
  完成（origin/master 无前移）。
- 决策：Python 运行环境**只读复用主 checkout `.venv`**（Python 3.12.15；与
  基线的 requirements.txt / requirements-dev.txt / requirements.lock 三文件
  `diff` 全同 → 语义等价基线环境）；装坏的 worktree venv 删除。frontend
  `node_modules` 以符号链接复用主 checkout 安装树（package.json 与
  pnpm-lock.yaml 与基线全同）。v1.12.0 对象此前会话已按 D4（P5）显式 URL
  自真身取入本机 submodule 对象库 → gitlink 切换与哨兵隔离克隆全程离线完成。
- 影响：本波 Python/前端命令全部来自基线等价环境；主 checkout 未被写入。

## D2（2026-12-30）：升级前预算基线读数的口径

- 事实：任务书要求「预算字段与升级前逐字节一致」；worktree 无 v1.11.0 构建
  产物，且 vendor 构建计数上限 2（升级 1 + 回退验证 1）。
- 决策：升级前读数 = **基线宿主 b2494b95b + `PI_VENDOR_DIR` 指向主 checkout
  已构建的 v1.11.0 vendor（只读引用）**实测 `pi_doctor.py --json` 与
  `pi_tool_description_budget.py --check --report --json`（预算测量单一来源
  `pi_surface_budget_report`）；P5 final 产物（tier2 16910/18432 headroom=1522、
  surface 31408/32768 headroom=1360）作为跨波参照如实并列——surface 65 字符
  漂移源自 P5 之后的宿主演进（R6/deep-5 工具面变更），与 vendor pin 无关；
  本波不变量以「升级前后同基线宿主两读逐字节相等」判定（14 项 facts 全等，
  已由 `pi_doctor.before.json` vs `pi_doctor.after.json` 逐键比对脚本证实）。

## D3（2026-12-30）：缓存键根因修复的语义取舍（D5 碰撞的闭合）

- 事实：v1.10/v1.11/v1.12 三 pin 聚合器 sha256[:16] 同为 `843110b7616ae3bb`，
  D5 的键碰撞对第三 pin 延续；本波升级构建仍以缓存命中完成（修复落地前），
  check:model-data 对 v1.12.0 in-repo 聚合器校验通过（种子数据内容有效）。
- 决策：命名空间 `<agg16>-p<pin12>` 复合键 + `SOURCE` 四元指纹 + 命中前
  pin 实算校验；遗留条目（无 SOURCE）拒绝、SOURCE pin 匹配则迁移复用。
  **代价显式化**：共享同一聚合器 digest 的 pin 切换不再免费命中——SOURCE
  pin 失配 → 在线构建或按官方 tarball 重新播种（P5 D5 的官方离线通道）。
  本机现存 `843110b7616ae3bb` 条目按 P5 D5 记录的真实来源回填 SOURCE
  （harvest pin=968e9384…、来源=pi-ai@1.11.0 官方 tarball）；回退验证构建
  （计数 2/2）以该条目走迁移命中路径，同时验证回退与迁移两契约。
- 拒绝的替代：把 SOURCE pin 改记为当前 pin 以保住命中（= 伪造来源，违背
  D5 根因语义）——否决。

## D4（2026-12-30）：B3 审计事件的持久化承载

- 事实：`_heal_catalog_poisoned_worker` 与预算终态此前只有 logger + 进程内
  计数（重启失忆）；任务书允许迁移 0134 在「根因修复需持久化」时落盘。
- 决策：新增追加型表 `pi_runtime_audit_events`（0134，kind 封闭词表
  CHECK），写入面 `pi_runtime_audit.py` fire-and-forget 独立短事务；
  **迁移 0134 的承载对象是 B 组审计事件持久化**（缓存键修复本身是文件系统
  面，不需要落库——如实区分，不以「缓存键需持久化」为名立项）。
  fresh create_all 开发库上表缺席 = 写入诚实降级（进程内指标仍在），
  这是刻意的松耦合，表不进 ORM metadata（insert-only 轻量构造）。

## D5（2026-12-30）：directCallError 观测块的诚实口径

- 事实：vendor 侧 `ToolDefinition.directCallError` 应答（ADR-0362 C37 消费
  面）在 vendor 进程内完成、不经宿主遥测——宿主拿不到逐事件计数。
- 决策：pi-observability 的 `direct_call_surface` 块只暴露宿主真实可见面
  （deferred 直呼的代理包装/拒绝/直调计数），note 字段写明「vendor
  directCallError 应答不经宿主遥测」；不以宿主计数冒充 vendor 事件数。
  真正的逐事件观测归 vendor 转录面（上游能力，不在本波范围）。

## D6（2026-12-30）：观测端点与 i18n 资源的共享文件接触

- 事实：C5 要求面板展示三块新观测；端点
  `app/api/routes/session_model_views.py`、schema
  `app/schemas/session_context_views_schema.py` 与 i18n
  `frontend/messages/{zh-CN,en-US}/chat.json` 不在本波所有权清单，但它们
  是 pi-observability 面（ADR-0339 起）的 Pi 域既有共享文件，且历史上由
  p2/p4/p5 各 Pi 波增量扩展；本波任务书亦无另外两条 prompt 占用它们的记录
  （仓库内无波次 README，四读已核实）。
- 决策：增量式扩展（三可选块 + 有事实才渲染），归属矩阵与接触理由记入
  `DEDUP_MATRIX.md`；收尾 `simulate_merge` 对同波分支实测单写者冲突，
  BLOCKED 则按任务书在本分支内消除。

## D7（2026-12-31）：P-vs-F 迁移 fork 的 BLOCKED 处置

- 事实：`simulate_merge`（P vs `zcode/f-20261230-b2494b95b`）判 BLOCKED——
  F 分支的 0132（modelops_lineage_owner）与本波 0134 都以 0131 为 down；
  任务书预分配写 0132=P1 / 0133=P2 / 0134=P3，实际 F 用了 0132。P-vs-A 全轴 clear。
- 决策：本分支内**不改**——把 0134 改挂尚不存在的 0133 会断本支单头
  （`alembic heads`/`alloc_migration --check` 立红），比合并时 fork 更糟。
  按仓库既有集成收口纪律（`104bab1f9` 五路集成「迁移撞号重编」先例）在
  合并时重挂 0134 的 down_revision 到彼时链头并复验单头；PR body 如实
  携带该判定与消除计划。收尾前对 A/F 两分支各复跑一次 simulate_merge 取最新判定。
