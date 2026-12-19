# PR: fix(p3-trust-boundary-closeout): 信任边界收口——12 月新增端点跨用户访问矩阵 + 出站请求 SSRF 收口 + 沙箱与作业边界加固（承接 #2469 / #2470）

## 来源（issue / 文档债 / 任务书）

- 目标来源：goal 任务书「P3｜基础完善（安全）：信任边界收口」（承接开放 PR #2469 信任边界、#2470 边界 URL 的 SSRF；12 月新增端点跨用户访问矩阵、出站请求 SSRF 收口、沙箱与作业边界加固、安全评审记录）。
- Baseline：`origin/master @ fe917e044`（2026-12-19，执行时实测）。与任务书快照 `99d13429` 比对：已前移两个提交——#2469 于 `e0d31b899` 合入 master，#2470 经 #2471（`1feba2522` cherry-pick）恢复到 master。按任务书预案切换为「复跑 + 补测」模式：不推送两个安全 PR 的分支、不合并。
- Dedup：开放 PR 仅 #2473（P4 e2e）/ #2472（P1 流水线+派生文件），无文件交集。兄弟目标边界：P1 占派生文件（本 PR 不碰；6 项派生漂移经 stash 对照证实为 master 既有，归属 P1 #2472）；P5 占 data_fabric 路由/适配器（本 PR 只动 `security.py` 的 fake-ip 原件平移，face 再导出不变）；P6 占 model_runtime（本 PR 只在 DECISIONS.md §C 登记豁免）。

## 根因与证据（Problem Evidence）

1. `app/core/network.py` `get_shared_client`（改前 :287）：统一共享 client 挂裸 `TCPConnector`——#2462 五个 12 月公开 API 工具（OSRM / route_with_poi / weather / gbif / worldbank）全部经 `tracked_provider_get`→`get_shared_client`，预检不经过 `validate_url`，unrestricted 模式下连接期没有任何私网拒绝：DNS 重绑定到 IMDS 的窗口敞开（对比：`create_client_session` 自 #2387 起挂 SafeResolver，两条 aiohttp 出站栈防线不一致）。
2. `app/tools/weather_tools.py` `_fetch_png`（改前 :398）：雷达瓦片 URL 的 host 取自 RainViewer 元数据应答 `meta["host"]`（服务端可控），直接 `session.get`，无 URL 门。
3. `app/tools/local_admin.py:262,380`、`app/tools/local_stats.py:291`（改前）：高德在线回退三处裸 `httpx.get`——无 UA、无私网门、无解析检查（仅 `assert_egress_allowed`）。
4. `app/services/data_fabric/security.py`（改前 :63-137）：fake-ip 豁免原件（白名单公开数据源主机 + fake-ip 段）只在预检门与 requests 侧连接 mixin 生效，aiohttp 侧 SafeResolver 无豁免——给共享 client 挂钉扎会误伤 fake-ip 代理部署。
5. 跨用户访问零散覆盖：12 月各波新增约 121 条带资源标识端点（python_exec、会话导出导入、评估证据、色带模板、图集市场、工作流调度/Hook/通知/模板、年鉴、发布回滚、场景夹具），没有统一矩阵；`tests/test_api_auth_required.py` 只静态扫描 mutating 路由的 Depends。

## 改动清单（Architecture & Files）

关键契约：
- **kernel 单一实现**：fake-ip 豁免原件自 `data_fabric/security.py` 平移至 `app/core/ssrf_http.py`（core→services 边界，ADR-0216 口径），services 层再导出保持 import face；豁免语义不变——「白名单公开数据源主机 + fake-ip 段（198.18.0.0/16、2001:2::/48）」两条件同时成立才放行，真私网/回环/元数据永不豁免。
- **连接期钉扎统一**：`get_shared_client` 与 `create_client_session` 都挂 `ssrf_safe_tcp_connector(fake_ip_exempt=True)`——DNS 答案逐条 `_is_blocked_ip`，与 `validate_url` 预检同口径（含重定向跳：aiohttp 逐跳解析）。
- **URL 门同口径**：worldbank 边界（既有）、雷达瓦片、高德回退统一 `DataFabricSecurity.validate_url(url, allow_private=False)` 前置，拒绝走离线回退/typed 失败。
- **矩阵守卫分类**：session（require_owned_session 依赖）/ project_write/project_read（get_current_user + 服务端 get_project_for_write/with_auth）/ job_owner（durable owner 三元组）/ publication_owner / exchange_receipt / session_body（optional + 体内 verify_session_owner）/ public_reader（share_code 即凭证，设计内公开）。

