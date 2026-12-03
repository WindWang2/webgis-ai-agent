# REVIEW_R1 — 独立评审记录（三 reviewer，未参与实现）

评审候选：d38e8b37a（评审启动时）；评审期间主线前移并完成修复至
`25033607d`。评审人 A（correctness/architecture/GIS 语义）、B（安全/并发/
取消/权限/资源）、C（UI/真链/测试盲区/性能）报告全文存档于本任务会话；
此处记录发现编号、severity 与逐条处置（confirmed-fixed / confirmed-wontfix
/ disproved / informational）。

## Reviewer B（安全/并发）— 8 项

| # | severity | 发现 | 处置 |
|---|---|---|---|
| F1 | Medium | async agent 工具（refresh_skill_surface/create_new_skill）在事件循环上同步跑全量 anchored 编译 → 并发请求/SSE 冻结，agent 可自我放大 | **confirmed-fixed**（25033607d）：三处 async 调用点（含 fetch_remote_skills stub）全部 `asyncio.to_thread` |
| F2 | Medium-Low | `PI_CAPABILITY_EPOCH_REFRESH=0` 时上传/刷新证据谎报 up_to_date（违反本特性自身"诚实披露"不变量） | **confirmed-fixed**：refresh_evidence + 工具 mode 均先判开关 → blocked，note 指向双开关 |
| F3 | Low | get_runtime_manifest 快速路径在 invalidate 竞窗下可返回 None（契约破） | **confirmed-fixed**：局部快照读 + None 回退阻塞慢路径 |
| F4 | Low | ring 记录零变化与 baseline 缺失噪音（32 容量被挤占） | **confirmed-fixed**：等指纹跳过 + before=None 跳过（P3-6 合并修） |
| F5 | Low | pool worker_count 在 >16 worker 时报截断数 | **confirmed-fixed**：真实总数 + `truncated` 布尔（前端类型同步） |
| F6 | Low | journey fixture 恢复不完整；unregister 不在 finally | **confirmed-fixed**：统一恢复纪律 + finally 清理（active-turn + receipt 缓存） |
| F7 | Info | deprecate 并发竞窗败者报 DEPRECATE_FAILED 而非幂等 | **confirmed-fixed**：registry 回读 deprecated 行 + service 传 canonical `row["version"]`（P3-5 合并修） |
| F8 | Info | 死分支 `pending_recycle` + docstring 词表混用 | **confirmed-fixed**：断言与文档统一为 `pending` |

## Reviewer C（UI/真链/测试盲区/性能）— 7 项

| # | severity | 发现 | 处置 |
|---|---|---|---|
| C1 | Medium | blocked 分支测试是条件断言且有假失败模式（批序敏感） | **confirmed-fixed**：确定性重写（锚定 + 强制位移 + 内容钉死），14/14 绿 |
| C2 | Medium-Low | 真实进程 journey 不进任何 CI 车道（nightly 只跑 stub_llm_journeys） | **confirmed-fixed**：quality-e2e.yml nightly lane 增补该文件（加性覆盖，非规避检查） |
| C3 | Low | runtime 端点 bridge=None 分支的 capability_epoch 无断言 | **confirmed-fixed**：补 `{available:false, reason:bridge_unavailable}` 断言 |
| C4 | Low | TESTS.md 测试计数漂移（9 vs 实际 14） | **confirmed-fixed**：更新计数（见 TESTS.md 修订） |
| C5 | Nit | "无锁"表述与 acquire 实现不符 | **confirmed-fixed**：改为真无锁局部快照读；runbook 措辞改"缓存命中无锁直读；编译期间非阻塞旧代快照" |
| C6 | Low | runbook 端点名不准（/config/skills）；ring 容量/截断未注明 | **confirmed-fixed**：POST /config/skills/upload + "容量 ≤32、digest 出最近 16 条" |
| C7 | Low | openapi.json 34k 行 churn 夹带基线漂移端点（流程教训） | **confirmed-wontfix**（事后不可拆）：PR 正文已披露"重基线需重生成快照"；LEDGER 记流程教训 |

## Reviewer A（正确性/架构）— 10 项

| # | severity | 发现 | 处置 |
|---|---|---|---|
| P2-1 | P2 | 单关 refresh kill switch 谎报 up_to_date（=B/F2） | confirmed-fixed（同 F2） |
| P2-2 | P2 | async 工具 loop 阻塞（=B/F1，另指 fetch_remote_skills 残面） | confirmed-fixed（三处全修） |
| P2-3 | P2 | deprecate 并发幂等违约（=B/F7） | confirmed-fixed（含 canonical version） |
| P3-4 | P3 | 快速路径可返回 None（=B/F3） | confirmed-fixed |
| P3-5 | P3 | version 截断不对称（>16 字符防御性缺陷） | confirmed-fixed：service 传 `row["version"]` |
| P3-6 | P3 | before=None 时 ring 全量 added 噪音 | confirmed-fixed（合入 F4 修复） |
| P3-7 | P3 | bridge_epoch_state 每维度两次读 generation（展示/判定可跨换代不一致） | confirmed-fixed：单次读局部变量 |
| P3-8 | P3 | extensions_platform/refresh.py 绕 `_lock` 直接读写 `_cached_manifest`（纪律面；写入为 master 既有） | **confirmed-wontfix**：master 既有风格，改它超出本线边界；LEDGER 记后续项 |
| P3-9 | P3 | pool worker_count 截断失真（=B/F5） | confirmed-fixed |
| P3-10 | P3 | 文档/命名漂移（fp12→fp16、工具名、published-only、词表、ADR-0100 未标 supersession） | **confirmed-fixed**（planning 对齐 + 注释清理）；ADR-0100 supersession **wontfix**（不动既有 ADR 正文，runbook/PR 已披露新语义） |

## A 的"查过无发现"要点（复述存档）

只读投影不变式未被破坏（无任何 registry 反写）；锁纪律无死锁；v5 诚实
stale；descriptor_fingerprint 三缓存失效完整；resolve(require_published)
全库唯一消费方即修复目标面（workflow_runtime 各 resolve 均 False，在飞
实例语义不变）；deprecate owner 隔离/不可逆成立；epoch 状态机与
_recycle_worker 判定同源同构；pool 投影绝不 spawn；skills-lock 未被绕过。

## R1 汇总裁决

- 25 项发现：**22 confirmed-fixed**（commit 25033607d 及前置）、
  **3 confirmed-wontfix**（C7 快照 churn 流程项、P3-8 既有风格、ADR-0100
  supersession——均有披露）。
- 修复后复验：受影响车道 3251 passed（unit 全量相关）、journey 1 passed、
  vitest 3 passed、ruff 0 边际。
- 无未解决 P0/P1/P2。
