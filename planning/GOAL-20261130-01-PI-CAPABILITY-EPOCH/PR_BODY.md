# PR 正文 — Pi 原生 GIS 能力代际治理与动态技能安全生效 Harness

GOAL-20261130-01-PI-CAPABILITY-EPOCH · 分支 `zcode/goal-pi-capability-epoch-20261130-20261130T154817Z` · 基线 `316d8d159`（origin/master @ 2026-11-30）· 最终 commit 见 `git rev-parse HEAD` · Pi pin `fb0fe8235`（v1.7.0，未变更）· `CI: not_waited`

## 用户旅程与真实结果

1. 运维上传一个新技能（`POST /config/skills`）→ 响应带 `capability_epoch`
   证据（generation before/after 前缀 + `native_mode`）→ **下一 turn 边界
   worker 自动换代**，新工具对模型原生可见（真实进程 journey 证明：dump v2
   经真实扩展注册后，同一 prompt 的调用经真实 `/pi-tools/execute`（真实
   bridge secret + 真实 HMAC turn token + 真实 ToolDispatchService）返回
   `{"x": 1}` 并留下 turn receipt；旧代 dump 上同一调用以错误终态收场）。
2. 同名工具 schema/权限变化 → generation 翻转（v5 投影含 descriptor 全契约
   摘要）→ 换代检测不再失明；撤销的工具在执行真相处 typed
   `UNKNOWN_TOOL`，旧 schema echo typed `SURFACE_FINGERPRINT_MISMATCH`。
3. 用户在会话运行时视图看到能力代际状态（闭词表两状态词，无指纹）；
   运维在 digest `pi_capability_epoch` 段与「系统健康 → Pi 能力代际」卡
   看到 per-worker 状态与有界变更历史。
4. 模型包弃用：`webgis_model_builder_deprecate`（published → deprecated，
   幂等、不可逆）；弃用版本 `resolve(require_published)` typed
   `MODEL_NOT_PUBLISHED`（含显式 version 分支的语义修正）。

## 目标范围 / 非目标

目标：让工具、GIS skills、扩展、模型包的版本/契约/授权变化在 Pi 原生
工具发现与真实执行中可靠生效且可观测。非目标（未触碰）：02 generated
files/下载、03 属性表/字段、04 print-layout、05 批量父层；不升级 Pi pin
（stable 双源核验仍为 v1.7.0；上游 main +351 commits 未发布且为桌面壳向，
见矩阵 §8）；不新建第二 recycle/manifest/registry 权威。

## 设计决策（详见 planning/…/DECISIONS.md）

- D1 anchored refresh：`refresh_runtime_manifest_if_anchored()`（仅
  set_tool_registry 锚定后生效；非阻塞取锁杜绝
  compile→init_tools→load_skills→compile 自死锁；权威优先对齐注入
  registry）；`load_skills` 单点接线；`PI_CAPABILITY_EPOCH_REFRESH=0`
  回滚开关。
- D2 工具投影增 `descriptor_fingerprint`（schema/权限/副作用全契约），
  MANIFEST_VERSION 4→5（v3/v4 同惯例：持久计划诚实判 stale）。
- D3 只读投影模块 `pi_capability_epoch`：闭词表
  `up_to_date/stale/pending/blocked/unknown/unavailable`；有界变更历史
  ring（≤32，指纹前缀，无 session/owner/路径）。
- D4 `refresh_skill_surface` 诚实分层：native 层按代际事实四态回答
  "何时可见"（替换与 ADR-0286 D4 自动换代矛盾的"永远需 operator
  respawn"旧报告）。
- D5 可见性：digest 段（admin）/runtime 端点块（用户级）/技能路由证据
  字段/前端卡（zh+en）。
- D6 `PackageRegistry.deprecate` 最小服务面 + resolve(require_published)
  显式版本过滤修正（弃用版本此前可被解析并实例化——语义修复，破坏性
  影响见"兼容性"）。
- D6b 观测读快速路径：缓存命中无锁直读；编译期间读者拿旧代快照
  （1k descriptors 实测编译 ~1.5s、读 p95 <1ms，预算 2.5s/50ms）。

## 去重与 ownership

`planning/…/DEDUP_MATRIX.md`：#2298（v1.7.0 pin+docs）、#2301（续作）、
#2290（provider 闭环）、#2283（schema 卫生）均不重复交付。文件 ownership
见 `planning/…/OWNERSHIP.md`（与 02 线 #2311 仅 3 个生成文件重叠——
api-docs.md + 2 快照，双方均加性，合并后重跑生成器即可）。

## 兼容性 / 迁移 / 回滚

- API 全部加性（`capability_epoch` 字段、digest 段、技能响应证据字段）；
  OpenAPI/api-docs/fields 快照经生成器再生成。openapi.json 同时修复了
  master 既有快照漂移（#2300-#2304 合入后未再生成——clean HEAD 上
  `test_snapshot_matches_and_no_breaking_changes` 失败证据在 TESTS.md）。
- 无 DB 迁移。MANIFEST_VERSION 5 使既有持久计划经 `is_stale_plan`
  诚实判 stale 一次（升级语义先例 v3/v4）。
- resolve(require_published) 显式版本分支开始过滤非 published（此前
  弃用/草稿版本可被显式解析）——这正是弃用语义；若有调用方依赖旧行为
  需改为不带 require_published。