新增：
- `tests/security/test_owner_isolation_matrix.py`（Tier A 漂移守卫 + 三主体运行时 ×6）
- `tests/security/test_sandbox_import_boundaries.py`（10 例）
- `tests/security/test_job_lease_race_windows.py`（3 例）
- `tests/unit/test_shared_client_ssrf_pin.py`（16 例）
- `docs/reviews/trust-boundary-closeout-2026-12-19.md`（安全评审记录）
- `planning/GOAL-20261219-P3-TRUST-BOUNDARY-CLOSEOUT/`（BASELINE/PLAN/DECISIONS/DEDUP_MATRIX/LEDGER/REVIEW/PR_BODY）

修改：
- `app/core/ssrf_http.py`（fake-ip 原件下沉 + resolver/connector 增 `fake_ip_exempt` 参数）
- `app/core/network.py`（共享 client 钉扎 + create_client_session 豁免同口径 + docstring）
- `app/services/data_fabric/security.py`（原件平移，face 再导出；`safe_fsspec_http_client` 传 `fake_ip_exempt=True`——review P1-1 清偿）
- `app/tools/weather_tools.py`（`_fetch_png` URL 门）
- `app/tools/local_admin.py` / `app/tools/local_stats.py`（validate_url + UA，落入既有 except 回退）
- `tests/unit/test_worldbank_tools.py`（+7 例：六类地址类）
- `tests/unit/test_weather_tools.py`（+7 例：瓦片 URL 门）
- `tests/unit/test_local_stats_data.py`（UA 契约适配：fake_get 收 headers + 伪 DNS 离线确定化）
- `tests/unit/test_job_stale_heartbeat_fence.py`（一行：DTZ001 noqa，修 #2469 合并引入的 lint 失败）

## 矩阵覆盖端点数（验收项）

路由表自动枚举 **125 条** 12 月域带资源标识端点，MATRIX 标注 **125 条**（枚举与标注精确相等，测试断言背书）。逐域分布：python_exec 10、会话模型/分叉 11、工程包交换 4、评估证据 2、图集任务/模板 12、工作流调度/预算/SLA 22、hooks 4、通知/便携/恢复/对比/模板 34、项目用量 1、年鉴 4、系列生产 1、发布/分享 11、场景夹具 9。完整标注见 `tests/security/test_owner_isolation_matrix.py` 的 MATRIX 表。

## 出站抓取入口清单（验收项）

见 `planning/GOAL-20261219-P3-TRUST-BOUNDARY-CLOSEOUT/DECISIONS.md`：A 本目标收口 4 项（共享 client 钉扎 / create_client_session 豁免口径 / 雷达瓦片 URL 门 / 高德回退 validate_url+UA）；B 盘点确认已统一 6 组（data_fabric 全适配器、extensions broker、report_service、gov adapter、worldbank 门、12 月五工具请求面）；C 显式豁免登记 6 项（健康探针 / offline_preflight / LLM 连通性 / model_runtime 出站 / DDGS 库内传输 / sync httpx 残余窗口）；D 锁定测试 4 组。

## 验证命令与输出摘要（Test Evidence）

