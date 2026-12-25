# WebGIS AI Agent 全项目深度审查报告（2026-12-25）

- 审查基线：`master @ a7896b5ad`（2026-12-25，合并 PR #2504/#2505/#2506/#2508/#2501/#2502/#2503/#2507 之后）
- 上一轮基线：`5b4e8b45b`（第四轮报告：`docs/reviews/FULL_PROJECT_REVIEW_2026-12-22.md`；F159–F208 与 F41 已在 PR #2505 修复）
- 审查方式：OpenCode 只读 reviewer（`stepfun-step-plan/step-5`，主审；`step-3.7-flash` 烟测可用）swarm + 主代理逐条读码/调用链复核 + 聚焦独立片段/单测验证
- 并行约束：用户当次授权 swarm；OpenCode reviewer 禁用写/编辑/bash/网络，按分区只读；stepfun 组并发上限 6
- 任务规模：**58 个分区/主题**（45 个全仓子系统/增量切片 + 13 个横切 sink 主题，全部文件清单覆盖 `app/`、`frontend/` 生产代码、迁移/部署/脚本；清单核对 UNCOVERED=0），58/58 任务完成；主代理复核候选后剔除重复、已知项与误报
- 代码修改：无（本报告为审查产物；未修改业务代码、未提交、未推送；历史未跟踪文件与 `stash@{0}` 未动）

> 说明：本报告只记录主代理读码/追踪调用链/核对上游守卫后确认的发现。OpenCode 原始候选（157 条标题，含重复）不等于正式结论；已知旧发现（F01–F158、F159–F208 已修复项）不重复计数，修复回归/新旁路按新发现记录并引用原编号。受仓库规模（约 100 万行 Python + 80 万行 TS/TSX）限制，这是风险分层深度审查，不是逐行全量证明；各分区覆盖情况见审查日志与文末限制说明。

## 1. 执行摘要

本轮确认 **P0 1 / P1 16 / P2 50 / P3 15**（共 82 条，按报告分组口径；同一根因的多个触发面合并为一条并列出子项；P3 中 F289–F291 为交叉引用汇总）。

最优先处理：

1. **F209（P0）F01 止血被 `os.rename`/`os.replace` 直接绕过**：沙箱审计钩子只拒绝 `os.link`/`os.symlink` 与 `open`，不拦 `os.rename`。用户代码可把工作区外文件（其他会话工作区、数据文件）移入自己的会话工作区，变成 `st_nlink == 1` 的普通文件，随后被 `python_workspace.read` 读取或产物收集导出。旧 F01 根因（沙箱不是 OS 级边界）仍未修复；这是本轮新增止血的直接旁路。
2. **F210（P1）SQLite 启动水位仍停在 0128**：PR #2504 新增迁移 0129（`workflow_notification_subscriptions.channel_config` + 渠道 CHECK），但 `_MANAGED_WATERMARK` 未上抬；fresh SQLite 启动后 `create_all` 不会补列，通知订阅 ORM 查询报 `no such column`。已运行 `test_fresh_sqlite_startup_has_every_model_column` 复现失败。
3. **F211（P1）`fetch_external_table` 先无界 `resp.text()` 再检查 16 MiB**：文本取数路径绕过了 JSON 路径的 `RESPONSE_CAP_POLICY`/`max_bytes`；攻击者在白名单主机（如 `raw.githubusercontent.com`）放置大文件即可让 API worker OOM。同入口还保留任意 `provider` 字符串分桶（P2，未单列编号），绕过 F161 的限流/熔断归一化。
4. **F212（P1）会话编译工作流输出绑定结构错位**：`from_session.py` 写入 `step_N.output`，但 `workflow_engine` 的 `step_outputs` 只有 `{"result": tool_result}`；`_resolve_step_args` 把整个 `{"result": ...}` 传给下游工具，带 ref 依赖的编译工作流运行失败。
5. **F213（P1）XLSX 导入共享字符串解压放大**：50 MB 压缩 XLSX 的 `sharedStrings.xml` 可展开到数 GB；`openpyxl.load_workbook(read_only=True)` 仍物化共享字符串表，且 discovery/interpretation 同时保留两个 workbook，API worker 可被 OOM。
6. **F214/F218/F219（P1）Data Fabric 多处跨租户/凭证边界缺口**：`local_file` 允许空 `endpoint_url` + `options.base_dir` 读取全局 `DATA_DIR` 内他人文件；FlatGeobuf 进程级下载缓存只按 `url+validator` 命中，不区分租户/凭证；`geojson_url` 查询响应 `metadata.source_url` 未脱敏回显 query 凭证；`bounded_get` 无整次墙钟，慢速源可长期占用 worker。
7. **F215/F216（P1）ModelOps/Headless 跨租户与 SSRF**：`modelops_publish_layers` 只检查全局 `registry_dir/outputs`，可把其他租户推理 GeoJSON 导入当前会话；`webgis_runtime_validate` 的 Playwright 只拦截 unpkg，MapSpec `source.url` 可驱动服务端 Chromium 访问 loopback/私网（SSRF/端口探测）。
8. **F217（P1）通知渠道凭证脱敏仍有旁路**：飞书 webhook 路径令牌未掩码、IM 探针握手异常未脱敏、百分号编码 query 参数名可绕过 `DataFabricSecurity.redact_url`。
9. **F221/F222/F223（P1）工具与目标验收边界**：`weather_current_points` 在点数检查前无界生成网格；`read_coverage_subset` 接受 LLM 抬高 `max_cells` 的压缩 GeoTIFF；`zonal_stats`/`landscape_metrics_analysis` 仍只做全局路径包含检查可跨会话读栅格；`task_complete` 在 `goal_satisfaction=partial` 时仍为 true，旧交付回执可背书新目标导出。

## 2. P0 / P1 详细发现

### F209 [P0] F01 止血回归：`os.rename`/`os.replace` 可把工作区外文件变成单链接工作区文件并读出
- 位置：`app/services/python_exec/_sandbox_entry.py:181-191`、`app/services/python_exec/workspace.py:98-127,241-261`、`app/services/python_exec/artifacts.py:147-166`
- 代码：审计钩子只处理 `socket.connect`、`_DENIED_LINK_EVENTS = {"os.link","os.symlink"}` 与 `open`；`os.rename`/`os.replace` 事件直接忽略；宿主读取只检查 `st_nlink > 1`（硬链接）。
- 调用链：Agent 工具 `execute_python` → 沙箱用户代码 `os.rename(external_path, "stolen.txt")`（只触发 `os.rename` 审计事件，无 `open`）→ `workspace_snapshot` 将 `stolen.txt` 视为新建普通文件（`st_nlink == 1`）→ `python_workspace(action="read")` 或产物收集导出内容。
- 触发方式：在自有会话执行 `import os; os.rename(r"C:\...\other-session\secret.txt", "stolen.txt")`；文件移动后原路径消失（不可逆数据丢失），新路径为单链接工作区文件。`os.replace` 同理。
- 已核对守卫：`resolve_workspace_path` 只保证最终路径位于工作区；`read_single_link_bytes`/`is_multi_link_file` 只识别 `st_nlink > 1`；沙箱审计钩子不校验 rename 源/目标根。静态复核 Python 审计事件：`os.rename` 只发出 `os.rename`，不发出 `open`。
- 影响：知道服务进程可读路径的会话可读取/导出工作区外文件并造成原文件丢失；是 F01 硬链接止血的直接旁路，根因仍是沙箱非 OS 级隔离。
- 修复建议：审计钩子拒绝跨根目录的 `os.rename`/`os.replace`（源、目标均须在允许写根内）；宿主侧读取/导出补充文件归属校验；最终需 OS 级隔离。
- 置信度：9/10；验证方式：静态调用链 + 独立审计事件验证。

### F210 [P1] F160 回归：SQLite 启动水位仍停在 0128，fresh 库缺 0129 `channel_config`
- 位置：`app/core/sqlite_schema.py:49`、`migrations/versions/0129_notification_channel_config.py:54-59`、`app/models/workflow_notification_outbound.py:113-119`
- 触发方式：fresh SQLite 按 `upgrade_sqlite_schema`（target=0128）→ `create_all` 启动；0124 已创建订阅表但无 `channel_config`；`create_all` 不补列；随后 `GET /notification-subscriptions` / 创建通知订阅 ORM 查询缺列。
- 已核对守卫：0129 迁移自身有列存在性守卫，但启动水位不执行它；`test_fresh_sqlite_startup_has_every_model_column` 在本机实测 **FAILED**（缺 `workflow_notification_subscriptions.channel_config`）。
- 影响：默认 SQLite 开发/本地部署的通知订阅全部不可用；IM/邮件渠道无法创建。
- 修复建议：`_MANAGED_WATERMARK` 上抬至 `0129_notification_channel_config`，同步更新水位契约测试并保留 fresh SQLite 全模型列覆盖回归。
- 置信度：10/10；验证方式：单测复现失败。

