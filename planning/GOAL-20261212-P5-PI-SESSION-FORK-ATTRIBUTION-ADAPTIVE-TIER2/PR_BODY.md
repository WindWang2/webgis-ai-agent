# p5: Pi 会话分叉产品化 + provider 切换事件归属修复 + 决策摘要去截断 + tier2 饱和轮自适应 + 线上精度采样管道就绪 + 哨兵复跑（ADR-0342）

**Base:** `origin/master` `55aff956c`（2026-12-12）· **vendor pin:** v1.8.0（gitlink `867444aa6`，不变）· **floor:** `v1.5.1`（不变）· **ADR:** [0342](docs/adr/0342-pi-session-fork-attribution-decision-summary-full-tier2-adaptive.md)

## 摘要（八个工作包）

| WP | 交付 | 关键面 |
|---|---|---|
| WP1 | provider 切换事件会话归属修复 | `record_provider_switch` 归属链：显式参数 > RuntimeContext > `bind_out_of_band_scope`（复用用量台账读取器）> 空串；台账三桶（attributed/unattributed/`unattributed_by_design`〔failback 设计性不归属，不进分母〕）+ `attributed_ratio`（分母 0 → None）；pi-observability 端点加性键 + 前端面板 + pi_doctor 跨进程 JSONL 扫描 |
| WP2 | 决策摘要去截断 | `decision_log_summary` 分页全量：`pages` 游标链（页 256、页数不限、尾页 `next_cursor=null`）；导入侧游标完整性校验（缺页/断链/计数矛盾 → 422）；`truncated` 仅显式 `max_entries` 时出现并带 `truncation_reason=explicit_limit`；旧 v1 包（无 pages 键）兼容 |
| WP3 | 会话分叉产品化 | `POST /chat/sessions/{id}/fork {turn_id}`：新会话（`fork-<uuid12>`，归属调用者）+ 该 turn 时刻检查点继承（revalidate：unchanged → `resumed` / 漂移 → `requires_replan` / 非最新 turn → `absent` 如实）+ 用量起点清零（成本不继承）+ 决策日志 `session_forked` 分叉点 + 幂等；`HOST_FORK_ENTRIES` 第 4 入口 |
| WP4 | 分叉对比 | `GET .../fork-compare?other=`：族判定（family root 相等，否则 422 `fork_family_mismatch`）+ 各侧决策日志（分叉后新增）/ 用量成本 delta / 检查点状态；other 越权 404；workflow compare 差异模型风格 |
| WP5 | tier2 饱和轮自适应 | 预算 `_tier2_schema_budget_bytes(n_relevant) = 18KB + min(max(n-1,0)×2KB, +6KB)`；回退开关 `TOOL_SCHEMA_TIER2_ADAPTIVE=0`；显式 `TOOL_SCHEMA_TIER2_BUDGET_KB` 语义不变 |
| WP6 | 线上精度采样管道就绪 | armed 即生效：nightly lane 文件内新增 `test_fallback_signal_live_sample_capture`（落盘 `planning/PI_FALLBACK_SIGNAL_LIVE_SAMPLES/latest.md`，读取说明 = 哨兵 §9）；chaos 语料五类 ×3→×11 |
| WP7 | 哨兵复跑 | `--from v1.8.0 --to main`（领先 2004 commits）+ `--to v1.10.0`（新发布 tag）：四文档零 diff、隔离构建 PASS、契约 23 passed；**不升 pin、不改 floor**（哨兵 §8） |
| WP8 | 文档/诊断 | pi_doctor：`fork_seam`（supported/unavailable）+ `provider_switch_attributed_ratio`；矩阵 C20 行 + §4.11；ADR-0342；契约 §21；哨兵 §8/§9 |

## 分叉流程说明（WP3/WP4）

