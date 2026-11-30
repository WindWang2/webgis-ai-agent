# DECISIONS — GOAL-20261129-04

## D1 去重裁决（2026-11-29T16:40Z）

- #2295 已交付只读验收（inspect/preview-check/verify-artifact/diff）→ 本线**不重做**，全部消费。
- #2300（03线 network）在途：overlap 仅 `app/tools/__init__.py`，本线如需接线做纯加性。
- 5 条 tests/cartography master 基线失败属模板/语料域（他线遗留）→ 不修，披露。
- G25 帧指纹缺口与 verify-artifact 落库是 #2295 明示跟进项 → **属于本线 WP2/WP4 范围**
  （goal §5 明确授权最小补充）。

## D2 模块归属

- 纯规划（finding→candidate、plan 组装、preview 投影）放 `app/lib/cartography/remediation_planning.py`
  （与 acceptance_projection 同层的纯函数库，无 IO，可独立测）。
- 有状态服务（plan 持久化、apply 事务、diff 记账、lineage 关联）放
  `app/services/cartography_remediation.py`（与 cartography_acceptance.py 同层）。
- 不新建第二个 mutation 入口：apply 必须经既有 mutation registry / lifecycle CAS。
- 不新建验收状态机：resolved/regressed 判定复用 acceptance_projection.diff。

## D3 安全口径

- 科学口径（分母/分类法/范围/阈值）finding → 永远 needs_user 或 unsupported，不自动修。
- AUTO_SAFE 呈现类（opacity/visibility/安全样式）可按既有 policy 自动，但本线 apply 面默认
  requires_confirmation=true，仅 UI「应用安全项」走既有自动 policy 快路径。
- 用户锁（component lock / legend 用户移动）优先于一切候选；被锁项在 plan 中标 skipped_locked。

## D4 修复候选映射表（2026-11-29T17:20Z，依据 A 代码地图 + 精读）

capability_ref 全部指向**既有真实执行面**（mutation registry / healer / runtime repair / export+verify）：

| 验收 finding（check × reason_code） | candidate kind | capability_ref | executable | requires_user |
|---|---|---|---|---|
| content:layer_visible × visibility_diverged / runtime_not_converged（auto_safe） | runtime_presentation_restore | `runtime:cartographic_runtime_repair`（既有 run_runtime_repair，goal_repair 同路径） | 是 | 否 |
| content:layer_visible × tile/glyph/font/network（proposal） | needs_observation_after_asset_fix | 无（unsupported，附解释） | 否 | 是 |
| content:data_present × empty_layer_data（none） | needs_user_data | 无（数据口径选择，绝不自动改） | 否 | 是 |
| layout:component × F_LAYOUT_CONFLICT（overlap/offscreen） | component_placement | `mutation:patch_component`（确定性 placement 派生） | 是 | 是 |
| layout:required_component × publication_component_missing（新增投影条目） | component_upsert | `mutation:patch_component`（upsert 通道） | 是 | 是 |
| layout:component × component_not_mounted / runtime_entry_missing | needs_observation | 复验（重观察后自然重挂载） | 否（复验面） | 否 |
| format:* × artifact_not_verified | export_then_verify | `export:webgis_map_export` → `acceptance:verify_artifact_bytes` → lineage 持久 | 是 | 否 |
| format:* × artifact_verification_failed（非 inherent） | export_repair | 同上 + degradation 披露 | 是 | 是 |
| format:* × inherent limitation（basemap_omitted 等） | accept_limitation_or_alt_format | 无（建议替代格式） | 否 | 是 |
| 表达类（opacity/contrast/label_collision/layer_order）经 healer 词表 | visual_heal | `healer:apply_visual_heal_patch`（复用收敛账本/迭代上限） | 是 | 安全项=否/其余=是 |

## D5 新验收投影条目（加性，本线 ownership 内）

`layout:required_component:{type}`：确定性 desired-state 检查——镜像 `map_critique.check_publication_components`
的门（声明出版导出 + title/north_arrow/scale_bar 缺席 → degraded）与专题图例权威
（legend_spec 在层上 + 无启用 legend 组件 → blocking）。理由码 `publication_component_missing` /
`thematic_legend_missing`（投影局部词表，非 render_diagnostics 域）。这是 J1「缺组件→修复」链路的验收侧前置。

## D6 持久化选型

- 修复计划：新 store（map_state 加性 key，FIFO ≤4），模式对齐 visual repair proposal store；
  **不混入** visual-repair 提案 FIFO（决策账本/拒绝记忆语义不同）。
- artifact verification 回执：`gis_chapter["export_artifact_verifications"]`（≤16 latest-wins per
  format，session lock 下写）→ `build_acceptance_report` 读出注入 `artifact_verifications` →
  export 条目可升 verified（#2295 跟进项②闭环）。REST verify-artifact 加性 `persist` 默认 true，
  响应加 `persisted` 字段。
- 帧指纹（跟进项①）：`frame-observation.ts` live 行接入会话游标/render-work 信封的权威指纹
  （resolved revision == 当前时），无权威来源保持 null（fail-closed）。

## D7 Pi 工具面

- `webgis_map_remediation_plan`（tier 2，只读+存提案）：验收报告 → 候选/计划回执（refs-only）。
- `webgis_map_remediation_apply`（tier 2，写）：plan_id + approved 显式门 + expected_revision CAS +
  幂等 mutation_id；bounded receipt（applied/skipped/新 revision/复验提示）。
- inspect 工具 description 更新指向新工具族（原「修复走 visual repair 工具族」文案随新面扩充）。