### F211 [P1] `fetch_external_table` 无界读取文本响应后再检查 16 MiB，可致 API worker OOM
- 位置：`app/tools/public_fetch_tools.py:426-465`、`app/services/provider_health.py:597-638`、`app/lib/public_api_cache.py:360-391`
- 调用链：LLM 工具 `fetch_external_table` → `validate_fetch_url`（只校验首跳 URL）→ `cached_get_text` → `tracked_provider_get_text` 的 `await resp.text()`（完整解码并驻留）→ 返回工具后才 `len(payload) > MAX_PAYLOAD_BYTES` 检查。
- 触发方式：在 `raw.githubusercontent.com` 等白名单主机放一个巨大 CSV，诱导 Agent 调用 `fetch_external_table(url=...)`；单次请求即可持有原始字节、解码字符串与 UTF-8 副本，造成 OOM。文本路径也没有 `redirect_gate`。
- 已核对守卫：`MAX_PAYLOAD_BYTES` 检查在完整物化之后；`cached_get_text` 未接入 `RESPONSE_CAP_POLICY`/`max_bytes`；`ClientTimeout(total=45)` 不限制字节。
- 影响：已认证/匿名会话可经工具调用耗尽 API worker 内存，影响所有租户。
- 修复建议：为 `tracked_provider_get_text`/`cached_get_text` 增加 `max_bytes`、`Content-Length` 预检与 `cap+1` 流式读取，并复用 `redirect_gate`/`resolve_provider_bucket`。
- 置信度：10/10；验证方式：静态数据流追踪（多份独立报告一致）。

### F212 [P1] 会话编译工作流把上游输出包成 `{"result": ...}`，下游步骤收到错误类型
- 位置：`app/services/workflow_compiler/from_session.py:197-203`、`app/services/workflow_engine.py:662,927-946`
- 调用链：`from_session.build_steps` 为 ref 依赖写入 `input_bindings[key] = f"{upstream}.output"`，同时 `output_names=["output"]`；运行时 `step_outputs[step_id] = {"result": tool_result}`；`_resolve_step_args` 查找 `out_key="output"` 不存在，把整个 `{"result": tool_result}` 传给下游工具。
- 触发方式：会话依次调用两次 `clip_layer`，第二次引用第一次产生的 `ref:clip-1`；编译后运行第二步 `target_layer` 收到 `{"result": {"...clip 结果..."}}`，`safe_parse_geojson` 无法解析。
- 已核对守卫：路由有会话归属与项目写权限，`validate_dag` 只检查结构，不校验绑定输出形状；`_resolve_step_args` 独立片段实测返回 `{'target_layer': {'result': 'ref:clip-1'}}`。
- 影响：所有带 ref 依赖的会话编译工作流不可运行，核心功能基本失效。
- 修复建议：统一步骤输出契约（`step_outputs[step_id]["output"]` 或解析 `result`），并增加编译后绑定形状校验。
- 置信度：10/10；验证方式：静态追踪 + 独立函数片段。

### F213 [P1] XLSX 导入在 50 MB 压缩字节帽内可解压物化数 GB 共享字符串
- 位置：`app/services/data_import/discovery.py:397-398`、`app/services/data_import/interpretation.py:286-292`
- 触发方式：上传小于 50 MB 的合法 `.xlsx`，`xl/sharedStrings.xml` 含高重复文本（压缩比极高，展开约数 GB），工作表只引用少量字符串；`discover_xlsx` 与 `_read_xlsx_rows` 都同时打开 `data_only=True/False` 两个 workbook，openpyxl `read_only=True` 仍加载完整共享字符串表。
- 已核对守卫：上传路由只限制原始字节/文件数/批次总量；ZIP 展开预算只在 Shapefile ZIP 分支；`XLSX_SHEET_SCAN_ROWS=200` 只限制工作表迭代，不能限制 `load_workbook` 阶段的共享字符串物化。
- 影响：单个合法大小上传即可让 API worker 分配数 GB 内存并 OOM；发现与提交重复放大。
- 修复建议：打开前检查 XLSX 内部 ZIP 成员解压字节/压缩比/共享字符串数量并设硬上限；发现与解释复用同一 workbook 或串行打开并关闭。
- 置信度：10/10；验证方式：静态追踪 openpyxl 源码（`shared_strings` 在 read_only 下仍全量加载）。

### F214 [P1] Data Fabric `local_file` 空 `endpoint_url` + `options.base_dir` 可跨租户读取 DATA_DIR 内文件
- 位置：`app/api/routes/data_fabric.py:385-424`、`app/services/data_fabric/manager.py:217-226`、`app/services/data_fabric/adapters/local_file_adapter.py:43-59`、`app/services/data_fabric/security.py:962-1009`
- 调用链：`POST /data-fabric/sources`（`get_current_user` + `gis:write`）→ `create_data_source`：`endpoint_url` 为空跳过 `validate_url` → `LocalFileAdapter._resolve_file` 取 `options.base_dir`（可配合 `theme_root` 拼文件名）→ `resolve_safe_local_path` 只校验全局 `DATA_FABRIC_LOCAL_FILE_ROOTS`（默认 `./data`）、敏感系统目录和平台 DB，不校验 session/user/project 归属 → 后续 catalog/query 读取目标 GeoJSON/SQLite。
- 触发方式：任意 editor 提交 `{"name":"x","source_type":"local_file","endpoint_url":"","options":{"base_dir":"data/uploads/<victim>","theme_root":"original.geojson"}}`，注册后经 catalog 查询读取其他租户数据。
- 已核对守卫：`_require_tenant_owned`/`_authorize_catalog_item` 只约束新 source/catalog 行的租户归属，无法约束被引用文件原本的归属；`local_file` 注册没有 owner/session scope。
- 影响：跨租户读取他人上传的 GeoJSON/SQLite 空间数据；属于 F02/F94 同类的本地路径归属缺口。
- 修复建议：公共 REST 面禁止注册 `local_file`/`local_sqlite` 或要求管理员权限；本地文件来源必须由服务端登记并绑定 owner/session/project，查询时复核文件归属。
- 置信度：9/10；验证方式：静态追踪。

### F215 [P1] `modelops_publish_layers` 可把其他租户推理 GeoJSON 导入当前会话
- 位置：`app/tools/modelops_tools.py:544-565,602-610`、`app/services/modelops/layer_delivery.py:225-227`
- 调用链：LLM 工具 `modelops_publish_layers(outputs={"detections":{"path":...}})` → `_contained_output_path` 只检查路径位于全局 `registry_dir/outputs` 且是文件 → `_read_geojson_capped` 读取 → `publish_layers` 以调用方 `session_id/project_id` 注册 ref。
- 触发方式：攻击者从共享 manifest/日志等知道受害者输出路径 `data/modelops/outputs/<victim_scope>/<run_id>/detections.geojson`，调用工具将该路径传入，即把受害者推理 GeoJSON 导入自己会话并返回 `ref_id`。
- 已核对守卫：ToolRegistry 只注入可信 session_id，保证写入攻击者会话；`_contained_output_path` 无租户/scope 子目录检查；`publish_layers` 不再校验产物归属。
- 影响：跨租户读取模型推理矢量数据。
- 修复建议：从可信会话/项目上下文派生唯一允许输出根；读取前核对同目录 manifest 的 `owner_scope`；或由服务端按 `run_id` 查找产物，禁止接受客户端路径。
- 置信度：8/10；验证方式：静态追踪。

### F216 [P1] Headless 运行时验收放行 MapSpec 任意 URL，形成服务端 SSRF
- 位置：`frontend/lib/mapspec-compiler/runtime-validate.ts:195-220`、`app/services/runtime_validator.py:300-400`、`app/tools/cartography_tools.py:1031-1055`
- 调用链：chat/LLM 工具 `webgis_runtime_validate` → 服务端 `RuntimeValidator` 编译 MapSpec → 启动 Playwright Chromium 加载本地 `index.html`；`context.route` 只拦截 `https://unpkg.com/maplibre-gl@*/dist/*`，其余请求由 Chromium 直接发出；MapSpec `source.url` 原样进入编译产物。
- 触发方式：在自有会话 MapSpec 写 `source.url = "http://127.0.0.1:8000/health"` 或私网/link-local 地址，诱导 Agent 调用 `webgis_runtime_validate`；Chromium 从服务器网络栈发起 GET，`failedRequests` 还可提供端口/状态 oracle。
- 已核对守卫：`_guard_body_session`/ToolRegistry 只解决谁能触发验收，不限制验收浏览器出站；Python `validate_url`/SafeResolver 未接入 Chromium 网络栈。
- 影响：有会话写权限的用户或提示注入后的 LLM 可探测/访问服务端 loopback 与内网。
- 修复建议：安装 catch-all `context.route('**/*')` 仅允许本地 `127.0.0.1:<port>` 与明确本地资源；MapSpec 写入/编译边界用 `DataFabricSecurity.validate_url` 校验；最好将浏览器置于无内网网络命名空间。
- 置信度：9/10；验证方式：静态追踪 Playwright 默认网络语义。

