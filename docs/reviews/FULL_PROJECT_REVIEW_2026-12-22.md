# WebGIS AI Agent 全项目深度审查报告（2026-12-22）

- 审查基线：`master @ 5b4e8b45b`（2026-12-22 17:39 合并 PR #2500）
- 增量基线：`6050811c3..5b4e8b45b`，101 个提交（24 个 merge + 77 个普通）、298 个文件、+31,521 / −925
- 审查方式：最新代码拉取后的只读安全/正确性审查；增量逐行（12 个切片）+ 全仓横切（11 个主题）+ OpenCode swarm 独立审查 + 主代理逐条读码复核 + 独立复现 + 聚焦测试
- 并行约束：用户授权 swarm；OpenCode 只读 reviewer，stepfun 组并发上限 6
- 代码修改：无业务代码修改、未提交、未推送；`stash@{0}` 与 83 个历史未跟踪文件原地保留

> 本报告只记录已经由主代理读代码、追踪调用链并核对上游守卫的发现。OpenCode 的原始候选不等于正式结论；未复现、与已有发现重复或已被上游守卫阻断的候选见第 7 节。发现编号接上一轮报告（F01–F158），本轮从 **F159** 开始。

## 1. 执行摘要

在上一轮 152 条之外，本轮新增 **50 条**正式发现：**P0 0 / P1 6 / P2 15 / P3 29**。另有 1 条旧发现建议升级（F41，P3 → P2）。

上一轮 5 条 P0 **全部仍在**（相关文件本轮均未改动）。其中 F01（Python 沙箱不是安全边界）的影响面因本轮新增代码而扩大，见第 3 节。

最优先处理：

1. **F01 影响面扩大**：本轮新增的回放草稿与产物发布链给 `os.link` 增加了两个新的外带出口；工作区目录名可由会话 ID 直接推出，跨会话读取无需猜测路径。
2. **F159 地形窗口读取绕过栅格资源预算**（回归，实测复现）：近全幅窗口完全不设防，一份 471 KB 的 DEM 可分配约 800 MB。
3. **F160 SQLite 启动水位停在 0122**（实测复现）：全新 SQLite 库的 `python_exec_runs` 缺 11 列，工作台运行记录 API 全部不可用。
4. **F161 公开取数缓存无上限**（实测复现）：`provider` 为 LLM 可控参数，匿名用户可把 API 进程内存单调推高至 OOM。
5. **F162「整条流另存为工作流」丢弃变量绑定**：任何跨单元格共享变量的流另存后运行必 `NameError`，且界面显示有绑定、无任何告警。
6. **F163 `/api/v1/export` 的 SVG 净化只限字节不限结构**（实测复现，存量代码）：50 MiB 上限内全量建 DOM，单个请求外推约 2.7 GiB、约 3.5 分钟 CPU。
7. **F164 `/api/v1/upload` 的 CSV 解析全量物化**（实测复现，存量代码）：50 MiB CSV 外推约 4.5 GiB、近 6 分钟，匿名会话属主即可触发。

前 5 条都在本轮增量里；后 2 条是存量代码，由全仓横切主题审出，前三轮未发现。

P2 里建议紧随其后处理：F176（跨实例运行锁不覆盖 Agent 工具）、F177（订阅过滤列表无上限）、F168/F167（webhook 出站继承私网例外、目标地址回显）、F171（项目成本重复计算）、F172（F13 残留）、F169/F170（CI 分诊误取消、部署与回滚并发组）、F178/F179（GIS 数值正确性：LS 因子坡度单位传错、GCP 栅格错位；均为存量代码，不在上一轮台账内）。

## 2. 范围、基线与方法

### 2.1 增量范围

本轮增量（合并 PR #2500、#2499、#2484、#2482、#2480、#2485、#2478 等）集中在：

- 工作流通知外发（ADR-0359）：`notification_delivery.py`（1233 行，新增）、订阅路由、HMAC 签名与握手挑战、Celery countdown 重试链、租约清扫与自愈、迁移 0124/0128、前端订阅与投递健康面板。
- Python 工作台 v3/v4（ADR-0354/0358）：异步运行投影、执行前指纹复核、跨实例运行锁、环境声明与环境锁、回放、对比、另存工作流与依赖图预览、直接发布运行产物、迁移 0123/0126/0127。
- `fetch_external_json` + `public_api_cache` + SSRF 内核下沉到 `app/core/ssrf_http.py`（ADR-0357）。
- 地形/大地测量/太阳晨昏线工具，地图构件（高程剖面联动、分类图例点击过滤）。
- StoryMap、CI 队列分诊与生产部署工作流、SQLite 启动水位、Alembic 链 0123–0128（0125 跳号）、债务棘轮基线收紧（全部为收紧方向，无问题）。

