# PR: feat(gis-model): evidence-bound task-to-model promotion and verified reusable skill evolution harness

## 来源（issue / 文档债 / 任务书）

- 目标来源：GOAL-20261201-08-GIS-TASK-TO-MODEL-EVOLUTION。
- Baseline：`origin/master @ bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`。执行时建立独立 worktree；交付前 `origin/master` 已前移至 `bf00e4a10827bf404018dafbb5df29253c6d5b5b`，路径级重叠检查仅命中无关 journey 文件，无本线文件冲突。
- Dedup：启动时核查 open/merged PR；#2277 提供 ModelDocument/PackageRegistry 基础，#2312/#2313/#2301/#2315 提供批次、能力代次、证据连续性与直接作者面；本线只做证据绑定提炼/验证/复用增量。避让 #2314 attribute-table 路径。

## 根因与证据（Problem Evidence）

1. `ReplayTrace` 是 bounded sanitized summary，不是完整 DAG；`tool_calls` 顺序不能证明数据依赖。现有 artifact registry 的 `inputs` 与 ref descriptor 才是 producer→consumer 权威。
2. 成功轨迹缺少进入 ModelDocument 的授权、参数泛化、CAS 草稿、动态验证、发布门禁与 Agent 发现/实例化闭环。
3. 旧 admission 只显式拒绝 error，未拒绝 repeated/unknown/cancelled；shape-only descriptor 也不能作为精确内容证据。
4. 普通 draft package 可被 generic runtime 列出/发布/实例化，验证包需要隔离；receipt 必须绑定确切 document/package fingerprint。

## 改动清单（Architecture & Files）

