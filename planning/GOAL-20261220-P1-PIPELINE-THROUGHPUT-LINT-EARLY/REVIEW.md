# REVIEW — GOAL-20261220-P1 独立对抗 review 记录

- **Reviewer**：独立对抗 review subagent（general-purpose，只读，与实现者独立；自行 clone-free 复核 + 临时 venv 实跑）
- **审查对象**：commit `610d2655c`（初版全部改动）＋清偿 commit（P1/P2/P3 修复）
- **结论**：**ACCEPT-AFTER-FIXES** → 清偿后全部 P0/P1/P2 已处理，无未处理 P0/P1

## 计数：P0 ×0 / P1 ×1 / P2 ×2 / P3 ×3

| 级别 | finding | 清偿 | 证据 |
|---|---|---|---|
| P1-1 | push 自动 R3 无事件域限定：`gh_list_active_runs` 拉全部事件、R3 键含 event 但白名单缺失、在途保护只认 in_progress（纯 queued 不设防）→ 同 sha 的 dispatch/schedule 排队运行（含补发的 rollback dispatch、新鲜 nightly）会被「取消最新」静默清掉。reviewer 以 `triage()` 模拟 2 schedule + 2 dispatch 同 sha 实证较新者被判 stale | `scripts/ci_queue_triage.py` triage() 加 `r3_events` 白名单（缺省 None=全部事件，向后兼容）；CLI `--r3-events`（非法值退 2）；push 车道 `--rules R1,R3 --r3-events push`；3 个新单测；三处「无部署风险」表述改为事件域论证 | 修复后复现同一场景：stale=[] （修复前 [2,4]）；`pytest tests/test_ci_queue_triage.py` 49 passed |
| P2-2 | 两个守卫步无 `if: always()`：同 job 前置分诊步失败（TLS 中止有 12-18 实测前科）会连带跳过守卫，每日复核面非保证 | 两守卫步改 `if: always() && <事件域>`（纯只读 + 写摘要，失败安全） | YAML 解析 + 治理不变量 OK |
| P2-3 | 迁移门新承载形态无一次真实 CI 执行（runner 未被分配） | 如实披露于 PR body 残余风险；reviewer 静态核对全部上下文差（漂移 pytest ambient env、冒烟起点=已迁移库、`-m real_services` 全集 down base→up head 自恢复）→「顺序约束安全，无预期冲突」；**落地条件 = 首个绿色 real-services-smoke CI run** | reviewer 逐文件核对记录（见其报告） |
| P3-4 | 脚本 docstring/help「push 只跑 R1」过时 | 已顺手修（随 P1-1 触碰参数面） | docstring 新示例 |
| P3-5 | LEDGER「8 文件」账面 vs 实触 10 文件 | LEDGER 已更正 | LEDGER 轮 6 注记 |
| P3-6 | README「零安装面」措辞偏松；workflow 注释「与镜像构建同层并发」仅 PR 事件成立 | 两处措辞已收紧 | README:112 / production.yml 头注 |

## Reviewer 亲自跑过的验证（摘录）

- 全部 10 文件 diff 审毕；两 workflow `yaml.safe_load` + 步骤名查重 + Kahn 环检测
- 编程比对 origin/master vs HEAD：release-gate.needs（kept9+added1）、迁移门 4 步 run+env 逐字节一致、postgres service 块一致
- 临时 venv 实跑：governance+release-gate+local-gate+db-state+migration-wiring+real-services-wiring **78 passed**；triage+guard **63 passed**；`ruff==0.16.8 check app/ tests/ scripts/ main.py manage.py` exit 0；`git diff --check` exit 0
- 契约测试适配未偷弱断言（含 ADOPT_LEGACY_SCHEMA/SKIP_DB_MIGRATIONS/DATABASE_URL 相等断言逐字保留）

## 实现者清偿后复核（第二遍）

- `pytest tests/test_ci_workflow_governance_contract.py tests/test_ci_release_gate_contract.py -q` → **15 passed**（138.15s；与清偿前 143/145s 两遍合计三遍一致）
- `uvx ruff@0.16.8 check app/ tests/ scripts/ main.py manage.py` → exit 0（新增/修改的脚本与测试含内）
- `pytest tests/test_ci_queue_triage.py -q` → **49 passed**（46+3 新）
- P1-1 场景复现：修复前 stale=[2,4] → 修复后 stale=[]
- 治理 `__main__` 口径 → OK；两 workflow YAML parse → OK
