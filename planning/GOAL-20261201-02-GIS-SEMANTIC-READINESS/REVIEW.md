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
