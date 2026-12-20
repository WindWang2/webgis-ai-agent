# PR: p6(GOAL-20261219-P6): Pi 决策辅助成本边界 + 模型运行时出站强制化 + 决策日志索引与分叉合并残余 + 预算 CLI 输出 + 哨兵复跑（ADR-0355）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P6 ｜ 最新 Pi 结合：决策辅助缺省启用后的成本边界、模型运行时出站强制化、决策日志索引与分叉合并的残余、预算命令行输出、哨兵复跑」。前置事实 = ADR-0353 / GOAL-20261218-P6 的四个残余与 GOAL-20261219-P3 信任边界残余 R2。
- Baseline：`origin/master @ d8cd41025fc5e4ec4190a6988c8a46a980ddf82f`（2026-12-19 实测；与任务书快照一致）。vendor pin = v1.10.0 / gitlink `23b38e60d3506a7fefc2b31db65e680f4d7a8350`；`PI_MIN_VENDOR_TAG` = v1.5.1；二者本波不变。
- Dedup：启动时 open PR / open issue 均为 0。收尾复核时 open PR 为 #2478 与 #2479：#2478 主要落公开 API/前端/SSRF 面，与本 diff 无文件交集；#2479 含 `app/services/chat/decision_log_index.py` 两处日志 observability 小改（temp cleanup / materialize fallback logging），与本波同一文件但不同语义面，未采纳、未改写其改动；若它先合并，预计只剩该文件局部 merge/rebase 噪声，不构成设计重叠。本 diff 不含 #2478/#2479 的其他占用文件。

## 根因与证据（Problem Evidence）

1. **缺省启用后的真实 classify 成本边界不足**：ADR-0353 后 `PI_DECISION_ASSIST` 未设即启用；旧出题条件只看候选数 ≥2（`app/services/chat/pi_decision.py::build_task_identification_request` 修改前），规则已经靠 specificity/span 裁决时仍会出题。基线离线快照 `baseline_decision_assist_eval.json`：真实语料 15 条中 `asked=4`，但这些调用的最终任务均未改变（`applied_changes_real=[]`），是纯成本。
2. **模型运行时只有部署级 egress 断言，缺 provider origin 钉扎**：GOAL-20261219-P3 PR body 残余 R2 明确登记；旧 `tests/unit/test_egress_wiring_httpx.py::test_llm_pool_unrestricted_has_no_hook` 甚至把 unrestricted client「无 hook」当作零行为变化证据，说明 cloud/unrestricted 模式没有 provider 目标主机强制。
3. **决策日志索引 freshness 可被重放**：ADR-0353 后的命中复核只有 `(size,mtime_ns)`；同字节重写 + `os.utime` 还原 mtime 会被误判新鲜，且强复核不是返回前最后读取。
4. **fork-merge 计数被诊断阶段污染**：`artifact_registry.merge_session_artifacts` 旧结构把登记复制/保存与血缘诊断放在同一兜底中；保存成功后诊断抛错会进通用失败报告，把已落账 `merged` 打回 0（上一波 review P2-4 残余）。
5. **预算 CLI 机器/人类输出混排**：`scripts/pi_tool_description_budget.py` 在 `--check --report --json` 下把护栏状态行与 JSON 混到 stdout，机器读取方不能可靠 `json.loads(stdout)`。
6. **上游主干继续前移**：v1.10.0 后 `main` 已前进数千提交；按矩阵纪律需要复跑哨兵，但未发布 rev 禁止升 pin。

## 改动清单（Architecture & Files）

