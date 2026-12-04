# PLAN — GOAL-20261201-04（草案：随 recon 结果细化）

## 设计原则（承接 #2311 ADR-0320）

投影而非第二权威；每个新 producer adapter 只消费**已存在**的权威
（manifest/receipt/state/DB 行），不发明新状态机；授权内聚于解析器；
refs-only 给 Agent；字节身份可验证。

## 工作包 → 落点

### WP02 目录覆盖（核心）
- `detail.parse_file_id` 白名单扩：`atlas` / `temporal` / `batch`（以 recon 实际权威为准，可能 `wflow`）。
- `catalog` 新增 `_atlas_items` / `_temporal_items` / `_batch_items` 聚合器，接进
  `list_session_files` / `_aggregate_items`；点号 stem 的成员身份用
  `{authority_id}:{member_key}`（member_key = manifest 内稳定 key/index，**不用 filename**）。
- multi-member：`GeneratedFileDetail.members`（已有模型）承载页面/配套文件；缺失/失败成员
  带 typed 状态与原因；pending/failed/cancelled 不可下载（`download_url=None`）。
- 子帽诚实化：源命中 `_MAX_PER_SOURCE` 时 meta 披露 `truncated_sources`（additive），
  不无界全量加载。
- 同物理资产 alias：目录条目 `alias_of`（additive）声明，不重复计 quota/假多条。

### WP03 版本身份（核心）
- 票据 claim 扩 `version`（长度前缀进签名输入）；值 = 权威 sha256（有则）
  或 `size:{bytes}`（仅 stat 权威，诚实降级标注）。
- `DownloadTicketResponse.version` additive；兑换时复核：
  - sha 权威：预算内 `deep_verify` match；超预算 → stat size 相等即放行 + `X-Content-Sha256` 披露预期值；
  - size 权威：size 不符 → 409/404 typed（字节已变），绝不静默回退最新版。
- detail/catalog 投影 `revision` / `content_version`（additive 字段），同名不同内容 = 不同代次并列可见。
- lineage：`FileProvenance.data_refs` 已有面 → atlas/temporal/batch 填真实输入 refs（recon 后定字段）。

### WP04 票据权限
- `s:` 绑定兑换时：从权威（session 存储）取当前 owner-token digest 与 binding digest 比对；
  不一致 → 404（rotate 后旧票据立即失效）。铸造端不变（digest 本来就取实时值）。
- 兑换路径所有权复核保持每次执行（现有语义）；补充版本绑定复核（WP03）。
- Range/206/416：FileResponse 既有语义 + 版本锚定后 If-Range 安全；HEAD 按 starlette 支持如实投影。

### WP05 选择性收取
- `BatchCollectionRequest` 扩 group id 接受度：group file id 在 `collect_batch` 内展开为
  已就绪成员逐项 resolve（授权逐成员）；skip 原因逐项（`skipped: failed_member` 等 additive）。
- manifest 成员含 stable id/version/来源/状态；跨 owner 混选逐项拒绝（现有语义保持）。

### WP06 预览
- manifest 类（atlas/temporal/batch）：有界结构化预览（成员列表+状态+真实元信息，来自权威
  manifest，不解析不受信文档）；media 用既有 inline 白名单；CSV 走既有 text 有界预览。

### WP07 生命周期/项目
- 项目范围目录扩展到新 sources（复用项目 membership 权威 + 各源属主链）；
  依赖引用只读检索（`FileProvenance.data_refs` + 任务状态 hint）；删除/保留策略沿用既有 GC，
  本线不加任意删除入口。

### WP08 UI/Agent
- panel：group 行展开成员、版本 chip、成员多选收取、票据过期重新铸票、诚实状态映射；
  i18n 双语 key 集合一致；refs-only 工具面补 source 词汇与 group 详情（已有 members 面）。

### WP09/10 测试（新增真实链）
- atlas 真实 manifest+页面字节 → 目录/成员/票据/独立 sha 对账（点号 stem + 同名不同版）。
- temporal media（本机 encoder 可用则真实生成；否则如实 blocked）+ 取消不可下载。
- batch summary + child artifact 混合成功/失败 → 选择性 ZIP（stdlib zipfile 独立核对）。
- 版本 A/B：票据 A 不出 B；A 缺失 typed 拒绝；Range 片段重组独立对账；过期重铸。
- rotate 撤权矩阵；跨 scope/篡改/重放扩展。
- 规模：10/1k/10k 多源目录 + keyset 巡检 + P95 预算（不降 #2311 原预算）。

### WP11 契约
- OpenAPI/字段快照再生（`API_CONTRACT_FIELDS_UPDATE=1`）；api-docs 再生；
  GeneratedFileItem.source Literal 扩词 + 兼容性测试；帮助文档。

## 顺序

1. recon 补完（agents）→ WP01 清单落盘
2. WP02 adapter（atlas → temporal → batch 逐个，红→绿）
3. WP03 版本绑定（红→绿）
4. WP04 rotate 复核（红→绿）
5. WP05/06 收取/预览扩展
6. WP08 UI
7. WP09/10 测试与规模
8. WP11 契约再生
9. WP12 独立 review（R1/R2）→ 终验 → PR
