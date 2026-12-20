# BASELINE — P4 出站防护残余收口 + 已合并 PR 到达主干守卫

- 基线：origin/master `d8cd41025`（2026-12-19，执行时实测头部一致，未前移）。
- worktree：`/home/kevin/projects/webgis/wt-20261219-p4`，分支 `zcode/p4-egress-residuals-merged-pr-guard-20261219-d8cd4102`。
- 环境：系统 Python externally-managed → 复用主仓库 venv（Python 3.12.15，duckduckgo-search 8.1.1 与 requirements.lock 一致）；定向测试以 `-o addopts=""` 关 coverage（pytest.ini addopts 默认带 --cov）。
- 开局三读：
  - master 日志：头部 `d8cd41025`（#2476 合并提交），其下 #2477/#2473/#2474/#2475/#2472/#2471 等均为并行波次合并。
  - open PR/issues：PR ×2（#2479 P1、#2478 feat/qa-open-api-batch2——均为并行波次，不碰其占用面）；issues 0。
  - 文档/代码：P3 PR_BODY + REVIEW + DECISIONS（R1–R6 原文与出站入口清单）、docs/reviews/trust-boundary-closeout-2026-12-19.md、app/core/network.py、app/core/ssrf_http.py、app/services/data_fabric/security.py、tests/unit/test_data_fabric_fake_ip.py、tests/security/、app/tools/web_crawler.py（DDGS）、app/tools/local_admin.py / local_stats.py（同步 httpx ×3）、scripts/ci_queue_triage.py + ci-queue-triage.yml + tests/test_ci_workflow_governance_contract.py + .env.example。
- 只读 subagent 梳理（2 个）：
  1. 同步/异步出站路径差异：httpx 0.29.0/httpcore 1.0.9 无 resolver 注入点；R1 具体位置 local_admin.py:267→270、:393→396、local_stats.py:295→296；sync httpx 其余调用点（health/offline_preflight/modelops remote_client）为 P6/观测域或登记豁免；requests 侧 mixin 语义与 validated_hostaddrs 原语可复用；httpcore sync/connection.py:107 原生支持 `sni_hostname` 扩展（亲验）。
  2. DDGS/fake-ip/公开主机/审计：DDGS 8.1.1 用 primp 客户端（Rust），构造面仅 proxy 字符串，目标主机 www.bing.com（生效）/duckduckgo.com/html.lite（禁用 backend）；仓库无 mihomo 配置文件，部署口径 198.18.0.0/15（docs audit + config.py + 夹具），kernel 只 /16（差集=R6）；双条件原件在 kernel `_public_source_fake_ip_allowed`；审计模式=模块 logger + 稳定码 + WARNING（app/main.py audit #1557 范本）；mihomo 上游实测（web_reader 核对 config.go）：fake-ip-range 无 IPv6 默认，文档示例 fake-ip-range6=`fdfe:dcba:9876::1/64`、tun inet6 默认同段 —— R6 记录的「fc00::/18」上游不成立。
