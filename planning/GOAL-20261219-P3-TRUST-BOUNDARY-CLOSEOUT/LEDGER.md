# LEDGER — P3 信任边界收口（goal-loop 记账）

基线实际头部 `fe917e044`；#2469/#2470 启动前已合并 → 复跑+补测模式（预案见目标文本）。

| 轮 | 改动 | 验证 | 判定 | 下一步 |
|---|---|---|---|---|
| 1 | 开局三读：fetch + `gh pr view`（发现 #2469 MERGED @e0d31b899、#2470 经 #2471 cherry-pick 1feba2522 到 master）；建 worktree wt-20261219-p3；复跑 #2469 七组 + worldbank 测试 | 76 passed in 163s（七组全绿 = 九条约束在新头部成立的直接背书） | ✅ | WP2 补测 |
| 2 | WP2：test_worldbank_tools.py 追加 7 例——RFC1918×3、IPv4-mapped×2（字面量，不触 client）、伪 DNS 预检（monkeypatch _resolve_all）、重定向跳连接期拦截（create_client_session SafeResolver，伪 DNS DefaultResolver.resolve） | 21 passed in 82s（14 存量 + 7 新增） | ✅ | WP4 |
| 3 | WP4a：fake-ip 豁免原件（_FAKE_IP_NETWORKS/_PUBLIC_DATA_HOSTS_BUILTIN/_public_data_hosts/_host_in_public_data/_public_source_fake_ip_allowed）security.py → kernel ssrf_http.py 平移（face 再导出）；SafeResolver 增 fake_ip_exempt；get_shared_client 与 create_client_session 挂 ssrf_safe_tcp_connector(fake_ip_exempt=True)；新增 tests/unit/test_shared_client_ssrf_pin.py 16 例 | 首轮 4 failed（测试伪 DNS 把 answer.host 填成主机名的笔误）→ 修正后 16 passed；egress wiring 既有 20 passed 兼容（本地服务器用例在 allowlist 模式 egress 先拒/unrestricted 连接层失败，语义不变） | ✅ | WP4b |
| 4 | WP4b：weather_tools._fetch_png 加 validate_url 预检门；test_weather_tools.py 增 7 例 | 33 passed | ✅ | WP4c |
| 5 | WP4c：local_admin.py×2 + local_stats.py 裸 httpx.get 过 validate_url + 统一 UA；适配 test_poi_online_fallback_preserves_string_bbox（fake_get 收 headers + 伪 DNS 公网答案 93.184.216.34——首用 203.0.113.10 是 TEST-NET-3 被 _is_blocked_ip 拒，改真 global） | test_local_stats_data 26 passed；test_r1/audit4 相邻回归 43 passed | ✅（P2 红榜未认领该用例，核对 planning/GOAL-20261215-P2-SHARD-REDLIST-FINAL 只列 test_local_stats_tools_registered） | WP4d/WP3 |
| 6 | WP4d：DECISIONS.md 出站入口清单（A 收口 4 项 / B 已统一 6 组 / C 豁免登记 6 项 / D 锁定测试）；BASELINE.md 落盘 | 落盘完成 | ✅ | WP3 |
| 7 | WP3 Tier A：路由表自动枚举 12 月域 121 条带资源端点（20 模块 × 模块内全部 *router）；MATRIX 120 条标注 + 漂移守卫（漏标/陈旧即红）+ 标注↔真实接线比对 + PUBLIC_MUTATING_ALLOWLIST 15 条精确钉扎 | 首轮：1 陈旧条目（series submit 无资源段，移出并注记）；allowlist pin 漏 5 条（补全 15）；7 条 body token 猜错（按 AST 实取调用名修正；新增 session_body 守卫类）→ coverage/wiring/allowlist 3 条全绿 | ✅ | Tier B |
| 8 | WP3 Tier B：六组三主体运行时（python cancel/workspace、publication 404/403/200、ramp 模板归属域、series creator 谓词、yearbook durable 二元组、budget 写谓词含 W1-low） | 9 轮迭代修 harness（真实 get_current_user_optional 拒伪 JWT→改 dependency_overrides+holder；内存 sqlite threadpool 每线程独立连接→tmp_path 文件库；_owns 存 sha256 摘要；PENDING→READY→claim 转移链；ramp 真实语义=token 在场才见 token 域）→ 9 passed | ✅ | WP5 |
| 9 | WP5：tests/security/test_sandbox_import_boundaries.py 10 例——notebook 三上限+四形状拒绝、metadata 路径穿越惰性（草稿只含 kind/code、零落盘）、to_workflow 纯 AST 推导不执行（canary 哨兵）、bundle webhook 段纯元数据 + pydantic 剥离走私凭证 | 2 轮修 API 形状（build_steps 返回四元组、step 是 dict 用 args_template/input_bindings；BundleWorkflowEntry 用 key 字段）→ 10 passed | ✅ | WP6 |
| 10 | WP6：tests/security/test_job_lease_race_windows.py 3 例——清扫 SELECT↔UPDATE 窗口内心跳复活（围栏 UPDATE 匹配 0 行，201 stale/202 running）、续约失权取消在飞节点任务（Driver 真代码+假件注入，节点不写成功态）、孤儿复位跳过活租约（活 worker 节点不进清单、他人活持 run 租约整实例跳过） | 4 轮修（转移链 PENDING→READY→claim、ACTIVE_STATUSES 来源、驱动类名 Driver、伪心跳改 async 条件 UPDATE 同语义）→ 3 passed | ✅ | WP7 |
| 11 | WP7：docs/reviews/trust-boundary-closeout-2026-12-19.md（发现/修复 F1-F5、矩阵结论、残余 R1-R4、取证命令、改动面） | 落盘完成 | ✅ | 验收 |
| 12 | 验收：ruff（首轮 7 错——6 条自己文件的 F401 --fix、1 条 #2469 合并遗留的 DTZ001 按仓库 noqa 约定加注释）→ exit 0；tests/test_api_auth_required.py 42 passed；refresh_derived_artifacts --check 6 项漂移经 stash 对照=纯净 master 完全相同（既有漂移，归属 P1 #2472）；tests/security 22 passed | 全部达标 | ✅ | 独立 review |
| 13 | 独立对抗 review 返回：P0×0 / P1×2 / P2×9，ACCEPT-AFTER-FIXES | reviewer 实测 Tier A 3 + pin/竞态/沙箱 29 例全绿；budget W1-low 非越权结论成立 | ✅ | 清偿 |
| 14 | P1-1 清偿（safe_fsspec_http_client 传 fake_ip_exempt=True）；P1-2 登记接受风险 R5（fail-closed 不放宽）；P2-1 计数 121/120→125/125 实测修正、P2-2 stub 披露入评审记录、P2-8 弱断言改精确 403；其余 P2 登记 §五跟进（P2-5 豁免扩宽不采纳——违背不放宽纪律） | security+fabric+pin 套件 146 passed；ruff exit 0；publication 403 断言单测通过 | ✅ | push/PR |
| 15 | amend 提交 2bf632378（23 文件，越界检查通过）→ push → PR #2475 创建（未合并、未等 CI）；LEDGER 完结 | git diff --check 通过；全部验收项达标 | ✅ 完结 | — |