### 2.2 审查方法

- **Stage 1 增量逐行**：增量按子系统切成 12 个切片（D1–D10，D3、D5 各拆两片），每片由 step-5 主审。增量 298 个文件里，204 个代码与测试文件全部出现在切片清单中（已脚本核对）；其余 94 个是 `docs/`、`planning/` 下的文档与截图，未纳入代码审查。
- **Stage 2 全仓横切**：11 个主题按 sink 类型枚举而非按文件分区——L1 鉴权/租户、L2 路径与文件 sink、L3 SSRF/出站、L4 注入/代码执行、L5 前端 XSS、L6 迁移/数据完整性、L7 并发/幂等、L8 资源耗尽、L9 GIS 数值、L10 密钥泄露、L11 认证内核。
- **第二意见与对抗复核**：5 个增量切片（D1、D3a、D3b、D4、D6）与 5 个主题（L4、L5、L8、L9、L10）另由 step-3.7-flash 复核；D1、D3a 用对抗复核简报由 step-5 再审一遍。
- **主代理复核**：对每条候选读代码、追调用链、核对上游守卫；关键项写独立复现脚本（仓库外临时目录，针对 HEAD 工作树）；对增量涉及模块运行聚焦测试。
- **OpenCode swarm 统计**：共 39 个任务，得到 34 份有效报告（step-5 24 份、step-3.7-flash 10 份），5 个免费档任务失败。swarm 按报告共报出 69 条候选（P0 7 / P1 15 / P2 36 / P3 11；同一问题常被多份报告重复命中），经主代理复核成立 50 条，其余为重复、降级或误报（第 7 节）。
- **模型池说明**：`opencode-go/*` 5 个模型烟测全部 401（API key 已过期，需在 OpenCode Console 更新）；免费档 10 个模型烟测后额度耗尽（`provider.free-limit` 429）。实际只有 stepfun 两个模型可用。step-3.7-flash 的「无发现」结论未予采信（它在两个切片上零发现且存在事实错误），只把它的发现当线索逐条核实。

### 2.3 严重度定义

- **P0**：未鉴权/低权限跨租户读写、RCE、沙箱逃逸、不可逆数据破坏。
- **P1**：真实可触发且影响显著的核心安全、完整性或可用性问题。
- **P2**：有明确触发路径但影响受限、需特定并发/规模/配置，或中等严重度正确性问题。
- **P3**：影响较小、元数据泄露、错误语义或理论风险。

## 3. 已知 P0 状态与 F01 影响面变化

上一轮 5 条 P0（F01、F02、F56、F57、F101）相关文件本轮均未改动，全部仍存在。本轮没有新增独立的 P0，但 **F01 的影响面因本轮新增代码而扩大**，7 份独立审查报告各自命中同一条链：

- 链路：沙箱审计钩子只拦 `open` / `socket.connect` → 用户代码 `os.link` 把工作区外文件链入会话工作区 → 宿主进程把它当作本会话文件读出、导出或发布。
- 共同缺口：`workspace.py:81-91` 的 `_is_reparse_or_external_link` 只识别 symlink/junction；`read_text_file`、`workspace_snapshot`、产物收集、回放草稿全部不检查 `st_nlink`。
- 路径无需猜测：工作区目录名是 `<清洗后 session_id[:48]>_<sha256(session_id)[:12]>`（`workspace.py:41-50`），知道他人会话 ID 即可推出其工作区下任意文件的路径。
- **基线已存在的出口**（上一轮 F01 已含产物链）：`python_workspace.read`（64 KiB/次，回传给 LLM）、运行产物导出 + 签名下载 URL（25 MiB/文件）、`result_images` base64。
- **本轮新增的出口**：
  - 回放草稿 `replay.py:43-62`：读工作区脚本文件，256 KiB 内原样作为 `code` 返回。
  - 发布链 `publish.py:241-442`：把已登记为产物的外带文件送入出版链，可生成公开分享地址（`/p/{code}`、`/shared/{share_code}/...`）。
- 复核中排除的一条：「notebook 导出」不是出口——`notebook.py:146-203` 是纯函数，只打包客户端提供的单元格代码。

修复建议不变并在 F01 修复前先做止血：沙箱用 OS 级隔离（容器/Job Object + ACL、bubblewrap/seccomp），审计钩子显式拒绝 `os.link`/`os.symlink`/`os.rename`；工作区全部读取、快照、产物收集、回放、发布入口拒绝 `st_nlink > 1` 的文件并在打开后 `fstat` 复核。

