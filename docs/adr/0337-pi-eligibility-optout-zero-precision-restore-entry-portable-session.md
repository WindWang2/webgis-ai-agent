# ADR-0337：Pi optout 工具安全化（52 全翻，资格 637/672）、回落信号精度 chaos 实测、fork/tree 恢复三入口接线、portable session 导出导入、totalFromProvider 三态实证、哨兵复跑

**Date:** 2026-12-10（基线 2026-12-09）
**Status:** 已实现
**Branch:** `zcode/p5-pi-eligibility-precision-restore-entry-portable-session-20261209-b89447ec`
**Baselines:** ADR-0335（strict 精化/投影/恢复接缝/精确成本预备）· ADR-0308/0330（续作 Checkpoint）· ADR-0329（用量台账）· ADR-0318（决策日志）· origin/master `b89447ec8` · vendor pin v1.8.0（gitlink `867444aa6`，不变）

## Context

ADR-0335 收尾后留有五件事（其 PR_BODY「Out of Scope」明记）：

1. **52 个 optout_transform_unsafe 工具**（50 根位 `DictArg` 开放字典 + 2 深层
   `steps.items.properties.args[_template]`）：裸 `{"type":"object"}` 被 vendor
   `makeStrictJsonSchema` 闭合为只接受 `{}`（constrained-sampling.ts L97 字面
   量对象闸），`strict_upload_eligible=585/672 (0.871)`。
2. **fallback_signal_precision=unavailable**：pi_doctor 是独立进程，无线 上
   stderr 观测（ADR-0335 披露的诚实缺席）；nightly real-provider 未 armed
   （`gh secret list` 实测为空）→ 无线上样本。
3. **fork/tree 恢复无产品入口**：`restore_continuation(target, source)` 接缝
   已落（typed 四态 + alias 不继承），但宿主零调用——residual
   `host_fork_unwired`（#2390 M1），pi_doctor continuation 域按残留 PASS。
4. **会话不可携带**：续作 Checkpoint（Redis alias 投影）、用量台账、决策日志
   （JSONL）各有持久化但无统一导出/导入面。
5. **精确成本三态未钉全**：F4 fixture 闸只有携带/未携带两形态；vendor
   `appendUsage`（session-manager.ts L1283）**无形状校验、按引用存储**——
   畸形标志 wire 级可达宿主，宿主解析行为未实证。

## Decision

1. **52 工具全量等价投影（optout 清零）**：与 ADR-0335 D3 同款单元素 type 数
   组投影（JSON Schema 2020-12 §6.1.1 语义全等；vendor 对象闸字面量全等不命
   中 → 透传）落到**根位与深层**：`strict_schema_types.DictArg` 别名 1 行
   （39 工具）+ coordop 内联 3 处 + 手写 `parameters` 字典 12 处（project/sem
   antic 工具）+ `PlanStep.args` 1 处（propose_plan；`_plan_step_projection`
   import 时现算，改动自动传播）。共 **17 处编辑 → 52 工具 / 60 裸节点全翻**，
   模拟验证 0 新谓词违规、0 残留闭合面；`strict_upload_eligible 585 → 637/672
   (0.948)`，optout=0，`strict_ratio=637/672 (94.8%)` 不降，`constrained_
   sampling_ratio=637/637`。运行时校验面零变化（WithJsonSchema 只重排生成
   schema；ref_cursor 解引用读 pydantic 字段 json_schema_extra，不读 wire
   type）。锚点测试守卫意图改**合成裸 schema 直钉门逻辑**（活体面「含裸节
   点」的自证前提被合法清零推翻——12-07 D10 同款）；manifest 重生成。
   风险边界：root 字段位纯单元素数组是新 wire 形态，与 37 个既有 eligible
   先例同风险类，ADR-0328 单次去 strict 回落兜底。
2. **回落信号精度 chaos 实测**：`fallback_signal_corpus.py` 声明五类真实上游
   400 文本形态（strict / json_schema / tool_schema / context_length / other）
   各 3 例，经宿主单源分类器 `classify_status_failure` 得混淆矩阵，
   `precision = 命中数 / 400 总数`（实测 **15/15 = 1.0**）。pi_doctor surface
   域：线上台账非空 → `sample_source=live` 优先；空（doctor 独立进程恒空）→
   chaos 实测填充且 `sample_source=chaos` 显式披露——不与线上样本混装、不产
   假值。词表对齐非同源（review P2-2 口径不变，共享样例仍由
   `test_pi_vendor_strict_fallback.py` 钉住）。
3. **fork/tree 恢复三入口接线（只读语义不变）**：
   - 工具动作：`webgis_continuation_inspect` 增 `action ∈ {inspect(缺省),
     restore}` + `source_session_id`（registry 剥离名单是字面量 `session_id`
     单键——source 是调用方字段，故工具内以 target 的已证归属为身份，经
     `AsyncHistoryService.get_session_meta`（生产授权谓词 `_authorize` 单一
     来源）校验 source 归属：越权/缺席统一 typed
     `cross_owner_restore_refused`（与 404 同方向，不泄漏存在性）；
   - runtime：`GET /chat/sessions/{id}/runtime?restore=1&source=`——source 经
     `verify_session_owner`（与路径会话守卫同源，统一 404），结果为
     `continuation.restore` **加性键**（Dict 零漂移）；
   - 面板：`ContinuationPanel` 增 `restoreSourceSessionId` prop（宿主知道
     fork 来源时传入，面板绝不自己发明 source）+「从检查点恢复」按钮 +
     typed 四态文案（i18n 两语种，键进既有 chat 命名空间）。
   恢复仍是**只读披露**（load + revalidate，不写 target 检查点、alias 不继
   承）；`continuation_restore_residuals()` / `restore_continuation` 返回块 /
   pi_doctor 三处同源翻转 wired=True + `HOST_FORK_ENTRIES` 清单（单一事实
   源），doctor `restore_seam=supported`；vendor tree 能力仍由
   `--no-session` 探针判定（事实披露不变）。
