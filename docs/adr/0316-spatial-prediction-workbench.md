# ADR-0316：证据驱动的空间预测表面与不确定性工作台

日期：2026-12-02 · 状态：已实现

## 背景

ADR-0300 已提供公平的方法实验、共同空间分块 CV、预算与采纳回执，仓库也已具备
IDW、普通克里金、RBF、TIN、趋势面与回归克里金等算法。真实缺口在于采纳之后没有
一条权威、可复现的产品链：采纳回执不绑定源数据 revision、实际参数和目标格网，既有
插值工具输出 H3 矢量单元而非可下载、可读回验证的预测栅格。

## 决策

1. **复用方法实验，不另建评价器。** 预测计划从未采纳试验编译；源 ref/content SHA、
   值字段、实际试验参数、验证协议 digest、方法/工具版本、格网与预算全部进入计划指纹。
2. **复用数值内核与 CV。** IDW/OK/RBF/TIN/trend 调用既有 `geo_analysis` 实现；折分配与
   OOF 残差复用 `cv.py`。非有限预测从指标中排除并披露 `unpredicted_count`，绝不填 0。
3. **真实栅格物化。** 预测、uint8 有效域、OK 方差分别写为原子 tiled GeoTIFF，读回核验
   CRS/transform/形状/NoData/dtype，计算 SHA-256/字节/统计，并登记既有 session ref 与
   artifact ledger。只在完整验证后发布。
4. **不确定性诚实分级。** OK 方差单位为值字段单位的平方；IDW/RBF/TIN/trend 不产伪方差。
   OOF 残差是模型选择同一批样本上的空间 CV 证据，不冒充独立留出或保证覆盖率。
5. **durable job 与 MapSpec 复用。** 预测经现有 durable job/Celery 执行、取消、重试与
   任务中心状态；可选发布复用 `raster_authoring.commit_expression`，方差先提交、预测最后
   提交，失败时补偿已提交伴随层。共享色域可显式冻结。
6. **同格网比较。** 两个预测必须 CRS/transform/宽高/量纲一致，只在预测有效重叠区计算
   A-B 差值并物化差值栅格；方差层绝不作为预测值参与比较。
7. **UI 与 Agent 同链。** 普通用户扩展现有方法实验面板；Agent 新增
   `webgis_method_experiment_prediction_*` 工具。双方调用同一 `prediction_service`。

## 兼容与回滚

全部为加性字段/模块/工具/路由/UI。旧实验状态与旧 MapSpec 不改形状；新预测任务未提交时
不影响既有成果。回滚可移除新工具/路由与任务 include，已生成 GeoTIFF/ref 仍由既有生命
周期管理。`vendor/pi` 保持 `fb0fe8235`（v1.7.0）不变。

## 验证

- 五类真实实验→采纳→GeoTIFF 矩阵；真实 durable job→MapSpec→PNG 瓦片。
- 独立 IDW 手算、TIN 凸包 NoData、趋势外推、OK 非负方差、OOF 残差独立对照。
- 同格网 A-B、共享色域、跨 owner、stale source/plan、取消/worker 失败/提交补偿。
- 100/1000 点 × 128²/512²/1024² IDW 性能与 100 点 OK 小网格基准。
