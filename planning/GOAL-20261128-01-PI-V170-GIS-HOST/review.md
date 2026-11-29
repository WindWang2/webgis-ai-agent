# Review（独立审查 C 的两轮记录）

> C 在实现完成后介入：阅读原始 GOAL、基线、每个 commit 与完整
> `git diff origin/master...HEAD`，不允许只看主 Agent 摘要。

## Round 1（待 C 介入）

- [x] 范围：vendor gitlink/矩阵/ADR/能力快照/C25 投影链/J1/C26/表面纯净/env 白名单/doctor 探针/文档
- [x] 领域正确性：分类词表封闭性、能力快照唯一映射点、floor 不动裁决
- [x] 权限/注入/资源：脱敏链（redact_paths→snapshot→API 面）、OSC7577/env 白名单、无凭据泄露
- [x] 竞态/状态一致：snapshot 派生式分桶（无第二状态）、endpoint 桥缺席语义
- [x] 失败恢复：J1 负例诚实性、C25 能力门控降级
- [x] 测试真实性：探针测试是否真实跑过 vendor（非 mock 冒充）
- [x] 兼容性/跨线冲突：共享文件（schema/session_model_views）改动最小性

### C 的审查方法与实测记录（2026-11-29）

- 亲自读 5 commit（f985f52cf…c1ddc45f4）+ 完整 `git diff origin/master...HEAD`
  （24 files，+1562/−36）；上游声明逐条对照 vendor/pi 实体（checkout 头 =
  `fb0fe8235`，`git describe`=v1.7.0）核实，未采信主 Agent 摘要与台账结论。
- 必查清单 13 项全部执行；实测：单测 54 passed（3 个新增/改动文件）；
  `test_pi_vendor_contract.py` **19 passed**（flock 重锁实跑 205.9s，真实
  rpc-entry + stub LLM，非 mock）；`test_pi_schema_coercion_golden.py` 2 passed；
  `test_session_runtime_view.py` 4 passed（回归）；`pi_doctor.py` 六域全 PASS
  （version 1.7.0 entry_probe、capabilities 16/16——rpc 域 PASS 即 C25 探针
  路径真实跑过，探针失败会 FAIL）。
- P1-1 用最小复现脚本实证（见该条 evidence，非推测）。

### 发现清单（Round 1）

#### R1-P1-1 vendor_diagnostics 投影缺 R1-P1-1 绑定门控 → 跨会话 stderr 环泄露

- **severity**: P1（owner 边界/越权；GOAL WP2 隔离纪律 + 本端点既有 R1-P1-1
  判例均要求 worker 级数据对非绑定会话拒答）。
- **evidence**:
  - `app/api/routes/session_model_views.py:318` 先取 bridge（池默认 size=1 时
    `bridge_for_session` 对**任意** session_id 返回同一个 singleton，
    `app/agent_pi_bridge.py:4636-4646`）；`:328` 起 vendor_session_stats 对
    `bound != session_id` 拒答（R1-P1-1 既有判例，有测试
    `tests/unit/test_session_runtime_view.py::test_runtime_vendor_stats_rejects_unbound_or_foreign_session`）；
    但新增块 `:356-368` **只判 `bridge is not None`**，无 bound/active 检查，
    把 worker 进程级 stderr 环（≤64 行原文投影 + typed 分桶）返回给任意
    owned 会话。环内容含其它会话 turn 的 provider-obs 状态行与其余 stderr
    诊断（record() 对所有 stderr 行入环，`app/services/chat/pi_rpc_client.py:1003`）。
  - 实证复现（stub bridge `_bound_gis_session_id="someone-else"`，环内两条
    他人会话诊断行，直接调用 `get_session_runtime("s-rt3", …)`）：
    `vendor_session_stats = {'available': False, 'reason': 'session_not_bound'}`
    而 `vendor_diagnostics = {'total_lines': 2, 'recent': ['Warning: models.json
    error: other-tenant-provider-quota-exhausted', '[webgis-tools][provider-obs]
    status=401 …], 'kinds': …, 'models_config': …}` —— 同一响应内自相矛盾：
    stats 拒答、diagnostics 照发。复现命令：以
    `tests/unit/test_session_runtime_view.py:152` 的 `_StubBridge` 形状 +
    `bridge.rpc.stderr_diagnostics = PiStderrDiagnostics()`（预 record 两行）
    monkeypatch `app.agent_pi_bridge.get_pi_bridge` 后调用端点即可（C 已跑通，
    建议修复时将此形状固化为负例测试）。
  - 脱敏（redact_paths+sanitize+200 截断）不能作为豁免理由：内容仍是他人
    会话/provider 路由的诊断事实（模型 id、状态码、扩展错误文本）。
- **fix**: `:357` 门控改为与 vendor_session_stats 同判据：
  `if bridge is not None and getattr(bridge, "_bound_gis_session_id", None) == session_id`
  才投影环；不满足时返回诚实空/降级（如 `{"available": False, "reason":
  "session_not_bound"}`，与 vendor_stats 风格一致——**不要**伪造成 `{}` 冒充
  「无诊断」）；桥忙（`_active_turn_sid` 属他会话）同理。并补两条端点级测试：
  ①非绑定会话拒答负例（镜像既有 R1-P1-1 测试）；②桥缺席 honest-empty 正例
  （当前 `bridge=None → {}` 路径无测试）。

#### R1-P2-1 GOAL WP5-J6（clean clone 端到端）未执行

- **severity**: P2（GOAL 明列 WP5 验收项 + 矩阵 §4.6「升级证据」自列门禁；
  台账已诚实标注待跑，非隐瞒）。
- **evidence**: `planning/GOAL-20261128-01-PI-V170-GIS-HOST/acceptance.md:80`
  「- [ ] clean clone 端到端（J6）：待跑」；矩阵 §4.6 升级证据节列有
  「J6 clean clone + vendor build + doctor + 升级/回退兼容」。本线是供应链
  门禁（fresh clone → submodule 拉取 pin → build → doctor），其余车道均在
  本 worktree 跑过，唯独该路径未验。
- **fix**: 合并前按 runbook §5（`git clone … && git submodule update --init
  vendor/pi && bash scripts/build-vendor-pi.sh && python scripts/pi_doctor.py`）
  实跑一遍并回填 acceptance.md；若裁决延后，须在矩阵/LEDGER 记裁决与理由，
  不得留空勾选框进 PR。

#### R1-P3-1 PI_RUNTIME_CONTRACT §13 记录的表面纯净允许集与测试不一致

- **severity**: P3（契约文档错述安全锁的实际内容）。
- **evidence**: `docs/PI_RUNTIME_CONTRACT.md` §13（约 :218）写「锁定 toolsAdded
  ⊆ {webgis_map_intent, webgis_execute, tool_search, codemode}」——4 元素；
  实际测试断言 5 元素（含 `webgis_cartography_status`）：
  `tests/integration/test_pi_vendor_contract.py:1305-1309`（
  `test_v170_surface_exposes_no_image_generation_tools`）。
- **fix**: §13 补 `webgis_cartography_status`，或注明「dump 投影工具集以
  测试允许集为准」。

#### R1-P3-2 文档计数/引用漂移（4 处）

- **severity**: P3。
- **evidence/fix**:
  - `docs/agent-runtime/pi-upgrade-runbook.md` §0 术语表仍写「能力快照
    （14 项封闭词表）」——本线 +2 后为 16（同文件本次已更新 pin 行，属漏改）。
  - `docs/adr/0307-…md` Consequences「vendor contract（16 既有 + 2 新增探针）」
    ——实为 16 既有 + **3** 新增（J1/C26/表面纯净，总 19；与矩阵 §4.6
    「19/19 PASS（16+3）」自相矛盾）。
  - 矩阵 C30「usage 新字段 `imageOutput`（types.ts:490）」——实际声明在
    `packages/ai/src/types.ts:495`（`imageOutput?: number`），路径含糊且行号
    不准（coding-agent 的 extensions/types.ts 无此字段）。
  - 矩阵 §4.6 与 ADR-0307 决策 §1 措辞「packages/schema、packages/agent 源码
    **零 diff**（仅版本 bump）」——实测两包各有一份小 diff（CHANGELOG +
    package.json 版本 1.6.1→1.7.0 与依赖版本，`git diff ef4a1cfcc fb0fe8235
    -- packages/schema` = 24 行；packages/agent = 35 行）。语义上「源码零
    diff」成立，但字面「零 diff」不成立，建议改写为「源码零 diff，仅版本
    元数据 bump」。

#### R1-P3-3 PLAN.md「coding-agent src 46 files +1153/-488」不可复现

- **severity**: P3（台账数字准确性；不影响升级裁决——裁决依据的零 diff 证明
  C 独立复核为真）。
- **evidence**: `planning/…/PLAN.md:11`。实测各口径均不匹配：
  `packages/coding-agent/src` = 28 files +372/−135；含 test 全包 = 62 files
  +1497/−234；排除 test = 41 files +548/−194。同台账 EVIDENCE.md:17 写
  「coding-agent 62」（与含 test 口径一致，正确）。其余规模声明 C 已逐项复核
  全部吻合（781 commits / 1400 files / +115317/−23832 / apps 900 /
  packages/chord 344）。
- **fix**: 改为可复现口径（建议 62 files +1497/−234 并注明含 test）。

#### R1-P3-4 doctor C25 探针 8s 预算含 node 冷启动，重载机可能误 FAIL

- **severity**: P3（uncertain——本次实测通过；风险在并行 5 线/冷缓存场景）。
- **evidence**: `scripts/pi_doctor.py:523,526`（watchdog 8s + readline deadline
  8s，从 Popen 起算，含 node 启动 + 模块加载）。同文件既有探针用 10s
  （:581），本探针更紧。
- **fix**: 与既有探针取齐（10–15s）或 `PI_DOCTOR_PROBE_TIMEOUT` 环境可调；
  误 FAIL 时 doctor 提示「重跑一次再判」。
- **验证方法**: 在 `bash scripts/build-vendor-pi.sh` 后清 node 缓存/高负载下
  跑 `python scripts/pi_doctor.py` 观察 rpc 域是否假 FAIL。

#### R1-P3-5 活体哨兵测试在 PI_VENDOR_DIR override 场景会红（uncertain，先行模式继承）

- **severity**: P3（uncertain；哨兵语义是「本 checkout 真相」，override 属
  开发场景，影响面 = 单测车道在 override 下的可用性）。
