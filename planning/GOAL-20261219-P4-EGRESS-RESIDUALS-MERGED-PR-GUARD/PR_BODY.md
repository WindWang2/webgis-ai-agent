# PR: fix(p4-egress-residuals): 出站防护残余收口（同步客户端重绑定、受信私网目标配置出口、公开主机扩展、DDGS 传输、fake-ip 网段）+ 已合并 PR 到达主干的守卫

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P4｜基础完善（安全）：出站防护残余收口 + 已合并 PR 是否真正到达主干的守卫」——把上一波信任边界收口（`planning/GOAL-20261219-P3-TRUST-BOUNDARY-CLOSEOUT/`）登记为「接受风险 / 留后续」的六项残余（R1–R6）逐项处理，并加一道守卫防止已合并修复再次丢失（#2470 事故）。
- Baseline：`origin/master @ d8cd41025`（2026-12-19，执行时实测头部一致，无漂移）。
- Dedup：执行期 open PR #2479（P1 门禁收尾）/ #2478（feat/qa-open-api-batch2）——均为并行波次，文件面零交集（见 `planning/GOAL-20261219-P4-EGRESS-RESIDUALS-MERGED-PR-GUARD/DEDUP_MATRIX.md` 逐文件对照）；R2（model_runtime 出站）维持 P6 域豁免不动。

## 六项残余的处置表（验收项）

| 残余 | 处置 | 关键改动 | 回归 |
|---|---|---|---|
| R1 sync httpx 预检后重绑定窗口（高德回退 ×3） | 修复 | `SSRFSafeSyncTransport` + `safe_httpx_get`：validated_hostaddrs 唯一权威解析 → 请求 target 改写为已校验数值 IP → httpcore `sni_hostname` 扩展保留 TLS 身份 → 多地址失败降级；local_admin.py ×2 / local_stats.py ×1 接线 | `tests/unit/test_sync_httpx_ssrf_pin.py` 17 例 |
| R2 model_runtime 出站仅 egress 断言 | 维持 P6 域豁免 | 无改动 | — |
| R3 DDGS 库内传输 | 经策略 + 登记豁免 + 清单锁 | `_ddg_search` 传 `proxy=HTTPS_PROXY or HTTP_PROXY`（primp 无 transport 注入点，代理=部署策略执行点）；`network_dependency.web_search_ddgs` 登记充实 | `tests/unit/test_ddgs_transport_exemption.py` 6 例（安装版源码扫描，清单不扩大） |
| R4 DATA_FABRIC_PUBLIC_HOSTS 双条件 | 测试钉住 + 文档口径 | 无产品改动（刻意约束） | `test_data_fabric_fake_ip.py::test_env_extension_dual_condition_both_sides_pinned`（四方向：只主机→拦/只段→拦/同时→放/元数据主机永不豁免）+ `.env.example` 口径 |
| R5 自托管私网端点连接期拒绝 | 配置出口 | `NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS`（主机名/CIDR，默认空）接入三道闸（SafeResolver / requests mixin / validate_url）+ 元数据绝对否决 + `trusted-private-egress` 审计 | `tests/unit/test_trusted_private_targets.py` 15 例 |
| R6 fake-ip 段未含 mihomo IPv6 池与 198.19.0.0/16 | 补段（只补代理专用保留段） | 198.18.0.0/16→**198.18.0.0/15**（部署实况口径）；新增 **fdfe:dcba:9876::/64**（mihomo 上游 config.go 实测：无默认值，文档示例/tun inet6 默认同段） | 12 例边界用例 + pin 测试更新 |

## 根因与证据（Problem Evidence）