- **WP1 决策辅助成本边界**：`build_task_identification_request` 只在 `(specificity, span)` 最高键由至少两个不同任务并列持有时出题；span/specificity 已分胜负、唯一候选、零候选与非决策查询零真实调用。`DecisionAssist` 增加完整出题上下文 fingerprint（canonical JSON + sha256）参与的 LRU 结果缓存；缓存命中零新增传输、零预算消耗。`PI_DECISION_ASSIST_MAX_CALLS_PER_TURN`（默认 1；0=禁止；非法/负值保守回 1）限制每回合真实调用，生产计数键 `session\x1fturn`；超限 `budget_exceeded` typed 回落并披露。传输异常不缓存；真实返回即使被形状/置信拒绝也可缓存。`PI_DECISION_ASSIST` 缺省启用与 `PI_DECISION_ASSIST_TRANSPORT=none` kill-switch 不变。
- **WP2 模型出站强制化**：新增 `app/services/chat/model_runtime/egress_gate.py`；池化 httpx client 创建时把运维配置 `base_url` 规范化成 `(scheme,host,port)` 并恒挂 request hook，请求路径、绝对 URL、重定向改写到配置外 origin 均在 transport 前 typed 拒绝。client `follow_redirects=False`；显式 follow 也不能跨 origin。私网/回环自托管 provider 可用；云元数据端点（含子域与 NAT64/IPv4-mapped 折叠）与非 http(s) base fail-closed。unrestricted/cloud 也有 pinning；ADR-0197 全局 allowlist hook 在 allowlist 模式叠加。`ProviderEgressPinningError` 封闭 reason 映射 `FailureKind.PROVIDER_UNAVAILABLE`，错误只携带 origin 三元组。**覆盖范围为全部模型出站客户端**（review P1-1 清偿）：除池化 client（chat/标题/分类/连通性 probe）外，ad-hoc 视觉评审客户端——`visual_judge` 的 OpenAI 兼容/Gemini 双通道与 legacy `visual_evaluator`——经 `guarded_async_client` 的 event_hooks 组合接入同一个 pinning hook，无第二套实现、无未 pinning 的模型出站路径。口径说明：pinning 约束请求 authority；运维显式配置的环境代理（`HTTP(S)_PROXY`）TCP 首跳不在威胁模型内。
- **WP3 决策日志索引强复核**：索引版本 v1→v2，freshness 升级 `(size,mtime_ns,sha256)`；命中入口保留廉价 stat 预检，SQLite 投影完整物化后，返回前最后一步流式重算源 sha256 强复核。追加、同字节重写、mtime 还原都会失配并当场重建。文档如实保留无锁读残余窗边界：不能承诺返回值被消费前外部世界静止，但不会返回已检测落后的命中投影。
- **WP4 fork-merge 计数/诊断解耦**：`merge_session_artifacts` 先完成登记复制保存和 `merged/skipped` 计数，再独立血缘诊断；诊断异常新增 `artifact_merge_diagnostic_failed`（stage=`lineage_diagnostic`）与 `lineage_diagnostics.available=false`，不再把已保存 merged/totals/merge-index 计数打回 0。诊断级 failure 条目与条目级 failure 键集同构（`artifact_id`/`input` 显式为 None 而非缺席，review P2-4）。`session_fork.py` 只加性投影 `artifacts_lineage_diagnostics`。
- **WP5 预算 CLI 单模式输出**：`--json` 时 stdout 恒单 JSON 文档；`--check --report --json` 保持机器消费形状 `{ok,violations,param_violations,report}`；护栏违例行与 `description guardrail: ...` 状态改 stderr。非 JSON 形态不变。
- **WP6 哨兵复跑与 main 解析修正**：`--to main` 只在该主干入口优先 `origin/main`，避免本地陈旧 main 静默误判；正式版本 ref 的本地/tag 优先语义不变。canonical 复跑以 `origin/main=c7b378863` 为准并写入 `docs/PI_UPSTREAM_SENTINEL.md` §14。
- **WP7 文档**：新增 `docs/adr/0355-pi-decision-cost-provider-egress-index-merge.md`；`docs/PI_RUNTIME_CONTRACT.md` 更新 §15/§23/§24 并新增 §25；`docs/PI_UPSTREAM_COMPAT_MATRIX.md` 更新 H40/H46/H47 并新增 §4.16 H49–H55；`DECISIONS.md` 记录 D1–D9。
- 新增：`egress_gate.py`、2 个测试文件、ADR-0355、planning 目录及证据快照；修改：7 个生产/脚本文件、10 个既有测试文件、3 份 PI 文档。

## 离线对照（WP1 前后）

