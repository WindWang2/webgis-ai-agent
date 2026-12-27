# DEDUP_MATRIX — GOAL-20261220-P3-PUBLIC-API-BATCH2-CLOSEOUT

本波改动 × 并行波次占用面（P1/P2/P4/P5）× 既有工作 的去重核对：

| 本波文件/主题 | 与既有面重叠？ | 处置 |
|---|---|---|
| `app/tools/categories.py` | 公共登记表（无波次独占） | 追加 2 行 + 注释；无冲突 |
| `app/tools/{public_fetch,geodesy_overlay,storymap}_tools.py` | 本波唯一所有者 | 契约补齐 + 取数边界接线 |
| `app/core/ssrf_http.py` | 本波唯一所有者（P3 trust-boundary 线的历史文件，其波已合并） | 新增公开谓词 `public_data_hosts`/`is_public_data_host`，纯增量 |
| `app/services/provider_health.py` `app/lib/public_api_cache.py` | 共享面，无并行波次占用 | opt-in 参数，缺省 None 行为逐字节一致（既有 fake 替身测试保持兼容） |
| `app/api/routes/storymap.py` `app/lib/storymap/**` | 本波唯一所有者 | GET spec 加 scope；不改既有端点语义 |
| `app/services/atlas_batch/page_compiler.py`（图集页号渲染实现） | 本波唯一所有者 | 字体族常量 + 18 处注入面；页号路径不动 |
| strict-tool-manifest.json | 本波唯一所有者（重生成物） | 683→686；index.mjs 零改动 |
| `tests/quality/snapshots/openapi.json` | 快照正典（显式闸刷新命令产出） | scope 标注的 additive 变化；breaking=0 |
| `docs/quality/generated-artifacts.json` | 派生账本（刷新命令产出） | 指纹账本刷新；P2 的内容文档未触碰 |
| `tests/security/test_owner_isolation_matrix.py` | 共享棘轮（无波次独占） | 补 1 条真实标注（master 存量漏标） |
| `frontend/components/chat/chart-core.tsx` + hover 测试 | 共享组件，无并行波次占用（P4=工作台前端，不重叠） | recharts v3 索引修复，见 DECISIONS D5 |
| `frontend/e2e/helpers/registry.ts` | 共享注册表 | 仅末尾追加 1 行（j94），未触碰 j93（P5） |
| `frontend/e2e/journeys/j94-*.ts` | 本波唯一所有者 | 新建；j4 未动 |
| `frontend/messages/*/storymap.json` | **未改动**（本次无新增键需求，文案全在既有键内） | — |
| P1 工作流 yml / 守卫脚本 / quality README CI 节 | P1 占用 | **零接触** ✓ |
| P2 派生内容文件（QUALITY_MANIFEST 等）/ requirements.lock / CHANGELOG / `.goal-loop-ledger.md` | P2 占用 | **零接触**（漂移归属 P2，见 D7） ✓ |
| P4 `python_exec/**` / 工作台前端 | P4 占用 | **零接触**（publish 端点只在测试矩阵补注） ✓ |
| P5 通知投递 / 面板 / j93 | P5 占用 | **零接触** ✓ |
| `frontend/package.json` / `pnpm-lock.yaml` / `eslint.config.mjs` / `playwright.config.ts` / `lib/i18n/messages.ts` | 禁改清单 | **零接触** ✓ |
| `index.mjs` | 禁改注册逻辑 | **零接触**（strict 清单单向重生成） ✓ |