- `pytest tests/unit/test_python_exec_adversarial.py tests/unit/test_trust_boundary_authz.py tests/unit/test_job_stale_heartbeat_fence.py tests/unit/test_project_exchange_session_owner.py tests/unit/test_session_data_redis_p2_review_fixes.py tests/unit/workflow_runtime/test_v6_durable_journal_recovery.py tests/unit/extensions_platform/test_worker_projection_v3.py tests/unit/test_worldbank_tools.py -q` → **76 passed**（WP1 承接复跑；两遍一致）
- `pytest tests/unit/test_worldbank_tools.py -q` → **21 passed**（14 存量 + 7 补测）
- `pytest tests/security/ -q` → **22 passed**（矩阵 9 + 对抗 10 + 竞态 3；两遍一致）
- `pytest tests/unit/test_shared_client_ssrf_pin.py tests/unit/test_data_fabric_fake_ip.py tests/unit/test_create_client_session_ssrf_pin.py -q` → 16+10+8 passed
- `pytest tests/unit/test_weather_tools.py -q` → **33 passed**；`pytest tests/unit/test_local_stats_data.py -q` → **26 passed**
- `pytest tests/test_api_auth_required.py -q` → **42 passed**；PUBLIC_MUTATING_ALLOWLIST 钉扎零新增（矩阵内集合精确相等断言）
- `ruff check app/ tests/ main.py manage.py` → 退出码 **0**
- `python scripts/refresh_derived_artifacts.py --check` → 6 项漂移；**stash 对照纯净 master 完全相同**（既有漂移，BREAKING 0，归属 P1 #2472 派生文件对齐，本 PR 不碰派生文件）
- `git diff --check origin/master...HEAD` → 通过（见最终提交）
- 纪律：本地串行、单文件定向命令、沙箱冒烟仅既有 #2469 套件复跑、不构建前端、不等线上 CI。

## Review 意见与清偿（Independent Review）

- Reviewer：独立只读对抗 review subagent（非实现者，只读）；结论：**ACCEPT-AFTER-FIXES**（「可以合入：无 P0，安全语义净收紧且 fail-closed」）
- 计数：P0 ×0 / P1 ×2 / P2 ×9
- 逐条清偿：
  - P1-1 `safe_fsspec_http_client` 未传 `fake_ip_exempt`（fake-ip 部署下白名单公开源预检过、连接挂）→ 已修：`ssrf_safe_tcp_connector(allow_private=…, fake_ip_exempt=True)`；data_fabric fake-ip 既有 10 例 + pin 精确性用例锁定。
  - P1-2 共享 client 钉扎后自托管私网端点从「可用」变连接期拒绝 → 登记为接受风险（评审记录 R5）：fail-closed 方向不放宽，配置出口留后续方向；受影响面与理由成文。
- P2 处置：P2-1 计数失真（121/120→125/125）、P2-2 stub 披露缺失（评审记录 §二补披露）、P2-8 弱断言（双接受→精确 403）已清偿；P2-3/4/6/7/9 与 P2-5（豁免段扩宽，违背不放宽纪律不改）登记为评审记录 §五跟进项。
- 未清偿项：无 P0/P1 残留。

## 风险与回滚（Compatibility & Rollback）

- 兼容性：全部 additive——kernel 新参数默认关闭（不传 `fake_ip_exempt` 行为逐字节不变）；共享 client 钉扎只影响「解析到私网/元数据」的出站（公开 API 正常解析不受影响；fake-ip 代理部署经同口径豁免放行，`tests/unit/test_data_fabric_fake_ip.py` 既有 10 例 + 新增精确性 4 例锁定）；无 schema/DB/flag 变更。
- 回滚开关：无 env 开关；revert 单 commit 即回滚（连接期钉扎回归裸 connector、URL 门移除）。
- 残余风险（如实披露，详见评审记录 §三）：R1 sync httpx 预检后重绑定窗口（host 代码常量，风险接受）；R2 model_runtime 出站仅 egress 断言（P6 域豁免登记）；R3 DDGS 库内传输；R4 DATA_FABRIC_PUBLIC_HOSTS 环境扩展受「白名单主机 + fake-ip 段」双条件约束；R5 自托管私网端点在钉扎后 fail-closed（登记接受，见上 P1-2）；R6 fake-ip 段未含 mihomo IPv6 池/198.19.x（不放宽豁免，登记跟进）。

## Out of Scope

- 不合并 / 不推送 #2469 与 #2470 的分支（已合并，复跑证据在本 PR）。
- 不碰 P1 派生文件与 CHANGELOG（漂移归属 P1 #2472）；不碰 model_runtime 出站架构（P6）；不碰 data_fabric 路由/适配器（P5）。
- 不放宽任何鉴权/所有权/沙箱约束；PUBLIC_MUTATING_ALLOWLIST 零新增。
- workflow budgets 路径 project_id 与实际项目不一致时的 422→200 hygiene 统一（W1-low）：授权语义无缺陷，属 API 契约调整，留后续。
