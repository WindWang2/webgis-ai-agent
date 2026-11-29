# feat(pi-gis): Pi 原生 GIS 长任务上下文连续性与可验证续作 Harness (GOAL-20261129-01)

> 01 线交付。BASE=`5c3d95a4f`（origin/master @ PR 创建时，零漂移）→ HEAD 见分支
> `zcode/goal-pi-evidence-continuity-20261129-20261129T140105Z`。
> vendor/pi pin：**v1.7.0（fb0fe823）不变**（2026-11-29 双源实查仍为最新 stable，
> prerelease/draft=false、无 v1.8+；floor v1.5.1 不动）。CI not_waited（仓纪律）。

## 用户旅程（全真链路证据，PI_JOURNEY_E2E=1 实测 2026-11-30）

真实 rpc-entry（v1.7.0）+ stub LLM + uvicorn 生产同构 app + 真实 ToolDispatchService：

- **KA｜压缩后可验证续作**：成都小学分布（真实 map_intent 工具 dispatch）→ 3 个
  长文本 turn 抬升上下文 → descriptor 24k 窗口驱动 **vendor 真实自动压缩**
  （compaction_end reason=threshold，tokensBefore **28471** → estimatedTokensAfter
  **27306**）→ 压缩事件 turn 内 drain 消费 → 检查点 compaction 事实落账 + SSE
  诚实披露 → 「继续刚才的分析」settle，检查点序列 1→6 单调推进。
- **KB｜进程死亡后的新 turn 语义续作**：SIGKILL 真实 vendor 子进程 → 首轮诚实
  task_error（respawn 退避，`--no-session` 下在飞上下文丢失是 vendor 事实）→
  重试在新 vendor 进程上 settle；宿主侧检查点跨进程存续（sequence_3=8），已完成
  步骤零丢失、零重复。
- **KC｜对抗 fail-closed**：无 owner token 的 runtime 访问 → 404（匿名不可见，
  会话存在性不泄露）；从未续作会话 → 检查点诚实但零伪造步骤；全量再验证
  verdicts 封闭词表；typed 计划四桶齐备（绝无执行面）。

## 功能列表

1. **版本化续作检查点** `gis.continuation_checkpoint.v1`
   （`app/services/chat/continuation_checkpoint.py`）：在 turn journal /
   SessionPlan / MapSpec / durable_context / recovery_summary 既有权威之上的
   单一有界投影（目标/未完步骤及原因/MapSpec revision/refs+指纹≤16/receipts
   ≤16/用户锁/jobs≤8/循环预算/压缩记录）；固定词表构造（泄漏面封闭）、
   content_fingerprint 单一实现、序列单调、alias 存储（kernel ring 同款资源）。
   双生产刷新点：settle seam + compaction 事件（均 never-raise）；压缩事实
   向前携带（mid-turn 落账不被同 turn settle 刷新抹掉）。
2. **压缩语义消费**（WP3）：`compaction_end` → typed 事实（ok/reason/
   tokensBefore/estimatedTokensAfter/firstKeptEntryId/aborted/error≤160）+
   SSE 加性块；失败/中止诚实披露（「[上下文压缩未完成]」，result 缺席 ≠ 完成；
   老 mapper 回归按 C23 收紧）；vendor summary 文本不进事实块（ADR-0288 W09
   保持：权威重建归 GisStateRebuild）。
3. **vendor 压缩窗口对齐**：models.json 条目补 descriptor 确证 contextWindow
   （此前 vendor 对未知模型一律按默认 128k 跑自动压缩）；缺席不写键，默认不变。
4. **安全续作再验证**（WP4，verify-not-assume）：unchanged / rebind_required /
   stale / revoked(保留词) / unknown 五词表；ref 指纹与 ingest 生产侧同源
   （compute_payload_fingerprint）；MapSpec revision 漂移 → rebind_required；
   liveness 故障 → unknown 不误判 stale；用户锁失效 → lost_layers 如实。
   `continue_plan` typed 四桶（resumable/requires_replan/requires_receipt_check/
   blocked）——**计划不是执行**；已完成写操作永不进重执行桶（journal receipt
   幂等 + revision gate）。
5. **可操作续作界面（UI/Pi 同服务）**（WP5）：只读 native 工具
   `webgis_continuation_inspect`（绑定既有 gis_context_revalidation capability；
   session_id 为 server-owned 隐藏字段）；`GET /chat/sessions/{id}/runtime` 加性
   `continuation` 块 + `?revalidate=1` flag；前端 `ContinuationPanel` 四态摘要 +
   重新验证（诚实降级整卡隐藏；技术 id 只进 title 诊断属性；zh-CN/en-US 双语
   i18n；a11y aria 语义）；token 可见性 estimated（plan_budget）分列 actual
   （vendor contextUsage 指针），窗口未知明示 unknown。
6. **性能基准**（perf lane，先测后设阈值、不设硬闸）：三档规模 build
   0.20/0.22/0.33ms、inspect 0.13ms、revalidate 0.15ms；检查点投影估算
   785/2117/2120 tokens（有界生效）。
