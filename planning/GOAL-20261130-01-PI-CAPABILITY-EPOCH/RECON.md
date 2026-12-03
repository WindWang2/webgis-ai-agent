# RECON — Pi 能力代际治理（本 worktree 316d8d159 实测复核）

> 勘察基准：本任务 worktree（HEAD = origin/master `316d8d159`）。三个并行 Explore agents
> 的报告经本文件 path:line 复核后才采纳；agents 初读自 docs 旧分支（567786f57），
> 行号漂移已按本 worktree 修正。

## 1. 代际事实源（现状）

| 代际 | 权威 | 计算点 | spawn 锚定 | 消费 |
|---|---|---|---|---|
| surface generation | runtime manifest fingerprint | `app/lib/gis/runtime_manifest.py:607`（SHA-256 canonical） | `pi_rpc_client.py:591-596` 读回 dump `registry_generation` → `spawn_surface_generation`（:405-407 声明，空=v2 dump fail-open） | `agent_pi_bridge.py:2486 surface_generation_stale` |
| config generation | `model_config.config_generation()` | `app/services/chat/model_config.py:106-116`（sha256 base_url\nmodel\napi_key [:16]） | `pi_rpc_client.py:682-684` | `agent_pi_bridge.py:2573 config_generation_stale` |

- manifest 投影版本 `MANIFEST_VERSION = 4`（runtime_manifest.py:47）。
- dump 形状 v4：`{version:4, abi, registry_generation, surface_fingerprint, tools:[{spec, exposure, namespace, annotations}]}`（`pi_native_surface.py:506-582`）；kill switch `PI_TOOL_ABI=0` → v2（无 spec/无 generation → 全链 fail-open）。

## 2. 回收机制（现状，勿重建）

- `agent_pi_bridge.py:2509 _recycle_worker`：`_respawn_lock` 下双检 + 持 turn 锁（1s 有界）互斥；在飞 turn 一律 deferred；`stop()+start()`；`record_surface_recycle(reason)`（`pi_surface_metrics.py:105`）。
- 调用点：`app/api/routes/chat.py:836-849`（每 turn 准入，先 surface 后 config，增值不阻断）；`app/api/routes/config.py:129-136`（POST /config/llm 全池扫描）。
- kill switch：`PI_SURFACE_HOT_RECYCLE`（agent_pi_bridge.py:2496，唯一读取点）。
- 池：`PiBridgePool`（agent_pi_bridge.py:4617+，`PI_BRIDGE_POOL_SIZE` 默认 1，md5(session) 亲和）；`_active_turns` 模块级表（:1245）+ `pi_turn_context.PiTurnRegistry`（Redis，跨进程 active-turn 登记）+ turn lease 跨进程 writer 锁（distributed_lock）。

## 3. 执行面准入（现状）

- 回调链：Pi 扩展 `app/extensions/webgis-tools/index.mjs` → HTTP POST `/pi-tools/execute`（`app/api/routes/pi_tools.py:52`）→ bridge secret（常量时比较）→ turn token → live-turn 校验（409）→ `dispatch_tool`（agent_pi_bridge.py:618 `stale_surface_gate` → ToolDispatchService.dispatch）。
- `stale_surface_gate`（`pi_bridge_surface_gate.py:201-249`）：fingerprint echo 对照 turn SurfaceReceipt（`pi_surface_receipt.py`，per-turn 存储，turn 终态 evict）；面成员 scope（`PI_SURFACE_SCOPE_ENFORCE` 默认 ON）；deferred 工具 discovery grant（≤16/turn，幂等）；grant 后续调用 fresh-spec 复检（非空 echo 无法现编译 → fail-closed）。
- dispatch 闸：tier3 确认（registry.py:1424-1437）+ `required_permission`/credentials 经 `evaluate_capability_policy`（capability_policy.py:100-140，fail_closed for worker 域）+ capability bind INELIGIBLE typed 拒绝（tool_dispatch_service.py:441-575）。

## 4. manifest 刷新触发点（现状）

| 触发 | 位置 | 时机 |
|---|---|---|
| `set_tool_registry` | `agent_pi_bridge.py:210-228` → `refresh_runtime_manifest()` | lifespan 注入一次（app/main.py:452-455） |
| 扩展投影变化 | `extensions_platform/refresh.py:24 make_projection_refresher`（main.py:358-360 挂钩）→ `compile_runtime_manifest(tool_registry)` + `rm._cached_manifest = manifest` + strict 降级告警 | 每次激活/停用/回滚/吊销 |
| **技能动态注册：无** | `load_skills` 调用点 `config.py:387`（upload）、`config.py:414`（refresh route）、`skill_surface_refresh.py:62`（agent 工具）、`tools/__init__.py:257`（init，set_tool_registry 之前） | **只 load_skills，不重算 manifest/generation** ← 核心缺口 G1 |

