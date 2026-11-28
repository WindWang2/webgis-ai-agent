# PR Body 草稿 — GOAL-20261128-01

标题：`feat(pi-gis): stable Pi upgrade and isolated GIS host capability integration (GOAL-20261128-01)`

## 用户旅程

GIS Agent 用户在 Web 上与 Pi 驱动的会话交互。本 PR 后：
1. vendor pin 升至最新 stable **v1.7.0**（协议 wire 面零漂移——四个协议文档逐字节一致、rpc/session/扩展/schema 源码包零 diff，16 条既有契约车道全部保持）。
2. models.json 配置错误从「静默 Model not found/No API key」变为 **typed 可定位诊断**：vendor stderr warning → 宿主封闭词表分类（models_config_invalid/provider_status）→ `GET /chat/sessions/{id}/runtime` 的 `vendor_diagnostics`（路径脱敏）→ pi_doctor rpc 域探针（能力门控）。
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
- `app/services/chat/pi_rpc_client.py`（`classify_stderr_diagnostic` 纯分类 + `PiStderrDiagnostics.snapshot()` typed 分桶）
- `app/schemas/session_context_views_schema.py` + `app/api/routes/session_model_views.py`（`vendor_diagnostics` 加性投影，桥缺席如实空）
- `scripts/pi_doctor.py`（rpc 域 models.json 警告探针，能力门控：<v1.7.0 自动跳过）
- 测试：`test_pi_vendor_capability_snapshot.py`（v1.7.0 边界 + 活体哨兵推进）、`test_pi_stderr_diagnostics.py`（分类/分桶/脱敏）、`test_pi_subprocess_env_allowlist.py`（新增；OSC7577_TOKEN/DATABASE_URL 剥离）、`test_pi_vendor_contract.py`（+3：J1 broken models.json / C26 agent-dir / 表面纯净）
- 文档：矩阵 §4.6、ADR 0307、runbook（pin 行 + radius.pi.dev 故障表）、PI_RUNTIME_CONTRACT §13、ownership watermark 307

## 测试命令与退出码

（门禁实跑后回填：doctor 六域 / contract+golden / PI_JOURNEY_E2E / 新增单测 / ruff）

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