## 4. 本轮 P1 详细发现

### F159 — terrain_profile 窗口读取绕过栅格资源预算（回归，实测复现）

- 位置：`app/tools/_terrain_support.py:136-206`、`app/tools/terrain_measurements.py:127-135`
- `_windowed_read` 为本轮新增；`RasterResourceGuard.check_grid` 与 `_check_full_read_budget` 被挪进 `if win is None:` 分支。窗口只有在覆盖 ≥ (宽−1)×(高−1) 时才回落到受保护的整读路径，差 2–3 个像素的近全幅窗口完全不设防。`xy_bbox` 由调用方（LLM/用户）传入。
- 实测：10000×10000 常量 DEM（文件 471 KB）整读被 `RASTER_FULL_READ_BUDGET_EXCEEDED` 拒绝；同一文件传留 3 px 余量的 `xy_bbox` 成功分配约 800 MB float64。更大的栅格按比例增长。
- 影响：任意已认证会话可绕过栅格资源守卫，造成 API worker OOM。属于 F98 同类问题的回归。
- 修复：预算检查以实际读取的窗口像素数为准（窗口路径同样过 `check_grid` 与预算），而不是只在整读分支检查。

### F160 — SQLite 启动水位停在 0122（实测复现）

- 位置：`app/core/sqlite_schema.py:37`、`app/core/database.py:208-238`、`tests/unit/test_review_migration_cutover.py:42,56`
- `_MANAGED_WATERMARK = "0122_ramp_editor_approval_countersign"` 未随 0123/0126/0127 上抬。SQLite 启动路径先走 `upgrade_sqlite_schema` 再 `create_all`，而 `create_all` 不会给已存在的表补列。
- 实测：全新 SQLite 库 `alembic_version=0122`；`python_exec_runs` 只有 21 列（模型 32 列），缺 11 列；`select(PythonExecRun)` 报 `no such column: python_exec_runs.mode`。工作台运行记录 API 全部失败。
- 11 列的来源：0123 的 5 列在上一轮基线就已缺失（`b4ef1df94`，2026-12-18 引入，上一轮未发现），本轮 0126/0127 又新增 6 列。
- 契约测试把水位钉在 0122，所以测试套件是绿的。
- 修复：水位上抬并补齐 0123/0126/0127 的加列逻辑；同步更新契约测试；增加「全新 SQLite 库可执行工作台运行 CRUD」的回归测试。

### F161 — public_api_cache 内存缓存无上限（实测复现）

- 位置：`app/lib/public_api_cache.py:36,51-53,114-142`、`app/tools/public_fetch_tools.py:231-262`、`app/services/provider_health.py:127`
- `_MEM` 无容量上限、无淘汰；`cache_key = f"{provider}_{sha256(url)[:24]}"`，而 `provider`、`ttl_s`（上限 86400 s）与 URL 都是 `fetch_external_json` 的 LLM 可控参数——每换一个 `provider` 字符串就是新缓存键、新限流桶，`ProviderHealthTracker._state` 也按 provider 永久建键。
- 实测：60 个不同 provider/URL → 60 次上游调用，`_MEM` 60 项、约 53 MB 常驻；TTL 过期后旧条目也不被清除。
- 可达性：`fetch_external_json` 经匿名聊天/会话可调用；主机白名单含 `raw.githubusercontent.com`、`unpkg.com`、`cdn.jsdelivr.net`、`*.amazonaws.com`，响应体大小由攻击者控制（单响应上限 16 MiB）。
- 影响：匿名用户可把 API 进程内存单调推高至 OOM。
- 修复：缓存增加条目数/字节总量上限与 LRU 淘汰；`provider` 归一化为枚举并独立限流；TTL 过期即删除。

### F162 — 「整条流另存为工作流」丢弃单元格间变量绑定

- 位置：`app/services/python_exec/to_workflow.py:142-176`、`app/services/workflow_engine.py:927-946`
- `input_bindings` 恒为 `{}`（代码注释自述必须为空），`input_roles` 只是元数据；引擎 `_resolve_step_args` 只合并 `args_template` 与 `input_bindings`，每一步是独立的 `execute_python` 子进程。
- 触发：单元格 1 `x = 41`，单元格 2 `print(x + 1)`，另存后运行 step_2 必 `NameError`。工作台依赖图却显示「绑定：x」与依赖边，`warnings` 恒为空。
- 影响：该功能（ADR-0348 WP5 / ADR-0358）对任何跨单元格共享变量的流都不可用，且界面明示有数据传递、没有任何告警。
- 修复：把上游输出物化为文件/产物引用并在下游步骤显式加载，或在编译期检测跨单元格变量依赖并给出阻断性告警/拒绝。

