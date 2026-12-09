# LEDGER — GOAL-20261209-P2-SHARD-CONVERGENCE-A

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| 0 | 环境搭建：worktree `../wt-20261209-p2`（基线 b89447ec8）+ venv（requirements-dev -c lock）+ frontend pnpm | 分片 manifest 生成 ×6；基线逐文件复现 42 failed / 220 passed（目标面）；system deps OK | ✅ | WP 批次修复 |
| 1 | FIX-IMP-01（验收清单项，任务书 WP 外）：`app/core/ssrf_http.py` 新建（SSRF 原件 kernel 化：DataFabricSecurityError/BLOCKED_*/_is_*_ip/make_ssrf_safe_resolver/ssrf_safe_tcp_connector 自 data_fabric/security.py 平移）；security.py 改再导出（保持 import face）；network.py 改 import 路径。根因：#2387（66d269271）引入 core→services 回潮边，`test_import_boundaries` 基线红 | `check_import_boundaries.py` exit 0 + `[import-boundaries] OK`；test_import_boundaries+test_connection_manager_ssrf 28 passed；test_gov_adapter+r1_data_p3+final_data_high 49 passed | ✅ | WP 批次修复（等分诊报告） |
| 1b | FIX-IMP-01 收尾：security.py 残余字面量清理 + noqa 标注再导出（ruff 0.16.8 按 CI 版本补装） | ruff check app/ tests/ main.py manage.py → All checks passed!（两遍）；回归 64 passed（import_boundaries+ssrf+gov+r1）；commit 3d2e03bc4 | ✅ | WP 批次修复（等分诊报告） |
| 1c | 自查引回归修复：test_data_plane_medium_2392 钉 `_embedded_ipv4` 模块属性同一性，恢复再导出 face | 该测试+import_boundaries 44 passed；commit 81dd58c00 | ✅ | WP2 批 |
| 2 | WP2 批（4 例）：词表白名单进位（Atlas Workbench v3→0333，ADR 标题核验）；0333/0334/0335 首行补写标准标题（守卫明文邀请）；4 目录包化 __init__.py；audit_1414 夹具绝对真路径 | adr_numbering 9 passed、module_uniqueness 5 passed、audit_1414 8 passed；ruff 绿；commit 53205e2ee | ✅ | WP3 批 |
| 3 | WP3 批（4 例）：path_traversal ×2 包 bind_runtime_context（#2156 P3 fail-closed 后命中目标分支，拒绝语义断言原样）；wrap_untrusted ×2 迁移 #2146/SEC-05 契约 + 缺 title 保形负例 | path_traversal 8 passed、web_crawler_untrusted+security_p0 23 passed；ruff 绿；commit 7088ef717 | ✅ | WP1a 批 |
| 4 | WP1a 批（4 文件）：categories.py 登记 40 工具（9 模块默认 + 名字覆盖细分，planning 有界面不动）；index.mjs 示例名单恢复 e.g., 标记 + ADR-0288 注释段去旗标字面量；pi_interactions 局部变量 command→pi_control（#535 扫描器假阳性）；annotations 断言按 ADR-0335 钉 ["object"] | rationalization 6 passed、tool_meta_contract 5 passed、annotations 4 passed、map_command_manifest 8 passed、pi 相邻 29 passed；ruff 绿；commit be659c3c5 | ✅ | WP1b 批 |
| 5 | WP1b 批：conformance 家族 required 豁免（_sibling_requires）；binding_unbacked 74→111 披露进位（+38/-0 逐名核实，10 族点名）；governance 4 例 descriptor 误标修正（publication×3 stats→report、continuation text→json），survey_samples 真冲突留棘轮 16≤17 | live_registry_audit 6 passed、governance 21 passed、publication 8 passed；ruff 绿；commit 61fb2b915 | ✅ | WP4 批 |
