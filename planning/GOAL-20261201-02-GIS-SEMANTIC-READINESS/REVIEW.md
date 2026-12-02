# REVIEW — GOAL-20261201-02 独立审查记录

## R1（独立 reviewer，未参与实现）

- 方式：独立只读审查 `git diff origin/master...HEAD`，聚焦单位数学、修复回执
  状态机、就绪投影诚实性、preflight 回归风险、并发/鉴权、兼容性、测试盲区、
  科学诚实性。
- Findings：（待 R1 返回后填写，P0/P1/P2/P3 + 修复记录）

## 主 Agent 自查（已修复）

| # | 级别 | 问题 | 修复 |
|---|---|---|---|
| S1 | P1 | `normalize_distance_params` float×float 双重舍入（ft_us 差 1 ulp） | 统一走 unit_authority Fraction 精确路径（commit 56b2403） |
| S2 | P1 | 显式 refs 请求时投影混入会话内其它 refs | 只投影被请求 refs（commit e386e10） |
| S3 | P1 | URN EPSG 归一丢 authority（urn:...:epsg::4326 → "4326"） | 剥离前缀后重建 `epsg:`（commit e386e10） |
| S4 | P2 | 文档声称「bounded ≤400 特征」，实际 profile 扫描上限 50k 行 | 措辞修正为单趟 ≤50k 行步长采样 + 值样本 ≤200/字段（commit 44d66f4） |
| S5 | P2 | publication readiness 只看 ref/ref_id，漏 url 重载的 ref: 载体 | 改用 mapspec_source.ref 权威提取 + 回归（commit 507998e） |
| S6 | P2 | preflight 分类字段同名产假单位缺口；OGC:CRS84 前缀误判；反经线伪 disjoint | 修复 + 测试（commits b8f8dc8/cc3ec7a） |
| S7 | P3 | advanced_spatial god-module 增长超 slack | 提取 `_spatial_semantics_helpers.py`（commit 77f97e2） |
| S8 | P3 | endpoint scope matrix 因新路由 stale | 生成器补域规则并重生成（commit fd461d1） |
| S9 | P3 | OpenAPI 快照 additive 变化需显式刷新 | API_SNAPSHOT_UPDATE=1 重生成（commit 935f80d） |

## R1 独立审查结论与修复（2026-12-02）

R1（独立只读 reviewer，未参与实现）结论：**P0 无；P1×3、P2×4、P3 若干 → NEEDS FIXES**。

### P1 修复

| # | Finding | 修复 |
|---|---|---|
| R1-P1-1 | `inspect_dataset_readiness.refs` 未声明 ref_cursor → registry 透明解引用 → 显式 refs 必失败 | `field_extras={"refs": {"ref_cursor": True}}` + maxItems + 函数体内 caps；新增 in-session/跨会话 dispatch 回归（6 passed） |
| R1-P1-2 | 出版就绪披露算完即弃（series 只读 pdf；manifest/响应无披露；直接导出路由未接线） | series：`evaluate_publication_readiness` 提升到循环（cached/produced 共享）→ artifact manifest `readiness_disclosure` + QA check/warning；`POST /export/vector-pdf` 计算并进响应/sidecar（getattr 兼容旧形状，response schema 加字段）；真实 series executor 测试断言 manifest QA 携带 readiness |
| R1-P1-3 | `verdict=ready` 可与 roles[].status=stale/partial 并存（dispatch gate 对 stale 是 BLOCK） | 收敛纳入角色状态：stale/partial/EVIDENCE_UNAVAILABLE → unknown；ambiguous/not_found/not_authorized → gaps；未知状态不 ready。UI 增加角色绑定区（状态可见）；决策表 + stale 集成回归 |

### P2 修复

- 显式 refs 模式不再把会话其它 ref 计为截断（`truncated_refs=0`）；`REFS_TRUNCATED` 仅在非 ready 时披露。
- 角色绑定作用域限定显式 refs（`session_role_binding(allowed_refs=...)`）——问 A 不得用 B 的证据。
- RFC 7946 倒置 bbox（west>east）→ `_bbox_overlap` 返回 None（不伪 disjoint）。
- ft/ft_us 端到端：`buffer_smart` 用 unit_authority 词表/换算；`BufferAnalysisArgs.unit` 接受 ft/ft_us；`SSC_DISTANCE_UNIT_INVALID` 文案同步；WP10 场景 3 测地 oracle 测试（1000 ft = 304.8 m ±1%）。

