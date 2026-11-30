# DECISIONS — 关键设计裁决与理由

## D1 为什么在 load_skills 单点接线，而不是各调用点刷新

`load_skills` 有 4 个生产调用点（config upload/refresh route、agent 工具、init_tools）。单点接线保证语义一致、无遗漏；init_tools 路径在 set_tool_registry 之前，anchored 语义天然使刷新成为 no-op（缓存 None → 跳过），同时避免 compile→init_tools→load_skills→compile 递归。扩展平台已有同构先例（`extensions_platform/refresh.py` 投影钩子直接替换 `rm._cached_manifest`）——本设计是该先例的技能面最小对齐，不是第二机制。

**递归防护证明**：`compile_runtime_manifest(tool_registry=None)` 惰性路径会 `init_tools(ToolRegistry())` → `load_skills` → `refresh_runtime_manifest_if_anchored` → `_cached_manifest is None` → return。无递归。生产路径 manifest 已锚定 → 重编译显式传 registry，不触惰性初始化。

**回滚**：`PI_CAPABILITY_EPOCH_REFRESH=0` → 完全恢复 master 行为（不刷新、报告 honest blocked/unknown）。

## D2 为什么把 descriptor_fingerprint 放进 manifest 工具投影

现状：manifest 指纹对工具的 version/contract_version/tier/domains/capabilities/output_semantic_type 敏感，但对 **input schema、side_effect、required_permission、requires_confirmation、description 盲**。后果：同名工具 schema 或权限变化 → generation 不变 → 无回收 → Pi 长时间看到旧 schema/旧权限披露（执行侧 fresh-spec echo gate 能拦部分，但模型可见面持续失真）。

`descriptor_fingerprint` 是 registry 既有 canonical 全契约摘要（descriptor.py:384，跨进程稳定）——一个键补齐全部盲区，零新计算路径。MANIFEST_VERSION 4→5 与 v3（runtime_env 入指纹）/v4（绑定双声明入指纹）同惯例：持久计划经 `is_stale_plan` 诚实判 stale，属既定升级语义。

代价与预算：每次 manifest 编译每工具多一次 canonical digest（registry 已有缓存面），1k 工具实测进 benchmark（WP6）；编译只在真实注册事件发生（load_skills/扩展投影/set_tool_registry），非轮询。

## D3 状态词表（闭集，放新模块而非 metrics）

`up_to_date / pending / stale / unknown / blocked / unavailable`（任务书给定候选，与现有词表无冲突：dump exposure=direct/deferred 是披露面、doctor status=PASS/WARN/FAIL/SKIP 是诊断面、runtime_mode 是运行模式面——三者语义不同不共用）。

- `up_to_date`：spawn_generation == current（非空且比对成功）
- `stale`：不一致且自动回收已武装（kill switch ON）
- `pending`：不一致但在飞 turn 使回收 deferred（本轮旧代跑完）
- `blocked`：kill switch 关闭（PI_SURFACE_HOT_RECYCLE=0 / PI_CAPABILITY_EPOCH_REFRESH=0）——诚实披露"有漂移但不自动处理"
- `unknown`：任一侧无代际事实（v2 dump/探测失败）——fail-open 照旧
- `unavailable`：worker 进程死/未初始化

fail-open 语义不变：观测面绝不阻断；词表只描述事实，不改变回收行为。

## D4 refresh_skill_surface 报告升级的边界

现状断言（test_pi_cancellation_unified.py:278）钉死 `native_schema_layer.refreshed is False` 且 reason="frozen"——这在 D1 落地后与自动 turn 边界回收矛盾（报告说需要 operator，实际下一 turn 会自动换代）。升级为三态真实报告：`auto_recycle`（默认：下一 turn 边界自动生效）/ `manual_required`（kill switch）/ `unknown`（无 bridge 事实）。保留"绝不本工具内 respawn"（会杀活 turn）——报告事实，不执行回收。

## D5 可见性字段白名单（防泄漏）

- runtime 端点（用户级）：`{surface_state, config_state}` 两词 + `pending_reason` 枚举——**不含**指纹、worker id、路径、进程号、generation 哈希。
- digest（admin）：pool 快照（worker 索引、spawn/current fp12 截断、状态、recycle 计数引用既有字段）+ transition ring（≤32，fp12、reason 枚举、工具名 ≤16 条）——无 session id、无 owner、无路径（高基数隐私纪律）。
- 技能上传响应：`{generation_before12, generation_after12, registry_tools_added≤32}`（对齐 refresh_skill_surface 既有字段风格）。

## D6 模型包 deprecate 的最小语义

`deprecate(pkg_id, version)`：仅 published（或 draft？——裁决：仅 published；draft 直接 delete/覆盖语义已有）→ deprecated；幂等（重复 deprecate 同版本 no-op True）；不存在 → typed KeyError 对齐 register/publish 风格；owner/org 校验复用 register/publish 既有隔离。不可逆（无 undeprecate；新版本发布即可绕行——与 semver 语义一致）。instantiate 的 `resolve(require_published=True)` 天然跳过 deprecated → typed `MODEL_NOT_PUBLISHED`（不新造错误码）。工具层 `webgis_model_deprecate` 走与 publish 相同的 `_authorize_project_write` + tier=2。

边界核查：模型包不是 Pi 工具面成员 → 弃用**不**触发 surface 代际变化（正确语义）；一致性由 resolve 语义 + 弃用证据测试保证。

## D7 测试证据策略

- red→green：步骤 1 先写「技能注册后 generation 不变」的失败测试（当前行为 = red），D1 落地转 green。
- 多 worker：PiBridgePool pool=2 + fake rpc（复用 test_pi_surface_refresh.py fixture 模式）做 A/B/C 时序断言；真实 rpc journey 单独走 PI_JOURNEY_E2E 车道（不混 fake/real 断言）。
- 负例全部走真实鉴权与 dispatcher（不 mock 闸门）：撤权工具调用 → typed 拒绝；伪造 toolFingerprint → surface_stale；重复 mutation → 既有幂等面证据（实现时实查 ToolDispatchService 幂等支持，若无可测的去重面则如实记录为既有边界而非新造）。

## 已知风险与预案

- MANIFEST_VERSION 5 会使既有持久计划判 stale 一次（升级语义，v3/v4 先例；在 PR 正文披露）。
- golden 指纹类测试可能需要同步（实现时实查 `tests/` 对 manifest_version/fingerprint 的断言）。
- config.py 技能上传响应是契约面——加性字段 + OpenAPI 快照再生成 + 兼容计数测试（additive 路径已由 test_api_compatibility 支持）。
