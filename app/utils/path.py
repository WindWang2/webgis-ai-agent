import os
from pathlib import Path
from typing import Optional


def _configured_data_dir() -> str:
    """Resolve the sandbox root from settings.DATA_DIR (never a bare ./data default)."""
    from app.core.config import settings

    return str(getattr(settings, "DATA_DIR", "") or "").strip() or "./data"


def _is_under(resolved: Path, root: Path) -> bool:
    """True if ``resolved`` is ``root`` or a descendant (both should already be absolute)."""
    try:
        return resolved == root or resolved.is_relative_to(root)
    except (ValueError, OSError):
        return False


def validate_data_path(path: str, data_dir: Optional[str] = None) -> str:
    """
    验证并规范化用户传入的文件路径，防止目录遍历 + 符号链接逃逸攻击。

    使用 os.path.realpath 解析所有符号链接后再比对基础目录 —— 即使攻击者
    在 data_dir 内放置了指向 /etc 的 symlink，校验也会失败。

    默认根是 ``settings.DATA_DIR``（先解析为绝对路径，再以
    ``Path.is_relative_to`` 判定），而不是字面 ``./data``。生产镜像的
    WORKDIR 是 ``/app/backend``、``DATA_DIR=/app/data``；若默认仍是
    ``./data``，沙箱会落到 ``/app/backend/data``，与真实数据目录不一致。

    审计 S36：之前使用 os.path.abspath（不解析符号链接），威胁模型假设
    "data/tmp 由部署方控制，用户无法在其中创建 symlink"。但实际多入口
    （skill upload、shapefile zip 解压、NDVI 输出路径）都允许用户间接写入
    data_dir，symlink 逃逸成为可达路径。改用 realpath 关闭该路径。

    Args:
        path: 用户传入的路径（可为相对路径或绝对路径）
        data_dir: 允许的基础目录；缺省时使用 settings.DATA_DIR

    Returns:
        规范化的绝对路径（已解析所有符号链接）

    Raises:
        ValueError: 路径非法或超出允许范围
    """
    if not data_dir:
        data_dir = _configured_data_dir()

    # 用 realpath 解析所有符号链接（abspath 仅做字符串规范化）
    data_dir_real = os.path.realpath(data_dir)
    data_root = Path(data_dir_real)

    if os.path.isabs(path):
        resolved = os.path.realpath(path)
    else:
        resolved = os.path.realpath(os.path.join(data_dir_real, path))

    resolved_path = Path(resolved)

    if _is_under(resolved_path, data_root):
        return resolved

    # 允许 data_dir 的同级 ./tmp 作为临时工作区（同样 realpath 化以避免符号链接绕过）
    tmp_dir = os.path.realpath(os.path.join(os.path.dirname(data_dir_real), "tmp"))
    if _is_under(resolved_path, Path(tmp_dir)):
        return resolved

    raise ValueError(f"非法路径: '{path}' 超出允许目录范围 ({data_dir_real})")