1. `POST /chat/sessions/{id}/fork {"turn_id": "..."}` —— 路径会话 = 来源（`require_owned_session` + `get_current_user`，匿名依赖层 401）；
2. 服务层：幂等检查（同 source+turn 已有分叉 → 原样返回 `idempotent=true`）→ turn 存在性（ChatTurnRuntime，不存在 typed 404 `turn_not_found`）→ 建 `fork-<uuid12>` Conversation 行（归属调用者，匿名需 owner_token）→ 检查点继承（latest 且 `task.turn_id` 匹配；历史序列原地覆写不保留 → 非最新 turn 如实 `absent + checkpoint_absent_for_turn`）→ revalidate（unchanged → `resumed` / 漂移 → `requires_replan`；blocked 透传）→ 用量起点披露（新会话三账零行；`cost_not_inherited: true`）→ fork meta/index 落账 → decision_log `session_forked`；
3. 分叉后两会话独立演进（各自治账、各自检查点 alias、互不继承）；
4. `GET /chat/sessions/{id}/fork-compare?other=<fork_id>` —— 双向归属校验 + 族判定后输出各侧决策日志（分叉后新增）、用量与 `cost_delta_micro_usd`、检查点状态。

## pi_doctor 六域输出（本分支实跑）

```
✔ vendor     PASS  pin ok (v1.8.0-0-g867444aa6); floor v1.5.1; version 1.8.0 (entry_probe); manifest consistent; capabilities 17/17
✔ build      PASS  rpc entry ready (bundle); node v24.21.0; manifest consistent
✔ extension  PASS  loads clean; registers 2 tools; constrained_sampling=1
✔ surface    PASS  673 tools; native 7/7; proxy=webgis_execute; abi=v3; fingerprints=673; exposure direct=7 deferred=666; strict_ratio=636/673 (94.5%); strict_upload_eligible=636 optout_transform_unsafe=0; strict_upload_eligible_ratio=0.945; constrained_sampling_enabled=true; constrained_sampling_ratio=636/636 (100.0%); provider_strict_upload=enabled; strict_fallbacks_observed=0; fallback_signal_precision=1.0 (chaos 55/55; sample_source=chaos); cache_hit_rate=unavailable (OperationalError); provider_switch_count=0 (decision_log); provider_switch_attributed_ratio=unavailable
✔ rpc        PASS  handshake/turn/settled ok; events: agent_start,turn_start,message_start,message_end,message_update,tool_execution_start,tool_execution_end,turn_end,agent_end,agent_settled
✔ env        PASS  bridge secret resolvable; entry self-contained
✔ continuation PASS  restore seam supported (entries: 4); export_import_check=ok; fork_seam=supported

runtime mode: native — vocabulary shared with /health.agent_runtime_mode
pi_doctor: no FAIL (WARN allowed) — vendored Pi runtime healthy
```

（`attributed_ratio=unavailable` = 本进程 decision_log 无切换事件样本 —— 空态不写假值；指标在有事件后输出三桶口径比值。）

## tier2 自适应前后指标（离线回放）

| canonical case | 前（18KB 固定） | 后（自适应） | 基线 |
|---|---|---|---|
| no_domain_first_turn | 18683 chars / 33 tools | 18683 / 33（**逐字节一致**，0 相关域无加成） | 20195/34（不动） |
| network_turn（单相关域） | 34243 / 49 | 34243 / 49（**逐字节一致**，1 相关域无加成） | 35755/50（不动） |
| multi_domain_turn（7 相关域） | 34698 / 51 | 39459 / 55（预算 18→24KB，相关域尾部 4 件回收） | chars 显式重锚 36210→39459；count 55 ≤ 52+3 slack（旧基线仍守） |

结构门 `tests/quality/test_structural_perf_gates.py` 7 passed；`STRUCTURAL_UPDATE_BASELINES` 全量重锚被拒绝（会把未变化 case 的天花板抬高）——仅手改 multi_domain chars 一项，其余基线不动。

## 验收命令与结果

