# DECISIONS — GOAL-20261210-P4

## D-1 auth 基线红(P1 所辖缺口,非本波引入)
干净 master `6c8d87af5` 上 `tests/test_api_auth_required.py` 1 failed(create/delete_atlas_template + session import 三路由,均为 P1 PR #2411 修复目标)。处置:开发期不动 P1 守卫段;终验 rebase 后复测——若 P1 已合入,测试自然绿;若仍未合入,评估以**与 #2411 逐字节相同**的最小 hunk 收敛(合并时自动去重)并在 PR_BODY 披露。倾向后者不生效则如实披露红项归属。(2026-12-12 实测记录)

## D-2 所有权邻接文件的机械改动
清单授予 `app/api/routes/workflow_*.py`、`app/services/workflow_runtime/**` 等;但 response_model 位于 `app/schemas/workflow_schedule_schema.py`、ORM 列位于 `app/models/project.py`、路由注册位于 `app/main.py`——这些是无主公共区(不在任何波的禁止清单),新增列/键/注册行属于本波端点的机械必然,按最小改动原则使用,在 PR_BODY 逐文件披露。

## D-3 WP5 成本归集 = 终态后读路径幂等物化
`workflow_engine.py`(执行引擎)不在本波清单且「不改 Workflow 执行语义」——成本归集器 `workflow_runtime/run_costs.py` 由指标/对比/成本端点(mine)在**终态 run 第一次读取时**物化进 `run.cost_perf_summary`(幂等,已有成本块则跳过),随即做预算阈值判定(WP6)。口径:优先 run.session_id 的会话用量聚合;会话无记录则回落项目级聚合;`cost_source` 四态闭合沿 ADR-0329;`cost_scope ∈ {session, project, none}` 如实披露归集面。不造数:无任何用量 → cost=None + scope=none。

## D-4 WP7 幂等 upsert 的稳定标识
- 调度:`(workflow_id, kind, expr, timezone, misfire)` 为稳定身份;overwrite 导入逐条认领式匹配(同一导入内不重复认领),命中 → 原位更新 inputs/enabled(misfire 是身份一部分),**不动 next_run_at/last_run_*(运行时状态)**;未命中 → 新建。回执新增 `schedules.updated`。
- 钩子:`(workflow_id, algo)` 为稳定身份;命中 → 保留既有 token/secret 摘要(凭证不迁移),仅对齐 enabled;未命中 → 重建凭证(创建语义同款)。回执新增 `webhooks.updated`。
- 往返语义:同一 bundle 以 overwrite 连续导入两次,第二次不新增任何行、不改既有行内容(除运行时列),库态与第一次导入后一致。skip/rename 策略语义不变。

## D-5 词表
- 模板 `visibility ∈ {private, project, org}`(prompt 词表);`status ∈ {draft, published, deprecated}`——prompt 给出的是共享面两态 {published, deprecated},draft 为发布前初始态(superset,AADR-0338 披露)。
- 审批 `approval_status ∈ {draft, review, approved, published}`;四动作 submit/approve/reject/publish;reject 只允许 review→draft。
- 预算 `scope ∈ {project, workflow}`;事件 `event='budget_threshold_exceeded'` 固定词表 + `(budget_id, run_id)` 唯一(每 run 至多一次);调度暂停披露 `error_code='budget_paused'`(台账 skipped 行,既有词表语义)。
- 成本 `cost_source` 沿 ADR-0329 四态;新增 `cost_scope ∈ {session, project, none}`(披露归集面,非 cost_source 的别名)。

## D-6 图集审批挂载点
审批态与审计入**新表**(atlas_approvals / atlas_approval_events),对 `analysis_tasks` 只读引用——jobs/store.py 不在本波清单,统一 durable 表不加本波列。发布门禁读 job 行 `result_summary.qa`(8 门 + preflight_passed;applicable 门全 True 且 passed=True)。

## D-7 新端点全部挂既有路由文件
atlas_jobs.py / workflow_templates.py / workflow_compare.py / workflow_schedules.py 均在清单内;`app/main.py` 仅当新路由文件(workflow_budgets.py)时加注册行——与既往各波同款惯例。全部 mutating 端点从第一版就带 `get_current_user`,不进 PUBLIC_MUTATING_ALLOWLIST。

## D-8 订阅(跨项目实例化)语义
订阅 = 把发布模板(可指定版本)按当前内容复制为订阅方项目内**私有新行**(图集:新 lineage v1;工作流:新哨兵行),带溯源(source_template_id/source_version/source_project);发布方后续版本升级不自动传播(诚实边界,ADR-0338)。实例化后的 apply/instantiate 走既有本地通路。

## D-1 终验处置(2026-12-12 更新)
P1(#2411)至终验时仍未合入。按预案以**与 #2411 逐字节相同**的独立改动收敛三个守卫段(create/delete_atlas_template → get_current_user + fail-closed 分支收紧;session import 同款)——两 PR 携带相同 diff,任一先合,另一方的 rebase/merge 均自动去重(相同内容 = 干净合并),零语义分歧。`tests/test_api_auth_required.py` 42 passed 全绿。PR_BODY 披露。

## D-9 派生水位上抬(sqlite_schema)
`_MANAGED_WATERMARK` 0116→0118——conftest 的 init_db 只把测试临时库推进到水位,create_all 见表已存在即跳过;不抬水位则 fresh SQLite 缺 0117/0118 列(governance 测试实测复现)。这是 sqlite_schema.py 文件头自述的「新修订毕业后上抬」机制(ADR-0334 波同款),同步 `test_review_migration_cutover.py` 水位断言(该文件历史即随水位演进的既有惯例)。

## D-10 二进制噪声还原
docs/assets/adr-*.png 与 frontend/e2e/artifacts/j9-scene3d.png 的字节漂移是本地旅程运行/文档渲染的非闸噪声(check_generated_staleness 不覆盖;还原后 --check 仍绿)——git checkout 还原,不入本 PR。

## D-11 审批路由双会话(评审 P0-1)
approvals 服务面是 sync Session;审批 5 端点改双依赖:`db: AsyncSession`(job 归属,`DurableJobStore.get_for_owner` 同源)+ `sdb: Session = Depends(get_db)`(审批行读写/事件),测试环境两会话指向同一 SQLite 文件。评审点名的测试缺口已补:真实 AsyncSession 路由层 3 例(全路径 / typed 409 / GET 零写入)。

## D-12 批量物化的评估去重语义(评审 P1-1)
`materialize_run_costs` 单次 commit + 每 `(project_id, workflow_id)` 评估一次——事件记在作用域批量内首个新物化 run。`每 run 至多一次`承诺不变:未被代表的 run 后续单独评估仍合法产生自己的事件(钉扎测试)。预算基数只计 `cost_scope=run` 精确归属块(P2-2:session 摊派会把同一会话成本按 run 数重复计入)。

## D-13 族删 = 整族原子删除(评审 P2-5,强于评审建议)
评审建议「lineage>1 删最新版 409」——但历史版本只读不可删 + 最新版拒删 = 族不可清退死锁。采取更强语义:最新版 = 族管理柄,删除即整族原子移除(一次 commit);非最新版仍 409 只读拒绝。响应形状不变(无契约扰动)。测试断言删最新版后族内全部 404。

## D-14 暂停解除语义对齐(评审 P2-1)
代码真语义:暂停判据 = 事件在账(join events ∧ enabled ∧ pause_scheduling)。调高阈值**不解除**(事件 append-only,不随阈值调整撤销);解除 = 禁用/删除预算或关掉 pause_scheduling 位。六处文档同步(budgets/schedules/ADR/用户指南/PR_BODY)——按代码为事实源改文档,不改代码迁就旧措辞。

## D-15 P3 两项不取(披露)
- apply 协作链不取:协作消费面 = 订阅流(文档明确路径);直连 apply 需在 async 面复刻项目写权限谓词,收益边际。
- marketplace 不加 owner_token 依赖:市场守卫 = 项目读权限(user/org 域),匿名 token 链与项目可见性无交集,加依赖是死参数。
