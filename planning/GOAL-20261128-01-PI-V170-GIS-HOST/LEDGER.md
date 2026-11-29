# Progress（阶段流水账）

## 2026-11-28 Phase 0 完成
- [x] remote 核实（WindWang2/webgis-ai-agent）；status/worktree/branch 快照取证
- [x] `git fetch origin --prune`；origin/master c8d27ebb2；vendor/pi gitlink 160000 ef4a1cfc
- [x] PR 排重：open 0 条；merged 近 60 条审阅；无 v1.7.0 升级在途线
- [x] worktree `/home/kevin/projects/webgis/webgis-pi-v170-gis-host-20261128`（分支 zcode/goal-pi-v170-gis-host-20261128 = origin/master c8d27ebb2）
- [x] planning 目录 + task_plan/findings/overlap/progress/acceptance/review 六件套
- [x] 上游裁决双源核实：releases/latest + ls-remote → v1.7.0 fb0fe8235（lightweight，非 prerelease）
- [x] 协议文档 4 件 v1.6.1→v1.7.0 逐字节一致（零 wire 漂移）
- [x] vendor 子模块 checkout fb0fe8235
- [x] .venv（Python 3.12 + requirements.lock）建成
- [x] 子 Agent A（上游协议深查）/ B（宿主接线+构建基线）启动；重任务锁约定 /home/kevin/projects/webgis/.webgis-heavy.lock

## 进行中
- [x] A findings 回填 → 矩阵 §4.6 裁决已写入（C1–C24 零漂移 + C25–C32 逐条 + 能力快照 +2）
- [x] ADR 0307 落盘（allocator 分配；ownership watermark → 307）
- [x] pi_compat 能力快照 +2（MODELS_JSON_DIAGNOSTICS / AGENT_DIR_FLAG @v1.7.0）+ 单测边界 + 活体哨兵 v1.7.0
- [x] WP3 实现：`classify_stderr_diagnostic` 纯分类器 + snapshot typed 分桶 + SessionRuntimeResponse.vendor_diagnostics + 单测
- [x] doctor check_rpc 追加 C25 诊断探针（能力门控，免 stub 启动探针）
- [x] J1/C26 契约测试落盘（真实 v1.7.0 rpc-entry 手动实验先行：J1=警告3行+prompt诚实失败+零误执行；C26=无env纯flag全turn settle）
- [x] vendor v1.7.0 构建成功（manifest pin fb0fe8235 / entry 180309a8abcad75d；首跑 packages/ai generate-models 失败一次，重试过——J6 复现性观察项）
- [x] doctor extension 域 PASS（v1.7.0 vendor 上扩展干净加载注册 2 工具）
- [ ] 环境债：uv 全量重装中（ENOSPC 清缓存后重下 4.8G+）；装完重跑 doctor 六域 + 契约测试
- [ ] 旧 pin v1.6.1 对照环境（复用兄弟线已构建 v1.6.1 产物只读探测）
- [ ] WP2 恢复语义测试补强 / WP4 dump 负例与 fault-injection / WP5 旅程

## 2026-11-29 门禁与提交（Phase 2/3 完成）

- [x] venv 纠正安装完成（`uv pip install -c requirements.lock -r requirements-dev.txt`；根因=缺 `-c` 约束时按 ranges 重解析重下 CUDA 轮子 + 首轮 lock 安装与 ENOSPC 竞争致半安装）
- [x] pi_doctor 六域 PASS（vendor 域 WARN=gitlink 提交前预期 drift；**rpc 域 C25 探针 modelsJsonWarning=true**；surface 619 tools=含他线集成工具）
- [x] 契约 19/19 + golden 2/2 PASS；stub journeys PASS（133.8s）；g37 strict=0 下 PASS（baseline boot 阻塞甄别见 acceptance.md）；ruff All checks passed；新增单测 54/54
- [x] 表面纯净测试修复（允许集补 webgis_cartography_status）后绿
- [x] 语义提交 ×5：f985f52cf（gitlink+矩阵+ADR+runbook+watermark）→ dc6a8f186（能力快照）→ ffe1b268f（C25 投影+doctor 探针+契约文档）→ dc2fa7a30（契约车道+env 白名单）→ c1ddc45f4（planning 台账）
- [x] 提交后活体哨兵 24/24 绿（gitlink fb0fe8235 落库）
- [ ] J6 clean clone（后台：clone+github submodule fetch+build+doctor）
- [ ] Review C 两轮（Round 1 进行中）

## 2026-11-29 J6 与漂移收口

