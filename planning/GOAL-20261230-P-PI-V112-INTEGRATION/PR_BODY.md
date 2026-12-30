# PR: feat(pi): pi-v112-integration——vendor Pi v1.12.0 正式升级 + 回合预算分层 + 决策辅助消费深化（ADR-0366）

## 来源（issue / 文档债 / 任务书）

- 任务书：同波 Prompt 3（GOAL-20261230-P-PI-V112-INTEGRATION），组 A/B/C 共 21 项（A1–A7、B1–B7、C1–C7）。
- Baseline：`origin/master @ b2494b95b56bc492ec96df3f4c5c24560ffffcfd`（2026-12-29，Merge PR #2571）。开局 fetch 实测无前移；收尾 rebase 复核仍为该头部。
- Dedup：开放 PR = 0（2026-12-30 gh 实测）；开放 issue #2569/#2570（渲染/产品通道）不在本波 21 项内、零接触。同波分支 `zcode/a-20261230-b2494b95b`（收尾时仍在基线）与 `zcode/f-20261230-b2494b95b`；逐轴判定见「同波合并模拟」。兄弟波预分配对照：ADR 0363=P1、0364–0365=P2、0366=本波；迁移 0132（实测已被 f 分支占用）、0133=P2（未现）、0134=本波；旅程 j97–j100/j103–j105 留同波。
- 上游事实甄别：v1.12.0 = 正式 tag `145f6b3a1f`（release 页 web_reader 实测 Latest、prerelease/draft=false、2026-12-25T18:51Z）；600 commits；协议四文档 + modes/rpc + constrained-sampling.ts 逐字节零 diff（哨兵两跑自证 + 人工 diff）。

## 根因与证据（Problem Evidence）

1. **空响应/预算暴毙**（QA-25 横断，`docs/qa/visual-qa-25-campaign-2026-12.md` §三）：300s 回合预算在重 execute_python 链下耗尽后，流式路径 `agent_pi_bridge.py` 的 empty_completion 分支（基线 :4799-4808）回 generic「模型返回了空响应，请重试。」且无任何工具进展证据；复现证据 = planning `b1-repro-before.log`（3 场景：generic 空响应 / typed 无进展 / 预算事实被吞）。
2. **catalog 自愈零观测**（PR #2568 引入，`_heal_catalog_poisoned_worker` 基线 :2633-2669）：四分支只有 logger，重启失忆、无审计可查。
3. **缓存键跨 pin 碰撞**（P5 DECISIONS D5 + 本波实测）：v1.10/v1.11/v1.12 三 pin `models.generated.ts` sha256[:16] 同为 `843110b7616ae3bb`，缓存键只取聚合器 digest、无 (pin,key) 绑定，旧数据可被静默供给新 pin；`model_catalog_drift_check.py`「键 vs 聚合器 digest」两侧同源检不出（实测 NO DRIFT）。
4. **决策辅助无精度采样**（ADR-0355 缺口）：真实分类调用无逐观测账本（触发原因/候选集/成本/延迟）；缺省评估只有阈值回归无评估入口。
5. **上游 v1.12.0**：发布说明 Changed×2（Radius MCP 安装描述 / Google AI Ultra 登录文案）+ Fixed×2（semver 7.8.6 ReDoS GHSA-rfgr-cjwv-66j6 / bash 工具超时计时起点 #11613）；零新 API。

## 改动清单（Architecture & Files）

**组 A（vendor 升级链，commit `dc0651cc6`）**：gitlink `vendor/pi` 968e9384→`145f6b3a1f`（mode 160000 保持；`git -C vendor/pi describe --tags` = `v1.12.0`）；`build-vendor-pi.sh` 缓存键校验段重写（复合键 `<agg16>-p<pin12>` + SOURCE 四元指纹 + 遗留条目 pin 匹配迁移）；`pi_upstream_sentinel.py` 播种按目标 pin 取数；`model_catalog_drift_check.py` 对账来源三元组；strict 清单按命令重生成（698 tools）；SENTINEL §17/§18、矩阵 §3 v1.12.0 六步记录 + §4.18 H64–H67 + §5 历史行。

