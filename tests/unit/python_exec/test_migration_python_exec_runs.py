"""0121_python_exec_runs 迁移登记与模型/迁移一致性（静态 AST 对齐）。

重量级 upgrade head 全链测试在 tests/test_deploy_migration_wiring.py
（DB Migration Gate）；本文件做轻量静态护栏。
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
MIGRATION = REPO / "migrations" / "versions" / "0121_python_exec_runs.py"
ALLOC = REPO / "migrations" / ".alloc.json"


def test_alloc_reservation_0121():
    data = json.loads(ALLOC.read_text(encoding="utf-8"))
    branch = "zcode/p3-python-execution-workbench-20261215-314a441f"
    assert branch in data["segments"] and "0121" in data["segments"][branch]
    reservation = data["reservations"]["0121"]
    assert reservation["revision"] == "0121_python_exec_runs"
    assert reservation["down_revision"] == "0120_yearbook_local_cartography"
    assert reservation["branch"] == branch


def test_migration_file_name_matches_revision():
    src = MIGRATION.read_text(encoding="utf-8")
    tree = ast.parse(src)
    revs = []
    downs = []
    for node in ast.walk(tree):
        target_name = None
        value = None
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) \
                and isinstance(node.value, ast.Constant):
            target_name, value = node.targets[0].id, node.value.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) \
                and isinstance(node.value, ast.Constant):
            target_name, value = node.target.id, node.value.value
        if target_name == "revision":
            revs.append(value)
        elif target_name == "down_revision":
            downs.append(value)
    assert revs == ["0121_python_exec_runs"]
    assert downs == ["0120_yearbook_local_cartography"]
    assert MIGRATION.name == "0121_python_exec_runs.py"


def _migration_columns():
    """解析迁移 create_table('python_exec_runs', ...) 的列名集合。"""
    src = MIGRATION.read_text(encoding="utf-8")
    tree = ast.parse(src)
    columns: dict[str, tuple[str, bool]] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "create_table"):
            continue
        if not (node.args and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "python_exec_runs"):
            continue
        for arg in node.args[1:]:
            if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) \
                    and arg.func.attr == "Column":
                name = arg.args[0].value
                type_node = arg.args[1]
                if isinstance(type_node, ast.Call) and isinstance(type_node.func, ast.Attribute):
                    type_name = type_node.func.attr
                else:
                    type_name = getattr(type_node, "attr", str(type_node))
                has_default = len(arg.args) > 2 or any(
                    kw.arg == "server_default" for kw in arg.keywords)
                columns[name] = (type_name, has_default)
    return columns


def test_migration_columns_match_model():
    from app.models.python_exec_run import PythonExecRun

    model_columns = {c.name for c in PythonExecRun.__table__.columns}
    mig_columns = set(_migration_columns())
    assert mig_columns == model_columns, (
        f"migration/model column drift: missing_in_migration={model_columns - mig_columns}, "
        f"extra_in_migration={mig_columns - model_columns}"
    )


def test_status_check_vocabulary_closed():
    from app.models.python_exec_run import PythonExecRun

    src = MIGRATION.read_text(encoding="utf-8")
    assert "'running'" in src and "'succeeded'" in src and "'failed'" in src
    assert "'cancelled'" in src and "'timeout'" in src
    checks = {c.name for c in PythonExecRun.__table__.constraints if c.name}
    assert "ck_python_exec_run_status" in checks


def test_boolean_columns_use_boolean_literals():
    """Boolean 列纪律（0118 教训）：迁移内 Boolean 一律 server_default=sa.false()。"""
    import re

    src = MIGRATION.read_text(encoding="utf-8")
    for match in re.finditer(r"sa\.Boolean\(\)(?P<rest>[^)]*)", src, re.S):
        assert "server_default=sa.false()" in match.group("rest") + src[match.end():match.end() + 80]


def test_model_boolean_columns_default_python_bool():
    from app.models.python_exec_run import PythonExecRun

    for col in PythonExecRun.__table__.columns:
        if isinstance(col.type.__class__.__name__, str) and col.type.__class__.__name__ == "BOOLEAN":
            assert isinstance(col.default.arg, bool)
