# REVIEW — 独立审查记录（R1 → 修复 → R2）

- 审查者：隔离上下文的独立只读 reviewer（非实现者），基于冻结 diff
  `bdda4a03c...HEAD`；R2 在同一上下文复核修复 commit。
- 分级：P0 ship-blocking / P1 功能或安全缺陷 / P2 诚实性/可用性缺口 / P3 技术债。

## R1 发现与处置（fix commit `a4d5654d2`）

| Sev | 发现 | 处置 | 回归证据 |
|---|---|---|---|
| P0 | `session_id` 查询参数被当作 job 归属证明（`_owned_job_row`）—— 知道他人 session id 即可读其 atlas/batch 作业（IDOR，违背 #1109 纪律） | **FIXED**：hint 先过 `verify_session_owner`（`producers._owned_job_row`），失败 typed 404；所有 ticketing/preview/detail 入口共享该解析器 | `test_foreign_session_hint_cannot_read_jobs`（登录入侵者 + 匿名攻击者 → 404；属主 → 200） |
| P1 | 组展开队列守卫在 append 后判断 → >约 99 成员的组静默整组丢弃 | **FIXED**：索引推进 + `expanded_total` 预算；超帽成员逐项 `expansion_truncated`（batch + Agent 工具同款）；组成员继承组权威会话锚（`BatchCollectionRequest.session_id` additive） | `test_group_expansion_cap_discloses_truncation`（cap=1 → 1 accepted + 1 typed skip） |
| P1 | 版本锚"回执 vs 回执"：delivery/georef 的 receipt sha 可能滞后物理字节 → 同尺寸替换可下载 | **FIXED**：兑换时由 `_evidence_from_path` **独立读盘**（预算内重算 digest）；超预算 → stat size 相等（诚实降级）；无 path（brief CAS）才回退权威证据 | `test_physical_replacement_detected_without_authority_update`（只替换物理字节 → 409） |
| P2 | ZIP manifest 不含失败/跳过 child → 收件方无法对账"少了什么" | **FIXED**：manifest `skipped`（file_id+reason）+ `total_skipped` | `test_zip_manifest_records_skipped_members` |
| P2 | atlas/temporal 列表/详情铸 URL 未做 owner 口径检查（session: 签名 URL 是 1h capability） | **FIXED**：`_owner_allowed_for_caller`（owner == 当前 session 或当前 user）—— 与 `catalog._export_items` 同款 | 既有 producers 测试（URL 断言）+ cross-user 404 |
| P2 | 项目范围行 `status=ready` 但 URL 被抑制 + 展开 404（无项目授权链）；截断披露在旧端点/tools/项目路由丢失 | **部分 FIXED**：项目路由 meta `truncated_sources`（>200）；tools 返回 `truncated_sources`；项目展开仍无授权链（`/files/projects` 当前无 UI 调用方；ADR-0143 只读语义记录为已知限制）；旧端点保持字节兼容（无 meta 通道，故意不改） | producers 项目测试 + tools 测试 |
| P3 | detail 缓存跨目录刷新不失效 | **FIXED**：`refreshCatalog` 中止 in-flight、清 details/expanded | panel vitest（刷新路径） |
| P3 | ZIP 成员名含控制字符/`:` 未归一 | **FIXED**：`_entry_name` 清洗 | 组 ZIP 测试（stdlib 对账） |
| P3 | `_ResolvedMember`/`_entry_name` 重复定义（后者遮蔽前者） | **FIXED**：删除首份 | ruff/import 检查 |
| P3 | temporal `capped` 为 `len>=50` 启发式；`list_jobs` 先全 glob 再切 50 | **接受并披露**：store 变更属 temporal 线主权；ADR/ops 文档记录启发式；规模测试覆盖目录有界性 | ADR-0314 / ops 文档 |
| P3 | R1 指出的测试盲区（物理字节替换、旧 3 段票据、展开帽、外来 hint） | **FIXED**：新增 5 个回归测试 | 61 passed 合并面 |

## R1 对抗问题复核（审查者原文结论）

1. rotate 后 temporal 票据不可兑换（`_assert_ticket_session_authority` 在解析器入口、kind 无关；
   `app/api/owner_token_rotation.py` 写入新 digest）。✅
2. `batch:{job}:{idx}` 不能跨 job（先解析 owned job 行，再从该行 summary_ref 重算 pairs）。✅
   （idx 为有序 receipts 位置 —— 同 receipt 集内稳定，文档已披露。）
3. atlas 物理路径不泄漏（`path` `exclude=True`；ZIP manifest 无路径）。✅
4. ZIP manifest 含每成员 id/version/sha/status；R1 指出的"失败 child 不可见"已在 R2 前修复（skipped）。✅
5. `_assert_ticket_session_authority` 覆盖全部 `authorized_session` 解析路径；mint 走真实身份。✅
6. 无证据 sha 锚：`sha@size` + size 可比 → size 判定；裸 sha → False；size 未知 → False（fail-closed）；
   空锚 → None（既有语义）。✅
7. 帽诚实性：job 行 `LIMIT cap+1` + `truncated_sources`；成员 200 帽在 acceptance 披露；
   temporal 50 帽启发式（已披露）。✅（项目 200 帽经修复披露）

## R1 基线判定（非本线引入）

- `_BATCH_ARCHIVE_S` 进程内、exports 根共享命名空间、`_delivery_view_by_row` receipt 信任 ——
  #2311 既有设计，本线不改（不在本线主权/风险预算内）。

## R2（同一审查者，复核修复 commit）

