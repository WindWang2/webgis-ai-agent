# ADR-0362：vendor Pi v1.10.0 → v1.11.0 正式升级、新能力消费评估（directCallError 落地）、模型数据缓存键碰撞核对

**Date:** 2026-12-23
**Status:** 已实现（升级完成并验证；PR 待合并）
**Branch:** `zcode/p5-pi-v111-upgrade-consumption-20261222-5b4e8b45`
**Baselines:** origin/master `5b4e8b45b` · vendor pin v1.10.0（gitlink `23b38e60d`）→ **v1.11.0（gitlink `968e9384`，本波变更）** · floor v1.5.1（不变）

## Context

仓库 pin 自 2026-12-19（ADR-0353）以来停在 v1.10.0；上游于 2026-12-21
22:24 UTC 正式发布 v1.11.0（tag 提交 `968e93846beaa5c881d32ed95dd8b7be072e323f`，
`prerelease=false`/`draft=false`，GitHub API 与 npmmirror 发布时间戳
2026-12-21T22:22:18Z 双重佐证），相对 v1.10.0 领先 3329 提交。上轮升级
时 `ToolDefinition.directCallError` 属 main 未发布面而被禁止消费
（矩阵 §4.15 H44），本波随正式版解除禁令。

升级前接口面由两个只读 subagent 梳理 + 主 agent 本机 diff 双向复核：
协议四文档（json/rpc/rpc-commands/rpc-extension-ui）、`src/modes/rpc/`、
`packages/ai/src/api/constrained-sampling.ts` 在 v1.10.0..v1.11.0
**逐字节零 diff**；`appendUsage`（v1.11.0 types.ts:1839）、fork/get_tree、
abort/clear_queue（session-manager 变更行不触及）零变化；扩展 API 纯新增。
哨兵两份复跑（→v1.11.0 与 →main）隔离验证全 PASS（报告 =
planning/GOAL-20261222-P5-PI-V111-UPGRADE-CONSUMPTION/sentinel-*.md）。

环境事实（本波特殊）：执行前期本机 github.com git 端点经 TUN 代理路径
对 `earendil-works/pi` 返回陈旧镜像数据（main 停在 2026-12-01、无
v1.11.0 tag、按 SHA fetch 报 "not our ref"），而 `badlogic/pi-mono` 的
git 端点返回真身（v1.11.0 tag 与 release/API/npm 元数据三方一致）。
本波 vendor 对象 fetch 按显式 URL 走真身（不改 `.gitmodules`）；release
甄别材料经服务器侧 web_reader 与 GitHub API 取得。另：npm 走
`registry.npmmirror.com` 镜像（锁定文件 integrity 校验照常），模型数据
走 v1.11.0 官方 npm tarball 提取（build 脚本头注明示的官方离线通道）。

## Decision

1. **六步正式升级（WP2）**：gitlink `23b38e60d` → `968e93846beaa5c881d32ed95dd8b7be072e323f`
   （mode 160000 保持）；`PI_MIN_VENDOR_TAG` 不动（v1.5.1，pin/floor 解耦）。
   唯一适配 = checkout gitlink 哨兵测试随 pin 推进
   （`test_this_checkout_is_gitlink_at_v1100` → `_at_v1110`）。能力快照
   不变（17 项——无生产消费即不进快照，v1.7.0 C27–C32 先例）。六步证据：
   ① build `--reinstall` EXIT=0（模型数据 = pi-ai@1.11.0 npm tarball 提取
   + SHA256 校验缓存播种 → build:offline 离线构建）；② doctor 无 FAIL
   （vendor PASS `pin ok (v1.11.0-0-g968e93846b); version 1.11.0 (entry_probe);
   capabilities 17/17`，surface 686 tools / strict 640/686）；③ 两份契约
   23 passed，**coercion golden 零变化**（无变化即无原因——constrained-sampling.ts
   零 diff 的旁证）；④ `PI_JOURNEY_E2E=1` stub 旅程 1 passed（28.78s）；
   ⑤ C1–C36 零漂移复核（协议面三处零 diff 自证 + 活体域全 PASS）+ 增量
   记账 C37–C41（见 §4.17）；⑥ 发布守卫：正式 release tag（API 实测
   prerelease/draft 均 false）+ 零未发布 API 消费。
   **预算字段与升级前逐字节一致**：doctor `tier2_budget=16910/18432
   (headroom=1522, evicted=11)`、`surface_budget=31408/32768 (headroom=1360,
   dropped=8)`；预算 CLI 三 case（tier2 18432/1522/1038、dynamic
   1046/1360/1403）前后两读逐字节相同。

