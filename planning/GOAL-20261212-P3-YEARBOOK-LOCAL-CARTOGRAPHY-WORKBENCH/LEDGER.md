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

---

## 2026-12-13/14 复验波（新会话：master 已前移至 029fc4c79，#2418 已合并）

| 轮 | 改动 | 验证 | 结果 | 下一步 |
|---|---|---|---|---|
| R18 | 基线重核：origin/master 前移（338a9ee3c P1 / 1b0983a8a P2 / 0eca955c9 P4 / 2baa38e58 P5 / e9ae2289b / **33e39fa09=本目标 PR #2418 已合并** / 2a80fc8f2 / d018321bb / 029fc4c79）；任务书事实「无路由/无前端/无文档」已失效 → 改道为「复验已合并实现 vs Oracle + 差距修复」；新 worktree `wt-20261213-p3`（分支 `zcode/p3-yearbook-workbench-verify-20261213-029fc4c79`）；开局三读（无 open PR；13 个 open issue 均范围外历史残留） | `git log origin/master -25`；`gh pr/issue list`；首次目录测试 64 过 1 挂（test_submit_yearbook_batch_returns_durable_job 顺序依赖） | 通过（发现 1 差距） | R19 flake 根因 |
| R19 | flake 根因定位：`app/services/jobs/submit.py:28` import 期绑定 `from app.tools._utils import db_session`；`test_yearbook_routes.py` api_env 先补丁 `_utils` 再补丁 `submit.db_session` → 若 submit.py 首次 import 落在补丁窗口内，monkeypatch 把 fake 当「原值」保存并在 teardown「恢复」→ fake 永久泄漏进 submit.py → 后续 batch 测试 submit 写入已销毁 tmp 库、worker 侧查不到 → `AlreadyFinished(job 1 not found)`（最小复现：routes→batch 必挂 ×3；单跑/cartography 先跑必过） | `--tb=long` 全链 traceback；`data/webgis.db` 空库排除真实库写入；2 次最小复现对 | 通过（根因确证） | R20 修复 |
| R20 | 修复（仅 2 个自有测试文件，零共享基建改动）：`test_batch.py` job_env 补 `submit.db_session` 补丁（对任何先序免疫）；`test_yearbook_routes.py` 模块级预 import `app.services.jobs.submit`（collection 期无补丁活动，绑定必为真实工厂） | 两目录顺序 ×2 = **4 遍全绿（64 passed ×4）**；ruff 双文件 0 | 通过 | 终验链 |
| R21 | 终验链：auth_required 42 passed（allowlist 零 yearbook 条目、文件对 55aff956c 零 diff）；vitest 17/17；key-completeness 12/12；`: any` 0 命中；lint 0；typecheck 双配置 0；ruff 全仓 0；derived --check 唯一 FAIL=lockfile-freshness（filelock 4.5.1→4.5.3、soupsieve 4.1.4→4.1.5 纯上游补丁版漂移）→ **A/B 证明**：stash 本分支改动后 pristine master 同样仅此一项 FAIL → 预存于 master、非本分支引入、requirements.lock 属 P1 占用面 → 按边界不动、如实登记；其余派生项全 PASS（含 OpenAPI 快照门）→ BREAKING=0 | 全部命令实测；A/B stash 对比 | 通过 | test:ci ×2 / build / Playwright |
| R22 | 终验收口：vitest 17/17；key-completeness 12/12；lint/typecheck/ruff 全仓 0；auth 42；`: any`=0；test:ci ×2（junit 7365/0/0 ×2，797 文件）；derived --check 唯一预存 lockfile 漂移（A/B）+ BREAKING=0；对抗 review ACCEPT（P0/P1=0，P3 注释措辞已修+复跑 64 passed 88s）；提交 `837a39368`（PNG 噪声 5 文件识别为套件运行副产物、还原不入提交） | 全部实测 | 通过 | journeys+build |
| R23 | journeys 全量 lane 58 passed/2 failed/24 skipped——j72（P4 领域）预存断言失败、j74 首轮渲染进程 Target crashed（环境性）；聚焦复跑 j73+j74 ×2 = 2 passed ×2 遍。build：默认挂于 Google Fonts 抓取（外部网络中断：直连/7890 代理/写死 IP 三路 curl 000；12-03 P6 波同错先例）→ 缓存移植未命中 → **Next 官方 NEXT_FONT_GOOGLE_MOCKED_RESPONSES 机制 + 12-12 构建真实字体二进制离线终验** → BUILD3_EXIT=0（Compiled successfully，6/6 静态页，BUILD_ID=ORgKtDIjK1IAHR4K1ocF6）；PR_BODY 终态提交 `c6200654f` | 实测 | 通过 | push+PR（候网络） |
| R24 | 网络恢复（哨兵触发）→ push 分支（[new branch]）→ **PR #2439 创建**（body=PR_BODY_20261213，不合并、不等 CI）→ **在线构建复核 ONLINE_BUILD_EXIT=0**（真实字体抓取，Compiled successfully 8.5s）→ PR 评论双证据登记（#issuecomment-7677131457）→ LEDGER 完结 | 全部实测 | **目标达成——回合结束** | 无（goal-loop 完结；worktree 保留） |
