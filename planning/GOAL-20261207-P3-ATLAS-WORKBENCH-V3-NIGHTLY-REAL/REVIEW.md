# REVIEW — GOAL-20261207-P3 图集出版工作台 v3

独立 review（第 3 个只读 subagent，2026-12-08）：diff 56 文件
+3884/−197，禁改面逐项核对零触碰；重点面七项核验全过（后端几何 /
digest 边界 / preflight / REST / 前端 / 边界 / 测试诚实性——抽查 6 处
关键测试全部真断言）。

## 发现

### P0（阻塞）— 无

### P1（应修）— 无

### P2（建议，不阻塞收口）

- **P2-1** REST 覆写校验形状洞：非字符串值（如 `{"A-01":{"title":123}}`）
  被静默剔除而非 400（`atlas_jobs.py` `_label_overrides_from_request`
  的 `isinstance(val, str)` 分支），与「未知键→400」的立项理由自相矛盾；
  agent 工具路径 planner `str()` 强转反而应用——两入口行为分裂。建议：
  非 str 值 → 400 `label_overrides_invalid`。
- **P2-2** polygon 模式裁剪前无网格规模预上界：循环按 rows×cols 先于
  裁剪全量迭代（每格 2 次 GEOS 操作），小多边形 + 巨 bbox 病态组合可
  分钟级。建议 pre-loop 粗上界（rows×cols > 4 万 → typed
  `grid_too_many_sheets`），不改「裁剪后复判」语义。
- **P2-3** preflight `dem_available` 假 ok 窗口：端点已 hydrate 过
  ref 源（best-effort），而 `_dem_source_resolvable` 只做形态级判定
  （`ref:` 在场即 ok）→ 悬空 ref 预检 ok=true、执行期 typed 拒绝。
  建议改「水合后仍是 ref: → failed」；另循环内只判首个 raster-dem 源。
- **P2-4** 禁用格覆写 toggle 的 aria-expanded 说谎：可点击且
  `aria-expanded=true` 但编辑器被 `!sheet.disabled` 隐藏。建议 disabled
  格 toggle 直接 disabled 或条件合一。
- **P2-5** 空对象 `{}` 覆写两端口径不一致：REST 400 vs planner 归一化
  放行（`out or None`）。取一端对齐即可。

### P3（记录级）

- `corridor_sheeting.py:378` 死表达式 `min(m_start+sheet_len, max(...))`
  恒等自身（行为正确——轴端点另行 clip；末幅 bearing 中点取名义中心，
  确定性不受影响）。
- `planner.py` `__all__` 导出私有名 `_resolve_label_overrides`。
- `grid-sheeting-form.tsx:159-160` `draftVertsRef` 赋值后零读取（死状态）。
- `atlas-jobs.ts` 给 `AtlasCorridorSheetingRequest` 加了后端不存在
  （extra=forbid）的 `polygon_wgs84` 类型面（表单路径不可达，发即 typed 400）。
- preflight ④ 成员页差一：ok 路径 detail「成员页 N」偏大 1（page_count
  含索引页只减封面；<3 拒披露路径准确，状态判定不受影响）。
- 覆写 UI maxLength（80/120/200）< 后端值域（200/160/400）——保守方向安全。
- PreflightPanel `disabled={!request}` 走廊模式以 grid request 在场性
  为门（runPreflight 有 `active` 早退保护，纯 UX）。

## 重点面核验（逐项通过）

1. **后端几何**：投影面判定全 shapely（格心 covers → ∩比 ≥0.3−1e-9 带
   双向单测锁定）；包络==bbox 1e-9° 配对正确；诚实邻接 kept_keys 过滤；
   确定性红线成立（GEOS 浮点只进布尔判定，序列化走既有采样管线，
   `test_polygon_mode_deterministic_bytes` 锁字节）。走廊 off_v 数学
   正确（2 排 ±0.5a 零重叠相贴、带宽 ≥ width）；单排 `off_v=0` 短路
   保持 S-001 字节不变（专测）；末幅短轴段居中矩形无覆盖隙（代数核验）。
2. **digest 边界**：幂等键走 `job_params().atlas.model_dump()`（含
   label_overrides）→ 改覆写必换键，无「复用吞覆写」漏洞；页缓存双轮换
   （normalized 覆写进 `_page_fingerprint` + title 进 `ir_fingerprint`）
   且 `test_planner_applies_overrides_and_rotates_fingerprint` 同时锁
   data_digest 不变；`apply_grid_edits` 先于覆写解析时序正确。
3. **preflight**：恒 200 + 无 spec 404；前端与提交固定参数五项全同无
   口径漂移；executor 渲染前重跑同源 → typed `atlas_preflight_failed`；
   fail-open 无假锁死（假信号仅 P2-3 一处）。
4. **REST**：键长 2-16 与 sheet_id 词表对齐、条目帽、未知键 400、语义
   校验交 dry-run typed 400。
5. **前端**：subscribeMapClick/Escape cleanup 无泄漏；包络回填满足
   1e-9 契约；fail-open 正确；覆写单页双向（form 持真相、result 受控）。
6. **边界**：8 处跨域触碰全部最小且 D11–D15 归因成立；j61 隔离的
   `--project=journeys` 在本基线合法（config:51 已有 projects）——D16
   对 v2 修复单的纠错经核实为真。
7. **测试诚实性**：抽查 6 处全部真断言；后端测试分布与任务书一致。

## 总判定

**P0/P1 = 0** —— 无阻塞收口项。P2×5 / P3×7 随终验记录
（P2-1/P2-2 建议并入下一波小改）。