### F163 — /api/v1/export 的 SVG 净化只限字节不限结构（实测复现，存量代码）

- 位置：`app/api/routes/map.py:51,262-272`、`app/services/export_image_security.py:42-70`
- 路由把上传上限设在 50 MiB；`sanitize_svg` 用 defusedxml 全量建 DOM、遍历全部节点、再全量序列化，没有节点数或深度上限。代码注释只处理了「解析阻塞事件循环」（挪到 `to_thread`），没有处理内存放大。
- 实测：100 万个空 `<g/>`（3.81 MiB）耗时 16.3 s、峰值分配 209 MiB，放大 55 倍。线性外推到 50 MiB 上限（约 1280 万节点）：单个请求约 2.7 GiB、约 213 s CPU，并在此期间占住共享的 `to_thread` 线程池。
- 可达性：认证用户或持有效 owner token 的匿名会话。无需脚本、DTD 或实体，能通过 defusedxml。
- 修复：建 DOM 前先用流式解析统计节点数/深度并拒绝超限；SVG 上限降到业务实际需要的量级；复用 `app/lib/cartography/svg_import.py:895-940` 已有的 512 KiB + 节点数 + 深度预算。

### F164 — /api/v1/upload 的 CSV 解析全量物化（实测复现，存量代码）

- 位置：`app/api/routes/upload.py:219-234`、`app/services/data_parser.py:28,535,641-662`
- 矢量上传上限 `MAX_VECTOR_SIZE` = 50 MiB；CSV 分支 `pd.read_csv` 全量读取，随后为每一行构造 Shapely 点、全量掩膜、`gdf.to_file` 全量写 GeoJSON。整个 `data_parser.py` 没有行数上限；新的导入工作台有 500,000 行预算，旧的 `/upload` 路径没有。
- 实测：100 万行 `0,0`（3.81 MiB）走真实的 `parse_vector`：耗时 26.6 s，峰值工作集 467 MiB（基线 112 MiB），落盘 `original.geojson` 117 MiB，放大 93 倍。线性外推到 50 MiB（约 1310 万行）：约 4.5 GiB、约 349 s。
- 可达性：持有效 owner token 的匿名会话即可；限流只有 30 次/IP/分钟、8 次/会话/分钟，单个请求就足够。
- 修复：`pd.read_csv(nrows=MAX_ROWS+1)` 或分块读取，构造 GeoDataFrame 之前拒绝超限；为矢量读取增加 `max_features`；限制列数与属性字节；流式写出 GeoJSON。

## 5. 上一轮发现状态核对

- **F13（P2，异步 Python queued 行租约不续）部分修复**：queued 行已续租；running 行在等待工作区锁与执行期间仍不续租 → 本轮 F172。
- **F41（P3，模板订阅升级未复核上游可见域）仍在**，自动升级路径（`fire_version_available` → `_auto_upgrade_draft`）与 workflow 域同样不复核。订阅建立后上游若收窄可见域，新版本仍会被推送并自动升级订阅方草稿。建议按 P2 处理。`app/services/workflow_runtime/template_subscriptions.py:270,381-417,419-477`
- **F43（P1，提交未建 JobOrigin）出现新实例** → F173。
- **F94（P1，栅格源路径仅全局 containment）同类新实例** → F175；**F98（P1，绕过读取窗口上限）同类回归** → F159。
- **仍在**：F08（MapSpec 409 前端信封）、F09（生产回滚绕过维护脚本，`production.yml:1943-1946`）、F11（工作区配额仅运行后检查）。
- **L10 复核**：F45、F61、F67、F82、F155、F156 仍在。
- **存量代码上新发现、不在上一轮台账的条目**：F163、F164、F178、F179、F197–F200（相关文件本轮未改动，由全仓横切主题审出）。
- 其余旧发现与增量文件求交未见修复提交；本轮增量没有修复任何旧发现（F13 的部分修复除外）。

## 6. 聚焦验证

### 6.1 独立复现（仓库外临时目录脚本，针对 HEAD 工作树，未修改仓库）

