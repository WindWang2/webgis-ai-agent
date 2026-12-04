# 03｜专业 GIS 属性表、字段操作与空间联动 Harness（GOAL-20261130-03）

## 用户旅程与真实结果

「在地图、属性表和自然语言对话之间连续操作同一真实数据层」的停靠属性表从**内联前 50 行猜列 + 字符串排序**升级为**权威数据面驱动**：

- **ref 层（6k~100k，MVT/ref 同源）**：descriptor 字段 schema（类型/缺失/值域，store 时全量单趟）+ 服务端分页/typed 排序（`order` 下推，缺失恒最后、码点序、revision 内稳定）/typed 列筛选（`where` AST 下推，按字段类型出操作符）/搜索/时窗平面 and 合成；409 revision-conflict 横幅 + 采纳 current_revision 重载；位置 id/重复 id/扫描截断如实披露。
- **inline 层**：与后端 `collect_field_schema` 同语义的客户端有界推导 + 同 AST 本地求值过滤 + 类型化排序（与后端 sorted_permutation 对齐）。
- **选择单真相**：行点击/ctrl 多选（≤50）经 selection-store 发布（id_field + artifact_ref）；「选择全部过滤结果」→ G24 服务端 where-scope selection handle（权威全集 + 首页样本 + count_exact）；「仅看选中」走 handle 分页视图；map/chart 高亮双向不变。
- **编辑编排（复用既有权威，不建第二写面）**：表内改值 → G14 preview（有界 before/after）→ 用户显式确认 → decide approve（服务端 CAS/journal/盖章事务）；只读源 → G32 起草提案或 G14 可编辑副本；字段计算 → G19 既有面板（加性轻事件跳转）；undo/redo/history 仍属 G14 journal。
- **统计/质量/制图消费**：列菜单「详情」→ 字段详情抽屉（descriptor schema + G44 合同 label/unit/enum/nullable + 服务端分组频次，扫描口径如实披露）；「导出所选/导出过滤结果」→ 既有 data-delivery `DeliveryScope ids|filter`（presetScope 加性参数，不改 downloader）；「保存为查询视图」→ #2303 query views（typed definition 上行，应用/物化仍走其 user CAS）。

## 目标 / 非目标

**做**：停靠属性表权威化（WP1-WP4 范围见 planning/…/OWNERSHIP.md）。
**不做**：不重写 feature_pages 排序/筛选语义、不建第二查询/SQL 引擎、不改 G14/G19/G32/G44 权威、不改 map-components table_panel、不改 01/02/04/05 线主权面。

## 基线与最终 SHA

- BASE origin/master = `316d8d159`（= 任务书只读快照，无漂移）；Pi pin `fb0fe823`（submodule 未动）。
- 最终 HEAD = `a34ea489e`（后续仅 planning 文档更新）；17 commits，55 files，+5703/−221（代码与测试）。
- **PR 状态：draft**。产品代码 R1/R2 已无未解决 P1/P2，但 real 档两条核心旅程在本机 Pi 环境阻塞下未验证，按任务规则不以 mock 冒充 real。

## 去重结论（细节见 DEDUP_MATRIX.md）

feature pages/typed where/selection handles/aggregate 全部复用；真实增量 = 停靠面板接入 + 字段语义合并契约（descriptor 权威 + G44 合同增强）+ 类型化 UI + 编辑编排 + 字段详情/交付入口。与其他四线共享文件仅 append/最小接线（app/main.py、tools/__init__.py、api-docs、OpenAPI 本线零触碰——无新端点）。

## 设计决策（DECISIONS.md D1-D10 摘要）

D1 前端统一源适配复用既有 hook/端点（不加后端编排层）；D2 descriptor 类型权威 + G44 合同可选增强；D3 复用后端排序语义 + 前端按类型出操作符（不改 feature_pages）；D4 选择走 G24 handle，不扩 SelectionContext 形状；D5 编辑只编排 G14/G32、跳转 G19；D6 保存视图→#2303、导出→既有 delivery ids/filter scope；D8 Pi facade 增量=零（既有 layer_browse_tools/selection_tools/G44 tools 已覆盖读面）；D10 命名遵循现有规范（lib/attribute-table、components/table、table.json 命名空间）。

## 兼容性 / 迁移 / 回滚

- 无 DB 迁移；无新 REST 端点；OpenAPI 无漂移（upload.py 仅改运行时解析行为，schema 不变）。
- 共享文件改动全部加性：paged-table-data 可选 `columnWhere`、linkage 新增 `composeWhereAnd`、delivery-dialog 可选 `presetScope`、LayerDescriptor 可选字段、data-sources-tab 3 行事件监听、registry append j53、llm-stub 加性 J53 turn（仅精确消息前缀触发）、i18n 仅 append。
- 回滚：revert 本分支即可；无数据/契约迁移残留。

## 测试矩阵（真实命令与结果）

