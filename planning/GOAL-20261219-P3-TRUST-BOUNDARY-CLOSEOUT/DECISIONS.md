# DECISIONS — WP4 出站抓取入口清单（入口 / 是否经策略 / 依据）

盘点方法：只读 subagent 全仓 grep（`AsyncClient(`、`httpx.get`、`cached_get_json`、
`tracked_provider_get`、`urllib`、`socket` 直连）+ 逐文件核对，基线 `fe917e044`。
「经策略」= 走 `app/core/network.py`（UA/超时/egress allowlist trace）或
`app/services/data_fabric/security.py`（validate_url / SSRFSafeHTTPAdapter / make_safe_session）
或两者；「钉扎」= 连接期 SafeResolver（DNS 答案逐条私网/元数据拒绝）。

## A. 本目标收口的入口（改动）

| 入口 | file:line（改前） | 改前状态 | 改后状态 |
|---|---|---|---|
| 共享出站 client（tracked_provider_get / cached_get_json 的底座，覆盖 OSRM、route_with_poi、weather、gbif、worldbank、OSM、高德百度天地图、viewport_naming、web_crawler 主通道） | app/core/network.py get_shared_client | 裸 TCPConnector：unrestricted 模式无连接期私网拒绝、无解析钉扎 | 挂 `ssrf_safe_tcp_connector(fake_ip_exempt=True)`：DNS 答案逐条 `_is_blocked_ip`，白名单公开数据源主机 + fake-ip 段豁免（与 validate_url 同口径）。依据：#2462 五个 12 月工具全部经此 client，预检又不经过 validate_url，连接期是最后一道门 |
| create_client_session（gov adapter 等） | app/core/network.py | SafeResolver 无 fake-ip 豁免（fake-ip 代理部署下误伤） | 同一豁免口径（fake_ip_exempt=True）；私网/元数据拒绝不变 |
| 雷达瓦片 PNG 抓取（host 取自 RainViewer meta JSON，服务端可控） | app/tools/weather_tools.py _fetch_png | 直接 session.get，无 URL 门 | 抓取前 `validate_url(url, allow_private=False)`，拒绝计入 provider 失败；单测锁回环/RFC1918/mapped/伪 DNS |
| 高德在线回退（政区/子区/POI，同步 httpx） | app/tools/local_admin.py ×2、app/tools/local_stats.py ×1 | 裸 httpx.get：无 UA、无私网门、无钉扎（仅 egress 断言） | `validate_url`（私有地址拒绝+解析检查）+ `get_base_headers()` 统一 UA；拒绝落入既有 except 走离线回退 |

## B. 已统一（盘点确认，未改动）

| 入口 | 依据 |
|---|---|
| data_fabric 全部远程适配器（arcgis/geojson_url/stats_api/s3/flatgeobuf/stac/geoparquet/ogc_api/ogc_tiles/ogc_coverages/pmtiles/wfs/wms_wmts） | make_safe_session + bounded_get / safe_fsspec_http_client：每跳 validate_url + 地址钉扎 + 字节帽 |
| extensions broker（app/extensions_platform/broker.py） | make_safe_session（trust_env=False、no-redirect stream、字节帽） |
| report_service 图片/资源拉取 | make_safe_session(allow_private=False) |
| gov 数据适配器 | create_client_session（SafeResolver + UA + egress trace） |
| worldbank boundaries（调用方 URL 与缺省 Natural Earth） | `validate_url(..., allow_private=False)` 前置（#2470/#2471），本目标补六类地址测试 |
| 12 月公开 API 五工具的请求面 | cached_get_json → tracked_provider_get → get_shared_client：UA/超时/熔断限流 +（本轮起）连接期钉扎 |

## C. 显式豁免登记（理由）

| 入口 | 理由 |
|---|---|
| app/api/routes/health.py `_check_llm`（模型目录探活 {LLM_BASE_URL}/models）、MinIO health | 目标 URL 来自部署配置（LLM_BASE_URL / S3 endpoint），非用户可控；egress allowlist 模式下有 `assert_egress_allowed` 前置；探活语义需要裸 httpx（GET/HEAD 单跳、3s 超时）。归属 model_runtime 观测面（P6 域），不迁 client |
| app/services/offline_preflight.py llm_endpoint 探测 | 同上：配置面 URL、egress 前置、启动期一次性探测 |
| app/api/routes/config.py LLM 连通性测试 | 已有 `settings._validate_no_ssrf` 预检 + egress；test_llm_connection 的 client 归 model_runtime |
| LLM/modelops/VLM 出站（chat/llm_client、modelops remote_client、visual_judge vlm_provider） | model_runtime 域（P6 占用）；出站目标是配置的模型服务端点，非用户可控 URL |
| web_crawler 的 DDGS 兜底 | 第三方库内置 httpx 传输，库外无法挂 connector；主通道（千帆 AI Search）走 get_shared_client。DDGS 目标为公网搜索引擎，无用户可控内网 URL 注入面（查询词不入 host） |
| sync 高德回退的 httpx（收口后残余） | 钉扎在连接期由 validate_url 预检承担（与 validate_url 自身文档口径一致：full DNS-rebinding defense 需 client 连接期钉扎；sync httpx 无 connector 挂点，残余为预检后重绑定窗口，风险接受） |

## D. 锁定测试

- `tests/unit/test_shared_client_ssrf_pin.py`（新）：共享 client 钉扎（回环/RFC1918/IMDS/IPv6 拒绝；global 放行）、fake-ip 豁免精确性（白名单+fake-ip 段才放行；真私网/非白名单/元数据仍拦）、create_client_session 语义不回退。
- `tests/unit/test_weather_tools.py` 增 7 例：瓦片 URL 私网/mapped/伪 DNS 拒绝，且不触 client。
- `tests/unit/test_worldbank_tools.py` 增 7 例：六类地址类（回环、链路本地已有 + RFC1918×3、IPv4-mapped、伪 DNS、重定向跳连接期拦截）。
- `tests/unit/test_data_fabric_fake_ip.py`（既有）：豁免原语精确性（原件已平移 kernel，face 不变）。