- **evidence**: `tests/unit/test_pi_vendor_capability_snapshot.py:352-371`
  （`test_this_checkout_is_gitlink_at_v170`）：`_expected_pin()` 读超项目
  gitlink（恒 fb0fe8235），但 `pi_vendor_identity()` 经 `_vendor_root()`
  尊重 `PI_VENDOR_DIR`（`app/services/chat/pi_compat.py:531` + `:421-427`）——
  override 指向旧 checkout 时 `observed_version` 断言（== "1.7.0"）失败。
  v1.6.1 时代同构（非本线引入的模式缺陷，本线仅随 pin 推进）。
- **验证方法**: `PI_VENDOR_DIR=<任一 v1.6.1 checkout>/vendor/pi .venv/bin/
  python -m pytest tests/unit/test_pi_vendor_capability_snapshot.py -k
  test_this_checkout -q`，预期红（若如此则建议哨兵在 override 生效时
  skip + 原因标注，而不是红）。

#### R1-P3-6 小项：ownership.json 丢 EOF 换行；vendor 构建清单致超项目 status 长期脏

- **severity**: P3（卫生项）。
- **evidence**: `docs/integration/ownership.json` diff 末尾 `\ No newline at
  end of file`（本次提交引入）；`vendor/pi/.build-manifest.json` 未入子模块
  `.gitignore`（`git -C vendor/pi check-ignore` = 未忽略），超项目
  `git status` 恒显示「未跟踪的内容」（runbook 已声明 manifest 不入 git，
  属既有设计——仅记录，不要求本线修）。
- **fix**: ownership.json 补换行；vendor 侧 ignore 属上游仓库改动，超出
  「vendor 只动 gitlink」边界，不改，接受现状即可。

### 已核验为真的关键声明（抽查记录，与主 Agent 声明零冲突项）

1. **vendor gitlink**：mode 160000 保持、SHA=`fb0fe823539f6d04850f6e34748c01f
   01f212e1f`、`.gitmodules` canonical URL 未动（diff 空）、vendor 无 tracked
   源码改动（`git -C vendor/pi status --porcelain` 仅 `?? .build-manifest.json`）。
2. **协议四文档 v1.6.1→v1.7.0 逐字节一致**（json/rpc/rpc-extension-ui/
   rpc-commands.md，`git diff ef4a1cfcc fb0fe8235 -- …` = 空）；`modes/rpc`、
   `agent-session-runtime.ts`、`agent-session.ts`、`session-manager.ts`、
   `core/extensions/types.ts` 零 diff（逐一实测）。C1–C24 保持裁决成立。
3. **C25 上游锚点**：`agent-session-services.ts:199` warning push（「194-200」
   窗口准确）；`diagnostics-stderr.ts:6-11` `Error: /Warning: ` 前缀；启动
   （main.ts:974/983/1011）+ rebind（rpc-mode.ts:318-321）两时机落 stderr；
   type:error 才 `process.exit(1)`（main.ts:1013-1019）→ warning 不致命。
4. **C26**：`agent-dir-arg.ts:19-23` 只 setenv（tilde+resolve，无存在性校验）；
   `main.ts:610-615` 在 mode 分发前改写 env（声明窗口准确）。
5. **C27**：`takeProgramResumeToken`（program-resume.ts:35-39）在 main.ts:619
   mode 分发前自删 `OSC7577_TOKEN`（所有模式）；reporter 仅 interactive
   （interactive-mode.ts:732-736）；宿主 app//frontend 零消费（rg 空）+
   env 白名单负例测试。
6. **C30**：codemode `models.generateImages` 是沙箱全局
   （`extensions/codemode/execute.ts:870` 以 `"models.generateImages"` 键注入，
   非注册工具）；宿主零消费。
7. **分类器/snapshot**：`_MODELS_JSON_ERROR_RE`（pi_rpc_client.py:273）锚定
   `^(Error|Warning): models\.json error:( .*)?$`，DOTALL、ANSI 剥离、bytes
   解码、前缀词表封闭（models_config_invalid/provider_status）、200 截断；
   仿真前缀（models/settings.json error）正确拒绝（有单测）。snapshot 为
   派生分桶（无第二状态），环序最新语义正确，每行重分类 ≤64 行 ×2 正则，
   开销可忽略；severity 原样透传（不升 fatal 不吞）。
8. **能力快照**：`_CAPABILITY_MIN_VERSION` 唯一映射点 +2（min v1.7.0）；
   v1.6.1 双 unsupported、v1.7.0 16/16、同基版本 prerelease 不等值授能、
   unknown → 全 unsupported、floor v1.5.1 未动——边界单测齐且实测绿。
9. **env 白名单**：实现（`_pi_subprocess_env`，exact+prefix+显式
   PI_ENV_PASSTHROUGH）与 4 个新负例语义一致；`PI_ENV_PASSTHROUGH` 语义与
   既有 F16 行为无冲突（PI_ 前缀本就放行该变量自身；点名才放大）。
10. **越界**：diff 未触碰 GIS 科学算法/制图验收/MapSpec CAS/migrations
   （migration_watermark 103 未动）/共享注册器；schema 仅 +1 加性字段；
    路由签名未变；ADR watermark 305→307 正确（0306 已被两条他线占用，
    origin/master 在案）；无凭据/内部路径泄露（测试中 /home/kevin 字样为
    redaction 负例断言专用假路径）；无无限重试；无新增 telemetry。

### Round 1 总裁决

**PASS-with-fixes**。

- P0：0；P1：1（R1-P1-1 vendor_diagnostics 越权投影，需修复 + 负例测试后
  方可合并）；P2：1（R1-P2-1 J6 clean-clone 未跑，合并前执行或显式裁决）；
  P3：6（文档/卫生/uncertain 项，可随 Round 2 顺带处理）。
- 升级本体（零漂移证明、C25/C26 消费、能力快照、契约车道、doctor、env
  白名单、OSC7577/image-gen 隔离）全部亲核为真且实测绿；唯一阻塞性问题是
  新增 API 投影的 owner 门控。

## Round 2（修复后复审，2026-11-29，HEAD `160e6cdf0`）

### C 的复审方法与实测记录

- 自 Round 1 基点 `c1ddc45f4` 之后实际有 **4** 个新提交（请求中只提及 2 个）：
  `486da5a6a`（g37 旅程 strict-manifest opt-out）、`08ebb8f6d`（api-docs 目录
  再生成）、`a88c69246`（typed-only 投影）、`160e6cdf0`（Round 1 follow-ups）。
  四个逐一读完；完整 `git diff c1ddc45f4...HEAD`（20 files，+877/−177）与
  `git diff origin/master...HEAD`（27 files，+2264/−38）均已过目。
- Round 1 文本被提交时未被改动（`git show 160e6cdf0 -- review.md` 无删除行）。
- 复审时工作区另有两处**未提交**的台账改动（`PR_BODY.md`、`overlap.md`：
  并行线 #2295/#2296/#2297 文件交集预检），无代码变化，不在本次复审范围。
- 上游对照一律读 vendor/pi 实体（`fb0fe8235`）；另用**真实 rpc-entry + 真实
  webgis-tools 扩展**跑坏 models.json 五种形态，原始 stderr 走真实
  `PiRpcClient._read_stderr()` 再看 `typed_projection()`（非手写模拟行）。

实跑（全部在 `160e6cdf0`，重命令经 flock 串行）：

| 门禁 | 结果 |
|---|---|
| `tests/integration/test_pi_vendor_contract.py` | 19 passed（207.5s） |
| PR_BODY 单测批次 8 文件 + `test_session_runtime_view.py` | 156 passed / 1 xfailed |
| `tests/test_api_docs_drift.py` | 3 passed（与上合并跑：159 passed / 1 xfailed） |
| `test_pi_schema_coercion_golden.py` | 2 passed |
| `PI_JOURNEY_E2E=1 test_pi_stub_llm_journeys.py`（J2） | 1 passed |
| `PI_JOURNEY_E2E=1 test_pi_g37_session_model_journeys.py` | 1 passed（driver 内 `setdefault` strict=0） |
| 同上，显式 `GIS_MANIFEST_STRICT=1` | 1 failed：`boot: app/bridge did not become ready`（基线阻塞复现，见下） |
| `scripts/pi_doctor.py`（主 worktree） | 六域全 PASS 零 WARN，16/16，exit 0 |
| **J6 独立重跑**：clone 本分支 → `git submodule update --init vendor/pi`（canonical URL，GitHub 新克隆）→ `build-vendor-pi.sh` → doctor | gitlink `160000 fb0fe8235`、子模块树净、BUILD_EXIT=0、doctor 六域全 PASS 零 WARN、exit 0 |
| ruff（全部改动 .py）、`check_import_boundaries.py` | All checks passed / OK |

### Round 1 发现逐条关闭状态

| Round 1 | 状态 | 独立核实依据 |
|---|---|---|
| R1-P1-1 跨会话原始 stderr 投影（P1） | **closed** | 用 Round 1 同一复现脚本打新 HEAD（非绑定桥 + 他会话 provider-obs/回退/扩展标记行）：`vendor_diagnostics` 仅余 `{available, window_lines, vendor_diagnostic_lines, models_config{severity,message,detail}}`；`status=401`/`provider-obs`/模型 id/`FOREIGN_RAW_MARKER`/`/srv/private` 在**整个响应 JSON** 中零命中；`vendor_session_stats` 仍 `session_not_bound` 拒答且未发 RPC。偏离处置的裁定见下节 |
| R1-P2-1 J6 clean clone 未跑（P2） | **closed** | C 独立重跑全链通过（上表）。entry sha16 三次构建三个值（主 worktree `180309a8…`、主 Agent clean clone `6c59868f…`、C 的 `62075d26a7511965`），lockfile sha16 三者同为 `2a2523fdeacf04cc`——与矩阵所记「esbuild 非字节级可复现」一致 |
| R1-P3-1 契约 §13 表面纯净集 | **closed** | §13 现列 5 元素，与测试允许集一致 |
| R1-P3-2 文档计数/行号 ×4 | **closed** | runbook 16 项、ADR 16+3、矩阵 C30 `packages/ai/src/types.ts:495`、schema/agent 措辞均已改；C 复核两包 diff 仅 CHANGELOG.md + package.json。同类残留另记 R2-P3-5 |
| R1-P3-3 PLAN diff 规模 | **closed** | 现为 62 files +1497/−234（src 28 +372/−135），与 C Round 1 实测一致 |
| R1-P3-4 doctor 探针预算 | **closed** | `_MODELS_JSON_PROBE_BUDGET_S = 15.0`（watchdog 与 deadline 同源），FAIL 文案加重跑提示 |
| R1-P3-5 哨兵 override 假红 | **部分 closed → 转 R2-P3-4（open）** | 哨兵在 override 下确已 skip（C 复现 `1 skipped`）；但同文件 `test_snapshot_falls_back_to_describe_when_probe_fails` 仍假红（C 复现 `1 failed`），修复不完整 |
| R1-P3-6 ownership.json EOF 换行 | **closed** | 对 master 的 diff 仅 watermark 一行，无 `\ No newline` |

