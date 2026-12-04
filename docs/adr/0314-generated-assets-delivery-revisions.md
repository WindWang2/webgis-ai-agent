# ADR-0314: 跨生产者成果接入、不可变字节身份锚与下载授权复核

- status: Accepted
- date: 2026-12-01
- relates-to: ADR-0320（生成文件统一目录/票据）、ADR-0211（Export Artifact Lineage）、ADR-0082（artifact ledger）、ADR-0052（durable jobs）、ADR-0143（项目 artifact 只读面）、ADR-0138（API v2）
- line: GOAL-20261201-04（分支 `zcode/goal-generated-assets-delivery-20261201-*`）

## Context

ADR-0320 交付了五类 producer（export/report/delivery/georef/brief）的
统一目录、生命周期投影、短时票据与批量收取，并明示两条残留：

1. atlas manifest（`atlas_{job}_{ts}.manifest.json`，点号 stem）无法进入
   `ref:export/*` 台账；时序动画（temporal media）发布到 exports 根但
   无台账行 —— 两类真实产物在目录隐身。
2. 匿名票据 `s:{owner_digest}:{session}` 的 digest 在兑换时未与**当前**
   会话权威复核 —— owner rotate / 匿名转登录后未过期票据仍可兑换。
   同时票据只绑定 `file_id`，同一 id 的字节被生产者再生/替换后，旧票
   继续兑换**新**字节（"旧版本票据出新内容"）。

此外批次（batch_production）child 产物、按轮次再生的同名导出、以及
"下载第 2 版/只下载成功子任务"的真实用户诉求都没有权威答案。

## Decision

### 1. 跨生产者只读 adapter（atlas / temporal / batch）

新增 `app/services/generated_files/producers.py`：只消费既有权威 ——
atlas 的 durable job `result_summary.artifacts`、temporal 的
`temporal_media.store` 文件系统 state、batch 的 `summary_ref` 全量
receipts —— 不新建 registry/状态机/调度。

稳定身份 = `{kind}:{job_id}[:{key}]`；`key` 来自权威结构（artifact key /
有序 receipts 下标 / page 键），**filename 永不作身份**（点号 stem 在此
边界消化）。completed atlas job 的 PDF 已由 `ref:export/*` 台账行承载，
组 detail 以 `alias_of=ref:export/{filename}` 声明同一物理资产 ——
不重复列表行/配额/假多条。

temporal 为会话锚文件系统权威（同 georef：detail 需 session hint；
`preview_*` 目录与真任务同 glob，显式排除）。batch child 产物从 receipts
`output_refs`（≤8/receipt）解析磁盘态 ref（`ref:raster/*` 走票据通道，
`ref:export/*` 复用既有签名 URL 面）；失败 child 无成员、计数如实披露。

### 2. 不可变字节身份锚（票据 v2 签名段）

票据签名输入扩为长度前缀四段 + exp：`{file_id}|{disposition}|{binding}|
{version}|{exp}`。`version` = `{sha256}@{size}`（权威/预算内 digest）或
`size:{n}`（仅 stat 权威）或空（无锚权威如 brief CAS 面）。兑换端复核：
预算内 digest 恒时比对；超预算退化为 size 相等（诚实 stat 级，响应头
披露期望 sha）；不符 → typed 409（用户重新铸票取当前版）——**绝不静默
回退最新字节**。旧格式票据（3 段签名）切换后验签失败 → 重新铸票；
TTL ≤3600s 且前端现铸现用，切割窗口 ≤1h。

### 3. 兑换时当前权威复核（s: 绑定）

`resolve_file_detail(authorized_session, authorized_digest)` 在派发任何
资源解析前执行 `_assert_ticket_session_authority`：会话行存在、`user_id
IS NULL`（已认领 → 匿名票据失效）、`owner_token` digest 与票据内嵌
digest 恒时相等。digest 双侧均为 sha256 hex（列加载 = OwnerTokenDigest
verifier；**不得**再经 owner_token_digest 二次哈希）。owner rotate /
匿名转登录 / 会话删除 → 旧票立即 404。

### 4. 组展开收取与 manifest 对账

`batch-collection` 接受组 id（delivery/atlas/temporal/batch），服务端
展开为成员逐项授权；不可下载成员带 typed skip 原因；同一物理路径去重
（多入口不重复入包/计费）；ZIP manifest 每成员携带 stable id / version
锚 / sha / status —— 可用 stdlib zipfile 独立对账。展开成员有界
（`MAX_EXPANDED_MEMBERS=50`、`BATCH_MEMBERS_CAP=200`）。

### 5. 目录子帽诚实化与项目范围

`SessionCatalog.truncated_sources` 披露命中单源行帽的来源（total_estimate
不含被帽条目）；项目范围目录叠加 `AnalysisTask.project_id` 关联的
atlas/batch 作业行（membership 已裁决；项目成员 ≠ 作业属主 → 只读
可见性，下载走各自授权链，ADR-0143 同款语义）。

## Consequences

- 新增/变更契约均为 additive：`GeneratedFileItem.source` 词表扩列、
  `GeneratedFileMember.status/error_code/alias_of`、`FilePreviewResponse.meta`、
  `DownloadTicketResponse.version`、`GeneratedFilesPageMeta.truncated_sources`、
  `BatchCollectionItem.version`。旧客户端忽略未知键。
- 无 DB migration（纯投影 + 签名段演进）。
- 已知边界：temporal 无项目关联字段（不冒充项目产物）；batch child
  refs 仅解析磁盘态族（cube/fabric 等如实不投影）；文件系统权威的
  `_MAX_PER_SOURCE` 以 job 行帽计（truncated_sources 披露）。
- temporal 目录读取复用 store `list_jobs` 的 **last-50** 帽（先 glob
  全部 state 再切尾）；`truncated_sources` 以 `len>=50` 启发式披露 ——
  store 增显式截断标志属 temporal 线主权（记录为已知边界，不在此线
  改 produce 权威）。
- 回滚 = revert 分支；票据格式回滚会使新票失效（同样 ≤1h 窗口），
  既有成果字节不受影响。
