# p3: 图集出版工作台 v3——拖拽绘制范围 + 走廊多排带 + frame 级标注覆写 + 出版预检 + 索引图增强 + nightly real 旅程修复 + 前端质量收尾（ADR-0333）

基线 `origin/master @ 4a73b6787`（开局实测无漂移）· 分支
`zcode/p3-atlas-workbench-v3-nightly-real-20261207-4a73b678` · 决策
ADR-0333（Status: 已实现）· 台账/裁定见
`planning/GOAL-20261207-P3-ATLAS-WORKBENCH-V3-NIGHTLY-REAL/`。

## 交付（WP1–WP10）

- **WP1 拖拽绘制分幅范围**：`grid_sheeting.polygon_wgs84`（≤200 顶点）；
  包络==bbox 契约（1e-9°）；投影面 shapely 裁剪，格心保留 / 跨界格
  裁后面积 ≥0.3 保留；`grid_cells_clipped` 披露；拒绝
  `grid_polygon_invalid` / `grid_polygon_too_small`；诚实邻接 +
  裁剪后预算复判；序列化不携带 GEOS 浮点（同机逐字节确定性）。前端
  零依赖绘制（subscribeMapClick + GeoJSON 草稿层 + Escape + 包络回填）。
- **WP2 走廊多排带**：宽超横向幅面自动排 `ceil(w/across)` 排带；
  `S-<排>-<序>` id（单排 `S-001` 逐字节不变）；排间同里程邻接；
  页脚 `排 r/n`；`corridor_width_exceeds_page` 收窄为排数溢出。
- **WP3 frame 级标注覆写**：计划级 `label_overrides`
  （{sheet_id: {title,subtitle,note}}，≤20 条）；**不入 binding_digest**
  （改标注不换幂等键）；QA 第 7 门 `label_overrides_consistent`（存在 /
  title 非空 / 禁用格不可覆写；空标题在规范化前判拒）；页编译注入
  subtitle/note；结果面板逐幅覆写编辑随再提交入 payload。
- **WP4 出版预检**：`atlas_batch.preflight` 六项三态 check（字体 /
  页数预算 / DEM / 索引预告 / 互斥 / 数量帽）；REST
  `POST /atlas/jobs/preflight` 恒 200；QA 第 8 门 `preflight_passed`
  （执行期阻断 → `atlas_preflight_failed`）；前端显式按钮 fail-open
  （仅显式运行的阻断禁提交）。
- **WP5 索引图增强**：三格式统一整饰（压缩地图 + 指北针 + 图例 +
  20mm 比例尺 + 双栏图幅清单）；`embellish=False` 路径逐字节保留
  （册内索引页零漂移）。
- **WP6 nightly real 旅程**：j1/g48 两态口径阈值常量（mock/real 显式
  分档 + 环境依据注释，非重试掩盖）；静态取证纠正 v2 修复单两处误记
  （失败 HEAD=c8b93d7b4；`--project=journeys` 有效）；嫌疑三案
  （#2363/#2364/COG 队列）逐一排除，结论环境型。
- **WP7 j61 隔离 + j30/j7**：quality-e2e.yml j61 单 worker 隔离
  （config 禁改面不动，CLI grep-invert + 单跑）；j30 根治（4 处
  `tCommon` 误传 + KEYS 表全键二次前缀，否决「补 common 键」掩盖方案）；
  j7 过期断言两态化（欢迎种子已被 SuggestedPromptButtons 取代，
  count 3→2 附口径注释）；key-completeness 棘轮登记 P4 的 2 处拼接点。
- **WP8 前端质量收尾**：`test:a11y` 四路由 critical/serious=0 且
  color-contrast moderate=0（改动前后计数均 0，基线持平）；
  `/p/[code]` 深层扫描 4 tab 全扫；i18n 动态键守卫 11 passed（本波
  代码零新增拼接点）。
- **WP9 旅程**：j66（绘制→预览→预检→提交→覆写 payload）/ j67
  （走廊 2 排带）Playwright 通过；registry 恰 +2 行。
- **WP10 文档**：ADR-0333；用户指南补 4 节；UBIQUITOUS_LANGUAGE 补 4 条。

## 验证（终验实测 2026-12-08）

| 门 | 结果 |
|---|---|
| `pytest tests/unit/atlas_batch tests/cartography/atlas_batch --no-cov -q` | **178 passed**（基线 147；分布：polygon +10 / 走廊 +6 / 覆写 +5 / 预检 +6 / 索引 +4，均 ≥ 任务书下限） |
| QA 第 7/8 门 | 正反向用例齐备（未知 sheet / 空标题 / 禁用格覆写 / 预检阻断 typed error） |
| ruff `app/ tests/ main.py manage.py` | exit 0 |
| `pnpm run lint` / `typecheck` | exit 0 / exit 0 |
| `pnpm run test:ci --maxWorkers=2` | 两轮均 exit 0（774 文件 / 7196 passed + 1 expected fail） |
| `pnpm run build` | exit 0 |
| `test:a11y` | 四路由 critical/serious=0、moderate/minor=0、color-contrast=0（前后计数贴齐）；/p deep-tabs=4 |
| j66 / j67 | 各 1 passed（真实画布点击） |
| 契约快照 | `API_CONTRACT_FIELDS_UPDATE=1` 再生（preflight 端点 + AtlasPreflightResponse）；**0 删纯增**；无 flag 复跑 1 passed |
| 边界 | `git diff --name-only origin/master...HEAD` 54 文件，禁改面零命中（见 DEDUP_MATRIX） |

## 如实披露

1. **WP6 无 docker 回退**（任务书授权口径）：执行机无 docker/redis/
   postgres 服务端 → real 车道 compose 栈不可本地起。落地 =
   修复单逐项证据 + mock 同路径通过（j1 mock passed 12.8s；g48 后端
   回归网 60 passed）。两态 A/B 线上 dispatch 不做（禁等线上 CI）。
2. **基线既有红**（stash 复跑同红，本波不改）：`tests/integration/
   test_georeferencing_api.py` 3 failed（401，归 P2 分片残余域）；
   comparison-view lint 3 处未用导入（P1 遗留，master lint 即红——本波
   最小修复删导入，D11）；breaker-panel 快照 lucide 序列化漂移（#2372
   遗留，`-u` 重生成，D13）；key-completeness 棘轮 2 点（P4
   SchedulePanel，登记归因，D12）。
3. **跨域最小触碰**逐条归因：DECISIONS D11–D15 + DEDUP_MATRIX。
   `frontend/AGENTS.md` 为 next dev 自动追加块（随树提交保持干净）。
4. **不合并、不等 CI**：本 PR 创建后不执行 merge；CI 由仓库门禁自理。

## 测试计划

- [ ] CI 门禁（不等待、不合并）