### F217 [P1] 通知渠道凭证脱敏仍有旁路（飞书路径令牌 / IM 握手异常 / 编码 query 键）
- 位置：`app/api/routes/notification_subscriptions.py:216,224-225`、`app/services/workflow_runtime/notification_delivery.py:267`、`app/services/data_fabric/security.py:129-146,432-458`、`app/services/workflow_runtime/notification_channels/registry.py:77-82`
- 子项：
  - 飞书 `https://open.feishu.cn/open-apis/bot/v2/hook/<SECRET>` 的令牌在路径中；`redact_url` 只剥离 userinfo/query，项目读成员可经列表/单条/健康接口看到完整 `SECRET`。
  - IM 探针握手异常直接 `str(exc)[:200]` 回显到 `handshake_error`，钉钉/企业微信异常文本可含完整 URL/query 凭证。
  - `access_%74oken=<secret>` 等百分号编码参数名不匹配 `_QUERY_SECRET_NAME_RE`，通知视图仍回显明文（F45 新触发面）。
- 已核对守卫：`get_current_user`/项目读写守卫只解决访问权限，不脱敏；通用 `redact_url` 明确保留路径且正则作用于未解码 query。
- 影响：项目读成员/编辑可获取机器人 webhook 凭证或 query token，进而向群发送消息或访问受保护上游。
- 修复建议：按渠道掩码飞书路径令牌；IM 握手异常统一经 `sanitize_error_text`/渠道脱敏；query 参数名先百分号解码再按敏感词根掩码。
- 置信度：9/10；验证方式：静态追踪 + `redact_target_url` 独立调用验证。

### F218 [P1] FlatGeobuf 进程级下载缓存未含租户/凭证身份，可跨租户返回文件
- 位置：`app/services/data_fabric/adapters/flatgeobuf_adapter.py:37-115`
- 触发方式：租户 A 注册 `https://data.example.com/private.fgb` + `Authorization: Bearer A`，响应带弱 ETag `W/"v1"`；租户 B 以相同 URL + `Bearer B` 注册，HEAD 返回相同 ETag；`_FGB_CACHE` 键仅为 URL，`_fgb_cache_hit` 直接返回 A 已下载的本地文件，B 的 probe/describe/query 读取 A 内容。
- 已核对守卫：路由与 `_require_tenant_owned` 只保护 source 行；`_readable_path` 只做 SSRF/本地路径校验；缓存键/文件名只由 URL 派生，无 org/owner/profile/凭证摘要。
- 影响：认证源按凭证返回不同内容时，租户 B 可读取租户 A 私有矢量数据。
- 修复建议：缓存键加入租户/source profile 身份与凭证 revision；认证源默认禁用跨实例共享缓存，或按凭证摘要分区。
- 置信度：8/10；验证方式：静态追踪。

### F219 [P1] `geojson_url` 查询响应未脱敏回显 `metadata.source_url`
- 位置：`app/services/data_fabric/adapters/geojson_url_adapter.py:240-263`
- 触发方式：源所有者注册 `geojson_url` 且 `endpoint_url=https://example.com/data.geojson?token=SECRET`；同组织其他用户取得 `item_id` 后调用 `/data-fabric/catalog/{item_id}/query`，响应 `metadata.source_url` 包含原始 `SECRET`。
- 已核对守卫：`get_current_user`/`_authorize_catalog_item` 只做租户准入；源详情接口用了 `redact_url`，但 adapter 查询元数据绕过脱敏（F61 新旁路）。
- 影响：同组织低权限用户可获取上游 query token/userinfo 凭证。
- 修复建议：adapter 输出前执行 `DataFabricSecurity.redact_url(self.url)`；manager/路由出口对全部 `QueryResult.metadata` 做递归 URL 脱敏。
- 置信度：10/10；验证方式：静态追踪。

### F220 [P1] 共享 `bounded_get` 只有逐次读取超时，慢速服务器可长期占用 worker
- 位置：`app/services/data_fabric/security.py:829-874`
- 触发方式：认证用户注册 `wfs`/`stac` 源指向慢速服务器；服务器不返回 `Content-Length`，每 10 秒发 4 KiB，单次 `recv` 小于 `timeout=8`，读取持续到 8 MiB 上限，理论上可占用线程数小时；重复 probe 可耗尽默认 `to_thread` worker。
- 已核对守卫：`validate_url` 只防 SSRF；`max_bytes` 限制累计字节；`timeout` 是 requests connect/read 单次超时，不是整次墙钟；`GeojsonUrlAdapter` 自行加了 `overall_deadline`，共享 `bounded_get` 没有。
- 影响：认证用户持续消耗共享 worker/连接，拖垮 Data Fabric 与异步 API。
- 修复建议：为 `bounded_get` 增加单调时钟总 deadline 并在每个 chunk 边界检查，超时立即关闭响应。
- 置信度：10/10；验证方式：静态追踪。

### F221 [P1] 工具资源上界两处绕过：`weather_current_points` 无界网格 / `read_coverage_subset` 可抬高 `max_cells`
- 位置：`app/tools/weather_tools.py:118-145`；`app/tools/ogc_service_tools.py:196-231`、`app/services/data_fabric/coverage_read.py:195-231,596-613`
- 子项：
  - `weather_current_points` 在 `MAX_POINTS=64` 检查前用 `while` 嵌套生成 bbox 网格；`grid_step=1e-12` 可生成约 `3.6e26` 点，同步循环阻塞事件循环并耗尽内存。
  - `read_coverage_subset` 的 `max_cells` 直接来自 LLM 参数；攻击者 OGC 服务返回声明 `100000×100000` 的高压缩 GeoTIFF，预检可省略网格 `count`，解析阶段按抬高的 `max_cells` 全量 `ds.read()`，可分配数十 GB。
- 已核对守卫：`WeatherCurrentPointsArgs` 未约束 `grid_step`/bbox；`OGCCoveragesAdapter` 只做 SSRF，`bounded_get` 128 MiB 帽只限压缩字节；`max_cells` 无服务端硬上限。
- 影响：单个工具调用即可 OOM 或长时间阻塞共享 worker。
- 修复建议：循环前计算网格点数并拒绝超 `MAX_POINTS`；`max_cells` 在工具面与领域服务双重钳制硬上限，并按 `height×width×bands×dtype.itemsize` 做解码前预算。
- 置信度：10/10；验证方式：静态追踪。

### F222 [P1] F175 回归：`zonal_stats`/`landscape_metrics_analysis` 仍只做全局路径包含，可跨会话读栅格
- 位置：`app/tools/advanced_spatial.py:125-150`、`app/services/spatial_analyzer.py:580-592`、`app/tools/ecology_tools.py:143-173`
- 触发方式：受害者会话 B 上传 `private.tif`，其路径可通过 `list_uploaded_data`/共享信息获知；攻击者会话 A 调用 `zonal_stats(raster_path=<victim path>, geojson=...)` 或 `landscape_metrics_analysis`，返回的统计值随多边形查询逐步泄露栅格内容。
- 已核对守卫：`validate_data_path` 只校验位于全局 `DATA_DIR`/同级 `tmp`；地形工具已有 `_enforce_raster_owner_scope`，但这两个工具未接入；`registry.dispatch` 只注入可信 session_id，不约束文件路径。
- 影响：跨租户读取受害者栅格区域统计/景观指标，可重建相当部分像素信息。
- 修复建议：所有 `raster_path` 工具统一经 `resolve_scoped_raster_path` 绑定当前 session/project，无归属上下文 fail closed。
- 置信度：9/10；验证方式：静态追踪。

### F223 [P1] 目标验收与交付回执：`task_complete` 过早为 true，旧交付回执可背书新目标
- 位置：`app/services/gis_harness/completion/pipeline.py:940-989,1822-1843`、`app/services/gis_harness/goal_satisfaction/receipts.py:200-261,487-510`、`evaluator.py:632-752`
- 子项：
  - `_is_task_complete` 只读 `product_verdict`、`final_map_status`、`render_status`，在 `goal_satisfaction` 计算前执行；地图 READY/渲染 verified 但导出缺失时 `task_complete=true`，`goal_satisfaction=partial`。
  - 导出回执证据 id 为 `export_receipt:delivery:<fmt>`，不绑定当前数据源 ref/内容哈希/目标；同会话先交付数据集 A 的 GeoJSON 后，新目标 B 未交付也会被判 `FULFILLED`。
  - 同格式旧失败回执会污染成功重试的裁决（`_delivery_caps_verdict` 扫描同格式前两行，历史失败导致当前成功仍 `FAILED`）。
