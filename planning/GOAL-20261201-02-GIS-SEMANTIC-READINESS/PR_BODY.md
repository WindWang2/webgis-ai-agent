# feat(gis-foundation): evidence-driven multi-source semantic readiness and measurement consistency harness

## 用户旅程

1. 用户上传/引用多个数据集（学校点 + 行政区面 + 人口表）后，侧栏「数据就绪」
   面板与 Agent 工具 `inspect_dataset_readiness` 看到**同一份**裁决：CRS、
   字段、时间覆盖、统计口径、缺口与 typed 修复建议、证据级别（元数据 /
   有界抽样）。
2. 用户问「帮我做成都各区小学密度」：`analysis_kind=density` 判据真实生效
   （基线休眠）；无分母时给 `provide_denominator` / `switch_to_count` 两条
   可执行路径，不虚构密度。
3. 用户执行修复（`repair_spatial_dataset` 或 `POST /projects/{id}/repair`）：
   返回 `remediation-receipt.v1`（before/after gate、残留问题、resolved 码）；
   `resolved` 仅在再评通过时成立；预览后数据变更 → `conflict`。
4. 量算：`measure_distance/area` 主值 WGS84 椭球测地（球面近似披露偏差）；
   buffer 距离支持 ft/ft_us（国际英尺 vs US survey foot 精确区分）。
5. 跨期比较：`temporal_change` 披露单位/量纲漂移（万人 vs 人 → scale_suspect）。
6. 出版：`publication-readiness.v1` 对账记录面指纹，stale 源不静默出版。

## 基线 / 终态

- 基线 master：`bdda4a03cf8b36a0ab260bb83ac9573dc59d0096`
- vendor/pi pin：`fb0fe823539f6d04850f6e34748c01f01f212e1f`（未改）
- 分支：`zcode/goal-gis-semantic-readiness-20261201-20261201T162524Z`
- 终态代码 HEAD：`6ea0f1385`（R2 终审收尾修复；PR 提交另含文档；若
  再有小修以 PR 最新提交为准）

## 复用 / 排重 / 主权边界

- 复用：`dataset_semantics`（ADR-0265/0296）、`spatial_semantics`（ADR-0279）、
  `coordinate_operations/crs_contract`、`data_quality` 画像/修复管线、
  `analysis_workflows` 信封、`mapspec_source.ref` 权威提取。
- 不造：第二资格词表/第二坐标引擎/平行 gate/第二质量引擎。
- 回避 #2314 全部文件（`frontend/components/table/`、`frontend/lib/attribute-table/`、
  `table-panel.tsx`、`data-sources-tab.tsx`、`upload.py`、`geojson_guard.py` 等）。
- 共享文件最小接线：`app/main.py`（+3 行 include）、`messages.ts`（新 namespace）、
  `platform.py`（capability 成员 +1）、`session-identity.ts`（+快照 getter）、
  `endpoint-scope-matrix.csv`（生成器重生成）。

## 设计决策（ADR-0315）

D1 单位权威（Fraction 精确）→ D2 量测主值椭球测地 → D3 统一就绪投影 →
D4 双入口同源 → D5 修复闭环回执 → D6 执行面证据 → D7 出版披露 →
D8 预检诚实化（CRS84/反经线/分类字段）→ D9 UI。详见
`docs/adr/0315-evidence-driven-semantic-readiness-and-measurement-authority.md`。

## 兼容 / 迁移 / 回滚

- 全部加性：新字段缺省缺席 = 基线行为；payload 键（distance_km/area_km2）保留；
- 词表扩展（ft/ft_us）不放宽 fail-closed（词表外仍 ValueError）；
- 无 schema 迁移；回滚 = revert 本 PR。

## 测试（真实命令 + 结果）

本线新增/受影响的 **462 项**后端回归全绿（`pytest` exit 0，`-k "not
plan_workflow_orchestration"` 排除基线既有红灯）；核心新测试集 175 项：

