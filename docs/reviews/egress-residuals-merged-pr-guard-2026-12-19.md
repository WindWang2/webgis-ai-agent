# 出站防护残余收口安全评审记录（2026-12-19）

> 基线：master @ `d8cd41025` · 范围：上一波信任边界收口登记的六项残余（R1–R6）逐项处置 + 已合并 PR 是否真正到达主干的守卫（#2470 丢失事故）。
> 方法：逐残余对照 P3 评审记录原文处置；伪 DNS 序列（两次解析不同地址）测试；守卫三种合并形态固定夹具；DDGS 安装版源码扫描核对；mihomo 上游 config.go 实测核对。
> 关联：`planning/GOAL-20261219-P4-EGRESS-RESIDUALS-MERGED-PR-GUARD/DECISIONS.md`（逐项决策与依据）、`docs/reviews/trust-boundary-closeout-2026-12-19.md`（上一波，R1–R6 原文）。

## 一、六项残余的处置

| 残余 | 处置 | 关键改动 | 回归 |
|---|---|---|---|
| R1 sync httpx 预检后重绑定窗口（高德回退三处） | **修复** | `safe_httpx_get`（data_fabric/security.py）＝ validate_url 预检 + `validated_hostaddrs` 唯一权威解析 + `SSRFSafeSyncTransport` 连接期把请求 target 改写为已校验数值 IP（TLS 身份经 httpcore `sni_hostname` 扩展保留原主机名，Host 头天然保留）；local_admin ×2 / local_stats ×1 接线 | `tests/unit/test_sync_httpx_ssrf_pin.py` 17 例：伪 DNS 序列「预检公网→连接期 IMDS」拒绝；钉扎后第 3 次解析（IMDS）从未被消费；多地址失败降级；字面量 IP；fake-ip 豁免同口径（198.19.x 放行 / 非白名单仍拦） |
| R2 model_runtime 出站仅 egress 断言 | **维持 P6 域豁免**（本目标不碰 model_runtime/**） | 无改动（P6 占用面） | — |
| R3 DDGS 库内传输不经出站策略 | **登记豁免 + 经策略代理 + 清单锁** | primp 客户端无 transport 注入点（8.1.1 实测：构造面仅 `proxy` 字符串）——`_ddg_search` 传 `proxy=HTTPS_PROXY or HTTP_PROXY`（代理是部署方策略执行点）；目标主机登记 `network_dependency.web_search_ddgs` | `tests/unit/test_ddgs_transport_exemption.py` 6 例：安装版源码扫描 − 文档性 host ⊆ 登记清单（版本升级新增主机即红）；登记条目在场且 `enforced_by_egress_guard=False` 如实标注；代理接线三态 |
| R4 DATA_FABRIC_PUBLIC_HOSTS 环境扩展受双条件约束 | **测试钉住 + 文档口径** | 无产品改动（约束本身是刻意的） | `test_data_fabric_fake_ip.py::test_env_extension_dual_condition_both_sides_pinned`：四个方向逐一钉住（只白名单主机→拦、只 fake-ip 段→拦、同时成立→放、元数据主机名永不豁免）；扩展不改变豁免网段本身。口径写入 `.env.example` |
| R5 自托管私网端点连接期拒绝（fail-closed 登记） | **配置出口** | `NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS`（逗号分隔主机名/CIDR，默认空）：kernel `_trusted_private_match`（元数据绝对否决）接入三道闸（aiohttp SafeResolver / requests mixin / validate_url）；命中放行每次写审计（稳定码 `trusted-private-egress`，WARNING） | `tests/unit/test_trusted_private_targets.py` 15 例：默认空=三道闸全拒绝零审计（默认行为不变）；白名单命中放行+审计（host/net 两形态）；白名单外仍拒；元数据绝对否决（含网段覆盖 IMDS、字面量、IMDSv6）；连接期两闸同口径；literal-IP 门 |
| R6 fake-ip 段未含 mihomo IPv6 池与 198.19.0.0/16 | **补段（只补代理专用保留段）** | `_FAKE_IP_NETWORKS`：198.18.0.0/16 → **198.18.0.0/15**（RFC 2544 全段，部署实况口径：docs/data-v3 audit / config.py 构造期豁免 / config 夹具均为 /15）；新增 **fdfe:dcba:9876::/64**（mihomo fake-ip-range6：上游 config/config.go 无默认值，文档示例与 tun inet6 默认均为 `fdfe:dcba:9876::1/64`，2026-12-19 上游实测） | `test_data_fabric_fake_ip.py::test_fake_ip_segment_boundaries_r6` 12 例边界（/15 下/上界、198.19 两界、198.20/198.17 邻段不豁免、pool6 两界、相邻 ULA/一般 ULA/链路本地不豁免）；`test_shared_client_ssrf_pin.py` 网段 pin 同步更新 |

R6 备注：上一波评审记录写的「mihomo IPv6 池（fc00::/18 内子段）」经上游实测不成立——现行 mihomo（Alpha 分支 config.go）无 fc00::/18 默认值，IPv6 fake-ip 池唯一有据可查的值是文档示例/ tun 默认的 `fdfe:dcba:9876::/64`，按后者补段。

## 二、已合并 PR 到达主干的守卫（#2470 事故）

- **事故**：#2470（World Bank 边界 SSRF 修复）显示已合并，合并目标是 `feat/qa-open-api-scenes`，且发生在该分支合入 master（#2462）之后 —— 修复未落主干，23:55 由 #2471 移植。
- **守卫**：`scripts/check_merged_prs_on_master.py`——最近 N 天（默认 7）merged PR 逐一判定 head 是否 origin/master 祖先；不是祖先即告警；其中 base ≠ master 列「丢失」（base=master 且非祖先＝squash/rebase 常态，单列告警不计丢失）。输出含每条 PR 的 base 分支。**只报告**：丢失项退出码 1 并写 `GITHUB_STEP_SUMMARY`，不自动改写/关闭任何 PR。
- **接线**：`ci-queue-triage.yml` push 触发追加一步（checkout depth=1 后先 `git fetch origin master`；已丢失 PR 的 head 只活在功能分支上，脚本按 SHA 补取——GitHub allowAnySHA1InWant）。
- **三种合并形态判定**（`tests/test_check_merged_prs_on_master.py` 11 例，纯函数注入 is_ancestor，不触网）：
  1. 合并进主干（head 是祖先）→ 到达；
  2. 合并进功能分支且随后进入主干（head 经功能分支合并提交可到达）→ 到达；
  3. 合并进功能分支且未进入主干 → 丢失（#2470 形态）。
  另钉：squash（base=master 非祖先）只告警；短 SHA 拒绝判定（fail-closed）；窗口含边界；mergedAt 不可解析保守保留；摘要渲染含丢失/告警表。

## 三、残余风险（本波后）

- **R2 不变**：model_runtime 出站仍仅 egress 断言（P6 域豁免，本目标不碰）。
- **R5 部分收口**：受信私网出口已提供，但信任粒度是「主机名/CIDR」级——主机名条目信任的是该名字可解析到的任何私网地址（部署方应只列自己可控 DNS 的名字，`.env.example` 已注明）；元数据绝对否决不受影响。
- **DDGS 代理依赖部署**：未配置代理时 DDGS 仍直连目标（清单已锁死为公网搜索引擎面）；完全离线部署下该兜底能力 typed 失败（原有语义）。
- **safe_httpx_get 不出环境代理**：与 aiohttp 栈同款（直连）；显式代理-only 部署下高德回退会连接失败并落入既有 except 走离线回退（fail-closed，与代理侧 DNS 不可校验的既有政策一致）。

## 四、取证命令

```bash
# 六项残余 + 守卫
pytest tests/unit/test_sync_httpx_ssrf_pin.py tests/unit/test_trusted_private_targets.py \
  tests/unit/test_data_fabric_fake_ip.py tests/unit/test_shared_client_ssrf_pin.py \
  tests/unit/test_ddgs_transport_exemption.py tests/test_check_merged_prs_on_master.py -q
# 守卫只读运行（结果贴 PR body）
python scripts/check_merged_prs_on_master.py
# WP7 回归复核（逐文件结果见 PR body）
pytest tests/security/ -q
pytest tests/unit/test_python_exec_adversarial.py tests/unit/test_trust_boundary_authz.py \
  tests/unit/test_job_stale_heartbeat_fence.py tests/unit/test_project_exchange_session_owner.py \
  tests/unit/test_session_data_redis_p2_review_fixes.py tests/unit/workflow_runtime/test_v6_durable_journal_recovery.py \
  tests/unit/extensions_platform/test_worker_projection_v3.py tests/unit/test_worldbank_tools.py -q
pytest tests/unit/test_shared_client_ssrf_pin.py tests/unit/test_create_client_session_ssrf_pin.py \
  tests/unit/test_weather_tools.py tests/unit/test_local_stats_data.py tests/unit/test_egress_wiring_httpx.py \
  tests/test_ci_queue_triage.py tests/test_ci_workflow_governance_contract.py tests/test_api_auth_required.py -q
pytest tests/test_config_routes.py tests/unit/test_config_ssrf_validator.py \
  tests/unit/test_data_issue_regressions_20261105.py tests/unit/test_local_geodata_tools.py -q
# 治理契约
pytest tests/test_ci_workflow_governance_contract.py -q
# 静态
ruff check app/ tests/ scripts/ main.py manage.py
```

## 五、改动面（相对 d8cd41025）

`app/core/ssrf_http.py`（fake-ip 段补齐 + 受信私网目标出口 + SafeResolver 接入）、`app/services/data_fabric/security.py`（validated_hostaddrs 豁免参数 + mixin/validate_url 接入 + SSRFSafeSyncTransport + safe_httpx_get）、`app/tools/local_admin.py` / `app/tools/local_stats.py`（三调用点接线）、`app/tools/web_crawler.py`（DDGS 代理接线）、`app/core/network_dependency.py`（DDGS 豁免登记充实）、`.env.example`（两个新键登记）、`.github/workflows/ci-queue-triage.yml`（仅追加一步）、`scripts/check_merged_prs_on_master.py`（新）、`tests/**`（五个新测试文件 + 三个既有文件适配/钉住）、`docs/reviews/egress-residuals-merged-pr-guard-2026-12-19.md`（本记录）。
