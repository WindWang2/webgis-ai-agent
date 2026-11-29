# PR Body 草稿 — GOAL-20261128-01

标题：`feat(pi-gis): stable Pi upgrade and isolated GIS host capability integration (GOAL-20261128-01)`

## 用户旅程

GIS Agent 用户在 Web 上与 Pi 驱动的会话交互。本 PR 后：
1. vendor pin 升至最新 stable **v1.7.0**（协议 wire 面零漂移——四个协议文档逐字节一致、rpc/session/扩展/schema 源码包零 diff，16 条既有契约车道全部保持）。
2. models.json 配置错误从「静默 Model not found/No API key」变为 **typed 可定位诊断**：vendor stderr warning → 宿主纯分类（只认 models.json 锚点）→ `typed_projection()` 封闭词表投影（配置诊断块 severity/message/detail + 计数）→ `GET /chat/sessions/{id}/runtime` 的 `vendor_diagnostics`；`pi_doctor` rpc 域探针（能力门控）。**原始 stderr 行不出进程**——环是 worker 进程级累计状态（池默认 1，所有会话共用），绑定门控挡不住被绑定会话读到此前他会话的行，所以 API 只拿 typed 结果；provider 失败视图的权威仍在路由健康表。
3. `--agent-dir`（v1.7.0 新 CLI）经真实 rpc-entry 探针证实 RPC 模式可用（compatible：宿主继续走 env 注入，不改 spawn）。
4. 安全边界显式化：OSC 7577 program resume 为 terminal-only（Web 面禁入 + host env 白名单剥离 OSC7577_TOKEN）；v1.7.0 codemode 图像生成不进 GIS 工具面（toolsAdded 加性锁定负例）；telemetry 移除零消费（rg 证据）。

## 基线与上游裁决（真实证据）

- 双源核验：`gh api releases/latest`（v1.7.0, 2026-11-27T17:01:43Z, 非 prerelease）+ `git ls-remote --tags`（lightweight tag → fb0fe8235）；v1.6.1→v1.7.0 单步。
- 781 commits/1400 files 的大头是上游新 chord 产品线（宿主无关）；逐条裁决见 `docs/PI_UPSTREAM_COMPAT_MATRIX.md` §4.6（C1–C24 保持，C25/C26 消费，C27–C32 记账）+ ADR 0307。
- 构建：`build-vendor-pi.sh --reinstall` OK；manifest pin=fb0fe8235 entry_sha16=180309a8abcad75d；v1.7.0 新增外网目录源 radius.pi.dev（--strict 瞬时抖动重跑成功，runbook §3 已记）。

## 排重与 ownership

- 无在途重复线（open PR 0；#2276/#2280/#2283/#2290 均已合并；无 v1.7.0 升级分支）。
- 独占面：vendor/pi gitlink、build 脚本、doctor、pi_compat、pi_rpc_client、contract 车道。不改 GIS 科学算法/制图验收/MapSpec CAS；共享 schema/路由文件仅加性字段（vendor_diagnostics）。

## 实现清单（实际文件）

- `vendor/pi`（gitlink ef4a1cfc→fb0fe8235，mode 160000）
- `app/services/chat/pi_compat.py`（能力快照 +2：models_json_diagnostics/agent_dir_flag @v1.7.0；唯一映射点）
- `app/services/chat/pi_rpc_client.py`（`classify_stderr_diagnostic` 纯分类 + `PiStderrDiagnostics.typed_projection()`：从已脱敏存储行派生封闭词表投影，原始行不出进程）
- `app/schemas/session_context_views_schema.py` + `app/api/routes/session_model_views.py`（`vendor_diagnostics` 加性 typed 投影；桥缺席/环不可读如实 `available=false + reason`）
- `scripts/pi_doctor.py`（rpc 域 models.json 警告探针，能力门控：<v1.7.0 自动跳过；15s 预算 + watchdog kill，探针不会吊死 doctor）
- 测试：`test_pi_vendor_capability_snapshot.py`（v1.7.0 边界 + 活体哨兵推进；`PI_VENDOR_DIR` override 下哨兵 skip 而非假红）、`test_pi_stderr_diagnostics.py`（分类/块续行/截断/原始行不出投影/脱敏）、`test_session_runtime_view.py`（端点：非绑定与绑定会话均无原始行、桥缺席、环不可读）、`test_pi_subprocess_env_allowlist.py`（新增；OSC7577_TOKEN/DATABASE_URL 剥离）、`test_pi_vendor_contract.py`（+3：J1 broken models.json / C26 agent-dir / 表面纯净）、`test_pi_g37_session_model_journeys.py`（strict-manifest opt-out，见基线甄别）
- 文档：矩阵 §4.6、ADR 0307、runbook（pin 行 + radius.pi.dev 故障表）、PI_RUNTIME_CONTRACT §13、ownership watermark 307