### 对 R1-P1-1 偏离处置的裁定（typed-only，不加绑定门控）

**接受该偏离，且它强于 C 在 Round 1 给出的字面修复建议。** 理由：

1. C Round 1 建议的「`bound == session_id` 才投影」**不足以关闭这一类泄漏**：
   环是 worker 进程级累计状态，`_bound_gis_session_id` 只在 isolate 时变化
   （Round 1 C 已核实 `agent_pi_bridge.py:1673/:1645`），被绑定会话照样读到
   此前他会话的行。门控只能缩小暴露面。typed-only 把原始行从 API 面整体
   移除，才是对「类」的关闭。这一点是 C Round 1 修复建议的不足。
2. 剩余对任意会话可见的内容逐项看过：`window_lines` / `vendor_diagnostic_lines`
   只是计数（同响应里不设门控的 `provider_health` 已暴露更细的进程级聚合）；
   `models_config` 的 message/detail 是**进程级配置**诊断——models.json 由宿主
   在每次 spawn 时写入固定的 `PI_AGENT_DIR`（`pi_rpc_client.py:~840`），
   对所有会话同样生效。故**不需要**绑定门控，与主 Agent 的论证 (a)(c)(d) 一致。
3. 但 typed 块里仍有三处 C 认为不该原样出面或规则过宽的内容，按 P3 记在
   R2-P3-1/2/3——它们是「净化/规则」问题，不是「门控」问题。

### 重点验证项结论

1. **块续行规则**（`pi_rpc_client.py:423-428, 466-489`）：真实 vendor 五种
   形态（schema 非法 / JSON 语法错 / provider 组合错 / 文件不可读 / 带
   FORCE_COLOR）实测——前四种块都在真实后续行处正确终止（`Warning: No
   models available…` 或 `[webgis-tools] active surface…`），`File:` 行均
   脱敏为 `<path>`；矩阵所称「警告 3 行」属实。J1「进程存活」不依赖环境：
   坏 models.json 下 `session.model` 是占位 `unknown` 对象，`get_state` 正常
   应答、`prompt` 诚实失败。残留两条见 R2-P3-2、R2-P3-3。
2. **`_redact_for_api`**（`:283-288`）：链路为入环 `sanitize_error_msg →
   redact_paths → 截 200`，出投影 `URL 整体替换 → scrub_secret_strings`，
   与文档描述一致；URL/路径/OpenAI 形态与 GitHub token 形态均有测试且 C
   复核有效。发现一处不覆盖的形态，见 R2-P3-1。
3. **测试断言松紧**：`test_raw_lines_never_leave_process` 与端点 4 条对投影
   做**字典全等**断言，并在**整个响应 JSON** 上做标记行零命中——对「原始行/
   状态码/模型 id 不出响应」的证明是充分的，不松。未覆盖的只有下文三条
   P3 对应的形态（parse 片段、FORCE_COLOR、按构造放行的 `- ` 行），以及
   「宿主侧 typed_projection 从未在测试里吃过真实 vendor 字节」（现有测试
   全是手写行；C 本次手工实证通过，建议补一条真实 stderr 字节 golden）。
4. **doctor 预算 / 哨兵 skip**：预算常量改法无问题；哨兵 skip 本身正确，
   但同文件另一测试漏改，见 R2-P3-4。
5. **文档**：PI_RUNTIME_CONTRACT §13、矩阵 C25/C30/C20、ADR-0307、runbook、
   PR_BODY 与代码互相吻合，未发现新引入的事实错误；Round 1 未逐条核过的
   上游行号锚点（C25 `model-config.ts:60-61`、C26 `config.ts:637-648`、
   C29 `model-resolver.ts:21,52-53` / `compat-schema.ts:270` /
   `qwen-token-plan-individual.ts:22`、基线 `c8d27ebb2`、master gitlink
   `ef4a1cfc`）本轮补核全部属实。残留见 R2-P3-5。
6. **越界/凭据/无限重试/telemetry**：`c1ddc45f4...HEAD` 未触碰
   migrations/frontend/`app/lib/gis`；新增代码无 `while True`/重试循环；
   无 telemetry；无凭据形态字面量；`/home/kevin` 仅出现在 redaction 负例
   fixture。`require_owned_session` 仍在路由签名上；`/runtime` 无前端消费者。

### 新发现（Round 2）

#### R2-P2-1 GOAL WP3「区分失败类别」未以 typed 形式落地，且台账无裁决（Round 1 C 漏检，补记）

- **severity**: P2（GOAL 明列验收项；要么实现，要么显式裁决留痕）。
- **evidence**:
  - `PLAN.md:32`：「models.json typed warning → 宿主有界脱敏投影（**区分 6 类
    失败**）」；GOAL 要点「区分失败类别」。
  - 代码只有一种 kind，块形状恒为 `{severity, message, detail}`
    （`pi_rpc_client.py:466-489`），没有 category 字段。类别只存在于
    `message` 的上游自由文本前缀里——真实 vendor 实测 4 种 + 源码 2 种：
    `Invalid models.json schema:` / `Failed to parse models.json: …` /
    `Failed to load models.json: …` / `Provider "<id>": …`（组合错）/
    `Availability refresh: …` / 内层 `Unknown schema error`。
  - 没有任何测试枚举类别；LEDGER / acceptance / PR_BODY 对「6 类」只字未提
    （既没说做了，也没说裁决不做）。内部 kind 名 `models_config_invalid`
    还把组合错/可用性错一并装进去（未出面，仅命名失准）。
  - 复现（纯函数，无需 node）：
    ```python
    from app.services.chat.pi_rpc_client import PiStderrDiagnostics
    for line in ('Warning: models.json error: Invalid models.json schema:',
                 'Warning: models.json error: Failed to parse models.json: x',
                 'Warning: models.json error: Provider "webgis": y'):
        r = PiStderrDiagnostics(); r.record(line)
        print(sorted(r.typed_projection()['models_config']))
    # 三行输出相同：['detail', 'message', 'severity']
    ```
- **影响**: API/前端/doctor 想按类别分支只能对上游自由文本做子串匹配，
  而矩阵自己声明上游文本形态需锚点才可依赖；这与本线「封闭词表」的纪律
  不一致。
- **fix**: 块内加 `category`，封闭词表、逐项挂上游字面锚点：
  `schema_invalid | parse_error | load_error | provider_composition |
  availability_refresh | unknown`；用上面 6 条真实首行做表驱动测试；
  §13 / 矩阵 C25 写明词表。若裁决不做，须在 LEDGER 与 acceptance 写明
  「message 自由文本即类别载体」的理由，不能让验收项无声消失。
  该字段也是 R2-P3-1 的自然修复点。

#### R2-P3-1 parse 失败类的首行消息携带 models.json 源码片段，净化链不覆盖

- **severity**: P3（宿主生成路径不可达；属加固 + 文档表述过宽）。
- **evidence**（真实 vendor，Node v24.21.0）：临时 agent dir 写入
  `{"…"apiKey":: "TOPSECRETVALUE1234567890"…}`（语法错紧挨 key 值），启动
  `--mode rpc --no-session --no-extensions`，stderr 实得
  `Warning: models.json error: Failed to parse models.json: Unexpected token
  ':', ..." "apiKey":: "TOPSECR"... is not valid JSON`；`typed_projection()`
  的 `message` 原样带出 `"apiKey":: "TOPSECR"`（值的 14 个字符穿过整条链）。
  根因：Node 的 `JSON.parse` 报错内嵌 ~20 字符**源码片段**；
  `sanitize_error_msg` 的 `_KEY_VALUE_SECRET_RE` 要求 `key[=:]value` 相邻，
  JSON 形态的 `"apiKey": "…"` 永不命中；`SECRET_STRING_PATTERNS` 不含非
  OpenAI 形态（`AIza…`、`gsk_…`、`xai-…`、JWT 等）。纯函数复现：把上面
  那行 stderr 喂 `record()` 后打印 `typed_projection()['models_config']`。
- **可达性**: 宿主在每次 spawn 用 `json.dumps` 重写 models.json 且
  `apiKey` 恒为 `$OPENAI_API_KEY` 引用（`pi_rpc_client.py:~840`），故正常
  流程不会出现语法错、也不会有字面密钥。仅当宿主未写该文件（LLM 未配置）
  且运维手写了含字面密钥的 models.json 并在密钥旁犯语法错时可达。
- **fix**: parse 类不投影原始解析消息，只留类别 + 位置
  （正则取 `\(line \d+ column \d+\)` / `at position \d+`），丢弃 `Unexpected
  token` 之后的内容；补一条以真实消息为输入的测试。同时把 schema docstring
  与 §13 的「文本均已脱敏（路径/URL/秘密形态）…是硬前提」收窄为实际覆盖面，
  或随修复一并成立。

#### R2-P3-2 FORCE_COLOR 下 detail 全部丢失（续行前缀匹配前未剥 ANSI）

- **severity**: P3（FORCE_COLOR 不在 `_pi_subprocess_env` 白名单，仅经
  `PI_ENV_PASSTHROUGH` 显式放行才可达）。
- **evidence**: 带 `FORCE_COLOR=1` 跑 schema 非法用例，环内每行被 chalk
  分别包裹：`'\x1b[33m  - providers.webgis…\x1b[39m'`、空行变成
  `'\x1b[33m\x1b[39m'`。`_models_config_block` 在 `pi_rpc_client.py:473` 用
  `stored.strip()` 后直接 `startswith(("- ", "File: "))`，带 ANSI 前缀即不
  命中 → 实测 `detail: []`，且空行被计入 `window_lines`（实测 7 行里多了
  1 行）。锚点行分类走了 `_ANSI_ESCAPE_RE`，所以 message 正确——同一函数里
  两条路径对 ANSI 的处理不一致。纯函数复现：以 `\x1b[33m` 包裹的四行
  `record()` 后 `typed_projection()['models_config']['detail'] == []`。
- **fix**: `:473` 改为
  `candidate = _ANSI_ESCAPE_RE.sub("", stored).strip()`（顺带避免 `\x1b[39m`
  进入 API 文本）；补一条 FORCE_COLOR 形态的用例。

