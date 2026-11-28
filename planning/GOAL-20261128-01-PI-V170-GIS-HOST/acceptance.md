# Acceptance（验收对账，逐项证据）

## 上游裁决（WP1）

- [x] 最新 stable 双源核验：`gh api releases/latest`（v1.7.0，2026-11-27T17:01:43Z，prerelease=false）+ `git ls-remote --tags`（v1.7.0 → fb0fe8235，lightweight 无 `^{}`）；v1.6.1→v1.7.0 单步，无中间正式版。
- [x] 协议四文档逐字节一致（`git diff ef4a1cfc fb0fe8235 -- docs/{json,rpc,rpc-extension-ui,rpc-commands}.md` = 空）；rpc/session/extensions/schema/agent src 包零 diff。
- [x] 矩阵 §4.6（C1–C24 保持 + C25/C26 消费 + C27–C32 记账）+ ADR 0307 + watermark 307。
- [x] gitlink fb0fe8235 mode 160000（`git ls-tree` 待最终提交时复验）；`.gitmodules` canonical URL 未动。
- [x] build manifest：pin fb0fe8235 / describe v1.7.0 / node v24.21.0 / entry_sha16 180309a8abcad75d（builder=A 0301 脚本）。
- [x] pi_doctor 六域全 PASS（2026-11-29 实跑：build/extension/surface/rpc/env PASS；surface 619 tools native 7/7 deferred 612——+90 为 #2291–#2294 集成他线工具；vendor 域 WARN=gitlink 未提交前 drift 预期，提交后消除；**rpc 域 C25 探针 modelsJsonWarning=true**，modelsJsonStderr 捕获 `Warning: models.json error: Invalid models.json schema:`）
- [x] 契约车道 19/19 PASS（16 既有全绿 + J1 broken-models-json + C26 agent-dir + 表面纯净；修一次允许集漏 webgis_cartography_status）+ golden 2/2 PASS（203s）
- [x] PI_JOURNEY_E2E=1 stub journeys PASS（133.8s，含 J2 成都小学全真旅程）
- [x] g37 session model journeys（J3 佐证）：**baseline-blocked → 逃生门下 PASS**。详见「基线失败甄别」节
- [x] ruff 全部改动文件 All checks passed
- [x] 能力快照 16 项（14 + models_json_diagnostics + agent_dir_flag）；floor v1.5.1 不动

## 基线失败甄别（g37 boot 失败，2026-11-29）

- 症状：g37 driver boot 失败 `app/bridge did not become ready`。
- 真因（driver 独立运行取证）：`app/main.py:427` lifespan 早期
  `validate_runtime_manifest_strict` 抛 `capability_id_dangling` ×14
  （webgis_scenario_*×8、webgis_diagram_symbol_*×3、webgis_*_paper_scale_generalization×4 等——
  **#2274/#2275/#2287 等他线经 #2288/#2289 集成的工具**声明了
  CapabilityRegistry 中不存在的 capability id）→ 应用启动即崩。
- 本线无关证明：① 崩点在 Pi 身份/桥接线（app/main.py:463-484）**之前**，
  本线任何代码未被执行；② `git diff --stat` 与 manifest/registry/capability
  声明面零交集（唯一 grep 命中是本线测试文件名）；③ 处置用错误信息自带的
  文档化逃生门 `GIS_MANIFEST_STRICT=0`（strict 校验的预期降级路径）。
- strict=0 下 g37 全绿（130s）：J0 模型切换读回、J3/M06 respawn 后偏好
  重应用 + usage 累计不归零全部验证 —— v1.7.0 会话/恢复语义无回归。
- **处置升级**：g40/g44 旅程早已在 driver 内 `setdefault("GIS_MANIFEST_STRICT","0")`
  （同因处置先例）；g37 写作早于该批合并故缺此行。已按同款惯例给 g37
  driver 补一行（commit 486da5a6a，注释引用根因与 runtime_manifest.py:645），
  复跑无外部 env 全绿。
