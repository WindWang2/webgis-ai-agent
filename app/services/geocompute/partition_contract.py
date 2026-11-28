"""算子级分区资格契约（GOAL-20261128-05 WP1，ADR-0133 §4 的精确化）。

``PARTITIONABLE_CATEGORIES``（partitioning.py）只回答「类别是否在已接线
词表」——它不证明某个具体算子在给定 seam 语义下与全量执行等价。本模块是
**每算子**的可验证契约：算子 → PartitionClass + halo/secondary 预算要求
+ 有界理由。它不是第二 registry：geocompute 算子真值仍是
``ops.REGISTRY``（本模块只持有声明性元数据，键 = (category, operation)），
AlgorithmRegistry（app/lib/gis）是 harness 域算法目录、不参与执行派发，
二者都不被本模块复制或替代。

等价性论证（每类一段，merge 侧据此实现）：
- **ELEMENTWISE**：输出 = 对每个输入要素/像元独立求值的纯 map。把输入按
  owner 唯一切分后逐片求值、按分区序拼接 ≡ 全量执行（multiset 相等、
  顺序 = 分区序 ≡ 源序的分段拼接）。halo 非必需（halo>0 时的邻域副本
  输出在 merge 按 owner 裁除）。
- **NEIGHBORHOOD**：输出依赖有界邻域（核半径 r）。tile 在 core+halo
  （halo ≥ r）上计算、合并只写 core ≡ 全量（栅格 core 写回天然携带
  provenance；向量 NEIGHBORHOOD 需要素级 provenance 管道，当前未接线 ——
  保守拒绝）。当前 wired 算子无此类（双输入 raster_calculator 是逐像素
  ELEMENTWISE —— 对齐由 planner 硬门保证，见 ELEMENTWISE 行）。
- **GLOBAL_SECONDARY**：主输入逐要素，但第二输入（clip mask / overlay
  other）是全局参照 —— tile 必须**整域**拿到第二输入（对它做 halo 切片
  会用残缺 mask 切割跨界要素 ≠ 全量）。第二输入字节超预算 → 不可分区
  （广播成本与正确性都不可接受）。
- **GLOBAL**：全局 union / 跨网格 transform / 未知语义 —— 没有可证明的
  局部化，拒绝分区（或按显式策略退回单节点全量执行，证据留痕）。

fail-closed 红线：不在本表或语义含糊的算子一律 GLOBAL（绝不猜）。声明
分区但不满足契约 → typed ``PARTITION_UNSUPPORTED``（或 spec.fallback_full
显式允许时的全量回退 + ``partition_fallback_reason`` 证据）。

输出身份政策（oracle 口径）：pass-through 算子（filter/buffer 等）的
输出要素 id 原样保留，分区 ≡ 全量的**内容**（canonical multiset 精确
相等）—— 但不保证 FC **顺序**一致（合并序 = 分区序，非全量源序）；
**派生**算子（overlay 配对、clip 切片）的输出 ``id`` 由 geo_processor
按输出位置赋值 —— 是呈现层 artifact 不是数据身份。分区合并按分区序拼
接，id↔几何配对因此可与全量序不同（id multiset 相同）；等价契约 =
几何 + 属性 multiset 精确相等（科学论证：位置性 id 不承载语义，消费
者不应依赖派生输出的具体 id 值做跨 run 关联 —— 那需要显式稳定身份字
段，或依赖 FC 顺序做跨 run 对齐）。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

#: GLOBAL_SECONDARY 的第二输入整域广播字节预算（planning 期估计；超过即
#: 判不可分区 —— 广播既费带宽也把 fan-out 的内存下界抬高 N 倍）。
DEFAULT_SECONDARY_BUDGET_BYTES = 64 * 1024 * 1024

#: 缺省栅格对齐容差（transform 各分量相对误差；raster_calculator 双输入
#: 要求同网格，逐分量近似相等才允许同窗裁剪）。
RASTER_ALIGN_RTOL = 1e-9


class PartitionClass(str, Enum):
    """算子分区等价类（语义见模块 docstring）。"""

    ELEMENTWISE = "elementwise"
    NEIGHBORHOOD = "neighborhood"
    GLOBAL_SECONDARY = "global_secondary"
    GLOBAL = "global"


@dataclass(frozen=True)
class OperatorPartitionContract:
    """一个 (category, operation) 的分区契约（不可变；进 tile 指纹）。"""

    partition_class: PartitionClass
    #: NEIGHBORHOOD：halo 硬下界（raster 像素）。0 = 无要求。
    required_halo_px: int = 0
    #: GLOBAL_SECONDARY：第二输入整域广播的估计字节上界。
    secondary_budget_bytes: int = DEFAULT_SECONDARY_BUDGET_BYTES
    #: 语义版本（参与 tile 指纹 —— 契约演进即失效旧缓存，诚实）。
    contract_version: str = "1"
    #: 有界理由（拒绝/回退证据；≤200 字符）。
    rationale: str = ""


#: wired 算子契约表（键 = category.operation；operation 为空的类别按
#: operation 词表逐个裁决 —— 不存在「类别级默认可分区」）。
_CONTRACTS: dict[tuple[str, str], OperatorPartitionContract] = {
    # ---- filter：谓词逐要素（rows/features 双形状都逐行）→ 纯 map ----
    ("filter", "*"): OperatorPartitionContract(
        PartitionClass.ELEMENTWISE,
        rationale="predicate evaluates per feature; owner split is exact",
    ),
    # ---- vector_operation（ops._op_vector_operation wired: buffer|clip|dissolve|overlay）----
    ("vector_operation", "buffer"): OperatorPartitionContract(
        PartitionClass.ELEMENTWISE,
        rationale="per-geometry buffer with dissolve=False is a pure map",
    ),
    ("vector_operation", "clip"): OperatorPartitionContract(
        PartitionClass.GLOBAL_SECONDARY,
        rationale="clip needs the whole mask; halo-sliced mask truncates cuts",
    ),
    ("vector_operation", "overlay"): OperatorPartitionContract(
        PartitionClass.GLOBAL_SECONDARY,
        rationale="overlay needs the whole secondary FC; partial masks miss pairs",
    ),
    # dissolve / buffer(dissolve=True) / 未知 op：无表项 → GLOBAL（fail-closed）
    # ---- raster_window_operation（ops wired: raster_calculator|resample|windowed_band_index）----
    ("raster_window_operation", "windowed_band_index"): OperatorPartitionContract(
        PartitionClass.ELEMENTWISE,
        rationale="band math is per-pixel; any halo ≥ 0 exact via core write-back",
    ),
    # raster_calculator：单/双输入在 resolve 时区分（双输入要求 A/B 网格
    # 对齐 —— planner 硬门校验，worker 同窗裁剪 B）；resample 跨网格 →
    # GLOBAL；未知 → GLOBAL。
    ("raster_window_operation", "raster_calculator_single"): OperatorPartitionContract(
        PartitionClass.ELEMENTWISE,
        rationale="pointwise expression on one grid; core write-back exact",
    ),
    ("raster_window_operation", "raster_calculator_paired"): OperatorPartitionContract(
        PartitionClass.ELEMENTWISE,
        rationale="pixelwise on aligned grids; planner enforces A/B alignment",
    ),
}


class PartitionUnsupported(Exception):
    """分区请求未被契约证明（typed；执行器映射为 PARTITION_UNSUPPORTED）。"""

    def __init__(self, reason: str, *, details: Optional[dict[str, Any]] = None):
        self.reason = reason
        self.details = dict(details or {})
        super().__init__(reason)


def _vector_op(node: Any) -> str:
    return str(
        getattr(node, "operation", "") or (node.parameters or {}).get("op") or ""
    ).lower()


def _raster_op(node: Any) -> str:
    return str(
        getattr(node, "operation", "") or (node.parameters or {}).get("op") or ""
    ).lower()


def resolve_partition_contract(
    node: Any,
    *,
    has_secondary_raster: Optional[bool] = None,
) -> OperatorPartitionContract:
    """节点 → 算子分区契约（纯函数；不可证明 → GLOBAL，绝不猜）。

    ``has_secondary_raster``：raster_calculator 双输入判定（planning 期
    传入真实解析结果；None 时按 parameters.raster_path_b 是否声明保守
    判定 —— 声明了就按双输入契约裁决，宁可误拒不可误放）。
    """
    category = getattr(node, "category", None)
    cat = getattr(category, "value", str(category))
    if cat == "filter":
        return _CONTRACTS[("filter", "*")]
    if cat == "vector_operation":
        op = _vector_op(node)
        if op == "buffer" and bool((node.parameters or {}).get("dissolve", False)):
            return OperatorPartitionContract(
                PartitionClass.GLOBAL,
                rationale="buffer(dissolve=True) merges all geometries; "
                          "no provable local partition",
            )
        if op == "overlay":
            # A 线审查 F1（已复现）：how=union/symmetric_difference 的
            # geopandas 输出含**仅第二输入侧**的 one-sided 要素 —— 每个
            # owner tile 对整域第二输入求值都会生成它们 → 跨 tile 重复。
            # 只有输出可按主输入归属的 how 才可分区。
            how = str((node.parameters or {}).get("how", "intersection")).lower()
            if how in ("union", "symmetric_difference"):
                return OperatorPartitionContract(
                    PartitionClass.GLOBAL,
                    rationale=f"overlay how='{how}' emits secondary-only "
                              "one-sided features, duplicated per owner tile",
                )
        return _CONTRACTS.get(
            ("vector_operation", op),
            OperatorPartitionContract(
                PartitionClass.GLOBAL,
                rationale=f"vector_operation '{op or '?'}' has no partition proof",
            ),
        )
    if cat == "raster_window_operation":
        op = _raster_op(node)
        if op == "raster_calculator":
            if has_secondary_raster is None:
                has_secondary_raster = bool(
                    (node.parameters or {}).get("raster_path_b"))
            key = "raster_calculator_paired" if has_secondary_raster \
                else "raster_calculator_single"
            return _CONTRACTS[("raster_window_operation", key)]
        return _CONTRACTS.get(
            ("raster_window_operation", op),
            OperatorPartitionContract(
                PartitionClass.GLOBAL,
                rationale=f"raster_window_operation '{op or '?'}' has no "
                          "partition proof (cross-grid or unknown)",
            ),
        )
    return OperatorPartitionContract(
        PartitionClass.GLOBAL,
        rationale=f"category '{cat}' is outside the wired partition vocabulary",
    )


def require_provable_partition(
    node: Any,
    *,
    has_secondary_raster: Optional[bool] = None,
    secondary_bytes: Optional[int] = None,
) -> OperatorPartitionContract:
    """裁决分区资格：可证明 → 契约；不可证明 → PartitionUnsupported。

    - 类别词表第一道门（保持 partitioning.PARTITIONABLE_CATEGORIES 语义）；
    - GLOBAL 类 / 向量 NEIGHBORHOOD（provenance 管道未接线）→ 拒绝；
    - NEIGHBORHOOD：halo 硬下界校验（调用方传 spec）后仍返回契约 —— halo
      数值校验在 executor 侧做（它持有 PartitionSpec）；
    - GLOBAL_SECONDARY：``secondary_bytes`` 已知且超预算 → 拒绝。
    """
    from app.services.geocompute.partitioning import PARTITIONABLE_CATEGORIES

    category = getattr(node, "category", None)
    cat = getattr(category, "value", str(category))
    if cat not in PARTITIONABLE_CATEGORIES:
        raise PartitionUnsupported(
            f"partition declared on non-partitionable category '{cat}' "
            f"(wired: {', '.join(sorted(PARTITIONABLE_CATEGORIES))})",
            details={"node_id": getattr(node, "node_id", ""),
                     "category": cat, "reason": "PARTITION_UNSUPPORTED"},
        )
    contract = resolve_partition_contract(node, has_secondary_raster=has_secondary_raster)
    if contract.partition_class is PartitionClass.GLOBAL:
        raise PartitionUnsupported(
            f"operator has no provable partition semantics: "
            f"{contract.rationale}",
            details={"node_id": getattr(node, "node_id", ""),
                     "category": cat, "reason": "PARTITION_UNSUPPORTED"},
        )
    if contract.partition_class is PartitionClass.NEIGHBORHOOD and cat != "raster_window_operation":
        # 向量 NEIGHBORHOOD 需要素级 provenance 管道（未接线）→ 保守拒绝。
        raise PartitionUnsupported(
            "vector neighborhood partition requires per-feature provenance "
            "plumbing (not wired); refusing to guess",
            details={"node_id": getattr(node, "node_id", ""),
                     "category": cat, "reason": "PARTITION_UNSUPPORTED"},
        )
    if contract.partition_class is PartitionClass.GLOBAL_SECONDARY \
            and secondary_bytes is not None \
            and secondary_bytes > contract.secondary_budget_bytes:
        raise PartitionUnsupported(
            f"secondary input ~{secondary_bytes}B exceeds broadcast budget "
            f"{contract.secondary_budget_bytes}B",
            details={"node_id": getattr(node, "node_id", ""),
                     "category": cat, "reason": "PARTITION_SECONDARY_TOO_LARGE"},
        )
    return contract


def halo_requirement_met(contract: OperatorPartitionContract, spec: Any) -> bool:
    """NEIGHBORHOOD 的 halo 下界校验（raster_px 维）。"""
    if contract.partition_class is not PartitionClass.NEIGHBORHOOD:
        return True
    return int(getattr(spec, "halo_px", 0) or 0) >= contract.required_halo_px
