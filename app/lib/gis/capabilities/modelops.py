"""模型推理能力包（Harness V8 / ADR-0137，B-10 拆分）。

历史缺口：capability registry 的 ``image_segmentation`` 描述绑定 k-means
统计语义，而模型推理（GeoAI）只是 modelops 工具的 ToolRegistry 标签 ——
同名异义 + 模型功能对 planner 隐身。本包注册 ``model_*`` 词汇族：模型
推理能力的稳定锚点（Unified Capability Graph 的 model→capability
implements 边指向这里；capability_descriptors/tool_surface 的检索语料
同样受益）。统计法与学习法的裁决由此有了可区分的词汇。
"""
from __future__ import annotations

from typing import List

from app.lib.gis.capability_registry import CapabilityDescriptor

CAPABILITIES: List[CapabilityDescriptor] = [
# 12-12 P1 WP8：planned 工具面能力（声明见各 register；无算法链 producer → 治理面 legal/metadata 通道）。
    CapabilityDescriptor(
        id="modelops_governance", name="GeoAI 模型治理面", category="platform",
        domain="modelops",
        description=("modelops_list/inspect/compatibility/estimate/evaluate/compare/provenance/metrics/history/publish/cancel 十一工具声明：模型目录与描述符检视、资源估算、评估与空间泄漏审计、manifest 对比与出处、lineage 指标登记、图层发布与推理取消。"),
        status="planned",
        deterministic=False,
        version="1.0",
    ),
    CapabilityDescriptor(
        id="model_image_segmentation", name="模型影像分割", category="analysis",
        domain="raster",
        description=(
            "以深度学习模型对遥感影像做语义/可提示分割（GeoAI 推理路径，"
            "区别于 k-means 统计分割）：候选模型按 task_type/bands/分辨率"
            "兼容性筛选，输出类别/置信度栅格。"),
        input_artifact_types=["raster_surface"],
        output_artifact_types=["raster_surface"],
        preferred_execution="celery",
        deterministic=True,
        version="1.0",
        purpose_template="{subject} 影像模型分割",
    ),
    CapabilityDescriptor(
        id="model_object_detection", name="模型目标检测", category="analysis",
        domain="raster",
        description=(
            "深度学习目标检测（建筑物/车辆等）：tile 推理 + NMS 融合，"
            "输出检测框 GeoJSON（全局像素坐标 → 地理参考）。"),
        input_artifact_types=["raster_surface"],
        output_artifact_types=["polygon_feature_set"],
        preferred_execution="celery",
        deterministic=True,
        version="1.0",
        purpose_template="{subject} 目标检测",
    ),
    CapabilityDescriptor(
        id="model_instance_segmentation", name="模型实例分割", category="analysis",
        domain="raster",
        description=(
            "实例级分割：逐实例 id 栅格 + 可选矢量化 GeoJSON（多边形地理"
            "参考）。"),
        input_artifact_types=["raster_surface"],
        output_artifact_types=["raster_surface", "polygon_feature_set"],
        preferred_execution="celery",
        deterministic=True,
        version="1.0",
        purpose_template="{subject} 实例分割",
    ),
    CapabilityDescriptor(
        id="model_change_detection", name="模型变化检测", category="analysis",
        domain="raster",
        description=(
            "双时相（光学/光学、SAR/光学融合）模型变化检测：输出变化"
            "栅格/概率面。"),
        input_artifact_types=["raster_surface"],
        output_artifact_types=["raster_surface"],
        preferred_execution="celery",
        deterministic=True,
        version="1.0",
        purpose_template="{subject} 模型变化检测",
    ),
    CapabilityDescriptor(
        id="model_super_resolution", name="模型超分辨率", category="analysis",
        domain="raster",
        description="逐 chip 上采样重建（stride=chip 无重叠），输出放大栅格。",
        input_artifact_types=["raster_surface"],
        output_artifact_types=["raster_surface"],
        preferred_execution="celery",
        deterministic=True,
        version="1.0",
        purpose_template="{subject} 超分辨率重建",
    ),
    CapabilityDescriptor(
        id="model_temporal_forecast", name="模型时序预测", category="analysis",
        domain="temporal",
        description="时序栅格栈的模型化预测（波段=变量的预测栈输出）。",
        input_artifact_types=["raster_surface"],
        output_artifact_types=["raster_surface"],
        preferred_execution="celery",
        deterministic=True,
        version="1.0",
        purpose_template="{subject} 时序预测",
    ),
    CapabilityDescriptor(
        id="model_temporal_classification", name="模型时序分类", category="analysis",
        domain="temporal",
        description="逐时相类别概率（T,K）→ 时序类别序列。",
        input_artifact_types=["raster_surface"],
        output_artifact_types=["raster_surface"],
        preferred_execution="celery",
        deterministic=True,
        version="1.0",
        purpose_template="{subject} 时序分类",
    ),
    CapabilityDescriptor(
        id="model_embedding", name="模型特征嵌入", category="analysis",
        domain="raster",
        description="影像嵌入提取（相似性检索/下游统计的输入）。",
        input_artifact_types=["raster_surface"],
        output_artifact_types=["feature_collection"],
        preferred_execution="celery",
        deterministic=True,
        version="1.0",
        purpose_template="{subject} 特征嵌入",
    ),
    CapabilityDescriptor(
        # Platform 11 / ADR-0198：交互提示锚定的可提示分割（区别于整幅
        # 语义分割 model_image_segmentation——提示即目标选择语义）。
        id="model_promptable_segmentation", name="模型可提示分割", category="analysis",
        domain="raster",
        description=(
            "GeoAI 可提示分割：GeoPrompt artifact（点/框/折线/多边形/参考"
            "图层/mask sidecar/文本）→ 目标掩膜 GeoJSON/栅格 + 多候选质量"
            "分（best|index 裁决，候选可精化）；artifact 内容寻址、CRS"
            "身份与往返容差契约见 ADR-0198。"
        ),
        input_artifact_types=["raster_surface"],
        output_artifact_types=["raster_surface", "polygon_feature_set"],
        preferred_execution="celery",
        deterministic=True,
        version="1.0",
        purpose_template="{subject} 可提示分割",
    ),
]
