# BASELINE — P2 前端质量棘轮（2026-12-03）

基线分支：origin/master `ca20baee6`（prompt 中的 `bf00e4a10` 已前移；按协议在动手前重新核对了全部事实，数值未变）。

## no-explicit-any 现状（实测）

- 口径：`rg ':\s*any\b'` 于 `frontend/{app,components,lib,hooks}` 非测试 ts/tsx（排除 `*.test.*`、`*.spec.*`、`__mocks__`、`*.d.ts`）。
- 基线：**108 行 / 37 文件**（与 prompt 已核对事实一致）。
- Top 文件：`lib/mapspec-compiler/mapspec-to-svg.ts`(15)、`lib/hooks/use-workspace-session.ts`(8)、`lib/mapspec/user-mutation.ts`(7)、`lib/mapspec-runtime/runtime-evidence.ts`(7)、`components/map/map-panel.tsx`(7)。
- 既有姊妹棘轮：`scripts/debt_ratchet.py` 的 `frontend_explicit_any`（全仓 TS 词法扫描、含测试文件、总量口径，ISSUE-028，528 处口径）。本 PR 的新基线测试是**前端 vitest 内自包含**的另一道门（行级正则、非测试文件），口径不同、互不替代；两者都是只减不增，本 PR 的清理只会让前者余量更宽。

## a11y 现状（实测）

- `eslint.config.mjs` 关闭 5 条 jsx-a11y 规则；其中 `click-events-have-key-events` 违规 **11 处 / 6 文件**（其余 4 条为 APG/Canvas 误报类，保持关闭）。
- axe：lock 中 `axe-core@4.14.1` 仅经 eslint-plugin-jsx-a11y 传递引入；源码/e2e 中 axe 0 命中；a11y 行为测试只有 `test/workbench-editing-a11y.test.tsx`（vitest 单测，非运行时扫描）。
- 路由：`/`、`/story`、`/geoai`、`/p/[code]`（app 目录核实）。

## 开放 PR / 占用面

- 开工时 `gh pr list --state open` 为空（原 prompt 列出的 #2314/#2316/#2318/#2343/#2344/#2345/#2346 已全部合并）。
- 并行波次所有权仍遵守：不改 `frontend/lib/workflow/**`、`frontend/components/workflow/**`、`frontend/messages/**`、`frontend/e2e/helpers/registry.ts`、`frontend/lib/data-plane/visibility-pin.ts`。

## 基线上的存量破坏（stash 验证）

pristine `ca20baee6` 上三道门均红：
1. `tsc --noEmit`：`e2e/journeys/j55-trace-to-model.journey.ts` import 了未安装的 `@playwright/test`（+10 个连带的隐式 any 参数错误）。
2. `tsc -p tsconfig.test.json`：11 个类型错误（GeneratedFile 生命周期字段、CameraSnapshot bearing/pitch、NODE_ENV 只读等，见 LEDGER 第 3 轮）。
3. `pnpm run lint`：`lib/cartographic-assets/rasterize.test.ts` `no-this-alias` 1 错误。

验收要求三道门退出码 0 → 这三批存量必须一并修复（全部在非禁改路径）。
