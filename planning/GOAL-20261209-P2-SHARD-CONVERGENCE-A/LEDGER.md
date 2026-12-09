# LEDGER — GOAL-20261209-P2-SHARD-CONVERGENCE-A

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 0 | 环境搭建：worktree `../wt-20261209-p2`（基线 b89447ec8）+ venv（requirements-dev -c lock）+ frontend pnpm | 分片 manifest 生成 ×6；基线逐文件复现 42 failed / 220 passed（目标面）；system deps OK | ✅ | WP 批次修复 |
| 1 | FIX-IMP-01（验收清单项，任务书 WP 外）：`app/core/ssrf_http.py` 新建（SSRF 原件 kernel 化：DataFabricSecurityError/BLOCKED_*/_is_*_ip/make_ssrf_safe_resolver/ssrf_safe_tcp_connector 自 data_fabric/security.py 平移）；security.py 改再导出（保持 import face）；network.py 改 import 路径。根因：#2387（66d269271）引入 core→services 回潮边，`test_import_boundaries` 基线红 | `check_import_boundaries.py` exit 0 + `[import-boundaries] OK`；test_import_boundaries+test_connection_manager_ssrf 28 passed；test_gov_adapter+r1_data_p3+final_data_high 49 passed | ✅ | WP 批次修复（等分诊报告） |
| 1b | FIX-IMP-01 收尾：security.py 残余字面量清理 + noqa 标注再导出（ruff 0.16.8 按 CI 版本补装） | ruff check app/ tests/ main.py manage.py → All checks passed!（两遍）；回归 64 passed（import_boundaries+ssrf+gov+r1）；commit 3d2e03bc4 | ✅ | WP 批次修复（等分诊报告） |
