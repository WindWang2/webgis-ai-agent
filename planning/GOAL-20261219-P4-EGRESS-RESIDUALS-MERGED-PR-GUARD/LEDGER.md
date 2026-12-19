# LEDGER — P4 出站防护残余收口 + 已合并 PR 到达主干守卫

> worktree：`/home/kevin/projects/webgis/wt-20261219-p4` · 分支：`zcode/p4-egress-residuals-merged-pr-guard-20261219-d8cd4102` · 基线：origin/master `d8cd41025`
> 纪律：每轮单一改动 → 亲自验证 → 记账；不改共享 `.goal-loop-ledger.md`；关键验证跑两遍。

| 轮 | 改动 | 验证结果 | 通过 | 下一步 |
|---|---|---|---|---|
| 1 | WP6 守卫脚本 `scripts/check_merged_prs_on_master.py` + 测试（三合并形态/squash/短SHA/窗口/渲染）+ ci-queue-triage.yml 追加一步（push、只报告、摘要+失败退出码） | `pytest tests/test_check_merged_prs_on_master.py tests/test_ci_workflow_governance_contract.py -q` → 21 passed | ✅ | WP5 |
| 2 | WP5 fake-ip 段补齐：198.18.0.0/16→/15（部署口径）+ 新增 fdfe:dcba:9876::/64（mihomo 上游 config.go 实测：无默认值，文档示例/tun 默认）；pin 测试更新 + 12 例边界用例 | `pytest tests/unit/test_data_fabric_fake_ip.py tests/unit/test_shared_client_ssrf_pin.py -q` → 41 passed | ✅ | WP2 |
| 3 | WP2 受信私网目标出口：kernel `NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS`（主机名/CIDR，默认空）+ `_trusted_private_match`（元数据绝对否决）接入三道闸（SafeResolver/requests mixin/validate_url）+ 审计（`trusted-private-egress` WARNING）+ .env.example 登记 + 15 例测试（默认拒绝/命中放行+审计/白名单外仍拒/元数据否决/literal/正交性） | 首跑 4 failed（resolver 需 loop 内构造 ×1；元数据用例撞 .internal 主机名闸 ×3——闸本身正确）→ 修正测试后 15 passed | ✅ | WP1 |
| 4 | WP1 同步 httpx 连接期钉扎：`SSRFSafeSyncTransport`（validated_hostaddrs 唯一权威解析 + 请求 target 改写为已校验 IP + httpcore sni_hostname 扩展保留 TLS 身份 + 多地址失败降级）+ `safe_httpx_get` + local_admin×2/local_stats×1 接线 + test_local_stats_data patch 目标适配 + 17 例测试（伪 DNS 两次解析不同→拒绝；钉扎后第 3 次解析未被消费；failover；字面量；fake-ip 同口径） | 首跑 4 failed（测试桩捕获可变引用被 finally 恢复抹掉 ×3；resp.url 断言越界 ×1）→ 改快照捕获后 17 passed；`pytest tests/unit/test_sync_httpx_ssrf_pin.py tests/unit/test_local_stats_data.py -q` → 43 passed | ✅ | WP3 |
| 5 | WP3 公开主机扩展双条件钉住：`test_env_extension_dual_condition_both_sides_pinned`（四方向逐一：只主机→拦/只段→拦/同时→放/元数据主机永不豁免；扩展不改网段）+ .env.example 登记 DATA_FABRIC_PUBLIC_HOSTS 扩展口径 | `pytest tests/unit/test_data_fabric_fake_ip.py -q` → 26 passed | ✅ | WP4 |
| 6 | WP4 DDGS：`_ddg_search` 传 `proxy=HTTPS_PROXY or HTTP_PROXY`（primp 无 transport 注入点，代理=部署策略执行点）；network_dependency.web_search_ddgs 登记充实；`tests/unit/test_ddgs_transport_exemption.py` 6 例（安装版源码扫描 − 文档性 host ⊆ 登记清单 + 登记在场 + 代理三态） | 首跑 2 failed（扫描撞文档 URL：docs.python.org/www.google.com/user=docstring 示例，逐一核实位置后归入 DOC_ONLY_HOSTS；registry 变量名 network_dependencies()）→ 修正后 6 passed | ✅ | WP7 |
| 7 | WP7 回归复核：tests/security/ 22；上一波承接八套 83；pin/weather/local/egress/auth/triage/governance 187；config/15 夹具+mixin 回归+local_geodata 99 —— 合计 391 passed 全绿 | 四批定向命令逐批亲自运行 | ✅ | WP8 |
| 8 | WP8 安全评审记录 `docs/reviews/egress-residuals-merged-pr-guard-2026-12-19.md`（六残余处置表/守卫设计/残余风险/取证命令/改动面） | 落盘完成 | ✅ | 守卫试运行 |
| 9 | 守卫真实只读运行发现 #2470 被标「丢失」（其修复内容已由 #2471 移植到主干）→ 判定升级：`git cherry` patch-id 等价识别 → 新增 RESTORED 状态（告警级留痕、不计丢失、CI 不持续失败）+ `_is_patch_restored` + 测试 13 例 | 守卫测试 13 passed；真实运行：49 条 merged、**丢失 0 条**、#2470 标 🟡 已移植、exit=0（`git cherry origin/master 95084798…` → `-` 实证） | ✅ | planning/commit/review/PR |
| 10 | 独立 review 前自查加固：`_is_patch_restored` 的 `git cherry` 判定由 `any("-")` 收紧为 `all("-")`（head 血统混有任何 `+` 未达提交 → 不算已移植，宁可多报丢失不掩盖部分移植）；评估 extensions 累积疑点 → 实为单键同值幂等，无害不改 | 守卫测试 13 passed；真实运行复跑一致（丢失 0、exit 0） | ✅ | 等 review 返回 |
| 11 | 独立 review 返回（ACCEPT-AFTER-FIXES：P0×1/P1×1/P2×8）。P0-1（.gitignore 吞件）与 P1-1（any→all）第 10 轮已先行修复；本轮清偿：P2-8 assert→显式 raise、P2-3 follow_redirects=False 缺省、P2-7 zone 串统一、P1-1 配套补 4 个 `_is_patch_restored` 接线测试（全等价/部分移植/全+/空输出）；回填 REVIEW §二与 PR_BODY review 段 | `pytest tests/test_check_merged_prs_on_master.py tests/unit/test_sync_httpx_ssrf_pin.py tests/unit/test_trusted_private_targets.py -q` → 49 passed；ruff 0 | ✅ | 终验/rebase/push/PR |