2. **新能力消费评估（WP3，四栏表见矩阵 §4.17）**——六项裁决：
   - **a 决策/图像模型进 models.json：不消费**。上游事实：models.json 条目
     `"type":"classifier"|"image"` + `classifierModelOverrides`/
     `imageModelOverrides` + `Provider.chatApis/classifierApis/imageApis`；
     扩展经 `ctx.modelRegistry.classify()` 消费。宿主影响：真实分类调用走
     宿主直连传输（`pi_decision_assist_transport.HostDecisionTransport`，
     10s 硬截止 + typed 回落），vendor 侧消费需要 transport 新通道 +
     进程级单例↔spawn 代生命周期重绑定 + models.json 写入器扩展 + 带外
     用量入账改路（≥4 个宿主文件的结构性改动）。实验：v1.11.0 宽松壳 +
     逐条目校验下宿主注入的单 provider chat 条目零回归（doctor rpc 域
     models.json 诊断绿）。裁决：本波不消费；触发条件 = 决策辅助需要
     分类模型与对话模型同域路由/共享凭据时另立 goal（评估结论与回归锚点
     保留）。
   - **b ToolDefinition.directCallError：消费（本波唯一落地）**。上游事实：
     正式发布（types.ts:693 `directCallError?: (toolName, loadout) => string|undefined`；
     `agent.missingToolError` 每会话安装，agent-session.ts:743-771；首个非
     undefined 答案获胜，回退 `Tool <name> not found`，回合中装载的工具在
     `loadout.declared` → 按契约答 undefined）。宿主影响：前门 7 个 direct
     工具常驻 active，是 deferred 长尾直呼时的天然应答方；指引文案与
     webgis_execute `native_wrap_rejected`（QA Case 6 r11 实测）同源——
     **不走代理路径**（代理拒绝已注册工具），只给 tool_search 激活路径。
     实验：单元层真实 index.mjs harness 4 用例 + 活体层真实 rpc-entry +
     fixture 扩展 + stub LLM 2 lane（指引回传 LLM / 未知名默认文本对照）
     全绿。裁决：落地（WP4）。
   - **c ModelRuntime.dispose()：不消费**。上游事实：`dispose()` =
     abort lifetime + 等 credential writes 结束（model-runtime.ts:675-678，
     #11692），由 AgentSessionRuntime 会话替换路径内部调用；SDK 导出但
     扩展 API 不暴露。宿主影响：宿主经 RPC spawn 管理 vendor 进程生命周期
     （`PiRpcClient.stop` 有序停机已有 settlement 等待），无进程内
     ModelRuntime 实例可触达；宿主 `app/services/chat/model_runtime/` 无
     dispose 语义对应物。裁决：vendor 内部生命周期改进，宿主零改动；
     触发条件 = 宿主改为进程内 SDK 嵌入时对齐。
   - **d 变更项：不消费（逐项）**。@ 补全纯路径/TUI 渲染性能/Markdown 链接
     （TUI-only，宿主 headless RPC 不触及）；`normalizeUnicodeSpaces` 与
     `stripAtPrefix` 移除（宿主代码 grep 零命中；文件工具 as-written +
     readCandidates 是 vendor 内置工具语义，宿主 `--no-builtin-tools` 下
     不加载）；codemode 报错文本与工具描述（vendor 行为改进，记账）；
     思考档位选择器描述（TUI）。
   - **e Claude Opus/Sonnet 5.6 非 JSON Schema 关键字工具 schema 非严格
     发送+重试：不消费（记录）**。上游事实：anthropic-messages.ts 400
     命中 "is not supported, because it is not a JSON Schema keyword" →
     会话级标记 + 非 strict 重发；`schema_enforcement_failed` stop reason
     可重试。宿主影响：零耦合、零 diff（constrained-sampling.ts 不变）；
     宿主 vendor 通道走 openai-completions 网关，宿主 strict 治理
     （pi_strict_hygiene/strict_compat）面不变；strict 清单重生成
     逐字节一致（639/640 口径不变：strict 640/686）。
   - **f models.json 覆盖项 headers 优先级：不消费**。上游事实：override
     `headers` 改为最后生效。宿主影响：宿主注入的 models.json（单 provider
     `webgis`：baseUrl/api/apiKey/compat/models）grep 零 `headers` 使用
     —— 行为面零触及。