| R1 项 | R2 判定 | 证据 |
|---|---|---|
| P0 session-hint IDOR | **FIXED** | `producers._owned_job_row` 先 `_own_session`；全 call-site 审计（detail/preview/mint/batch/tools）；入侵者/匿名 404、属主 200 |
| P1 字节身份锚 | **FIXED** | 兑换独立读盘 digest；超预算 size 降级显式；物理替换测试 |
| P1 展开静默丢弃 | **FIXED** | 索引循环 + `expanded_total` 预算 + `expansion_truncated`（batch/tools） |
| P2 manifest skipped | **FIXED** | `skipped`+`total_skipped` + 测试 |
| P2 URL owner gate | **PARTIAL → FIXED**（R2 后补） | R2 指出 `atlas_detail` 成员与 batch child export 仍越过 owner 口径 → 已补：atlas detail 成员加 `_owner_allowed_for_caller`；batch child（合成会话 owner）统一 ticket-only（不铸 legacy URL） |
| P2 项目截断披露 | **FIXED** | 项目路由 meta `truncated_sources` |
| P3 面板缓存/中止 | **FIXED**（含 R2 新小 bug） | R2 指出 `detailAborts.current = {}` 破坏 unmount 清理快照 → 改为仅清键、保持对象同一性 |
| P3 重复定义/ZIP 名 | **FIXED** | — |
| P3 temporal 帽 | **STILL OPEN（仅文档）→ FIXED** | ADR-0314 + ops 文档已披露 last-50/`len>=50` 启发式（store 显式标志属 temporal 线） |

R2 新发现（均修复）：

- **P2 delivery 多成员组票回归**：组票锚 = 复合 receipt 证据（主成员 sha + 总字节），
  兑换端按主成员字节比对 → 必然 409。**已修**：铸票锚定**兑换端实际服务的
  那份字节**（有 path → 预算内读盘证据）；回归测试
  `test_delivery_group_ticket_serves_primary_member`（锚 = 主成员 sha@size，兑换字节对账）。
- **P2 batch 组死票**：组 capabilities 曾按成员存在置 true 但无物理通道 → mint 200、
  redeem 404。**已修**：组 capabilities=False → mint 409（回归断言在 batch 成员测试）。
- **P3 tools 展开排队去重**：只对 `seen` 去重，重复成员可占预算/重复 skip →
  增加 `queued_ids`（batch 与 tools 均已覆盖）。
- **P2 提交非原子**（生成物掩盖手改）：已重构为 3 个提交（代码+测试 /
  纯再生生成物 / 文档）。

R2 对 a–d 的回答：P0 覆盖全部入口且 `u:` 票据 query hint 篡改 fail-closed；
brief/CAS 无新 fail-open（空锚跳过、无证据锚 fail-closed）；继承 hint 不重开
跨会话（成员仍逐项 `_owned_job_row` 复核）；生成物为纯再生（生成器形态 +
指纹更新，非手改）。

## R3（同一审查者，复核 R2 后 delta）

判定 **PASS-WITH-NOTES**：R2 五项全部 FIXED（含 R2 报告的组票锚回归/组死票/
owner 口径/去重/面板 abort）；提交拆分 CLEAN（代码/生成物/文档三分）；
39 passed（三文件面实测）。R3 指出 1 个新 P2：

- **P2（R3）mint 端"先损坏后锚定"**：mint 直接以磁盘字节为锚 → 事先损坏/
  替换的字节被放行（票自洽但响应头权威 sha 与实际字节不符）。**已修**
  （commit `6a01b1ea6`）：mint 在签发前比对权威声明 sha（receipt/state/
  checksum）与现算磁盘 digest；不一致或 detail 已判 `verified_outcome=mismatch`
  → 409；聚焦成员 detail 改为携带成员完整证据（此前 mismatch 结论被
  `_focused_member_detail` 丢弃）。回归：`test_pre_mint_corruption_rejected`
  （delivery 回执 sha vs 篡改磁盘 → 409；temporal checksum vs 篡改字节 → 409）。

## R4（同一审查者，复核 R3 修复 delta）—— FINAL: PASS-WITH-NOTES（无 P0–P2）

- mint fail-closed 验证：`verified_outcome=="mismatch"` 或权威 sha vs 现算磁盘
  digest 不符（恒时 `hmac_eq`）→ 409；授权/能力检查先于该判定，未授权探针
  仍 404（无 exists-vs-corrupt oracle）。
- 健康文件不受影响：delivery member/group、georef、temporal 匹配时均通过
  （journeys + 组票回归）。组假设成立：`content_sha256` = 首个 `role=="data"`
  成员，各 writer 均把 data 成员排首位（仅假想 legacy 顺序异常存 P3 残余）。
- 证据传播：atlas/temporal focused detail 复制成员完整证据；batch 每成员
  携带 evidence —— mismatch 结论不再丢失。
- 性能：单次 ≤64MiB 分块 hash + 有界 LRU 缓存，无无界读取。
- 测试：三文件面 40 passed（预期 41 为文档笔误）；六文件全量 **63 passed**
  与 TESTS.md 一致。提交拆分纯净（再生 3 files/6 lines；文档仅 planning）。
- 备注：实际冻结 HEAD 为 docs-only 提交之后（`4e6bdde72`）—— R4 已确认其
  改动面仅为 planning 文档，无代码；本记录更新亦为 docs-only。

**最终结论：独立审查闭环（R1→R2→R3→R4）完成，无未解决 P0–P2；P3 仅余
文档已披露的 temporal store 启发式与假想 legacy receipt 顺序。**
