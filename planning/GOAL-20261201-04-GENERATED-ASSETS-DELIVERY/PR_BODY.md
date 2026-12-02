# 04｜全类型成果资产目录覆盖、不可变交付版本与可靠下载 Harness（GOAL-20261201-04）

> `CI: not_waited` — 本地门禁已跑（见测试矩阵），未等待线上 CI。
> 基线 `origin/master=bdda4a03c` · Pi pin `fb0fe823539f6d04850f6e34748c01f01f212e1f`（v1.7.0，未改动） · 分支 `zcode/goal-generated-assets-delivery-20261201-20261201T162629Z` · ADR-0314

## 用户旅程与真实结果（真实服务链，非 fixture-oracle）

- **J1 图册（atlas）成员级交付**（`tests/test_generated_files_producers.py`）：真实 durable job 行 +
  exports 根真实字节（点号 stem `atlas_7_123.manifest.json`）→ 目录只出 manifest 成员行
  （PDF 由既有 `ref:export/*` 台账行承载，组内 `alias_of` 声明，不重复/假多条）→
  detail 组/成员双视图（成员 sha 独立计算）→ 登录铸票（version=`{sha}@{size}`）→ 原生兑换
  → 字节独立 `hashlib.sha256` 对账。pending 作业可见不可下载（409），跨用户 404。
- **J2 时序动画（temporal）全链**：真实文件系统 state store + 发布到 exports 的 GIF/manifest
  （producer `checksum: sha256:…`）→ 目录成员行（大小/媒体类型）→ 匿名铸票 → 无 header 原生
  兑换 → sha 对账；**同 file_id 字节替换（同长度不同内容）→ 旧票 409**，重铸取新版；
  cancelled 任务不可下载；`preview_*` 目录不冒充成果。
- **J3 批量（batch）选择性收取**：真实 `batch_production` job + `summary_ref` 全量 receipts
  （成功 child 的 `ref:raster/*` 与 `ref:export/*` 输出、失败 child）→ 组 detail 仅成功 child
  成员；成员级票据兑换 raster 字节；组 id 收取在服务端展开（逐成员授权 + 同物理路径去重 +
  失败成员 typed skip）→ **ZIP 用 stdlib zipfile 独立核对每成员 sha + manifest
  id/version/status**。
- **J4 授权对抗**（`tests/test_generated_files_versions.py`）：owner rotate / 匿名转登录认领 /
  会话删除 → 旧票立即 404（D2 当前权威复核）；伪造 s: digest 自签票据 → 404；
  篡改/缺失 v → 验签 404；`Range` 2048 字节分片重组独立对账；`If-*` 语义由 FileResponse 保留。
- **J5 浏览器**（`frontend/e2e/journeys/j52-generated-files.journey.ts`，真实 chromium + mock API）：
  目录 → pending 不可下载 → 48MB 票据下载 → 多选组包 → **batch 组展开（版本 r2、失败成员
  无勾选）→ 成员选择性收取 → ticket-only 成员铸票（`file_id=batch:91:0`）**。
- **J6 项目范围**：`project_id` 关联的 atlas/batch 作业进入项目目录（membership 门禁；
  非属主只读可见性，不投影 legacy URL；intruder 404）。

## 目标范围 / 非目标

**做了**：三类真实 producer（atlas/temporal/batch）只读接入统一目录（稳定 id
`{kind}:{job}[:{key}]`，filename 永不身份）；票据字节身份锚（sha@size/size）+ 兑换复核；
`s:` 绑定兑换当前 owner 权威复核（#2311 披露残留闭环）；组展开选择性收取 + ZIP manifest
对账；manifest 结构化预览；项目范围扩展；前端组/成员/版本/选择性 UI + 双语；
Agent 工具词表扩展（refs-only 不变）；ADR-0314 + 契约快照再生。