#### R2-P3-3 块续行规则按构造放行任何以 `- ` / `File: ` 开头的 stderr 行（uncertain：未找到可达路径）

- **severity**: P3（设计余量 + 提交说明措辞过强）。
- **evidence**: `_BLOCK_CONTINUATION_PREFIXES = ("- ", "File: ")`（`:428`）+
  `startswith`（`:473-476`）：紧跟锚点块之后、以这两个记号开头的**任何**
  stderr 行都会进 `detail`。纯函数复现：锚点 `Failed to load models.json:
  EACCES…` 之后 `record('- FOREIGN list item from some other stderr
  writer')` 与 `record('File: /srv/private/other/session-A.txt')` →
  `detail: ['- FOREIGN list item from some other stderr writer', 'File:
  <path>']`。a88c69246 提交说明写的是「any other line ends the block, so
  arbitrary stderr cannot be laundered into it」——比代码实际保证的强。
  C 实测的五种真实流程里块都被紧随的诊断行/扩展行终止，未观察到洗白路径；
  扩展的 `console.error("…", err)` 三处（`index.mjs:257/458/649`）续行以空白
  或 `Error:` 开头，也不符合前缀。
- **fix**: 把前缀收紧到上游真实形态：typebox 条目
  `^-[A-Za-z_$][\w$]*(\.[\w$]+|\[\d+\])*:\s` 与 `^File:\s`；补一条「短块后
  紧跟外来 `- ` 行不进 detail」的负例；提交说明/注释改为与实现一致。

#### R2-P3-4 R1-P3-5 修复不完整：同文件 describe 回退测试在 override 下仍假红

- **severity**: P3（单测车道在 `PI_VENDOR_DIR` override 下仍不可用，与
  R1-P3-5 同一性质）。
- **evidence**: `test_snapshot_falls_back_to_describe_when_probe_fails`
  （`tests/unit/test_pi_vendor_capability_snapshot.py:123-143`）断言
  `caps.observed_version == "v1.7.0"` 与 `has(MODELS_JSON_DIAGNOSTICS)`，而
  `pi_capability_snapshot` 的 describe 回退取 `_vendor_root()[0]`
  （`pi_compat.py:296`，尊重 override）。复现（只读借用兄弟线的 v1.6.1
  checkout，不改其任何文件）：
  ```
  PI_VENDOR_DIR=/home/kevin/projects/webgis/webgis-wt-pi-native-gis-host-20261125/vendor/pi \
    .venv/bin/python -m pytest tests/unit/test_pi_vendor_capability_snapshot.py -q \
    -p no:cacheprovider -k "this_checkout or falls_back_to_describe" --no-cov
  # → 1 failed（AssertionError: assert 'v1.6.1' == 'v1.7.0'，:140）, 1 skipped
  ```
  skipped 的是哨兵（修复生效），failed 的是漏改的这条。
- **fix**: 该测试的目的只是回退机制（`version_source == "describe"`、不崩），
  期望值应取自被解析的 vendor root 自身：
  `expected = re.match(r"^v\d+\.\d+\.\d+", pc._describe(pc._vendor_root()[0]))`，
  不再硬编码 pin 版本（顺带免去每次升 pin 都要改此测试），并去掉或条件化
  `has(MODELS_JSON_DIAGNOSTICS)` 断言。

#### R2-P3-5 文档残留（其中第 1 条为 Round 1 C 漏检）

- **severity**: P3。
- **evidence/fix**:
  - `docs/PI_UPSTREAM_COMPAT_MATRIX.md:171`（C19 行）仍写「同上（live 本
    checkout 断言 **1.6.1**）」——哨兵自 f985f52cf 起断言 1.7.0。改 1.7.0。
    此行在 Round 1 时即已过时，C 当时未查出。
  - 矩阵 C32「`interactive-mode.ts:4663-4663+`」：实际
    `registerSignalHandlers()` 在 :4662，SIGBREAK 入列在 :4670；行号略偏且
    区间写法不规范。改为 `:4662-4670`。
  - 台账计时口径不一：EVIDENCE.md 记 J2 133.8s / g37 124.3s（与 C 带
    coverage 的 130.8s / 128.1s 同量级），PR_BODY 记 38.3s / 36.4s（应为
    不带 coverage）。两处都没注明口径，建议各加一句「with/without coverage」。

#### R2-P3-6 Round 2 请求未披露的两个提交（内容经核实无问题）

- **severity**: P3（披露完整性）。
- **evidence**: 请求称「新增两个」提交，`git log --oneline c1ddc45f4..HEAD`
  实为四个。未提及的两个 C 已核实：
  - `486da5a6a` g37 driver 加
    `os.environ.setdefault("GIS_MANIFEST_STRICT", "0")`：origin/master 上
    已有 **12** 个旅程 driver 同款（g26/g30/g31/g33/g34/g35/g36/g39/g40/
    g41/g42/g44）；`app/lib/gis/runtime_manifest.py:645` 是文档化逃生门；
    只影响该测试自己拉起的 app。基线阻塞为真——C 在进程内直接编译
    manifest：**14 条 fatal，全部 `capability_id_dangling`**（scenario ×8、
    diagram-symbol ×3、paper-scale ×3，均他线工具），strict=1 抛
    RuntimeError，`=0` 降级为日志；显式 `GIS_MANIFEST_STRICT=1` 跑 g37
    亦复现 `boot: app/bridge did not become ready`。
  - `08ebb8f6d` api-docs 目录再生成：C 跑 `tests/test_api_docs_drift.py`
    3/3 绿；内容为生成器原文，含他线端点（813→831）。
- **fix**: 无需改代码。LEDGER 已如实列出两条；后续复审请求请列全提交，
  尤其是改动既有测试行为的提交。

### 邻接观察（非本线发现，供合并排期参考）

- 本树（= 集成 master 基线）上，生产 app 在默认 `GIS_MANIFEST_STRICT=1`
  下**无法启动**（上述 14 条 fatal，`app/main.py:427` fail-fast，早于 Pi
  接线）。根因在引入这些工具的他线，不在本 GOAL 的排他边界内；但本线 J3
  证据是在 strict=0 下取得的，合并后若他线未先修复，线上需同样逃生或阻断。
- 三次独立构建的 entry sha16 互不相同（见 R1-P2-1 行）——已记录的既有
  限制，这里只是再确认一次；pin 与 lockfile 指纹稳定。

### Round 2 总裁决

**PASS-with-fixes**。

- P0：0；P1：0；P2：1（R2-P2-1 「区分失败类别」需实现 typed category 或
  显式裁决留痕）；P3：6（R2-P3-1 parse 片段、R2-P3-2 FORCE_COLOR、
  R2-P3-3 续行收紧、R2-P3-4 override 漏改、R2-P3-5 文档残留、
  R2-P3-6 披露）。
- Round 1 唯一 P1 已关闭且经 C 用原复现脚本证实；偏离处置（typed-only、
  不加门控）裁定为接受。Round 1 P2（J6）经 C 独立重跑全链证实关闭。
- Round 1 的 R1-P3-5 未完全关闭，转为 R2-P3-4。
- C 自身两处 Round 1 漏检（「区分失败类别」验收项、矩阵 C19 过时行）已在
  本轮补记，分别计入 R2-P2-1 与 R2-P3-5。

## Round 3（复审，2026-11-29，HEAD `2238448e0`）

### C 的复审方法与实测记录

- 新提交恰为请求所列两个（`2c541b584`、`2238448e0`）；逐一读完
  `git diff 160e6cdf0...HEAD`（24 files，+1296/−262）与完整
  `git diff origin/master...HEAD`（36 files）。Round 2 文本被提交时未改动。
- 对 (B) 另做**真实端到端探针**：真实 rpc-entry + 坏 models.json → 真实
  `_read_stderr` → 真实 stdout 响应经真实 `_handle_response` →
  `_prompt_send_failure`，并测量「配置块入环」与「拒绝到达」的先后。
- 基线失败声称改用 `git show` / `git grep origin/master` 直接核实（不建
  worktree）；并行线交集用 `gh pr view --json files` 重算（只读）。

实跑（全部在 `2238448e0`，重命令经 flock 串行）：

| 门禁 | 结果 |
|---|---|
| `tests/integration/test_pi_vendor_contract.py` | 20 passed（212s；含新增的真实 stderr 字节车道） |
| 单测批：stderr / rpc_client / capability_snapshot / runtime_view / error_taxonomy / model_runtime_v2 + `test_pi_integration` + api-docs | 216 passed |
| 全部 `tests/unit/test_pi_*.py` | 790 passed / 1 xfailed |
| `test_pi_provider_fixture_gate.py` | 5 passed |
| `test_pi_schema_coercion_golden.py` | 2 passed |
| `test_pi_bridge_lock.py` + `test_g43_turn_receipt_lifecycle.py`（非流式负例所在） | 12 passed |
| 隔离 / 取消 / 混沌 / 交互批 | 112 passed（与 PR_BODY 一致） |
| J2 stub journeys / J3 g37 会话模型旅程 | 1 passed / 1 passed |
| g37 **真实浏览器**车道（`PI_JOURNEY_E2E=1 REQUIRE_BROWSER=1 GIS_MANIFEST_STRICT=0`） | 1 passed（66.7s） |
| j15 MapSpec 旅程 mock 档（独立端口 3921） | 1 passed / 1 skipped（real 档按设计 skip），PW_EXIT=0 |
| `scripts/pi_doctor.py` | 六域全 PASS 零 WARN，16/16 |
| ruff（全部改动 .py）/ 导入边界 / `git diff --check` | 全过 |
| `tests/unit/test_sse_contracts.py` | 19 passed / **1 failed**（即下文基线项） |
| override 复现（R2-P3-4） | 有 tag 的 v1.6.1 checkout：1 passed + 1 skipped；无 tag：2 skipped；默认：2 passed |

### Round 2 发现逐条关闭状态