```
pytest tests/unit/dataset_semantics tests/unit/test_dataset_readiness_route.py \
  tests/unit/tools/test_repair_readiness_recheck.py tests/unit/test_publication_readiness.py \
  tests/unit/tools/test_execution_evidence_wiring.py tests/unit/gis/test_unit_authority.py \
  tests/unit/tools/test_annotation_geodesic_oracle.py tests/quality/test_api_compatibility.py \
  tests/test_endpoint_scope_matrix.py tests/unit/api_contract/test_field_contract.py
→ 175 passed
```

宽口径受影响面（含既有套件）：438 passed（`-k "not plan_workflow_orchestration"`，
该项为 master 既有红灯，见下）；spatial_semantics/terrain/measurement 265 passed；
overlay/temporal/behavioral 176+35 passed；data_quality/repair/project API 139+52 passed。

前端（本线相关）：readiness panel 6、API client 2、sidebar data-sources 16、
i18n key-completeness 10 —— 全绿。全量 vitest：51 failed / 6664 passed，
失败文件全部未触碰且 clean master 逐文件复现（map-panel 20=20；同批 6=6）。

**基线既有红灯（clean origin/master 复现，非本线引入，详见 planning/TESTS.md）**：
platform capability plan_workflow_orchestration、j28 typecheck、生成物 stale、
debt ratchet god_modules、pypdf lock 漂移、descriptor coverage 143、
print_layout import boundary、coordinate_operations 3 项、eslint 1 项、
vitest 51 项。

## 文档与生成物

- ADR-0315（watermark 314→315）；DATA_READINESS_CONTRACT §8-10；
  dataset-readiness-diagnostic-matrix；zh/en `dataReadiness` namespace。
- 生成物按仓内脚本刷新：OpenAPI 快照（additive path/字段）、
  endpoint-scope-matrix（+11 行，只读 POST 覆写 gis:read）。

## 性能

- 就绪投影 metadata-only：10 次平均 <250ms（测试锁定）；
- 有界抽样：3 refs（含 1k 特征）单次 <10s；抽样上限 4 refs（单趟 ≤50k 行步长采样）。

## 独立审查

- **R1**（独立只读 reviewer，未参与实现）：P0 无；P1×3（工具 refs 被透明解引用；
  出版披露算完即弃；roles stale 时仍可 ready）、P2×4、P3 若干 → NEEDS FIXES。
- **修复**（commit c087f94c0）：P1 三条全部修复并有回归（ref_cursor 声明 +
  in/foreign-ref dispatch；series manifest/QA + vector-pdf 响应/sidecar；
  角色状态参与收敛 + UI 角色区）；P2 四条（显式 ref 截断、角色作用域、
  RFC 7946 倒置 bbox、ft/ft_us buffer 端到端 + 测地 oracle）；P3 批量。
- **R2**（第二次独立复核）：R1 的 3 个 P1 与 P2 修复全部 VERIFIED-FIXED；
  发现 1 项 P2（角色证据 >16 refs 未优先读取）+ P3 若干，已在 e2bba8274
  修复并补回归（含 series PDF 落盘 checksum 既有缺陷，立即修复因它阻断
  就绪 manifest 落地路径）。R2 终审又发现缓存校验和格式不一致（P2），已按
  R2 处方一行修复并补端到端缓存复用测试（6ea0f1385）。完整记录见
  planning/REVIEW.md。

## 与其他开放 PR 的集成注意

- #2316 共享 `app/main.py` 路由注册与 `frontend/lib/i18n/messages.ts` namespace
  注册（均为 append；合并后跑一次 typecheck/i18n key-completeness）。
- #2317/#2318 共享生成物 `tests/quality/snapshots/openapi.json`、
  `docs/dev/endpoint-scope-matrix.csv`、`docs/integration/ownership.json`
  （adr_watermark）—— 合并后按仓内脚本重生成并取 watermark 最大值。
- #2314（属性表）无文件交集。

## 风险 / 未完成

- 基线既有红灯（非本线引入，clean origin/master 复现并记录于
  planning/TESTS.md）：platform capability `plan_workflow_orchestration`、
  j28 typecheck、16 项生成物 stale、debt ratchet god_modules、pypdf lock 漂移、
  descriptor coverage 143、print_layout import boundary。
- 本线未修上述既有红灯（避免跨线大规模重生成/越权）。

CI: not_waited
