"""生成文件目录/交付投影包（GOAL-20261130-02）。

权威不变：artifact_registry / reports 表 / data-delivery receipt /
durable jobs / georef state / brief release 各自仍是唯一事实源；
本包只做目录投影、生命周期推导与下载资格裁剪。
"""
from app.services.generated_files.catalog import (
    CatalogPage,
    SessionCatalog,
    apply_filters,
    list_session_files,
    paginate,
)

__all__ = [
    "CatalogPage",
    "SessionCatalog",
    "apply_filters",
    "list_session_files",
    "paginate",
]
