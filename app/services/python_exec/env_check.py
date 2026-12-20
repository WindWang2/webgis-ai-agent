"""环境声明单元格的可用性检查（ADR-0354 WP4）——只检查不安装。

声明单元格（前端 kind='env'）声明本工作簿需要的第三方包与版本范围
（pip 风格行：``pandas>=2.0`` / ``scipy~=1.11``）。运行前做可用性检查：

- **只检查**：``importlib.metadata.version``（标准库）读已安装发行版的
  版本元数据，配合 ``packaging``（已在 requirements.lock）做版本比较；
  绝不安装 / 升级 / 联网；
- **检查位置在服务进程**：沙箱由服务进程以同一解释器前缀 spawn
  （``_sandbox_entry``），服务进程的元数据检查与沙箱可用性等价；
- **声明不进沙箱**：声明文本只被 Requirement 解析（纯数据），永不作为
  代码执行；
- 检查结果为结构化清单（缺失 / 版本不符），由 ``runs`` 层以
  ``PYTHON_ENV_UNSATISFIED`` 拒绝运行后续代码单元格。
"""
from __future__ import annotations

import importlib.metadata
import re
from dataclasses import dataclass, field
from typing import Optional

MAX_REQUIREMENT_LINES = 16
MAX_REQUIREMENT_LENGTH = 256


class EnvDeclarationError(ValueError):
    """声明行非法（pip Requirement 语法不通过；typed 上抛为 400 面）。"""

    def __init__(self, line: str, message: str) -> None:
        super().__init__(f"invalid env declaration {line!r}: {message}")
        self.line = line
        self.message = message


@dataclass(frozen=True)
class ParsedRequirement:
    """一条解析后的声明（名 + 规格串；规格空 = 任意版本）。"""

    name: str
    specifier: str


@dataclass(frozen=True)
class EnvCheckItem:
    """一条未满足的声明（结构化披露面）。"""

    name: str
    declared: str
    reason: str  # missing | version_mismatch
    installed: Optional[str] = None

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "declared": self.declared,
            "reason": self.reason,
            "installed": self.installed,
        }


@dataclass(frozen=True)
class EnvCheckResult:
    """环境声明检查结果（ok=True 时 missing 为空）。"""

    ok: bool
    missing: list[EnvCheckItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {"ok": self.ok, "missing": [item.to_dict() for item in self.missing]}


#: 与 pip 的 ``install_req_from_line`` 同一规则：行首或空白后的 ``#`` 起为注释。
_INLINE_COMMENT_RE = re.compile(r"(^|\s+)#.*$")


def _requirement_text(line: str) -> str:
    """声明行的有效文本：剥离行尾注释并去除首尾空白（pip 语义）。

    ``pandas>=2.0  # 生产环境用`` 是 pip 合法写法；``packaging`` 本身不剥
    注释，直接解析会误报非法。
    """
    return _INLINE_COMMENT_RE.sub("", line).strip()


def parse_requirement_line(line: str) -> Optional[ParsedRequirement]:
    """解析一条声明行（空行 / 纯注释返回 None；非法抛 EnvDeclarationError）。

    用 ``packaging.requirements.Requirement``（与 pip 同一解析器，无求值
    语义）：只取 name + specifier，忽略 extras；环境 marker 按当前解释器
    默认环境求值，不适用 → 整行视为无约束（诚实降级，不误判 missing）；
    URL 直链（``pkg @ https://…``）无法只读核实 → typed 拒绝。
    """
    text = _requirement_text(line)
    if not text or text.startswith("#"):
        return None
    try:
        from packaging.requirements import Requirement

        req = Requirement(text)
    except Exception as exc:  # noqa: BLE001 — packaging 的 InvalidRequirement 及导入面
        raise EnvDeclarationError(text, str(exc)) from exc
    if req.url is not None:
        raise EnvDeclarationError(
            text,
            "direct URL references cannot be verified read-only; declare an "
            "index-installed distribution instead",
        )
    if req.marker is not None and not req.marker.evaluate():
        return None  # marker 在当前解释器上不适用 —— 该声明对本运行无约束
    return ParsedRequirement(name=req.name, specifier=str(req.specifier))


def parse_requirements(lines: list[str]) -> list[ParsedRequirement]:
    """解析声明行列表（上限 ``MAX_REQUIREMENT_LINES``；重名后者覆盖前者）。"""
    if len(lines) > MAX_REQUIREMENT_LINES:
        raise EnvDeclarationError(
            f"<{len(lines)} lines>",
            f"too many declarations (max {MAX_REQUIREMENT_LINES})",
        )
    parsed: dict[str, ParsedRequirement] = {}
    for line in lines:
        stripped = _requirement_text(line)
        # review P1：静默截断会把合法长声明悄悄变成另一个约束（如
        # ``pkg>=1.13`` → ``pkg>=1.1``）—— 超长行 typed 拒绝（400 面），
        # 绝不改写作者的声明。
        if len(stripped) > MAX_REQUIREMENT_LENGTH:
            raise EnvDeclarationError(
                f"{stripped[:64]}…",
                f"declaration line too long (max {MAX_REQUIREMENT_LENGTH} chars)",
            )
        item = parse_requirement_line(stripped)
        if item is not None:
            parsed[item.name.lower()] = item
    return list(parsed.values())


def check_requirements(specs: list[ParsedRequirement]) -> EnvCheckResult:
    """对解析后的声明做只读可用性检查（不安装、不联网）。

    缺失 = ``importlib.metadata`` 无该发行版；版本不符 = 已安装版本不在
    声明的 SpecifierSet 内。发行版名按声明原文（pip 语义）；导入名与
    发行版名不一致（如 opencv-python / cv2）时按发行版名检查 —— 声明
    口径即安装口径。
    """
    missing: list[EnvCheckItem] = []
    for spec in specs:
        declared = f"{spec.name}{spec.specifier}" if spec.specifier else spec.name
        try:
            installed = importlib.metadata.version(spec.name)
        except importlib.metadata.PackageNotFoundError:
            missing.append(EnvCheckItem(
                name=spec.name, declared=declared, reason="missing", installed=None,
            ))
            continue
        if spec.specifier:
            from packaging.specifiers import SpecifierSet

            if not SpecifierSet(spec.specifier).contains(installed, prereleases=True):
                missing.append(EnvCheckItem(
                    name=spec.name, declared=declared,
                    reason="version_mismatch", installed=installed,
                ))
    return EnvCheckResult(ok=not missing, missing=missing)


def check_declaration_lines(lines: list[str]) -> tuple[list[ParsedRequirement], Optional[EnvCheckResult]]:
    """便捷入口：解析 + 检查；解析失败抛 EnvDeclarationError（调用方翻译 400）。

    返回 ``(parsed, result)``；``result is None`` 表示声明为空（无约束，
    放行）。
    """
    parsed = parse_requirements(lines)
    if not parsed:
        return [], None
    return parsed, check_requirements(parsed)
