# 0307. Pi v1.7.0 stable 升级与隔离 Host 能力消费：零漂移裁决、诊断投影与安全边界

**Date:** 2026-11-28
**Status:** Proposed
**Branch:** `zcode/goal-pi-v170-gis-host-20261128`
**Baselines:** ADR-0282（v1.5.0 兼容契约）· ADR-0288（v1.5.1 原生发现 C11–C16）· ADR-0301（v1.6.1 C17–C24 与供应链守卫）· ADR-0305（v1.6.0 升级流程）· origin/master `c8d27ebb2`

## Context

上游 `earendil-works/pi` 于 2026-11-27T17:01:43Z 发布 **v1.7.0**（lightweight
tag → commit `fb0fe823539f6d04850f6e34748c01f01f212e1f`；`gh api
releases/latest` 与 `git ls-remote --tags` 双源独立校验一致；prerelease=false、
draft=false；v1.6.1 与 v1.7.0 之间无其他正式版）。当时 pin 为 v1.6.1
（`ef4a1cfc`，ADR-0301）。

v1.6.1→v1.7.0 的 diff 规模（781 commits、1400 files、+115317/−23832）大头在上游
新增的 `apps/chord` 产品线（apps/ 900 files、packages/chord 344 files），与宿主
消费面无关。本 ADR 的裁决全部基于实读 diff（协议文档逐字节对比 + 关键 src 包
零 diff 证明），不以 compare 规模推断宿主变更。

## Decision

**升级 pin v1.6.1 → v1.7.0**（gitlink `fb0fe8235`，mode 160000 保持；floor
`PI_MIN_VENDOR_TAG=v1.5.1` 不动）。裁决四栏与逐条 C 项见
`docs/PI_UPSTREAM_COMPAT_MATRIX.md` §4.6（C25–C32）。要点：

1. **已消费协议零漂移**：协议四文档（json/rpc/rpc-extension-ui/rpc-commands.md）
   逐字节一致；`modes/rpc`、`agent-session-runtime`、`agent-session`、
   `session-manager`、vendor Pi 内 `core/extensions/` 的 `types.ts` 源码逐字节零 diff；
   `packages/schema`、`packages/agent` 源码零 diff（仅 CHANGELOG 与版本元数据
   bump）→ C1–C24 语义（agent_settled 终判、abort 批量终态、会话生命周期、
   disposition、发现 merge、嵌套事件、有序停机）全部保持。
2. **唯一新增消费面（C25）**：无效 models.json →
   `{type:"warning", message:"models.json error: ..."}` 进 runtime diagnostics，
   RPC 模式经 stderr 在启动与 rebind 两时机可见（上游 #12523；warning 不致命）。
   宿主消费：`classify_stderr_diagnostic()` 纯分类（只认 models.json 锚点；
   typed `category` 封闭词表）→ `PiStderrDiagnostics.typed_projection()` 从
   **已脱敏**的环内存储行派生封闭词表投影（`models_config{category,
   severity, detail}` + 计数）→ `GET /chat/sessions/{id}/runtime` 的
   `vendor_diagnostics`。**块内没有自由文本通道，原始 stderr 行不出进程**：
   环是 worker 进程级累计状态（池默认 1，所有会话共用，按 spawn 代重置），
   含他会话 turn 的 provider 观测行与扩展文本，绑定门控挡不住被绑定会话读到
   此前他会话的行；锚点行自由文本形态不可预期（Node `JSON.parse` 报错内嵌
   源码片段）。typed 块是进程级配置诊断，与同响应的 `provider_health` 同属
   「进程级运营元数据」，故不设会话绑定门控。provider 失败视图的权威在路由
   健康表，不在此重复。
   turn 级：vendor 明确拒绝 prompt（`PiVendorReportedError`）且本代环里有配置
   块 → `pi_models_config_error` → SSE `error_class = config_error`（不可重试）。
   此前该情形归 `pi_send_error → transport_error`（可重试）。
2b. **失败类别区分（WP3）**：在既有词表上加 typed 标签——`FailureKind`
   增 `auth_failure`（401/403，此前 `unknown`）、`not_found`（404，此前
   `unsupported`），`TurnErrorClass` 增 `config_error`。前两者只改标签、
   路由中性（健康表沿用原通用路径，逐字段测试锁定）。六类失败的权威面映射
   见 `docs/PI_RUNTIME_CONTRACT.md` §13.1。
3. **`--agent-dir`（C26）= compatible**：flag 先于 mode 分发改写
   `process.env[PI_CODING_AGENT_DIR]` → RPC 模式可用；但宿主 spawn 已用 env
   注入同一机制，**不改 spawn**。探针契约锁「flag 形态可用」事实；上游无
   路径存在性校验，宿主**不得**把用户可控路径透传给该 flag。
4. **显式不消费（C27/C28–C32）**：OSC 7577 program resume 是 terminal
   interactive 面（WebGIS RPC 禁止嵌入终端 escape）；telemetry 移除（breaking）
   本仓零消费（rg 证实）——副作用是 pi 对 provider 的 attribution header 改为
   恒发送（无功能影响，记账）；catalog 默认模型漂移对显式 pin 的宿主
   models.json 无影响；codemode `models.generateImages()` 是沙箱全局非注册
   工具（GIS 工具面不变，dump 负例锁定）；Bedrock/Copilot 修复与本仓
   openai-completions 自建端点无关；Windows Ctrl+Break 修复不影响 Linux 停机。

**能力快照 +2**：`MODELS_JSON_DIAGNOSTICS`、`AGENT_DIR_FLAG`（min v1.7.0，
唯一映射点 `_CAPABILITY_MIN_VERSION`；v1.6.1 判 unsupported，消费方按 feature
降级——分类器对无锚点 stderr 行返回 None，回退 pin 时行为自动回旧态）。

## Consequences

- 升级门禁（全部本机实测）：`build-vendor-pi.sh --reinstall` + `pi_doctor`
  六域 + vendor contract（16 既有 + 3 新增车道：J1 坏 models.json / C26
  `--agent-dir` / 表面纯净）+ schema coercion golden +
  `PI_JOURNEY_E2E=1` stub journeys。证据清单见矩阵 §4.6「升级证据」。
- 旧→新 pin 对照（startup/first event/tool settlement/取消延迟）记录于
  `planning/GOAL-20261128-01-PI-V170-GIS-HOST/acceptance.md`，仅报告实测。
- 回退路径：gitlink 回 `ef4a1cfc` + rebuild + doctor/契约复跑；无数据迁移
  （vendor 会话文件格式未变）。
- 纪律重申：stderr 新行形态只有拿到上游事实锚点才进分类词表；OSC 7577 永远
  不进 Web 面；vendor 内源码不修改（问题走 upstream issue + feature-gated
  adapter）。