| Round 2 | 状态 | 独立核实依据 |
|---|---|---|
| R2-P2-1「区分失败类别」未 typed 落地（P2） | **closed** | `MODELS_JSON_CATEGORIES` 六类封闭词表，逐项挂上游字面锚点（`pi_rpc_client.py:292-301`；与 `model-config.ts:179/189/199`、`model-runtime.ts:517/519` 的字面一致）；`test_every_category_projects_typed_block` 表驱动六类；§13.1 权威面表所引 8 个既有标识符（`catalog_item_unavailable` 等）C 逐一 grep 确认既有且非本 PR 引入 |
| R2-P3-1 parse 源码片段 | **closed** | `message` 字段移除，块键恒为 `{category, severity, detail}`；锚点文本只出正则 token（`:322-339`）；契约车道以真实 vendor 字节断言 `TOPSECR` / `apiKey` / `Unexpected token` 零命中（C 实跑绿） |
| R2-P3-2 FORCE_COLOR | **closed** | 投影前逐行剥 ANSI、纯 ANSI 行不计数（`:484-523`）；`test_force_color_lines_are_unwrapped` |
| R2-P3-3 续行按前缀放行 | **closed** | 改按形态：仅 `schema_invalid` 接纳 `_TYPEBOX_ITEM_RE`（path 为无空白无冒号 token，`:306`），`File:` 只出常量；C Round 2 的复现脚本现得 `['errno EACCES']`；负例 `test_foreign_dash_and_file_lines_do_not_enter_block`。LEDGER 已如实更正为「形态收窄，不是来源认证」——C 认可该表述 |
| R2-P3-4 override 假红 | **closed** | 见上表；期望值改取被解析 vendor root 自身的 describe，无 tag 时 skip |
| R2-P3-5 文档残留 | **closed** | 矩阵 C19 改为「随 pin 推进」表述、C32 改 `:4662-4670`；计时口径在 acceptance 与 PR_BODY 标注 |
| R2-P3-6 披露 | **closed** | 本轮请求列全；`git log 160e6cdf0..HEAD` 恰两个 |
| C Round 2 建议：真实 stderr 字节 golden | **已落地** | 契约 `test_v170_typed_projection_eats_real_vendor_stderr_bytes`（三形态），C 实跑确认吃的是真实读循环 |

### 对范围扩大的裁定

**(A) `FailureKind.AUTH` / `NOT_FOUND` —— 接受，不越界。**

- 路由中性声称属实：`LLMProviderHealth.record_failure`（`health.py:110-131`）
  只有两处分支——`kind == "rate_limit"` 与
  `kind in (capability_mismatch, context_too_large, invalid_tool_schema)`；
  `unknown` / `unsupported` 走通用路径，`auth_failure` / `not_found` 亦然。
  `FailureKind` 在 app 内的消费者仅 `_on_provider_observation`（传 `.value`
  给健康表）、`_observe_retry_health`（字符串透传）与 `llm_client.py:429`
  （只判 `CONTEXT_TOO_LARGE`）；前端零消费者。
- 持久化面：`chat_turn_runtime.last_provider_failure_kind` 为 `String(32)`、
  无枚举 / CHECK，无需迁移（本 PR 未触碰 migrations）。
- 唯一可见变化是 `/runtime` `provider_health[].last_failure_kind` 的取值
  标签（401/403：`unknown`→`auth_failure`；404：`unsupported`→`not_found`），
  加性，已在 `model-runtime.md`、§13.1、PR_BODY 披露。
- 边界：属「在既有词表上扩展、不造第二套路由」，与「复用 #2290」一致；
  §13.1 把「认证失败」「模型不存在」列为六类之二，落在 WP3 之内。
  ownership.json 对相关共享文件无规则覆盖；与 #2295 / #2296 / #2297 的文件
  交集 C 重算仍为 0（本 PR 现 36 files）。
- `test_auth_and_not_found_kinds_are_routing_neutral` 的逐字段比较是有效
  锁定（只排除 `last_failure_kind` 与时间相关的 `cooldown_remaining_s`）。

**(B) `config_error` —— 接受；一处证据门需收窄（R3-P3-1）。**

1. **证据条件会不会误判。** vendor 对 `prompt` 回 `success:false` 只发生在
   preflight 之前的抛错（`rpc-mode.ts:409-435`；preflight 成功后的错误走
   事件面）。逐条读 `agent-session.ts` 的 `prompt()` / `_preparePrompt`
   （:2177-2275），**瞬态的拒绝有四种**：compaction 进行中（:2196，文案自带
   "retry"）、"Agent is already processing"（:2244）、扩展 input handler
   抛错（:2222 起）、OAuth 的 "network is unavailable"（:2268）。它们被
   误判需要**同时**本代环里有配置块：
   - `schema_invalid / parse_error / load_error / provider_composition`：配置
     确实无效；宿主单 provider 的 models.json 下会话模型无法成立，任何拒绝
     都伴随真实配置问题，「重试无用」为真——即使近因是上面四种之一。
   - `availability_refresh / unknown`：配置文件可能合法，一次瞬态拒绝会被
     贴上确定性的 `config_error`——这两类不满足「重试无用」的证据门槛。
     可达性低（前者只在启动期无网络 refresh 抛错或 `/reload` 后出现，后者
     无锚点），故 P3。
   - 反方向（漏判）：环尚未入块时回落到既有的 `transport_error`。C 探针
     实测最早的现实时序下配置块 0.432s 入环、拒绝 0.433s 到达（启动诊断
     先于握手应答），竞态方向良性。
2. **环按代重置。** 消费者只有 `/runtime` 的 typed 投影与 stop() 对账日志
   （grep 核实）；stop() 的 "this generation" 文案由此名副其实（此前同一
   client 实例跨 respawn 累计，反而与文案不符）。崩溃-respawn 路径下旧环
   内容不再进停机摘要，但每行在读入时已落 WARNING/DEBUG 日志，无信息
   丢失。残留见 R3-P3-2。
3. **MagicMock 防御。** 充分：`isinstance(block, dict)` + 封闭词表成员判断
   （`:1791`）；MagicMock 的 `__eq__` 默认按身份比较，不会命中最小字符串；
   取环抛错走 `except`。`test_prompt_send_failure_classifier_contract`
   覆盖未打桩的 MagicMock 环与抛错的属性。
4. **非流式无端到端测试。** 可接受：负例路径由既有 `tests/test_pi_bridge_lock.py`
   的失败 prompt 用例驱动（C 实跑 12 passed）；改动只是把一个经单测的分类器
   结果传给 `rt_ev.settle`。「照 `pi_prompt_handled` 先例」属实
   （`agent_pi_bridge.py:3141-3153` 同为 rt_ev 细类、kernel 缝合面粗类）。
   需知悉的不对称见 R3-P3-4。

E2E 探针（真实 vendor，schema 与 composition 两形态）：`_handle_response`
产出 `PiVendorReportedError`（`isinstance PiRpcError` 为真）→
`pi_models_config_error`，文案只含 category token，vendor 原文
"No API key found…" 不出现。`collect()`（`:1437-1447`）只把超时转成
`PiRpcError`，future 的异常原样透传，子类身份不丢。`type(exc).__name__`
的既有消费点（runtime 视图 reason、非流式兜底 settle）映射结果不变。

### 基线失败与浏览器证据

- **SSE 词汇表红——确认为基线既有。** origin/master（`c8d27ebb2`）的
  `app/services/chat/sse_contracts.py` 未登记 `attachment_receipt` /
  `model_status` / `turn_context_receipt`，而三者的 `sse_event(...)` 发射点
  在 master 上已存在（分别来自 `eed3fec55` G36、`b0e2c6d3f` G37、
  `7f5b24db8` G43），HEAD 计数相同；本 PR 对 `sse_contracts.py` 与
  `test_sse_contracts.py` 零改动，新增行里没有任何新的 `sse_event("…")`
  名。C 实跑的缺失集合恰为这三个，无其它。不代改的处置与「基线 vs 本线」
  纪律一致。
- **浏览器证据披露——诚实，且在仓内惯例下充分。** 两个测试文件均
  pre-exist（未新造 harness）；`frontend/e2e/helpers/mode.ts` 的 ADR-0146
  契约明文「mock twin covers PRs，real 档走 nightly」，real 档编排确在
  `.github/workflows/quality-e2e.yml` 而非本地脚本。C 独立复跑两条车道均
  绿。保留项：J2 的「工具驱动地图渲染」单次集成浏览器运行确为 not_run，
  目前是组合证据（R3-P3-5）。

### 新发现（Round 3）

#### R3-P3-1 `config_error` 证据门放行了不满足「重试无用」的两个类别

- **severity**: P3（可达性低；但语义错误，修复只改一行）。
- **evidence**: `agent_pi_bridge.py:1791` 以
  `category in MODELS_JSON_CATEGORIES` 判定，词表含 `availability_refresh`
  与 `unknown`；文案固定称 "model configuration is invalid … Retrying will
  not help"。纯函数复现：
  ```python
  ring = PiStderrDiagnostics()
  ring.record("Warning: models.json error: Availability refresh: offline")
  rpc = MagicMock(); rpc.stderr_diagnostics = ring
  exc = PiVendorReportedError("Agent is already processing. …")   # 瞬态拒绝
  PiBridge(rpc=rpc)._prompt_send_failure(exc)
  # → ('pi_models_config_error', 'The agent's model configuration is invalid
  #     (models.json availability_refresh) … Retrying will not help …')
  ```
  `unknown` 同样输出 `pi_models_config_error`。
- **fix**: 判定集改为 `{schema_invalid, parse_error, load_error,
  provider_composition}`，其余两类沿用 `pi_send_error`；补一条负例；同步
  改 §13 与函数注释。

#### R3-P3-2 stderr 读循环未绑定所属代的环对象

- **severity**: P3（未复现；理论窗口极小）。
- **evidence**: `pi_rpc_client.py:1116` 每次记录时才取
  `self._stderr_diagnostics`；`start()` 在 `:747` 换环、`:768-770` 直接覆盖
  `_stderr_task` 而不等待旧的。lazy respawn 路径
  （`agent_pi_bridge.py:2438`）不先 `stop()`（recycle 路径 `:2524` 会先
  stop）。旧进程 EOF 前的迟到行可落入新环，成为 `_prompt_send_failure`
  的伪证据。
- **fix**: `_read_stderr` 入口处 `ring = self._stderr_diagnostics` 并改用
  `ring.record(...)`；或 `start()` 先 cancel + await 旧 `_stderr_task`。

#### R3-P3-3 台账与代码注释低报了 `provider_composition` 的证据

- **severity**: P3（方向保守，但陈述不实）。
- **evidence**: `pi_rpc_client.py:290-291`、§13、PR_BODY「已知限制」、
  acceptance 均称后两类「仅源码锚定，未在真实 vendor 上复现」。C 在
  Round 2 与本轮都在真实 rpc-entry 上复现了 `provider_composition`
  （自定义 models 缺 `baseUrl` →
  `Warning: models.json error: Provider "webgis": Provider webgis: "baseUrl"
  is required…`；本轮并经真实 `_handle_response` 走到
  `pi_models_config_error`）。只有 `availability_refresh` 是纯源码锚定。
