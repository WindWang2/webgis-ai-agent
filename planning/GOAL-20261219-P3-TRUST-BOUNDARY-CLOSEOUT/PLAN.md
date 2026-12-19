# PLAN — P3 信任边界收口（2026-12-19）

目标文本 WP1-WP7 → 实际执行（启动时 #2469/#2470 已合并，按预案切换复跑+补测）：

- WP1 复跑：#2469 七组测试在新头部 76 passed（与 worldbank 合跑）→ 九条约束成立。
- WP2 补测：#2470 六类地址类补 7 例（RFC1918×3 / IPv4-mapped×2 / 伪 DNS / 重定向跳）。
- WP3 矩阵：tests/security/test_owner_isolation_matrix.py——路由表自动枚举 121 条 12 月域
  带资源端点、120 条标注（+1 条注记移出）、漂移守卫、接线比对、allowlist 15 条钉扎、
  六组三主体运行时（真实 require_owned_session/require_owned_publication/creator 谓词）。
- WP4 收口：kernel fake-ip 豁免下沉 + 共享 client/create_client_session SafeResolver 钉扎、
  weather 瓦片 URL 门、高德回退三处 validate_url+UA、DECISIONS.md 清单（收口 4 / 已统一 6 /
  豁免 6）、伪 IP/伪 DNS 测试 16 例。
- WP5 对抗：notebook 上限/穿越惰性、to_workflow 推导不执行、bundle webhook 凭证剥离（10 例）。
- WP6 竞态：清扫↔心跳窗口、续约失权取消在飞任务、孤儿复位跳过活租约（3 例）。
- WP7 记录：docs/reviews/trust-boundary-closeout-2026-12-19.md。