- 已核对守卫：回执收集有会话过滤与格式精确匹配，但 `revision=""` 刻意留空、无源身份绑定；`task_complete` 与 goal report 分开计算。
- 影响：用户/Agent 误以为任务完成或数据已交付，旧产物/历史失败导致错误完成状态。
- 修复建议：先算 goal report 再要求 `task_complete` 显式满足目标；交付回执绑定 source ref/内容哈希/goal 身份；语义闸按当前证据的 `job_id` 精确取回执。
- 置信度：9/10；验证方式：静态追踪。

### F224 [P1] 模型构建器批量运行入口未传会话 ID，预览必被 422 拒绝
- 位置：`frontend/components/model-builder/model-builder-tab.tsx:823`、`frontend/components/batch/batch-run-panel.tsx:109,171`、`app/schemas/batch_production_schema.py:195`
- 触发方式：已登录用户打开模型构建器 → 批量运行面板；父组件只传 `ownerToken`，`BatchRunPanel` 的 `sessionId` 为 `undefined`，请求固定携带 `source_session_id: ""`，Pydantic `min_length=1` 返回 422；预览/确认/提交链路全部不可用。
- 已核对守卫：路由有登录与 `verify_session_owner`，但 schema 校验先拒绝空字符串；面板没有从会话上下文补 sessionId。
- 影响：模型构建器批量生产入口对所有用户不可用。
- 修复建议：父组件传入当前 `sessionId`，或面板从会话身份读取；无会话时禁用预览/提交。
- 置信度：10/10；验证方式：静态追踪。

### F225 [P1] 资产引用扫描截断后仍硬删除版本，可删除仍被地图使用的资产
- 位置：`app/services/cartographic_assets/catalog.py:588-700`
- 触发方式：超过 `MAX_REFERENCE_SCAN_SESSIONS=4000` 个会话，目标版本只被第 4001 个会话（或损坏不可读的 `mapspec.json`）引用；`find_asset_references` 返回 `refs=[]` 且 `truncated=True`；`delete_asset_version` 只检查 `scan["refs"]`，随后硬删除版本。
- 已核对守卫：`_require_writable` 限制资产写权限；`current_revision` 只保护当前发布版；删除路径未检查 `scan["truncated"]`。
- 影响：共享资产属主可误删仍被会话绑定的历史版本，已有地图重解析失败；属于不可逆版本元数据丢失。
- 修复建议：`truncated=True` 或候选 `mapspec.json` 不可解析时拒绝硬删除并映射 `asset_reference_scan_truncated` 409；必要时改用反向引用表。
- 置信度：9/10；验证方式：静态追踪。

## 3. P2 发现

> P2 按主题分组；每条给出位置、触发要点与修复方向。同一根因的多个子项列在同一编号下。

### F226 [P2] 通知出站资源上界仍有三处缺口（F166 残留）
- 位置：`notification_delivery.py:410-458,505-533`；`email_digest.py:183-188,279-294`
- 子项：(a) HTTP 超时只放弃等待，daemon worker 仍阻塞在 `session.post`，32 个 `_INFLIGHT_HTTP_SLOTS` 可被慢滴流端点永久耗尽；(b) 邮件摘要走同步 `smtplib`，完全绕过硬墙钟与 32 槽预算；(c) `window_events` 先 `limit(200)` 再过滤，繁忙项目会漏报较晚匹配的告警。
- 修复：超时后必须让 worker 退出并归还槽位（可取消任务/进程隔离）；SMTP 纳入统一出站执行器；过滤下推 SQL 后再 limit 或分页扫描完整窗口。

### F227 [P2] F162 跨格变量检测不完整：误拒与漏拒并存
- 位置：`app/services/python_exec/to_workflow.py:137-157,203-223,274-277`
- 子项：重复 `import os` 或函数参数遮蔽上游同名变量会被误判为跨格依赖，合法流被 422 拒绝（独立片段已复现）；`NamedExpr`、`MatchAs`、`except as` 等绑定未识别，跨格引用漏检，保存后运行 NameError。
- 修复：用 `symtable`/作用域感知 AST 计算真正自由变量，先扣除当前格绑定；补齐所有名字绑定节点。

### F228 [P2] 会话编译只读取最早 500 条消息，长会话最近调用丢失参数
- 位置：`app/services/workflow_compiler/from_session.py:133-138,353-391`
- 触发：会话超过 500 条带 `tool_calls` 的 assistant 消息，journal 选中最近调用但参数索引不含它，编译出 `args_template={}` 或 `missing_args` 仅警告。
- 修复：按 journal 的 `call_id` 查询消息，或 `ORDER BY id DESC LIMIT 500` 后反转；缺参阻断保存而非仅警告。

### F229 [P2] `retry_node` 可复活 `CANCELLED`/`SUPERSEDED` 实例
- 位置：`app/services/workflow_runtime/service.py:569-586`
- 触发：实例含 FAILED 节点后取消/被取代；调用节点重试接口把终态实例重置为 RUNNING，再 run 会继续执行。
- 修复：CANCELLED/SUPERSEDED 保持吸收态，只允许 clone_run 创建新实例；仅 FAILED 等可恢复终态进入 RUNNING。

### F230 [P2] 前端身份切换清理不完整（F190 残留）
- 位置：`frontend/lib/auth/tokenStore.ts:94-108,142-180`、`frontend/lib/store/useChatStore.ts:31-39`、`frontend/lib/collab/client.ts:232-248,361-367`
- 子项：跨标签 `storage` 事件只清 `cached` 不触发 `identityLeftListeners`；登出/换号不清聊天/地图 store；已建立协作 WebSocket 不关闭，服务端 60s watchdog 前仍接收旧会话数据且未将 4401 视为永久拒绝。
- 修复：统一身份离开清理流程（草稿、缓存、聊天/地图状态、协作连接与在途请求）；4401 不重连。

### F231 [P2] 前端多组件异步竞态与状态覆盖
- 位置：`frontend/lib/mapspec-runtime/runtime.ts:1521-1525,1551-1559`（live filter 覆盖）；`components/python-workbench/workbench.tsx:337-345,839-853`（回放 env 顺序/暂存失败丢源码）；`lib/hooks/use-workflow-workspace.ts:326-343,465-493`（保存响应跨项目覆盖/轮询 120s 停止）；`lib/data-plane/scheduler.ts:474-479,535-543`（按 key 结算旧请求取消新请求）；`components/sidebar/publication-panel.tsx:116-121,193-208`（切会话仍操作旧 publication）；`components/workbench/review-drawer.tsx:103-110`（详情乱序导致批准错提案）；`components/sidebar/project/topology-workbench-panel.tsx:125-183`（规则集竞态）；`lib/hooks/use-project-assets.ts:532-559`（快照仅比较 availability）；`components/map/feature-layer-editor.tsx:448-464`（校验失败前清草稿）；`components/atlas/grid-sheet-model.ts:186-192,235-260`（单格拆分空 cells）。
- 修复：为每个异步操作捕获 `(projectId/sessionId/entityId/generation)`，响应写回前校验；切换时取消/清空；UI 禁用或显式冲突态；按 group/item 身份结算。

### F232 [P2] 前端匿名凭证/输入/导出语义缺口
- 位置：`frontend/lib/api/goal-repair.ts:16-46`、`components/chat/auth-image.tsx:62-84`（匿名 ownerToken 缺失）；`lib/api/data-import.ts:159-213`（XHR 绕过 401 刷新）；`components/network/temporal-network-panel.tsx:103-121,186-224`（导出使用当前表单日期）；`components/story/tour-editor.tsx:324-365`（保存期间编辑被回读覆盖）；`components/panel/knowledge/knowledge-upload.tsx:73-110,204-213`（FileReader 竞态）；`components/workflow/cost/CostPanel.tsx:57-66,91-95`（项目预算不展示）。
- 修复：透传 `ownerToken`；XHR 接入统一单飞刷新/重试；导出使用请求/响应 `time_semantics`；保存代次守卫；FileReader 代次/取消；按 usageScope 选择预算。

### F233 [P2] 保留会话名 `"exports"` + COG 工具可写入全局 exports
- 位置：`app/tools/raster_tools_cog.py:61-84`、`app/lib/geo_raster/cog.py:197-202`、`app/schemas/chat_schema.py:141`、`app/services/history_service_async.py:447-458`
- 触发：创建 `session_id="exports"` 的会话并在其工作区生成 `foo.tif`；调用 `convert_raster_to_cog(out_dir=".")` 时 `effective_out_dir="exports"`，`ensure_cog` 因 `out_dir.name == session_id` 不追加子目录，写入/覆盖 `DATA_DIR/exports/foo.tif`。
- 修复：拒绝保留目录名/非法 session_id；输出根由服务端按可信会话派生；写入前校验目标属主或独占创建。