- **fix**: 改为「provider_composition 可复现（C 探针），尚未进契约车道；
  availability_refresh 仅源码锚定」；把缺 `baseUrl` 形态加进真实字节
  契约车道。

#### R3-P3-4 非流式正例无端到端测试；§13.1 未说明 typed 面仅流式可达

- **severity**: P3。
- **evidence**: 非流式分支（`agent_pi_bridge.py:3130`）正例只靠分类器
  单测；非流式 HTTP 面对任何 `PiRpcError` 一律 502「Agent bridge error」
  （`chat.py:1310-1312`）。§13.1 把 `config_error` 列为「配置无效」的
  typed 权威面，未注明只有流式 SSE 出细类。与改动前一致、无回归。
- **fix**: 用 `tests/test_pi_bridge_lock.py` 同款桩补一条非流式正例
  （`PiVendorReportedError` + 真实环 → 检查 rt_ev / receipt 的
  failure_class）；§13.1 加一句「非流式 HTTP 面仍为 502（与
  pi_prompt_handled 同）」。

#### R3-P3-5 J2 浏览器一步为组合证据，集成运行 not_run

- **severity**: P3（已如实披露；按 ADR-0146 可接受）。
- **evidence**: `acceptance.md:127`、`PR_BODY.md:73`。j15 的 real 档
  （`j15-pi-mapspec-stub.journey.ts:98`）正是该步骤的既有专用车道，本地
  未跑。
- **fix**: 合并前若想闭合 J2，可用 g37 pytest driver 同款编排跑 j15
  real 档；否则维持现状——交 nightly，PR_BODY 保留 not_run 与「线上 CI
  未等待」声明。C 不要求为此阻塞。

### Round 3 总裁决

**PASS**（无阻塞项；下列 P3 为建议，其中 R3-P3-1 改动一行，建议随手修）。

- P0：0；P1：0；P2：0；P3：5。
- Round 2 的 1 条 P2 与 6 条 P3 全部 closed，并经 C 独立复现 / 实跑证实。
- 范围扩大 (A)(B) 均裁定接受：(A) 路由中性属实、加性、披露齐全；(B)
  证据链经真实 vendor 端到端探针证实，四项重点问题中仅「类别门过宽」
  需收窄。
- 基线既有问题（生产 app 默认 strict 下无法启动、SSE 词汇表三项未登记、
  api-docs 曾漂移）均非本线引入，台账披露如实。

## Round 4（增量复审，2026-11-29，HEAD `e7b2e16d1`）

### C 的复审方法与实测记录

- 新提交恰为请求所列三个（`f8ce0be6c`、`4e3476f82`、`e7b2e16d1`）；读完
  `git diff 2238448e0...HEAD`（12 files，+784/−66）与完整
  `git diff origin/master...HEAD`。Round 3 文本被提交时未改动。
- J2 不依赖台账：C 在**两个 pin 上独立重跑集成浏览器探针共 5 次**（NEW×2、
  OLD×3；OLD 用 `PI_VENDOR_DIR` 指向兄弟线已构建的 v1.6.1 checkout），每次
  的 vendor 身份取自**后端启动日志**（`describe=v1.6.1-0-gef4a1cfcc …
  match=False` / `describe=v1.7.0-0-gfb0fe8235 … match=True`）；另做一组
  30 秒时间序列采样地图读数。重跑用的是入库探针的 /tmp scratch 副本（只改
  了 C 自己需要的观测点，仓库文件未动）。
- 入库探针本体按其文档用法**原样**跑过一次（见 R4-P2-1）。

实跑（全部在 `e7b2e16d1`，代码树与门禁提交 `4e3476f82` 相同，重命令经 flock）：

| 门禁 | 结果 |
|---|---|
| 契约 + golden + fixture gate | 27 passed（与 PR_BODY 一致） |
| 单测超集：全部 `tests/unit/test_pi_*.py` + 桥集成 + taxonomy / model_runtime / SSE / runtime_view / g43 | 947 passed / 1 xfailed / **1 failed**（即基线 SSE 词表项） |
| 隔离 / 取消 / 混沌 / 交互批 B | 112 passed |
| J2 stub journeys / J3 g37 旅程 | 1 passed / 1 passed |
| api-docs 漂移 | 3 passed |
| doctor | 六域全 PASS 零 WARN，16/16 |
| ruff（全部改动 .py，含入库探针按项目配置）/ 导入边界 / `git diff --check` | 全过 |
| J2 集成浏览器探针（C 的 scratch 副本，NEW×2 / OLD×3） | 见下文裁定 |

### Round 3 发现逐条关闭状态

| Round 3 | 状态 | 独立核实依据 |
|---|---|---|
| R3-P3-1 `config_error` 证据门过宽 | **closed** | `MODELS_JSON_PROMPT_BLOCKING_CATEGORIES`（`pi_rpc_client.py:308`）四类；桥侧 `:1801` 以该集合判定；`test_prompt_send_failure_evidence_gate_excludes_non_blocking_categories` 六类逐一（含 `availability_refresh` / `unknown` + 瞬态拒绝 → `pi_send_error`）并断言真子集关系。§13 同步 |
| R3-P3-2 读循环未绑定本代环 | **closed** | `_read_stderr(proc, *, ring=None)`（`:1102-1127`），`start()` 在 `:781` 显式传入本代环——实参在协程创建时求值，绑定的是换代后的新环；`record()` 只在该处调用。`test_stderr_reader_records_into_its_own_generation_ring` 直接验证迟到行落旧环。该路径下不再有进新环的窗口 |
| R3-P3-3 低报 `provider_composition` 证据 | **closed** | 注释（`:289-291`）与 §13 改为「仅 `availability_refresh` 源码锚定」；契约车道补第 4 形态（`test_pi_vendor_contract.py:1432-1444`，断言 `detail == ["provider webgis"]` 且无 `baseUrl` 文本）。C 实跑绿 |
| R3-P3-4 非流式正例缺测；§13.1 未注明仅流式可达 | **closed** | `test_prompt_nonstream_config_error_records_fine_class` 一类：以 monkeypatch 的 `TurnEvidence` 观察非流式 `prompt()` 的 rt_ev 细类（`outcome` 是 `OutcomeRecorder`，断言有效非空转），同时 `prompt()` 照旧抛 `PiRpcError`；§13 / §13.1 注明非流式 HTTP 面仍 502 |
| R3-P3-5 J2 浏览器一步 | **实质 closed**（集成运行已做，缺口如实保留并移交）；但入库的探针与台账措辞各有一处需改，见 R4-P2-1、R4-P3-2 |

**对四个阻断类别的判断**（请求第 1 项）：四类都满足「重试无用」门槛，包括
`provider_composition`。理由：宿主每次 spawn 写入的 models.json 只有
`BUNDLED_PI_PROVIDER = "webgis"` 一个 provider（`pi_rpc_client.py:155`、
`:927-928`），组合错只可能落在会话唯一的 provider 上——上游
`composeProvider` 抛错后回退到同名 builtin（不存在）→ 该 provider 的模型
不可解析 → `session.model` 为占位 → 每个 prompt 在 auth 校验处确定性被拒
（Round 3 C 的真实端到端探针 `compose` 形态已证）。前提是「单 provider」；
若将来 models.json 增加非会话 provider，可把门再收紧为 detail 的
`provider <id>` 须等于会话 provider——属可选加固，不要求本线做。

### 对第 5 项（J2 集成浏览器运行）的裁定

**(a) 披露是否诚实充分——诚实；充分性有两处需修正。**

- 诚实之处：明确写出「图例未渲染」、探针的图例断言在两个 pin 上都失败
  且保留；PLAN 把 J2 标为 `[~]` 部分证明；缺口移交制图验收线。没有把
  未到达的阶段写成已证明。
- C 复核后确认的事实：`PROBE_STEP_RESULTS=["webgis_map_intent",
  "query_local_poi","webgis_map_product"]`、`PROBE_STEP_ERRORS=[]`、
  图层名 `分析结果: query_local_poi` ×2、标题在、图例计数 0——五个样本
  逐项一致；主 Agent 的截图 `.scratch/j2_integrated_final_state.png` 所示
  （标题 / 图层 2 可见 1 / 武侯·锦江 / 比例尺 2 km / 指北针 / 三档设计方案
  候选 / 待地图验证 / 蓝色点位 / 无图例）C 逐项看到，属实。后端日志在
  `tool_calls=`、`finalization_started`、`map_product` 等关键模式上两 pin
  计数相同。ingest 48 行亦复现。
- 需修正之处：(i) 入库探针不可执行且不是产生证据的代码（R4-P2-1）；
  (ii) 「两个 pin 各跑两次、逐项一致……浏览器飞到成都、点位渲染」对 OLD pin
  超出其留存证据（R4-P3-2）。

**(b) 「图例未渲染」是否与本 PR 有关——没有理由怀疑；A/B 的机制有效，但
它的证明范围要说清。**

- A/B 机制有效：`vendor_pi_dir()`（`pi_rpc_client.py:84-97`）尊重
  `PI_VENDOR_DIR`，后端子进程继承该环境变量。C 的三次 OLD 运行后端启动日志
  均为 `describe=v1.6.1-0-gef4a1cfcc expected=fb0fe8235… match=False`，NEW
  为 `describe=v1.7.0 … match=True`——「后端日志确认 describe=v1.6.1」
  成立。注：主 Agent 留存的 pytest 日志里没有身份行（该行在后端自己的
  `backend.log`，临时目录已删），所以这一点此前无法从 artifact 核实，现由
  C 的运行补上。
- 证明范围：图例所在阶段在**两个 pin 上都未被脚本到达**，A/B 对它不构成
  证据——它证明的是「已执行范围内两 pin 一致」。「与本 PR 无关」的真正依据
  是 diff 未触及任何前端 / MapSpec / 产品流程代码（本 PR 无 frontend 文件）。
  建议台账按此表述，而不是让 A/B 承担它承担不了的结论。
- 时序可变项：C 的第一组里 OLD 在抓取时刻尚未飞到成都（读数
  `39.9042, 116.4074 │ Z4.0`，截图为默认视野），随后两次 OLD 在抓取起点
  即已在成都（`30.6025, 104.0426 │ Z12.0`）；NEW 两次均已飞到。即「飞到
  成都」与 pin 无关但与时机有关；revision 采样 2/3 亦与 pin 无关（主 Agent
  三组日志 NEW/OLD 分别为 1/1、2/3、3/2）。

**(c) 把「按设计会失败」的探针提交到 planning/tools 是否恰当——原则上可以，
但当前这份不合适。**

