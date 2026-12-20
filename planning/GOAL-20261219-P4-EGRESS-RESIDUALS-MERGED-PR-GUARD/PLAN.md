# PLAN — P4 出站防护残余收口 + 已合并 PR 到达主干守卫

八个工作包顺序完成（goal-loop 纪律：每轮单一改动 → 亲自验证 → 记账）：

| WP | 内容 | 交付物 | 验证命令 |
|---|---|---|---|
| 1 | 同步客户端重绑定窗口 | `app/services/data_fabric/security.py`：`SSRFSafeSyncTransport` + `safe_httpx_get`；local_admin ×2 / local_stats ×1 接线 | `pytest tests/unit/test_sync_httpx_ssrf_pin.py tests/unit/test_local_stats_data.py -q` |
| 2 | 受信私网目标配置出口 | kernel `NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS` + 三道闸接入 + 审计 + `.env.example` | `pytest tests/unit/test_trusted_private_targets.py -q` |
| 3 | 公开主机扩展约束 | 双条件四方向钉住测试 + `.env.example` 口径文档 | `pytest tests/unit/test_data_fabric_fake_ip.py -q` |
| 4 | DDGS 传输 | proxy 接线 + `network_dependency.web_search_ddgs` 登记充实 + 主机清单锁测试 | `pytest tests/unit/test_ddgs_transport_exemption.py -q` |
| 5 | fake-ip 网段 | 198.18.0.0/15 + fdfe:dcba:9876::/64 + 边界用例 + pin 更新 | `pytest tests/unit/test_data_fabric_fake_ip.py tests/unit/test_shared_client_ssrf_pin.py -q` |
| 6 | 已合并 PR 守卫 | `scripts/check_merged_prs_on_master.py` + 13 例测试 + ci-queue-triage.yml 追加一步 | `pytest tests/test_check_merged_prs_on_master.py tests/test_ci_workflow_governance_contract.py -q`；脚本只读运行 |
| 7 | 回归复核 | 上一波安全测试 + 鉴权 + 配置面四批定向运行 | 见 LEDGER 第 7 轮（22+83+187+99） |
| 8 | 安全评审记录 | `docs/reviews/egress-residuals-merged-pr-guard-2026-12-19.md` | 落盘 |

关键设计决策见 `DECISIONS.md`；文件归属/去重见 `DEDUP_MATRIX.md`。
