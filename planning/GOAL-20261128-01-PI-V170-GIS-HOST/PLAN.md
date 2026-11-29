# GOAL-20261128-01 任务计划：Pi v1.7.0 与 GIS Agent Host 深度融合

> 分支 `zcode/goal-pi-v170-gis-host-20261128`；worktree `/home/kevin/projects/webgis/webgis-pi-v170-gis-host-20261128`；
> 基线 origin/master `c8d27ebb2`（含 #2276/#2280/#2283/#2290 已合并集成）。
> vendor/pi：v1.6.1 `ef4a1cfc` → 目标 **v1.7.0** `fb0fe8235`（lightweight tag，
> release 2026-11-27T17:01:43Z，prerelease=false，已 `gh api releases/latest` + `git ls-remote` 双源核实）。

## 上游裁决速记（Phase 0 实证）

- 协议文档 json.md / rpc.md / rpc-extension-ui.md / rpc-commands.md 在 v1.6.1→v1.7.0 **逐字节一致**（本机 git diff 核实）→ 已消费 wire 面零漂移。
- 781 commits、1400 files（+115317/-23832），大头在 `apps/`（900，新增 chord app）与 `packages/chord`（344）——与宿主无关；`packages/coding-agent` 整包 62 files +1497/−234（含 test/docs；其中 `src/` 28 files +372/−135）。
- 宿主相关：#12523 models.json 诊断（`createAgentSessionServices` diagnostics warning，全模式）、`--agent-dir` CLI（PI_CODING_AGENT_DIR 的命令行形态）、OSC 7577 program resume（terminal-only，OSC7577_TOKEN 从子进程 env 移除）、telemetry 移除（breaking：`/api/report-install`、`enableInstallTelemetry`、`PI_TELEMETRY`）、Copilot prompt cache（thinking level/tools/cache warming）、codemode `models.generateImages()` Radius/OpenRouter（GIS 默认不激活）、catalog 变更（cloudflare/ant-ling/qwen4-max）、Bedrock thinking 修复、Windows Ctrl+Break 有序关机。

## WP 分解与验收（勾选制）

### WP1 升级与矩阵
- [ ] §4.6 v1.6.1→v1.7.0 四栏裁决写入 `docs/PI_UPSTREAM_COMPAT_MATRIX.md`（逐条 C1–C24 复核 + 新 C 项）
- [ ] gitlink `fb0fe8235`（mode 160000 保持）+ `build-vendor-pi.sh --reinstall` + manifest
- [ ] `python scripts/pi_doctor.py` 六域 PASS（vendor 域 version=1.7.0）
- [ ] `test_pi_vendor_contract.py` + `test_pi_schema_coercion_golden.py` 绿
- [ ] `PI_JOURNEY_E2E=1 test_pi_stub_llm_journeys.py` 绿
- [ ] 能力快照 14 项在 v1.7.0 下的判定更新（新 feature 需上游事实确凿才纳入）
- [ ] floor v1.5.1 是否上移：裁决记录（默认不动）

### WP2 隔离与恢复
- [ ] `--agent-dir` 在 RPC 模式的上游实证（读 src diff + 实测），决定 adopt/defer
- [ ] 现有 PI_CODING_AGENT_DIR/PI_SESSION_DIR 隔离面复核（env 继承、路径、租户）
- [ ] GIS session 恢复对账（journal/revision/pin/model/权限 digest）证据测试
- [ ] 双会话隔离负例测试（不可见工具不进 active surface、恢复不扩权）

### WP3 诊断与 provider 适配
- [ ] #12523：models.json typed warning → 宿主有界脱敏投影（区分 6 类失败）
- [ ] telemetry 移除清理（仓内 rg 零命中初判 → docs/doctor 复核）
- [ ] Copilot 缓存/Bedrock/catalog 变更只在真实配置时消费；usage 缺失标 unknown
- [ ] 与 #2290 attempt 链/provider health 复用不重复

### WP4 发现与安全
- [ ] v1.7.0 codemode image-gen 不进 GIS active surface（负例 + dump 对账）
- [ ] tool_search 前门 merge、过期 capability 不可调用、nested 执行仍走 ToolDispatchService
- [ ] RPC fault-injection：EOF/异常帧/超大 payload/extension_error/abort 幂等 replay
- [ ] Ctrl+Break/终止信号跨平台行为核对（只观测，不接管 Web 生命周期）

### WP5 旅程
- [ ] J1 非法 models.json typed warning 不误执行
- [ ] J2 成都小学分布 → 原生发现 → GIS tool → MapSpec → 浏览器
- [ ] J3 双会话双模型 profile 重启/恢复 scope/revision 正确
- [ ] J4 队列 abort/部分返回/重试单回执、写不重复
- [ ] J5 provider 不可用降级 + honest diagnostics
- [ ] J6 clean clone + vendor build + doctor + 升级/回退兼容
- [ ] 旧 pin vs 新 pin 性能对照（startup/first event/tool settlement/取消/资源）

## 纪律备忘
- vendor/pi 只动 gitlink；不改 vendor 内源码提交；upstream 问题记 issue + feature-gated adapter。
- 不动 GIS 科学算法/制图验收/历史视图/GeoCompute；共享注册器只做最小 Host 接线。
- 同机 5 线并行：重型构建/测试总 worker ≤4，独立端口/临时目录；不碰他人 worktree。
- 测试失败分基线 vs 本线（同 SHA 同命令重现）；不跳过断言。