| 项目 | 脚本 | 结果 |
|---|---|---|
| F159 地形窗口预算 | `verify_terrain_window.py` | 成立：整读被拒，近全幅窗口读成功分配约 800 MB |
| F160 SQLite 水位 | `verify_sqlite_watermark.py` | 成立：全新库缺 11 列，查询报 `no such column` |
| F161 缓存无上限 | `verify_repros.py`（A 部分） | 成立：60 项常驻，TTL 过期不清 |
| F163 SVG 导出 DOM 放大 | `verify_svg_dom.py` | 成立：1M 节点 / 3.81 MiB → 16.3 s、209 MiB（55 倍）；外推上限约 2.7 GiB |
| F164 上传 CSV 物化 | `verify_csv_amplify.py` | 成立：1M 行 / 3.81 MiB → 26.6 s、峰值工作集 467 MiB、落盘 117 MiB（93 倍）；外推上限约 4.5 GiB |
| F165 指纹整读 | `verify_repros.py`（B 部分） | 成立：268 MB 稀疏文件整读入内存 |
| F171 成本重复计算 | `verify_repros.py`（C 部分） | 成立：真实 110 → 返回 210 |
| 反证：notebook 深层 JSON 致段错误 | `verify_deep_json.py` | 不成立：深度 2000 正常，20000+ 仅 `RecursionError` |
| 反证：0112 迁移重复 CHECK | 迁移文件正则统计 | 不成立：只有一个 CHECK 且含 `successful_trace` |

### 6.2 聚焦测试

| 范围 | 结果 |
|---|---|
| 后端：增量涉及的 28 个测试文件（通知外发、Python 工作台 v3/v4、公开取数、地形、StoryMap、迁移水位、CI 分诊、会话隔离） | **572 passed，2 failed，1 skipped**（396 s） |
| 前端：增量自带的 20 个测试文件（vitest，直接用 node 运行） | **372 passed**（20/20 文件） |

两个失败都位于新增的 Python 工作台测试，原因是 Windows 文本模式写入把 `\n` 变成 `\r\n`：

- `tests/unit/python_exec/test_runs_fingerprint_recheck.py::test_recheck_uses_same_fingerprint_helper_as_submission`：`sha_content == sha_file` 断言失败（内联内容字节指纹 vs CRLF 文件字节）。
- `tests/unit/python_exec/test_runs_v4_compare_replay_envlock.py::test_replay_script_path_run_carries_code`：`"print('replay me')\r\n" == "print('replay me')\n"`。

判定为测试环境问题而非产品缺陷（与上一轮 F123 同类），未在 Linux 上验证。

这些测试通过不代表相关缺陷不存在；F159–F179 中多数恰好位于现有测试未覆盖的资源预算、并发、缓存键与授权边界路径，F160 还被一个把水位钉在旧值的契约测试掩盖。

## 7. 已排除或降级的候选

- F01 衍生链被 7 份报告各计 1 条「新 P0」：根因是已登记的 F01，并入第 3 节，不重复计数。
- `save_flow_as_workflow` 路由硬编码 `org_id=None` 导致组织 editor/admin 无法写入（D3b 第二意见，报 P2）：误报。`get_project_for_write` 不使用传入的 `org_id`，按数据库里的实时身份比较。`app/services/project_service.py:166-184`
- 可对已禁用/已删除的订阅重投（D1 第二意见）：`deliver_one` 投递前校验订阅存在且 `enabled ∧ verified`，不发请求。`notification_delivery.py:734-741`
- 「notebook 导出」是 F01 外带路径：`notebook.py` 为纯函数，不读服务端文件。
- 订阅数量上限 check-then-act（D1 两份）：并入 F166。
- `_inputs/` 目录可列出、environment marker 在服务进程求值（D4 第二意见）：与 F188/F189 重复。
- 0112 SQLite 迁移重复 CHECK（L6）：实测全新库只有一个 `ck_model_draft_source_kind` 且含 `successful_trace`——SQLite 反射不带 CHECK，重建即替换。
- notebook 深层嵌套 JSON 致 worker 段错误（D4 第二意见）：实测不成立。
- notebook markdown 单元格存储型 XSS（D4 第二意见）：note 单元格以 `language='markdown'` 的纯文本编辑器呈现，工作台组件无 HTML 渲染点。
- accessibility 未传 cutoff（L9 第二意见报 P1）：降为 P3——结果正确，`od_matrix_scale_guard` 限制 10,000 对，只是性能损耗。
- categorical `specKey` 歧义（D9 主审报 P2）：降为 P3——需要类别键本身含逗号且重分类为同 join 的另一组键。
- `_snap_evidence` 裸 `except Exception`（L9）：带注释的有意设计（「证据失败不改变分析本身」），不计。
- 免费档模型的全部输出：额度耗尽，无有效报告。

