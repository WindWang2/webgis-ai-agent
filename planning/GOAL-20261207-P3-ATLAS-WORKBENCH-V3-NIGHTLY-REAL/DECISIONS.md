# DECISIONS — GOAL-20261207-P3 图集出版工作台 v3

裁定记录（编号 D1…；与本波 LEDGER 轮次对应）。

## 领域裁定

- **D1（WP1 裁剪平面）**：多边形-格判定在**投影平面**（shapely 2.x /
  GEOS 同构建）而非经纬度面——格本身是投影矩形，经纬度直线插值会引入
  随收敛角变化的面积偏差（实测 ~0.8% 斜率）。序列化输出不携带 GEOS 派生
  浮点（坐标仍走 `_rz`），保持同机逐字节确定性。
- **D2（WP1 包络契约）**：`polygon_wgs84` 凸包络必须等于请求 bbox
  （1e-9° 容差）——保证网格骨架与无 polygon 时完全一致，前端绘制后以
  包络回填 bbox。拒绝码 `grid_polygon_invalid`（形状非法）、
  `grid_polygon_too_small`（裁剪后 0 格）。
- **D3（WP1 跨界格阈值）**：裁后面积比 ≥0.3 保留（`_CLIP_KEEP_RATIO`）
  ——过小残格产生不可读碎图幅，过大会在研究区边缘留页空洞；0.3 与
  索引灰显披露 `grid_cells_clipped` 配合，用户可见哪些格被裁。
- **D4（WP2 多排带取代拒绝）**：`corridor_width_exceeds_page` 从
  「宽度超幅面即拒」收窄为「排数溢出预算即拒」；排数 =
  `ceil(width / across)`。id `S-<排>-<序>`，**单排保持 `S-001` 逐字节
  不变**（存量消费者零漂移）。排间邻接按同里程锚（(u,v) 里程系）断言，
  不按 bbox——投影收敛使 bbox y 向天然重叠（2·hl·|uy|），bbox 判据会
  误报。
- **D5（WP3 digest 边界）**：`label_overrides` **不参与 binding_digest**
  ——digest 绑定分幅几何与页序；标注是出版整饰层，改标注不换幂等键
  （同几何复用同一 job）。补偿：QA 第 7 门 `label_overrides_consistent`
  （sheet 存在 / title 非空 / 禁用格不可覆写）+ 提交 payload 携带覆写。
  空标题在规范化**前**判拒（否则空白串被 norm 静默吞掉）。
- **D6（WP4 恒 200）**：`POST /atlas/jobs/preflight` 业务失败在 checks
  里（`failed` 三态）不走 HTTP 错误通道——前端面板渲染结构化结果而非
  异常文案；无 committed spec 会话仍 404（资源不存在语义）。
- **D7（WP4 索引页语义保持）**：预检对「请求索引页但成员 <3」给
  `ok` + 披露 detail，不翻 `failed`——若翻红会破坏既有提交路径的
  skip-and-disclose 语义（索引页请求是加性预告，非硬前置）。
- **D8（WP4 前端 fail-open）**：预检是显式按钮（不自动跑）；只有显式
  运行出的阻断结果才禁提交。理由：预检快照与执行期环境可能漂移，把
  提交硬绑在可选检查上会产生「检查服务不可用 = 无法出图」的假故障。
- **D9（j7 两态断言）**：`toHaveCount(3)` → `2`，附 2026-12-08 口径注释
  ——probe 旅程实测消息流 = [user, assistant]：欢迎种子 assistant 消息
  已被 SuggestedPromptButtons UX 取代（既非 j7 自身改动引入）。两态口径
  （mock/real 显式常量 + 环境依据注释），非重试掩盖。
- **D10（j30 根治取向）**：v2 修复单建议「补 common 缺键」是掩盖方案
  （真因：4 处 label 函数误传 `tCommon` 使 `taskSupply.*` 全键查错
  命名空间 + KEYS 表持全键被二次前缀）。本波改为传 `t` + KEYS 表改相对
  键，单测同步（原单测因 mock 面掩盖了浏览器真 bug）。

## 跨域最小触碰（非本 WP 所有权面；逐条归因）

- **D11（lint 基线遗留）**：`components/map/comparison/*.{candidate,pane}.test.tsx`
  3 处未用类型导入（P1 遗留；实测 origin/master == 基线 `pnpm run lint`
  即红）。删导入即可，逻辑零触碰——不修则本波 lint exit 0 硬门不可能。
- **D12（i18n 棘轮登记）**：`test/i18n/key-completeness.test.ts`
  DYNAMIC_QUOTA 登记 `SchedulePanel.tsx: 2`（P4 落库的模板键拼接点，
  master 即红）。仅登记计数，不改 P4 代码；注释归因 P4。
- **D13（快照漂移重生成）**：`components/sidebar/ops/breaker-panel` 快照
  3 处 lucide-react SVG 序列化漂移（#2372 依赖升级遗留，master 即红）
  —— `-u` 重生成，语义零改动。
- **D14（AGENTS.md）**：`next dev` 自动追加 agent-upgrade 块（文件头
  自述：随工作提交保持树干净），非人手改动，随树提交。
- **D15（REST fixtures 挂载）**：`api_env`/`spec_store` 从逐文件
  `# noqa: F401` import 改挂 `tests/cartography/atlas_batch/conftest.py`
  （同 `tests/unit/atlas_batch/conftest.py` 既有模式）——消除 F811，
  单一事实源不变。

## 口径裁定

- **D16（WP6 无 docker 回退）**：任务书明示授权——无 docker 环境按
  「修复单逐项证据 + mock 车道同路径通过」落地；静态取证纠正 v2 修复单
  两处误记（失败 HEAD = c8b93d7b4 非 e99fd986；`--project=journeys`
  有效）。两态 A/B（fdb208fb4 vs c8b93d7b4 线上 dispatch）不做——任务书
  禁等线上 CI。
- **D17（integration 3 failed 归属）**：`tests/integration/
  test_georeferencing_api.py` 401 UNAUTHORIZED 三例 master 基线 stash
  复跑同红 → 基线既有红，归 P2 分片残余测试域，本波不改（边界清单
  tests/quality/** 禁改面之外如实披露）。