## 测试命令与退出码（2026-11-29 本机实跑）

| 门禁 | 命令 | 结果 |
|---|---|---|
| 构建 | `bash scripts/build-vendor-pi.sh --reinstall` | OK；manifest pin=fb0fe8235 describe=v1.7.0（首跑 radius.pi.dev TLS 瞬时抖动重跑成功） |
| doctor | `python scripts/pi_doctor.py` | 六域全 PASS（exit 0）；rpc 域含 C25 探针 `modelsJsonWarning=true`；gitlink 提交后 vendor 域零 WARN |
| 契约+golden | `python -m pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py` | 21/21 passed（203s） |
| 全真旅程 | `PI_JOURNEY_E2E=1 python -m pytest tests/integration/test_pi_stub_llm_journeys.py` | 1 passed（133.8s，含 J2 成都小学） |
| 会话模型旅程 | `PI_JOURNEY_E2E=1 python -m pytest tests/integration/test_pi_g37_session_model_journeys.py` | 1 passed（124.3s；见基线甄别节） |
| 新增单测 | capability snapshot / stderr diagnostics / env allowlist | 54/54 passed |
| api-docs 漂移 | `python -m pytest tests/test_api_docs_drift.py` | 3/3 passed（含基线漂移再生成，见下） |
| ruff（改动文件） | `ruff check <files>` | All checks passed |
| J6 clean clone | clone → `git submodule update --init vendor/pi`（github）→ build → doctor | **六域全 PASS 零 WARN，capabilities 16/16**（clean-clone entry sha16 6c59868f≠主 worktree 180309a8=已知 esbuild 非字节级复现，矩阵已记） |
| 前端 | 无前端消费面改动（/runtime 端点无前端消费者，rg 证据） | not affected |

## 基线失败甄别（非本线引入，如实披露）

1. **g37 boot 失败**：集成 master 上他线工具（#2274/#2275/#2287）声明了 CapabilityRegistry 中不存在的 capability id → `validate_runtime_manifest_strict` 在 app/main.py:427 fail-fast（**早于** app/main.py:463 的 Pi 接线，本线代码未执行）。处置 = g40/g44 既有同款惯例（driver 内 `setdefault("GIS_MANIFEST_STRICT","0")`，runtime_manifest.py:645 文档化逃生门），commit 486da5a6a。根因修复属引入线/集成 owner，不在本线排他边界内。
2. **api-docs 漂移**：#2290/#2292/#2294 合并后未重新生成端点目录（813→831 operations）。按 gen_api_docs.py 纪律原地刷新（commit 08ebb8f6d，生成器原文输出无语义创作）。

## E2E 证据

- J1：真实 v1.7.0 rpc-entry 手动实验 + 契约测试（stderr 3 行诊断 / prompt 诚实失败 / 零误执行）。
- J2/J3/J4/J5：既有全真旅程车道在 v1.7.0 上复跑（PI_JOURNEY_E2E=1、g37、abort/429 契约车道）。
- J6：clean clone → submodule init → build → doctor（提交后执行）。

## 性能对照（交错 3×2，中位数，同机同 stub 同 dump）

| 指标 | v1.6.1 | v1.7.0 |
|---|---|---|
| startup→first response | 460 ms | 443 ms |
| prompt→settled | 98 ms | 96 ms |
| 峰值 RSS | 149.9 MB | 151.4 MB |

平价（样本 3/臂，只报中位数；取消延迟 not_measured——本 harness 窗口不可命中，由既有 abort 契约车道覆盖，不编造数字）。

## Review 两轮记录

（Phase 4 后回填）

## 迁移/回退/兼容

- 无数据迁移；回退 = gitlink 回 ef4a1cfc + rebuild + doctor/契约复跑；C25/C26 消费方按能力快照自动降级（v1.6.1 下分类器对无锚点行返回 None）。
- 已知限制：attribution header 恒发（v1.7.0 行为，对自建端点无功能影响）；usage imageOutput 字段 defer；radius.pi.dev 构建期网络依赖（离线环境按 runbook 处置）。
- 线上 CI 未等待声明：全部门禁为本机实跑，未触发/等待远端 CI。
