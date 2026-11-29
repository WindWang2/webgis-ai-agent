# GOAL-20261128-01 任务计划：Pi v1.7.0 与 GIS Agent Host 深度融合

> 分支 `zcode/goal-pi-v170-gis-host-20261128`；worktree `/home/kevin/projects/webgis/webgis-pi-v170-gis-host-20261128`；
> 基线 origin/master `c8d27ebb2`（含 #2276/#2280/#2283/#2290 已合并集成）。
> vendor/pi：v1.6.1 `ef4a1cfc` → **v1.7.0** `fb0fe8235`（lightweight tag，
> release 2026-11-27T17:01:43Z，prerelease=false，已 `gh api releases/latest` + `git ls-remote` 双源核实）。
> 证据账本：`EVIDENCE.md`（事实）、`acceptance.md`（验收对账）、`LEDGER.md`（流水）、`review.md`（独立审查）。

## 上游裁决速记（Phase 0 实证）

- 协议文档 json.md / rpc.md / rpc-extension-ui.md / rpc-commands.md 在 v1.6.1→v1.7.0 **逐字节一致**（本机 git diff 核实）→ 已消费 wire 面零漂移。
- 781 commits、1400 files（+115317/-23832），大头在 `apps/`（900，新增 chord app）与 `packages/chord`（344）——与宿主无关；`packages/coding-agent` 整包 62 files +1497/−234（含 test/docs；其中 `src/` 28 files +372/−135）。
- 宿主相关：#12523 models.json 诊断（`createAgentSessionServices` diagnostics warning，全模式）、`--agent-dir` CLI（PI_CODING_AGENT_DIR 的命令行形态）、OSC 7577 program resume（terminal-only，OSC7577_TOKEN 从子进程 env 移除）、telemetry 移除（breaking：`/api/report-install`、`enableInstallTelemetry`、`PI_TELEMETRY`）、Copilot prompt cache（thinking level/tools/cache warming）、codemode `models.generateImages()` Radius/OpenRouter（GIS 默认不激活）、catalog 变更（cloudflare/ant-ling/qwen4-max）、Bedrock thinking 修复、Windows Ctrl+Break 有序关机。

## WP 分解与验收（勾选制；每项注明证据车道与状态）

### WP1 升级与矩阵
- [x] §4.6 v1.6.1→v1.7.0 四栏裁决写入 `docs/PI_UPSTREAM_COMPAT_MATRIX.md`（C1–C24 保持 + C25/C26 消费 + C27–C32 记账）+ ADR 0307
- [x] gitlink `fb0fe8235`（mode 160000 保持）+ `build-vendor-pi.sh --reinstall` + manifest（pin fb0fe8235 / entry_sha16 180309a8abcad75d）
- [x] `python scripts/pi_doctor.py` 六域 PASS 零 WARN（version 1.7.0 entry_probe；rpc 域 C25 探针 `modelsJsonWarning=true`）
- [x] `test_pi_vendor_contract.py`（22，含 4 条 v1.7.0 新车道）+ `test_pi_schema_coercion_golden.py`（2）+ `test_pi_provider_fixture_gate.py`（3）全绿
- [x] `PI_JOURNEY_E2E=1 test_pi_stub_llm_journeys.py` 绿
- [x] 能力快照更新：+2（models_json_diagnostics / agent_dir_flag @v1.7.0，上游事实确凿）；program-resume / telemetry 移除 / catalog / imageOutput **不纳入**（非宿主可消费 feature 或非加性能力）
- [x] floor v1.5.1：裁决**不动**（所有 C 项消费面在 v1.5.1/v1.6.x 即存在，v1.7.0 新增面按 feature 门控）

### WP2 隔离与恢复
- [x] `--agent-dir` 在 RPC 模式的上游实证：源码（`agent-dir-arg.ts:19-23` + `main.ts:608-615`）+ 真实 rpc-entry 探针 → **compatible**（宿主保持 env 注入，不改 spawn；上游无路径校验，禁止透传用户可控路径）
- [x] 现有 `PI_CODING_AGENT_DIR` / `PI_SESSION_DIR` 隔离面复核（B findings §1：env 白名单、固定 `.pi/agent` 目录、cwd）；补 env 白名单负例（此前零测试），含 OSC7577_TOKEN 剥离
- [x] GIS session 恢复对账：**未新增测试、未引入新机制**——既有权威在 v1.7.0 上复跑绿（g37 M06 respawn 后偏好重应用 + usage 不归零；contract `--continuity-check` turn journal 连续性；`spawn_config_generation`；CONC-F1；turn lease）。未发现 fence 缺口，不造 generation/stale-rejection 并行机制
- [x] 双会话隔离负例：stub journeys J3「跨会话不污染」+ g37 多会话多模型 + 端点级负例（非绑定会话拿不到会话专属 stats 与任何 stderr 原始行）+ 既有 surface 门单测