1. R1：`app/tools/local_admin.py:267→270`、`:393→396`、`app/tools/local_stats.py:295→296` —— `validate_url` 预检（内部 `socket.getaddrinfo` 校验一次）后裸 `httpx.get`，httpcore 连接期再次解析，两次答案可不同（validate_url 自身文档 `security.py:139-142` 承认该窗口）。
2. R5：共享 client 钉扎（上一波 P3 收口）后，`NOMINATIM_URL`/`OVERPASS_API_URL` 指向 RFC1918 的自托管部署从「可用」变连接期拒绝 —— 登记于 P3 评审记录 §三 R5，配置出口留后续。
3. R6：kernel `_FAKE_IP_NETWORKS` 只有 `198.18.0.0/16`，而部署口径三处（docs/data-v3 audit、`app/core/config.py:746-757` 构造期豁免、config 夹具）均为 `/15`；mihomo IPv6 池未覆盖。
4. 守卫：#2470（World Bank 边界 SSRF 修复）2026-12-18 15:37 合并到 `feat/qa-open-api-scenes`，晚于该分支合入主干（#2462，15:33）——修复未落主干，23:55 靠 #2471 人工移植。GitHub「已合并」状态与「到达主干」不是一回事，无机器判定。

## 改动清单（Architecture & Files）

关键契约：
- **同步钉扎单点**：`SSRFSafeSyncTransport`（`_SafeConnectionMixin` 的 httpx 对应物）——每次 `handle_request` 前用 `validated_hostaddrs`（同一道门，fake_ip_exempt 同口径）解析校验一次，`url.copy_with(host=已校验IP)` 改写连接 target；httpcore 连数值地址无 DNS；TLS SNI/证书校验经 `sni_hostname` 扩展保留原主机名；Host 头在 Request 构造期生成不受改写影响；`Response.url` 委托 `request.url`（finally 恢复）调用方视角不变；多地址逐个尝试（ConnectError/ConnectTimeout 降级，与 requests 侧同语义）；字面量 IP 不改写（门已过）。
- **受信私网出口**：kernel 原语 `_trusted_private_match`（元数据绝对否决内置：任何白名单条目放不过 IMDS，与 fake-ip 豁免同款底线）+ `_audit_trusted_private_allow`（每次放行 `[trusted-private-egress] host= ip= entry= gate=` WARNING 审计）接入三道闸同一原语；默认空 = 语义与现状逐字节一致。
- **fake-ip 段单一实现**：kernel `_FAKE_IP_NETWORKS` 三段（198.18.0.0/15、2001:2::/48、fdfe:dcba:9876::/64），services 层再导出面不变；pin 测试精确集合。
- **守卫判定**：祖先→到达；非祖先+base=master→告警（squash 常态）；非祖先+base≠master→**丢失**（退出码 1 + GITHUB_STEP_SUMMARY）；丢失项若 `git cherry` patch-id 等价在主干→**已移植**（告警级留痕、不计丢失——#2470→#2471 形态不令 CI 持续失败）。**只报告**：不改写/关闭任何 PR。

新增：
- `scripts/check_merged_prs_on_master.py`（守卫，判定核心纯函数注入式）
- `tests/test_check_merged_prs_on_master.py`（13 例：三合并形态/squash/短SHA fail-closed/窗口含边界/mergedAt 不可解析保守保留/restored/渲染）
- `tests/unit/test_sync_httpx_ssrf_pin.py`（17 例：伪 DNS 两次解析不同→拒绝、钉扎后第 3 次解析未被消费、failover、字面量、fake-ip 同口径、主机名门先于解析）
- `tests/unit/test_trusted_private_targets.py`（15 例：验收三测试/元数据绝对否决 ×4/连接期两闸/literal/正交性）
- `tests/unit/test_ddgs_transport_exemption.py`（6 例：清单锁/登记完备/代理三态）
- `docs/reviews/egress-residuals-merged-pr-guard-2026-12-19.md`（安全评审记录）
- `planning/GOAL-20261219-P4-EGRESS-RESIDUALS-MERGED-PR-GUARD/`（BASELINE/PLAN/DECISIONS/DEDUP_MATRIX/LEDGER/REVIEW/PR_BODY）