- [x] J6 clean clone 全链 PASS：clone（本线分支）→ submodule init（github canonical URL）→ build（BUILD_EXIT=0；clean-clone entry sha16 6c59868f≠主 worktree 180309a8=已知 esbuild 非字节级复现，矩阵已记观测性 WARN 不影响 pin）→ doctor **六域全 PASS 零 WARN**（vendor: pin ok v1.7.0-0-gfb0fe8235 / manifest consistent / capabilities 16/16）
- [x] api-docs 漂移：test_api_docs_drift 在集成 master 上本就红（#2290 runtime 端点、#2292 trajectory ×4、#2294 publications 段合并后未重新生成目录）→ 按 gen_api_docs.py 纪律原地刷新（813→831 operations，生成器原文输出）→ 3/3 绿（commit 08ebb8f6d）
- [x] g37 strict-manifest 基线修复提交（486da5a6a，g40/g44 同款惯例）；无外部 env 复跑绿
- [ ] Review C Round 1 → 修复 → Round 2

## 2026-11-29 独立审查 Round 1 处置（C：PASS-with-fixes，P0=0 / P1=1 / P2=1 / P3=6）

| 发现 | 处置 | 证据 |
|---|---|---|
| R1-P1-1 `vendor_diagnostics` 把 worker 级 stderr 环原始行投影给任意 owned 会话 | **改为 typed-only 投影**（未按字面加绑定门控——邻接路径取证表明门控不够，详见 acceptance「R1-P1-1 处置」）：`typed_projection()` 只出封闭词表结果（配置诊断块 + 计数）；原始行与 provider 状态码不出进程；不设会话绑定门控（进程级配置诊断，与 `provider_health` 同类） | `test_pi_stderr_diagnostics.py`（原始行/状态码/模型 id 不出投影）+ `test_session_runtime_view.py`（非绑定/绑定会话、桥缺席、环不可读）；ruff + import-boundaries OK |
| R1-P2-1 J6 clean clone 未跑 | 已跑：clone→submodule→build→doctor 六域全 PASS 零 WARN | acceptance.md「供应链」节；矩阵 §4.6 升级证据 |
| R1-P3-1 契约 §13 表面纯净集漏 webgis_cartography_status | 补齐，注明以测试允许集为准 | `docs/PI_RUNTIME_CONTRACT.md` §13 |
| R1-P3-2 文档计数/行号漂移 ×4 | runbook「14 项」→16；ADR「16+2」→16+3；矩阵 C30 `types.ts:490`→`packages/ai/src/types.ts:495`；「零 diff（仅版本 bump）」→「源码零 diff，仅 CHANGELOG 与版本元数据 bump」（主 Agent 复核：schema/agent 仅 CHANGELOG.md + package.json 变化）；矩阵 C20 加注「引入时 14 项；ADR-0307 扩至 16 项」 | 各文件 |
| R1-P3-3 PLAN diff 规模不可复现 | 改为可复现口径：coding-agent 整包 62 files +1497/−234（src 28 files +372/−135） | PLAN.md |
| R1-P3-4 doctor 探针 8s 预算偏紧 | 常量 `_MODELS_JSON_PROBE_BUDGET_S = 15.0`（watchdog + deadline 同值）；FAIL 文案提示重载机重跑 | `scripts/pi_doctor.py`；doctor 六域 PASS |
| R1-P3-5 哨兵在 PI_VENDOR_DIR override 下假红 | 先复现（v1.6.1 override → `'1.6.1' == '1.7.0'` 红）→ gitlink 断言保留，override 生效时带原因 skip | 复跑：1 skipped |
| R1-P3-6 ownership.json 丢 EOF 换行 | 补回；diff 仅剩 watermark 一行 | `git diff origin/master -- docs/integration/ownership.json` |

C 的上游声明抽查与本线一致（零冲突）；C 的 P3-6 后半（vendor 侧 `.build-manifest.json` 未入子模块 ignore）按 C 裁定不改——属上游仓库，超出「vendor 只动 gitlink」边界。

## 2026-11-29 独立审查 Round 2 处置（C：PASS-with-fixes，P0=0 / P1=0 / P2=1 / P3=6）

C 对 R1-P1-1 偏离处置（typed-only、不加绑定门控）的裁定：**接受，且强于其 Round 1 的字面修复建议**；R1-P1-1、R1-P2-1（J6，C 独立重跑全链）均 closed。

