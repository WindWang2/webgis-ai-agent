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
    # 当前声明下限（dependabot 2026-11-30 由 7.1.1 提到 7.2.0）必须被放行；
    # 上一版 7.1.1 不再满足 —— 断言跟随 requirements 的真实下限。
    assert Version("7.2.0") in requirement.specifier
    assert Version("7.1.0") not in requirement.specifier