- 移交事项（不属本线范围）：master 集成树的 manifest/capability 注册一致性
  需由引入线或集成 owner 修复；在修复前，任何走 strict 校验的全栈 boot
  在本机均会失败（与 pin 无关）。

## J1（非法 models.json 不误执行）— 真实 v1.7.0 rpc-entry 实证（2026-11-28）

- stderr 诊断三行：`Warning: models.json error: Invalid models.json schema:` / `  - providers.webgis.models.0.contextWindow: must be number` / `File: /tmp/pi-contract-*/models.json`；随后 `Warning: No models available.`。
- get_state success=true（进程存活，model=unknown）；prompt success=false + 非空 error（"No API key found..."）；**零 agent_settled、零 tool_execution_start**。
- 契约测试：`test_v170_broken_models_json_warns_and_does_not_misexecute`；doctor rpc 域探针（能力门控）+ 宿主 typed 投影单测。

## C26（--agent-dir RPC 生效）— 真实实验

- 无 PI_CODING_AGENT_DIR env、仅 `--agent-dir <tmp>`：stub-model 解析成功（get_state model.id=stub-model, provider=webgis）、全 turn settle（agent_settled aborted=false）、active surface 11 tools、零 models.json 警告。
- 契约测试：`test_v170_agent_dir_flag_resolves_profile_in_rpc_mode`；宿主 spawn 不改（env 通道为权威），上游 flag 无路径校验 → 禁止透传用户可控路径（矩阵/契约文档已记）。

## C30（图像生成不进 GIS 面）— 实证 + 契约

- C26 车道 toolsAdded == {webgis_map_intent, webgis_execute, tool_search, codemode}（无任何图像工具）；codemode 工具描述提及 models 全局属文档文本。
- 契约测试：`test_v170_surface_exposes_no_image_generation_tools`（加性锁定：上游未来把图像注册成工具即红）。

## 性能对照（交错 3×2，中位数；2026-11-28 本机，stub=本地 node，同一 dump/extension/env）

| 指标 | v1.6.1（ef4a1cfc） | v1.7.0（fb0fe8235） | 裁决 |
|---|---|---|---|
| startup→first get_state response | 460 ms（446/477/460） | 443 ms（443/428/460） | 平价（噪声内） |
| prompt→first event | 6 ms | 5 ms | 平价 |
| prompt→agent_settled（1 工具往返+终文） | 98 ms（98/113/96） | 96 ms（96/97/82） | 平价 |
| 峰值 RSS（子进程 VmHWM） | 149.9 MB | 151.4 MB | 平价（+1%） |
| models.json stderr 警告 | 0 | 0（合法配置无警告） | 符合预期 |
| abort→settled 延迟 | **not_measured**：本 harness 工具对不可达 API 立即报错，窗口不可命中——取消语义由既有契约车道覆盖（test_abort_mid_tool_settles_aborted / abort_batch），不在本对照中编造数字 |

样本规模 3/臂 → 只报中位数，不声称 p95；同机负载有他线活动（load ~4-5），交错采样降漂移。

## 隔离与安全（WP2）

- [x] env 白名单负例单测（OSC7577_TOKEN/DATABASE_URL/JWT_SECRET 不出 env；PI_ENV_PASSTHROUGH 显式 opt-in 语义锁定）——新增 `tests/unit/test_pi_subprocess_env_allowlist.py`
- [x] `_isolate_vendor_session`/CONC-F1/turn lease/preference revision 复用既有权威（B findings §4）；g37 已证 respawn 后偏好重应用与 usage 累计不归零——不重造会话引擎
- [x] C27 禁入 Web 面（矩阵/契约文档显式声明 + env 剥离测试）

## 供应链（WP1/J6 观察项）

- [x] vendor/pi 无源码修改（B：`git status --porcelain` 仅 ?? .build-manifest.json；HEAD=fb0fe8235）
- [x] v1.7.0 构建新增外网目录源 radius.pi.dev（`--strict` 下 TLS 抖动致首跑失败，重跑成功）→ runbook §3 故障表已记；J6 clean-clone 时如实复验
- [ ] clean clone 端到端（J6）：待跑
