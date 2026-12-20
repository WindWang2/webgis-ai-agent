# DECISIONS — P4 出站防护残余收口（逐项决策与依据）

## A. R1 同步 httpx：为什么用 transport + URL 改写 + `sni_hostname`，而不是 getaddrinfo 钉扎

- httpx 0.29.0 / httpcore 1.0.9 没有 aiohttp 式 resolver 注入点（DNS 在 httpcore 连接内部 `socket.getaddrinfo`）。
- 备选 1：thread-local 作用域内 patch `socket.getaddrinfo`（进程级全局可见，其他线程共享 patch 点，需 host 精确匹配限定）。
- 备选 2（采纳）：`SSRFSafeSyncTransport(httpx.HTTPTransport)` 在每次 `handle_request` 前用 `validated_hostaddrs`（同一道门）解析校验一次，把请求 target 改写为已校验数值 IP（`url.copy_with(host=ip)`）—— httpcore 连的是数值地址（无 DNS），零全局突变；TLS 身份经 httpcore 1.0 原生 `sni_hostname` 扩展保留原主机名（sync/connection.py:107 实测）；Host 头在 Request 构造期生成不受改写影响；`Response.url` 委托 `request.url`，finally 恢复后调用方视角不变。
- 字面量 IP URL 不改写（无 DNS 可重绑），门在 `validated_hostaddrs` 已过。
- 解析次数语义：`safe_httpx_get` = validate_url（含解析，门 1）+ validated_hostaddrs（唯一权威解析，门 2）——两次都在同一道门内；连接期不再解析，伪 DNS「预检公网→连接期 IMDS」序列在门 2 被拒（测试钉住）。
- `trust_env`：自定义 transport 替换整个默认链（env 代理不再生效）——与 aiohttp 栈（trust_env 默认 False）同款直连语义；代理侧 DNS 无法由应用校验（SSRFSafeHTTPAdapter 拒 proxy 同政策）。显式代理-only 部署下高德回退连接失败落入既有 except 走离线回退（fail-closed，评审记录 §三披露）。

## B. R2：不动

model_runtime 出站强制化归 P6（占用面重叠），本目标只维持豁免登记原文。

## C. R3 DDGS：proxy 接线 + 豁免登记 + 清单锁（两条腿都走）

- 8.1.1 实测：primp 客户端（Rust 扩展）无 transport/client/resolver 注入点；构造面仅 `proxy` 字符串（`DDGS_PROXY` env 会覆盖参数，不用）。
- 「经策略」腿：`proxy = settings.HTTPS_PROXY or settings.HTTP_PROXY or None` —— 配置了部署代理时流量走代理（部署方策略执行点）；未配置直连（行为不变）。
- 「豁免」腿：目标主机登记 `network_dependency.web_search_ddgs`（既有条目充实：主机清单 + 收口说明）；`tests/unit/test_ddgs_transport_exemption.py` 扫描安装版源码 http(s) host，`found − DOC_ONLY_HOSTS ⊆ REGISTERED_DDGS_HOSTS` —— 版本升级新增主机即红，扩集合必须人工复核。
- DOC_ONLY_HOSTS 逐条核实：`docs.python.org`（__init__.py:16 注释链接）、`www.google.com`（duckduckgo_search.py:245,322 广告链接改写对的左侧值，库不向其发请求）、`user`（:49 proxy 参数 docstring 示例 user:pass@example.com）。

## D. R4：不动产品，测试钉住 + 文档口径

双条件是刻意设计（防白名单滥用于内网指针）。四方向钉住 + `.env.example` 写明「只满足其一时不放行」。

## E. R5 受信私网出口：接入点与安全属性

- 配置键 `NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS`（与 egress 家族同名）；条目 = 主机名（精确匹配，不展开子域）或 CIDR；默认空 = 语义与现状逐字节一致。
- 接入三道闸同一原语 `_trusted_private_match`：aiohttp SafeResolver `_blocked_here` / requests mixin `_blocked_here` / validate_url（http/https 与 s3/minio/gs 两分支、literal 与解析两形态）。
- 元数据绝对否决在 `_trusted_private_match` 内部：即使部署方把 169.254.0.0/16 列入白名单，IMDS 也放不过（与 fake-ip 豁免同款底线）。
- 审计：每次放行 `logger.warning("[trusted-private-egress] ... host= ip= entry= gate=")`（模块 logger app.core.ssrf_http；app/main.py audit #1557「大声留痕不阻断」纪律；JsonFormatter 拒绝词表不含这些键名）。
- allow_private 模式无需特判：该模式 blocked 谓词只剩元数据，`_trusted_private_match` 对元数据恒 None → 语义不变。
- 主机名条目信任该名字可解析到的任何私网地址 —— `.env.example` 注明「只应用于部署方可控 DNS 的名字」。

## F. R6 fake-ip 段：/15 + mihomo pool6

- 198.18.0.0/16 → **198.18.0.0/15**：部署实况三处口径均为 /15（docs/data-v3/audit/00-audit-index.md「本机 VPN fake-IP DNS 解析到 198.18.0.0/15」、app/core/config.py 构造期豁免注释、tests/test_config_routes.py 与 test_config_ssrf_validator.py 夹具）——R6 差集正是 198.19.0.0/16。RFC 2544 benchmarking 保留段（198.18.0.0/15）本身不可公网路由，属代理专用段，不构成对其他私网的放宽。
- IPv6 池：mihomo 上游 config/config.go（2026-12-19 Alpha 分支 web_reader 实测）`FakeIPRange6` 无默认值；文档示例 `fake-ip-range6: fdfe:dcba:9876::1/64`、tun 默认 `Inet6Address: fdfe:dcba:9876::1/126` 同段。上一波评审记录的「fc00::/18 内子段」上游无此默认，不采纳。补 `fdfe:dcba:9876::/64`（ULA fd00::/8 内的 mihomo 专用段；一般 ULA/其他 fd 子段不豁免，边界用例钉住）。
- pin 测试（test_shared_client_ssrf_pin.py::test_fake_ip_networks_are_not_global_ranges）同步更新为三段精确集合。

## G. WP6 守卫：判定口径与 RESTORED 分层

- 判定：head 是否 origin/master 祖先（`git merge-base --is-ancestor`）；head 对象本地缺失按 SHA 补取（checkout depth=1 后工作流先 `git fetch origin master`；已删分支的 head 由 GitHub allowAnySHA1InWant 支持按对象补取）。
- 分类：祖先→on_master；非祖先且 base=master→warning（squash/rebase 常态）；非祖先且 base≠master→**丢失**；丢失项若 `git cherry` patch-id 等价在主干→**restored**（告警级留痕、不计丢失——#2470→#2471 移植恢复的历史事故不令 CI 持续失败，但人工确认移植完整性留痕）。
- RESTORED 是执行第 9 轮时基于真实运行结果的修正：首版判定把 #2470 标为丢失（正确但不可行动——内容已恢复），`git cherry origin/master 95084798…` 输出 `-` 实证等价补丁检测可行后加入。`is_patch_restored` 注入式设计：不注入时保持丢失（fail-closed）。
- 只报告纪律：不改写/关闭任何 PR；丢失 → 退出码 1 + GITHUB_STEP_SUMMARY 清单。
- ci-queue-triage.yml 仅追加一步（push 门控、GH_TOKEN 环境注入、`set -euo pipefail`）。
