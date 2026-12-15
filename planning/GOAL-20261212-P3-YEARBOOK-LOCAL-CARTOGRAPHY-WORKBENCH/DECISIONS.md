# DECISIONS — GOAL-20261212-P3 年鉴与本地制图工作台

- **D1 迁移 0119**（`0119_yearbook_local_cartography`）：`yearbook_publications`（`(product_id,version)` 唯一 + `is_current` 单列当前指针 + snapshot 冻结 + `rollback_of` 血缘）+ `yearbook_publication_events`（append-only，词表 `publish|rollback`）。additive 幂等（`_table_exists` 守卫，0118 同款）；downgrade 重建往返验证过。模型 `app/models/yearbook_publication.py`，models/__init__ 注册。
- **D2 JobKind.yearbook_batch**：`app/services/jobs/lifecycle.py` 纯加性枚举成员（G23 起「DB 列 String(20) 无 CHECK，新 kind 纯加性」成文惯例，每个目标一个 kind）。Celery 薄壳 `local_cartography/tasks.py` 照 `run_atlas_export` 同模式。
- **D3 归属注入**：REST 提交面经 `use_origin(JobOrigin(owner_id=actor))`（照 atlas 提交面）——creator_id 落列，`get_for_owner` 归属三元组可读；否则 job 行 creator_id=None、任何属主都读不到。
- **D4 门字段单一事实源**：`YEARBOOK_QA_GATE_FIELDS` = `approval.QA_GATE_FIELDS` 直 import（不复制词表）。首版自造字段名（`classification_consistency` 等）与权威词表（`classification_consistent` 等）不一致导致发布门禁读不到——已对齐并写快照测试词表相等断言。快照 `yearbook_publication_snapshot.v1` 的 `qa.gates` 同源。
- **D5 传输层 body 约定**：`apiFetch` 的 buildRequest **已经** `JSON.stringify(options.body)` —— client 必须传对象不传字符串（atlas-jobs.ts 先例 `body: req`）。首版 yearbook.ts 预序列化导致双重编码（j73 旅程 mock 守卫捕获），已改传对象。
- **D6 回滚 = revert 新版本行**（照 lakehouse `rollback_branch`）：「上一发布版本」= version 序次高且 status=published；rollback 建新行（version=max+1，snapshot=上一版内容，rollback_of 血缘），被回滚版本保留不删。首版无上一版 → 409 `yearbook_rollback_no_previous`。j74 覆盖 409 + 二次回滚按版本序前移语义。
- **D7 审批零重造**：四动作直接复用 `/atlas/jobs/{job_id}/approvals/*`（`_approval_target` 对 job kind 无限定）；发布端点**双门禁**（approval published ∧ `qa_gates_ok` 同源复核 ∧ yearbook_qa.passed）。审计事件独立表（`yearbook_publication_events`）——**不**扩 `AtlasApprovalEvent` CHECK 词表（P4 面零接触红线）。
- **D8 scope 域规则**：`generate_endpoint_scope_matrix.py` DOMAIN_RULES 加 `"yearbook": ("gis:read","gis:write")`（生成器对未知域 SystemExit，报错信息明示「在本生成器补 DOMAIN_RULES」是正规机制；D7 同款入 ADR）。全部端点 `Depends(get_current_user)`（任务书要求全端点 auth-enforcing，比 optional 更严）。
- **D9 query 的 city→province 回退**：非数字 region 先按 city 下钻，0 命中回退 province（与工具面 region_level 双档同语义；面板数据 city 粒度是 choropleth 常用面）。
- **D10 挂载接触面**：`map-studio-tab.tsx` 加 1 个 StudioSection + 1 行 import（年鉴工作台 UI 入口）。该文件不在任务书所有权清单，但 journeys 必须可达（所有权清单不含挂载点，如同 app/main.py 的 1 行惯例；diff 最小化并披露）。
- **D11 lockfile-freshness 预存漂移披露**：本波零新增 pip 依赖；`requirements.lock`（P1 占有）与今日索引态新编译的唯一差异 = `fastapi==0.167.0 → 0.168.0`（requirements.txt 约束 `fastapi>=0.140.0`，PyPI 已发 0.168.0）。**干净 master 上同口径复现**（uv 0.13.1 pin 与 0.13.5 均同差异）——预存索引态漂移，非本波引入；按所有权边界不动 lock，PR body 披露。环境限制：venv 无 `uv` 模块（已补装 pinned 0.13.1）。
- **D12 预存缺陷披露（不修）**：`app/tools/local_stats.py:356-381` 双 `@tool` 装饰器堆叠使 `get_township_center` 名实分离（两个名字注册同一 choropleth 实现，真实现成死代码；基线 origin/master 既有，`git log -S` 指向 15d225c90）。所有权「仅新增工具」边界内不修，PR body 披露。REST 面不经过 registry dispatch（直调服务层），不受影响。

## 2026-12-13 复验波追加（新会话，master 前移至 029fc4c79）

- **D14 复验策略改道**：origin/master 已前移且本目标已由 PR #2418 合并（33e39fa09，含 routes/local_cartography/前端/迁移 0119/ADR-0340/双语文档全套）；任务书「已核对事实」失效 → 不重造产物，改为「逐条复验 Oracle + 修复真实差距」。只读审计 30 项全 PASS（路由 8 端点鉴权/response_model/scope 矩阵、三模板确定性、五披露码、8 门+年鉴 QA 双门禁、回滚血缘审计、i18n 93=93、边界 51 文件零越界）。
- **D15 顺序依赖 flake 修复**：`test_yearbook_routes.py` api_env 的补丁顺序使 `app.services.jobs.submit` 若首次 import 落在补丁窗口内，monkeypatch 将 fake 固化为「原值」并在 teardown 恢复 → submit.py 的 import 期绑定被永久污染（跨文件泄漏，routes→batch 顺序必挂）。修复=（a）routes 文件模块级预 import（collection 期绑定真实工厂）；（b）`test_batch.py` job_env 显式补丁 `submit.db_session`（对任意先序免疫）。零共享基建改动，两文件均为本目标所有权内。两目录顺序 ×2 全绿（64×4）。
- **D16 lockfile 漂移滚动存在（继续不动）**：12-13 复验时 D11 的漂移面已从 fastapi 变为 filelock 4.5.1→4.5.3、soupsieve 4.1.4→4.1.5（#2437 于 12-13 刷新过派生文件后，上游又发新版）；A/B 证明 pristine master 同样仅此一项 FAIL → 预存时间性漂移，P1 占 lock 红线不动，与 D11 同口径披露。其余派生检查（OpenAPI 快照/scope 矩阵/质量账本）全 PASS，BREAKING=0。
- **DEDUP_MATRIX 复验波**：无新增 ADR（0340 已存在且 Status: 已实现）；P1-P5 占用面零触碰（diff 仅 2 个本目标测试文件）。
