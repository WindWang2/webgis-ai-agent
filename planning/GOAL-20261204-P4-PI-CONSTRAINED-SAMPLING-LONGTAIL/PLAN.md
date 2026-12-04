# PLAN — GOAL-20261204-P4-PI-CONSTRAINED-SAMPLING-LONGTAIL

> 基线 origin/master `d73b0d47d`，vendor v1.7.0（gitlink `fb0fe823`）。基线数据见 BASELINE.md。

## WP1 strict-tool-manifest 与扩展侧 opt-in

1. **生成命令**（已实现）：`python -m app.services.chat.pi_strict_hygiene --dump-manifest app/extensions/webgis-tools/strict-tool-manifest.json`
   - `build_strict_tool_manifest()`：live registry → `pi_surface_for_spawn` → dump tools[] 逐工具完整谓词；`{name: {strict_clean, bucket}}` 按名排序、无时间戳。
   - `classify_bucket()`：keyword > bare > typed_non_strict 优先级（多类并存取最上游拒绝类）。
   - 不含 `webgis_execute`（扩展自注册、不在 dump tools[]；`arguments` 开放对象本就不参与 opt-in）。
   - 基线产物：668 工具，clean=456（68.3%）、typed_non_strict=152、bare=58、keyword=2。
2. **扩展投影**（待 subagent B 结论后落地）：`index.mjs` registerTool 投影区（473–507 循环）读 manifest，`strict_clean === true` → `registration.constrainedSampling = {type:"json_schema", strict:"prefer"}`（上游类型为 `false | ConstrainedSamplingConfig`，**非布尔**；ADR-0318 已按 prefer 口径表述）。webgis_execute（509 直注册）不参与。import/register 区不动（P5 预留）。
3. **一致性测试** `tests/unit/test_strict_tool_manifest.py`：① manifest == 谓词现算（逐工具 dict 相等，删/改任一条目即失败）；② strict_clean=true 集合 == 扩展投影实际设 constrainedSampling 的集合（node eval harness 收集 registerTool 实际注册面）。

## WP2 长尾注解（≥3 族 / ≥100 工具）

- 候选分桶数据：`buckets_raw.json`（212 违规按源文件）。bare 桶 58 工具全量可修；typed_non_strict 152 中同构 su 子集可等价投影。
- 目标：≥100 工具注解、翻转 clean ≥ +80（456 → ≥536，ratio ≥ 80.2%，留余量）；fallout 逐桶入 DECISIONS.md。
- 待 subagent A 逐族审计后定族集合与顺序；等价投影沿用 `app/tools/strict_schema_types.py` 别名（P5 机制），新别名加等价性对抗用例（test_strict_projection_types.py）。

## WP3 pi_doctor 逐工具统计

- surface 域：`constrained_sampling_enabled`（任一工具启用即 true）、`constrained_sampling_ratio=<启用>/<strict_clean>`（≠100% → WARN 语义，域仍 PASS 但注记）、`strict_ratio`（现口径）。
- 「启用数」观测：扩展域 node eval harness 收集 registerTool 实际设置的 constrainedSampling 集合（真值）；manifest 缺失时回退文件级探针 `_probe_constrained_sampling`。
- `--json` 输出含三字段（查 pi_doctor 现有 --json 形态后落地）。

## WP4 验证与文档

- chaos 用例 `tests/unit/chat/test_pi_strict_rejection_chaos.py`：strict 工具 + 不合规参数 → stub 复现上游拒绝形态 → 宿主结构化原因码 + 回落既有错误通道。
- `test_pi_native_surface.py`：**已无 xfail**（goal 事实清单过时；P5 已重构为白名单硬闸）。WP2 后更新 `test_strict_hygiene_longtail_disclosure` 的 `any(bare)` 断言（bare 全注解后应为 0，断言改为披露口径）。
- golden 变化逐条写原因；矩阵只改 C20 行（:46）与 :308「后续」措辞；新增 ADR-0325。