| 套件 | 命令（worktree 内） | 结果 |
|---|---|---|
| 后端回归（触及权威面） | `pytest tests/unit/test_feature_pages.py tests/unit/test_spatial_query_views_route.py tests/data/test_field_compute_api_v1.py tests/unit/test_layer_browse_tools.py tests/unit/test_selection_handles.py tests/unit/test_selection_handle_routes.py tests/test_upload_geojson_decimal_regression.py tests/test_layer_features_page.py tests/test_layer_query_v2_http.py tests/data/test_g03_review_fixes.py --no-cov -q` | **121 passed**, exit 0 |
| 本线前端 vitest（串行） | `pnpm vitest run components/table lib/attribute-table lib/map-components lib/temporal-map lib/selection test/i18n tests/e2e-lanes --maxWorkers=1` | **56 files / 454 tests passed** |
| 主 tsc | `npx tsc --noEmit` | **0 errors**（修复 j28 基线 3 个 TS2339 后） |
| test tsc | `npx tsc --noEmit -p tsconfig.test.json` | 2 errors = 基线既有（他线两文件，2=2 持平） |
| eslint | 本线全部触碰文件 | 0 errors / 0 warnings |
| ruff（CI pin 0.16.8） | `ruff check app/ tests/ scripts/ main.py manage.py` | **25 = 基线 25**（零新增；既有 F401 均他线文件） |
| mypy | `python -m mypy` | 1 error = 基线既有（tenancy.py，1=1 持平） |
| 生产构建 | `NEXT_PUBLIC_API_URL=… pnpm build` | **EXIT=0**（基线红：j28 类型错误阻塞，本线修复解锁） |
| e2e mock | `E2E_PORT=3318 pnpm exec playwright test -g "journey-53"` | **3 passed**（分页+typed 下推+handle+保存视图 / 409 恢复 / 100k 虚拟化+翻页+窄屏） |

既有测试回归：attribute-table-panel 旧测试 5 passed（计数行断言随披露行有意更新，见 LEDGER）；map-components table-panel ×4、selection 族、query-views、field-compute 全绿。

## 性能

- 100k 行真实浏览器（prod build journey）：DOM 行窗口 <120 恒定、翻页累计 400、窄屏 390px 可用；
- 过滤只字符串化标量 + haystack WeakMap 缓存（沿 V7 纪律）；服务端预算帽全部沿用（WINDOW_SCAN_BUDGET/TOTAL_EXACT_LIMIT 未放宽）；
- 小表（inline ≤ 数百行）路径保持原内存语义（同 speed 基线测试绿）。

## 真实服务链与未验证项（如实披露）

- **已建真实栈**（uvicorn:8011+SQLite+内存会话 store、llm-stub:8767、生产前端:3318、vendor Pi 已构建；编排脚本 `scripts/j53-real-stack.sh`）。
- **共享 P1 修复（真实复现→修复→回归）**：ijson 3.x 把浮点解析为 Decimal → 上传 register_ref `STORE_FAILED: … Decimal is not JSON serializable`（任何含浮点坐标的真实 GeoJSON 上传全部踩中；pristine 基线即有）。修复 + `tests/test_upload_geojson_decimal_regression.py`（3 passed，含非有限属性拒绝）+ 真实栈 curl 200 复验。
- **未验证项**：real 档 R1（手算 oracle 全链）/R2（对抗 409/400）两条旅程本地未跑绿。阻塞在环境：本机无 redis/docker（内存 store 已用）、GIS_MANIFEST_STRICT fatal 用应用文档化逃生阀关闭后，**Pi 子进程仍不稳定**（mount turn `llm_rounds=0/tool_calls=0`；LLM stub 零调用记录；直接 curl stub 验证 tool_calls 返回正确——请求从未到达）。nightly real lane 有真实 Redis+完整依赖面，旅程已注册 `modes:['mock','real']`，provision 后即可执行。不以 mock 冒充 real；该两条旅程记为**未验证**。

## 审查发现与修复（R1/R2）

见 planning/…/REVIEW_R1.md 与 REVIEW_R2.md。三项独立评审完成两轮 review-fix-review：R1 全部 P1/P2 已修复；R2 残余 6 项全部关闭，三位原评审最终均回复“通过”。

## 风险与后续依赖

- real 档旅程依赖 nightly provision（真实 Redis + 完整依赖面）——后续在 nightly lane 验证。
- 后端 FEATURE_ID_KEYS 与前端链仍有 'FID' 差异（本线仅在前端共享行解析中补齐，未改后端权威链；跨端统一需独立评估）。
- `ref:table-` 非空间表无分页端点（DEDUP D7 记录为后续候选，诚实披露不进属性表）。

## 提交清单

见 `git log origin/master..HEAD`（17 commits：WP0-WP6、共享修复、R1/R2 review closure 与规划证据）。

CI: not_waited