### F234 [P2] 生产接受 `postgresql+asyncpg://` 但同步 Engine 未转换驱动
- 位置：`app/core/database.py:29-41`、`app/core/config.py:565-578`
- 触发：生产 `DATABASE_URL=postgresql+asyncpg://...` 被配置校验放行；`_to_sync_url` 原样返回，同步 `Engine` 使用 asyncpg 方言，首次连接报 `MissingGreenlet`（已实测）。
- 修复：同步侧将 `postgresql+asyncpg://` 规范化为 `postgresql+psycopg2://`，或拒绝不支持的驱动组合。

### F235 [P2] 工程包 GPKG 整层物化 + 批量收取先哈希后预算
- 位置：`app/services/project_exchange/importer.py:882-888`；`app/services/generated_files/batch.py:327-406`、`detail.py:200-290`
- 子项：GPKG 在 `MAX_FEATURES_PER_DATASET=200000` 检查前 `pyogrio.read_dataframe` 整层读入；批量收取在大小预算/`_inflight` 信号量前逐文件 `deep_verify` 全量哈希（最多 50×64MB），超预算路径还绕过信号量。
- 修复：读取前 `read_info`/`max_features` 预检；批量入口先 stat/权威 receipt 预检并立即获取有界信号量。

### F236 [P2] 等时圈把两端均可达的非最短路完整计入，高估服务范围
- 位置：`app/services/network/service_area.py:281-316`
- 触发：`u-v` 是绕行长边，但 `u`、`v` 都通过其他短路在 break 0 可达；代码因 `v_idx <= bi` 把整条 `u-v` 计入，未检查 `cost_u + w(u,v) <= cutoff`。
- 修复：按有向边验证 `cost_u + w <= cutoff`，不满足时按剩余预算截断几何；反向边独立判断。

### F237 [P2] 数据导入创建接口不执行会话批次配额
- 位置：`app/services/data_import/service.py:112-125`、`staging.py:305-326`
- 触发：同一会话连续创建 21+ 批（每批 10MB），期间不调用列表接口；`MAX_BATCHES_PER_SESSION=20` 只在 list 路径的 `_enforce_session_batch_cap` 检查，创建路径从未执行。
- 修复：创建落盘前原子检查并预留批次数/字节配额；增加不依赖 list 的后台清扫。

### F238 [P2] 数据质量门 fail-open 与数值枚举漏检
- 位置：`app/services/data_quality/engine.py:206-219`、`rule_functions.py:488-501`
- 子项：空要素/全部规则 `skipped` 时 `overall_status="pass"`；数值型 `attribute_domain` 规则跳过 `enum` 校验（`code=3` 对 `enum=[1,2]` 返回 pass）。
- 修复：`counted` 为空或全 skipped 时返回 warn/fail 或显式 skipped 并让门禁拒绝；`enum` 校验独立于数值分支。

### F239 [P2] 任务供给计划丢版本钉版 + `accept_exceed` 绕过非预算确认门
- 位置：`app/services/task_data_supply/execution.py:105-129`、`supply_plan.py:579-641`
- 子项：`_query_spec_from_ads` 不传 `ads_request["version"]`，实际读取最新 revision；`budget_acknowledged = any(kind=="accept_exceed")` 让任意角色的 accept_exceed 满足所有 alternatives 确认，`COVER_NONE` 等缺口未确认即可执行。
- 修复：版本/内容指纹下推物化并执行前复核；按门类型分别记录确认，accept_exceed 只满足预算门。

### F240 [P2] 查询视图 diff 用 64 条样本冒充全量 + revision CAS 非原子
- 位置：`app/services/spatial_query_views/materialize.py:201-205,329-337`、`store.py:248-261`
- 子项：物化只保存 `features[:64]`，`preview` 用它作为旧快照做精确 diff，1000 条数据会虚报 936 条新增；`update_view` 读 `live.revision` 再写回无行锁/条件 UPDATE，并发 PUT 可同时成功并丢更新。
- 修复：从 snapshot ref 读完整旧 FC 做精确 diff，或明确标为样本估计；使用 `SELECT FOR UPDATE` 或 `UPDATE ... WHERE revision=?` 检查 rowcount。

### F241 [P2] 扩展 worker 数据 provider 非流式 RPC 绕过 `max_output_bytes`
- 位置：`app/extensions_platform/worker/server.py:329-339`、`worker/projection_v3.py:185-197`、`worker/client.py:483-497`
- 触发：扩展 manifest 声明 `max_output_bytes=1024`，`provider:evil:preview` 返回 4 MiB 对象；`provider:` 分支未调用 `_check_output_size`，宿主 `worker.call` 也未传 `max_output_bytes`，协议帧上限约 68 MiB 仍放行。
- 修复：provider 分支写入前统一 `_check_output_size`；宿主代理显式传输出预算并保留第二道检查。

### F242 [P2] 栅格采样存储 CAS/收据仅进程内锁 + 后台任务随 worker 重启丢失
- 位置：`app/services/raster_sampling/store.py:42,119,204`、`jobs.py:194`、`app/services/data_operations/runner.py:375`
- 子项：`_STORE_LOCK` 是 `threading.Lock`，多 uvicorn worker 并发 CAS/收据读改写可同时成功并覆盖；`background=true` 用进程内 `create_task`，worker 重启后 AnalysisTask 行仍 pending/running，重试会 join 最长 600s。
- 修复：文件操作使用跨进程 `flock` 或数据库事务/行锁；后台模式入队真实 Celery/durable worker 或加租约恢复扫描。

### F243 [P2] 时序媒体提交孤儿 pending 回收竞态 + 发布后取消遗留文件
- 位置：`app/services/temporal_media/service.py:160-238`、`runner.py:219-240`、`manifest.py:188-207`、`store.py:196-203`
- 子项：并发提交时 B 把 A 刚写的 `pending+durable_job_id=None` 标 failed 并改投 attempt+1，A 随后只补写 `durable_job_id/phase` 不恢复 status，attempt 0 永久 failed 且 attempt 1 重复执行；`publish_manifest` 在终态 CAS 前写三个 exports 文件，取消竞态会遗留无状态引用文件。
- 修复：`(principal, plan_hash)` 跨进程提交锁/原子认领；pending 加派发租约；发布先 staging，终态 CAS 成功后再 rename，取消/失败回滚已发布文件。

### F244 [P2] MapProduct 版本竞争耗尽重试后返回他人版本行
- 位置：`app/services/map_product_service.py:282-292`
- 触发：4 个并发版本写入，最后一个重试耗尽后 fallback 只按 `(project_id, version_no)` 查回另一请求的行，未比较 `product_fingerprint`/谱系载荷。
- 修复：fallback 同时匹配指纹/载荷，不匹配返回 409 或继续重试；版本分配用项目级锁/序列或条件插入。

### F245 [P2] Brief 发布冻结缺少一致快照，可生成 revision/指纹与内容不符的 release
- 位置：`app/services/storymap/brief_release.py:197-235`
- 触发：`brief_row` 读出 revision=r 后、`load_brief`/`_session_projection` 前并发 PATCH 到 r+1；发布把新 spec 的 `spec_sha` 与旧 `row.revision` 组合，manifest 的 frozen_revision 与内容不一致；MapSpec 二次读取同理。
- 修复：同事务/行锁读取 brief 行与 spec，revision CAS；静态渲染前对实际 mapspec 重算指纹并校验 pin。

### F246 [P2] `modelops_cancel_inference` 无 owner/session 校验，可取消他人推理
- 位置：`app/tools/modelops_tools.py:586-590`、`app/services/modelops/service.py:498-513`
- 触发：获得受害者 `run_id` 后在任意会话调用取消工具；全局 `_cancel_tokens` 不保存 owner。
- 修复：取消令牌记录可信 owner scope；工具入口注入会话/项目并校验归属，不匹配返回不泄露存在性的 404。

### F247 [P2] 工程包导出会无条件清扫超过 24 小时的他人导入暂存目录
- 位置：`app/services/project_exchange/exporter.py:304-319`
- 触发：任意用户提交导出触发 `_sweep_stale_staging`，删除所有租户 `packages/imports/imp-*` 中 mtime > 24h 的目录，不查询 durable job 状态/心跳；在途导入或历史回执可被删除。
- 修复：只清理有证据已终止的 staging；查询 job 状态与心跳，running/cancelling 跳过；回执与 staging 分离保留。