### WP3 诊断与 provider 适配
- [x] #12523 → 宿主有界脱敏 typed 投影：`/runtime` `vendor_diagnostics.models_config{category,severity,detail}`（块内无自由文本通道）+ SSE `config_error`（不可重试）+ doctor 探针；**六类失败**的 typed 权威面映射见 `PI_RUNTIME_CONTRACT.md` §13.1（配置无效 / provider unavailable / 认证失败 / 模型不存在 / capability unsupported / 进程启动失败）
- [x] telemetry 移除清理：全仓 rg 仅本线文档记录，无清理面；attribution header 恒发送记账
- [x] Copilot 缓存 / Bedrock / catalog：A 线逐项核实——无宿主消费需求（catalog 是 fallback 非强约束；缓存节省无 usage 字段证据 → 不报告，诚实 unknown；usage 新字段 `imageOutput` 仅容忍不消费）
- [x] 与 #2290 复用不重复：provider 失败权威仍在路由健康表；本线只在既有 `FailureKind` 词表上加 typed 标签（`auth_failure` / `not_found`，路由中性逐字段锁定），不建平行分类器

### WP4 发现与安全
- [x] v1.7.0 codemode image-gen 不进 GIS active surface：契约负例（toolsAdded ⊆ 5 元素允许集；上游把它注册成工具即红）
- [x] tool_search 前门 merge / 过期 capability 不可调用 / nested 执行经 ToolDispatchService：零源码 diff（extensions/types.ts、schema、agent 逐字节一致）+ 既有车道在 v1.7.0 上全绿（contract 发现/嵌套车道、stub journeys、surface 门单测）
- [x] RPC fault-injection：EOF / 异常帧 / 超大 payload / extension_error / abort 幂等 / respawn —— 既有车道逐项覆盖（清单见 EVIDENCE「WP4 fault-injection 裁决」），全部在 22 条契约 + 单测批次内绿；未重复造轮子
- [x] Ctrl+Break / 终止信号：只观测（C32：仅 win32 SIGBREAK 追加，Linux SIGTERM 零变化），不接管 Web 生命周期

### WP5 旅程
- [x] J1 非法 models.json 不误执行：contract（真实 rpc-entry：警告可达、进程存活、prompt 诚实失败、零 settled 零工具执行）+ 真实字节 typed 投影 + SSE `config_error` 流式用例
- [~] J2 成都小学分布 → 原生发现 → GIS tool → MapSpec → 浏览器显示：**部分证明**。后端全链 PASS（stub journeys：真 rpc-entry / 真扩展 / 真 dispatch HTTP / MapSpec 记账）。集成浏览器运行（真实 Chromium → 真实 Pi → 脚本化原生工具调用 → 真实 dispatch，新旧 pin A/B 一致）：三个原生工具按序成功、图层面板列出结果图层、产品外壳在位（飞到成都为时序可变项，只记录不断言）；**专题图本体与图例未渲染**（脚本止于产品组装 / 设计方案待选定），缺口保留并移交制图验收线。详见 acceptance「J2 集成浏览器运行」节
- [x] J3 双会话双模型 + 重启恢复：g37 journeys PASS（strict-manifest opt-out 后；基线甄别见 acceptance）
- [x] J4 队列 abort / 部分返回 / 重试单回执、写不重复：contract abort 两条 + 取消/混沌既有车道（见 acceptance）
- [x] J5 provider 不可用降级 + honest diagnostics：contract 429 两条 + fixture gate（401 → `auth_failure`）+ 配置无效 `config_error`
- [x] J6 clean clone + vendor build + doctor：clone → submodule → build → doctor 六域全 PASS 零 WARN（主 Agent 与 C 各独立跑一遍）
- [x] 旧 pin vs 新 pin 性能对照：startup / first event / tool settlement / 峰值 RSS（交错 3×2 中位数，平价）；取消延迟 **not_measured**（harness 窗口不可命中，由既有 abort 契约车道覆盖，不编造）

## 纪律备忘
- vendor/pi 只动 gitlink；不改 vendor 内源码提交；upstream 问题记 issue + feature-gated adapter。
- 不动 GIS 科学算法/制图验收/历史视图/GeoCompute；共享注册器只做最小 Host 接线。
- 同机 5 线并行：重型构建/测试总 worker ≤4，独立端口/临时目录；不碰他人 worktree。
- 测试失败分基线 vs 本线（同 SHA 同命令重现）；不跳过断言。
