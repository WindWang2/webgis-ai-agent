# PLAN — GOAL-20261230-P-PI-V112-INTEGRATION

顺序：组 A（A1→A7）→ 组 B（B1→B7）→ 组 C（C1→C7）→ 收尾。每项完成即记 LEDGER.md。

## 组 A｜vendor Pi v1.11.0 → v1.12.0 六步升级

- **A1** 哨兵两份只读比较：`python scripts/pi_upstream_sentinel.py --from v1.11.0 --to v1.12.0 --output <planning>/sentinel-v1110-to-v1120.md` 与 `--to main`（→ `sentinel-v1110-to-main.md`）；协议四文档逐字节 + constrained-sampling.ts 人工 diff（`git -C vendor/pi diff v1.11.0 v1.12.0 -- packages/ai/src/…/constrained-sampling.ts`）；Changed/Fixed 四条逐条裁决入 SENTINEL §17。
- **A2** 六步：worktree `git submodule update --init vendor/pi` → `git -C vendor/pi checkout 145f6b3a…` → 宿主 `git add vendor/pi`（gitlink 160000→145f6b3a）→ `npm_config_registry=https://registry.npmmirror.com bash scripts/build-vendor-pi.sh --reinstall`（构建计数 1/2）→ 基线 doctor 读数（P5 final 产物）vs 升级后 `pi_doctor.py` 预算字段逐字节比对 → 契约双件 + golden → `PI_JOURNEY_E2E=1` stub 旅程 → C 项复核记账。
- **A3** 供应链：vendor 锁内 semver 实际版本核对（`git -C vendor/pi show 145f6b3a:packages/…/package-lock.json` grep semver）；Radius MCP / Google AI Ultra 文案影响；bash 超时消息修复 #11613 对宿主诊断解析影响（`pi_rpc_client.py` 错误文本匹配面 grep）；零宿主依赖文件改动核查。
- **A4** 模型数据键：`model_data_cache_key` vs pin 提交聚合器 digest 对账（`scripts/model_catalog_drift_check.py` 本地等价命令）；碰撞复现判定与防旧数据证据。
- **A5** 回归：v1.11.0 directCallError 单元 + 活体旅程、Pi 对话链、决策辅助、预算 CLI JSON、结构性能门禁、工具说明护栏。
- **A6** strict 清单按命令重生成 + doctor surface/extension 零漂移。
- **A7** ADR-0366 + 兼容矩阵 §3 v1.12.0 节 / §4.18 / §5 行 + 运行时契约 §27 + PR body 升级前后读数与回退口径。

## 组 B｜运行时韧性与回合预算治理

- **B1** 证据链：固定 `PI_RPC_TIMEOUT` 重 execute_python 链复现超时→空响应；落基线测试（复现脚本/测试文件）。
- **B2** 分层预算：心跳保活 + 工具级期限账本 + 整轮硬预算；超时返回 typed 预算耗尽（`error_class=pi_turn_budget` 等）+ 已执行工具进展，禁空响应。落点：`pi_rpc_client.py` collect/issue、`agent_pi_bridge.py` stream_prompt 空响应分支、`pi_bridge_timeouts.py`、`pi_turn_closing_window.py`。
- **B3** catalog 自愈可观测：`_heal_catalog_poisoned_worker`（bridge :2633-2669）补结构化指标 + 审计事件（worker_catalog_missing/respawn/cooldown），零凭据/绝对路径泄漏；失败诚实拒绝不变量测试。
- **B4** 终态状态机：超时/取消/willRetry 交错测试；`agent_end` 非终态与 `agent_settled` 终结不变量；零 active_turn_id 残留。
- **B5** F322/F386 回归与不变量加固（prototype/agent_harness 仅 SSE/回调清理段）。
- **B6** 域回归 + j101（registry j93 行前 + `journeys/j101-*.journey.ts`）。
- **B7** 文档：ADR-0366 §B、契约 §27 运行时节、PR body 超时前后读数与自愈指标样例。

## 组 C｜决策辅助与模型目录消费深化

- **C1** 消费三栏表（已消费/未消费/触发条件）：directCallError 8 面、dispose()、classifier/image models、egress pinning hook。
- **C2** 采样账本：`tests/unit/chat/test_pi_decision_assist_default_eval.py` 骨架扩展——按决策类别/候选集/触发原因/成本/延迟的本地可复现评估入口（脚本或测试 + 快照 JSON）；明确区分本地回放与无线上采样。
- **C3** 缓存键根因：`build-vendor-pi.sh` 缓存键校验段绑定 pin commit digest；键同来源不同拒绝复用（manifest 记录来源 (pin, key)，播种时校验）；`model_catalog_drift_check.py` 同步；升级构建拒绝旧缓存测试。持久化需要时迁移 0134（`--alloc` 领号）。
- **C4** egress 对齐：v1.12.0 模型数据核对（只核对不手改）；classifier/image 条目与 `egress_gate.py` provider origin pinning 一致性核对（无「模型→单价」表，ADR-0355 的 egress index = origin pinning + 决策日志索引——按实际结构对齐）。
- **C5** 观测面板：`pi-observability-panel.tsx` 展示决策触发原因/directCallError 事件/egress 成本（usage_summary 已有 cost——补 decision_assist 带外面）；strict 清单重生成；doctor 预算零漂移。
- **C6** 回归：决策辅助/日志索引/会话分叉合并/预算 CLI/结构性能门禁；j102（registry j92 行前）。
- **C7** 文档：ADR-0366 §C、矩阵/契约新节、PR body 采样样例与缓存键前后对比。

## 收尾

1. `git fetch origin && git rebase origin/master`；2. `check_integration_preflight.py`；3. `refresh_derived_artifacts.py --check`（只取证）；4. 对另两条同波分支 `simulate_merge.py --stdout`；5. `bash scripts/ci-local.sh --fast`；6. 关键验证复跑第二遍；7. 独立对抗 review（只读 subagent 1 名）→ P0/P1 清偿；8. push + `gh pr create`（body 按 pr-body-template 八节；写明未使用 CI）；9. LEDGER 完结行。PR 不合并。