4. **portable session 导出 / 导入**：`portable_session.py` ——
   `export_session`（checkpoint payload 原样携带〔import 后 revalidate 按
   target 世界状态裁决，漂移 → requires_replan，不伪造恢复〕+ 用量聚合白名
   单投影〔无 recent_turns 运营诊断〕+ 决策日志尾窗 ≤16〔自由文本零携带〕+
   版本号）；出包净化确定性幂等：用户标识键零携带、秘密形态键 →
   `[REDACTED]`、内网地址/DSN → `<intranet>`、绝对路径 → `<path>`；
   `bundle_fingerprint` = checkpoint payload（去挥发键）的
   `content_fingerprint`（单一来源）。`import_session`：format/version/
   schema 三闸（typed 422）；冲突策略 `skip`（已存在即不动）/
   `rename`（新 id `portable-<uuid12>`，**立即落当前 caller 的 Conversation
   行**——resume_anchor 同款，杜绝「首个发言者认领」所有权窗口）/
   `overwrite`（目标须属 caller，越权 404；只覆写检查点 alias）。端点
   `GET /chat/sessions/{id}/export`（session:read）+ `POST /chat/sessions/
   import`（session:write，2 MiB 闸 → 413）。往返：export → import → 再
   export 指纹逐字节一致。
5. **totalFromProvider 三态实证**：vendor v1.8.0 形状（ai/types.ts L501-513
   `totalFromProvider?: boolean`；usage-totals.ts L54 合流取 AND）已源码核
   实；F4 wire 探针扩第三形态（`"true"` 字符串）——vendor 按引用存储原样
   保留 → 宿主双通道（entry_appended / message_end）严判
   `isinstance(bool)` → None → estimated 桶（绝不把非布尔真值当供应商报价）。
   显式 `False` = vendor 明示目录价（非 None）。`cost_source` 词表不变
   （provider / estimated / mixed / unknown）。
6. **哨兵复跑（2026-12-09）**：`--from v1.8.0 --to main` exit 0——main =
   `1d72819de`（v1.8.0-1513，**未发布 rev**）；协议四文档逐字节零 diff、
   `modes/rpc` 零变更；隔离构建/doctor/契约三步全 PASS（23 passed）。上游
   **无 v1.9.0**（tag 实测）→ 无 §3 六步评估义务。**不升 pin、不动 floor**。

## Consequences

- **上行**：strict 资格 585 → **637/672**（+52，接受面零缩水——投影语义逐项
  全等）；context/精度观测双面齐备（precision 有实测口径）；恢复语义有产品
  入口（工具/HTTP/面板三面 typed 一致，#2390 M1 residual 清偿）；会话可携
  带（导出脱敏 + 导入有归属）；精确成本三态 wire 级钉死。
- **风险与边界**：① root 位单元素 type 数组在真实后端 strict 子集的接受度
  与既有先例同风险类（单次去 strict 回落兜底）；② chaos precision 是宿主分
  类器的合成语料度量（`sample_source=chaos` 披露），线上精度待 nightly
  real-provider armed 后以 `sample_source=live` 承载；③ 导入的检查点是
  as-of-export 投影（identity 保留、revalidate 裁决），不是状态迁移；
  ④ decision_log 无读面 → 摘要是 JSONL 尾窗扫描（有界、无索引）。
- **不做事**：不升 pin、不动 floor；不做宿主 turn 重发；不删任何 schema 约
  束；不改工具语义与执行路径；不改 `categories.py` 登记面（P2）；
  `test_every_tool_is_classified` 为基线 `b89447ec8` 既有红（40 个未归类工
  具，P2 占用面），本波不碰不修；合并 PR、等待线上 CI 亦不在此波。

## 验证

- pi_doctor（`--offline` 六域 PASS）：`strict_upload_eligible=637
  optout_transform_unsafe=0; strict_upload_eligible_ratio=0.948;
  strict_ratio=637/672 (94.8%); constrained_sampling_ratio=637/637 (100.0%);
  provider_strict_upload=enabled; fallback_signal_precision=1.0 (chaos 15/15;
  sample_source=chaos)`；`continuation PASS restore seam supported
  (entries: 3); export_import_check=ok`。
- WP1：`test_strict_tool_manifest.py` + `test_strict_projection_types.py` +
  `test_pi_native_surface.py` 72 passed；活体扫描 637/0。
- WP2：`test_fallback_signal_precision.py` 10 passed（混淆矩阵全命中 +
  漂移检测 + 双关文本对抗）。
- WP3：`test_pi_restore_entry_points.py` 8 passed（工具 5 + runtime 3）+
  `test_pi_continuation_restore.py` 8 passed（wired 翻转）+ 面板 vitest
  7 passed（新 3：无 source 诚实缺省 / URL 契约 + resumed / 四态文案）。
- WP4：`test_portable_session.py` 11 passed（脱敏 / 校验三闸 / 三冲突策略 /
  越权拒绝 / 往返指纹 / 413 / 422）。
- WP5：`test_total_from_provider_states.py` 15 passed + F4 wire 三态 1 passed。
- WP6：哨兵 exit 0（见 docs/PI_UPSTREAM_SENTINEL.md §6）。
