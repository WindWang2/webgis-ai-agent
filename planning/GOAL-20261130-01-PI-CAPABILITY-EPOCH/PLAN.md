# PLAN — GOAL-20261130-01-PI-CAPABILITY-EPOCH

任务 ID：`GOAL-20261130-01-PI-CAPABILITY-EPOCH`
分支：`zcode/goal-pi-capability-epoch-20261130-20261130T154817Z`（自 `316d8d159`）
使命：工具/技能/扩展/模型包的版本与授权变化在 Pi 原生工具发现与真实执行中**可靠、可观测、安全**地生效。

## 核心设计（D 系列，详见 DECISIONS.md）

- **D1 anchored manifest refresh**：`refresh_runtime_manifest_if_anchored()`（runtime_manifest.py）——仅当进程 manifest 已被 `set_tool_registry` 锚定（缓存非空）才重编译；`load_skills` 末尾单点 best-effort 调用。杜绝惰性编译递归（compile→init_tools→load_skills→compile）与启动期空指纹钉死（#1084 语义）。env 总闸 `PI_CAPABILITY_EPOCH_REFRESH`（默认 ON，=0 回到 master 行为）。
- **D2 投影 schema/权限敏感**：`_project_tool` 增加 `descriptor_fingerprint`（registry.descriptor_fingerprint，含 schema/side_effect/required_permission/description 全契约），MANIFEST_VERSION 4→5 —— 同名 schema/权限/副作用变化 → generation 变化 → 既有 turn 边界回收自动接管。持久计划经 `is_stale_plan` 诚实判 stale（v3/v4 升级同惯例）。
- **D3 能力代际投影（只读）**：新模块 `pi_capability_epoch.py`：闭词表 `up_to_date/pending/stale/unknown/blocked/unavailable`；`worker_epoch_state(bridge)` 与 `pool_epoch_snapshot()` 只读投影 spawn vs current（surface+config 双代际）；有界 transition ring（≤32 条：reason、before/after fp12、added/removed/changed ≤16）；kill switch 时状态 `blocked`（诚实披露而非假装 up_to_date）。
- **D4 诚实两层报告**：`refresh_skill_surface` 报告升级——registry 层 refreshed 照旧；native 层从静态 "frozen, operator decision" 改为真实 per-worker 状态（`refresh_runtime_manifest_if_anchored` 后 generation 已变 → 下一 turn 边界自动回收；`PI_SURFACE_HOT_RECYCLE=0` 时如实报 blocked/manual）。修正与 ADR-0286 D4 自动回收的事实矛盾。
- **D5 可见性**：digest 增 `pi_capability_epoch` 段（admin，additive，缺席不破坏）；`/chat/sessions/{id}/runtime` 增 `capability_epoch` 有界块（用户级状态词，不含指纹/路径）；config 技能上传/刷新响应增变更证据字段；runbook + 矩阵复核注；前端最小徽标/admin 卡（实现时选最小侵入槽位）+ zh/en i18n。
- **D6 模型包弃用**：`PackageRegistry.deprecate()`（draft/published→deprecated，幂等，不可逆；owner/org 校验复用既有）+ model_authoring service `deprecate_model` + `webgis_model_builder_deprecate` 工具（对齐 publish 授权模式）；语义证据：deprecated 版本 resolve(require_published) typed 拒绝、无版本 resolve 跳过 deprecated。
- **D7 证据优先（WP3/WP4/WP6）**：多 worker A/B/C 集成测试（pool=2，fake rpc）、真实 rpc journey（PI_JOURNEY_E2E，技能注册→新代可见→dispatch→receipt）、撤销/伪造/重复 mutation id 负例、1k descriptors benchmark。

## 实施顺序（每步小 commit + 回归测试）

| # | 步骤 | WP | red→green |
|---|---|---|---|
| 1 | D1：runtime_manifest anchored refresh + load_skills 接线 + env 总闸；失败用例先写（技能注册后 generation 不变 = red） | WP2 | ✓ |
| 2 | D3：pi_capability_epoch 模块 + 单测（状态词表、ring 有界、fail-open unknown） | WP2 | ✓ |
| 3 | D2：descriptor_fingerprint 入投影 + MANIFEST_VERSION 5；检查既有 golden/version 断言 | WP2 | ✓ |
| 4 | D4：refresh_skill_surface 真实报告 + 更新既有两层真相断言 | WP2 | ✓ |
| 5 | D5 后端：digest 段 + runtime 端点块 + config 证据字段 + OpenAPI/api-docs 再生成 | WP5 | ✓ |
| 6 | WP3：pool=2 A/B/C 集成；撤权/移除 fail-closed 负例；旧 receipt 不跨 turn 复用回归 | WP3 | 证据 |
| 7 | D6：PackageRegistry.deprecate + service + 工具 + 语义测试 | WP4 | ✓ |
| 8 | WP4 journeys：技能注册→native 可见（真实 rpc journey，PI_JOURNEY_E2E）；版本切换/弃用证据；扩展激活 epoch 证据；对抗负例组 | WP4 | ✓ |
| 9 | D5 前端：最小徽标/admin 卡 + i18n + vitest | WP5 | ✓ |
| 10 | WP6：benchmark（1k descriptors）+ soak（同代不重复回收）+ runbook/矩阵/契约文档 | WP6 | ✓ |
| 11 | 终验：ci-local --fast + 相关完整门禁 + R1/R2 评审 + PR | final | — |

## 验收映射（任务书 §9）

- A：双源核验记录（RECON §8）+ pin 不动 → PASS 候选
- B：步骤 1-4（新增/同名修改/移除 generation 证据；旧代写 fail-closed 由既有 fresh-spec gate + 新负例证明）
- C：步骤 6
- D：既有 discovery/codemode 统一 dispatch + 步骤 8 负例（跨会话/过期 token 已有测试网，补证据引用）
- E：步骤 8 两条旅程产出真实 refs/MapSpec 对账
- F：步骤 5/9（pending/stale/unknown 可见；不泄露秘密——投影字段白名单审计）
- G：既有回归（turn/provider/continuation 测试网全绿）+ 步骤 10 资源基线
- H：步骤 11
