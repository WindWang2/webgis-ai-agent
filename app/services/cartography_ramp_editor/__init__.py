"""色带与分级编辑器服务（ADR-0346）—— 分级计算 + 色带校验 + 样式模板。

纯计算/校验面（无 DB）：``classify`` 五种分级方法（自动四法复用
``app.lib.cartography.classify`` 权威实现，零口径漂移）；``ramps``
内置目录 + 自定义色带校验（可辨性告警不阻断）。模板持久化与编辑
端点见 ``app.api.routes.ramp_editor``。
"""
from app.services.cartography_ramp_editor.classify import (
    CLASSIFICATION_METHODS,
    MAX_CLASSES,
    MIN_CLASSES,
    ClassificationError,
    compute_classification,
)
from app.services.cartography_ramp_editor.ramps import (
    RampValidationError,
    catalog,
    resolve_class_colors,
    validate_ramp,
)

__all__ = [
    "CLASSIFICATION_METHODS",
    "MAX_CLASSES",
    "MIN_CLASSES",
    "ClassificationError",
    "RampValidationError",
    "catalog",
    "compute_classification",
    "resolve_class_colors",
    "validate_ramp",
]