### F248 [P2] 工作流包发布缺少 project 作用域与写权限检查
- 位置：`app/api/routes/workflow_runtime.py:160-168`、`app/services/workflow_runtime/registry.py:163-190`
- 触发：`POST /workflow-runtime/packages/{id}/publish` 不传 `project_id`，`project_filter=sa.true()`，按 `(package_id,version,owner_scope)` 更新该用户所有项目中的同 ID 版本；同一用户在同组织项目 B 只有读权限时也可改变其草稿发布态。
- 修复：发布请求必须携带并校验 `project_id` 写权限；条件更新包含 `org_id+project_id+owner_scope+package_id+version`，多行匹配拒绝。

### F249 [P2] F91 新旁路：取消 `to_thread` 后提前释放派发槽位
- 位置：`app/services/workflow_runtime/dispatch.py:249-257`、`driver.py:401-411`
- 触发：节点耗时超过 `deadline_s`，driver 取消 asyncio 任务；`asyncio.to_thread` 底层线程继续执行，但 `finally` 立即归还 semaphore，重复可累积后台线程并突破全局槽位。
- 修复：槽位由实际执行线程在退出时释放，或硬超时转可终止的独立进程/durable worker。

### F250 [P2] durable job/worker 租约状态机竞态
- 位置：`app/services/workflow_runtime/cluster.py:208-219`、`jobs/store.py:960-972,1094-1140`、`jobs/worker.py:285-295`
- 子项：(a) `sweep_dead` SELECT 后无条件 ORM `status="stale"`，并发 heartbeat 可被覆盖，活 worker 被标死；(b) `start_retry` 保留旧 `created_at`，`sweep_orphans` 用 `created_at < cutoff` 可立即判死刚重试的老 job；(c) 心跳失败只记日志，租约丢失后旧执行体仍继续产生副作用，新 attempt 并行执行。
- 修复：条件 UPDATE + rowcount；orphan 用 `queued_at`/attempt 入队时间；心跳失败或租约失效时立即点燃取消 token 并在副作用前退出。

### F251 [P2] 通用 `options.chart` 绕过 ChartData 校验与 500 点预算
- 位置：`app/services/gis_harness/tools_component_update.py:210-228,284-287,323-389`、`components.py:769-801`
- 触发：`webgis_component_update(create=true, component_type="chart_panel", options={"chart":{"type":"bar","data":[{"name":"n","value":1}]*5000}})`；`options` 仅 `Dict[str,Any]`，专用 `chart` 参数才走 `validate_chart_payload`，`mutate_component` 仅对 elevation_profile 额外校验。
- 修复：拒绝通用 options 中的 chart/stats 数据键，或合并后按组件类型统一走 validator/点数预算。

### F252 [P2] Python 运行锁在 Celery worker fail-open + 异步队列上限跨实例竞态
- 位置：`app/services/python_exec/run_lock.py:259-268`、`runs.py:1121-1135,1196-1218`
- 子项：worker 进程不建 AsyncEngine，`hold_session_run_lock` 无 factory 时退化为仅进程内锁并告警；多实例 worker 同会话工具调用可并发。`queued_count`/`submission_lock` 仅进程内，两个 API 实例可同时通过 `MAX_QUEUE_PER_SESSION` 检查。
- 修复：多实例部署中 factory 缺席应 fail-closed；队列容量检查改为 DB/Redis 跨实例原子准入。

### F253 [P2] 抽样框幂等缓存忽略 band 与类别字典
- 位置：`app/services/survey_sampling/service.py:102-145`
- 触发：同一多波段栅格先 `band=1,class_dictionary={1:"森林"}` 后 `band=2,class_dictionary={1:"水体"}`；`_find_frame_by_source` 只比较 uri+fingerprint，第二次直接返回旧帧。
- 修复：缓存键纳入内容指纹、band、规范化类别字典、nodata 政策，或直接使用完整冻结帧 digest。

### F254 [P2] 纸面导出渲染期间未冻结 MapSpec 修订
- 位置：`app/services/print_layout_authoring/service.py:685-743`
- 触发：读取旧 `mapspec` 后异步渲染期间并发 mutation，manifest 的 `mapspec_revision` 在渲染后重新读取，记录新修订但内容来自旧文档。
- 修复：入口接受并校验 `expected_revision`，文档与修订同一冻结快照；持久化前复核，变化返回 SUPERSEDED。

### F255 [P2] 同组织 viewer 可向他人项目创建并发布项目级符号资产
- 位置：`app/services/cartographic_assets/catalog.py:250-299`、`app/api/routes/cartographic_assets.py:178-223`
- 触发：同组织 viewer 对他人项目 POST `visibility="project", publish=true`；`_project_accessible` 只检查 `project.owner_id == user_id` 或 `project.org_id == org_id`，未用 `ProjectService.get_project_for_write`。
- 修复：项目可见资产创建/发布调用权威项目写谓词（owner 或同 org editor/admin）。

### F256 [P2] Cartogram PNG 导出缺少并发/输出字节上限
- 位置：`app/services/cartogram_authoring/render.py:174-207`
- 触发：并发 `format=png&dpi=600` 请求各启 `rsvg-convert` 并 `read()` 全量 PNG；无进程级渲染信号量/每用户配额/字节帽（190mm 在 600dpi 约 4488×4488）。
- 修复：增加有界光栅化信号量、每用户活跃导出配额、PNG 最大字节/像素复检。

### F257 [P2] `verify-artifact` 接受与真实导出无关的字节并持久化为 `verified`
- 位置：`app/services/cartography_acceptance.py:311-320`、`app/lib/cartography/export_acceptance.py:544-564`
- 触发：会话属主先有同代 vector receipt，再提交仅含一条 `<path>` 的极简 SVG 作为 `data_b64`；接口只校验结构（无脚本/外链），把 checksum 与当前 revision 持久化为实测证据，验收投影标 `vector_svg=verified`。
- 修复：接口接收服务端 artifact ID/受控 filename，从 exports 读取并核对 receipt 的 revision/fingerprint/format/checksum；客户端字节只能标 `caller_asserted`。

### F258 [P2] `MemorySessionStore.overwrite` 绕过载荷/总字节预算
- 位置：`app/services/session_data.py:501-545`、`app/services/plan_mode.py:645`
- 触发：`USE_REDIS=false` 时，同 plan/step 再次持久化走 `overwrite`；非控制面 `ref:planresult-*` 直接替换对象，不检查 `_max_bytes`、不触发会话总字节淘汰，可写入 60MiB+ 并持续放大。
- 修复：store/overwrite 共用载荷上限、会话总字节预算与 LRU 淘汰；超限拒绝。

### F259 [P2] 协作 doc/delta 回流吞掉本地未提交编辑
- 位置：`frontend/lib/workbench/persistence.ts:133-175`
- 触发：A 有 800ms 防抖中的本地编辑，B 提交 revision+1；A 收到 `doc` 直接 `hydrateWorkbenchDoc(serverDoc)` 覆盖本地脏态并把它设为 `lastCommittedJson`；收到 `delta` 则把 delta 应用到脏 doc 并把合并结果误标为已提交基线。
- 修复：水合前计算相对 `lastCommittedJson` 的 dirty diff，远端真相水合后重放并调度提交，或进入显式冲突态；delta 应用到服务端基线。

### F260 [P2] STAC cursor 未签名，可借用源凭证向同源任意路径发 POST
- 位置：`app/services/data_fabric/adapters/stac_adapter.py:534-606`
- 触发：`page.cursor` 是 Base64+JSON，客户端可伪造 `[{"href":"https://api.example.com/admin/action","method":"POST","body":{...},"merge":false}]`；`ensure_same_origin_url` 允许根 endpoint 的任意同源路径，`session.post` 携带源认证头。
- 修复：cursor 服务端签名并绑定 source/profile/原查询；不接受调用方 method/body，或仅允许服务端签发过的精确 next URL。

### F261 [P2] `geojson_url` 静默忽略 bbox/where/offset/fields
- 位置：`app/services/data_fabric/adapters/geojson_url_adapter.py:240-263`
- 触发：`query_dataset(bbox=[...], where=..., offset=1, limit=1)`；adapter 只按 `limit` 截取首条，不应用空间/属性/偏移条件，`limit=0` 还会回退 `max_features()`；`filters_not_evaluated` 披露不能修正错误行集。
- 修复：不支持的条件返回 `QueryUnsupportedError`，或本地严格实现；`limit=0` 按契约拒绝/空页。

### F262 [P2] 联邦结果缓存键遗漏 `estimated_rows`，不同计划可复用结果
- 位置：`app/services/data_fabric/fabric/result_cache.py:46-67,84-94`、`query/federation.py:2342-2355`
- 触发：同一组源/边，两次不同 `estimated_rows` 的请求 canonical key 相同，但规划器选择不同 join tree；第二次命中旧缓存返回旧树形状/顺序结果。
- 修复：将影响规划的 hints 纳入 canonical payload，或以最终 plan hash 作为缓存键一部分。

