# REVIEW：独立对抗审查与逐条清偿（GOAL-20261219-P6）

- 审查 subagent：`2eda6ebe`（只读，独立对抗审查）；审查 diff = `/tmp/p6-review.diff`（master→`26c5dcbad`，3242 行）。
- 审查结论：**ACCEPT-AFTER-FIXES**，计数 **P0 = 0 / P1 = 1 / P2 = 4 / P3 = 4**。
- 审查正面确认（非假阳性逐条核验）：WP1–WP6 实现与文档一致；测试非假阳性；无越界改动、无禁改文件触碰；pin/floor 不变；文档 hedging 恰当；sentinel 数字内部一致。
- 截断恢复：通知传输中 P2-3 尾部、P2-4、P3-1..4 原文丢失，已通过 resume 原 subagent 逐字取回（同一 transcript）。

## 逐条清偿表

| 编号 | 发现 | 处置 | 证据 |
|---|---|---|---|
| **P1-1** | WP2「所有模型运行时出站请求」覆盖缺口：`visual_judge` 的 OpenAI 兼容/Gemini VLM 客户端用 `guarded_async_client` 每次新建一次性 client，只有 ADR-0197 全局 allowlist hook，无 provider origin pinning | **已修（实现扩展）**：`vlm_provider.py` 两个客户端与 legacy `visual_evaluator._vlm_judge` 经 `guarded_async_client` 的 `event_hooks` 组合接入**同一个** `provider_pinning_hook`（无第二套实现）；ADR-0355/CONTRACT §25.2/矩阵 H50 的覆盖表述同步更新为「全部模型出站客户端」并补 authority vs 代理首跳口径 | `tests/unit/test_visual_critic_runtime.py` 新增 5 用例：metadata base fail-closed 零命中（openai/gemini）、非法 base 零命中、跨主机 302 不跟随只见原始 origin、legacy 通道 hook 注入 wiring 证明；全文件 99 passed |
| **P2-1** | WP3 每次新鲜命中全量 sha256 = 全文件 I/O；建议 ctime 快捷路径或实测数字 | **已记录（接受成本 + 实测入账）**：实测（本机热页缓存）10MiB 中位 6.31ms、50MiB 中位 31.75ms；决策日志是低频追加运维小文件，成本相对其替代的全量解析+重建仍低廉；ctime 跨文件系统粒度不一且收益在真实尺寸下不显著——不引入。数字与理由写入 ADR-0355 Consequences | ADR-0355 Consequences 第 3 条；实测输出入 LEDGER round 9 |
| **P2-2** | `_context_fingerprint` 的 `json.dumps` 对非可序列化 state/question 会从 `assist()` 抛 TypeError（wiring 承诺任何路径不抛出）；`build_task_identification_request` 新增 `int(spec)/int(span)` 同理 | **已修**：指纹计算 try/except (TypeError, ValueError) → typed `malformed` 拒绝（零传输消耗）；builder 候选规整失败 → 返回 None（确定性规则原样胜出，不穿透） | `test_pi_decision.py::test_nonserializable_state_is_typed_malformed_not_raised`、`test_task_request_invalid_specificity_shape_returns_none_not_raised`；全文件 85+3 新增 passed |
| **P2-3** | metadata 阻断只做精确匹配，不覆盖子域；`foo.metadata`、`x.metadata.google.internal` 等误配形态可绕过 fail-closed；含 NAT64/IPv4-mapped IP 折叠应由 canonical 管 | **已修**：`_metadata_blocked` 改为 `is_metadata_hostname(host) or _canonical_metadata_host(host) in _METADATA_HOSTS`（前者管主机名子域，后者管 IP 折叠）——与 reviewer 建议逐字一致 | `test_model_runtime_egress_gate.py::test_cloud_metadata_hostname_subdomain_is_never_valid` + `test_metadata_ip_literal_folding_is_never_valid_provider_base`（NAT64/IPv4-mapped 参数化）；VLM 侧同语义用例 |
| **P2-4** | 诊断失败条目形状与 siblings 不一致：缺 `artifact_id`/`input` 键，下游按 artifact 逐件 itemize 时假设键存在会 KeyError | **已修**：诊断失败 dict 补 `"artifact_id": None, "input": None`，条目级/诊断级失败键集同构 | `test_fork_merge_artifact_failure_typing.py` 断言扩展（显式 None 而非缺席）；13 passed |
| **P3-1** | `max_calls_per_turn` 构造参数负数 clamp 到 0（=全禁）与 env 负数回 1 语义不一致 | **已修**：显式构造与 env 同一保守口径——非法/负值回默认 1，只有字面 0 是禁止 | `test_pi_decision.py::test_explicit_negative_constructor_budget_defaults_to_one_not_zero` |
| **P3-2** | `_resolve_rev` 只对字面 `"main"` 优先远端跟踪分支，其他分支名仍 local-first | **记录接受**：本波 scoped 修复只覆盖主干 sentinel 入口（`--to main` 是文档化唯一用法）；函数注释已写明「只有 main 优先 origin」的限制；改为「远端一律优先」会影响其他 ref 语义（本地 tag/分支实验），超本波范围 | `scripts/pi_upstream_sentinel.py` `_resolve_rev` 注释；`test_main_resolves_origin_main_before_stale_local_branch` 锁定 main 语义 |
| **P3-3** | WP3 竞争用例不能区分强复核的执行次序（复核挪回物化前同样会绿） | **已修**：新增 spy 用例锁定命中路径事件序恰好为 `[query, fingerprint]`——强复核是返回前最后一个文件系统读取动作 | `test_decision_log_index.py::test_hit_path_rechecks_fingerprint_after_query_not_before`；16+1 passed |
| **P3-4** | `trust_env` 默认 True，`HTTP(S)_PROXY` 可在中间插入代理 hop——authority 仍被 pinning，但 TCP 首跳是 proxy，与字面表述有口径差 | **已记录（文档口径）**：不设 `trust_env=False`——显式环境代理是运维配置面（企业部署常依赖），pinning 的威胁模型是请求 authority 被改写而非运维自主选择的出口路径；ADR-0355/CONTRACT §25.2/矩阵 H50 均已补「authority pinning 不约束代理首跳」口径 | ADR-0355 WP2 段尾部、CONTRACT §25.2 第二段、矩阵 H50 |

