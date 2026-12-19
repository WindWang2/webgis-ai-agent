# REVIEW — P5 独立对抗 review（2026-12-19）

- Reviewer：独立只读对抗 review subagent（general-purpose，与实现者独立；静态审查 + 只读命令验证；验证命令由主会话串行执行）。
- Review 范围：`git diff --cached`（基线 `fe917e044`，48 文件 +3022/-23）对照任务书九个工作包与 DEDUP_MATRIX 占用面。
- 对抗点清单：a 不变量正确性与消费方兼容（联邦层 `more = truncated or has_more` 三处、翻页泵、游标链误伤）／b 表驱动诚实性（假适配器冒充、registry 一致性）／c AST 守卫漏报面（kwargs/子类/工厂）／d PMTiles v3 spec 符合性与解压炸弹／e 认证与零副作用／f 前端可达性与键集／g 文件所有权边界／h 验收命令抽查／i 文档-代码一致性／j 测试基建卫生（单例隔离、monkeypatch 还原）。

## 结论

**ACCEPT-AFTER-FIXES**（首轮 REJECT：1×P1 + 1×P2；两项均已修复并补回归测试，复验通过 → 转 ACCEPT）。

首轮判定摘要（reviewer 原文）：「实现质量高（spec 符合性、守卫、快照、边界、测试卫生全绿），唯一实质问题是 ADR 对工具查询面的覆盖声明超出实现（P1-1），外加 brotli 解压的首块上限缺口（P2-1）。二者修复成本都很低；修完这两项即可转 ACCEPT。」

对抗点逐项核查（首轮，均通过）：a 游标链 no-op、offset 豁免、三处联邦合并点与翻页泵不受影响；b 15 行表 = 真实适配器真实 query()（registry 18 − 3 个 QueryUnsupportedError = 15，无漏无多算）；c 独立 AST 复扫 40 构造点 0 缺失、取值语义逐一核过；d v3 spec §5/§3.2 与实现逐条对齐、缓存键无串档；e auth-enforcing、allowlist 零新增、端点零副作用、既有消费方不受影响；f `: any` 0 命中、zh/en 91 键同集、SVG/披露区键盘可达、tile 检测链可靠；g 48 文件零越界、registry 恰 +1 行；h auth 42 / 四套件 54 / adr 9 全过；i 除 P1-1 措辞外无文档-代码偏差；j 单例隔离与 monkeypatch 卫生全绿（倒序重跑证明无顺序依赖）。

## 发现与清偿

| # | 级别 | 发现 | 证据 | 清偿 |
|---|---|---|---|---|
| 1 | P1 | ADR「REST 与工具面同源」声明与代码不符：`query_dataset` 工具（`data_fabric_tools.py:525-540`）置 `page_kind="cursor"` 后直连 `execute_query`（`materialization_service.py:240-274`），无不变量强制 —— local_file 等 offset 适配器在工具面仍出 `has_more=True ∧ next_cursor=None` | data_fabric_tools.py:476-540；materialization_service.py:240-274；ADR §1 :38-41 | **已修复**：工具 cursor 分支补 `apply_cursor_page_invariant`（与 manager 漏斗同口径）；ADR §1 强制点措辞更新并写明分页泵豁免理由（泵以 checkpoint/budget 自判续页，cursor 适配器策略页不受降级影响）；回归 `test_tool_face_cursor_query_downgrades` / `test_tool_face_offset_query_not_downgraded` |
| 2 | P2 | `_bounded_brotli_decompress` 首块 `process(buf)` 无前置上限（≤8MB 压缩输入一次性解压后才 cap 检查），与「撑爆内存之前就被拒」纪律不一致 | pmtiles_adapter.py:172-174 | **已修复**：压缩输入分 64KB 块喂入 + 每段解压输出 cap 检查（brotli `process` 无 max_length，靠块粒度约束单次膨胀，注释如实声明）；测试 `test_brotli_decompress_output_cap`（33MB 零串超 cap → ValueError） |
| 3 | P3-1 | PLAN 写 metadata 封顶 1MB/4MB，实现 8MB/32MB，偏差未记 DECISIONS | pmtiles_adapter.py:85-88 vs PLAN WP3 | **已清偿**：DECISIONS 新增 D10（取宽一档避免误拒合法大元数据，ADR 以实现值为准） |
| 4 | P3-2 | `_bounded_brotli_decompress` 零测试覆盖 | test_pmtiles_metadata.py 只有 zstd 分支 | **已清偿**：补 3 用例（brotli 正向 roundtrip / 超 cap / 无流式 API → typed codec unavailable） |
| 5 | P3-3 | AST 守卫按调用名匹配，别名/子类/工厂可绕过（当前 app/ 零此类点，40/40 全命中） | test_query_result_default_governance.py:55-60 | **已清偿**：守卫强度边界如实写入测试 docstring（独立复扫一致；引入新形态需人工扩展规则） |
| 6 | P3-4 | `_normalize_metadata_document` 死分支（`elif isinstance(raw_layers, list)` 不可达） | pmtiles_adapter.py | **已修复**（删除） |
| 7 | P3-5 | `is_cursor_paged` 用 `bool(cursor)` 而 normalize 用 `cursor is not None`，`cursor=""` 两面裁决分歧（现网不可达） | cursor_contract.py:40 vs normalize.py:289 | **已修复**（判据对齐 `is not None`，docstring 注明 P3-5） |
| 8 | P3-6 | DEDUP_MATRIX 列了 `test_data_fabric_pagination_contract.py` 为「扩展」，该文件实际零接触 | DEDUP_MATRIX.md:17 | **已修复**（矩阵行改为零接触说明） |

## 未清偿项

无 P0/P1/P2 未清偿。P3 全部清偿。

## 修复后复验（主会话串行）

- `pytest tests/unit/test_data_fabric_cursor_invariant.py tests/unit/test_pmtiles_metadata.py tests/unit/test_query_result_default_governance.py -q --no-cov` → 48 passed（含 2 个新工具面回归 + 3 个新 brotli 用例）
- 新测试子集（4 文件 59 用例）两遍全绿（见 LEDGER 第 12 轮）
- `pnpm run lint` / `pnpm run typecheck` 复跑退出码 0
