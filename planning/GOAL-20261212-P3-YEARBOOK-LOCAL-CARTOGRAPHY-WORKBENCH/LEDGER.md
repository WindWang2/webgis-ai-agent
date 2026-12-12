# LEDGER — GOAL-20261212-P3(本波专用,不改共享总账)

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| R0 | worktree(基线 55aff956c 无漂移)+venv 复用+pnpm+开局三读+2 只读审计 subagent | auth collect 42;open PR/issue=0;scope 矩阵 969 行;ADR 最大 0339 | 通过 | R1 迁移 |
| R1 | 迁移 `0119_yearbook_local_cartography`(yearbook_publications + yearbook_publication_events)+模型(OwnerToken 无,归属三元组投影照 AtlasApproval)+JobKind.yearbook_batch(纯加性)+models/__init__ 注册 | alembic upgrade/downgrade/upgrade 往返成功;heads 恰 1;ORM 列集==迁移列集(双表) | 通过 | WP2 |
| R2 | WP2 templates.py 三构造器(shared_breaks 参数批量可比)+15 测试(确定性×3+SVG 编译冒烟) | 15 passed | 通过 | WP4 |
| R3 | WP4 qa.py(yearbook_qa_report.v1,SEVERITY 闭映射,WCAG contrast_ratio 门)+9 测试 | 24 passed | 通过 | WP3 |
| R4 | WP3 batch.py(normalize 帽 50×20×200)+tasks.py(Celery 薄壳)+8 测试;修 import(extract_series 在 templates)+门字段对齐 approvals.QA_GATE_FIELDS(单一事实源直 import)+测试门名对齐 | 8 passed(batch)+24 | 通过 | WP1/5/6 路由 |
| R5 | routes/local_yearbook.py 8 端点(auth=get_current_user 全端点;submit 经 use_origin 注入归属)+main.py 1 行+DOMAIN_RULES yearbook 域+search_regions 服务函数(city 优先/province 回退)+16 REST 测试 | scope 推导 8 行 gis:read/write + auth_user=Y;路由装载 8 count | 通过 | 后端回归 |
| R6 | 回归修复:list_events keyword 调用/信封断言(data.code)/rollback 201/JSON 列 dirty(新对象重赋值)/快照门词表对齐 QA_GATE_FIELDS | REST 全套 16 passed(2 修复后单测验证) | 通过 | 回归×1 |
| R7 | 后端回归第 1 遍:auth_required + local_cartography + yearbook REST | **100 passed**(266s) | 通过 | 前端 |
| R8 | WP7:api client+4 组件+挂载(map-studio-tab 1 section)+i18n zh/en+messages.ts 注册;vitest 17 例(修 5 轮:mock 桩/等待/spy 移除/受控断言/有状态 mock) | vitest 17/17;key-completeness 12/12;typecheck 双配置 0 | 通过 | lint+旅程 |
| R9 | j73/j74(mock 档 route 拦截+状态面)+registry 末尾 2 行;lint 清 4 警告(未用 import/变量)+j74 语法修复 | lint 0 0;typecheck 0;**ruff 全仓 0**(--fix 5+手工 2) | 通过 | 文档+刷新 |
| R10 | WP10:ADR-0340+用户指南 zh/en+UBIQUITOUS_LANGUAGE 4 词条+CONTEXT.md(关系图 3 行+年鉴段);refresh_derived_artifacts 全量刷新(后台) | 刷新运行中 | 进行中 | 终验 |
| R10 | WP10:ADR-0340+用户指南 zh/en+词表 4 词条+CONTEXT.md;refresh 全量刷新(9 漂移→2);PNG 噪声还原 | OpenAPI 显式闸刷新(14 passed);BREAKING=0 | 通过 | 旅程 |
| R11 | j73/j74 Playwright:修 toHaveTextContent→toContainText+status 定位收窄+j73 POST 双重编码根因(D5:client body 传对象,transport 已序列化) | j73 4.5s passed;j74 5.1s passed | 通过 | smoke 全量 |
| R12 | 全量 @smoke lane(挂载面回归) | 31 passed + 2 skipped + 0 failed(2.7m,j73/j74 在列) | 通过 | test:ci×2 |
| R13 | 外部提交 `2775b0825`(工作树忠实快照 52 文件 7375 行,作者 WindWang2 23:31——非本会话执行,按用户检查点对待,不重写历史);其上续作 journey 修复/RELEASE_READINESS/DECISIONS/PR_BODY | git show --stat 核对内容完整(测试/快照/文档齐) | 通过 | 终验 |
| R14 | review 登记(0 P0/2 P1/6 P2)+P1-1 三层清:staleness --update(手改旗)→ownership 高水位 118→119→ADR-0339 悬空链棘轮登记(5→6 条);readiness 自指指纹不动点收敛(regen→update×2 轮) | preflight exit 0;readiness --check ok;refresh --check 仅剩 D11 预存项 | 通过 | P2 修复 |
| R15 | P2 全修:发布文案三元反转/IntegrityError→typed 409(-publish+rollback,过期读竞态测试)/kind mismatch 409(GET+publish)/qa_batch 空集=False/单项长度帽 64·120 typed 400/index download_url 置 None;P3:sidecar 原子写+tasks docstring;share 帽改名不采纳(词表契约稳定) | local_cartography 46 passed(+4);ruff 0 | 通过 | 路由回归 |
| R16 | 路由回归(test_yearbook_routes+auth_required)+REVIEW/LEDGER 登记 | **60 passed**(+2 kind-mismatch/超长帽);禁改文件面全净(committed+working tree 双查) | 通过 | 提交+PR |
| R17 | 提交 `6aae3716a`(review 跟进 21 文件)+`17948c56d`(PR_BODY 终态);origin/master 无漂移(仍 55aff956c,零 rebase);push;PR #2418 标题/body 按任务书更新(外部提交所建 PR 沿用,不合并不 watch CI);: any=0 | PR OPEN MERGEABLE;分支 3 提交(检查点+review 跟进+docs) | 通过 | 收尾汇报 |