**没做（明确非目标）**：不重建 registry/状态机/GC/调度；不改 producer 内部计算渲染；
publication 读者面 / map series（`series:` 异形 owner）/ project exchange（`.wgproject.zip`
既有缺口属 exchange 主权）/ 泛 workflow ref 族不接入（WP01 清单如实记录）；temporal 无项目
关联字段（不冒充项目产物）；不新增删除/分享入口。

## 设计决策（ADR-0314）

投影而非第二权威；票据签名输入扩为长度前缀四段（version 恒参与，旧票 ≤1h 窗口重铸）；
version 锚：权威/预算内 sha256 → `{sha}@{size}`，仅 stat → `size:{n}`，无证据 → 空（brief
CAS 面）；兑换时 digest 恒时比对、超预算退化 size + 披露；`s:` 绑定先于资源解析执行当前
会话权威断言（行存在 + user_id IS NULL + owner_token digest 恒时相等）；组身份结构判定
（`delivery:{job}` / `atlas:{job}` / `temporal:{job}` / `batch:{job}`），成员 id 逐项解析。

## 去重与所有权

基线无重叠 open PR/issue（仅 #2314 open——其属性表文件集全部回避，见 DEDUP_MATRIX.md）。
#2311 已交付五类 producer，本线为 deepen（非重做）；#2312/#2313/#2315 只读消费其 refs/
manifest/status。共享接线全部 additive + 生成物再生（OpenAPI/字段快照 0 breaking）。

## 兼容性 / 迁移 / 回滚

- `GeneratedFileItem.source` 词表扩列（atlas/temporal/batch）；`GeneratedFileMember`
  status/error_code/alias_of、`FilePreviewResponse.meta`、`DownloadTicketResponse.version`、
  `GeneratedFilesPageMeta.truncated_sources`、`BatchCollectionItem.version` 全为可选增量。
- 旧端点（v1 目录/旧面板/旧票据兑换）行为保持；旧格式票据（3 段签名）部署后验签失败 →
  重新铸票（TTL ≤3600s 且前端现铸现用，切割窗口 ≤1h；ADR 已披露）。
- **无 DB migration**（纯投影 + 签名段演进）。回滚 = revert 分支；不删除任何既有成果字节。

## 测试矩阵（真实命令/数量/退出码）

| 面 | 结果 |
|---|---|
| `pytest tests/test_session_generated_files.py tests/test_generated_files_journeys.py tests/test_generated_files_tools.py tests/test_generated_files_scale.py tests/test_generated_files_versions.py tests/test_generated_files_producers.py -q --no-cov` | **63 passed**（基线 29 + 新增 34；含 R1/R2/R3 回归 7） |
| `pytest tests/unit/api_contract/test_field_contract.py tests/quality/test_api_compatibility.py tests/unit/api_contract/test_api_v2.py` | **20 passed**（快照再生，0 breaking） |
| `pytest tests/quality/test_realtime_contract.py tests/quality/test_api_compatibility.py tests/unit/api_contract/test_field_contract.py tests/test_api_docs_drift.py` | **31 passed** |
| `python scripts/check_generated_staleness.py` | **up to date**（生成物再生 + 指纹账本刷新） |
| `pytest tests/test_map_export_download_auth.py tests/test_pdf_export_auth.py tests/test_temporal_journeys.py tests/delivery` | 126 passed + **2 failed 基线遗留**（pdf auth stub 缺 constraint_layout；#2311 worktree 同命令复现） |
| `pytest tests/test_ownership_guard_light_525.py tests/test_session_ownership.py tests/unit/api_contract` | 79 passed + **1 failed 基线遗留**（response_model 覆盖，已合并线） |
| `pytest tests/test_api_docs_drift.py` | 4 passed |
| frontend vitest（panel/api/authenticated-download） | **45 passed**；i18n key-completeness **10 passed** |
| `pnpm exec eslint <本线文件> --max-warnings 0` | 0 problems |
| `pnpm exec playwright test --grep "journey-52" --workers=1` | **1 passed**（真实 chromium） |
| `ruff check <本线 Python>` | All checks passed |

