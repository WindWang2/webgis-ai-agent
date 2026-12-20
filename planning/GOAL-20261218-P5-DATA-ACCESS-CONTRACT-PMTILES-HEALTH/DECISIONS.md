# DECISIONS — P5

## D1 「dataSources 命名空间」= `sidebar.json` 的 `ds` 块

任务书写 `frontend/messages/*/dataSources.json`（仅新增键）——该文件在仓内不存在。数据源面板的既有文案命名空间实为 `frontend/messages/{zh-CN,en-US}/sidebar.json` 的 `ds` 块（68 键，两语言键集一致，`t('sidebar.ds.*')` 消费）。**取舍**：新增键进 `ds` 块，保持既有命名空间与 `messages.ts` 零改动（符合「不改 frontend/lib/i18n/messages.ts」边界）；不新建第二命名空间（避免同面板文案分裂两处）。zh/en 同键集由 key-completeness 检查承担。

## D2 分页不变量的作用域：仅 cursor 分页查询

不变量「has_more=True ⇒ next_cursor 必非空」**只在 cursor 分页查询**（`page_kind=="cursor"` 或携带 `cursor`）上强制。理由：offset 分页端点（POST /query 默认路径）的 `has_more=True ∧ next_cursor=None` 是**合法 offset 语义**（客户端以 offset+limit 续页），若套不变量会把正常 offset 翻页错误降级成截断。降级形态（cursor 端点上适配器不能产游标）：`has_more=False, truncated=True, truncation_reason="cursor_unavailable"`——客户端从此知道「本端点无法继续取数，且数据未取全」。`truncated` 在该响应面与 ADR-0343 的 `truncated==has_more`（适配器级）分层：本处是端点级派生披露，ADR-0352 写明。

## D3 total_matching 默认值治理取舍

- 改动：schema 默认 `0 → None`，类型保持 `Optional[int]`。OpenAPI 兼容判定（api_compat.py）不比较 `default`，字段类型与 required 均不变 → **不构成 BREAKING**（快照字节有漂移，按显式闸 `API_SNAPSHOT_UPDATE=1` 刷新，属 additive 计数面）。
- 若上游检查判 BREAKING 的预案（未触发）：保留默认、测试强制显式赋值。实际未触发，两条都做了：默认改 None **且** 四条回落路径（pmtiles/wms/s3/generic）显式赋 `total_matching=None` **且** 测试守卫断言所有 QueryResult 构造点显式传字段或在诚实未知白名单内。
- 语义沿用 ADR-0343 词表：`None`=未知（唯一未知表示）、`0`=可证零。pmtiles/wms/s3 是元数据应答（无行数概念）→ 显式 None；generic demo 样本可数 → 显式赋真实计数。

## D4 PMTiles 元数据：JSON + 内部压缩，无需 protobuf

v3 spec §5 明确 metadata 段为 **UTF-8 JSON 对象**（Early draft 的 protobuf TileMetadata 已废）；Internal Compression 适用于 metadata 段。锁内 zlib（gzip）+ brotli==1.2.1（可选 import）覆盖 gzip/none/brotli；**zstd 无锁内依赖** → 如实返回部分元数据（`metadata_status="partial"` + `metadata_missing[]` + `metadata_note`）。非 JSON 字节（历史写者的 protobuf 元数据等）同走部分元数据披露，绝不猜测字段。brotli 解码只在 metadata 路径接线（目录路径既有 brotli 拒绝行为不动——那是 P4 硬化面）。

## D5 健康端点认证：auth-enforcing `get_current_user`

验收标准要求每个新端点带 auth-enforcing Depends。`GET /public-source-status` 用 `Depends(get_current_user)`（JWT bearer）而非 `get_current_user_optional`：该端点披露全局基础设施状态（provider 失败计数/缓存命中率），非会话作用域数据，无匿名降级语义；auth 测试只扫 mutating 方法，但按验收字面用 enforcing 依赖。

## D6 「用户指南」落点

任务书 WP9 要求更新「用户指南」。`docs/user-guide/` 现有章节均为功能专题（atlas/python-workbench 等），无数据源/数据织物章节；数据织物用户面文档在 `docs/data-plane/v3-foundation/architecture.md`。**取舍**：数据织物文档段落更新 + CONTEXT.md 用户面表述 + 词表，本波不新建 user-guide 专题页（避免为两行披露新建文档骨架）；如实记录于此。

## D7 metadata_status 词表

`metadata_status`: `full`（JSON 解出且 compression 可解码）| `partial`（compression 不支持 / 非 JSON / 段缺失 —— `metadata_missing` 列缺失键，`metadata_note` 机器可读原因码）。缺哪项列哪项，绝不补造。

## D8 词表 ADR-section 棘轮的基线漂移修复

`tests/test_adr_numbering.py::test_ubiquitous_language_adr_section_attribution` 在基线
`fe917e044` 上**已红**（stash 复核）：已合并波次给 UBIQUITOUS_LANGUAGE.md 加了
`## Ramp Editor & Approval Countersign (ADR-0346)` section 但漏更棘轮表。本波补一行
表项进位（非本波引入，但留着红灯与收尾质量门冲突）。同时如实注记：`0345/0348` 双号
section 与 `0349` 全角括号 section 不匹配测试的 ASCII 单号正则，属正则边界而非漂移，
不进位。本波自己的新 section（`Data access pagination & source health` 0352）按既有
进位模式登记。

## D9 「用户指南」落点（对应 D6，收尾确认）

`docs/user-guide/` 无数据源/数据织物章节（现有专题页均为功能向导）。本波的用户面
更新落点：`SOURCE_QUALIFICATION_MATRIX.md`（新增 cursor 分页不变量/健康观测面段 +
pmtiles 行元数据能力）、CONTEXT.md、词表。不新建 user-guide 专题页。

## D10 metadata 段封顶取值（review P3-1）

PLAN WP3 初稿写 1MB/4MB，实现取 **8MB 传输 / 32MB 解压输出**（`MAX_METADATA_BYTES`
/ `MAX_METADATA_DECOMPRESSED_BYTES`）：真实元数据为 KB 量级，上限只为拒绝病态
归档；取宽一档避免任何合法大元数据归档被误拒，仍远小于瓦片通道上限。ADR §3
以实现值为准。

## D11 review 清偿记录（2026-12-19）

- **P1-1**：`query_dataset` 工具 cursor 分支补 `apply_cursor_page_invariant`
  （与 manager 漏斗同口径）；ADR §1 强制点措辞更新（含分页泵豁免说明）；
  回归测试 `test_tool_face_cursor_query_downgrades` / `..._offset_not_downgraded`。
- **P2-1**：`_bounded_brotli_decompress` 改分块（64KB）喂入 + 每段 cap 检查
  （brotli `process` 无 max_length，靠输入块粒度约束单次膨胀）；
  测试 `test_brotli_decompress_output_cap`。
- P3：P3-2 brotli 三用例补齐；P3-3 守卫强度边界注释；P3-4 死分支删除；
  P3-5 `is_cursor_paged` cursor 判据与 normalize 对齐（`is not None`）；
  P3-6 DEDUP_MATRIX 行修正。
