# DECISIONS — GOAL-20261209-P2-SHARD-CONVERGENCE-A

逐例分诊记录。分类 ∈ {测试过期, 产品回归, 环境假设, 基线需重钉}。

## D1. FIX-IMP-01：`tests/test_import_boundaries.py::test_real_tree_has_no_boundary_violations`（验收清单项）

- **分类**：产品回归（#2387 / commit 66d269271 引入 core→services 回潮边）。
- **证据**：`app/core/network.py:117`（懒 import `app.services.data_fabric.security.ssrf_safe_tcp_connector`）；门禁输出两条违规；该 commit 是 12-09 波安全修复，晚于上一轮 import 边界绿态。
- **契约**：ADR-0216（`scripts/check_import_boundaries.py` FORBIDDEN 表：app.core 禁 import app.services）；修复提示「共享形状下沉 kernel 或上层注入」。
- **处置**：新建 `app/core/ssrf_http.py`（原件平移，顶层仅标准库 + aiohttp 函数级懒加载，沿用 `app.core.egress` 纪律）；`security.py` 再导出保 face（services→core 合法方向，有 #2392 先例）；`network.py` 改引 kernel。**选下沉而非注入**：注入需 services 在 import 时注册工厂，若无人提前 import security 则静默失去 SSRF 钉扎（安全弱化，不可接受）。**选下沉而非 h01:allow**：`test_allow_escape_hatch_unused_in_repo` 锁定全仓 0 逃生口，开逃生口=弱化门禁。
- **行为面**：零改动（同名类对象、同清单、同语义再导出）；42→64 项回归两遍通过；ruff 全绿。
- **归属核对**：`app/core/network.py`、`app/services/data_fabric/security.py` 不在 P1/P3/P4/P5 占用面。

## D2. WP2.1 `test_adr_numbering::test_ubiquitous_language_adr_section_attribution`

- **分类**：测试过期（白名单未随词表新增同步）。
- **契约**：测试自述纪律（新增 section 须先按 ADR 标题核验再更新白名单）。
- **处置**：核验 ADR-0333 标题后白名单进位 `Atlas Workbench v3→0333`。不改 md、不改 ADR 正文。

## D3. WP2.1b `test_adr_numbering::test_adr_title_number_matches_filename`（任务书外同文件例）

- **分类**：产品回归（0333/0334/0335 三篇冻结期后新落库 ADR 首行 `# NNNN.` 不符合守卫要求的 `# ADR-NNNN`）。
- **契约**：守卫明文「新 ADR 必须带标准标题、不得进 LEGACY_TITLE_EXEMPT；摘除（补写标准标题）随时欢迎」。
- **处置**：补写三篇首行标题格式（`# ADR-0333：` 等），决策正文零改动。选补标题而非进豁免清单（豁免冻结于 2026-12-04，新 ADR 入册被禁止）。

## D4. WP2.2 `test_pytest_module_name_uniqueness`

- **分类**：测试布局回归（四目录无 `__init__.py` → 模块名退化撞 basename）。
- **处置**：按守卫推荐的选项 A 包化（bivariate_reliability / cube_window / project_exchange / data_operations 补 `__init__.py`）；模块身份变化已跑全量收集验证。

## D5. WP2.3 `test_audit_1414::test_project_scope_roots_exclude_data_dir`

- **分类**：测试过期（#2072 后 filename 是文件路径，夹具仍传 uploads 相对段）。
- **契约**：F-01（#1414）「项目 scope 绝不返回 DATA_DIR 本身」+ `_upload_dir_under_data_root` fail-closed（父目录必须严格在 DATA_DIR/uploads 下）。
- **处置**：夹具按生产写入口径给绝对真路径；实现不动（放宽即弱化 F-01）。

## D6. WP3.1 `test_path_traversal_security` 两例

- **分类**：测试过期（#2156 P3 fail-closed 后无 runtime context 一律 404/无权，测试无法命中路径校验分支）。
- **契约**：#2156 P3（session_id 不可信，无 verified context fail closed）；SECURITY_CONTROLS.md SEC-RT「path traversal = TESTED」口径。
- **处置**：工具调用包 `bind_runtime_context(session_id="sess-1")`（绑定值=调用值，先例 test_upload_tools.py）；穿越拒绝断言原样保留（KeyError 文件路径校验失败 /「校验失败」文案）。不弱化拒绝语义、不恢复信任 LLM session_id。

## D7. WP3.2 `wrap_untrusted` KeyError 'title' 两例