### F263 [P2] 制图指纹/验收投影三处缺口
- 位置：`app/lib/cartography/quality_loop.py:43-66,261-286`；`acceptance_projection.py:296-298,540-551,1116-1117`
- 子项：(a) `cartographic_fingerprint` 漏掉 `frame_product`、`layer.raster_style`、`symbol_asset`、`diagram_symbol`、`flow`、`trajectory`，旧观察可盖章到新 revision，undo checkpoint 也可能跳过；(b) 验收投影静默截断第 129 层/第 33 组件，漏报阻塞或误报缺失；(c) `_desired_visible` 忽略 `layout.visibility="none"`，隐藏空层被判 blocking。
- 修复：将全部渲染/数据语义字段纳入指纹或对 canonical MapSpec 做完整哈希；超预算显式 `truncated`/blocking；统一复用权威可见性 resolver。

### F264 [P2] 批量生产提交丢弃顶层 `input_bindings_json`
- 位置：`app/tools/batch_production_tools.py:213-246`
- 触发：`webgis_batch_plan` 带 `input_bindings_json='{"subject":"ref:correct-data"}'` 预览成功；`webgis_batch_submit` 构造 kwargs 时遗漏该参数，默认 `"{}"`，实际执行使用默认绑定/失败。
- 修复：提交显式传入该参数，并校验预览—提交计划指纹一致。

### F265 [P2] Agent 可伪造“用户显式锁”且无法自行释放
- 位置：`app/tools/scenario_harness_tools.py:551`、`app/services/scenario_harness/locks.py:72-127`
- 触发：LLM 调用 `webgis_scenario_lock` 生成与真实用户锁相同的活跃锁；工具面无释放，服务层释放要求 `origin="user"`；后续地图编辑被锁阻断且无法解除。
- 修复：用户锁只走真实用户确认 REST 通道；Agent 工具最多创建 `origin="agent"`、可回收的建议锁。

### F266 [P2] 模型运行把非法 JSON 静默视为空覆盖并继续执行
- 位置：`app/tools/model_authoring_tools.py:612,840-847`
- 触发：`param_values='{"threshold":'` 或 `'[]'` 被 `_loads` 转成 `{}`，模型按默认参数成功运行，而非 `INVALID_ARGS`。
- 修复：解析失败或非对象返回 typed `INVALID_ARGS`，不降级为空覆盖。

### F267 [P2] 聊天核心运行时资源/状态边界
- 位置：`app/api/routes/pi_interactions.py:269-274`（控制门超时竞态）；`app/services/chat/portable_session.py:336-348`（决策日志扫描失败仍 `available=True,total=0`）；`app/services/chat/pi_runtime_interaction.py:240-251,659-683`（交互记录按会话永久驻留）；`app/services/chat/model_runtime/usage_ledger.py:1213-1217` vs `session_model_service.py:245-313`（用量展示仅 turn，准入含 OOB/Pi）。
- 修复：超时后确保 acquire 成功的 gate 释放；扫描失败返回 `available=False`/错误；交互记录加全局 LRU/TTL 与会话删除清理；展示与准入共用累计口径。

### F268 [P2] GIS Harness 规划/运行态一致性问题
- 位置：`app/services/gis_harness/planner.py:1403-1412`；`runtime_bridge.py:504-528,658-674`；`plan_runtime.py:407-427,453-475`
- 子项：克里金不确定性扩展能力只进 `algorithm_selections` 不进 `data_requirements/analysis_steps`；package 升级后去重门仍用旧 package 指纹跳过重编译；artifact 失活强制重算只标种子节点未传播下游 satisfied；replan 预算检查在 session lock 外，并发可突破 `replan=1`。
- 修复：扩展能力生成可执行 requirement/step；门键纳入当前编译器/注册表版本；强制重算走 `compute_affected_subgraph` 闭包；预算准入移入同一锁内。

### F269 [P2] GIS Harness 技能/地图/场景状态错配
- 位置：`scale_profile/service.py:492-515,532-545`；`temporal_products/service.py:317-336`；`visual_observation/provider.py:411-421`；`execution_compiler/acceptance_bridge.py:203-206`
- 子项：scale profile partial 续链复用旧 ref 但写入新内容指纹；temporal view 忽略 `superseded` 返回 applied/unbound；VLM 看门狗超时提前释放并发槽，挂死 daemon 线程累积；workflow 加载先按 alias 截断 16 条再选每族最新，旧运行遮蔽新成功。
- 修复：partial 回执保存请求语义指纹并校验；处理 `superseded`；槽位由 worker 真正退出归还；按族分桶/更新时间排序后再截断。

### F270 [P2] ST-DBSCAN 1500 点以上把稀疏矩阵隐式零当零距离
- 位置：`app/lib/geo_analysis/statistics.py:1658-1673,1804-1805`
- 触发：1501 个时空点、任意两点空间距离 > eps，稀疏 CSR 只存有效边；`DBSCAN(metric="precomputed")` 把未存储项解释为距离 0，所有点合并为一个簇。
- 修复：不要将仅含有效边的 CSR 直接交给 precomputed DBSCAN；实现保留非邻接语义的稀疏算法或用显式 inf 的有界稠密/分块实现。

### F271 [P2] UTM 缓存字节预算未计源 GeoJSON + 远端读取重试预算
- 位置：`app/lib/geo_processor/core.py:346-350,392-414,656-657`；`app/lib/geo_raster/remote.py:121-155`
- 子项：`_UTM_CACHE` 只按 GDF `memory_usage` 计 64MiB，但强引用原始 GeoJSON；大几何可绕过预算造成 worker 内存滞留。`RemoteReadPolicy.max_requests` 只在循环前检查，`max_attempts` 重试可突破请求预算；字节预算在 `ds.read()` 分配后检查。
- 修复：缓存预算计入源 GeoJSON 保守深尺寸或改用轻量身份；每次 attempt 前检查请求预算，读取前按窗口/dtype 估算字节。

### F272 [P2] 制图综合/标注/渲染元数据一致性
- 位置：`app/lib/cartography/multiscale/importance.py:118-127,241-244`（小数 admin_level 被 `int()` 截断）；`label_authoring.py:302-311`（缺 `sourceRevision` 报 active）；`render_work_envelope.py:409-416`（换源/显隐变化仍 `style_only=True`）
- 修复：数值行政等级要求有限且整数；缺 revision 返回 unverified；`style_only` 比较完整 `layer_work` 身份元组。

### F273 [P2] 磁盘缓存忽略写入 TTL，短 TTL 实时数据可被长 TTL 请求复活
- 位置：`app/lib/public_api_cache.py:133-159`
- 触发：启用 `PUBLIC_API_CACHE_DIR`，先以 `ttl_s=30` 写缓存，60 秒后以 `ttl_s=3600` 读；`_read_disk` 用本次请求 TTL 与文件 mtime 比较，旧数据重新视为新鲜（内存路径用写入时 `expires_at`）。
- 修复：磁盘信封保存 `expires_at`/`ttl_s`，读取同时执行写入 TTL 与读取 TTL 上界。

### F274 [P2] 地图命令迟到会话/glTF 复制/导出看门狗/多帧画布
- 位置：`frontend/lib/map-commands/layerCommands.ts:488-500,1095-1105`（await 后才捕获 sessionId，可删改另一会话 MapSpec）；`lib/map-kit/scene3d/gltf/gltf-parser.ts:287-292,717-719`（共享 bufferView 逐张复制，64MiB 输入可放大到数 GB）；`lib/map-commands/exportCommands.ts:103-144`（30s 看门狗超时后引擎仍上传并提示成功）；`lib/map-kit/frame-composer.ts:118-180`（50 帧高 DPI 全尺寸 canvas 无总像素预算）。
- 修复：await 前冻结 session/revision/ids；解析前按去重 bufferView 统计纹理预算；看门狗超时向引擎/上传贯穿 AbortSignal；增加 DPI 上限与 `frames×w×h×4` 预算。

### F275 [P2] 工作流/数据刷新前端异步竞态（补充）
- 位置：`frontend/lib/hooks/use-workflow-workspace.ts:326-343,465-493`（保存响应跨项目覆盖、轮询 120s 停止）；`lib/api/project-data-refresh.ts:203-205`（失效前缀双斜杠）；`lib/data-plane/scheduler.ts:474-479,535-543`（旧请求按 key 取消新请求）
- 修复：保存响应绑定 project/workflow/editor generation；轮询达到短时预算后转低频续轮询；缓存失效前缀去掉尾斜杠；按 group 身份结算。

> 交叉引用说明：F235/F238/F247 已分别覆盖批量哈希/质量门/暂存清扫，本报告不再单列编号。

## 4. P3 发现（附录）

以下条目已完成静态读码/调用链核对，影响有限或依赖特定配置/并发/数据规模；按编号列出：