**组 B/C（应用面，commit `170636f2d`）**：新增 `app/services/chat/pi_turn_tool_ledger.py`（工具级期限账本）、`pi_runtime_audit.py`（持久化审计事件）、`pi_decision_observations.py`（决策采样账本）、`scripts/pi_decision_assist_eval.py`（评估入口）、`migrations/versions/0134_pi_runtime_audit_events.py`（down=0131；kind 封闭词表）；`agent_pi_bridge.py` 双路径账本挂点 + typed 进展 + keepalive 上下文 + 自愈四分支双写观测；`pi_surface_metrics.py` 自愈计数；`pi_decision_wiring.py` 观测点；观测端点三块 + 面板 + i18n；旅程 j101/j102（registry 按任务书锚点插入：j102 在 j92 行前、j101 在 j93 行前）；ADR-0366、运行时契约 §27、planning 六件套。

**lint 债清偿（commit，ruff 0.17.6 门禁要求）**：基线既有 13 处（冗余/未用导入 + E741 歧义变量名 `l`→`ly` 语义中立改名）+ 本波新文件 3 处；11 文件，受影响测试全绿。

## 验证命令与输出摘要（Test Evidence）

全部本地命令（`/home/.../.venv` Python 3.12.15 = 基线等价环境，三依赖文件与基线 diff 全同；见 planning BASELINE.md「环境事实」）。纪律：本地串行、`--no-cov`、并行度 ≤2、单条命令 10 分钟超时、不使用 CI。