修改：
- `app/core/ssrf_http.py`（fake-ip 段补齐 + 受信私网出口 + SafeResolver 接入）
- `app/services/data_fabric/security.py`（validated_hostaddrs `fake_ip_exempt` 参数〔默认 False，既有调用方零变化〕+ mixin/validate_url 接入 + transport + safe_httpx_get）
- `app/tools/local_admin.py` / `app/tools/local_stats.py`（3 处调用点换 `safe_httpx_get`，拒绝仍落入既有 except 走离线回退）
- `app/tools/web_crawler.py`（DDGS proxy 接线，一处）
- `app/core/network_dependency.py`（web_search_ddgs 登记充实，一处）
- `.env.example`（两个新键登记 + DATA_FABRIC_PUBLIC_HOSTS 口径注释）
- `.github/workflows/ci-queue-triage.yml`（**仅追加一步**：push 门控、只报告、摘要+失败退出码、先 `git fetch origin master` 补全历史）
- `tests/unit/test_data_fabric_fake_ip.py`（边界 + WP3 钉住）、`tests/unit/test_shared_client_ssrf_pin.py`（段 pin 更新）、`tests/unit/test_local_stats_data.py`（patch 目标 `httpx.get`→`safe_httpx_get` 接缝适配）

## 守卫对当前仓库的只读运行结果（验收项）

```
$ python scripts/check_merged_prs_on_master.py   # exit=0
已合并 PR 到达主干守卫：最近 7 天 merged 49 条，丢失 0 条
  #2477 ✅ 到达主干（base=master）
  …（共 48 条 ✅ 到达主干）
  #2470 🟡 已移植 — head 未直接进入主干（合并目标是功能分支 feat/qa-open-api-scenes），
      但等价补丁已在主干 —— 疑似移植恢复（#2471 形态），请人工确认移植完整性
      head=950847981126 base=feat/qa-open-api-scenes branch=fix/worldbank-boundaries-ssrf
```

