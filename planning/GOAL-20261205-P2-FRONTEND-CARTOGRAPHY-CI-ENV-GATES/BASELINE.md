# BASELINE — P2 前端与制图门禁 + CI 环境（2026-12-05）

## 基线与漂移

- 基线：`origin/master @ fdb208fb4`（2026-12-05，与任务书快照一致，执行期间实测零漂移；PR 前再 rebase 复核）。
- 开放 PR：0（`gh pr list --state open` 实测；后续并行波次若开 PR 以 DEDUP_MATRIX 为准避让）。
- 三条工作流在 `fdb208fb` 的线上结论（`gh run list --branch master` 实测，不等其完成）：
  - contract run 47531752689：**failure**（2026-12-05 14:39 完成）——属 P1 所有权字段契约面，本单不动；
  - CI/CD Pipeline run 47531752645：pending（不作红绿依据，不等待）；
  - quality-e2e：master 最新 push 无 run（journey-smoke 既有失败签名 = j9，本单 WP5 根因面）。

## 本机环境

- 系统依赖已齐：`rsvg-convert`/`pdftoppm`/`pdfinfo`/`ogrinfo`/`gdalinfo`（/usr/sbin）——环境型红灯本地可直接复现/验证。
- Python：复用主仓 `.venv`（3.12，pytest 9.2.0，无 editable 安装，从 worktree cwd 运行）。
- 前端：node 24 / pnpm 10.34.9，`pnpm install --frozen-lockfile` 绿；playwright chromium-1254/1255 已缓存。
- 资源纪律：pytest 单文件分批、playwright `--workers=1`、vitest `--maxWorkers=2`、全串行（64GB 内存未触发降档）。

## 已核对事实（逐条实测）

1. **Vitest 2 失败未在本基线复现**：`delivery-dialog.test.tsx` NaN 用例与 `test/i18n/key-completeness.test.ts` 单跑、全量 `test:ci --maxWorkers=2`（7094+ tests，退出码 0）均绿。任务书所记 CI 证据取自 `f1ae2449`（非本基线）；i18n 缺键已被 master 上 `7095f4c9e`（task-supply-panel useT('common')）修复。**但**：NaN 用例实测 flake 率 ~1/6（value 卡空 `expected '' to be '9'`），根因见 DECISIONS #1。
2. **文档死链**：file 协议绝对链接 grep（-- docs planning）恰 1 处（`GOAL-20261204-P1-.../REVIEW.md:39` 守卫 oracle 自述反引号内）；守卫测试 1 failed / 1 passed。
3. **制图闭环门**：`test_catalog_docs_fresh` 报 `DRIFT: renderer-parity-matrix.md`；v3 `test_every_descriptor_variant_has_template_entry` 报 exploration_chart_panel/default（实际三变体全缺）；v4 `assert 24 == 23`；corpus `scale_portrayal_cases` KeyError 'spec'。全部根因见 DECISIONS #3-#6。
4. **CI 环境型**：本机二进制齐备下 `tests/unit/temporal_media + test_flow_publication_formats + project_exchange + g41` 首跑 2 failed / 162 passed——rsvg/poppler/gdal 红灯消失后暴露第二层：temporal_media 2 例 403 INSUFFICIENT_SCOPE(gis:write)（endpoint-scope-matrix 由 GOAL-20261130-05 收紧，测试 fixture 角色未跟上）。SSRF：`test_postgis_adapter_interface` 仅在 REAL_SERVICES=1 武装；data fabric 无 env 放行开关（allow_private 是 per-profile 字段）。
5. **j9 e2e**：本地复现与 CI 同签名（hit:null / 相机 bearing 20 / 资产 mounted）。取证链与双根因见 DECISIONS #7/#8。
6. **共享台账**：`planning/GOAL-*` 目录中 40 个无总账记录（GOAL-20261201-03、GOAL-20261201-08 已有节）；40 个目录的 PR 号全部经 `gh pr list --state merged` 权威映射。