- 可以的条件：① 能跑到它设计的那次失败；② 明确标成期望失败；③ 不依赖
  本机路径；④ 默认不被收集（属实：`pytest.ini` `testpaths = tests`）。
- 当前违反 ①（见 R4-P2-1）与 ③，② 未做（见 R4-P3-1）。修好后作为证据存档
  是合理的。

### 第 6 项（探针文件风险）核实

- 「裸 `pytest` 不会收集」：属实（`testpaths = tests`）。但显式给路径即被
  收集——C 实跑：按文档用法 3.2s 失败。
- 「CI ruff 范围不含 planning/」：属实（`production.yml:164`：
  `ruff check … app/ tests/ scripts/ main.py manage.py`；无 pre-commit；
  pyproject 无 `include`/`extend-exclude`）。入库探针在项目 ruff 配置下
  亦通过。
- `exec` 加载 `_DRIVER_SOURCE`：对象是仓内自有测试代码，C 用 AST 列出其
  顶层语句——stdlib import、`REPO_ROOT = Path(sys.argv[1])`、
  `WORK = Path(tempfile.mkdtemp(prefix='pi-journey-'))`、`sys.path.insert`、
  `os.environ['PI_AUTOSTART'] = 'true'`，`__main__` 守卫生效（`main()` 不跑）。
  无安全风险；有一处卫生问题与一处脆弱性，见 R4-P3-3。
- 临时 journey 写进 `frontend/e2e/journeys/`（未跟踪、未被忽略），`finally`
  删除；C 五次运行后工作区均无残留。硬杀（SIGKILL）时可能遗留——低风险。

### 第 7 项（最终门禁与 PR_BODY）

- 数字全部复现：27 / 112 / 1 / 1 / 3；批 A 的唯一失败即基线 SSE 词表项；
  doctor 六域零 WARN；ruff / 导入边界 / diff-check 全过。「门禁运行于
  `4e3476f82`，其后仅 planning 变化」属实。
- 并行线交集仍为 0；越界 / 凭据 / 无限重试 / telemetry 扫描干净。
- PR_BODY 无新引入的事实错误；需改的是 J2 段的两处措辞（见上）。

### 新发现（Round 4）

#### R4-P2-1 入库的证据探针不可执行，且不是产生证据的那份代码

- **severity**: P2（J2 的唯一存档证据脚本无法按其文档用法复现；修复很小，
  但须修并重跑一次）。
- **evidence**:
  - `planning/GOAL-20261128-01-PI-V170-GIS-HOST/tools/j2_integrated_browser_probe.py:227`
    的 ingest 子进程代码串为 `"import json; _LOG.info(json.dumps(…))"`，
    而 `_LOG` 只存在于父进程模块 → 子进程 `NameError` → `:230`
    `assert ingest.returncode == 0` 失败。按文档用法原样运行：
    ```
    GIS_MANIFEST_STRICT=0 .venv/bin/python -m pytest planning/…/tools/j2_integrated_browser_probe.py \
        -q -s --no-cov -p no:cacheprovider --rootdir=. -c /dev/null
    # → AssertionError: synthetic POI ingest failed … NameError: name '_LOG' is not defined
    #   1 failed in 3.20s
    ```
  - 实际执行过的版本不是这样：`.scratch/browser_j2_integrated3_NEW.log` 的
    traceback 源码显示同一行是 `print(...)`。即入库前做过一次
    `print → _LOG.info` 改写（项目 ruff 规则并未要求——入库探针本就通过项目
    配置），把子进程代码串也替换了。副作用之二：`_LOG.info` 被 pytest 捕获，
    通过的运行不再回显任何 `PROBE_*` 行（C 用修正版跑通时日志为空，只能去
    临时目录读 `playwright.log`）。
  - `:41` `REPO_ROOT = Path("/home/kevin/projects/webgis/webgis-pi-v170-gis-host-20261128")`
    ——硬编码本 worktree 的绝对路径，别处无法运行；仓内同类 driver 的写法是
    `Path(__file__).resolve().parents[2]`（`test_g37_browser_journey.py:28`）。
  - `:1` 文档串仍写「(not committed)」，与已入库矛盾。
  - 三处台账（acceptance、LEDGER、PR_BODY:46）把它称为存档的证据脚本。
- **fix**: 子进程串改回 `print(...)`；`REPO_ROOT` 由 `__file__` 推导
  （该文件在 `planning/<goal>/tools/` 下，取 `parents[3]`）；改文档串；
  恢复 `print`（或文档注明 `-o log_cli=true`）；并**在运行中打印 vendor 身份**
  （后端启动行 `pi vendor: … describe=… match=…`）以留存 A/B 证据；修后按
  文档用法重跑一次，确认它停在图例断言而不是 ingest，并把结果记入台账。

#### R4-P3-1 按设计失败的 pytest 函数未标注期望失败，且其后的语句永不执行

- **severity**: P3。
- **evidence**: journey 的图例轮询（`:118`）必败 → playwright rc=1 → `:283`
  `assert proc.returncode == 0` 必败。显式给路径运行得到的是「1 failed」，
  与回归无法区分。`PROBE_MAP_TITLE_COUNT` 与截图（`:120-122`）排在必败断言
  之后，入库探针永远执行不到——台账引用的截图不是它产出的。
- **fix**: 拆成「已证明范围」的通过用例 + 图例用 `pytest.mark.xfail(strict=True,
  reason=…)`（或 `pytest.xfail(...)`）；截图与地图读数移到图例轮询之前。

#### R4-P3-2 台账对 OLD pin「飞到成都 / 点位渲染」的陈述超出其留存证据；A/B 的覆盖面表述需收窄

- **severity**: P3（结论经 C 补测后成立，但原陈述没有对应证据）。
- **evidence**: 入库探针不记录地图状态（坐标 / 缩放 / 比例尺）；唯一截图的
  坐标（30.6062N 104.0426E Z12.0）与 C 的 NEW 运行逐位相同 → 来自 NEW。
  C 的 5 个样本：飞到成都 NEW 2/2、OLD 2/3（抓取时刻）。`acceptance.md:135`、
  `PR_BODY.md:73` 写的是「两个 pin 各跑两次、逐项一致……浏览器飞到成都」。
- **fix**: 探针打印地图读数与 vendor 身份；台账改为「两 pin 在已执行范围内
  一致；飞到成都为时序可变项（C 样本 NEW 2/2、OLD 2/3）」，并注明
  「与本 PR 无关的依据是 diff 未触及前端 / 产品流程代码，A/B 不覆盖图例
  所在阶段」。

#### R4-P3-3 `exec` 复用 `_DRIVER_SOURCE` 的耦合与进程内副作用（可接受，建议注明）

- **severity**: P3。
- **evidence**: 顶层 `tempfile.mkdtemp(prefix='pi-journey-')` 每次运行留一个
  临时目录；`os.environ['PI_AUTOSTART'] = 'true'` 改写 pytest 进程环境（若
  该文件被并入更大的 pytest 会话会外溢到其它用例——默认不收集所以当前无
  影响）；按私有名（`STUB_JS`、`TURN_SCRIPTS`、`_seed_*`、argv 约定）耦合
  那份 driver 源码，对方重构时会 `KeyError`。
- **fix**: 文件头注明「证据存档、非维护资产、依赖 stub journeys driver 的
  私有名」；exec 后 `shutil.rmtree(WORK, ignore_errors=True)`。

### Round 4 总裁决

**PASS-with-fixes**。

- P0：0；P1：0；P2：1（R4-P2-1 入库探针不可执行）；P3：3（R4-P3-1 期望
  失败未标注、R4-P3-2 台账措辞超出证据、R4-P3-3 exec 耦合）。
- Round 3 的 5 条 P3 全部 closed；其中 R3-P3-1..4 经代码与实跑证实，
  R3-P3-5 的实质（集成运行已做、缺口如实保留）成立。
- J2 裁定：披露诚实，结论（Pi 宿主段已证明、专题图与图例未证明、移交）
  C 独立复现后认可；「图例未渲染」与本 PR 无关，依据是 diff 未触及该段
  代码，A/B 只对已执行范围负责。合并前需把存档探针修到可运行并重跑一次，
  以及修正台账两处措辞。
- 产品代码本轮无新发现；最终门禁数字全部复现。

## Round 5（增量复审，2026-11-29，HEAD `dcc484598`）

### C 的复审方法与实测记录

- 新提交恰为请求所列一个（`dcc484598`），只动 `planning/…/` 下的探针与
  台账；`git diff --stat e7b2e16d1...HEAD -- app tests docs scripts migrations
  frontend` 为空，故 Round 4 的门禁结果对本 HEAD 仍然有效。Round 4 文本被
  提交时未改动。
- 入库探针按文档用法**原样**在两个 pin 上各跑一次（`-q -rA`，带
  `J2_PROBE_ARTIFACTS_DIR`；旧 pin 用 `PI_VENDOR_DIR` 指向兄弟线已构建的
  v1.6.1 checkout），串行、flock。
- 另跑一次 /tmp 下的 scratch 变体（去掉别名键、仓库文件未动）以实证
  「守卫拦红」的说法。

| 运行 | 结果 | 探针自报身份（`readings.log`） |
|---|---|---|
| 新 pin，文档用法 | `1 passed, 1 xfailed`，退出码 0（79.8s） | `version=1.7.0(entry_probe) describe=v1.7.0-0-gfb0fe8235 head=fb0fe823539f dir_source=default matches_expected_pin=True` |
| 旧 pin，`PI_VENDOR_DIR` | `1 passed, 1 xfailed`，退出码 0（78.2s） | `version=1.6.1(entry_probe) describe=v1.6.1-0-gef4a1cfcc head=ef4a1cfcca62 dir_source=env_override matches_expected_pin=False` |
| scratch 无别名变体（新 pin） | `1 failed, 1 passed`，退出码 1 | 见下文 |

两 pin 的稳定项逐项一致：两个 journey 均
`PROBE_STEP_RESULTS=["webgis_map_intent","query_local_poi","webgis_map_product"]`、
`PROBE_STEP_ERRORS=[]`、图层 `分析结果: query_local_poi` ×2、
`PROBE_LEGEND_COUNTS=[0,0,0]`、`PROBE_MAP_TITLE_COUNT=5`、revision 采样
`[2,2,2]`。时序可变项与台账描述一致：C 这一组里新 pin 两个 journey 都
未飞到成都（`LNG 116.40740 LAT 39.90420 ZOOM 4.0`），旧 pin 的 proven scope
未飞、legend gap 已飞（`LNG 104.04256 LAT 30.60251 ZOOM 12.0`，`1:62,300`）
——同一 pin 内两个用例读数不同，印证「非 pin 决定」。四张截图 C 均看过：
标题 / 比例尺 / 指北针 / 三档设计方案候选 / 「待地图验证」在两个 pin 上
都在位，图例在两个 pin 上都不在。

