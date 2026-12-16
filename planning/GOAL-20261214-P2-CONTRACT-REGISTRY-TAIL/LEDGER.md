# LEDGER — P2 契约与注册表收口

格式：`轮次 | 改动 | 验证 | 判定 | 下一步`

```text
R1 | worktree ../wt-20261214-p2 @ origin/master 8e78987a1；uv venv + pip install -r requirements-dev.txt -c requirements.lock（一次，因既有 venv 与新 lock 不一致：fastapi/filelock/soupsieve 三个补丁位差） | 无代码改动 | — | 开局三读
R1 | 三读：git log -25（HEAD=8e78987a1 Merge PR #2438）；gh pr list open=0；关键文件读+findings 审计 subagent（只读）返回 43 条判定规则与逐项清单 | — | — | 基线扫描
R1 | 基线扫描（每文件单跑一次）：live_registry_audit ❌(binding_unbacked 256>254)；g02_science_oracles ✅22；import_boundaries ✅17；prompt_tool_name_integrity_438 ✅4；audit4_catalog_and_discovery ✅15；pi_abi_adversarial ✅13；critical_auth_hardening ✅12；findings_ratchet ✅14；structural_perf_gates ❌(multi_domain_turn 39467>39459)；binding_taxonomy ✅15；workflow_guards ✅17；pi_surface_metrics ✅6；rg dict[str,Any] portable_session=11 | 10/13 目标全绿 | 部分通过 | WP3/WP6/WP1残余三项实修
R1 | planning 落盘：BASELINE/PLAN/LEDGER/DECISIONS/DEDUP_MATRIX | 文件创建 | 通过 | R2 WP6
R2 | WP6：portable_session.py 11 处 dict[str,Any]→TypedDict 族（UsageSummary/DecisionSummaryEntry/Page/DecisionLogSummary/PortableSessionBundle；bundle_fingerprint 参数 Dict→Mapping）；运行时 JSON 形状不变（annotations 不执行） | rg 计数 0✅；py_compile✅；test_pi_continuation_restore+test_pi_restore_entry_points 18✅；test_import_boundaries 17✅ | 通过 | R3 WP3
R3 | WP3：量测组成——对照基线提交 a3c388714（39459 与基线逐字节吻合，环境等效性证实）逐工具 diff：+10=list_available_tools 新 domain 枚举 'python'（#2421 新能力）、−2=ts_smooth_gapfill 描述补偿（#2438），净 +8 属新增能力结构性增长；STRUCTURAL_UPDATE_BASELINES=1 刷新一次后复核发现 record 模式会把本地环境测得的 network/no_domain（比 CI 记录基线虚松 1502）一并收紧，有 CI 风险 → 回退全量重写，手工只刷新 multi_domain_turn 39459→39467 一键 | test_structural_perf_gates 7✅1skip；git diff 仅含一键变更；network/no_domain 保持原基线（CI 行为与现状一致） | 通过 | R4 WP1 残余
R4 | WP1 残余：binding_unbacked 256>254 根因——#2438 的 254 定钉树（69fded76b）早于 #2421 合入；69fded76b vs HEAD unbacked 集合逐名比对 +2/-0（恰为 execute_python/python_workspace，声明 platform 能力 python_code_execution，声明型无算法链 producer）；按文件自身披露进位先例（61→63→64→74→111→254 六次）推进 254→256 并按格式登记证据；无算法链可绑（#2421 未新增任何算法条目）、剔除声明或伪造绑定均为弱化，排除 | test_live_registry_audit 6✅ | 通过（上限推进已在 DECISIONS D5/PR body 全披露） | R5 收尾终验
R5 | 收尾终验（7 文件合跑，唯一一次全量类检查）：首轮 1 failed 87 passed——test_quality_manifest_gate 指纹因本分支代码变化过期（预期内派生漂移）→ scripts/refresh_derived_artifacts.py 再生成（lockfile-freshness 因本地 uv 0.13.5≠CI pin 0.13.1 失败，requirements.lock 被脚本 rm 后误删，立即 git checkout 恢复、零接触）→ check_generated_staleness 通过（exit 0）→ manifest gate 单独 12✅ → 七文件合跑复验 **88 passed, 1 skipped** | 终验两遍一致（首轮 1 红=派生指纹，修复后全绿） | 通过 | R6 验收证据+A/B
R5 | 验收证据：rg dict[str,Any] portable_session=0✅；git diff --check exit 0✅；改动 7 文件均不在 P1/P3/P4/P5 占用面✅；tool_catalog 预算/findings-baseline/requirements.lock/CHANGELOG 零接触（diff 无）✅；structural_baselines 仅 +8 一键（WP3 判定刷新，任务书明示例外）✅ | — | 通过 | R6 WP6 A/B
R5 | WP6 A/B 实证：git stash 前后各跑 export_session("nonexistent-session-check")，JSON 输出键序一致、除 exported_at 时间戳外**逐字节一致**（usage_summary/decision_log_summary/bundle_fingerprint 全等）→ 对外 JSON 形状不变实证 | 字节比对 True | 通过 | R6 独立 review
R6 | 独立对抗 review subagent（只读，第 2/2 个）返回：**ACCEPT，无未处理 P0/P1**（P0×0/P1×0/P2×1/P3×4）；P2-1（multi_domain 计数闸顶格 55=52+3，master 既有）以 PR body 披露+归属后续基线卫生波次闭环，P3×4 reviewer 自评可忽略如实接受；对抗点全过（TypedDict 字段全对齐、键序不变、merge-base 证实进位时序、派生 sha256 对账、占用面零越界） | REVIEW.md 定稿 | 通过 | 提交
R6 | 提交 7de86946d（7 代码/派生文件 + planning 6 文档）→ rebase origin/master（up-to-date）→ push → **PR #2443 已创建未合并、不等 CI**；终态证据：git diff --check exit 0、rg dict[str,Any]=0、预算/findings-baseline/requirements.lock/CHANGELOG 零接触、structural_baselines 仅单键 +8 | PR https://github.com/WindWang2/webgis-ai-agent/pull/2443 | 通过 | 结束
```