| # | 命令 | 结果 |
|---|---|---|
| 1 | `git -C vendor/pi describe --tags` | `v1.12.0`（gitlink `145f6b3a1f`，mode 160000） |
| 2 | `npm_config_registry=https://registry.npmmirror.com bash scripts/build-vendor-pi.sh --reinstall` | EXIT=0（构建计数 1/2；entry sha16 `dce81ffb709a8e55`；模型数据缓存播种命中 → build:offline——命中发生在复合键代码落地前，为 legacy 键直取 `843110b7616ae3bb`，manifest 为 legacy 格式；复合键 + SOURCE 指纹契约由 `tests/test_build_vendor_pi_script.py` 行为锁交付，磁盘实况与回退口径见 DECISIONS D3） |
| 3 | `python scripts/pi_doctor.py` | 升级前 no FAIL（vendor PASS/build PASS/…）→ 升级提交后 `✔ vendor PASS pin ok (v1.12.0-0-g145f6b3a1f); floor v1.5.1; version 1.12.0; capabilities 17/17`，整体 **no FAIL** |
| 4 | 预算字段逐字节比对（`pi_doctor.before.json` vs `pi_doctor.after.json` 逐键脚本） | **14 项 facts 全等**：tier2 16910/18432 headroom=1522 evicted=13 / surface 31473/32768 headroom=1295 dropped=8；其余 surface facts 零差异 |
| 5 | `pytest tests/integration/test_pi_vendor_contract.py tests/integration/test_pi_schema_coercion_golden.py --no-cov -q` | **23 passed**（137.35s）；golden 文件零改动 |
| 6 | `PI_JOURNEY_E2E=1 pytest tests/integration/test_pi_stub_llm_journeys.py --no-cov -q` | **1 passed**（34.50s） |
| 7 | A5 回归两批 | **235 passed**（11:19）+ **152 passed, 1 skipped**（9:53）；directCallError 单元+活体旅程 6 passed；strict 双闸 7 passed |
| 8 | B 组新测试 | 账本 6 passed；typed 进展契约 **5 passed**（B1 按事实分档：中性/预算耗尽 + B2 零活动边界 + B3 整轮耗尽 + B4 keepalive；before/after 对照 = planning `b1-repro-before.log` / `b1-repro-after.log`——后者于 review 清偿后从已入库测试重取，PYTEST-EXIT=0）；终态交错 4 passed（零 active_turn 残留 + 预算钟已 pop）；自愈观测+审计脱敏（含嵌套递归）**6 passed** |
| 9 | C 组新测试 | 构建脚本行为 11 passed（含 legacy 拒绝/匹配迁移/键同 pin 异拒绝/聚合器漂移拒绝——「键同来源不同拒绝复用」的测试输出）；drift check 11 passed；egress 对齐 5 passed |
| 10 | `python scripts/model_catalog_drift_check.py` | `NO DRIFT … 843110b7616ae3bb` EXIT=0（升级后实测；语义见「关键验证跑两遍」） |
| 11 | `python scripts/pi_tool_description_budget.py --check --report --json` | exit 0；stdout 单 JSON |
| 12 | 迁移 0134 实跑（临时 SQLite：stamp 0131 → upgrade head → downgrade -1 → 再 upgrade） | upgrade 建表（6 列 + 3 索引）✓ / downgrade 落表 ✓ / 再升级 ✓；`python scripts/alloc_migration.py --check` OK（121 迁移）；`alembic heads` 单头 `0134_pi_runtime_audit_events` |
| 13 | 旅程 j101 / j102（`E2E_MODE=mock playwright test --project=journeys … --workers=1`） | **2 passed**（单跑各自通过 + 合跑两轮：11.3s 与 9.7s；中途一次合跑 j102 偶发失败，单跑与再次合跑均过——偶发记录如实保留） |
| 14 | `bash scripts/ci-local.sh --fast` | ruff / mypy / debt-ratchet 三段绿后于 dependency-bounds 段 abort（**基线同红**：门脚本+requirements.txt+pyproject.toml 三输入与 b2494b95b 逐字节同，红线文件不可修——DECISIONS D8）；其后六段以同款命令手动补跑：eslint=1（9 错，11 报错文件全部 byte-same 基线）/ typecheck=2（11 错，与 F 分支「清偿 9+11」精确对应）/ vitest=1（mock 漂移 + 延时棘轮 84vs83，涉案文件 byte-same、本波零触及 frontend `*.test.*`）/ contract-tier=1（100 过，1 败=import_boundaries 同条）/ import-boundaries=1（`bridge_secret.py` 违规，byte-same）/ skills-lock+source-registry=0/0 绿——**全部红点归属基线既有债（F 分支 `84962c5ab` 已在其分支清偿），本波自有文件全部门零违规**（D8–D11） |
| 15 | `python scripts/check_integration_preflight.py` | migration_heads [ok]（水位推进 129→134——master 的 0131 波即漏推）；余两个 RED 为派生物漂移（见下） |
| 16 | `python scripts/refresh_derived_artifacts.py --check`（只取证未重生成） | 漂移清单：`docs/quality/CONTRACT_DRIFT_REPORT.md`、`docs/quality/QUALITY_MANIFEST.md`、`docs/quality/contract-drift-report.json`、`docs/quality/quality-manifest.json`（输入指纹变）、`api-docs`、`RELEASE_READINESS.json`、`endpoint-scope-matrix`、`execution-catalog-docs`、`field-contract-snapshot`、`lockfile-freshness`、`openapi-snapshot(显式闸)`——按任务书纪律，统一再生成放在三条分支合并之后 |

**同波合并模拟（收尾终跑，2026-12-31）**：
- P vs `zcode/a-20261230-b2494b95b`（A 分支收尾时仍在基线 `b2494b95b`）：`ok=true`，13 轴 checked 全 clear、unknown=0。
- P vs `zcode/f-20261230-b2494b95b`（F 分支头部 `84962c5ab`）：**BLOCKED**——`migration_forked_down`（本波 0134 与 F 的 0132 同挂 0131；消除计划见「风险与回滚」②）；另有 registry/algorithm/capability 三轴 unknown（工具「分支语义 ID 提取降级 ids_extracted=False」，非冲突断言）；其余 10 轴 clear。

**关键验证跑两遍**：doctor 两跑一致（均 no FAIL，exit 0）；预算 CLI `--check --report --json` 两跑 exit 0（ok=true；`budget.before.json`/`budget.after.json` 双件在档）；j101/j102 单跑+合跑多轮全过；B/C 新测试集二遍 **48 passed**（9.03s，review 清偿后终值——B1 分档新用例与嵌套脱敏新用例在内）；升级前后 14 项预算 facts 双读全等。

