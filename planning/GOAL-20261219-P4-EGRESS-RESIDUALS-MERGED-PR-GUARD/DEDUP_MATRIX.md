# DEDUP_MATRIX — P4 与并行波次文件占用对照

本波改动文件全集（`git diff --name-only origin/master...HEAD`）：

| 文件 | 本波动作 | P1 | P2 | P3 | P5 | P6 | P7 | 结论 |
|---|---|---|---|---|---|---|---|---|
| app/core/ssrf_http.py | fake-ip 段 + 受信私网出口 + SafeResolver 接入 | — | — | — | — | — | — | 无主（P3 已合入，未占用） |
| app/core/network.py | （未改） | — | — | — | — | — | — | 本波所有权内，零改动 |
| app/services/data_fabric/security.py | validated_hostaddrs 参数 + 两闸接入 + transport + safe_httpx_get | — | — | — | — | — | — | 本波唯一所有 |
| app/tools/local_admin.py | 2 处调用点换 safe_httpx_get | — | — | — | — | — | — | 无主 |
| app/tools/local_stats.py | 1 处调用点换 safe_httpx_get | — | — | — | — | — | — | 无主 |
| app/tools/web_crawler.py | DDGS proxy 接线 | — | — | — | — | — | — | 无主 |
| app/core/network_dependency.py | web_search_ddgs 登记充实 | — | — | — | — | — | — | 无主 |
| .env.example | 两个新键登记 | 不属派生/锁/基线/CHANGELOG | — | — | — | — | — | 无主 |
| .gitignore | 追加一条 `!/scripts/check_merged_prs_on_master.py` 负条目（scripts/ 白名单制，不加则守卫脚本不入库、CI 工作流缺文件） | 非派生文件/锁/基线/CHANGELOG | — | — | — | — | — | 无主（脚本入库的必要伴生改动） |
| .github/workflows/ci-queue-triage.yml | **仅追加一步** | — | — | — | — | — | 通知出站渠道≠本文件 | 任务书明确允许 |
| scripts/check_merged_prs_on_master.py | 新增 | — | — | — | — | — | — | 本波唯一所有（非 scripts/pi_*） |
| tests/test_check_merged_prs_on_master.py | 新增 | — | — | — | — | — | — | 本波唯一所有 |
| tests/unit/test_sync_httpx_ssrf_pin.py | 新增 | — | — | — | — | — | — | 本波唯一所有 |
| tests/unit/test_trusted_private_targets.py | 新增 | — | — | — | — | — | — | 本波唯一所有 |
| tests/unit/test_ddgs_transport_exemption.py | 新增 | — | — | — | — | — | — | 本波唯一所有 |
| tests/unit/test_data_fabric_fake_ip.py | 边界用例 + WP3 钉住 | — | — | — | — | — | — | 本波唯一所有 |
| tests/unit/test_shared_client_ssrf_pin.py | fake-ip 段 pin 更新 | — | — | — | — | — | — | 无主（P3 已合入） |
| tests/unit/test_local_stats_data.py | patch 目标适配（httpx.get→safe_httpx_get） | — | — | — | — | — | — | 无主 |
| tests/security/** | （零改动，WP7 复跑） | — | — | — | — | — | — | 本波所有权内，零改动 |
| docs/reviews/egress-residuals-merged-pr-guard-2026-12-19.md | 新增 | — | — | — | — | — | — | 本波唯一所有 |
| planning/GOAL-20261219-P4-EGRESS-RESIDUALS-MERGED-PR-GUARD/** | 新增 | — | — | — | — | — | — | 本波唯一所有 |

越界核对（任务书边界逐条）：
- P1 派生文件 / requirements.lock / production.yml / contract.yml / 基线文件 / CHANGELOG.md / .goal-loop-ledger.md：**零接触**。
- P2 残余用例及产品修复面（jobs/store、Pi 对话链、能力声明、角色注册）：零接触。
- P3 闸门失败用例及产品修复面（制图闭环、性能基准、map-action-handler*、注册表顺序）：零接触。
- P5 python_exec / 工作台前端：零接触。
- P6 model_runtime/**、pi_decision_*、session_fork.py、scripts/pi_*：零接触（R2 维持豁免）。
- P7 工作流通知出站渠道：零接触。
- 不放宽约束核对：受信白名单默认空 ✓；PUBLIC_MUTATING_ALLOWLIST 零新增 ✓；鉴权/所有权/沙箱约束零改动 ✓；守卫只报告 ✓；不合并 PR、不等线上 CI ✓。