- 回滚：`PI_CAPABILITY_EPOCH_REFRESH=0`（停 anchored 重算）+
  `PI_SURFACE_HOT_RECYCLE=0`（停自动换代）+ `PI_TOOL_ABI=0`（整面 v2）。

## 测试矩阵（真实命令/数量/退出码，详见 planning/…/TESTS.md）

- 新增 25 项后端测试 + 3 项前端 vitest，全绿；关键 red→green 三处
  （generation 失明、v4 投影盲、弃用版本可解析）。
- 真实链：`PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_capability_epoch_journey.py`
  exit 0（真实 v1.7.0 rpc-entry + 真实扩展 + 真实 HTTP 鉴权链 + 真实
  dispatcher）；`pi_doctor` 六域全 PASS。
- 门禁：ruff（CI pin 0.16.8 全量，本线边际 0）、mypy（1 baseline 错误
  @ tenancy.py，非本线 diff）、选定 pytest 车道、前端 typecheck/eslint
  本线文件 0 error。
- 性能：1k descriptors anchored 重编译 ~1.5s（预算 2.5s）；编译期间
  generation 读 p95 <1ms（预算 50ms）。
- 真实服务/浏览器：成都小学+地图 stub-LLM journey 1 passed；G39 raster
  sampling 在真实 redislite Redis + Celery worker + pyarrow GeoParquet
  环境 1 passed；j51 Playwright 在真实 FastAPI + Pi pool + Chromium
  1 passed（digest 对账/键盘/暗色/390px）。
- 未跑：真实 LLM（无凭据，stub 车道为仓库既定替代）、全量 22k pytest
  （按 lane 精选，差异用 master 对照法归属）。cube window journey 在
  master 基线同 verdict 失败（非本线回归；第二栅格域由 G39 满足）。

## baseline 失败（master 同环境复现，非本线回归）

`test_seed_vnext_fields_clean`（#2300 算法元数据）、
`test_response_model_coverage`（#2287/#2294 端点缺 response_model）、
kill-switch 等价/tier guardrail/mapspec/brief 等钉死面（#2300-#2310
工具集漂移）、j28 journey TS 错误（#2303）、openapi 快照漂移（已由本
PR 再生成修复）。详见 TESTS.md 附 master 复现证据。

## 审查发现与修复

R1（独立 3-reviewer：A 正确性/架构、B 安全/并发、C UI/真链/测试盲区）
共 25 项发现：**22 confirmed-fixed**（commit 25033607d——事件循环阻塞
三处、kill switch 谎报 up_to_date、无锁读 None 竞窗、ring 噪音、池截断
诚实、deprecate 并发幂等 + canonical version、blocked 分支确定性测试、
journey 接入 nightly 车道等）、**3 confirmed-wontfix**（快照 churn 流程项、
refresh.py 既有缓存写入风格、ADR-0100 supersession 标注——均已披露）。
R2（全新独立复审：最终 diff 重读 + 反例攻击 + 核心测试交叉运行 + 跨线
冲突核验）结论见 `planning/…/REVIEW_R2.md`。逐条处置在
`planning/…/REVIEW_R1.md`。

## 风险与后续

- ad-hoc 大批（`pytest -k pi`）存在既有批序敏感（master 同批 11 败）；
  本线已把测试恢复语义统一为"失效缓存 + 注入点重置"以不加重污染。
- 后续（不阻塞）：manifest 惰性编译对全局单例时序的依赖可在
  init_tools 幂等化后根治；PackageRegistry deprecate 的组织级审计事件
  可复用既有 audit 通道。

## 核心验收逐项结论

| 项 | 结论 | 证据 |
|---|---|---|
| A stable 双源核验/pin/doctor | **PASS** | releases API + tags 均为 v1.7.0 `fb0fe8235`；gitlink 不变；pi_doctor 六域 PASS |
| B 新增/同名变更/移除 generation；旧代写 fail-closed | **PASS** | D1/D2 red→green；同名 schema/权限翻 generation；撤销 typed UNKNOWN_TOOL；旧 echo MISMATCH |
| C 多 worker 不误杀/不越权/无双执行 | **PASS** | pool=2 A/B/C 测试；R2 12 反例攻击；同代不重复回收 |
| D native discovery/codemode 统一 dispatch/跨租户拒绝 | **PASS** | 既有 discovery/codemode 车道 + epoch 真实进程 journey；跨 turn/scope/token 负例 |
| E 两条 GIS 旅程 + 模型生命周期 | **PASS** | 成都小学/地图 1 passed；G39 真实栅格 1 passed；user model publish→run→deprecate→typed reject 1 passed |
| F UI/诊断 pending/stale/unknown/秘密不泄漏 | **PASS** | runtime/digest/技能响应 + 运维卡；真实浏览器 1 passed；指纹不渲染断言 |
| G stop/recovery/continuation/provider 回归/资源 | **PASS（baseline 失败已归属）** | 584 核心 + 3251 受影响车道；1k descriptors 编译 ~1.5s/读 p95 <1ms；baseline 清单见 TESTS.md |
| H review + PR | **PASS** | R1 25 项处置；R2 独立复审/反例/跨线核验；本 PR |

## 证据

规划与证据：`planning/GOAL-20261130-01-PI-CAPABILITY-EPOCH/`（BASELINE/
RECON/DEDUP_MATRIX/OWNERSHIP/PLAN/DECISIONS/LEDGER/TESTS/REVIEW_R1/
REVIEW_R2/PR_BODY）。
