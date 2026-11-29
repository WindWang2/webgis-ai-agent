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

## Round 2（修复后复审）

- [ ] 待 Round 1 发现修复后回填
