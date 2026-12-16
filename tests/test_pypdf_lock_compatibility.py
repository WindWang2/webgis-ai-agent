"""The PDF lock must satisfy both installation surfaces without lowering the floor."""
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]


def _pypdf_requirement(filename: str) -> Requirement:
    line = next(
        line.split("#", 1)[0].strip()
        for line in (ROOT / filename).read_text().splitlines()
        if line.startswith("pypdf")
    )
    return Requirement(line)


@pytest.mark.parametrize("filename", ["requirements.txt", "requirements-dev.txt"])
def test_pdf_lock_satisfies_declared_security_and_runtime_floor(filename):
    requirement = _pypdf_requirement(filename)
    locked = next(iter(_pypdf_requirement("requirements.lock").specifier)).version
    assert Version(locked) in requirement.specifier
    # 当前声明下限（dependabot #2450，2026-12-15 由 7.2.0 提到 7.3.1）必须被
    # 放行；上一版 7.3.0 不再满足 —— 断言跟随 requirements 的真实下限。
    # （7.3.0 的页码文本空白变化随下限提升进入支持窗口；requirements.txt
    # L142-144 的旧注释仍是「上界 <7.3」口径，与现行 >=7.3.1 矛盾，归依赖
    # 文件所有波次（P1）顺带修comment，本测试只钉声明面事实。）
    assert Version("7.3.1") in requirement.specifier
    assert Version("7.3.0") not in requirement.specifier
