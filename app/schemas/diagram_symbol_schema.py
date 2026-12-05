"""地理锚定统计图符 authoring HTTP 响应契约（GOAL-20261126-04）。

逐字段镜像 ``app.services.diagram_symbol_authoring`` 各回执的运行时形状
（status != "rejected" 的 200 形态；rejected 走 HTTPException 不占 200）。
所有模型 ``extra="allow"``：未知字段原样透传。

wire 披露（GOAL-20261205-P1 review P1-1）：inspect/plan 的字段序与 service
dict 插入序一致（字节不变）；apply 是多形态回执，经单一并集模型序列化后
(a) 缺席的 Optional 字段显式补 ``null``，(b) 键序按模型声明序（compact 段
提前）。语义内容零变化（值不变，仅 absent→null 与顺序），无 ETag/快照
字节消费者；``"key" in resp`` 型消费者改用 ``resp.get(key) is not None``。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class DiagramSymbolInspectResponse(BaseModel):
    """GET .../inspect 回执（资格事实，只读）。"""

    model_config = ConfigDict(extra="allow")

    status: str
    schema_version: str
    layer_id: str
    source: str = ""
    features_total: int = 0
    features_truncated: bool = False
    geometry_counts: Dict[str, Any] = Field(default_factory=dict)
    available_fields: List[str] = Field(default_factory=list)
    existing_block: Optional[Dict[str, Any]] = None
    has_existing_block: bool = False


class DiagramSymbolPlanResponse(BaseModel):
    """POST .../plan 回执（零突变计划：资格/布局/图例证据）。"""

    model_config = ConfigDict(extra="allow")

    status: str
    schema_version: str
    layer_id: str
    block: Dict[str, Any] = Field(default_factory=dict)
    plan: Dict[str, Any] = Field(default_factory=dict)


class DiagramSymbolApplyResponse(BaseModel):
    """POST .../apply 回执（preview/committed/error/superseded 多形态并集）。

    compact 公共段 = layer_id/block_fingerprint/evidence/legend；
    committed 另带 schema_version/operation_id/mapspec_revision；
    error/superseded 另带 error（及 error 时的 operation_id）。
    注意：各形态缺席的 Optional 字段挂模后显式补 null（见模块 docstring
    的 wire 披露）；读取方请用 ``is not None`` 判别而非键存在性。
    """

    model_config = ConfigDict(extra="allow")

    status: str
    schema_version: Optional[str] = None
    layer_id: str = ""
    block_fingerprint: Optional[str] = None
    evidence: Optional[Dict[str, Any]] = None
    legend: Optional[Dict[str, Any]] = None
    operation_id: Optional[str] = None
    mapspec_revision: Optional[int] = None
    error: Optional[str] = None
