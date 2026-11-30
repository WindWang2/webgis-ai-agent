"""spatial_query_views typed 错误面。

一律 typed（code + message + detail），路由/工具层映射 4xx 与
Exception-As-Thought 提示；绝不裸抛 500。code 是封闭词表：
- ``bad_definition``      定义结构非法（JSON/尺寸/未知字段/pydantic）
- ``bad_param``           参数声明/取值非法（未知/缺失/类型/范围）
- ``bad_spatial``         空间谓词非法（词表外/几何不合法/距离缺 CRS）
- ``unsupported``         明确不支持（诚实资格面，如非 FeatureCollection 源）
- ``not_found`` / ``stale`` / ``conflict``  视图寻址与 CAS（store 层）
- ``source_unavailable``  源 ref 不可用/被撤销（fail-closed）
- ``over_budget``         超出要素/字节预算
"""
from __future__ import annotations

from typing import Any, Dict, Optional


class QueryViewError(Exception):
    """查询视图域 typed 错误（code 封闭词表见模块 docstring）。"""

    def __init__(self, code: str, message: str, **detail: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def to_payload(self) -> Dict[str, Any]:
        return error_payload(self.code, self.message, **self.detail)


def error_payload(code: str, message: str, **detail: Any) -> Dict[str, Any]:
    """有界错误载荷（detail 截断到 16 键，防把异常对象塞进上下文）。"""
    bounded_detail = dict(list(detail.items())[:16])
    out: Dict[str, Any] = {"error": code, "message": message[:300]}
    out.update(bounded_detail)
    return out


def hint_for(code: str) -> Optional[str]:
    """引导性提示（Exception As Thought；code 词表外返回 None）。"""
    return {
        "bad_definition": "检查查询定义 JSON 的结构与字段名（支持 where 属性谓词与 spatial 空间谓词）",
        "bad_param": "参数名/类型/取值范围需与定义中的 params 声明一致",
        "bad_spatial": "空间谓词需合法 GeoJSON 几何；distance_within 必须给 distance_m 且 CRS 用 utm_auto",
        "unsupported": "该数据形态不支持查询视图（只支持会话 ref 的 FeatureCollection）",
        "source_unavailable": "源 ref 已不可用（被撤销/会话清理）；请重新授权数据后再刷新",
        "stale": "源数据已更新，请先 preview 差异并确认后再切换",
        "conflict": "视图 revision 已被他人修改，请重新读取后再提交",
        "over_budget": "结果超出预算上限，请收窄谓词或分批执行",
    }.get(code)
