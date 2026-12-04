"""依赖一致性守护（scripts/check_dependency_consistency.py）的回归测试。

钉 P1 2026-12-03 口径：requirements 每个需求必须被 lock 的 == 钉版满足，
缺钉版 / 版本冲突退出码 1 且报出包名。纯标准库 + tmp_path 样本 ——
不跑 pip、不联网、不对仓库真实 requirements/lock 断言（真实文件口径
见 planning/GOAL-20261203-P1-BASELINE-GATES/BASELINE.md）。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts import check_dependency_consistency as guard  # noqa: E402

CONSISTENT_REQ = """\
# Database & ORM（含行内注释与环境标记）
sqlalchemy>=2.0.25,<2.1
alembic>=1.13.0 ; python_version >= "3.12"
pandas>=2.2.2,<3.0
pydantic>=2.13.5

# 裸名需求（任意钉版都算满足）
geopandas
"""

CONSISTENT_LOCK = """\
# via uv pip compile
alembic==1.16.5
    # via sqlalchemy
geopandas==1.1.4
packaging==26.3
pandas==2.3.3
pydantic==2.13.5
sqlalchemy==2.0.44
"""

CONFLICT_REQ = """\\
sqlalchemy>=2.0.25,<2.1
pypdf>=7.2.0
pandas>=2.2.2,<3.0
"""

CONFLICT_LOCK = """\\
pandas==2.3.3
pypdf==7.0.1
sqlalchemy==2.0.44
"""


def _write(tmp_path: Path, name: str, content: str) -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


def test_consistent_sample_passes(tmp_path, capsys) -> None:
    req = _write(tmp_path, "requirements.txt", CONSISTENT_REQ)
    lock = _write(tmp_path, "requirements.lock", CONSISTENT_LOCK)
    assert guard.main([str(req), str(lock)]) == 0
    assert "一致" in capsys.readouterr().out


def test_conflict_sample_fails_and_names_package(tmp_path, capsys) -> None:
    """钉版不满足约束 → 退出码 1，输出含包名与两侧约束。"""
    req = _write(tmp_path, "requirements.txt", CONFLICT_REQ)
    lock = _write(tmp_path, "requirements.lock", CONFLICT_LOCK)
    assert guard.main([str(req), str(lock)]) == 1
    out = capsys.readouterr().out + capsys.readouterr().err
    assert "pypdf" in out
    assert ">=7.2.0" in out and "7.0.1" in out, "必须报出两侧约束"
    assert guard.main([str(req), str(lock)]) == 1


def test_missing_pin_fails(tmp_path, capsys) -> None:
    req = _write(tmp_path, "requirements.txt", "unique-pkg>=1.0\n")
    lock = _write(tmp_path, "requirements.lock", "other-pkg==1.0.0\n")
    assert guard.main([str(req), str(lock)]) == 1
    out = capsys.readouterr().out
    assert "unique-pkg" in out, "必须报出缺钉版的包名"
    assert ("无对应" in out) or ("missing" in out.lower())


def test_cli_subprocess_contract(tmp_path) -> None:
    """CI 调用形态（子进程 + 文件参数）：一致 0 / 冲突 1。"""
    ok_req = _write(tmp_path, "ok.txt", "pydantic>=2.13\n")
    ok_lock = _write(tmp_path, "ok.lock", "pydantic==2.13.5\n")
    rc = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "check_dependency_consistency.py"),
         str(ok_req), str(ok_lock)],
        capture_output=True, text=True, timeout=60,
    ).returncode
    assert rc == 0

    bad_req = _write(tmp_path, "bad.txt", "pydantic>=2.14\n")
    rc = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "check_dependency_consistency.py"),
         str(bad_req), str(ok_lock)],
        capture_output=True, text=True, timeout=60,
    ).returncode
    assert rc == 1


def test_version_comparator_edges() -> None:
    """release 后缀排序：postN > 正式 > rcN > devN；~= 兼容段。"""
    sat = guard._satisfies
    assert sat("1.4.1.post1", ">=1.4.1")
    assert sat("2.0.44", ">=2.0.25,<2.1")
    assert not sat("2.1.0", "<2.1")
    assert sat("7.2.0", ">=7.2.0")
    assert not sat("7.0.1", ">=7.2.0")
    assert sat("0.10.0", ">=0.9.1,<0.11")
    assert not sat("2.41.0rc1", ">=2.41.0")
    assert sat("3.0.0.post2", "~=3.0.0") or sat("3.0.1", "~=3.0.0")
    assert sat("9.2.0", ">=9.2.0")