### Round 4 发现逐条关闭状态

| Round 4 | 状态 | 独立核实依据 |
|---|---|---|
| R4-P2-1 入库探针不可执行、不是产生证据的代码 | **closed** | `REPO_ROOT = Path(__file__).resolve().parents[3]`（`:64`）并自行插入 `sys.path`；子进程串 `_INGEST_CHILD` 用 `print`（`:78-81`）；文档串改为「ARCHIVED EVIDENCE」并写明用法。按文档用法原样运行两 pin 各 `1 passed, 1 xfailed`。`readings.log` 首行即 `PROBE_VENDOR_IDENTITY …`，A/B 的被测身份从此随产物留存。项目 ruff 配置下通过；`git diff --check` 干净 |
| R4-P3-1 按设计失败的用例未标注期望失败 | **closed** | 拆为 `proven scope`（通过）与 `legend gap`；后者 `:416` 先断言输出含 `PROBE_LEGEND_COUNTS=`（确已到达图例断言），rc==0 时 `pytest.fail`（`:421`，图例已渲染→必须撤掉期望），否则 `pytest.xfail`（`:422`）。截图与地图读数在图例断言之前。因文件名不匹配 `test_*.py`，`pytest planning/…/tools/` 也收集不到（C 实测 `no tests collected`），只有显式给文件路径才运行 |
| R4-P3-2 台账对 OLD pin「飞到成都 / 点位渲染」的陈述超出证据 | **closed** | 探针记录地图读数（坐标 / 比例尺 / 图层计数）与 vendor 身份；acceptance / PR_BODY / PLAN 改为「两 pin 在已执行范围内一致；飞到成都与 revision 为时序可变项，只记录不断言；A/B 只对已执行范围负责，『与本 PR 无关』的依据是 diff 未触及前端与产品流程代码」。与 C 本轮及 Round 4 的样本一致，未见新的过度陈述 |
| R4-P3-3 `exec` 复用 `_DRIVER_SOURCE` 的耦合与副作用 | **closed** | 文件头 `:26-32` 注明 exec 耦合、`pi-journey-*` 临时目录与 `os.environ` 改写、临时 journey、「一次只跑一个」。C 曾建议的 exec 后清理临时目录未做——可选项，不要求 |

### 「别名键」方案与「被守卫拦红」说法的核实

- **说法属实（实证）。** scratch 变体去掉别名并让 legend-gap journey 用
  原键重跑：第二个 journey `PROBE_STEP_RESULTS=[]`、`PROBE_STEP_ERRORS=[]`，
  在 `drive()` 的步骤断言处失败，`PROBE_LEGEND_COUNTS=` 从未输出，Python 侧
  以 `AssertionError: legend-gap run failed before reaching the legend
  assertion` 判**红**（`1 failed, 1 passed`）。即守卫确实把这个问题拦成了
  红色，没有被 xfail 掩盖。
- **机制与描述一致。** `STUB_JS` 以最后一条 user 消息的首行为键，
  `counters[base] += 1`、`steps[min(count-1, len-1)]`——越界后停在脚本最后
  一步（纯文本），同键重放自然得到空步骤列表。
- **别名方案恰当。** 本探针的「模型」是脚本化 stub，提示语的语义不参与
  工具调用；两个 journey 的 `drive()` 都断言同一工具链按序成功、零
  step_error，读数证实别名 journey 执行的是同一条链（C 的旧 pin 截图里
  别名 journey 的地图标题仍是「成都小学分布」）。相比每个用例重启 stub
  （多一次装配），别名是最小改动，且已在源码与台账注明。需知悉的一点：
  legend-gap journey 发送的不是 J2 的字面提示语——对「图例缺口检测器」
  无影响；若将来要让 stub 按会话计数，属 stub-journeys driver 的改动，
  不在本线范围。

### 新发现（Round 5）

#### R5-P3-1 图例缺口检测是瞬时计数，对「稍后渲染」不敏感

- **severity**: P3（不影响现有结论；影响的是缺口闭合时能否被察觉）。
- **evidence**: `:193` 在 `expectMapReady` + 截图之后立即
  `count()`，没有等待或轮询（Round 4 之前的版本是 20s 的 `expect.poll`）。
  若图例在抓取之后才渲染，用例仍会 xfail，「缺口闭合→判红」的通道会漏报。
  现有「图例不在」的结论本身有支撑：C Round 4 的 scratch 版本轮询 20s 仍为 0，
  且脚本止于产品组装。
- **fix**: 计数前做有界轮询（如 ≤15s，命中即止），再记 `PROBE_LEGEND_COUNTS`
  并断言；守卫逻辑不变。

#### R5-P3-2 `proven scope` 的用例名/文档声称「产品外壳显示」，但外壳未被断言

- **severity**: P3。
- **evidence**: 该 journey 的断言只有 `expectMapReady`、图层面板首个复选框
  可见、`rev > 0`；`PROBE_MAP_TITLE_COUNT`（`:170`）与地图读数只记录。标题 /
  比例尺 / 指北针 / 设计方案候选「在位」目前是截图证据（C 两 pin 四图均
  看到），不是通过条件。文档串「shows the map-product shell」与用例名略强
  于断言。
- **fix**: 加 `expect(titleCount).toBeGreaterThan(0)` 与一个外壳标记
  （如「设计方案候选」可见）；或把措辞改为「截图留存」。

#### R5-P3-3 小项：`PROBE_ARTIFACTS dir=…` 不进 `readings.log`

- **severity**: P3（nit）。
- **evidence**: `:386` 在 `finally` 移除 FileHandler 之后才记录，只进 pytest
  捕获的 stdout。
- **fix**: 移到 `yield` 之前记录。

### Round 5 总裁决

**PASS**。

- P0：0；P1：0；P2：0；P3：3（R5-P3-1 轮询、R5-P3-2 外壳断言或措辞、
  R5-P3-3 nit；均可选）。
- Round 4 的 1 条 P2 与 3 条 P3 全部 closed，均经原样实跑或实证核实。
- **可以推送并创建 PR。** 附带提醒（非阻塞）：PR_BODY 的「Round 5」与
  「最终门禁」占位待填；基线既有问题的披露（默认 `GIS_MANIFEST_STRICT=1`
  下生产 app 无法启动、SSE 词汇表三项未登记、nightly 车道失败、线上 CI
  未等待）请在 PR 正文中保留，合并排期需知悉。

## Round 6（增量复审，2026-11-29，HEAD `6c85da100`）

### C 的复审方法与实测记录

- 新提交恰为请求所列一个（`6c85da100`），只动 `planning/…/` 下的探针与
  LEDGER / PR_BODY / acceptance；`git diff --stat dcc484598...HEAD -- app tests
  docs scripts migrations frontend` 为空，产品代码与门禁结果不变。Round 5
  文本被提交时未改动。
- 入库探针按文档用法原样在两个 pin 上各跑一次（串行、flock、带
  `J2_PROBE_ARTIFACTS_DIR`）：

| 运行 | 结果 | 关键读数 |
|---|---|---|
| 新 pin | `1 passed, 1 xfailed`，退出码 0（99.2s） | `PROBE_VENDOR_IDENTITY version=1.7.0(entry_probe) … matches_expected_pin=True`；proven scope 飞到成都（Z12）、revision `[3,3,3]`；legend gap 未飞（Z4）、`[2,2,2]`；轮询后 `PROBE_LEGEND_COUNTS=[0,0,0]`（journey 35.8s） |
| 旧 pin（`PI_VENDOR_DIR`） | `1 passed, 1 xfailed`，退出码 0（99.3s） | `PROBE_VENDOR_IDENTITY version=1.6.1(entry_probe) … dir_source=env_override matches_expected_pin=False`；proven scope 飞到成都、`[2,3,3]`；legend gap 飞到成都、`[2,2,2]`；轮询后 `PROBE_LEGEND_COUNTS=[0,0,0]`（journey 36.7s） |

两个 pin 的稳定项一致：两个 journey 均三个工具按序成功、零 step_error。
产物目录各有 `readings.log` 与三张截图（`proven-scope.png`、
`legend-gap.png`、`legend-gap-verdict.png`）；判定时刻截图 C 看过：成都
Z12、点位在、产品外壳在、等待 20s 后仍无图例。项目 ruff 配置下通过，
`git diff --check` 干净，运行后工作区无残留。

### Round 5 发现逐条关闭状态

| Round 5 | 状态 | 独立核实依据 |
|---|---|---|
| R5-P3-1 图例检测为瞬时计数 | **closed** | `:202-208`：每秒一次、至多 20s 的有界轮询，命中即止；之后再记 `PROBE_LEGEND_COUNTS` 并断言。`:210` 判定时刻另存 `legend-gap-verdict.png`。文档串与 acceptance 的口径改为「20s 有界等待内未渲染」。两 pin 轮询后均 `[0,0,0]` |
| R5-P3-2 `proven scope` 未断言产品外壳 | **closed** | `:175-176`：断言地图标题「成都小学分布」与「设计方案候选」可见（各 20s 自动重试）；两 pin 带断言通过 |
| R5-P3-3 `PROBE_ARTIFACTS` 不进 `readings.log` | **closed** | `:293`：在 handler 挂载后、身份行之前记录；两 pin 的 `readings.log` 首行即 `PROBE_ARTIFACTS dir=…`，次行 `PROBE_VENDOR_IDENTITY …` |

### 台账复核

- PR_BODY 的 Round 5 行、LEDGER 的 Round 5 处置表、acceptance 的
  legend gap / proven scope / 未达成三段，与代码改动和 C 的读数一致，
  未见新的过度陈述。
- 一处仅在复审请求里、不在入库台账的措辞：请求称「readings 首行自报
  version=…」——自 R5-P3-3 起 `PROBE_ARTIFACTS` 是首行，身份行在第二行。
  不构成发现。

### 新发现（Round 6）

无。

### Round 6 总裁决

**PASS**。P0：0；P1：0；P2：0；P3：0。

- Round 5 的 3 条可选 P3 全部 closed，均经两个 pin 原样实跑核实。
- **可以推送并创建 PR。**（PR_BODY 的「Round 6」与「最终门禁」占位待填；
  基线既有问题的披露请在 PR 正文保留。）
