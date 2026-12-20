# 信任边界收口安全评审记录（2026-12-19）

> 基线：master @ `fe917e044` · 范围：承接 #2469（信任边界）与 #2470/#2471（worldbank SSRF）合并后的复跑与补测、12 月新增端点跨用户访问矩阵、出站请求 SSRF 收口、沙箱/导入边界与作业租约加固。
> 方法：路由表自动枚举（125 条带资源标识端点）+ 只读对抗盘点（全仓 grep 直连点）+ 表驱动三主体运行时矩阵 + 伪 IP/伪 DNS 测试。
> 关联：`planning/GOAL-20261219-P3-TRUST-BOUNDARY-CLOSEOUT/DECISIONS.md`（出站入口清单）、`tests/security/`（矩阵 / 对抗 / 竞态三组新测试）。

## 一、发现与修复

| # | 级别 | 发现 | 修复 | 回归 |
|---|---|---|---|---|
| F1 | HIGH | `get_shared_client`（tracked_provider_get / cached_get_json 的统一 client，#2462 五个 12 月公开 API 工具的底座）挂裸 `TCPConnector`：unrestricted 模式下预检不经过 `validate_url`，连接期也没有私网拒绝——DNS 重绑定到 IMDS 的窗口敞开 | `app/core/network.py`：共享 client 与 `create_client_session` 统一挂 `ssrf_safe_tcp_connector(fake_ip_exempt=True)`；kernel `ssrf_http.py` 下沉 fake-ip 豁免原语（白名单公开数据源主机 + fake-ip 段才放行，与 validate_url / requests 侧 mixin 同口径） | `tests/unit/test_shared_client_ssrf_pin.py`（16 例：IMDS/回环/RFC1918/IPv6 拒绝、global 放行、豁免精确性） |
| F2 | MEDIUM | 雷达瓦片 PNG 抓取的 host 取自 RainViewer 元数据应答（服务端可控），直接 `session.get` 无 URL 门 | `app/tools/weather_tools.py::_fetch_png` 抓取前过 `validate_url(allow_private=False)`，拒绝计入 provider 失败 | `tests/unit/test_weather_tools.py` 增 7 例（字面量私网/mapped/伪 DNS，均不触 client） |
| F3 | MEDIUM | 高德在线回退三处裸 `httpx.get`（local_admin×2、local_stats×1）：无 UA、无私网门、无解析检查（仅 egress 断言） | 三处过 `validate_url` + `get_base_headers()` 统一 UA；拒绝落入既有 except 走离线回退 | `tests/unit/test_local_stats_data.py` UA 契约断言（见 W3） |
| F4 | LOW（补测） | #2470 六类地址类只覆盖了回环与链路本地字面量 | `tests/unit/test_worldbank_tools.py` 增 7 例：RFC1918 三段、IPv4-mapped、伪 DNS 预检、重定向跳连接期拦截（共享 client SafeResolver） | 同左 |
| F5 | INFO | workflow budgets PUT/DELETE 的路径 `project_id` 未参与授权（W1-low，详见下） | 不改代码：授权语义以 `row.project_id` 走 `get_project_for_write` 为准，非越权；记为 API hygiene 观察项 | `tests/security/test_owner_isolation_matrix.py::test_workflow_budget_owner_predicate_matrix` |

## 二、三主体矩阵（WP3）

- 端点清单由路由表自动枚举：**125 条** 12 月域带资源标识端点，MATRIX 标注 **125 条**（枚举与标注精确相等，测试断言背书），全部标注归属类型（session / project_write / project_read / job_owner / publication_owner / exchange_receipt / session_body / public_reader）。
- 漂移守卫：带资源标识的新端点漏标即测试红；标注与真实接线比对（dependant 鉴权依赖 + handler 归属谓词）。
- PUBLIC_MUTATING_ALLOWLIST：15 条精确钉扎（零新增断言）。
- 三主体 stub 披露（独立 review P2-2）：python cancel（run_store.cancel_run 桩，守卫=require_owned_session 真实）、publications（pub_store 取数桩，require_owned_publication 真实）、ramp 模板（真 sqlite 真谓词）、series（真 sqlite 真 creator 谓词）、yearbook（DurableJobStore.get_for_owner 桩——路由接线与 404 映射层面；真实归属 SQL 由 #2469 的 store 测试背书）、budget（服务级三主体，get_project_for_write 桩；路由壳由 Tier A 依赖检查背书）。
- 三主体运行时：python 执行 cancel/workspace、发布作者面（404/403/200）、色带模板归属域、系列生产 creator 谓词、年鉴 durable job 二元组、预算写谓词——匿名 401/404、非归属 403/404（不泄漏存在性）、归属与 owner_token 链放行。
- 越权结论：**未发现可利用越权**。publications shared/{share_code} 为设计内公开读者面（凭证即授权）；atlas 可选鉴权 + owner 三元组为既有契约。

