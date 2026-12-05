# DECISIONS

## D1（WP03）票据版本锚定 = 新签名段，一次性切换

- 签名输入由 `{file_id}|{disposition}|{binding}|{exp}` 扩为长度前缀四段 + `|{exp}`：
  version 段恒参与签名（无锚 = 空串）。旧票据（无 version）切换后验签失败 → 用户重新铸票。
- 依据：票据 TTL ≤3600s、前端每次下载动作现铸（无持久化长票据），切割窗口 ≤1h；
  旧格式（无版本锚）弱于新合同，不为兼容保留弱通道。ADR-0320 延伸。
- version 取值：权威 sha256 → `sha:{hex}`；仅 stat 权威 → `size:{bytes}`；兑换时
  sha 预算内复核 / 预算外 stat size 相等 + 响应头披露；不符 → typed 拒绝（不回退最新版）。

## D2（WP04）s: 绑定兑换复核 owner digest

- `Conversation.owner_token` 即 digest（OwnerTokenColumn）；兑换时对 `authorized_session`
  读当前行 digest 与 binding digest 恒时比对；不一致（含已转登录/清空）→ 404。
- 单行 metadata 查询，复用现有 AsyncHistoryService.get_session_meta 路径，不加表。

## D3（WP02）新 producer 的 file-id 用 authority 内部 key，不用 filename

- atlas/temporal/batch 成员 id = `{kind}:{authority_id}:{member_key}`；member_key 来自
  manifest 结构（页序/成员 key），点号 stem 不影响身份（#2311 明示缺陷在此修）。
- group id `{kind}:{authority_id}` 可展开 detail.members；成员可独立铸票。

## D4（WP02）子帽诚实化

- `_MAX_PER_SOURCE` 截断时在 meta 投影 `truncated_sources`（additive，披露哪个源被帽）；
  不做无界全量加载（保持 #2311 预算）。

## D5（WP05）group 收取 = 服务端展开为成员逐项授权

- `BatchCollectionRequest.file_ids` 接受 group id；`collect_batch` 展开 ready 成员、
  逐项 resolve（授权逐成员不放宽）；rejected 带 skip 原因；manifest 记 stable id+version。

## D6（兼容）`GeneratedFileItem.source` Literal 扩词（additive）

- 旧客户端按 source 过滤不受影响（未知值自然不匹配）；OpenAPI/字段快照再生；
  前端 union + i18n label + SOURCE_ICONS 同步补（label 无 fallback，必须补 key）。

## D7（WP04）匿名重放窗口维持披露

- TTL 内 s: 票据可重放维持（与既有 export 签名 URL 同级）；rotate 即失效是本线新增边界；
  文档同步更新（不再写"rotate 后仍可兑换"）。