## 8. 方法限制

- 这是风险分层深度审查，不是对约 150 万行逐行全量人工证明。增量的 204 个代码与测试文件按切片覆盖；全仓横切主题按 sink 枚举推进，覆盖以各报告的覆盖日志为准。
- 实际可用模型只有 stepfun 两个（step-5、step-3.7-flash），没有第三个模型家族参与；OpenCode Go 的 key 过期、免费档额度耗尽都未能在本轮解决。
- step-3.7-flash 的第二意见存在事实错误与漏报，其「无发现」结论未被采信。
- OpenCode reviewer 禁用了 bash，无法执行 `git diff`；审查员按 HEAD 文件与切片清单阅读，改动归属由主代理用 git 核对。
- D9 切片最初漏排出队；收尾核对时发现，已补跑 step-5 主审并由主代理逐行自查。L4/L8/L9/L10 最初只有 step-3.7-flash，同样在收尾时补跑 step-5。
- 未启动完整生产栈，未做多实例、PostgreSQL、Redis、Celery 的端到端验证；并发与竞态问题通过静态调用链与代码推理确认。
- 资源问题通过独立脚本在小规模上复现，未在生产环境制造 OOM 或磁盘耗尽。F163、F164 是在 100 万节点/行（约 3.8 MiB）上实测后线性外推到 50 MiB 上限，没有实际制造多 GB 分配。
- F163、F164 位于前三轮都审过的 `/export`、`/upload` 路径，本轮才由「按 sink 类型枚举」的资源耗尽主题审出——说明此前几轮对这些路径的覆盖仍有遗漏，其他存量路径不能视为已穷尽。
- Windows 本机：2 个测试因 CRLF 行尾失败，未在 Linux 验证。
- 所有结论基于 `5b4e8b45b` 工作树；后续代码变化需要重新验证。

## 附录 A：新增发现台账（P2 / P3）

### P2（15 条）

- **F165** [实测] `_script_fingerprint` 在任何大小检查前 `read_bytes()` 整读脚本（实测 268 MB 稀疏文件全部入内存），同步执行于事件循环。`app/services/python_exec/runs.py:432-461`。
- **F166** 通知握手/投递只有「字节间」读超时，无总时长上限：慢速 chunked 响应可长期占住同步线程池与 Celery worker；握手在 `_cap_count` 之后、落库之前，20 条上限是 check-then-act，约束不了并发。`app/services/workflow_runtime/notification_delivery.py:229-270,352-355,372-424`。
- **F167** webhook `target_url` 原样返回给项目读权限成员（含 userinfo / query 令牌）；投递异常文本 `str(exc)` 前 300 字符写入 `last_error` 并回显。`app/api/routes/notification_subscriptions.py:153-184`、`notification_delivery.py:773,798-805,916-927`。
- **F168** webhook 出站继承 Data Fabric 的 `NETWORK_EGRESS_TRUSTED_PRIVATE_TARGETS` 私网例外：配置 CIDR 后项目写用户可对白名单网段任意主机 POST（元数据地址除外）；经 307 重定向，内网非 2xx 响应正文前 300 字符还会经 `last_error` 回显。默认配置为空。`notification_delivery.py:211-225,255-268,769-773`、`app/core/ssrf_http.py:258-277`。
- **F169** CI 分诊 R1 只按分支名匹配 PR：fork 上同名分支的 PR 关闭后，上游同名分支的在途 CI 运行会在下次 master push 时被 `--apply` 取消。`scripts/ci_queue_triage.py:240-276,470-480`。
- **F170** 部署（push）与回滚（workflow_dispatch）并发组不同，可同时对同一生产 Compose 项目操作。`.github/workflows/production.yml:48-50`。
- **F171** [实测] 项目聊天成本重复计算：`persist_turn_records` 把每笔调用同时写入 turn 汇总与逐笔明细，`project_chat_cost_totals` 把两张表相加（实测真实 110 → 返回 210）。`app/services/workflow_runtime/budgets.py:262-303`、`app/services/chat/model_runtime/usage_ledger.py:366,406-415`。
- **F172** F13 残留：queued 行已续租，但 running 行在等待工作区锁与执行期间不续租，多实例下 150 s 后被另一实例扫成 `PYTHON_RUN_EXECUTOR_LOST`。`app/services/python_exec/runs.py:1126-1158,1264-1304`。
- **F173** F43 新实例：工作台发布 job 未建 JobOrigin，提交者 `GET /tasks/jobs/{id}`、取消、重试恒 404。`app/services/python_exec/publish.py:445-459`。
- **F174** fresh 会话发布把一切 GeoJSON 固定为 `circle` 图层，面/线产物发布后地图空白。`app/services/python_exec/publish.py:126-151`。
- **F175** 地形工具族（`terrain_profile`/`terrain_*`）的 `raster_path` 只做全局 `DATA_DIR` containment（F94 同类的新实例）。`app/tools/_terrain_support.py:190-191`、`app/tools/terrain_measurements.py:89,108-135`。
- **F176** 跨实例运行锁与执行前指纹复核（均为本轮新增，ADR-0354 WP2/WP3）只覆盖工作台运行 API；Agent 工具 `execute_python` / `python_workspace` 只走进程内锁，多实例下可在指纹复核后改写脚本，或与运行并发执行。`app/services/python_exec/run_lock.py:51-91`、`runs.py:1063,1144-1158`、`app/tools/python_tools.py:302-312,405-454`。
- **F177** 通知订阅的 `event_types` / `severities` 列表无长度上限、允许重复：单请求约 87 MB JSON（低于 100 MiB 全局上限）× 20 条/项目 ≈ 1.7 GB 落库，每次 fanout 全量加载并线性匹配。`app/api/routes/notification_subscriptions.py:127-132`、`notification_delivery.py:324-337,408-409,562-567,599-601`。
- **F178** `ls_factor_analysis` 把 Horn 度数坡度声明为 `slope_units="percent"`：45° 均匀坡面的 McCool LS 约 76.5 被算成约 27.5（低估约 64%），`desmet_govers` 同受影响；相邻 TWI/SPI 工具传的是 `degrees`。存量代码（`011836d24` 引入），不在已知台账。`app/tools/terrain_analysis.py:1329-1336,751`、`app/lib/geo_analysis/terrain.py:2320-2327`。
- **F179** `raster_calculator` 的 B 栅格仅有 GCP 地理参考且未对齐时，`aligned_reader` 回退为未重投影的原文件，调用方仍按 A 的窗口读取 → 输出空间错位但返回成功；`raster_change` 已对同一情形结构化拒绝，`raster_calculator` 漏了同样的检查。存量代码（#2239 兜底）。`app/lib/geo_analysis/raster_grid.py:420-425`、`app/lib/geo_analysis/raster_math.py:582-610`、`raster_change.py:142-153`。

