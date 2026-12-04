# Progress

## 2026-11-28（UTC）

- [x] Phase 0.1–0.6（见 findings.md 排重与勘察）。
- [x] Phase 1 设计裁决（task_plan.md 裁决 1–6）。
- [x] Phase 2 WP1：contracts `origin`/`map_revision` additive 词表 +
      manifest 三闸同步 + `view_history.py` 纯投影（显著性合并/provenance
      三分/restore 不开代/选择代引用/跨反子午线+极端相机披露）+ 回放语料
      3 场景 + property oracle 测试。
- [x] Phase 2 WP2：`resolve_view_ref` typed 解析（previous/next/游标单调
      无环/anchor 歧义候选）+ `webgis_view_scope`（三层诚实分级 +
      current_in_extent/pinned 双模式 + 版本不可达 typed 拒绝）。
- [x] Phase 2 WP3：`webgis_view_restore`（view=相机命令零 MapSpec 突变；
      content=确认门 + RollbackIntent CAS）+ `webgis_view_anchor` +
      REST `/chat/sessions/{sid}/view-history*` 五端点。
- [x] Phase 2 WP4：GISSituation `geographic.view_history` bounded fact +
      投影行 + 前端 bus origin 上行（user/agent/restore）+ view-history
      面板（定位/前后退/锚点/按范围分析/内容恢复确认门）+ i18n 双语 +
      命令面板入口 + chat-send 桥。
- [x] Phase 2 WP5：后端 J1–J8 journey（10 测试）+ Playwright j27 @smoke
      （真实拖拽/键盘手势 + provenance 上行 + 面板 + restore 链 + 锚点）。
- [x] Phase 3：受影响 pytest 全绿（interaction_ir 目录 166 + 工具 18 +
      路由 8 + situation 4 + journey 10）；ruff 本线文件全过；前端
      typecheck/eslint 过；j27 Playwright 过；alembic 单 head 未动
      （`g5203_merge_pi_and_publications`，无迁移）。

## 提交清单

- `b57afbbae` WP1–WP3 后端（投影/解析/恢复/路由/situation fact + 测试）
- `b5ab154fe` WP4–WP5（前端接线/面板/i18n/journey + 基线甄别记录）

## 测试证据（真实命令与退出码）

```
pytest tests/unit/gis_harness/interaction_ir/ tests/test_gis_situation_selection_history.py
  → 166 passed
pytest tests/unit/test_view_history_tools.py → 18 passed
pytest tests/unit/test_view_history_route.py → 8 passed
pytest tests/unit/test_view_history_situation.py → 4 passed
pytest tests/acceptance/gis_agent/test_view_history_journeys.py → 10 passed
pnpm typecheck（frontend）→ exit 0
npx eslint（本线 8 文件）→ 0 problems
npx vitest run lib/interaction/viewport-origin.test.ts components/workbench/view-history-panel.test.tsx
  → 12 passed
npx playwright test journeys/j27-view-history.journey.ts → 1 passed (15.5s)
```

## 基线失败甄别（不掩盖）

全量 vitest（worktree env）11 文件/51 测试失败 —— stash 同 SHA 对照逐一
证实**全部为基线失败**（map-panel 家族 visibility-pin 环境漂移、
publication i18n key、carto-ir golden、geoai 键盘、topology i18n），
本线零引入。backend pytest 基线：replay corpus 41 passed（改动前后一致）。

## 预算记录（诚实）

本会话可观察 token 消耗主 Agent ≈ 数百万级（远低于 3 亿预留）；子 Agent
已用 1 个只读勘察身份（前端接线面）+ 将用独立审查身份 C。无虚构计数。

## Phase 4 独立 review 记录（两轮）

- **R1**（审查员 C）：无 P0；P1×3 / P2×6 / P3×13。修复见 fe898b92c +
  d26ca1688（P1×3 关闭、P2×6 修复、P3 可行动项修复）。
- **R2**（同一审查员 C，独立复跑全部测试）：**P0=0、P1=0、行动项 P2=0，
  结论「R2 可合并」**。顺手修三项已落实（applied_diff 回执 / created_at_seq
  语义 / driver 产物不落仓）。R2 独立实测：后端 206 passed、journey 10
  passed、Pi journey（PI_JOURNEY_E2E=1）1 passed、Vitest 30 passed、
  j27 Playwright 1 passed —— 与本台账声明一致。
