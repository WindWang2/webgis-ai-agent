# REVIEW — GOAL-20261217-P1-CI-TRIAGE-STATUS-CORS-CHANGELOG

- Reviewer：独立只读对抗 review subagent（第 3 个 subagent，独立于实现者；51 次工具调用，全部本地只读命令 + 只读 gh 端点，未触网写接口）
- 结论：**ACCEPT-AFTER-FIXES**（P0-1 修复后可交付）
- 计数：P0 ×1 / P1 ×1 / P2 ×3 / P3 ×6（全部 P0/P1 已清偿；P3 全部采纳处理，无遗留）

## Reviewer 实证通过项（独立复核，非采信实现者自述）

1. 分诊三规则主逻辑：真实队列只读跑（`python -I scripts/ci_queue_triage.py`）——10 条活动运行精确判出 5 条 R1 过期（#2460/#2457/#2458/#2459/#2461 分支），头部 push/schedule @b828b3f9 与 OPEN PR #2462 三条全保留；空 workflow 名不误分组；R1/R2 经 branch==default 互斥正确；`--repo` 缺省 worktree 解析可靠；40 位守卫拒绝前缀比较；JSON payload 字段齐全
2. `pytest tests/test_ci_queue_triage.py` → 通过（修复后 22 passed）；无跨测试状态泄漏（唯一模块名 + monkeypatch 函数级还原）
3. CORS：diff 单 hunk（仅 expose_headers + 注释）；中间件顺序/威胁模型注释未动；默认 `CORS_ORIGINS` 含 localhost:3000，断言 lowercase 后比较（HTTP/2 大小写安全）；`TestMiddleware` 5 passed
4. CHANGELOG 0.1.16：merge 数 6 = 条目数 6，PR 集合 {2456,2460,2457,2458,2459,2461} 按合并顺序；#2461 独立成节；格式与 0.1.15 一致；占位词扫描 0 命中
5. 台账补账：`git diff -- .goal-loop-ledger.md` 删除行 = 0（纯追加 +18）；5 完结行 PR 号/目录名与 planning 实际目录（5/5）与 `gh pr view`（5/5 MERGED，2026-12-16T03:00–03:43Z）逐一吻合
6. MASTER_CI_STATUS：run id/提交/读取时间三要素齐全；live 核对两 run（queued）+ contract success 逐字一致；job 表 25 job 与 `gh run view --json jobs` 现值吻合
7. 派生文件：lock diff = 17 项版本前移全 patch/minor（最大 torch 2.15.0→2.16.0 minor）+ 2 处 via 重挂，注释头零改动；consistency exit 0；`map-behaviors.test.ts` 在 master 存在；RELEASE_READINESS 归一化 --check exit 0；账本 up to date（以上为 review 时点快照；收尾前时间耦合闸再吸收 3 项版本前移，最终累计 19 项版本前移 + 2 处 via 重挂，见 LEDGER 第 25 轮）
8. 边界：`git status -uall` 全列表逐 pattern 扫描 P2–P6 占用面 → 0 命中
9. ruff/pyproject：改动面 All checks passed；`scripts/**` T20 豁免覆盖新脚本 print；`datetime.now(UTC)` DTZ 合规
10. 决策复核：DEC-1（schedule head_branch 恒为默认分支，live 实测）与 DEC-7（python_exec 测试基线即红、归属 P3 占用域）依据均属实，不报缺陷

## 发现与清偿（逐条）

| # | 级别 | 位置 | 问题 | 清偿方式 + 验证 |
|---|---|---|---|---|
| P0-1 | P0 | `.gitignore:10`（`/scripts/*`） | 新脚本被 ignore 吞掉——不入库；干净检出时测试 `FileNotFoundError` 18 error，CI 必红 | `.gitignore` 加 `!/scripts/ci_queue_triage.py`（带理由注释）；`git check-ignore` exit 1（不再忽略）+ pytest 22 passed |
| P1-1 | P1 | 脚本 apply 段 | `--json --apply` 组合下取消进度走 stdout，`json.loads` 解析失败（Extra data），破坏「stdout 即契约」 | apply 进度/确认/失败全部改走 stderr；`test_main_json_apply_stdout_is_pure_json` 锁定（stdout 单 JSON 文档 + stderr 含确认） |
| P2-1 | P2 | `main()` 第一段 try | `gh_default_branch_tip` 抛 `TriageInvariantError` 被父类 `except TriageError` 吞成退出码 1，与 docstring「2」矛盾（同守卫两个出口两种码） | `except TriageInvariantError`（return 2）前置于 `except TriageError`（return 1）；`test_main_tip_invariant_returns_two` 锁定 |
| P2-2 | P2 | `main()` 第二段 try | `triage()` 内 `gh_latest_pr` 失败 → `TriageError` 裸逃逸（未捕获栈） | 第二段 try 加 `except TriageError` 统一错误消息路径（与 P2-1 同段） |
| P2-3 | P2 | `parse_active_runs` | gh 行异常崩：headSha=null → `TypeError`；缺 databaseId → `KeyError` | 缺 id 跳过 + warn 回调；null 字段降级空串（后续按「无法判定」保留）；`test_gh_row_anomalies_degrade_without_crash` 锁定 |
| P3-1 | P3 | `gh_latest_pr`/`triage` | 同分支 N 次反查；R3 已判过期仍反查 | `@lru_cache` + R3 短路（重复运行不再反查 PR/比对头部） |
| P3-2 | P3 | R3 排序 | createdAt 缺失排最前，被当「最早」保留 | 排序键 `not created_at` 前置（时间未知按最晚 → 保守取消时间未知的重复、保留有据可查的）；测试锁定 |
| P3-3 | P3 | docstring/README | 「绝不碰当前头部的运行」与 R3 可取消 @tip 较新重复存在措辞张力 | 措辞改为「头部提交的运行至少保留一条（重复时按 R3 留最早）」 |
| P3-4 | P3 | 测试缺口 | 退出码 2 / --apply 部分失败 / --json --apply / null 行 无测试 | 补 4 条（18 → 22），全部通过 |
| P3-5 | P3 | DEC-4 口径 | 「19 项上移」实为 17 项版本前移 + 2 处 via 重挂 | DEC-4/BASELINE/PR_BODY 统一改为「17 项版本前移（patch/minor）+ 2 处 via 重挂（共 19 对变更行）」 |
| P3-6 | P3 | MASTER_CI_STATUS 判读 | 「取消后队列即让位」属预测性措辞 | 改为「预期让位……实际让位结果由后续波次重读时如实记录」 |

## 修复后回归（实现者复跑，两遍）

- `pytest tests/test_ci_queue_triage.py tests/test_main.py::TestMiddleware::test_cors_exposes_rate_limit_headers_on_actual_response -q --no-cov` 连跑两遍 → **两遍均 23 passed**（9.63s / 9.57s）
- `uvx ruff@0.16.8 check scripts/ci_queue_triage.py tests/test_ci_queue_triage.py tests/test_main.py app/main.py` → All checks passed（exit 0）
- `python -I scripts/ci_queue_triage.py`（真实队列只读复验）→ 与修复前逐字一致（同 5 条 R1 清单，exit 0）
- `git check-ignore scripts/ci_queue_triage.py` → exit 1（不再被忽略）