| 指标 | 前（baseline） | 后（本波） | 判定 |
|---|---:|---:|---|
| real corpus | 15 | 15 | 同语料 |
| real asked | 4 | 0 | 成本边界达成 |
| real classification calls | — | 0 | 真实语料零真实调用 |
| naive task identity | 1.0 | 1.0 | 不回退 |
| rule regressions | `[]` | `[]` | 不回退 |
| healthy fallback rate | 0.0 | 0.0（分母=合成健康决策点 2） | 达标 |
| injected fallback rate | 1.0 | 1.0（4/4） | 达标 |
| synthetic tie applied changes | `合成平级-采纳` | `合成平级-采纳` | 采纳路径仍覆盖 |
| latency p95 | 34.51ms | 30.78ms | 口径见下注 |
| real latency p95 | — | 1.59ms | 真实语料近零开销 |

注：前的 34.51ms 与后的 30.78ms 都是 stub 30ms 下「可真实 classify 决策点」的额外耗时，但后的测量分母明确为 synthetic full-tie decision points；真实语料在本波按设计零调用（real p95=1.59ms）。因此不把 34.51→30.78 表述为完全同口径性能提升，只表述为决策点耗时有界且真实语料成本消除。证据：`baseline_decision_assist_eval.json` / `decision_assist_eval.json`。

## 验证命令与输出摘要（Test Evidence）

- WP1：`pytest tests/unit/test_pi_decision.py tests/unit/test_pi_decision_wiring.py tests/unit/chat/test_pi_decision_assist_transport.py tests/unit/chat/test_pi_decision_assist_default_eval.py -q --no-cov` → **89 passed**（review 清偿后；触发条件、缓存、预算、非决策/零候选、超限披露、非可序列化 typed malformed、构造负数语义、no-turn 保守桶各有用例）。
- WP2：`pytest tests/unit/test_model_runtime_egress_gate.py tests/unit/test_egress_wiring_httpx.py tests/unit/test_llm_client.py tests/unit/test_llm_http_lifecycle.py tests/unit/test_model_runtime_v2.py tests/unit/test_visual_critic_runtime.py -q --no-cov` → egress_gate **16 passed**（含 userinfo 掩护、显式 `:443` 等价、metadata 子域、NAT64/IPv4-mapped）+ visual_critic **83 passed**（含 5 个 VLM pinning 用例）+ 既有组不变；配置基址放行、改写 host/scheme/port 拒绝、跨主机 redirect 默认不跟随且显式 follow 也拒绝、私网自托管可用、metadata/非法 base fail-closed。
- WP3：`pytest tests/unit/test_decision_log_index.py -q --no-cov` → **17 passed**；同 size+mtime 重写经 digest 重建；两次读取间追加返回 `tool_a+tool_b` 完整结果；复核次序 spy 锁定 `[query, fingerprint]`。
- WP4：`pytest tests/unit/test_fork_merge_artifact_failure_typing.py tests/unit/test_session_fork_merge.py -q --no-cov` → **13 + 24 passed**；保存成功后诊断抛错时 merged/totals/merge-index 均保持事实计数。
- WP5：`pytest tests/quality/test_param_description_guardrail.py -q --no-cov` → 两遍各 **18 passed**；真实 CLI `--check --report --json` → `rc=0`、`stdout_single_json=true`、stdout keys=`ok,violations,param_violations,report`、`description guardrail` 仅在 stderr。
- 预算/结构门禁：`python scripts/pi_tool_description_budget.py`（venv 等价命令）→ **rc=0**；`pytest tests/quality/test_structural_perf_gates.py -q --no-cov` → **7 passed, 1 skipped**。
- provider connectivity 相邻面：`pytest tests/test_config_routes.py -q --no-cov` → **21 passed**。
- vendor 契约：`pytest tests/integration/test_pi_vendor_contract.py -q --no-cov` → **21 passed**。
- ADR/文档棘轮：`pytest tests/test_adr_numbering.py tests/test_adr_numbering_contract.py -q --no-cov` → **12 passed**。
- 相关 pytest 子集连续两遍（decision/wiring/transport/eval/egress/lifecycle/index/fork/sentinel/visual_critic 12 文件，review 清偿后终态）：两遍各 **263 passed**（411.84s / 365.00s；高耗时来自 eval 用例的离线对照重放与本机并行波负载，结果一致）。review 前同一子集（11 文件）两遍各 169 passed。
- `ruff check app/ tests/ scripts/ main.py manage.py` → **All checks passed!**
- `git diff --check origin/master...HEAD` → **exit 0**。
- `git diff --name-only origin/master...HEAD` 不含 `index.mjs`、`agent_pi_bridge.py`、`pi_event_mapper.py`、`pi_turn_*`、python_exec、工作流通知文件、`app/core/network.py`、`app/services/data_fabric/security.py`、工作流文件、`CHANGELOG.md`、共享 `.goal-loop-ledger.md`。