3. **模型数据缓存键核对（WP5）**：`vendor/pi/.build-manifest.json` 的
   `model_data_cache_key = 843110b7616ae3bb` = pin 提交聚合器 digest
   （sha256(models.generated.ts)[:16]）；`python scripts/model_catalog_drift_check.py`
   报 "NO DRIFT: model_data_cache_key == baseline == 843110b7616ae3bb"
   （EXIT=0）。**核对发现键碰撞盲区**：v1.10.0 / v1.11.0 / main 三版聚合器
   摘要相同，但 v1.11.0 模型数据相对 v1.10.0 已变（anthropic/google 等
   ≥10 个 provider JSON + .manifest.json）——「键 vs 聚合器 digest」的
   比较两侧同源，结构性检不出此类漂移。本波处置：升级构建的模型数据取自
   pi-ai@1.11.0 官方 tarball（check:model-data 校验通过），v1.10.0 缓存
   条目完整备份（`vendor-build-cache/models-v1100-backup/`）。改进建议
   （不落地，另行成 PR）：缓存键命名空间掺入数据 digest。**三个新模型
   存在性核对（只核对，不手改模型数据）**：`claude-opus-5-6`、
   `claude-sonnet-5-6`（anthropic.json、opencode.json）与
   `gemini-helium`（google/google-vertex/google-ai-ultra/openrouter/
   github-copilot/radius/opencode JSON）在构建树
   `packages/ai/src/providers/data/` 全部在架。
4. **哨兵复跑（WP1）**：→v1.11.0 与 →main 两份（隔离克隆，串行）：
   四文档逐字节零 diff；隔离构建 PASS（缓存键 `843110b7616ae3bb` 播种）+
   doctor 全 PASS + 契约 23 passed；`main` = `9df9d5dfa9`
   （v1.11.0-52，无正式 tag → 未发布 rev 禁止升 pin）。发布说明四段逐条
   甄别表入 PI_UPSTREAM_SENTINEL.md §15。

## Consequences

- 协议面零漂移升级：RPC 消费面（wire/事件词表/disposition/abort/发现/
  嵌套）在 v1.11.0 下由既有 23 契约 + doctor 七域活体绿自证。
- 行为变更面（宿主）：前门 direct 工具新增 `directCallError` 应答——模型
  直呼未装载 deferred 工具时得到 tool_search 激活指引而非 `not found`；
  关闭方式 = revert 消费提交（加性字段，无配置开关）。
- 回退口径：revert 升级提交 `cdb1a5d12` + `bash scripts/build-vendor-pi.sh
  --reinstall`（v1.10.0 缓存条目从 `models-v1100-backup` 换回）+ doctor/
  契约复跑；floor v1.5.1 不动，回退后仍满足下限。
- 残余风险：①模型数据缓存键碰撞盲区（WP5 记录，改进另行成 PR）；②
  `earendil-works/pi` git 端点在本机网络路径下的陈旧镜像现象（D4 记录，
  不影响仓库工件；后续升级若复现按同口径走真身 URL）。

## Evidence

- 哨兵报告：`planning/GOAL-20261222-P5-PI-V111-UPGRADE-CONSUMPTION/sentinel-{v1.10.0-to-v1.11.0,v1.10.0-to-main}-20261223.md`
- doctor 前后读数：同目录 `pi_doctor.baseline.txt` / `pi_doctor.v1110{,.final}.txt`
- 预算前后读数：同目录 `budget.baseline.txt` / `budget.v1110.txt`
- 消费实验：`tests/unit/chat/test_pi_v1110_direct_call_error.py`（4 passed）、
  `tests/integration/test_pi_v1110_direct_call_journey.py`（2 passed）
- 回归：Pi 对话链 + 决策 + 分叉合并 207 passed；bridge + 结构门禁 + 护栏
  96 passed, 1 skipped；ADR 编号测试在收尾批执行
