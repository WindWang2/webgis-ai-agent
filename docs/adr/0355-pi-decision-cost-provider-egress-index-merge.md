# ADR-0355：Pi 决策辅助真实分类成本边界、模型运行时 provider 出站 pinning、决策日志索引强复核与分叉合并计数解耦

**Date:** 2026-12-19
**Status:** 已实现
**Branch:** `zcode/p6-pi-decision-cost-egress-index-20261219-d8cd4102`
**Baselines:** origin/master `d8cd41025` · vendor pin v1.10.0（gitlink `23b38e60d`，不变）· floor v1.5.1（不变）

## Context

ADR-0353 将决策辅助改为缺省启用后，配置了 `PI_DECISION_CLASSIFIER` 的
部署会在规则其实已经裁决的查询上产生一次真实 classify；同一波还登记了
四个正确性/输出残余：模型运行时只有部署级 egress 断言、没有「provider
请求不得离开运维配置基址」的强制；决策日志索引命中路径在复核与返回之间
仍有无锁读残余窗，且 `(size,mtime_ns)` 可被同字节重写 + mtime 还原欺骗；
fork-merge 产物登记保存成功后，血缘诊断异常会把已落账合并计数打回 0；
预算 CLI 的机器/人类输出边界仍需单一模式保证。上游主干在 v1.10.0 之后
继续前移，需要按哨兵纪律复跑但不升级 pin。

## Decision

1. **真实分类只在规则无法实质裁决时发生（WP1）**。
   `build_task_identification_request` 先按任务取 `(specificity, span)`
   最高键；只有至少两个不同任务并列最高键才构造闭集问题。span 或
   specificity 已分胜负、唯一候选、零候选、标题生成等非决策查询均零
   真实调用。`DecisionAssist` 增加完整出题上下文指纹
   （canonical JSON + sha256）参与的 LRU 结果缓存；缓存命中零新增传输、
   零预算消耗。`PI_DECISION_ASSIST_MAX_CALLS_PER_TURN` 控制每回合真实
   classify 数（未设/非法 = 1；0 = 禁止；负数保守回 1），计数键为
   ``session\x1fturn``；非 turn 上下文保守使用 ``session\x1fno-turn``。
   超限以 `budget_exceeded` typed 回落并披露。传输异常不缓存；真实返回
   即使随后因低置信/畸形被拒绝也可缓存，避免同上下文重复成本。
   `PI_DECISION_ASSIST` 缺省启用语义不变，`PI_DECISION_ASSIST_TRANSPORT=none`
   kill-switch 不变。

2. **模型运行时请求钉在运维配置 provider origin（WP2）**。
   新增 `model_runtime/egress_gate.py`：池化 httpx client 创建时把
   `base_url` 规范化成 `(scheme, host, port)`（默认端口显式化），并挂
   transport 前 request hook；路径、绝对 URL 或重定向改写 host/scheme/
   port 都以 `ProviderEgressPinningError(provider_host_mismatch)` 拒绝。
   client 显式 `follow_redirects=False`；即使调用方逐请求要求 follow，
   跨 origin 重定向也被 hook 拒绝。私网/回环自托管 provider 因来自运维
   配置保持可用；云元数据端点（与 `app.core.egress` 同清单）永不构成
   合法 provider 基址（主机名子域与 NAT64/IPv4-mapped 等 IP 字面量
   折叠形态同拒）。非 http(s)/缺 host base_url 在 client 创建前
   fail-closed。pinning 在 unrestricted/cloud 恒启用；部署级 allowlist
   hook 在 allowlist 模式继续叠加。错误只携带 origin 三元组，不泄漏
   query/credential，并映射 `FailureKind.PROVIDER_UNAVAILABLE`。
   覆盖范围是**全部模型出站客户端**：除 `LLMHttpClientRegistry` 池化
   client（chat/标题/分类/连通性）外，ad-hoc 视觉评审客户端
   （`visual_judge` 的 OpenAI 兼容/Gemini 双通道与 legacy
   `visual_evaluator`）经 `guarded_async_client` 的 event_hooks 组合
   接入同一 pinning hook——无第二套实现，无未 pinning 的模型出站路径。
   口径说明：pinning 约束的是请求 authority（scheme+host+port）；若
   部署显式配置 `HTTP(S)_PROXY` 等环境代理，TCP 首跳是代理而非
   provider——代理本身属于运维配置面，转发目标 authority 不变，不在
   本决策的威胁模型内。

3. **决策日志索引使用强文件标识并返回前复核（WP3）**。
   索引版本升入 v2，freshness 指纹升级为 `(size, mtime_ns, sha256)`。
   命中路径先用 `(size, mtime_ns)` 做廉价 stat 预检，查询并完整物化
   SQLite 投影后，把流式 sha256 强复核作为返回前最后一个文件系统读取
   动作。两次读取之间追加、同字节重写、mtime 还原都会失配并当场重建；
   缺少 sha256 的旧索引一律重建。无锁读不能承诺返回值被消费前外部世界
   静止；本决策把残余窗压缩到返回动作本身，方向是保守失配而非陈旧命中。