## 哨兵新节摘要（WP6）

`docs/PI_UPSTREAM_SENTINEL.md` §14 / 原始报告 `planning/GOAL-20261219-P6-PI-DECISION-COST-EGRESS-INDEX/sentinel-v1.10.0-to-main-20261219.md`：

- `origin/main` = `c7b378863ce470e8224c479f6f8eb3f8df391dc1`（`v1.10.0-2950-gc7b378863`）；最新正式 tag 仍是 **v1.10.0**，main 无正式 release tag → **禁止升 pin**；pin 保持 `23b38e60d` / v1.10.0，floor 保持 v1.5.1。
- 协议四文档（json/rpc/rpc-commands/rpc-extension-ui）逐字节零 diff；`modes/rpc` 源码无变更。
- 隔离构建 PASS（18.05s，缓存键 `843110b7616ae3bb` 播种）；pi_doctor vendor=WARN（隔离 checkout 与主仓 pin 不一致的预期口径）+ build/extension/surface/rpc/env/continuation 全 PASS；vendor contract + schema coercion golden 合计 **23 passed**。
- `coding_agent_core_ext` 31 文件有未发布候选变更（含 agent-session/runtime/extensions/session-manager/package），待正式 release notes 后另按矩阵六步评估；本波不升级。
- 透明披露：第一次哨兵预跑解析到本地陈旧 `main=ab8c49242`，被判定为非 canonical 并废弃；修复 `_resolve_rev` 后以 `origin/main=c7b378863` 复跑。因此报告数据不造假，但本波实际付出了两次隔离验证成本。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读 subagent `2eda6ebe`；结论：**ACCEPT-AFTER-FIXES**
- 计数：**P0 × 0 / P1 × 1 / P2 × 4 / P3 × 4**——全部清偿完毕，无残留。
- 逐条清偿表：`planning/GOAL-20261219-P6-PI-DECISION-COST-EGRESS-INDEX/REVIEW.md`。要点：
  - **P1-1（已修，实现扩展）**：VLM ad-hoc 客户端未受 pinning → OpenAI 兼容/Gemini/legacy 三个视觉评审通道全部接入同一 `provider_pinning_hook`，新增 5 个零命中/不跟随/wiring 用例；文档口径同步。
  - **P2-1（实测入账）**：sha256 全文件复核成本实测 10MiB 6.31ms / 50MiB 31.75ms（热页缓存），决策日志为低频小文件，correctness-first 取舍成立，不引入 ctime 快捷路径。
  - **P2-2（已修）**：非可序列化指纹输入/非法候选形状 → typed `malformed` / 不出题，不再穿透 wiring「任何路径不抛出」契约。
  - **P2-3（已修）**：metadata 阻断覆盖主机名子域 + NAT64/IPv4-mapped IP 折叠。
  - **P2-4（已修）**：诊断失败条目补 `artifact_id`/`input` 显式 None，键集同构。
  - **P3-1（已修）**：构造参数负数与 env 同语义（回默认 1；字面 0 才是禁止）。
  - **P3-2（记录接受）**：`_resolve_rev` 只对主干入口 main 特判为 scoped 修复，注释已写明限制。
  - **P3-3（已修）**：复核次序 spy 用例锁定 `[query, fingerprint]` 事件序。
  - **P3-4（文档口径）**：`trust_env` 代理首跳口径写入 ADR/CONTRACT/矩阵，不设 `trust_env=False`（企业代理是合法运维配置面）。
  - reviewer 建议补充测试：userinfo 掩护、显式 `:443` 等价、NAT64/IPv4-mapped、no-turn 保守桶、复核次序 spy、VLM pinning 用例均已补；裸 `--json` 用例本轮前已存在。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：
  - 决策辅助缺省启用不变；新增 env `PI_DECISION_ASSIST_MAX_CALLS_PER_TURN` 默认 1，是成本收紧而非行为扩张；`PI_DECISION_ASSIST=0` 与 `PI_DECISION_ASSIST_TRANSPORT=none` 回滚路径不变。
  - provider pinning 是安全收紧：合法运维配置 base_url 的 stream/non-stream/connectivity probe 路径不变；配置外 host/scheme/port、跨 origin redirect 现在 typed 失败。私网自托管 base 仍可用。无 API/schema/DB 变更。
  - 索引文件是派生缓存；v1/缺 sha256 索引自动重建为 v2，源 JSONL 格式不变。
  - fork-merge 报告只新增失败码与可选字段，既有计数/三原因码语义不变。
  - CLI `check/report --json` 机器形状不变；只有原先无法可靠解析的混排 stdout 被纠正。