| 验收项 | 结果 |
|---|---|
| `git -C vendor/pi describe --tags` | `v1.8.0`（0-g867444aa6）✓ |
| `bash scripts/build-vendor-pi.sh` | exit 0（缓存命中）✓ |
| `python scripts/pi_doctor.py` | 六域 PASS；`fork_seam=supported`、`provider_switch_attributed_ratio` 在列（见上）✓ |
| provider_switched 归属测试 | 5/5（流式 / 非流式带外 / 归属链优先级 / 无法归属计数+failback 分母 / kill-switch 空态）✓ |
| 决策摘要分页测试 | 12/12（完整+游标链 / 超长零截断 / 显式限制+原因 / 空日志 / 坏行 / 导入 5 型拒绝 / 合法链 / 旧包兼容）✓ |
| 分叉测试 | 9/9（创建归属 / unchanged 继承 / rebind_required / absent 如实 / 用量起点 / 决策日志分叉点 / 幂等 / turn 404 / 非本人 404）✓ |
| 分叉对比测试 | 4/4（同族放行+分叉后口径 / 用量成本 delta / 跨族 422 / other 越权 404）✓ |
| tier2 自适应测试 | 6/6（单域零漂移 / 多域扩容 / 回退开关 / 显式 env / 纯函数 / 确定性）+ 回放不回退（见上表）✓ |
| chaos 每类 ≥10 | 五类 ×11 = 55 条；`precision=1.0 (chaos 55/55)`；逐类 ≥10 钉测试 10/10 ✓ |
| `tests/integration/test_pi_vendor_contract.py` + `test_pi_schema_coercion_golden.py` | 23 passed ✓ |
| `pytest tests/test_api_auth_required.py -q` | 42 passed；PUBLIC_MUTATING_ALLOWLIST 零新增（diff 不含该面）✓ |
| 面板 vitest | 全量 793 文件 / 7331 tests passed（含 continuation fork ×3 + 归属率 ×2 新增）；key-completeness 由 i18n 测试面覆盖 ✓ |
| `pnpm run lint` / `pnpm run typecheck` | exit 0 ✓ |
| `ruff check app/ tests/ scripts/ main.py manage.py` | All checks passed ✓ |
| 新增 pytest 子集连续两遍 | 64 passed ×2（attribution 5 + decision 12 + fork 13 + adaptive 6 + precision 10 + restore 18）✓ |
| `refresh_derived_artifacts.py --check` | 9 项漂移按其命令刷新后收敛至 1 项 = `lockfile-freshness`（**master 既有、P1 PR #2416 的根因修复对象**；本波 diff 未触及 requirements.txt / pyproject / requirements.lock —— 不越界代修，后合并者 rebase 时随 P1 清零）；openapi 快照第二遍 15 passed（BREAKING=0）✓ |
| 边界 diff | 47 文件全部在所有权清单内；不含 `index.mjs` / `app/services/workflow_runtime/**` / atlas / 年鉴 / `frontend/lib/i18n/messages.ts` / `frontend/e2e/**` / `.github/workflows/**` / `CHANGELOG.md` / `vendor/pi` gitlink；`tool_catalog.py` 仅预算逻辑；`agent_pi_bridge.py` 零改动（归属通道复用既有读取器，无需触碰）✓ |
| 矩阵 diff | 只落 C20 行（追加第八波）与 §4.11（新增小节）✓ |
| ADR-0342 | 存在，`Status: 已实现` ✓ |
| 独立 review | 无未处理 P0/P1（REVIEW.md 全记录）✓ |

## 已知残余（如实披露）

- **lockfile-freshness**：master 既有红（P1 PR #2416 修复中），本波不动 `requirements.lock`；
- **线上精度**：仓库 secret 仍无真实 `LLM_API_KEY` —— nightly 保持诚实 `not_run`；armed 即生效（WP6 管道就绪，哨兵 §9 读取说明）；
- **fork 检查点继承**：仅 latest turn 有检查点（历史序列被覆写语义物理不保留）—— 非 latest turn 分叉得到 typed `absent` 披露，不伪造恢复点；
- **结构基线 multi_domain chars 上移**：显式决策（WP5 语义），count 基线未动。

## 测试清单

- 新增：`tests/unit/chat/test_pi_provider_switch_attribution.py`（5）、`tests/unit/test_session_fork.py`（13）、`tests/unit/test_tool_catalog_adaptive_tier2.py`（6）
- 重写/扩展：`tests/unit/chat/test_decision_summary_full_scan.py`（12）、`test_fallback_signal_precision.py`（逐类 ≥10）、`test_pi_observability_endpoint.py`（归属率断言）、`test_pi_restore_entry_points.py` / `test_pi_continuation_restore.py`（入口 3→4 单一事实源）、`tests/integration/test_continuation_real_provider.py`（armed 落盘用例）
- 面板：`continuation-panel.test.tsx`（fork ×3）、`pi-observability-panel.test.tsx`（归属率 ×2）