4. **fork-merge 产物计数与血缘诊断解耦（WP4）**。
   `merge_session_artifacts` 先完成可复制登记保存与 `merged/skipped`
   计数，再独立执行血缘诊断。诊断异常只产生
   `artifact_merge_diagnostic_failed`（stage=`lineage_diagnostic`）与
   `lineage_diagnostics={available:false, reason_code}`，不再进入整合并
   兜底把报告、totals 或 merge-index 的 `artifacts_merged` 打回 0。
   既有 `source_artifact_missing` / `target_registration_conflict` /
   `lineage_edge_duplicate` 三原因码语义不变。

5. **预算 CLI JSON 模式 stdout 单文档（WP5）**。
   `--json` 时 stdout 恒为单个 JSON 文档：`--check` / `--report` 各自
   形状不变，二者同给时保持既有合并形状
   `{ok, violations, param_violations, report}`；护栏违例与状态等人类
   可读信息统一写 stderr。非 JSON 输出形态不变。

6. **哨兵复跑且不升级（WP6）**。修正 `--to main` 解析优先 `origin/main`
   （本地陈旧 main 不得抢先）后，以远端主干 `c7b378863`
   （`v1.10.0-2950-gc7b378863`）复跑：协议四文档逐字节零 diff；隔离
   构建 PASS（缓存键 `843110b7616ae3bb` 播种）、pi_doctor 全 PASS、
   双契约 23 passed。上游最新正式 tag 仍为 v1.10.0；main 无正式 release
   tag，**pin 保持 `23b38e60d`、floor 保持 v1.5.1**。若后续出现更新正式
   发布，按矩阵六步另出评估，本波不继续升级。

## Consequences

- 决策辅助缺省启用保留，但真实调用成本被关进触发条件、缓存与每回合
  上限三重边界；当前真实规则表无全平级，因此真实语料分类调用为 0 是
  预期结果，合成全平级仍证明采纳路径有效。
- unrestricted/cloud 部署也获得 provider origin pinning；自托管私网
  provider 不受影响。全局 egress allowlist 与 provider pinning 是两层
  互补防线，任何一层拒绝都 typed，不静默降级。
- 索引命中路径每次新鲜命中会流式读取源字节计算 sha256：这是为避免
  size/mtime 重放而选择 correctness-first 的代价；仍避免全量 JSON 解析
  与逐条投影重建。实测（本机热页缓存，2026-12-19）：10MiB 日志单次
  复核中位 6.3ms、50MiB 中位 31.8ms——决策日志是低频追加的运维小文件，
  该成本相对其替代的「全量解析 + 投影重建」仍然低廉，故不引入 ctime
  快捷路径（ctime 跨文件系统粒度不一，且优化收益在真实文件尺寸下
  不显著）。索引不是第二事实源的不变式不变。
- 诊断失败不再吞并或低估已保存合并事实；调用方能区分「合并事实」与
  「血缘诊断不完整」。
- 预算 CLI 的机器消费面可安全直接 `json.loads(stdout)`；人类诊断不丢，
  但不再污染 stdout。

## Evidence

- WP1：`tests/unit/test_pi_decision.py`（63）、`test_pi_decision_wiring.py`（14）、
  `tests/unit/chat/test_pi_decision_assist_transport.py`（11）、
  `test_pi_decision_assist_default_eval.py`（1）共 89 passed；离线对照
  `planning/GOAL-20261219-P6-PI-DECISION-COST-EGRESS-INDEX/decision_assist_eval.json`。
- WP2：`tests/unit/test_model_runtime_egress_gate.py` 16 passed（配置基址放行、
  host/scheme/port/userinfo 掩护改写拒绝、显式 `:443` 等价放行、跨主机
  redirect 不跟随且显式 follow 也拒绝、私网可用、metadata 精确/子域/NAT64/
  IPv4-mapped fail-closed）；VLM pinning 用例入
  `tests/unit/test_visual_critic_runtime.py`（metadata/非法 base 零命中、
  302 不跟随、legacy hook 注入 wiring）；既有 egress / lifecycle /
  model_runtime 组不变。
- WP3：`tests/unit/test_decision_log_index.py` 17 passed（含复核次序 spy
  `[query, fingerprint]`）。
- WP4：`tests/unit/test_fork_merge_artifact_failure_typing.py` 13 passed；
  `tests/unit/test_session_fork_merge.py` 24 passed。
- WP5：`tests/quality/test_param_description_guardrail.py` 18 passed；真实
  CLI `--check --report --json` stdout `json.loads` 成功，guardrail 状态
  仅在 stderr。
- WP6：`tests/unit/test_pi_upstream_sentinel.py` 2 passed；哨兵报告
  `planning/GOAL-20261219-P6-PI-DECISION-COST-EGRESS-INDEX/sentinel-v1.10.0-to-main-20261219.md`；
  摘要入 `docs/PI_UPSTREAM_SENTINEL.md` §14。
- 独立对抗 review（ACCEPT-AFTER-FIXES，P0×0/P1×1/P2×4/P3×4）逐条清偿记录：
  `planning/GOAL-20261219-P6-PI-DECISION-COST-EGRESS-INDEX/REVIEW.md`；
  修订后 12 文件合并子集两遍各 263 passed。