## 5. 技能/模型/扩展三层（现状）

- 目录技能（`app/tools/skills.py:615-632`）：扫 `app/skills/`；`.py` 需 skills-lock.json 哈希登记（fail-closed quarantine）且模块定义 `register_skills/register`；`.md` 只进 `_md_skills` 文档面（不注册工具）。
- 结构化技能库（`app/services/gis_harness/skills/`）：YAML SkillContract v2（version/deprecated/fingerprint），resolver deterministic-first；`gis_skill_search/detail/replay_check/policy` + `gis_skill_job_prepare/start/status`（tier=2）工具面；执行体逐步回 ToolDispatchService 同闸；版本不匹配 typed 拒绝（skill_job_tools.py:31）。
- 模型包（`app/services/workflow_runtime/registry.py:74 PackageRegistry`）：draft→published→deprecated 词表；`publish`（:165）有服务入口，**`deprecate` 无专职方法**（词表就绪、无入口）；`resolve(require_published=True)`；`umodel_` 前缀共用词表；`app/tools/model_authoring_tools.py` 8 工具（tier=2，publish 在 :436）。
- 扩展平台（`app/extensions_platform/`）：host 生命周期（activate/deactivate/upgrade/revoke，版本 pin、认证 gate、broker 同源 capability policy）；投影变化 → refresh.py 钩子（已重算 manifest）。`app/extensions/webgis-tools/index.mjs` 是 Pi 的 JS 扩展（与 extensions_platform 无关）。

## 6. 可见性/诊断面（现状）

- `GET /chat/sessions/{id}/runtime`（`session_model_views.py:289-298`，owner 校验，`SessionRuntimeResponse` extra=allow：turns/totals/budget/provider_health/vendor_session_stats）——**无能力代际投影**。
- `GET /api/v1/metrics/digest`（admin，`metrics.py:14-60`）：`pi_surface`（含 surface_recycles）+ `pi_vendor_events` 段。
- `scripts/pi_doctor.py`：6 域（vendor/build/extension/surface/rpc/env），`--json`，runtime_mode 词表与 /health 共享；facts 含 expected_config_generation。
- 前端：`session-model-selector.tsx`（模型域事实）、`ops/system-health-panel.tsx`、chat-tab.tsx 为多线共享加性接线面；**无任何代际/doctor UI**。
- runbook：`docs/agent-runtime/pi-upgrade-runbook.md`、`tool-surface.md`。

## 7. 测试基线（现状）

- 漂移回收：`tests/unit/test_pi_surface_refresh.py`（generation drift/same-gen/turn-in-flight/kill-switch/no-fact/recycle-failure/lock-held）。
- config 代际：`tests/integration/test_pi_model_config_generation.py`。
- dump/spec/echo：`test_pi_tool_spec.py`、`test_pi_dynamic_surface.py`、`test_pi_surface_receipt.py`、`test_pi_surface_abi_route.py`、`test_pi_abi_adversarial.py`。
- 技能两层真相：`test_pi_cancellation_unified.py:278`（断言 native layer refreshed=False）。
- **缺**：动态注册后 manifest/generation 重算的行为测试；多 worker A/B/C 场景；capability epoch 可见性。
- 车道：`PI_JOURNEY_E2E=1`（真实 rpc-entry + stub LLM，`test_pi_stub_llm_journeys.py` 架构）；门禁 `scripts/ci-local.sh`；OpenAPI 快照 `API_SNAPSHOT_UPDATE=1 pytest tests/quality/test_api_compatibility.py`；api-docs `python scripts/gen_api_docs.py`；迁移领号 `scripts/alloc_migration.py`。

## 8. 上游核验（WP1，2026-11-30 双源实测）

- `gh api repos/earendil-works/pi/releases/latest` → v1.7.0，draft=false，prerelease=false，published 2026-11-27T17:01:43Z，target=main。
- `git ls-remote --tags` → 最新 tag v1.7.0 = `fb0fe823539f6d04850f6e34748c01f01f212e1f`（轻量 tag 直指 commit，与 gitlink 一致）。
- 上游 main 领先 351 commits（bare clone 实测 `rev-list --count fb0fe823..main`）——内容为 p3 桌面壳/chord/零星 ai 修复，均未进 stable release；按任务纪律 main 只调研、不 pin。
- **裁决：不改 gitlink**（stable 即当前 pin v1.7.0）。矩阵/契约文档已在 master 更新到 v1.7.0（ADR-0307），无文档滞后。