| 发现 | 处置 | 证据 |
|---|---|---|
| R2-P2-1「区分失败类别」未 typed 落地 | ① `models_config` 块加封闭词表 `category`（`MODELS_JSON_CATEGORIES`：schema_invalid / parse_error / load_error / provider_composition / availability_refresh / unknown，逐项挂上游字面锚点；前四类均在真实 rpc-entry 上复现并进契约车道——`provider_composition` 由 C 在 Round 2/3 复现、主 Agent 随后补入契约；`availability_refresh` 仅源码锚定）。② 写「六类失败」权威面映射表（`PI_RUNTIME_CONTRACT.md` §13.1）。③ 核实映射时发现两处真实缺口并补齐：(a) `FailureKind` 无认证失败类别——401/403 落 `unknown`；404 落 `unsupported` 与能力不支持混同 → 在既有词表上加 `auth_failure` / `not_found`（**只改标签、路由中性**，逐字段测试锁定）；(b) **models.json 无效时客户端收到的是可重试的 `transport_error`**（`pi_send_error → transport_error ∈ RETRYABLE_ERROR_CLASSES`），文案还称"可能已部分启动；请重试" → vendor 明确拒绝（新子类 `PiVendorReportedError`）∧ 本代环里有配置块 → `pi_models_config_error → config_error`（不可重试），文案如实；无证据一律沿用 `pi_send_error`；与 `pi_prompt_handled` 同款观测面拆分（rt_ev / SSE 细类，kernel 缝合面粗类不改签名）；stderr 环改按 spawn 代重置，杜绝陈旧配置块误判 | `test_pi_stderr_diagnostics.py`（类别词表表驱动）；`test_pi_integration.py`（流式正例 / 无证据负例 / 分类器契约）；`test_model_runtime_v2.py`（分类 + 路由中性）；`test_error_taxonomy.py`；`test_pi_rpc_client.py`（子类 + 按代重置）；`test_pi_provider_fixture_gate.py` 401 用例改为断言 `auth_failure` |
| R2-P3-1 parse 类首行带 JSON.parse 源码片段 | 块内**取消自由文本通道**：`message` 字段移除，锚点行只出正则提取的 token（解析位置 / errno / provider id），其余文本丢弃 | `test_parse_error_keeps_position_token_drops_source_snippet`；契约 `test_v170_typed_projection_eats_real_vendor_stderr_bytes`（真实 vendor 字节，字面值零命中） |
| R2-P3-2 FORCE_COLOR 下 detail 丢失 | 投影前对每行剥 ANSI；纯 ANSI 的"空行"不计入 `window_lines` | `test_force_color_lines_are_unwrapped` |
| R2-P3-3 续行按前缀放行任意 `- `/`File: ` 行 | 续行改按形态校验：`schema_invalid` 块只接纳 `- <path>: <msg>`（path 为无空白无冒号的 token）；其余类别不接纳条目；`File:` 行只出常量 `File: <path>`。提交说明 a88c69246 中"arbitrary stderr cannot be laundered"措辞强于当时的实现——不改写历史，在此更正：**形态校验把面收窄到 typebox 条目形态，不是来源认证** | `test_foreign_dash_and_file_lines_do_not_enter_block` / `test_file_line_projects_constant_only` |
| R2-P3-4 describe 回退测试 override 假红 | 期望值取自被解析的 vendor root 自身的 describe；无 tag 可 describe 时 skip | 两个兄弟 checkout 复跑：有 tag → 1 passed + 1 skipped；无 tag → 2 skipped（此前 1 failed） |
| R2-P3-5 文档残留 | 矩阵 C19「断言 1.6.1」→ 随 pin 推进的表述；C32 行号 `:4662-4670`（对照 vendor 实体）；计时口径在各台账标注 `--no-cov` / 带 coverage | 各文件 |
| R2-P3-6 复审请求未披露的两个提交 | 属我方请求的披露不完整（称"新增两个"实为四个）；内容经 C 核实无问题。后续复审请求列全提交 | 本轮 Round 3 请求 |

C 的建议「补一条真实 stderr 字节 golden」已落地为契约测试（真实 rpc-entry → 真实 `_read_stderr` → `typed_projection`，三类形态；独立核实非空转：三形态合计 2.3s，无超时等待）。

### 本轮新增的基线失败甄别（非本线引入）