7. **文档**：ADR-0308；`PI_UPSTREAM_COMPAT_MATRIX.md` §8（压缩语义消费 + 窗口
   对齐 + 检查点权威投影，协议面零变更）。

## 基线修复（共享跨线协调，单列 commit）

- **8b7e697ef**：#2274/#2275/#2287 三条已合并线的工具声明 capability 但
  CapabilityDescriptor 从未提交（`git log --all -S` 全空）→ manifest strict
  capability_id_dangling ×14，`GIS_MANIFEST_STRICT` 默认 1 下 **app 启动
  fail-fast**。按 platform 包 `gis_context_revalidation` 完全同款先例登记 5 条
  `status="planned"` descriptor（fatal 14→0；conformance 20 passed；不触工具行为）。
- **95c8ab969**：双 0306 ADR 撞号（2026-11-29 同日合并）致 numbering contract
  红 → 按 RENUMBERING_MAP 规则 1 重编号（零外部引用的 moving-object → 0309，
  被测试钉住的 project-package-exchange 保留原号）。

## 非目标（明确不做）

- 不升级 vendor pin（v1.7.0 保持）；不宣称 prompt-cache 节省（无 usage 字段证据
  → 诚实 unknown）；OSC 7577 不暴露到 Web；不做 mid-turn 模型切换；不注入自定义
  compaction summary（W09）；不改 `_drain_stale_events` 归属守卫（turn 外 manual
  compact 残留事件不可达已记录为边界）；不触碰 #2297 view history panel / 全局
  路由 / #2290 attempt 记账；02–05 线领域零涉及。

## 兼容 / 迁移 / 回退

- 全部加性：新模块/新工具/新 capability（planned）/响应新字段
  （`SessionRuntimeResponse.continuation`，extra=allow 模型加性键）/SSE content
  payload 加性 `compaction` 键（adapters 只读 content 键不受影响）。无迁移、
  无 schema 变更、无行为变更于既有功能（除：compaction_end 失败语义的 SSE 词
  从「压缩完成」改为诚实「未完成」——这是 C23 语义收紧，老回归测试已同步更新）。
- 回退：revert 各 commit 即可；检查点 alias（`continuation-checkpoint:latest`）
  为增值资源，缺失时全部消费方诚实降级（absent/blocked），无破坏性。

## 测试（全部本地真实执行，命令与退出码见 planning/.../TESTS.md）

- 本线单元/契约：checkpoint 11 + revalidation 8 + compaction 10 + tools 5 +
  window 2 + perf 3（`-m perf`）＝ **39 passed**；ADR numbering 13 passed
  （BASE 红 → 绿）；结算邻接回归 86 passed；vendor 契约车道 **22 passed**
  （真实 rpc-entry，含 C23 manual compaction 活体）+ schema golden。
- ruff（0.16.8，与 CI 逐字同命令）：本线触碰文件零新增（BASE 全仓 26 个既有
  错误全在本线 ownership 外，单列 evidence）。
- 前端：vitest 3 passed（面板）+ i18n parity 4 passed + eslint 0 warning +
  typecheck（BASE 既有 1 错误，stash 对照 1=1，非本线文件）。
- 全真旅程：`PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_continuation_journeys.py`
  **PASS**（KA/KB/KC 证据如上）。

## Review 轮次

R1 独立终审（Agent C，未参与实现）→ fix → R2 → fix → R3 final。
记录见 `planning/GOAL-20261129-01-PI-EVIDENCE-CONTINUITY/REVIEW.md`（PR 创建前
必须 R3 PASS，P0/P1/P2 全关闭复测）。

## 残留风险与未验证边界（如实披露）

- 真实 provider 旅程（PI_REAL_E2E）：**not_run**（无生产凭据；stub 模型已如实
  标注）。浏览器（Chromium + Next dev server）点击面板的端到端：**not_run**
  （组件 vitest + HTTP 全真旅程覆盖同一投影面）。完整仓库 backend lane：
  **not_run**（BASE 既有大面积共享红 + 五线同机资源约束；本线只跑目标子集 +
  车道级门禁）。db-migrations / real-services-smoke 等需 service containers 的
  lane：本线无迁移、未复现。
- `revoked` verdict 为保留词（无权威生产者，不发明判定；接入后收口）。
- SSE resume ring 进程内易失（既有事实）；跨 pod 重放依赖既有 Last-Event-ID +
  turn evidence ring。
- **P2-a（R2 评审，产品裁决：接受为保守设计边界）**：`drifted` 规则把
  `unknown` 与 `rebind_required` 同待遇——mapspec 链绑定的会话（其
  source_fingerprints 存 ref-id 哈希、结构上无法验证内容漂移）恒走
  `requires_replan`，resumable 快路径不可达（ingest 链会话不受影响，已实测
  走通）。方向安全（不假 unchanged）。后续 goal 建议：mapspec 绑定改存真实
  载荷指纹，或 drifted 规则区分"形状不可验证"与"证据不可得"。