- **分类**：测试过期（钉的是 #2146 之前的透传契约）。
- **契约**：#2146 / SEC-05：外层同名透传键让 UNTRUSTED 围栏变装饰（fence 旁路），返回形状恰为 `{link, date, untrusted_block}`。
- **处置**：两测试迁移到 #2146 契约（形状恰等 + 透传键负向钉死 + 转义形出现于 block 内），补缺 title 保形负例（`.get` 缺省空串）。实现零改动——按任务书「加回透传/默认值」会重开 SEC-05 旁路，禁止。

## D8. WP1 批（工具面与注册表，7 例 + governance 同域 1 例）

- **1.1 binding_unbacked 111>74**：披露进位（测试/基线需重钉类）。与 930c9a451 定钉树逐名集合比对 +38/-0；38 个新工具分 10 个编排/巡检/检索族（task_data_supply×7、scenario×8、survey×5、publication×4、comparison×4、paper_scale×3、diagram_symbol×3、exploration×2、continuation×1、trajectory_apply×1），抽查无算法链可绑（survey 族算法 candidates 已钉三前门）；进位注释逐族点名，来源 PR 全部标注。
- **1.1b schema×contract divergence（support_transform_inspect）**：产品审计缺陷（家族豁免缺 required 维度）。族契约 required=value_field/value_semantics，execute/plan/compare schema required、inspect 有意 optional（description 自述「缺省=语义未声明草案」）。修 `tool_capability_conformance._sibling_requires`：同契约兄弟 schema required → family_waived；「schema required 契约有默认」与 enum/range 分叉仍照报（不弱化对账）。备选（拆契约/降 required）会动契约真相，弃。
- **1.2 未分类 40 工具**：登记债（产品元数据缺失）。categories.py 按模块语义登记：generated_files/continuation→inspection、temporal_network/support_transform→analysis（只读覆盖）、batch_production→export（只读覆盖）、map_comparison→map_mutation（inspect 已有覆盖）、cube_window/acceptance/view_history→inspection（mutation 覆盖）、spatial_query_view→data_access（预览族+物化覆盖）。planning 有界面零变化（test_planning_surface_is_bounded 绿）。
- **1.3 index.mjs 两例**：测试锚点漂移 + 注释撞禁字面量（均为字符串级扫描器假阳性模式）。示例名单段恢复 `e.g.,` 逗号标记（#556 门锚点，示例名 finalize_display 在活 registry 可解析）；ADR-0288 注释段改写不含 `--no-builtin-tools`（#1028 契约：旗标属 pi_rpc_client）。扩展语义零变化。
- **1.4 preview schema `{"type": ["object"]}`**：测试过期。ADR-0335：vendor makeStrictJsonSchema 对象闭合闸要求 `type==="object"` 字面量全等，单元素数组与单值语义全等（JSON Schema 2020-12 §6.1.1）。断言钉数组形状。
- **1.5 幽灵命令 steer**：扫描器假阳性。steer 是 Pi RPC 控制面指令（bridge.rpc.issue），不经 dispatcher/前端 catalogue，登记清单会要求前端实现 steer 执行体并破坏 catalogue-contract 双向锁定。局部变量 `command`→`pi_control`，台账/SSE 的 `"command"` 键与值语义不变。不给扫描器加豁免（弱化 #535）。
- **同域 governance（misdeclaration 20>17）**：20 例中 15 例为定钉树既有（≤17 达标面），新增 5 例中 4 例是 descriptor 误标（publication_inspect/prepare/validate `stats`→`report`、continuation_inspect `text`→`json`——均为诚实类型且与族 derived face 对齐，修声明）；survey_samples（geojson_fc vs survey_sampling 族 stats_table）为真冲突，留在 16≤17 棘轮内披露，不为变绿改声名。

## D9. WP4 批（事件循环卸载，4 例）

- **590_592 `_FakeRedis` 缺 pipeline**：测试桩过期（产品 P2 并发写回经 WATCH/MULTI/EXEC 事务）。补保形 `_FakePipeline`（watch/get/multi/set/execute），测试驱动真实回退路径。产品不变。
- **386 login kdf `None==1`**：测试过期（登录计数改 DB 侧原子自增 coalesce+1 + synchronize_session=False，不回写 ORM 对象——并发安全契约）。桩在 refresh 按真实 DB 语义回填；断言不变。另 `db.add` 改同步 Mock（AsyncMock 产生未 await 协程 = RuntimeWarning 噪音）。
- **386 workflow engine 404**：测试过期（项目写校验卸线程后 ProjectService 引用在 `_project_route_helpers` 命名空间，patch 打偏）。patch 移位。
- **565 未使用 Depends(get_db) ×9**：产品回归（双连接浪费，#565 契约）。AST 复核零使用后移除参数；4 处直接调用测试同步新签名（lifecycle_v2 的 `_ExplodingDb` 哨兵意图改由 #565 AST 守卫在签名层强制）。
