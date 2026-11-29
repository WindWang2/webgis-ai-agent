"""Typed qualification failures for the temporal network layer.

沿用 ``app/lib/gis/scientific_errors.py`` 的纪律：科学性失败以稳定
``scientific_code`` + correction_hint 表达，全部 subclass ``ValueError``
以复用 ToolRegistry.dispatch 既有错误映射（不建第二套 dispatch）。

三类资格失败（缺一格就拒绝，绝不静默近似）：

- ``GTFS_SCHEMA_VIOLATION`` —— 时刻表数据不满足最小支持子集（缺表/
  缺列/重复 ID/停站顺序回退/空时间/超界时刻）；
- ``NON_FIFO_TRAVEL_TIME`` —— 分时道路成本违反 FIFO（早出发晚到），
  或分段斜率/覆盖非法；
- ``TIME_WINDOW_INVALID`` —— 通行/开放/需求窗口自身非法（边界倒置、
  重叠、速度越界）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from app.lib.gis.scientific_errors import ScientificError

GTFS_SCHEMA_VIOLATION = "GTFS_SCHEMA_VIOLATION"
NON_FIFO_TRAVEL_TIME = "NON_FIFO_TRAVEL_TIME"
TIME_WINDOW_INVALID = "TIME_WINDOW_INVALID"


class TemporalNetworkQualificationError(ScientificError):
    """时变网络数据资格失败的基类。"""

    scientific_code = "TEMPORAL_QUALIFICATION_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: Optional[str] = None,
        correction_hint: str = "",
        guidance: Optional[Sequence[str]] = None,
        ref: Optional[Dict[str, Any]] = None,
    ) -> None:
        if code is not None:
            # 每个具体子类的稳定码在类属性上；允许调用方补充上下文码前缀
            self.scientific_code = code
        super().__init__(
            message, correction_hint=correction_hint, guidance=guidance, ref=ref
        )


class GTFSSchemaViolation(TemporalNetworkQualificationError):
    """时刻表不满足最小支持子集（缺表/缺列/重复 ID/顺序/时刻非法）。"""

    scientific_code = GTFS_SCHEMA_VIOLATION


class NonFIFOTravelTime(TemporalNetworkQualificationError):
    """分时道路成本违反 FIFO 前提（早出发却晚到）或分段斜率非法。"""

    scientific_code = NON_FIFO_TRAVEL_TIME


class TimeWindowInvalid(TemporalNetworkQualificationError):
    """窗口自身非法：边界倒置、区间重叠、速度越界、覆盖缺失。"""

    scientific_code = TIME_WINDOW_INVALID
