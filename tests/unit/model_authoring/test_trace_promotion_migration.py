"""Migrations 0112/0113: trace source vocabulary and private evidence column."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "DATABASE_URL": f"sqlite:///{db_path}",
        "JWT_SECRET_KEY": "test-secret-migration-32-chars-okay",
        "USE_REDIS": "false",
        "HOME": str(Path.home()),
    }
    for name in ("APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "SYSTEMDRIVE"):
        if os.environ.get(name):
            env[name] = os.environ[name]
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=REPO_ROOT, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
    )


def _ddl(db_path: Path, table: str = "model_drafts") -> str:
    with sqlite3.connect(db_path) as conn:
        return str(conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()[0])


def test_successful_trace_check_upgrade_downgrade_upgrade(tmp_path):
    db_path = tmp_path / "trace-promotion.db"
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode == 0, up.stderr[-3000:]
    assert "successful_trace" in _ddl(db_path)
    assert "evidence_json" in _ddl(db_path)
    package_ddl = _ddl(db_path, "workflow_packages")
    assert "uq_wf_pkg_owner_project_id_ver" in package_ddl

    down = _alembic(db_path, "downgrade", "0111_batch_production_columns")
    assert down.returncode == 0, down.stderr[-3000:]
    assert "successful_trace" not in _ddl(db_path)
    assert "evidence_json" not in _ddl(db_path)

    again = _alembic(db_path, "upgrade", "head")
    assert again.returncode == 0, again.stderr[-3000:]
    assert "successful_trace" in _ddl(db_path)
    assert "evidence_json" in _ddl(db_path)
    assert "uq_wf_pkg_owner_project_id_ver" in _ddl(db_path, "workflow_packages")


def test_downgrade_refuses_before_dropping_trace_evidence(tmp_path):
    db_path = tmp_path / "trace-evidence-guard.db"
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode == 0, up.stderr[-3000:]
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO model_drafts "
            "(id, project_id, model_slug, name, document, revision_no, "
            " document_fingerprint, source_kind, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("d1", "p1", "trace_model", "Trace", "{}", 1, "f" * 64,
             "successful_trace", "2026-12-02T00:00:00", "2026-12-02T00:00:00"),
        )
        conn.commit()
    down = _alembic(db_path, "downgrade", "0111_batch_production_columns")
    assert down.returncode != 0
    assert "evidence_json" in _ddl(db_path)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM model_drafts WHERE source_kind='successful_trace'"
        ).fetchone()[0] == 1
        conn.execute("DELETE FROM model_drafts WHERE id='d1'")
        conn.commit()
    down_after_archive = _alembic(db_path, "downgrade", "0111_batch_production_columns")
    assert down_after_archive.returncode == 0, down_after_archive.stderr[-3000:]
    assert "evidence_json" not in _ddl(db_path)
