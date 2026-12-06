# BASELINE — GOAL-20261206-P5-PI-STRICT-CLOSURE-USAGE-COVERAGE-PROJECT-ROLLUP

- 日期：2026-12-07（worktree `../wt-20261206-p5`，分支 `zcode/p5-pi-strict-closure-usage-coverage-project-rollup-20261206-c8b93d7b`）
- 基线：origin/master `c8b93d7b4`（2026-12-06）；vendor pin `v1.8.0-0-g867444aa6`（gitlink 不变）
- `bash scripts/build-vendor-pi.sh` exit 0（bundle + dist OK，model-data 在线缓存命中后 harvest）
- `python scripts/pi_doctor.py` 六域 PASS，基线输出（surface 域）：

```
✔ surface    PASS  672 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=672; exposure direct=7 deferred=665; strict_ratio=633/672 (94.2%); constrained_sampling_enabled=true; constrained_sampling_ratio=633/633 (100.0%); provider_strict_upload=disabled; strict_fallbacks_observed=0
✔ rpc        PASS  handshake/turn/settled ok
✔ vendor     PASS  pin ok (v1.8.0-0-g867444aa6); floor v1.5.1; version 1.8.0 (entry_probe); manifest consistent; capabilities 17/17
✔ build      PASS  rpc entry ready (bundle); node v24.21.0
✔ extension  PASS  loads clean; registers 2 tools; constrained_sampling=1
✔ env        PASS  bridge secret resolvable; entry self-contained
```

## 开局三读结论（2026-12-07 实测）

1. **最新 master**：`c8b93d7b4`（#2363 strict + #2364 usage 合流后），与任务书一致；`vendor/pi` = v1.8.0。
2. **open PR**：仅 P1 #2365（CI 门禁/派生快照/CHANGELOG；触达 `app/main.py`、`pi_native_surface.py` 等宽面 docstring 扫描）。本分支需 `app/main.py` 1 行 include_router → 后合并者 rebase（DEDUP_MATRIX 记录）。
3. **关键代码事实**（亲自复核 vendor v1.8.0 源码）：
   - `constrained-sampling.ts:127-128`：变换对每个 object 节点无条件 `required=propertyNames; additionalProperties=false` → 裸 `{"type":"object"}`（无 properties）闭合为只接受 `{}`；`{"type":"array"}`（无 items）**不被触碰**（L90-95 仅在 items 在场时递归）。
   - 裸 object 暴露面实测：**633 个 clean 工具中 178 个含裸 object 节点**（127 个仅在 `.items` 位、51 个含参数级裸 dict）——D6/P0 的 178 精确复现。
   - `resolveJsonSchemaStrictSampling` L259-267：变换抛错 → prefer 工具 strict=undefined（原样发送）；**被拒桶（39 个）不经变换、无闭合风险**——暴露面恰为 clean ∧ 变换不安全交集。
   - `retry.ts` RETRYABLE_PROVIDER_ERROR_PATTERN：无 strict/schema 提示、无 400 → 纯 strict 400 不触发 vendor 重试；网关包裹文（"provider returned an error" 等）可重试。
   - `AfterProviderResponseEvent = {type, status, headers}`（extensions/types.ts:947-951）——扩展侧**无错误文本**，per-tool 归因不可行；`loader.ts:302-315` registerTool = Map.set（重注册替换 + refreshTools），`assertActive` 仅挡 stale/failed → 事件处理器内重注册合法。
   - 宿主→扩展带外通道 = prompt 内 `[WEBGIS_ACTIVE_TOOLS:[...]]` marker（pi_turn_context.attach_turn_context；index.mjs before_agent_start 解析）。
   - `pi_rpc_client` 只做 RPC 收发，`"prompt"` 命令在 bridge（P2 所有）→ 宿主侧不可重发 turn；回落唯一不出界缝 = 扩展一次性整剥 + vendor 自身 auto_retry 循环。

## 前提核对（WP3 ≥98% 的算术）

- 39 个 fallout 逐桶（P4 DECISIONS D3）：桶 A 27（typed 值开放字典，C20 禁止删值类型）、桶 B 3（真开放语义）、桶 C 5（3 开放字典 + temporal_media×2 **shape 类违规**）、桶 D 4（od_flow_edges/propose_plan=keyword 桶 shape 类、topology×2 开放语义）。
- **诚实可注解（既有方法、零约束删除）= 4 个**：`od_flow_edges`（prefixItems→items+min/maxItems、结构化联合→单节点）、`propose_plan`（$ref 内联）、`webgis_temporal_media_plan/submit`（`frame_ids` anyOf 结构化联合 → `["array","null"]` 单节点 = OptStrListArg 既有别名；落权威面 `app/services/temporal_media/contracts.py`）。
- 其余 35 个的违规即「开放字典 / 结构化联合」本体——strict 子集**设计上**不容纳开放字典（additionalProperties 必须 false），任何翻转都要删值类型或枚举开放键集 = C20 违规。P4 自身收敛上界估算 95.7%~95.9% 与本波算术一致。
- **结论：Oracle「≥98%（≥659/672）」与边界「不为凑 strict 删除约束」在 vendor v1.8.0 变换语义下互斥；本波交付诚实上界并全链路披露（DECISIONS/PR_BODY/REVIEW）**。
