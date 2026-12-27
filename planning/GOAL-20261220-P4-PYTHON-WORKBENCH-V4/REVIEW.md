# REVIEW — GOAL-20261220-P4-PYTHON-WORKBENCH-V4（独立对抗评审与清偿记录）

评审方式：独立只读 subagent 以最挑剔视角审查全部未提交改动（后端编排/路由/schema/迁移/测试 + 前端组件/api client/旅程），并对照契约面（allowlist / extra=forbid / 迁移护栏 / 占用面）与文档诚实性。

## 总判定

**无 P0。2 P1 + 4 P2 + 11 P3；P1 与 P2 全部清偿，P3 清偿 5 条、其余如实披露。**

## P1（已清偿）

| # | 问题 | 清偿 |
|---|---|---|
| P1-1 | `applyReplayDraft` 无确认整体替换单元格流，持久化随即覆盖 localStorage —— 误点回放即销毁未保存工作簿 | 替换前把当前工作流暂存（`stashWorkbenchDrafts`，独立键）；回放横幅新增「撤销回放」一键找回（`popStashedWorkbenchDrafts`）；vitest 新用例钉住（含暂存语义 + 清除草稿时一并清除） |
| P1-2 | 回放丢弃 `draft.input_refs`，与 ADR/用户指南「带入输入引用」不一致 | 代码格 `inputRefsText` 载入 `input_refs.join(', ')`；vitest 断言请求面 |

## P2（已清偿）

| # | 问题 | 清偿 |
|---|---|---|
| P2-1 | compare 跨会话 404 断言被并进畸形容错测试（丢函数头） | 补回独立 `test_compare_session_guard`；新增 `test_replay_discloses_workspace_script_drift`（P2-3 配套） |
| P2-2 | 工作区 >256KiB 脚本全文读入 → 响应模型越界 500 | 读取带字节帽（`_MAX_DRAFT_CODE_BYTES`，与 schema code 上限一致）；超帽 typed `workspace_script_too_large` 诚实缺席 |
| P2-3 | 回放取当前工作区内容不与 `code_sha256` 复核（漂移后冒充原脚本） | 读取后按原始字节重算 sha 比对；漂移 → `code_source="workspace_script_drifted"` 如实披露（与执行面复核同口径）+ 专测 |
| P2-4 | `docs/assets/adr-0348-j82-async-cancel.png` 被 j82 旅程运行覆写（二进制副产品） | `git checkout --` 还原；最终验证序列安排在旅程运行之后不再触碰 |

## P3（清偿 5 条 / 披露 6 条）

已清偿：P3-3 拒绝行透传 `env_requirements`（拒绝行保持完整回放面）；P3-4 剪贴板失败不冒充「已复制」；P3-6 `hasMeaningfulDrafts` 纳入 `inputRefsText`；P3-9 ADR 测试计数更正为实际分布（后端 +43 / 前端 +18）；ADR 补「按锁校验为提交时点语义」披露（P3-11 的文档面）。

披露未改（含理由）：
- P3-1 异步临界区内 `importlib.metadata` 同步查询（帽 100、µs 级、租约/宽限期兜底）；
- P3-2 env-lock 重复生成覆盖 `generated_at`（重新生成是合法诉求——脚本可复跑；审计面以运行历史为准）；
- P3-5 依赖图节点 `role="button"` 无激活语义（焦点/aria/方向键已可达；纯展示面）；
- P3-7 `MAX_BYTES` 实为 UTF-16 code unit 数（保守方向：实际字节 ≤ 该数，帽不松）；命名保留以免面扩散；
- P3-8 conftest teardown cancel 未 await（既有模式；最终套件无 task-destroyed 警告输出）；
- P3-10 依赖图打开期间编辑不自动重刷（重开即重取；避免打开态高频请求）。

## 重点打击面核验（无问题项，评审原文要点）

- WP1 续租竞态干净（队空退出窗口无 await、条件 UPDATE 不复活终态行、双写只延长租约、cancel 先翻转后 remove_queued）；
- 两进程测试时序不随慢机翻转（sweep 首查在宽限内；SIGKILL 后 sweep 于 death+2.9s > 最迟到期 death+2.5s，单向余量）；
- WP2 次序无行/锁泄漏（busy→回放校验→env→锁校验→acquire；拒绝行不持跨实例锁；引用面全会话域过滤，无客户端内联锁可绕过）；
- 四新端点全挂 `require_owned_session`，PUBLIC_MUTATING_ALLOWLIST 零新增；extra=forbid 保持；迁移 0127 与模型/护栏一致；占用面零触碰；无 Boolean 字面量违例；
- 前端无跨会话残留（面板 `key={sessionId}` 重挂）；
- j95 stub 镜像真后端 inline 诚实缺席 + `syncPosts==2` 钉死不自动执行；「两进程测试」「不安装任何包」「回放不自动执行」三条声明可由代码与测试直接证实。

## 环境与既有失败（如实）

- 本机无 docker / PostgreSQL server：`alembic upgrade head` 走 SQLite 全链 + `alloc_migration.py --check`（117 OK）+ 迁移护栏测试；真实 PostGIS 由 CI db-migrations lane 覆盖；
- `pnpm run lint` 退出码非 0：2 个问题均在**干净 master 原样文件**（`components/map/profile-cursor-overlay.test.tsx` require 导入 error、`components/map/map-components/legend-authored-items.test.tsx` 未用 screen warning），由 qa-openapi-b2（P3 占用面）带入 master，本波被边界禁止触碰（文件与 origin/master 逐字节一致已验证）；
- `refresh_derived_artifacts.py --check` 终态全 fresh（api-docs / scope 矩阵 / OpenAPI 快照 / RELEASE_READINESS / QUALITY_MANIFEST / contract-drift 等均按命令刷新）。
