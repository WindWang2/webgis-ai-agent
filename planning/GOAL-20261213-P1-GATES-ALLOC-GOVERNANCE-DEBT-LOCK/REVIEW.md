# REVIEW — GOAL-20261213-P1-GATES-ALLOC-GOVERNANCE-DEBT-LOCK

## 自查（提交前）

| 发现 | 严重度 | 处置 |
| --- | --- | --- |
| atlas_jobs_v5.py `verify_session_owner` 未随迁（F821，ruff 抓到） | P0 | 改为 `atlas_jobs_routes.verify_session_owner(...)` 模块属性解析（monkeypatch 兼容先例） |
| atlas_jobs.py `select` 拆分后未使用（F401） | P2 | 删除 import |
| 拆分残留 EOF 双空行（git diff --check） | P3 | 规范化为单换行 |
| 我新建的 drift-check 脚本自带 2 处 except 静默（棘轮扫 scripts/，基线 0） | P1 | `pass`→stderr WARN / 提取 `_read_manifest_pin` 返回 None |
| 后台批跑命令的 pkill 自匹配误杀自身 shell | （流程） | 弃用 pkill，分块重跑 |

## 独立 review（对抗，review agent 全量 diff 审查）

### P0-1 scripts/model_catalog_drift_check.py 被 .gitignore 吞掉（已修复）
`.gitignore:10 /scripts/*` 无白名单条目 → 脚本不入库，workflow/单测/悬空基线除名三处连锁必红。处置：按既有先例加 `!/scripts/model_catalog_drift_check.py`（git status 已可见，将随本 PR 入库）。

### P1 未发现。

### P2 处置
| # | 发现 | 处置 |
| --- | --- | --- |
| 1 | alloc.json 0120 预登记缺 file 键 | 已补（--check 复跑 0） |
| 2 | _MANAGED_WATERMARK 旧 stamp 本地库 "Can't locate revision" 运行时文案不指 stamp 指引 | 记录为后续项（本波指令：水位不动；stamp 指引已在 docstring/CHANGELOG/PR body） |
| 3 | PR_BODY/LEDGER 行数 1119/1096 与实物不符 | 已改为实测 1116/1100 |
| 4 | skill_api 改写丢了「有效认证 200」正向覆盖 | 已补 test_list_skills_authenticated_user_sees_catalog（dependency_overrides 提供 DB 实时身份面） |
| 5 | model-catalog-refresh.yml 顶层 issues: write 与最小权限姿态不一致 | 已下沉到 job 级（顶层 contents: read） |
| 6 | workflow 步骤依赖「默认 shell 无 pipefail」捕获 PIPESTATUS | 现行为正确；记录为脆弱点 |
| 7 | GET /atlas/templates/subscriptions 基线即被 GET /{template_id} 遮蔽（无回归） | 记录为后续治理项（本波保持注册顺序不变） |
| 8 | lockfile 复核为本环境实测，上游索引漂移时闸会红 | 已知语义（时间耦合闸），CI 将独立复算 |
| 9 | 台账历史行「PR 本波（已创建待合）」未回填 #2416 | 追加-only 纪律，不改写历史行 |

### review 明确「未发现」的方面
拆分等价性（28 条路由 AST 逐一相等、共享符号无遗漏、无死代码）、OpenAPI/契约面（operationId/schema/tags 不变、api-docs 再产物独立复算吻合）、迁移链（单头、down 链、watermark、stamp 指引）、鉴权测试（org_id=None Postgres 合法、四段断言与守卫精确对应、旧断言基线必红故本波是修红）、治理 yaml（表达式语义等价、步骤链完整）、越界（零触碰 P2–P5 所有权文件）、派生文件/台账（9=9、纯追加）、5 个测试 app 补挂副作用（无全局污染、auth 扫描不红）。
