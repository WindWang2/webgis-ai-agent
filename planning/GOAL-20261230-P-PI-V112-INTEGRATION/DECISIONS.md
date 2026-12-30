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
  **磁盘实况与交付边界（review P1-② 修正，2026-12-31）**：真实构建先于
  复合键代码落地（升级构建命中 legacy 键 `843110b7616ae3bb`，manifest 亦
  为 legacy 格式），故本机现存条目**无 SOURCE 文件**——「按 P5 D5 记录
  回填 SOURCE」未执行（事后无法机器验证彼时来源记录，冒写即伪造出处）；
  「回退验证构建 2/2 实跑迁移命中」未执行（结构性不可行：cap=2 内先建
  v1.11.0 会覆盖 v1.12.0 构建产物，尾建需第 3 次构建超上限——这正是
  回退验证改由脚本行为测试承载的原因，见 REVIEW 自检）。迁移命中 /
  legacy 无 SOURCE 拒绝 / 键同 pin 异拒绝三契约由
  `tests/test_build_vendor_pi_script.py` 行为锁覆盖（11 passed）。
  **真实回退口径**：revert gitlink → 构建脚本对 legacy 条目 typed 拒绝
  （fail-closed）→ 在线构建或按 P5 D5 官方 tarball 通道重新播种后离线构建。
- 拒绝的替代：把 SOURCE pin 改记为当前 pin 以保住命中（= 伪造来源，违背
  D5 根因语义）——否决；事后手写 SOURCE 回填本机条目（无法验证彼时
  来源记录，同罪）——否决。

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

## D8（2026-12-31）：ci-local --fast 的 dependency-bounds 门基线同红处置

- 事实：收尾 `ci-local --fast` 在 ruff/mypy/debt-ratchet 三段全绿后，于
  `dependency bounds (lint job, #1512)` 段 abort——`sqlalchemy[asyncio]
  >=2.0.25,<2.2` 被门本身判「放行击穿版本（首个不安全版本 2.1.0；#1512
  实测 2.1.1）」，requirements 与 pyproject 各计一处，共 2 处 FAIL。
  三个门输入（`scripts/check_dependency_bounds.py`、`requirements.txt`、
  `pyproject.toml`）经 `git show b2494b95b:<file>` 逐字节比对与基线全同
  ——判定按构造等同基线：**基线在该门同样红**。
- 决策：requirements.txt / requirements.lock 属零改动红线，本分支不可修
  该门（收紧上界必然改红线文件）。处置 = 如实记录基线红 + 手动补跑该门
  之后的全部 --fast 段（eslint / typecheck / vitest / contract tier /
  import boundaries / skills lock + source registry），逐段留退出码证据；
  PR body「验证命令」节写明 ci-local --fast 的真实退出码与唯一红点归属
  （基线既有、红线不可改），不以跳过或改门换取 exit 0。

## D9（2026-12-31）：F383/F387 定性修正——基线既有红，非负载敏感

- 事实：`tests/unit/test_r6_p3_proto_ops_fixes.py` 的 f383×4 + f387×1
  （真实进程编排 kill 竞态，测试文件内嵌 Node 编排脚本）先在负载 26.6
  下两败；降载后（6.94）本分支仍 4 failed 1 passed——「负载敏感」假设
  被推翻；在基线原样 worktree `wt-20261230-f-base`（b2494b95b）负载
  6.11 复跑同样 4 failed 1 passed。测试文件经 `git show` 比对与基线
  逐字节相同。
- 决策：定性从「负载敏感偶发族」修正为「基线既有红（同机环境相关，
  真实进程回收判定）」，与本分支零代码关联；PR body 相应节按此口径
  改写并携带基线 worktree 对照数据。该文件不在本波 21 项所有权内，
  不越权修复。

## D10（2026-12-31）：eslint/typecheck 两段基线同红处置（手动补跑证据链）

- 事实：ci-local --fast 手动补跑中 eslint 段 9 errors+6 warnings、
  typecheck 段 11 errors——与 F 分支提交 `84962c5ab`「eslint 9 错 +
  tsc 11 错清偿」数字精确对应，即基线既有前端债（F 波在其分支清偿）。
  eslint 报错文件（chart-core / mcda-weights.test / frame-grid /
  bivariate-legend.test / legends.tsx）与本波 frontend diff
  （pi-observability-panel / registry / j101 / j102 / chat.json×2）
  零交集；tsc 11 错全部位于 python-workbench / workbench / mapspec 等
  基线测试文件——11 个报错文件经 `git show b2494b95b:` 逐一比对
  全部与基线逐字节相同。
- 决策：与 D8 同口径——如实记录基线红归属 + 本波零关联证据；本波
  frontend 触碰文件自身 eslint/tsc 干净（不在任何报错清单）。逐段
  退出码与文件级证据写入 PR body 验证节。

## D11（2026-12-31）：vitest / contract-tier / import-boundaries 三段基线同红处置

- 事实（手动补跑六段全量退出码：eslint=1 / typecheck=2 / vitest=1 /
  contract-tier=1 / import-boundaries=1 / skills+source-registry=0/0）：
  ① contract-tier 与 import-boundaries 同败一条——
  `app/core/bridge_secret.py` import `app.lib.runtime.file_lock` 违反
  ADR-0216（bridge_secret 与基线 byte-same；本波 diff 零触及
  app/core/**、app/lib/**）；② vitest 两红——
  `use-sse-stream.explorer.test.ts` 的 `vi.mock(tokenStore)` 缺
  `onAuthIdentityLeft`（mock 漂移；涉案两文件 byte-same，正对 F 分支
  提交 `84962c5ab`「mock 漂移清偿」）与固定延时棘轮实测 84/41 vs 基线
  83/41（本波未触碰任何 frontend `*.test.*` 文件——`git diff --name-only`
  为空，故 84 按构造继承自基线；F 分支在同基线亦实测 84，其分支清偿至
  51 并下调 json）；③ 其余 100/101 contract 用例全过。
- 决策：三段红全部归属基线既有债（F 波在其分支清偿），本波零关联、
  不越权清偿（F 波已认领，重复清偿制造合并冲突）。本波自有权重文件在
  全部门零违规。逐段退出码与 byte-same 证据入 PR body 验证节。
