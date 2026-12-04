# 空间预测表面与不确定性工作台

本工作台深化现有方法实验，不新建算法注册表、CV splitter、调度器或渲染器。

## 普通用户旅程

1. 在方法实验工作台选择“空间插值”，绑定点图层 ref 与数值字段。
2. 选择候选与折数，运行公平比较；查看 RMSE/MAE/偏差、逐折与未预测数量。
3. 明确采纳一个已完成试验。采纳只记录决定，不自动改图。
4. 在“预测栅格与不确定性”中输入目标 bbox、CRS、宽高与像元预算。
5. 编译预测计划，审阅源数据指纹、实际参数、验证协议与网格；可选共享色域。
6. 生成预测并上图。任务在现有 durable job 中执行，可取消；完成后自动回灌 MapSpec。
7. 查看预测、有效域、OK 方差与 OOF 残差 ref；可对另一个同格网预测计算 A-B 差值。

## 证据语义

- **预测栅格**：真实 tiled GeoTIFF，像元中心采样，CRS/transform/NoData/dtype 已读回核验。
- **有效域**：uint8，1=样本域内有效，0=NoData/域外；TIN 额外受凸包限制。
- **方差**：仅普通克里金等真实概率路径，单位为值字段单位的平方；stddev=`sqrt(variance)`。
- **残差**：与采纳实验相同的空间分块 OOF 预测残差，不是训练残差，也不是独立留出。
- **不可用**：IDW/RBF/TIN/trend 不输出伪方差；样本不足或 CV 失败时残差明确标记 unavailable。
- **比较**：A-B 只在相同 CRS/transform/宽高/量纲的预测有效重叠区计算。

## Agent 工具

- `webgis_method_experiment_prediction_plan`
- `webgis_method_experiment_prediction_execute`
- `webgis_method_experiment_prediction_status`
- `webgis_method_experiment_prediction_cancel`
- `webgis_method_experiment_prediction_compare`

`prediction_execute` 可直接接受 `experiment_id + trial_id + grid_json`，无需模型手工拼装计划。
所有工具经 `ToolDispatchService`，返回有界摘要与 ref，不向模型发送完整栅格。

## 限制

- 当前产品执行支持 IDW、普通克里金、RBF、TIN、趋势面；回归克里金保留既有算法与审计
  能力，但目标协变量同格网产品合同未接入本预测计划。
- 默认格网预算 1,000,000 像元，硬上限 10,000,000；超限返回 typed 原因，调用方需缩域/
  降分辨率或走后续 durable 分块扩展，不静默重采样。
- 复杂时空/协同克里金不因算法存在而自动声明支持。
