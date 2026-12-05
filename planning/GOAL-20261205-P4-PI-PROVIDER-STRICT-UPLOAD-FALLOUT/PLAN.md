# PLAN — GOAL-20261205-P4-PI-PROVIDER-STRICT-UPLOAD-FALLOUT

基线见 [BASELINE.md](BASELINE.md)。目标：① provider 层 strict 真实上送（能力表 + 开关 + 400 单次回落）；② ≥2 族 / ≥50 个 fallout 工具注解 → strict_ratio ≥92%；③ pi_doctor 可观测；④ 文档与 ADR-0328。

## 事实基础（三读 + 审计）

- **strict 上送的真实杠杆**（vendor 通道，本仓唯一线上通路）：宿主 spawn 时写 `PI_AGENT_DIR/models.json`，provider `compat` 块现只有 `supportsDeveloperRole/supportsReasoningEffort=false`。vendor `openai-completions.ts:1443`：`resolveJsonSchemaStrictSampling(tool, compat.supportsStrictMode !== false)`，且 `compat.supportsStrictMode !== false` 时**每个工具定义都带 `strict` 字段**（谓词过 → true；prefer 降级或无 constrainedSampling → false）。生成目录惯例：capable provider 显式 `"supportsStrictMode": true`（如 `providers/data/ant-ling.json`）。schema 默认 false（`compat-schema.ts:335`）。
- **扩展侧已就绪**（ADR-0325）：`registerTool` 按 manifest 对 strict_clean 工具声明 `constrainedSampling={type:"json_schema", strict:"prefer"}` —— provider 级 `supportsStrictMode:true` 打开后即真实上送，无需改扩展。
- **400 语义通道**：vendor 通道上游 400 body 不可达（provider-obs 只有 {status, retry_after}），语义经 auto_retry 事件 errorMessage 文本 → `PiBridge.classify_retry_error_text` → `invalid_tool_schema`（chaos 测试已锁）。direct llm_client 通道走 `classify_status_failure(400, body)` → `FailureKind.INVALID_TOOL_SCHEMA`。
- **基线漂移**：本机 live 672 工具（事实记录 668），strict_clean 573，manifest 漂移 3 工具（constrained_sampling_ratio=99.5%）→ WP2 重生成必须一并收拢回 100%。
- **strict_ratio 门槛**：≥92% 需 ≥⌈0.92×672⌉=619 → 至少再注解 46 个；按 ≥50 执行。

## WP1 strict-capable provider compat

新文件 `app/services/chat/model_runtime/strict_compat.py`：
- `PROVIDER_STRICT_SUPPORT: Mapping[str, bool]` —— 按 endpoint_profile 家族（现唯一 `openai-completions`；OpenAI Chat Completions 工具定义 `strict` 字段为公开 API 面）。未知家族 → False（注明）。
- `strict_upload_enabled(provider_family) -> bool` —— `PI_PROVIDER_STRICT_TOOLS`：显式 `1/true/on` → 强制开；`0/false/off` → kill-switch 全关；未设 → 按能力表（openai-completions → True）。
- `strict_compat_overrides(provider_family) -> dict` —— 供 pi_rpc_client models.json compat 块合并的 `{"supportsStrictMode": true}`（禁用时返回 `{}`）。
- `build_strict_tool_flags(tools, manifest) -> dict[str, bool]` —— 纯函数：strict_clean ∧ provider 支持 ∧ 开关启用 → True。
- 回落台账：`record_strict_fallback(tool, reason, attempt)`（有界 deque + decision_log 结构化事件）与 `strict_fallbacks_observed() -> int`（供 pi_doctor）。

接线：
- `pi_rpc_client.py` models.json 写入处（`compat` 块）合并 `strict_compat_overrides()`（唯一生产挂点，一行级；pi_rpc_client.py 不在任何禁区清单内，DEDUP_MATRIX 记录）。
- 400 单次回落：详见审计结论落点（[DECISIONS.md](DECISIONS.md) WP1 节）。

测试 `tests/unit/chat/test_pi_provider_strict_upload.py` ≥5：能力表+开关 → 请求体含 strict；不支持 provider → 不含；kill-switch → 全不含；strict 400 → 单次回落 → 成功 + decision_log 事件；回落再失败 → 既有错误通道、无第三次尝试。

## WP2 剩余 fallout 注解

- 以 subagent B 分桶聚合表选「违规密度最高且不改语义」的 2 个工具族（≥50 工具）。
- 注解机制沿 ADR-0325：裸节点 → 明确类型；开放字典 → `strict_schema_types.py` 辅助 / 判别联合 / Literal 收窄；结构化 union → WithJsonSchema 等价投影；确需开放 → `typed_non_strict` 留名并写原因。
- 重生成：`.venv/bin/python -m app.services.chat.pi_strict_hygiene --dump-manifest app/extensions/webgis-tools/strict-tool-manifest.json`（字节闸 `test_strict_tool_manifest.py` 会验 committed==现算）。
- 前门闸 `test_pi_native_surface.py` 长尾披露不锁数字；白名单两工具（query_local_poi / webgis_component_update）本波不动（真实开放语义）。

## WP3 pi_doctor 与 chaos

- surface 域 facts 增 `provider_strict_upload`（enabled/disabled/unavailable：node 或 provider 配置缺席 → unavailable，不产假值）与 `strict_fallbacks_observed`（进程台账，缺省 0）；`--json` 已流经 facts，自动携带。
- chaos 扩展：「strict 上送成功路径」（捕获请求体断言 strict 字段在场）与「kill-switch 零上送」（断言全无 strict 字段）。

## WP4 文档

- `docs/PI_UPSTREAM_COMPAT_MATRIX.md`：只改 C20 行（:47）与 §4 schema 卫生 bullet（:308–318）：provider 上送落地、能力表口径、回落语义、新 strict_ratio、剩余 fallout。
- 新 ADR `docs/adr/0328-pi-provider-strict-upload-and-falloout-annotations.md`（命名见落盘时实际文件）。
- `docs/PI_RUNTIME_CONTRACT.md` 末尾新增 §17「schema strict 上送与回落」。

## 风险与边界

- 不改 vendor gitlink、build-vendor-pi.sh、usage_ledger 族（P5）、app/api/**（P1）、frontend/**（P2/P3）。
- pi_rpc_client.py 属 P5 未占用的共享 spawn 面 —— 改动限 compat 块合并一个函数调用，DEDUP_MATRIX 记录并说明与 P5 无冲突（P5 拥有 usage/event 文件，不拥有 spawn 面）。
- 不删约束换 strict；不做多次回落；不动工具语义。