- `tests/unit/test_sse_contracts.py::TestVocabulary::test_vocabulary_covers_every_emitted_event`：`attachment_receipt` / `model_status` / `turn_context_receipt` 三个已发射事件类型不在 `CHAT_EVENT_TYPES`。**基线复现**：在临时 worktree（detached @ `c8d27ebb2`，用后即删）同命令同报错。三个事件来自他线（G36/G37/G43），本线未新增任何事件类型 → 不代改（涉及前端事件契约），移交引入线。
- C 的邻接观察与本线 Round 1 甄别一致：集成 master 上生产 app 在默认 `GIS_MANIFEST_STRICT=1` 下无法启动（14 条 `capability_id_dangling`，均他线工具），本线 J3 证据在 strict=0 下取得。

## 2026-11-29 独立审查 Round 3 处置（C：**PASS**，P0=0 / P1=0 / P2=0 / P3=5）

C 对两处范围扩大的裁定：(A) `FailureKind.AUTH` / `NOT_FOUND`——**接受，不越界**（路由中性属实、加性、披露齐全）；(B) `config_error`——**接受**，并用真实 vendor 端到端探针证实证据链成立；一处证据门需收窄。C 另确认：SSE 词汇表红为基线既有；浏览器证据披露"诚实且充分"。Round 2 的 1 条 P2 + 6 条 P3 全部 closed。

| 发现 | 处置 | 证据 |
|---|---|---|
| R3-P3-1 `config_error` 证据门放行了 `availability_refresh` / `unknown`（会把 vendor 的**瞬态** prompt 拒绝标成"重试无用"） | 证据门收窄为 `MODELS_JSON_PROMPT_BLOCKING_CATEGORIES` = {schema_invalid, parse_error, load_error, provider_composition}；另两类沿用 `pi_send_error`。主 Agent 在等待 Round 3 期间独立读 vendor `agent-session.ts:2177-2275` 得出同一结论（瞬态拒绝：压缩进行中 / "Agent is already processing" / 扩展 input handler 抛错 / OAuth 网络不可用） | `test_prompt_send_failure_evidence_gate_excludes_non_blocking_categories`（六类逐一） |
| R3-P3-2 stderr 读循环未绑定所属代的环对象（lazy respawn 不先 stop 旧读循环，迟到行可落新环） | `_read_stderr(proc, *, ring=...)`；`start()` 创建读循环时显式传入本代环 | `test_stderr_reader_records_into_its_own_generation_ring` |
| R3-P3-3 低报 `provider_composition` 的证据 | 更正陈述：前四类均已在真实 rpc-entry 复现；把"自定义 provider 缺 baseUrl"形态补进真实字节契约车道；仅 `availability_refresh` 为源码锚定 | 契约 `test_v170_typed_projection_eats_real_vendor_stderr_bytes` 四形态 |
| R3-P3-4 非流式正例无端到端测试；§13.1 未注明细类仅流式可达 | 补非流式正例（rt_ev 记 `pi_models_config_error`，prompt 照旧抛 PiRpcError）；§13 / §13.1 注明非流式 HTTP 面仍为 502 | `test_prompt_nonstream_config_error_records_fine_class` |
| R3-P3-5 J2 浏览器一步为组合证据 | 本地搭集成装配做新旧 pin A/B：Pi 宿主段（三个原生工具 → MapSpec → 结果图层与产品外壳显示）跑通且与 pin 无关；专题图本体与图例未渲染（脚本止于产品组装），缺口保留并移交。探针存档 `tools/j2_integrated_browser_probe.py` | acceptance「J2 集成浏览器运行」节；`.scratch/browser_j2_integrated3_{NEW,OLD}.log`、`.scratch/j2_integrated_final_state.png` |

## 2026-11-29 Round 3 的 P3 处置与 J2 集成浏览器运行

- R3-P3-1..4：见上表对应行（commit `f8ce0be6c`）。
- R3-P3-5（J2 浏览器一步）：在本地搭了集成装配并做新旧 pin A/B，结果与边界如实记在 acceptance「J2 集成浏览器运行」节——Pi 宿主段跑通且与 pin 无关；专题图本体与图例未被脚本化流程驱动到，缺口保留并移交。
- 附带发现 j15 real 档为基线失败（两个 pin 一致；nightly stub 直接按名调用 deferred 工具），移交。

## 2026-11-29 独立审查 Round 4 处置（C：PASS-with-fixes，P0=0 / P1=0 / P2=1 / P3=3）

Round 3 的 5 条 P3 全部 closed；四个阻断类别（含 `provider_composition`）经 C 确认满足「重试无用」门槛（宿主 models.json 恒为单 provider `BUNDLED_PI_PROVIDER="webgis"`）；J2 披露被裁定为诚实。

