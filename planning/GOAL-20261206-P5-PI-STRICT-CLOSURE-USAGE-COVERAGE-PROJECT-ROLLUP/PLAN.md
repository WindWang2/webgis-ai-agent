# PLAN — GOAL-20261206-P5-PI-STRICT-CLOSURE-USAGE-COVERAGE-PROJECT-ROLLUP

- 日期：2026-12-07 ｜ worktree `../wt-20261206-p5` ｜ 基线 `c8b93d7b4` ｜ pin v1.8.0
- 模式：goal-loop（迭代上限 20 轮）｜ subagent：2 只读审计（A=vendor 400 分类、B=用量归属/admission）+ 1 只读对抗 review

## WP 执行序（每轮单一改动 → 亲自验证 → 记账 LEDGER.md）

1. **基线轮**：worktree + `build-vendor-pi.sh`（exit 0）+ `pi_doctor` 六域
   PASS（strict_ratio=633/672 94.2%、provider_strict_upload=disabled、
   fallbacks=0）→ BASELINE.md。
2. **WP3**（先于 WP2：manifest 重生成一次收拢两波变更）：
   od_flow_edges / propose_plan / temporal_media×2 注解 → manifest 重生成
   → strict_clean 637/672 (94.8%)。
3. **WP2**：strict_upload 变换安全门（pi_strict_hygiene）→ 扩展消费端
   （loadStrictCleanSet 改 strict_upload）→ strict_compat 缺省启用 →
   pi_doctor 口径（ratio 分母=资格集 + optout 披露）→ .env.example。
   验证：六域 PASS + constrained_sampling_ratio=458/458 (100%) +
   provider_strict_upload=enabled + 65 strict 测试过。
4. **WP1**：扩展回落状态机（一次性整剥 + stderr 上报）→ pi_rpc_client
   解析 + strict_compat.record_vendor_strict_fallback → 测试 ≥3（实际 5）。
5. **WP4**：coverage 闭合词表（pi_usage_ledger）→ usage_ledger
   unattributed 通道 + current_out_of_band_session → 三调用点接线 →
   coverage 投影三态化 → 测试 ≥8（实际 10）。
6. **WP5**：project_usage_summary 聚合（usage_ledger）→ schema + 路由 +
   main.py 1 行 → budget_admission 合流口径（additive 披露）→ 测试 ≥5
   （实际 10）。
7. **契约**：API_SNAPSHOT_UPDATE / API_CONTRACT_FIELDS_UPDATE /
   gen_api_docs.py / generate_endpoint_scope_matrix.py → 契约测试全过
   （BREAKING=0）。
8. **WP6**：矩阵 C20 行 + §4.7（只此两处）→ ADR-0332 →
   PI_RUNTIME_CONTRACT §16/§17。
9. **验收**：goal 验收清单逐条 + ruff + 新增子集两遍 + 对抗 review + PR。

## 前提修正记录（开局审计裁定）

- **任务书「≥25 工具注解 → ≥98%」与「不为凑 strict 删除约束」互斥**
  （BASELINE.md「前提核对」）：vendor v1.8.0 变换语义下 strict 子集不容纳
  开放字典，剩余 fallout 的可注解集合 = shape 类违规（keyword 桶 + 结构化
  联合 + 可内联 $ref）= 4 工具（3 族）。诚实交付上界 + 全链路披露。
- **WP1 per-tool 回落不可行**（AfterProviderResponseEvent 无 body/tool 名）
  → 整剥活跃 strict 集（direct 通道 P1-1 同门裁定）；回落重试由 vendor
  自身 auto_retry 驱动（可重试文本时同 turn 内第二次尝试即无 strict 负载）。
- **WP2 安全前提**（D6/P0 的结构性清偿）：opt-in 名单收窄为变换安全子集，
  而非「运维验证后启用」——缺省启用的安全性由构造保证。