## 三、残余风险（接受并登记）

- **R1**：sync httpx（高德回退）无连接期钉扎——validate_url 预检后的重绑定窗口残余（与 validate_url 自身文档口径一致；host 为代码常量，风险接受）。
- **R2**：LLM/modelops/VLM/健康探针出站（model_runtime 域）仅 egress 断言 + 配置面 URL，不迁统一 client（P6 域；豁免登记见 DECISIONS.md §C）。
- **R3**：web_crawler 的 DDGS 兜底走库内 httpx 传输，库外无法挂 connector（目标为公网搜索引擎，查询词不入 host）。
- **R4**：`_public_data_hosts` 环境扩展（DATA_FABRIC_PUBLIC_HOSTS）允许部署方追加白名单主机——豁免仍要求「白名单主机 + fake-ip 段」同时成立，真私网/元数据永不豁免。
- **R5**（独立 review P1-2，登记为接受风险）：共享 client 钉扎后，自托管私网端点（如 NOMINATIM_URL / OVERPASS_API_URL 指向 RFC1918）从「可用」变为连接期拒绝——fail-closed 方向不放宽（IMDS 可达性 > 自托管便利）；受影响部署的配置出口（如 OUTBOUND 允许私网清单）留后续方向，豁免白名单（DATA_FABRIC_PUBLIC_HOSTS）救不了该面（要求 fake-ip 段）。
- **R6**：fake-ip 段覆盖 198.18.0.0/16 与 2001:2::/48；mihomo IPv6 池（fc00::/18 内子段）与 198.19.0.0/16 未纳入豁免（放宽豁免违背本目标「不放宽」纪律，真实代理配置下白名单公开源会 fail-closed，留部署方按需走 DATA_FABRIC_PUBLIC_HOSTS 之外的后续方向）。

## 四、取证命令

```bash
# 承接复跑（#2469 七组 + worldbank）
pytest tests/unit/test_python_exec_adversarial.py tests/unit/test_trust_boundary_authz.py \
  tests/unit/test_job_stale_heartbeat_fence.py tests/unit/test_project_exchange_session_owner.py \
  tests/unit/test_session_data_redis_p2_review_fixes.py \
  tests/unit/workflow_runtime/test_v6_durable_journal_recovery.py \
  tests/unit/extensions_platform/test_worker_projection_v3.py tests/unit/test_worldbank_tools.py -q
# 矩阵 / 对抗 / 竞态
pytest tests/security/ -q
# 出站收口
pytest tests/unit/test_shared_client_ssrf_pin.py tests/unit/test_data_fabric_fake_ip.py \
  tests/unit/test_create_client_session_ssrf_pin.py tests/unit/test_weather_tools.py -q
# 鉴权纪律
pytest tests/test_api_auth_required.py -q
```

## 五、P2 跟进项（独立 review，不阻塞合入）

- P2-3：job_owner/session_body 的依赖期望为任一命中子集；body token 多为 service 方法名（证「调了服务」不证服务内判定）——后续可升级为逐服务谓词断言。
- P2-4：RESOURCE_PARAM_RE 硬编码 id 名清单，新参数名（如 {layer_id}）不入漂移守卫——新参数名出现时由漏标红测提示补名单。
- P2-6：weather/worldbank 的 async 调用点内同步 validate_url（socket.getaddrinfo）阻塞事件循环——与既有 worldbank 同款，后续统一异步化。
- P2-7：竞态 3 为纯顺序谓词断言（无交错窗口）；竞态 1 的窗口心跳为同语义手写条件 UPDATE 而非真实 heartbeat_sync——竞态 2 为真并发。后续可注入真实心跳路径。
- P2-9：_public_data_hosts() 每次 DNS 应答重读 env——可缓存。

## 六、改动面（相对 fe917e044）

`app/core/ssrf_http.py`（fake-ip 豁免原件下沉 kernel + resolver 豁免参数）、`app/core/network.py`（共享 client/create_client_session 钉扎）、`app/services/data_fabric/security.py`（原件平移，face 再导出不变）、`app/tools/weather_tools.py`（瓦片 URL 门）、`app/tools/local_admin.py` / `app/tools/local_stats.py`（validate_url + UA）、`tests/security/`（三组新测试）、`tests/unit/test_worldbank_tools.py`（六类地址补测）、`tests/unit/test_weather_tools.py`（门测试）、`tests/unit/test_local_stats_data.py`（UA 契约适配）。