| 发现 | 处置 | 证据 |
|---|---|---|
| R4-P2-1 入库的证据探针不可执行，且不是产生证据的那份代码（批量替换把 ingest 子进程代码串里的 `print` 换成了仅父进程存在的 `_LOG`；硬编码本 worktree 路径；文档串仍写「not committed」） | 重写探针：`REPO_ROOT` 由 `__file__` 推导；子进程代码串用 `print`；运行时打印 vendor 身份；读数与截图随产物目录留存（`J2_PROBE_ARTIFACTS_DIR`）。**按文档用法在两个 pin 上重跑**，均 `1 passed, 1 xfailed` | `.scratch/j2_probe_{NEW,OLD}.log`、`.scratch/j2_{NEW,OLD}/readings.log`（含 `PROBE_VENDOR_IDENTITY`） |
| R4-P3-1 按设计失败的用例未标注期望失败；截图排在必败断言之后 | 拆为「proven scope」通过用例 + 「legend gap」用例；后者只在运行**到达图例断言**时才 `pytest.xfail`（更早的失败保持红；图例一旦渲染则 `pytest.fail`）；截图与地图读数移到图例断言之前 | 探针 `test_j2_integrated_{proven_scope,legend_gap}` |
| R4-P3-2 台账对 OLD pin「飞到成都 / 点位渲染」的陈述超出留存证据 | 探针记录地图读数（坐标 / 比例尺 / 图层计数）与 vendor 身份；acceptance / PR_BODY / PLAN 改为「两 pin 在已执行范围内一致；飞到成都与 revision 2/3 为时序可变项（只记录不断言）；A/B 只对已执行范围负责，『与本 PR 无关』的依据是 diff 未触及前端与产品流程代码」 | acceptance「J2 集成浏览器运行」节 |
| R4-P3-3 `exec` 复用 `_DRIVER_SOURCE` 的耦合与进程内副作用 | 接受（证据存档、非维护资产）；已在文件头注明副作用与「一次只跑一个探针」 | 探针 docstring |

重跑中还暴露并修掉一个探针自身的缺陷：脚本化 stub 的步进计数器按「消息键 × stub 进程」计，模块级 fixture 让两个用例共用 stub，第二个用例拿到的脚本位置已到末尾；改为给图例用例使用别名消息键（同脚本、独立计数器）。该缺陷第一次是被新加的「到达图例断言才算 xfail」检查拦成红色的，没有被 xfail 掩盖。

## 2026-11-29 独立审查 Round 5 处置（C：**PASS**，P0=0 / P1=0 / P2=0 / P3=3 且均为可选）

C 在两个 pin 上按文档用法原样实跑入库探针（均 `1 passed, 1 xfailed`，退出码 0；`readings.log` 自报被测 vendor），Round 4 的 1 条 P2 + 3 条 P3 全部 closed，并裁定「可以推送并创建 PR」。C 另用去掉别名的 scratch 变体重跑，实证了「第二个 journey 未到达图例断言被判 `1 failed`、没有被 xfail 掩盖」与别名键方案的恰当性。

| 发现 | 处置（提交后按文档用法在两个 pin 上重跑，均 `1 passed, 1 xfailed`） |
|---|---|
| R5-P3-1 图例检测是瞬时计数，对「稍后渲染」不敏感 | 改为 20s 有界轮询后再判定；等待前后各留一张截图（`legend-gap.png` / `legend-gap-verdict.png`）。结论口径改为「20s 有界等待内未渲染」，两 pin 均 `PROBE_LEGEND_COUNTS=[0,0,0]` |
| R5-P3-2 `proven scope` 用例名声称「产品外壳显示」但只记录不断言 | 补断言：地图标题「成都小学分布」与「设计方案候选」面板标题可见（20s 自动重试）；两 pin 均通过 |
| R5-P3-3 nit：`PROBE_ARTIFACTS` 读数在 handler 移除后才记录 | 挪到 handler 挂载后；已进 `readings.log` |

## 2026-11-29 独立审查 Round 6（C：**PASS**，P0=0 / P1=0 / P2=0 / P3=0）

Round 5 的三条可选 P3 全部 closed；C 再次在两个 pin 上按文档用法原样实跑入库探针（各 `1 passed, 1 xfailed`），台账与代码、读数一致，未见过度陈述；裁定「可以推送并创建 PR」。审查闭环：六轮，P0 全程为 0；P1 在 Round 2 清零；P2 在 Round 3 清零（Round 4 的 1 条 P2 于 Round 5 关闭）；P3 于本轮清零。