- 新增 `trace_promotion.py`：只读 preview、artifact-lineage DAG、required 参数槽、typed findings、精确证据锚、幂等键。
- 新增 `diff.py`：canonical fingerprint/provenance/metadata/layout-only 分类。
- 扩展 `ModelDocument`/`ModelDraft`：`successful_trace` source、审计 evidence、私有 `evidence_json`；migrations 0112/0113/0114。
- 扩展 `ModelAuthoringService`/REST/Pi tools：preview→confirm→CAS draft→original replay/transfer→evidence-gated publish→reusable discovery。
- 验证包使用私有 `umodel_validation_*` namespace 与显式 `__validation__` marker；generic publish/resolve/list/run 拒绝，验证走既有 runtime 与 org quota。
- PackageRegistry 身份增加 project scope；同 owner 同 slug 不再跨项目解析或弃用。
- recorder 分别记录 capability/tool registry digest；生产 TOOL_RESULTS 逐 call 发射 call_id 与 geojson_ref，legacy 重复同名无 ID 结果 fail closed。
- 前端 Model Builder 增加提炼/动态验证/发布门；预览确认绑定 trace+document digest，输入变化立即使确认失效。
- Windows Pi adapter 仅增加两处 CRLF 容忍；vendor/pi、host、codemode、capability-epoch 未改。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/model_authoring/ tests/unit/test_skill_induction.py tests/harness_replay/test_replay_schema.py tests/unit/test_pi_extension_control_boundary.py tests/unit/test_pi_extension_turn_token.py tests/unit/test_pi_extension_hardening.py tests/unit/workflow_runtime/ --no-cov -q` → 744 passed, 63 warnings。
- `pytest tests/integration/test_trace_promotion_journey.py --no-cov -q` → 2 passed；含真实 dispatcher、独立 Shapely/pyproj oracle、并发幂等、跨 session 拒绝、陈旧证据/篡改 receipt 拒绝、真实 `collect_turn` recorder 契约。
- `PI_JOURNEY_E2E=1 PYTHONUTF8=1 pytest tests/integration/test_pi_trace_promotion_journey.py --no-cov -q` → 1 passed；真实 vendor 从 deferred 面经 `tool_search` 发现、声明 merge、bridge callback、dispatcher 与 instantiation。
- fresh DB `alembic upgrade head` 后 `pytest tests/integration/test_pi_model_builder_journey.py --no-cov -q` → 1 passed。
- `pnpm exec vitest run components/model-builder/trace-promotion-panel.test.tsx components/model-builder/model-builder-tab.test.tsx lib/api/model-authoring.test.ts lib/workflow/model-graph.test.ts test/i18n --maxWorkers=1` → 94 passed。
- `pnpm exec eslint ... --max-warnings 0` → clean；`CI=1 pnpm exec playwright test -g "journey-55" --workers=1 --reporter=line` → 1 passed。
- `alembic heads` → `0114_workflow_package_project_scope (head)`；changed-file Ruff、compileall、`git diff --check` → clean。
- 关键 journey 均重复通过；preview 100-sample benchmark median 19.526 ms / p95 23.248 ms。
- 仓库级 local gate 仍被既有 Ruff/debt/dependency/import/skills-lock 问题阻断；full frontend typecheck 仅剩既有 `j28-query-views` 三项错误，均已记录，未做无关修复。

## Review 意见与清偿（Independent Review）

- Reviewer：独立 `review` subagent（slot C，无 child agents）。
- R1：P0×2 / P1×7 / P2×8，全部修复并补回归：source/receipt 绕过、Pi session 覆盖、验证包隔离、registry digest、artifact count、无 ID 结果、replay label、discovery pointer、shape-only evidence、downgrade、field finding、CAS/binding、import、diff、前端确认、recorder proof。
- R2：无剩余 P0；2×P1 + 9×P2/P3 全部修复并补回归：逐 call 结果发射、mandatory-stage/per-call 完整性、验证 namespace marker、失败实例 tombstone、immutable source typed 409、shape-only preview、prior-turn input、强制 preview digest、project-scoped package identity、receipt level/model/package 绑定、长 slug 哈希、前端 stale response、diff/legacy result 语义。
- Final：broad backend 744 passed；trace unit 39 passed；dispatcher/recorder 2 passed；real Pi 1 passed；fresh-head Model Builder 1 passed；frontend 94 passed；迁移/0114/Ruff/diff-check 通过。用户限制最多 3 个子代理，因此未再派第四个独立 agent；R2 后由作者对 frozen diff 做最终复验。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：schema/API 均为 additive；`successful_trace` 与 `evidence_json` 可空/向后兼容；旧 manual 模型行为不变。
- 回滚：revert 本 PR；若只需停用新入口，不注册新 Pi tools/不调用新 REST 路由即可。0113 downgrade 在存在 trace 草稿时拒绝，先归档/迁移再降级；0114 downgrade 在同 owner/package/version 跨项目重复时拒绝。
- 残余风险：typed fan-in/multi-output 当前 fail closed；Postgres 迁移未在本地实跑；repo 级 baseline gate 仍有无关失败。

## Delivery

- PR: https://github.com/WindWang2/webgis-ai-agent/pull/2344 （open，未 merge）。
- 远端分支：`zcode/goal-gis-task-to-model-evolution-20261201-20261201T162334Z`。
- 本地功能提交 `c7d1feee8` 与远端 feature commit `444e52c53c921a89dc8f4a93f7323e22957933e5` 的 tree 完全一致；SHA 差异仅来自 GitHub API 对作者时区和 message 末尾换行的规范化。
- 交付时 GitHub HTTPS Git TLS 与 `gh` keyring 不可用，改用现有 credential helper 通过 GitHub Git Data API 创建 branch/ref/PR；未输出或保存凭据。
- PR 最终状态核对目标：`open`、`draft=false`、`mergeable=true`、49 files、2 commits（1 feature + 1 delivery docs）；`CI: not_waited`。

## Out of Scope

- 不实现 ModelDocument 多输入端口/多输出 typed fan-in；当前契约不支持，明确拒绝而非伪造。
- 不修改 Pi vendor/host/codemode/capability epoch；不改 #2314 attribute-table 路径。
- 不引入平行 registry/runtime/state machine；不处理无关 baseline lint/typecheck 债务。