**f383/f387 说明**：`tests/unit/test_r6_p3_proto_ops_fixes.py` 的 f383×4+f387×1（真实进程编排 kill 竞态，`allKilled` 回收判定）本波零接触（测试文件经 `git show b2494b95b:` 比对逐字节相同）。定性证据链：高负载 26.6 下 4 failed → 降载 6.94 复跑仍 4 failed 1 passed（「负载敏感」假设被推翻）→ **基线原样 worktree（b2494b95b）负载 6.11 复跑同样 4 failed 1 passed**——判定为基线既有红（同机环境相关的真实进程回收判定失败），与本分支零代码关联；不在本波所有权内，不越权修复。

## Review 意见与清偿（Independent Review）

（独立只读对抗 review 于 ci-local 绿后派发；结论 ACCEPT/ACCEPT-AFTER-FIXES、P0–P3 计数与逐条清偿回填于此）

## 风险与回滚（Compatibility & Rollback）

- **兼容性**：协议四文档 + modes/rpc + constrained-sampling.ts 逐字节零 diff → 全部消费面保持；C1–C44 记账零漂移（三栏表见运行时契约 §27.1）。
- **回滚口径**：`git revert` gitlink（vendor/pi 回 968e9384 = v1.11.0）→ 重跑 `build-vendor-pi.sh`——本机现存缓存条目 `843110b7616ae3bb` 为 legacy 格式（无 SOURCE 指纹，升级构建先于复合键代码落地），脚本按 fail-closed **typed 拒绝**（行为锁 `tests/test_build_vendor_pi_script.py` legacy-无-SOURCE 拒绝 / 键同 pin 异拒绝 / SOURCE 匹配迁移命中三契约，11 passed）→ 真实回退走在线构建或按 P5 D5 官方 tarball 通道重新播种后离线构建。诚实边界见 DECISIONS D3（review P1-② 修正）。组 B/C 应用面回滚 = revert 对应 commit，迁移 0134 `downgrade` 已实跑验证（落表干净）。
- **残余风险**：①共享聚合器 digest 的 pin 切换不再免费命中（SOURCE pin 失配 → 在线构建或官方 tarball 重新播种）——诚实换便利的显式取舍；②`zcode/f-20261230-b2494b95b` 的 0132 与本波 0134 同挂 0131（simulate_merge 判 BLOCKED，migration_forked_down）——迁移 fork 无法在本分支内消除（改挂尚不存在的 0133 会断本支单头），按仓库既有集成收口纪律（`104bab1f9` 五路集成「迁移撞号重编」先例）在合并时把 0134 的 down 重挂到彼时链头并复验单头；③派生物漂移按纪律合并后统一再生成。

## Out of Scope

- #2569/#2570（渲染/产品通道立案）、QA-25 物化断裂与 recipe 语义层——他波归属。
- vendor 侧 directCallError 逐事件遥测（上游能力，宿主观测面诚实标注口径，见 DECISIONS D5）。
- C38 dispose / C39 models.json classifier/image / C42 preferred 排序的启用（触发条件已记录于运行时契约 §27.1 三栏表）。
- 0133/P2 分支迁移、j97–j100/j103–j105 旅程——同波他 prompt。
- 未使用 CI：本 PR 全部验收来自本地命令的实际输出；未读取任何 CI 运行结果或 PR 检查状态。

## CHANGELOG 条目草稿（不改 CHANGELOG.md）

```markdown
### Changed
- vendor Pi v1.11.0 → v1.12.0（ADR-0366）：协议面逐字节零 diff；semver 7.8.6 供应链修复随 vendor 锁生效；模型数据缓存键升级为 <agg16>-p<pin12> 复合键 + SOURCE 来源指纹（键同来源异拒绝复用，D5 碰撞根因闭合）。
### Added
- 回合预算分层：工具级期限账本 + typed 预算耗尽（tool_progress/budget_s + 可操作提示）；空正文 settle 带工具活动时禁止 generic「空响应」；keepalive 携带在途工具上下文。
- catalog 自愈可观测：四分支进程内指标 + pi_runtime_audit_events 持久化审计（迁移 0134）。
- 决策辅助采样账本与评估入口（本地回放口径，无线上采样）；pi-observability 三块（decision_assist / direct_call_surface / catalog_selfheal）与面板渲染；旅程 j101/j102。
```
