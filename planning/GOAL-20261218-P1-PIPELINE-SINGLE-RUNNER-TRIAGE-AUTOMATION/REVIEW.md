# REVIEW — GOAL-20261218-P1 独立对抗 review

- Reviewer：独立只读对抗 review subagent（general-purpose，与本实现者不同实例、独立上下文）
- 审查对象：`git diff origin/master(fe917e044)...HEAD`（25 文件，10→13 commits）
- 方法：程序化逐块比对 8 闸步骤命令逐字保留、coe 护栏精确性、needs 映射等价、
  180 项契约测试干净环境实跑、派生文件幂等复核、占用面红线逐名核对、对抗推演
  triage 分支覆盖
- 结论：**ACCEPT-AFTER-FIXES**（P0-1 修复后可合并）

## 计数：P0 ×1 / P1 ×1 / P2 ×3 / P3 ×6

### P0（必须修）

| # | 发现（file:line） | 处置 |
|---|---|---|
| P0-1 | `ci-queue-triage.yml` 三个 gh 调用步骤均未设 `GH_TOKEN`——runner 不注入 gh 凭据，任何触发面首个 `gh repo view` 即失败，工作流上线即红（功能死代码）；仓库先例 `model-catalog-refresh.yml:77` 同场景用 `GH_TOKEN: ${{ github.token }}` | **已修**：三步各补 `GH_TOKEN: ${{ github.token }}`（push / dispatch / schedule；schedule 只读路径同样需要读凭据）；YAML 结构断言复验通过 |

### P1（合并窗口必须处理）

| # | 发现 | 处置 |
|---|---|---|
| P1-1 | 分支保护 required-check 名单同步是硬性合并时操作：6 个消失的上下文名须移出、`Config Gates (Compose + Transport)` 须移入，否则合并即死锁后续 PR | **已文档化 + PR body 显著化**：DECISIONS.md 附逐名清单；PR body「风险与回滚」与 review 节均列为合并窗口 checklist（仓库设置侧操作，本 PR 不可达，reviewer 确认非代码问题） |

### P2（真缺陷，已修）

| # | 发现 | 处置 |
|---|---|---|
| P2-1 | 在途守卫 jq 用 `select(.status != "completed")`——把全 queued 的积压运行也当「在途」保护，R2/R3 对工具主打场景（排队积压清理）失效；且被取代 run 若稍后执行会把旧提交送进 deploy-prod（守卫「保」的恰是更坏结局） | **已修**：jq 改 `select(.status == "in_progress")`——只有真正执行中的 job 构成「进行中作业」（与任务书措辞一致）；全 queued/pending 运行不受守卫拦截。新测试 `test_guard_probe_filters_in_progress_jobs_only` 钉住 jq 形态 |
| P2-2 | R3 去重键 `(workflow, head_sha)` 缺 event 维度：PR 的 pull_request 运行与合并后 master push 运行共享同一 merge-commit SHA，后创建的头部 push run 会被当成 PR run 的重复取消（pull_request 运行永不触发部署，杀它毫无意义） | **已修**：键改 `(workflow, head_sha, event)`。新对抗测试 `test_r3_does_not_kill_head_push_run_sharing_merge_sha`（PR run@TIP + push run@TIP → 仅 PR run 按 R1 过期，头部 push run 保留）；既有 R3 同事件去重测试不受影响 |
| P2-3 | `cancel_with_landing_check` 空状态误判为已落地（跳过回退）；force-cancel 被接受即返回不复核；`verify_delays=()` 边界无状态查询 | **已修**：落地判定改「非空且非活动才算落地」（未知=未落地，宁可多一次复核）；取消后先做一次即时状态查询（空元组至少一查）；force-cancel 后再查一次，仍未见落地只打 stderr 告警不报失败（避免把已下达的强制取消因复核时序误报）。新测试：`test_cancel_with_landing_check_empty_status_is_not_landed`、`test_main_apply_force_cancel_failure_returns_one`（force-cancel 抛 TriageError → 退出码 1）、`test_cancel_with_landing_check_falls_back_to_force_cancel` 增加回退后告警断言 |

### P3（建议，已随手清/记录）

| # | 发现 | 处置 |
|---|---|---|
| P3-1 | 重试判定实为「黑名单放行」与 docstring「仅瞬时类」不符 | **已修**：docstring 改为如实口径（除确定性 4xx 语义错误与凭据类外均重试，限流 403 放行；瞬时超时/连接/EOF/5xx/坏 JSON 截断为主命中面） |
| P3-2 | schedule 空转拉起 triage-guarded（白挂 actions:write）、push 空转拉起只读 job | **已修**：两 job 增加 job 级 `if`（guarded: push‖dispatch；readonly: schedule），缩小写权限暴露面 |
| P3-3 | lint/perf-budget-gate timeout 45 低于原三 job 串行和（60/70），注释却以「串行上界合并」立论 | **已修**：注释改「hang 保护上界，不取串行和——共享检出/安装已消除其主要来源」（数值不变，典型实跑 6/10 分钟） |
| P3-4 | `gh_run_has_in_progress_jobs` 无翻页 + `int(out or "0")` 对非数字输出裸崩 | **部分修**：int 解析收敛进 TriageError（退出码契约 1）；翻页不加（单 run job 条目 24 « 100，注释注明地平线，--paginate 与 --jq 组合会产生多行输出反而破坏解析） |
| P3-5 | 测试缺口：空状态、force-cancel 失败、403+rate limit 分类 | **已修**：`test_is_transient_gh_error_classification`、空状态/force 失败用例（见 P2-3） |
| P3-6 | BASELINE/PLAN 写 `check_generated_staleness.py --check`——脚本无该旗标（裸跑即检查） | **已修**：两处措辞改为「裸跑（无旗标即检查模式）」 |

## reviewer 核对通过面（摘录）

- production.yml 8 闸合并：程序化逐块比对命令逐字保留、coe 护栏精确、needs 12→9 映射等价、
  PostGIS service 逐字随迁、全仓 yml 无悬空 needs 引用。
- 契约测试干净环境实跑 180 passed（含三个适配测试；`test_deploy_migration_wiring` 反而加码）。
- 派生文件：lock 恰 3 pin 且 uv 重编译字节级幂等；两 staleness 检查 0。
- CHANGELOG 0.1.17 恰 9 个 first-parent 合并、区间衔接无重漏；台账纯追加。
- 占用面红线：25 文件逐一对照零触碰。
- 继承性红灯预期（ruff DTZ001 / Backend Tests 残余 / 制图闭环）不归本波，BASELINE 已归属。

## 可合并性结论（reviewer 原文）

P0-1 修复后可合并；合并窗口内必须同步执行 P1-1 分支保护名单增删；
P2-1/P2-2/P2-3 已在本波修复（含回归测试）；P3 已随手清或记录。
