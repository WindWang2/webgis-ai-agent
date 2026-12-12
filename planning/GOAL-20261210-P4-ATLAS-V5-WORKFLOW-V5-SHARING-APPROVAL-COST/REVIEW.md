# REVIEW — GOAL-20261210-P4 独立对抗评审与清偿记录

## 评审结论(终验前独立对抗 review)

**REJECT**(当时形态不可合并)。评审明确:修复不动架构——重写 0118 的加列
循环 + 显式回填、审批服务补 async 面或端点改同步 Session、物化改批量单次
评估、转移改条件 UPDATE。修完后需补:真实 AsyncSession 的审批路由测试 +
带 0117 旧行的迁移升级测试(两条测试本可当场拦下两个 P0)。P2 五项建议同
分支带上。

## 逐项清偿(全部在本分支完成,均有实测验证)

### P0-1 审批路由 async/sync 会话错配 → **已修**
- 症状:审批 5 端点把 `AsyncSession` 直接递给 sync 服务面(`approvals.py`
  全部函数期望 sync `Session`)——运行时装配错误。
- 修复(D-2 双会话):`_approval_target(db, sdb, …)`——job 归属走 async
  (`DurableJobStore.get_for_owner` 同源),审批行读写走 sync
  (`sdb: Session = Depends(get_db)`,与 async 指向同一 SQLite 文件);
  submit/approve/reject/publish/GET 五路由签名加 `sdb` 依赖,服务调用与
  `list_events` 全部换 `sdb`。
- 补测试(review 点名缺口):`test_atlas_approvals_and_qa_diff.py` 新增
  路由层段——`appr_api_env` 夹具(async+sync 双依赖覆盖同一文件)+ 3 例:
  全路径(投影→submit→approve→publish→时间线重放)、非法转移 typed 409
  (统一信封 `data.code`)、GET 零写入投影。16 passed。

### P0-2 迁移 0118 server_default 不渲染 + 存量行回填 → **已修**
- 症状:加列循环用「构造后赋值」方式设置 server_default——SQLAlchemy 2.0
  实测不渲染进 DDL;且存量行无回填承诺。
- 修复:`op.add_column(...)` 全部改 `sa.Column(name, coltype,
  nullable=True, server_default=default)` **构造参数**;两表
  (atlas_templates/workflows)显式 `UPDATE … WHERE col IS NULL` 回填
  (lineage_id=id、version=1、is_latest=1、visibility='private'、
  status='draft');downgrade 先删依赖列的索引再删列(SQLite 纪律)。
- 补测试(review 点名缺口):迁移实跑三连脚本——fresh upgrade 面、
  **legacy 0117 旧行升级回填**(`('legacy-tpl-1', 1, 1, 'private',
  'draft')` 断言)、downgrade→upgrade 往返且旧行保活。heads 恰 1。

### P1-1 物化逐 run commit + 预算逐 run 重复评估 + totals 整行加载 → **已修**
- `materialize_run_costs`:批量面改为一次 commit 落盘全部新块;预算评估按
  `(project_id, workflow_id)` 去重——事件记在作用域批量内首个新物化 run
  (`(budget_id, run_id)` 唯一承诺不变,每 run 至多一次 ≠ 只告警一次,
  未被代表的 run 后续单独评估仍合法产生自己的事件——测试钉扎)。
- `workflow_cost_totals`:只查 `cost_perf_summary` 单列(预算评估热路径
  不拖全行)。

### P1-2 状态机转移非条件 UPDATE(并发窗口) → **已修**
- `approvals.py::transition` 改条件 UPDATE
  (`WHERE approval_status=:from`,`rowcount==0` → 409
  `atlas_approval_invalid_transition`),先 rollback 再 raise。

### P2-1 暂停解除文档与代码语义不符 → **已修(文档对齐)**
- 代码真语义:暂停判据 = 事件在账(join events ∧ enabled ∧
  pause_scheduling)。**调高阈值不解除**;解除 = 禁用/删除预算或关掉
  `pause_scheduling` 位。
- 修正六处:budgets.py 模块 docstring、evaluate_for_run docstring、
  schedules.py tick 注释、ADR-0338 WP6 段、workflow-runtime-v5.md、
  PR_BODY.md 两处措辞。

### P2-2 预算基数含 session 摊派块(同会话成本按 run 数重复计入) → **已修**
- `workflow_cost_totals` 只计 `cost_scope == "run"` 的精确归属块;
  模块/docstring/ADR/用户指南/PR_BODY 五处口径同步。
- 新增钉扎测试 `test_totals_exclude_session_apportioned_blocks`。

### P2-3 GET approvals 惰性建行(读面落库) → **已修**
- GET 改纯投影:无审批行直接返回 draft 空时间线,零写入(建行只发生在
  首个写动作 submit)。
- 新增钉扎测试 `test_approval_routes_get_is_zero_write_projection`
  (断言 GET 后 `atlas_approvals` 零行)。

### P2-4 预算旁路失败不回滚(会话残留脏态) → **已修**
- `_evaluate_budget_safely`:except 内先 `db.rollback()` 再告警——
  旁路面失败复位会话,不污染后续读路径。

### P2-5 族删语义(删最新版 → 族悬空) → **已修(整族原子删除)**
- 评审建议为「lineage>1 时删最新版 409」。**采取更强的语义**:单纯 409
  会造成「历史版本只读不可删 + 最新版拒删」的族不可清退死锁;改为
  最新版 = 族管理柄,删除即**整族原子移除**(一次 commit,响应形状
  不变,无契约扰动);非最新版仍 409 只读拒绝。
- 测试扩展:`test_old_version_delete_read_only_409` 断言删最新版后族内
  两版全部 404(族悬空不再存在);用户指南同步披露。

### P3(建议级)
- **测试风格 wart**(`test_atlas_approvals_and_qa_diff.py:130`
  `"图例一致"[:0] or …` 恒真断言)→ **已修**为直接相等断言。
- **apply 协作链**(项目共享模板直连 apply)→ **不取,披露**:协作消费面
  = 订阅流(文档明确路径:市场 → 订阅复制为私有副本 → 像自己的模板一样
  apply);直连 apply 需在 async 面复刻项目写权限谓词,收益边际,
  订阅流已完整覆盖协作场景。
- **marketplace 加 owner_token 依赖** → **不取,披露**:市场守卫 =
  项目读权限(`get_project_with_auth(user_id, org_id)`);匿名 token 链
  与项目可见性无交集,加该依赖是死参数。其余评审建议级条目为措辞/风格
  性质,随 P2-1 文档对齐与注释改写覆盖或判定不行动;未涉正确性语义。

## 评审后新增验证

- 迁移实跑三连(fresh / legacy 0117 回填 / downgrade 往返保活)全绿。
- 后端回归(atlas_batch + workflow_runtime + cutover)与终验命令见
  LEDGER R15+ 与最终回复验收清单。