#2470 即守卫要抓的事故本尊：其 head（95084798）确实从未成为 origin/master 祖先（`git merge-base --is-ancestor` 实测），修复内容经 #2471 以等价补丁（`git cherry` patch-id 实测 `-` 前缀）到达主干——判定为「已移植」告警级留痕，不计丢失，7 天窗口后自然淡出。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/test_sync_httpx_ssrf_pin.py -q` → **17 passed**
- `pytest tests/unit/test_trusted_private_targets.py -q` → **15 passed**
- `pytest tests/unit/test_data_fabric_fake_ip.py -q` → **26 passed**；`pytest tests/unit/test_shared_client_ssrf_pin.py -q` → **15 passed**（pin 更新后）
- `pytest tests/unit/test_ddgs_transport_exemption.py -q` → **6 passed**
- `pytest tests/test_check_merged_prs_on_master.py tests/test_ci_workflow_governance_contract.py -q` → **13+10 passed**；ci-queue-triage.yml YAML 可解析（治理契约 yaml.safe_load 全文件）
- WP7 回归复核：`pytest tests/security/ -q` → **22 passed**；上一波承接八套（python_exec_adversarial / trust_boundary_authz / job_stale_heartbeat_fence / project_exchange_session_owner / session_data_redis_p2 / v6_durable_journal_recovery / worker_projection_v3 / worldbank_tools）→ **83 passed**；pin/create_client_session/weather/local_stats/egress_wiring/ci_queue_triage/governance/auth_required 八套 → **187 passed**；config_routes/config_ssrf_validator/data_issue_regressions_20261105/local_geodata → **99 passed**
- `pytest tests/test_api_auth_required.py -q` → 通过（含于上批 187）
- `ruff check app/ tests/ scripts/ main.py manage.py` → 退出码 **0**（All checks passed）
- 守卫只读运行 → exit 0、丢失 0（结果见上节）
- 关键 Oracle 验证连续两遍一致：新六套 93 passed ×2；security+auth+governance 74 ×2；weather/worldbank/local_stats 80 ×2
- 纪律：本地串行、单文件/小批量定向命令、`-o addopts=""` 关 coverage、不构建前端、不等线上 CI。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（非实现者，对照 diff 逐项核查同步钉扎闭环 / 白名单语义 / fake-ip 影响面 / DDGS / 守卫判定 / 文件归属 / 测试质量七个维度）；结论：**ACCEPT-AFTER-FIXES**（「核心安全工程（WP1 钉扎闭环、WP2 默认零行为 + 元数据绝对否决、WP5 影响面受控、WP4 接线与登记）经对抗核查成立」）
- 计数：P0 ×1 / P1 ×1 / P2 ×8
- 逐条清偿：
  - P0-1 守卫脚本被 `.gitignore` 的 `/scripts/*` 白名单制吞掉未入库（工作流与测试在干净检出必失败）→ 已修：`!/scripts/check_merged_prs_on_master.py` 负条目（带事故注释，#12-17 ci_queue_triage 同型事故预防）+ 脚本入库；reviewer 检查的是首 commit 态，实现者在 review 返回前已自查发现（LEDGER 第 10 轮）。
  - P1-1 RESTORED 判定 `any()` 语义（部分移植被误标已移植、失败信号被抑制）→ 已修：`git cherry` 判定收紧为 `all("-")`（血统混有任何 `+` 未达提交不算已移植，保守方向宁可多报丢失）；补 4 个 `_is_patch_restored` 接线层测试（全等价/部分移植/全+/空输出）→ 守卫测试 17 passed。
  - P2-8 `assert` 在 `python -O` 失效 → 显式 `raise RuntimeError`。
  - P2-3 redirect 逐跳 egress 不对称 → `safe_httpx_get` 显式 `follow_redirects=False` 缺省。
  - P2-7 zone 后缀一致性 → `_trusted_private_match` 统一去 zone 串。
  - P2-1（受信出口未贯通 validated_hostaddrs 消费面）/ P2-2（直连丢环境代理，已披露）/ P2-4（在途功能分支瞬态误报）/ P2-5（基础设施失败语义）/ P2-6（DOC_ONLY_HOSTS 盲点）→ 登记为评审记录/REVIEW.md 跟进项（均 fail-closed 方向，不阻塞）。
- 未清偿项：无 P0/P1 残留。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：默认行为逐字节不变——受信白名单默认空（三道闸默认拒绝路径与改前一致，15 例含「默认=零行为变化+零审计」直接断言）；`validated_hostaddrs` 新参数默认 False；`safe_httpx_get` 只替换三处高德回退调用点（拒绝路径仍落既有 except）；fake-ip 段扩宽只作用于「白名单公开源 ∧ fake-ip 段」双条件内（边界用例钉住其他私网照旧拒绝）；守卫 CI 步骤只报告。
- 回滚开关：受信白名单留空即等价关闭（部署级）；代码级 revert 单 commit 即回滚（transport/守卫/段扩宽全部单 commit 内）。
- 残余风险（评审记录 §三如实披露）：R2 不变（P6 域）；受信出口主机名条目信任该名字可解析到的任何私网地址（.env.example 注明只列可控 DNS 名字）；DDGS 未配置代理时仍直连（清单已锁死公网搜索引擎面）；`safe_httpx_get` 直连不出环境代理（显式代理-only 部署下高德回退连接失败走离线回退，fail-closed）。

## Out of Scope

- 不碰 P1 派生文件/requirements.lock/production.yml/contract.yml/基线文件/CHANGELOG.md；不碰 P2 残余用例及产品修复面；不碰 P3/P5/P6/P7 占用面（R2 model_runtime 出站强制化归 P6）。
- 不合并 PR，不等待线上 CI；守卫不自动改写/关闭任何 PR。
- PUBLIC_MUTATING_ALLOWLIST 零新增；不放宽任何鉴权/所有权/出站/沙箱约束。