- 回滚开关/方式：
  - `PI_DECISION_ASSIST=0` 关闭决策辅助；`PI_DECISION_ASSIST_TRANSPORT=none` 切断传输；`PI_DECISION_ASSIST_MAX_CALLS_PER_TURN=0` 只禁止真实 classify 而保留确定性行为。
  - 其余改动无运行时开关：revert 本 PR  commits 后重建索引/复跑 WP2/WP3/WP4 定向测试。
- 残余风险：
  - 索引命中为保证内容 freshness 会流式读取源字节计算 sha256；这是 correctness-first 取舍，仍避免 JSON 解析与投影重建。实测 10MiB 中位 6.31ms、50MiB 中位 31.75ms（本机热页缓存）；决策日志为低频追加小文件，成本可接受，超大日志部署需观察。
  - 无锁读不能消除「返回后、调用方消费前」的外部并发；本波已把窗口压缩到返回动作本身并保证保守失配。
  - 结果缓存会缓存真实返回的低置信/畸形拒绝，避免重复成本；容量有界（64）且键含会话 scope，不跨会话泄漏。
  - 当前真实规则表无全平级，真实语料不触发分类；采纳收益只由合成全平级证明，线上精度仍无采样（沿用 ADR-0353 未采样标注）。

## CHANGELOG 条目（草稿——不改 `CHANGELOG.md`：P1/合并所有者文件）

- `feat(pi-decision)`: 决策辅助真实分类调用收敛到规则全平级决策点，新增同上下文有界缓存与 `PI_DECISION_ASSIST_MAX_CALLS_PER_TURN` 每回合上限，超限 typed 回落披露（ADR-0355）。
- `security(model-runtime)`: 全部模型出站客户端（LLM 池化 client + 视觉评审 VLM 通道）HTTP 出站钉扎到运维配置 base origin；改写主机/跨主机重定向 typed 拒绝，私网自托管 provider 保持可用。
- `fix(pi)`: 决策日志索引 freshness 升级内容摘要并返回前强复核；fork-merge 血缘诊断失败不再少记已保存合并计数。
- `fix(pi-budget)`: 预算 CLI `--json` stdout 恒为单 JSON 文档，诊断信息改 stderr；上游哨兵复跑确认 v1.10.0 pin/floor 不变。

## Out of Scope

- 不升级 vendor pin、不改 `PI_MIN_VENDOR_TAG`；不消费上游 main 未发布 API。若 v1.10.x 后继或 v1.11+ 正式发布，另出矩阵六步评估。
- 不改 `index.mjs`、`agent_pi_bridge.py`、`pi_event_mapper.py`、`pi_turn_*`（P2 用例修复面）；不触碰 python_exec、工作流通知、工作流文件。
- 不改 `app/core/network.py` 或 `app/services/data_fabric/security.py`（P4/#2478 出站策略面）；provider pinning 只在模型运行时内部实现。
- 不改 `CHANGELOG.md`、派生质量文件、`requirements.lock`、共享 `.goal-loop-ledger.md`（P1/#2479 所有权）。
- 不合并 PR、不等待线上 CI。
