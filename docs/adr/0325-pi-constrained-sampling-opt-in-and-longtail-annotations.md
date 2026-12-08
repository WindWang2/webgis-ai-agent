# ADR-0325 — Pi 扩展侧 constrainedSampling opt-in（manifest 驱动）与长尾 strict 注解第二波

**Date:** 2026-12-05
**Status:** 已实现
**Branch:** `zcode/p4-pi-constrained-sampling-longtail-20261204-d73b0d47`
**Baselines:** ADR-0318（strict 收尾第一波）· ADR-0305（C20 schema 卫生）· origin/master `d73b0d47d` · vendor pin v1.7.0（gitlink `fb0fe823`，不变）

## Context

矩阵 C20「后续」段与 ADR-0318 遗留两件事：

1. **扩展侧 opt-in**：`registerTool` 未设 `constrainedSampling` → 线上
   `strict:false`，车道停在「预接入卫生」；文件级探针
   `constrained_sampling_enabled` 恒 false，无逐工具启用口径。
2. **长尾**：第一波注解后剩余 212 个 typed_non_strict 工具（bare=71 /
   keyword=2 / additional_properties_not_false=172 / structured_union=163
   节点），strict_ratio 68.3%。

## Decision

1. **manifest 驱动的 opt-in（非硬编码名单）**：谓词导出为仓库内生成文件
   `app/extensions/webgis-tools/strict-tool-manifest.json`
   （`python -m app.services.chat.pi_strict_hygiene --dump-manifest`，
   与 pi_doctor/前门闸共享同一谓词实现）。`index.mjs` registerTool 投影区
   读 manifest：`strict_clean === true` → `constrainedSampling =
   {type:"json_schema", strict:"prefer"}`，其余不设（= `strict:false`，
   原语义）。manifest 以 `import.meta.url` 相对解析（jiti 加载与 cwd 无
   关）；缺失/损坏 → 空 Set + stderr 一行，**绝不 throw**（factory 抛错
   会被 vendor loader 整体丢弃扩展）。import/register 区零改动（P5 预留）。
2. **prefer，不用 require**：bundled provider 默认 `supportsStrictMode:
   false`，require 会让全部带工具请求在请求构建期硬失败
   （`resolveJsonSchemaStrictSampling` throw）；prefer 在 schema 漂移时
   静默回 `strict:false`（= 今日行为），严格覆盖率由 CI 与 pi_doctor
   ratio 保证，不靠爆炸性失败「保证」。provider 层真实 strict 上送取决于
   provider compat（当前未启用）——本 ADR 交付的是注册面 opt-in 与可观测，
   不虚称「线上 strict 已生效」。
3. **一致性双闸**：① CI 字节闸——committed manifest == 谓词现算
   （`test_strict_tool_manifest.py`，删/改/增任一条目即红，含键序与
   `webgis_execute` 缺席契约）；② 真实注册通道闸——node harness 加载生产
   `index.mjs`，实际声明 `constrainedSampling` 的集合 ==
   `strict_clean=true` 集合。staleness 输入指纹账本登记
   （inputs=谓词+投影两模块；`app/tools` 数据面由闸①更高保真覆盖）。
4. **逐工具可观测（WP3）**：pi_doctor surface 域启用数来自真实注册通道
   （生产 dump → node eval → 捕获 registration.constrainedSampling）；
   `constrained_sampling_ratio=启用数/strict_clean 数`，≠100% → WARN +
   重生成 remediation；文件级 grep 降为回退（node 缺席时 ratio 标
   unavailable，不产假 100%）；`--json` facts 含六字段。
5. **长尾注解第二波（WP2）**：114 工具 / 34 个工具文件完成 schema 形状投影，
   strict_ratio **68.3% → 85.3%**（570/668），零工具语义变化。机制：
   P5 等价投影（`WithJsonSchema` 单节点 type 数组）+ 新增 18 个别名 +
   `additionalProperties: true` 删除（RFC 6901 语义 no-op —— **删
   `additionalProperties: true` 是 no-op，删值类型才是删约束**）+
   Any 按工具体合同收窄（safe_parse→GeoJSONArg、np.asarray→NumListArg/
   NumArrayArg、本地解析器→StrDictArg、真 passthrough→AnyJsonArg）+
   约束搬运（Field min/max_items 随投影 inline，cube_window/
   linked_exploration 实测抓漏）。`from __future__ import annotations`
   工具文件的字符串注解经 `registry._generate_model` 的
   `get_type_hints(func, include_extras=True)` 解析（include_extras 保留
   投影元数据；失败回退 Any 不阻断注册）。
6. **剩余 98 工具 fallout 逐桶披露**（DECISIONS.md 全表）：typed 值开放
   字典 ≈27（bands/field_whitelists 等语义角色开集——删值类型 = C20 删
   约束）、P5 已钉 5（polygon 混合深度 / prefixItems 真元组 / $ref 嵌套 /
   组件样式开放字典）、混合深度异构联合与未触达预留族。全部沿「分桶 →
   双声明面注解 → 谓词复扫」流程可复制，属后续波次。

## Consequences

- `pi_doctor` 六域 PASS：`constrained_sampling_enabled=true`、
  `constrained_sampling_ratio=570/570 (100.0%)`、`strict_ratio=570/668
  (85.3%)`（前值 68.3%）；漂移负例（篡改 manifest 一条）实测 WARN 99.8%
  + remediation。
- chaos/provider 车道锁定 strict 拒绝的宿主语义：上游 400 strict 文本 →
  `INVALID_TOOL_SCHEMA` 原因码（`_SCHEMA_HINTS` 增补 strict/json schema
  提示词）→ 健康表置 capability_mismatch、不开冷却 → 路由 degraded 链
  结构化回落；无静默降级面。**vendor 通道（strict 工具线上唯一通路）**：
  上游 400 的 body 不可达（provider-obs 只有 {status, retry_after}），
  语义经 auto_retry 事件 errorMessage 文本兜底接通——
  `classify_retry_error_text` 词表对齐（strict/json schema/tool schema →
  invalid_tool_schema，此前落 unknown 进冷却退避）。
- golden（schema coercion）零漂移（22 用例全过）：投影只重排声明形状，
  运行时校验语义不变。
- 与 P5（vendor pin 升级）无文件级互斥；**本 PR 先合**（v1.7.0 manifest），
  P5 拥有下一次 manifest 再生成（其 CI 闸①会强制重跑生成命令）。
- 遗留：98 个 fallout 工具（桶账见 DECISIONS.md）；provider 层 strict
  真实上送待 strict-capable provider compat 配置（单独波次）。

## 验证

- `bash scripts/build-vendor-pi.sh` exit 0（基线一次，未重建）；
  `python scripts/pi_doctor.py` 六域 PASS（输出见 PR）。
- `pytest tests/unit/test_strict_tool_manifest.py tests/unit/
  test_pi_native_surface.py tests/unit/test_strict_projection_types.py
  tests/unit/test_strict_annotation_dispatch_probes.py --no-cov -q` 全过；
  `pytest tests/integration/test_pi_schema_coercion_golden.py
  tests/integration/test_pi_vendor_contract.py --no-cov -q` 22 过零漂移；
  `tests/unit/chat/test_pi_strict_rejection_chaos.py` 7 过。
- 受影响 41 文件的家族测试回归：仅 master 既有失败（data_fabric
  optimizer/security 29、quality gate 3、ingest typed_payload 1——干净树
  stash 对照逐个核实为基线既有）。