## reviewer 建议补充测试的采纳情况

| 建议 | 处置 |
|---|---|
| egress_gate：userinfo 改写 | **已补**（`https://llm.example.com@evil.example.com/...` 掩护形态入重写参数化） |
| egress_gate：显式 `:443` 等价端口放行 | **已补**（`test_explicit_default_port_is_same_origin_and_allowed`——证明规范化端口比较不误伤合法请求） |
| egress_gate：NAT64/IPv4-mapped metadata base | **已补**（参数化两形态） |
| egress_gate：大小写/尾点、IDNA、相对 URL | 未补：`_parse_origin` 显式 lowercase+rstrip(".") 且 host 比较已被改写用例覆盖；IDNA/相对 URL 在 httpx 层先于 hook 失败或由同一 mismatch 路径覆盖，边际价值低 |
| WP3：复核次序 spy | **已补**（P3-3） |
| WP3：precheck 与物化之间追加 | 未单独补：`test_append_during_query_no_longer_returns_stale_hit` 已覆盖同一窗口（query 内追加 = precheck 之后、复核之前）；机制相同 |
| WP1：`no-turn` 桶保守性 | **已补**（`test_pi_decision_wiring.py::test_no_turn_context_budget_is_conservative_and_does_not_reset`） |
| WP1：构造负数路径 | **已补**（P3-1） |
| WP5：裸 `--json` 组合 | 已存在（`test_json_without_report_flag_is_single_document` 等 4 个，本轮审查前已覆盖） |
| VLM 用例如纳入 pinning 范围 | **已补**（P1-1 清偿的 5 用例） |

## 结论

P0 = 0；P1 = 1 已清偿（实现扩展 + 文档同步）；P2 × 4 全部清偿（3 修 + 1 实测入账）；P3 × 4 全部清偿（2 修 + 2 文档口径/记录）。**无未处理 P0/P1**。