基线遗留（非本线引入，已复现并记录 TESTS.md）：ADR 0313 撞号、response_model 覆盖、
pdf auth stub、前端 typecheck j28（#2314 修复面）、mypy tenancy.py（当前 master）。

## 性能 / 有界性

10k 四源混合目录过滤+分页 <1.5s 预算（keyset 20 页遍历无重无漏，created_at 并列由 id
tie-break）；组展开帽 `MAX_EXPANDED_MEMBERS=50`/`BATCH_MEMBERS_CAP=200`/`JOBS_PER_SOURCE_CAP=2000`
（`truncated_sources` 披露）；detail 深验 ≤64MiB 预算、超预算 stat 降级；票据流式 + Range
（不整载内存）。

## 独立审查（R1 → 修复 → R2）

R1（隔离上下文只读审查，冻结 diff `bdda4a03c...HEAD`）结论摘要：

- **P0**：新 kind 的 `session_id` 查询参数被 job 归属链当作证明 → 跨会话读取
  atlas/batch 作业（IDOR）。**已修**：hint 先过会话属主校验
  （`verify_session_owner`），失败 typed 404；回归测试
  `test_foreign_session_hint_cannot_read_jobs`。
- **P1**：组展开旧守卫导致 >约 99 成员组静默整组丢弃 → 索引推进 +
  展开预算 + 逐项 `expansion_truncated`；组成员继承组会话锚（收取请求新增
  可选 `session_id`）。
- **P1**：版本锚曾"回执 vs 回执"（delivery/georef 回执 sha 可能滞后物理
  字节）→ 兑换时独立读盘重算 digest（预算内）；回归测试覆盖"只替换物理
  字节、不动权威"→ 409。
- **P2**：ZIP manifest 缺跳过成员披露 → 增加 `skipped`+`total_skipped`；
  URL 铸币加 owner 口径；tools/项目目录披露截断；面板刷新失效 detail
  缓存；ZIP 成员名控制字符归一；旧 3 段票据验签失败测试。
- **P3**：重复定义删除；temporal 50-job 帽为启发式（store 主权外，
  ADR/ops 已披露）。
- R1 对抗问题（rotate/跨 job 成员/路径泄漏/authority 断言覆盖/无证据锚
  fail-closed/帽有界性）均得到肯定结论，详见
  `planning/GOAL-20261201-04-GENERATED-ASSETS-DELIVERY/REVIEW.md`。

R2（同一审查者复核修复）：结论 PASS-WITH-NOTES —— R1 全部 P0/P1 FIXED；新发现
delivery 多成员组票回归 / batch 组死票 / child URL owner 口径 / 工具排队去重 /
面板 abort 快照，均修复并补回归（累计 63 passed）；提交按建议拆分为
代码+测试 / 纯再生生成物 / 文档三个原子提交。

R3（复核 R2 后 delta）：PASS-WITH-NOTES —— R2 项全部确认 FIXED；新发现
**mint 端"先损坏后锚定"**（权威 sha 与磁盘不符时仍签发锚定票）；已修：
mint 前比对权威声明 sha 与现算磁盘 digest，不符或 detail 已判 mismatch → 409，
并让聚焦成员 detail 携带完整证据（回归 `test_pre_mint_corruption_rejected`）。

R4（复核 R3 修复 delta）：**FINAL PASS-WITH-NOTES（无 P0–P2）** —— mint 完整性
比对 fail-closed（授权先行，无存在性 oracle）；健康文件不受影响；成员证据
传播确认；单次 ≤64MiB 有界 hash；六文件全量 63 passed 与文档一致；提交拆分
纯净。完整记录见 `planning/GOAL-20261201-04-GENERATED-ASSETS-DELIVERY/REVIEW.md`。

## 风险 / 未完成

- temporal 项目归属缺失（文件系统权威无 project 字段）——如实缺席。
- batch child refs 仅磁盘态族（raster/export）；cube/fabric refs 不投影（诚实）。
- series_production `series:` owner 语法不在既有目录授权口径 —— 未接（不擅放宽）。
- 已知基线红（上表）不由本线修复（各自主权线）。