- **F277** `app/lib/storymap/spec.py:151-156`：`CameraKeyframe.center` 无 WGS84 范围/有限性校验，直接保存/导出接受 `[181,0]`（`tour_spec` 路径有校验但直存路径无）。
- **F278** `app/tools/geodesy_overlay_tools.py:84-94,277-310`：`split_track` 的 `_parse_coordinates` 只检查有限性，不校验经纬度范围。
- **F279** `app/services/workflow_runtime/template_subscriptions.py:509-543`：F41 可见性检查与深拷贝之间无锁/版本复核，并发收窄权限可复制旧内容；`subscription_view/_upstream_version` 也未复查当前可见性，撤销后仍泄露上游版本元数据。
- **F280** `.github/workflows/production.yml:1821-1831`：回滚按 `git log --merges --skip=1` 选镜像，非 merge HEAD 会跳过最近成功部署。
- **F281** `app/services/rs/stac_client.py:563-577`：地理 DEM 用窗口中心纬度校正整个栅格，大纬度跨度坡度偏差数度；`app/services/network/snapping.py:41-49` 跨日界线路网按算术中心经度选 UTM，150m 缓冲可放大到约 2.9km。
- **F282** `migrations/versions/0129_notification_channel_config.py:78-99`：降级先删 `channel_config` 再收窄 CHECK，存在 IM 订阅行时降级失败（SQLite 有部分 DDL 风险）。
- **F283** `app/services/linked_exploration/service.py:931-953`、`api/routes/linked_exploration.py:222-233`：`save_view` 直接写入请求体 `project_id`，未做项目写授权。
- **F284** `app/services/spatial_quality_service.py:702-703`：属性大整数 `1e400` 转 `float()` 抛 `OverflowError` 逃逸为 500。
- **F285** `app/services/data_import/...` 已知：`spatial_quality` 数值转换需限制位数/捕获异常；`route_with_poi`（`app/tools/trip_planning.py:275-292,365-374`）POI 类别直接拼 Overpass QL 且 `limit=None` 无界解析。
- **F286** `app/services/workflow_runtime/notification_delivery.py:825-836`：IM 创建同时传不同 `secret` 与 `channel_config.sign_key` 时响应密钥与实际加签密钥不一致；`app/api/routes/workflow_runtime.py:204-240` 匿名用户以 `session_id` 创建实例得到 `s:hash(session)` owner_scope，后续 `_owner(user)` 为 `anonymous` 返回 404（登录用户不受影响）。
- **F287** `app/core/tenancy.py:149-154`、`app/core/auth.py:445-490`：`Organization.is_active` 未参与认证/租户解析，停用组织用户仍可访问。
- **F288** `app/core/config.py:140-143`、`deploy/nginx/nginx.conf:47,51-61`：`OWNER_TOKEN_QUERY_REJECT` 默认 False，`?token=` 可被 HTTP 访问日志 `$request` 记录；`app/core/auth.py:403-438` 进程内认证状态缓存 2s，多实例注销/停用存在 2s 放行窗口。
- **F289** `app/services/chat/...` 补充：`portable_session` 决策日志扫描失败伪装空摘要、`pi_runtime_interaction` 会话桶无全局回收、`usage_ledger` 展示与准入口径不一致（已并入 F267 计数，不重复）。
- **F290** 前端补充：`frontend/lib/workbench/delta.ts:43-46,138-143` 的 `__proto__` 组 ID 被普通对象索引静默删除；`frontend/components/map/feature-layer-editor.tsx:448-464` 属性校验失败前清空绘制草稿；`frontend/components/atlas/grid-sheet-model.ts:186-192,235-260` 单格拆分产生空 cells；`frontend/components/panel/knowledge/knowledge-upload.tsx:73-110,204-213` FileReader 竞态；`frontend/lib/api/project-data-refresh.ts:203-205` 失效前缀双斜杠；`frontend/components/sidebar/project/topology-workbench-panel.tsx:125-183` 规则集切换竞态；`frontend/lib/hooks/use-project-assets.ts:532-559` 快照仅比较 MapSpec availability。
- **F291** 后端其余 P3：`app/services/workflow_runtime/notification_channels/email_digest.py` 邮件摘要 200 条截断（已并入 F226）；`app/services/cartography_acceptance.py` verify-artifact（F257）；`app/lib/geo_raster/remote.py` 重试预算（F271）；`app/services/data_quality/rule_functions.py` 数值 enum（F238）；`app/services/generated_files/batch.py` 哈希预算（F235）。

> 说明：F277–F291 为低严重度/配置依赖项；其中部分已在 P2 分组的子项中出现，主代理复核台账以分组编号为准，未重复计数。

## 5. 已排除的候选（重复/误报）

- **B04 P0 会签目标未绑定路径项目**：与已知 **F56** 完全相同（模板会签配置未绑定项目），不计新发现；旧 F56 仍在。
- **L12 P1 钉钉/企业微信官方 URL 含 query 被白名单误拒**：**误报**。`base.validate_target` 用 `url.split("://",1)[-1].split("/",1)[0]` 取 authority；官方 URL 在 query 前有 `/robot/send` 或 `/cgi-bin/...` 路径，实测三个渠道 `validate_target` 均通过。
- **B13b P1 同组织 viewer 写 data-refresh/runtime snapshot**：**误报（登录 viewer 路径）**。`docs/dev/endpoint-scope-matrix.csv` 将相关 POST 标为 `projects:write`，`apply_declared_write_scopes` 中间件对缺少 `projects:write` 的登录用户返回 403；匿名请求也因 `get_current_user` 被 401。仅匿名/owner 能力面需另行核对，未形成跨用户写。
- **L6 P1 0112 SQLite 旧 CHECK 未删除**：**误报**。第四轮已实测 SQLite 反射不带 CHECK，`batch_alter_table(copy_from=...)` 重建时旧 CHECK 不保留；本轮对照 0112 迁移与上一轮结论维持排除。
- **B17b P2 65–128 字符 session 视觉证据读不回**：**误报**。`store_evidence_ref` 与 `blob_has_live_ref` 都将 `sid` 截断到 64 字符，读写键一致。
- **B01 P2 SSE ContextVar 并发重复 ID**：未确认并发任务直接调用 `sse_event` 的生产可达路径（主 SSE 流为单 async generator；工具并行结果由主循环转发），列为待核实疑点，不计正式发现。
- **B03 待核实 project_data_refresh viewer 写**：与上条同因，scope 中间件已拦 viewer。
- **其他**：B10 待核实 `webgis_model_builder_instantiate_run` 缺 `org_quota`、B13b `gis_context` rebase、B23b `brief_export` `__proto__`、B17b `visual_context` 等未形成可触发路径，均未计入正式发现。

## 6. 验证与覆盖说明

- **OpenCode swarm**：58/58 任务完成（`findings/*.opencode.md`），模型均为 `stepfun-step-plan/step-5`；`step-3.7-flash` 烟测可用但未用于正式分区。主代理对 157 条原始候选标题逐条核对，剔除重复/已知/误报，保留 82 条正式分组发现。
- **独立验证**：
  - `tests/unit/test_r4_platform_fixes.py::test_fresh_sqlite_startup_has_every_model_column` 实测 **FAILED**（F210）。
  - 独立 Python 片段验证：`os.rename` 只发出 `os.rename` 审计事件（F209）；`to_workflow` 对重复 `import os`/函数参数遮蔽返回 `{'step_2':['os']}`/`['x']`（F227）；`WorkflowEngine._resolve_step_args` 对 `step_1.output` 返回 `{'target_layer': {'result': ...}}`（F212）；`DataFabricSecurity.redact_url` 对 `access_%74oken` 不掩码（F217）；`create_engine("postgresql+asyncpg://")` 连接报 `MissingGreenlet`（F234）。
  - 对关键代码路径逐行核对：`_sandbox_entry.py`/`workspace.py`/`artifacts.py`、`sqlite_schema.py`/0129、`notification_delivery.py`/渠道适配器、`from_session.py`/`workflow_engine.py`、`data_import` XLSX、`data_fabric` adapters/security/manager、`modelops_tools.py`、`runtime-validate.ts`/`runtime_validator.py`、`completion/pipeline.py`/`goal_satisfaction`、`geo_analysis/statistics.py`、`map_product_service.py`、`spatial_query_views` 等。
- **未完成/限制**：
  - 全仓约 100 万行 Python + 80 万行 TS/TSX，无法逐行全量阅读；各分区按风险优先完整读入口/路由/鉴权/工具/服务状态机，其余按危险 sink grep 或抽样，覆盖日志已在各报告中逐项记录（许多分区覆盖 30%–85%，并非 100%）。
  - 未启动完整生产栈；未执行多实例/PostgreSQL/Redis/Celery 端到端并发验证；并发/竞态结论基于静态调用链与代码语义推演。
  - 未运行全量测试；除上述单测与独立片段外，其余结论为静态复核。
  - 未修改任何仓库文件、未提交、未推送。
