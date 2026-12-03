"""Workflow compiler（会话轨迹 → 草稿）API schemas（ADR-0317）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.payload_bounds import BoundedJson
from app.schemas.project_schema import WorkflowGraphSpec, WorkflowResponse


class WorkflowFromSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(..., max_length=255)
    turn_ids: Optional[List[str]] = Field(
        None, description="可选：只编译指定 turn 的成功调用（缺省全会话）")
    name: Optional[str] = Field(None, max_length=255)


class WorkflowUpdateRequest(BaseModel):
    """编辑器保存（PUT）。字段缺省 = 不修改；graph 变更由 service 发布新修订。"""
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = Field(None, max_length=16000)
    graph_spec: Optional[WorkflowGraphSpec] = None
    inputs_schema: Optional[BoundedJson] = None


class WorkflowCompileResponse(BaseModel):
    workflow: WorkflowResponse
    estimate: Dict[str, Any] = Field(default_factory=dict)
    warnings: List[Dict[str, str]] = Field(default_factory=list)
