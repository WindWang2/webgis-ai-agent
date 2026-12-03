# PLAN — GOAL-20261201-02 GIS 语义、量算与分析就绪 Harness

> 设计原则：不造第二坐标引擎/第二资格词表/平行 gate。所有新增 = 既有权威
> （dataset_semantics + spatial_semantics + coordinate_operations + measurement
> + data_quality）的**加深接线、证据分级诚实化、闭环回执**。

## 四个核心缺口（待 WP01 实证后细化）

1. **G1 三级证据分级**：preflight 全 metadata-only；抽样只在 spatial_semantics inspect（≤200）；真实几何核验（覆盖/边界接触/部分重叠）没有统一入口与诚实标注（approximate/unknown）。
2. **G2 修复→再验证闭环**：repair 产生新 artifact 但没有「同一 readiness 重新核验 → resolved 才标 resolved」的统一回执链（before/after、规则版本、repaired refs、stale 保留）。
3. **G3 量纲出入一贯**：result_semantics 只接了 4 个工具；工具输出单位/分母口径对更多工具族（面积、统计、归一化、时序比较）没有统一证据回执。
4. **G4 同口径双入口**：普通用户 UI 与 Agent 看到的 readiness 裁决不是同一份投影；UI 缺「为何不可比、哪个输入缺、修复影响」。

## 工作包映射

| WP | 内容 | 主要落点 | 状态 |
|---|---|---|---|
| WP01 | 权威调用图实证（6 工具链） | planning/CALLGRAPH.md | 进行中（2 子代理普查） |
| WP02 | 规范化语义事实 + 证据等级 | dataset_semantics（加性） | 待 WP01 |
| WP03 | 坐标/量纲/覆盖一致性 | spatial_semantics + measurement | 待 WP01 |
| WP04 | 分母/时间口径可比性 | preflight + role_binding | 待 WP01 |
| WP05 | 统一 preflight 三级接线 | dataset_semantics/preflight.py | 待 WP01 |
| WP06 | 修复→再验证回执 | 新 remediation receipt 编排（复用 repair/quality 服务） | G2 |
| WP07 | Agent typed receipts | 既有 inspect/repair 工具深化 | G4 |
| WP08 | 就绪工作台 UI | 新增轻量组件挂既有入口 | G4 |
| WP09 | lineage/缓存/失效 | dataset_semantics/store+provenance+reuse | 待 WP01 |
| WP10 | ≥8 真实数据 + 独立 oracle 场景 | tests/unit/...scenario | 贯穿 |
| WP11 | 契约/文档/性能/回归 | docs + tests | 收尾 |
| WP12 | 终验/独立 review/PR | REVIEW.md + PR | 收尾 |

## 验收锚点（WP12）

- ≥6 工具族消费同一就绪/量纲证据
- ≥3 数据形态 preflight→实际分析
- ≥2 修复→再验证链 + 1 条不可修复诚实拒绝链
- 1 条普通用户 + Agent 同口径旅程
- 科学 oracle（独立手算/pyproj 对照）、权限、revision、异常、兼容全过
- 不新增平行字段编辑器；不占 #2314 文件

## 测试命令基线

- `.venv/bin/python -m pytest tests/unit/gis_harness/test_qualification_measurement_guard.py tests/unit/test_measurement_semantics_v1.py -q` → **29 passed（base 绿）**
- 全量门禁：`scripts/ci-local.sh --fast`（终验）+ 本线相关 full lane