### P3 修复

- `parse_distance_expression` 单次舍入（走 convert_length）。
- 换算链 helper 先校验词表再走同单位短路（未知单位 fail-closed）。
- `terrain_ingest` 因子改由 unit_authority 派生 + `ft_us` 别名。
- `method_eligibility.LENGTH_UNITS` 补 ft_us/ft2/ft_us2/acre 等。
- remediation receipt：收敛用**全量** addressed 集（展示才截断 + `codes_truncated`）；`plan_id` 入回执；`descriptor_minted` 仅铸造成功、新增 `descriptor_stored`；无正向改进不再 partial（unresolved）。
- publication 默认披露形状统一（含空列表）；`evaluated` 仅当有 ref 源被对账。
- scope matrix 对只读 POST 覆写为 `gis:read` 并重生成。
- 分类/序数同名不产单位缺口的回归测试（含数值单位冲突对照）。

### 保留（P3，已披露为限制）

- 预览锚 `expected_content_digest` 目前由调用方从执行回执取证（`content_digest_before` 对外暴露）；仓库尚无独立"修复预览"端点产出规范锚——已按 fail-closed 校验并在文档说明。
- 出版 freshness 以记录面指纹 vs store 头为准；in-place ref 编辑（不改 descriptor）不在本判据覆盖内（已在契约文档注明）。
- task_scope 的 RFC 7946 倒置 bbox 仍 fail-closed unknown（未实现跨线范围判定），已披露。

## R2 独立复核结论（HEAD c087f94c0 代码 + 9847df8dd 文档）

R2 验证：R1 的 P1-1/P1-2/P1-3 与 P2（显式截断/倒置 bbox/ft buffer）**全部
VERIFIED-FIXED**；发现 1 项 P2 残留 + 若干 P3：

| # | 级别 | 问题 | 修复 |
|---|---|---|---|
| R2-1 | P2 | `session_role_binding(allowed_refs=...)` 未把请求 refs 置入 preferred → >16 refs 时目标 ref 不被读取 → 假 not_found → 假 gaps | `preferred = allowed_refs + 已允许 bound_refs`（去重保序）；>16 refs 回归 |
| R2-2 | P3 | `/export/vector-pdf` 就绪评估读会话语义 store，登录用户未做属主校验（低危探测面） | 评估前 `verify_session_owner`；失败按未评估跳过，不阻断导出 |
| R2-3 | P3 | task_scope 判据仍朴素比较倒置 bbox → 假 mismatch | 倒置 bbox → unverifiable 披露；回归 |
| R2-4 | P3 | 内部直调 refs>16 被静默丢弃并误标 not_in_session | `requested_refs[:max_refs]` + `truncated_refs` 披露 + REFS_TRUNCATED；回归 |
| R2-5 | P3 | `_bounded_manifest_readiness(None)` version="" | 缺省 `publication-readiness.v1` |
| R2-6 | P3 | 注释 typo GOPAL | GOAL |
| R2-7 | 既有缺陷（影响本特性落地路径） | `persist_mixed_export` 不回传 checksum → series PDF 成员落盘后必 RENDER_FAILED（master 既有） | artifact manifest 补 `sha256:` 校验和并回填记录；series 19 passed |

R2 后回归：**447 passed, 2 deselected**（宽口径）；前端相关 81 passed。
无 P0/P1 残留。

## R2 终审（增量 e2bba8274）与收尾

R2 终审：R2-1..R2-4 全部 VERIFIED，回归面 clean。发现 1 项 P2：出版链产物
checksum 写为 `sha256:<hex>`（manifest 口径），但 `_load_cache_entry` 只比对
裸 hex → PDF 成员缓存永久 miss（增量修复引入的格式不一致；旧格式记录同样
永不命中，属"既有的失效缓存"）。

- 修复：缓存复核接受两口径（裸 hex 与 `sha256:<hex>`），print_layout 链
  不受影响。
- 新增端到端测试：非 print_layout PDF 成员首次 `complete`（checksum 有前缀、
  QA 含 readiness），第二次 `cached_reused`（缓存真实复用）。
- 收尾回归：312 passed；ruff clean。