### P3（29 条）

- **F180** `provider` 原样进入磁盘缓存文件名：启用 `PUBLIC_API_CACHE_DIR`（非默认）后可跳出缓存目录写 `.json`；Windows 下 UNC 路径成绝对路径，`exists()` 即触发 SMB 认证。`app/lib/public_api_cache.py:51-53,60-68,77-85`。
- **F181** `tracked_provider_get` 把 `str(e)` 回显给调用方并写入熔断日志；aiohttp `ContentTypeError` 文本含完整请求 URL，高德/百度/天地图 key 在 query 里。`app/services/provider_health.py:158-160,472-474`。
- **F182** 通知 `_writeback` 只按 `status == delivering` 判定，未绑定 attempt/claim：租约过期被清扫并重新认领后，旧 worker 的迟到结果可覆盖新尝试。`notification_delivery.py:664-681`。
- **F183** 登录限速为纯 IP 维度，5 次失败封 300 s：同一 NAT 内任意匿名者可周期性阻断整个出口的登录。`app/api/routes/auth.py:258-280`。
- **F184** 调度崩溃恢复重试在 durable 认领前调用 `finish_job`，默认 fencing 与重试行的 `worker_id=NULL` 不匹配，任务被 ack 却永久停在 queued。`app/services/workflow_runtime/schedule_tasks.py:112-127`、`app/jobs/worker.py:509-531`、`app/jobs/store.py:1124-1136`。
- **F185** run-now 同秒并发：台账唯一键冲突回滚后仍无条件 `trigger`，工作流执行两遍。`app/services/workflow_runtime/schedules.py:892-909`。
- **F186** 发布物化只比对要素数：草稿后同会话编辑内容（要素数不变）会静默替换发布内容。`app/services/publication/executor.py:112-121`。
- **F187** 进程内发布锁跨 worker 无效：并发双击产生重复 publication/job。`app/services/python_exec/publish.py:111-119,354-392`。
- **F188** `GET /python/workspace?subdir=_inputs` 以 `allow_internal=True` 列出内部暂存目录（仅本会话元数据）。`app/services/python_exec/workspace.py:270-278`。
- **F189** 环境声明的 environment marker 在服务进程而非沙箱进程求值。`app/services/python_exec/env_check.py:109-111`。
- **F190** 工作台本地草稿/运行代码记忆只按 sessionId 入 localStorage，登出不清除：共享设备上后一账号可恢复前一账号源码。`frontend/components/python-workbench/draft-store.ts:29-30,242-252`、`frontend/lib/auth/tokenStore.ts:136-159`。
- **F191** 合法结果值 `{"toString": null}` 使 `String(row[c])` 抛错，整个 Python 面板被错误边界替换且重试仍崩。`frontend/components/python-workbench/outputs.tsx:109-135`。
- **F192** 产物签名 URL（3600 s）被模块缓存无限期保留，过期后下载 403。`frontend/components/python-workbench/workbench-cache.ts:21-31`、`outputs.tsx:257-259`。
- **F193** inline 运行的「另存为工作流步骤」固定生成 `"code": ""`。`frontend/components/python-workbench/run-history.tsx:48-68`。
- **F194** 运行对比请求无代次/取消，乱序响应覆盖新选择；运行历史只取默认前 50 条且无分页入口。`frontend/components/python-workbench/run-history.tsx:101-108,132-153,283`。
- **F195** `elevation_profile` 组件更新路径不执行载荷校验，负距离/越界经纬度可持久化并驱动地图光标。`app/services/gis_harness/tools_component_update.py:322`、`app/services/gis_harness/components.py:714`。
- **F196** 另存工作流不校验会话与项目的租户归属一致（同一用户可把会话 A 的流存入另一组织的项目）。`app/api/routes/python_exec.py:387-410`。
- **F197** `network_accessibility` 不把 `cutoff_minutes` 传成 OD 引擎的 `cutoff_s`，每个起点遍历整个可达图；结果正确，大规模路网上是纯性能损耗（有 `od_matrix_scale_guard` 兜底）。`app/services/network/accessibility.py:135-141`。
- **F198** `CHECK_DEGREE_LIKE_METRIC` 用精确字符串匹配地理 CRS（`"EPSG:4326"` 等），带空格/小写/WKT 表达均跳过检查。`app/lib/gis/measurement.py:548-559`。
- **F199** `service_area` 在 UTM 投影不可用时回退凸包，桥接不可达缺口且仍以成功返回（docstring 已披露）。`app/services/network/service_area.py:401-419`。
- **F200** `engine._to_facility` 的 `{"coordinates": ...}` 分支不校验坐标类型（`_to_demand` 有校验）。`app/services/network/engine.py:429-434`。
- **F201** `cached_get_json` 的 `max_bytes` 是 opt-in（ADR-0357 文档化）：worldbank/weather/osrm/gbif 共 8 处调用方走 `resp.json()` 无界读取。`app/lib/public_api_cache.py:90-98,120-121`、`app/services/provider_health.py:453-471`。
- **F202** 运行历史 `since`/`until` 带时区偏移时直接与 naive UTC 列比较，SQLite 上按钟面字段判定。`app/services/python_exec/runs.py:1344-1347`、`app/api/routes/python_exec.py:200-210`。
- **F203** `_reject_run_for_env` 未落 `env_requirements` / `replay_of_run_id`（锁拒绝路径已正确传参）。`app/services/python_exec/runs.py:519-545,592-599`。
- **F204** `redeliver_delivery` 忽略取代 UPDATE 的 rowcount：与 worker 认领竞态时可并行投递两条链。`notification_delivery.py:957-1007`。
- **F205** SQLite 通道删除订阅不清理投递行（#1750-1 契约要求应用层自行级联），账本残留孤儿行。`notification_delivery.py:523-539`、`app/core/database.py:48-88`、`tests/test_sqlite_fk_noop_contract.py`。
- **F206** categorical 图例点击过滤是非受控本地状态：图例收折再展开（或新图层入栈自动收折）后显示全部可见，地图仍按旧键集过滤。`frontend/components/map/legends/categorical-legend.tsx:55-74`、`frontend/components/map/legend-stack.tsx:76-78`。
- **F207** categorical 图例 `specKey` 用逗号拼接类别键：`["a,b","c"]` 与 `["a","b,c"]` 同键，重分类后可见状态与过滤错误。`categorical-legend.tsx:65`、`frontend/components/map/map-panel.tsx:643-646`。
- **F208** 高程剖面面板接受任意 chart artifact（如 `ref:chart-pie`），非折线图被当作剖面渲染并计算「最高海拔/累计爬升」。`frontend/components/map/map-components/elevation-profile-panel.tsx:192-196`、`app/contracts/cartography_components.py:529-534`。
