"""批次生产域契约（Batch Production Schema v1）。

「有界参数批次父层」的第一层：用户在同一任务里对一个**已发布模型**提交
有限的多区域/多时段/多参数实例清单。本 schema 只描述**请求与展开语义**，
不携带任何执行态 —— child 实例状态/产物的事实源仍是 workflow_runtime
实例行与既有 durable job（见 services/batch_production）。

边界纪律（与 model_authoring_schema 同门）：
- 本文件无 I/O、无 DB、无 LLM —— 纯 pydantic 契约 + 纯展开函数；
- 拒绝任意 SQL/脚本/路径/凭证字段（extra="forbid" + 标量值域）；
- 组合数**先算后展开**：笛卡尔积超上限在生成巨大列表前 typed 拒绝；
- plan 指纹 = 规范化请求 + 包身份的 sha256（32 hex），驱动提交幂等。
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: 展开模式：cartesian（维度笛卡尔积）| zip（按位配对，取最短轴）。
BATCH_EXPAND_MODES = ("cartesian", "zip")

#: 失败策略：continue_independent（默认；单 child 失败不影响其余）|
#: stop_on_fatal（fatal 类失败即停止排新 child，在跑自然收尾）。
BATCH_FAILURE_POLICIES = ("continue_independent", "stop_on_fatal")

#: 交互默认实例上限（预览全量明细的界；超过走 counts-only 摘要）。
PREVIEW_DETAIL_LIMIT = 20

#: 请求级实例上限（schema 静态；服务级 planner 默认同值且不可超此上限
#: —— 抬升需要改本常量并走评审，不存在隐式 env 旁路）。
MAX_BATCH_CHILDREN = 100
MAX_CHILDREN_HARD = 200

#: 轴数量上限（对齐 ModelDocument 变量 max_items=4 的量级）。
MAX_BATCH_AXES = 4

#: 单轴取值上限；笛卡尔积总量仍受 MAX_BATCH_CHILDREN 约束。
MAX_AXIS_VALUES = 100

#: 每 child 参数键上限（与模型 param 声明 ≤16 同量级）。
_MAX_PARAM_KEYS = 16

#: 每 child 输入绑定上限（= MAX_BINDINGS_PER_CALL，bindings.py:24）。
_MAX_BINDINGS = 16

#: 每 child 标签键上限（region/period 等汇总维度标注）。
_MAX_LABEL_KEYS = 8

#: 轴名词法（稳定标识；与 model slug 同风格）。
_AXIS_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
#: child key 词法：显式 key 走 slug；展开 key 由 `axis=value__…` 规范拼接，
#: 值片段经 _key_token 折叠，故 "="/"__"/"."/"-" 皆合法。
_KEY_RE = re.compile(r"[a-z][a-z0-9_=_.-]{0,79}")

#: 汇总字段声明上限（每个 child 最多提取 4 个度量）。
_MAX_SUMMARY_FIELDS = 4


class BatchExpansionError(Exception):
    """展开语义 typed 错误（code 稳定；REST/工具面直接映射）。"""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _bounded_scalar(value: Any, *, where: str) -> Any:
    """标量或 ≤8 元素标量列表；字符串 ≤256 —— 参数不是数据载体。"""
    if value is None or isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        if len(value) > 256:
            raise ValueError(f"{where}: string value exceeds 256 chars")
        return value
    if isinstance(value, list):
        if len(value) > 8:
            raise ValueError(f"{where}: list value exceeds 8 items")
        if any(not isinstance(x, (str, int, float, bool)) for x in value):
            raise ValueError(f"{where}: list value must be scalars")
        return value
    raise ValueError(f"{where}: value must be scalar or short scalar list")


class BatchChildSpec(BaseModel):
    """显式单 child：参数值 + 输入绑定 + 汇总维度标签。

    ``param_values`` 键必须是模型已声明参数（存在性由 planner 对
    ModelDocument 校验；本层只做形状与有界）。
    """

    model_config = ConfigDict(extra="forbid")

    key: str = Field(..., description="稳定 child 标识（batch 内唯一）")
    param_values: Dict[str, Any] = Field(default_factory=dict)
    input_bindings: Dict[str, str] = Field(default_factory=dict)
    labels: Dict[str, str] = Field(default_factory=dict)

    @field_validator("key")
    @classmethod
    def _key_lexical(cls, v: str) -> str:
        if not _KEY_RE.fullmatch(v or ""):
            raise ValueError(
                "key must match [a-z][a-z0-9_=_.-]{0,79} (slug or "
                "axis=value__… expansion form)")
        return v

    @field_validator("param_values")
    @classmethod
    def _params_bounded(cls, v: Dict[str, Any]) -> Dict[str, Any]:
        if len(v) > _MAX_PARAM_KEYS:
            raise ValueError(f"param_values exceeds {_MAX_PARAM_KEYS} keys")
        for k, val in v.items():
            _bounded_scalar(val, where=f"param {k!r}")
        return v

    @field_validator("input_bindings")
    @classmethod
    def _bindings_bounded(cls, v: Dict[str, str]) -> Dict[str, str]:
        if len(v) > _MAX_BINDINGS:
            raise ValueError(f"input_bindings exceeds {_MAX_BINDINGS} refs")
        for node, ref in v.items():
            if not str(ref or "").strip():
                raise ValueError(f"binding for {node!r} is empty")
            if len(str(ref)) > 96:
                raise ValueError(
                    f"binding ref for {node!r} exceeds 96 chars")
        return v

    @field_validator("labels")
    @classmethod
    def _labels_bounded(cls, v: Dict[str, str]) -> Dict[str, str]:
        if len(v) > _MAX_LABEL_KEYS:
            raise ValueError(f"labels exceeds {_MAX_LABEL_KEYS} keys")
        for k, val in v.items():
            if len(str(val)) > 96:
                raise ValueError(f"label {k!r} value exceeds 96 chars")
        return v


class BatchAxis(BaseModel):
    """参数轴：一个已声明参数名 + 有界标量取值序列。"""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., description="模型已声明的参数名（轴维度）")
    values: List[Any] = Field(...)

    @field_validator("name")
    @classmethod
    def _name_lexical(cls, v: str) -> str:
        if not _AXIS_NAME_RE.fullmatch(v or ""):
            raise ValueError("axis name must match [a-z][a-z0-9_]{0,31}")
        return v

    @field_validator("values")
    @classmethod
    def _values_bounded(cls, v: List[Any]) -> List[Any]:
        if not v:
            raise ValueError("axis needs at least one value")
        if len(v) > MAX_AXIS_VALUES:
            raise ValueError(f"axis values exceed {MAX_AXIS_VALUES}")
        return [_bounded_scalar(x, where="axis value") for x in v]


class BatchSummaryField(BaseModel):
    """汇总度量声明：从 child 输出 payload 有界提取的列。

    未声明 = 不提取度量（批次仍返回状态/refs 汇总）；声明后所有 child
    必须同模型同字段才可聚合比较，否则 not_comparable。
    """

    model_config = ConfigDict(extra="forbid")

    node_id: str = Field(..., max_length=64)
    field: str = Field(..., min_length=1, max_length=64)
    unit: str = Field("", max_length=24)


class BatchRunRequest(BaseModel):
    """有界批次请求（REST/工具共用合同）。

    ``children``（显式清单）与 ``axes``（维度展开）互斥；两者都空 = typed
    拒绝。``version`` 缺省 = 最新已发布版；显式给出即版本 pin。
    """

    model_config = ConfigDict(extra="forbid")

    model_slug: str = Field(..., min_length=1, max_length=64)
    project_id: str = Field(..., min_length=1, max_length=255)
    source_session_id: str = Field(..., min_length=1, max_length=255,
                                   description="输入 ref 的来源会话（只读复制源）")
    version: str = Field("", max_length=16,
                         description="显式发布版本 pin；空 = latest published")
    children: Optional[List[BatchChildSpec]] = None
    axes: Optional[List[BatchAxis]] = None
    input_bindings: Dict[str, str] = Field(
        default_factory=dict,
        description="共享输入绑定（{node: ref}）——axes 展开的每个 child "
                    "继承；显式 children 的自身绑定优先")
    expand_mode: Literal["cartesian", "zip"] = "cartesian"
    failure_policy: Literal["continue_independent", "stop_on_fatal"] = (
        "continue_independent")
    max_concurrency: int = Field(2, ge=1, le=8)
    deadline_per_child_s: int = Field(300, ge=1, le=300)
    summary_fields: List[BatchSummaryField] = Field(default_factory=list)
    region_disjoint: bool = Field(
        False, description="声明 child 区域互斥才允许跨 child 求和")
    display_name: str = Field("", max_length=120)
    # F358：预览确认绑定（confirm A execute A）。两者都是「用户确认过的那一份
    # 计划」的证据，**不参与** plan 指纹本身（指纹描述计划，绑定描述确认）；
    # 非空时 submit 重算后逐一比对，不一致 typed 拒绝（HTTP 409）要求重新预览。
    plan_fingerprint: str = Field(
        "", max_length=64,
        description="预览确认绑定：plan 响应的 fingerprint；非空时 submit 重算"
                    "指纹不一致即拒绝（不携带 = 直接提交语义，沿用旧行为）")
    package_version: str = Field(
        "", max_length=16,
        description="预览确认绑定：plan 解析出的 package.version；非空时 submit"
                    "重解析版本不一致即拒绝")

    @field_validator("children")
    @classmethod
    def _children_bounded(cls, v: Optional[List[BatchChildSpec]]
                          ) -> Optional[List[BatchChildSpec]]:
        if v is None:
            return v
        if len(v) > MAX_BATCH_CHILDREN:
            raise ValueError(
                f"children exceed {MAX_BATCH_CHILDREN} instances "
                f"(hard cap {MAX_CHILDREN_HARD}; narrow axes or split batches)")
        return v

    @field_validator("axes")
    @classmethod
    def _axes_bounded(cls, v: Optional[List[BatchAxis]]
                      ) -> Optional[List[BatchAxis]]:
        if v is None:
            return v
        if len(v) > MAX_BATCH_AXES:
            raise ValueError(f"axes exceed {MAX_BATCH_AXES} dimensions")
        names = [a.name for a in v]
        if len(set(names)) != len(names):
            raise ValueError("duplicate axis names")
        return v

    @field_validator("input_bindings")
    @classmethod
    def _base_bindings_bounded(cls, v: Dict[str, str]) -> Dict[str, str]:
        if len(v) > _MAX_BINDINGS:
            raise ValueError(f"input_bindings exceeds {_MAX_BINDINGS} refs")
        for node, ref in v.items():
            if not str(ref or "").strip():
                raise ValueError(f"binding for {node!r} is empty")
            if len(str(ref)) > 96:
                raise ValueError(f"binding ref for {node!r} exceeds 96 chars")
        return v

    @field_validator("summary_fields")
    @classmethod
    def _summary_bounded(cls, v: List[BatchSummaryField]) -> List[BatchSummaryField]:
        if len(v) > _MAX_SUMMARY_FIELDS:
            raise ValueError(f"summary_fields exceed {_MAX_SUMMARY_FIELDS}")
        return v

    @model_validator(mode="after")
    def _children_xor_axes(self) -> "BatchRunRequest":
        has_children = bool(self.children)
        has_axes = bool(self.axes)
        if has_children == has_axes:
            raise ValueError(
                "exactly one of children / axes must be provided")
        return self


def expand_children(
    request: BatchRunRequest, *, max_children: int = MAX_BATCH_CHILDREN,
) -> List[BatchChildSpec]:
    """按请求语义展开为显式 child 清单（纯函数；组合数先算后展开）。

    - 显式 ``children``：直通（含重复 key 检测）；
    - ``axes`` + cartesian：先算积，超 ``max_children`` typed 拒绝；
    - ``axes`` + zip：按位配对，取最短轴；
    - child key：cartesian/zip 用 ``axis=value__axis=value`` 规范拼接
      （稳定可复现；同参数同名 = 同 key = 同指纹）。
    """
    if request.children is not None:
        keys = [c.key for c in request.children]
        dup = {k for k in keys if keys.count(k) > 1}
        if dup:
            raise BatchExpansionError(
                "DUPLICATE_CHILD_KEY", f"keys repeated: {sorted(dup)[:4]}")
        return list(request.children)

    axes = request.axes or []
    if not axes:
        raise BatchExpansionError("NO_CHILDREN", "request has no children/axes")
    total = 1
    for ax in axes:
        total *= len(ax.values)
    if request.expand_mode == "cartesian" and total > max_children:
        raise BatchExpansionError(
            "TOO_MANY_CHILDREN",
            f"cartesian product {total} exceeds cap {max_children}; "
            "narrow axes or split batches")
    count = total if request.expand_mode == "cartesian" \
        else min(len(ax.values) for ax in axes)

    out: List[BatchChildSpec] = []
    # 笛卡尔：混合进制分解的每轴步长（后续轴长度之积），预计算一次。
    radices = [len(ax.values) for ax in axes]
    for i in range(count):
        combo: Dict[str, Any] = {}
        labels: Dict[str, str] = {}
        key_parts: List[str] = []
        for ax_i, ax in enumerate(axes):
            if request.expand_mode == "zip":
                value = ax.values[i]
            else:
                steps = 1
                for later_len in radices[ax_i + 1:]:
                    steps *= later_len
                value = ax.values[(i // steps) % len(ax.values)]
            combo[ax.name] = value
            labels[ax.name] = str(value)[:96]
            key_parts.append(f"{ax.name}={_key_token(value)}")
        out.append(BatchChildSpec(
            key="__".join(key_parts),
            param_values=dict(combo),
            input_bindings=dict(request.input_bindings or {}),
            labels=labels))
    # 展开 key 也必须唯一（_key_token 折叠可能碰撞，如 "a 1" vs "a_1"）——
    # 碰撞 = typed 拒绝（同 key 会话碰撞 → supersede 假失败 + 分母失真），
    # 绝不静默合并 child。
    keys = [c.key for c in out]
    dup = {k for k in keys if keys.count(k) > 1}
    if dup:
        raise BatchExpansionError(
            "DUPLICATE_CHILD_KEY",
            f"axis value tokens collapse to duplicate keys: "
            f"{sorted(dup)[:4]}")
    return out


def _key_token(value: Any) -> str:
    """值 → key 片段（有界、确定；非词法字符折叠为 _）。"""
    text = str(value)
    token = re.sub(r"[^A-Za-z0-9_.-]+", "_", text)[:40].strip("_")
    return token or "v"


def batch_plan_fingerprint(
    request: BatchRunRequest, *, package_id: str, version: str,
    package_fingerprint: str,
) -> str:
    """计划指纹：规范化请求 + 包身份的 sha256（前 32 hex）。

    参与项：包（id/version/fingerprint）、child 清单（展开语义后）、
    失败策略、并发/期限、汇总声明、region_disjoint。**不**参与项：
    display_name、source_session_id（同计划换会话仍同一逻辑批次——
    会话只是输入 ref 的只读来源）。
    """
    children = [c.model_dump(mode="json") for c in expand_children(request)]
    payload = json.dumps(
        {
            "v": 1,
            "package_id": package_id,
            "version": version,
            "package_fingerprint": package_fingerprint,
            "children": children,
            "failure_policy": request.failure_policy,
            "max_concurrency": request.max_concurrency,
            "deadline_per_child_s": request.deadline_per_child_s,
            "summary_fields": [f.model_dump(mode="json")
                               for f in request.summary_fields],
            "region_disjoint": request.region_disjoint,
        },
        sort_keys=True, ensure_ascii=False, default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
