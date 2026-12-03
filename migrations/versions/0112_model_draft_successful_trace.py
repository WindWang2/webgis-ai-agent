"""0112: allow successful_trace model draft source kind.

Revision ID: 0112_model_draft_successful_trace
Revises: 0111_batch_production_columns
Create Date: 2026-12-01

Additive CHECK vocabulary widening only; no columns or data rewrite. SQLite
rebuilds the table because ALTER TABLE cannot change CHECK constraints.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0112_model_draft_successful_trace"
down_revision: Union[str, Sequence[str], None] = "0111_batch_production_columns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "model_drafts"
_NEW_CHECK = (
    "source_kind IN ('manual','project_workflow','session_plan','template',"
    "'successful_trace')"
)
_OLD_CHECK = (
    "source_kind IN ('manual','project_workflow','session_plan','template')"
)


def _table_exists() -> bool:
    return _TABLE in set(sa.inspect(op.get_bind()).get_table_names())


def _is_sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


def _reflected_table() -> sa.Table:
    return sa.Table(_TABLE, sa.MetaData(), autoload_with=op.get_bind())


def _successful_trace_rows() -> int:
    return int(op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM model_drafts WHERE source_kind = 'successful_trace'")
    ).scalar_one())


def upgrade() -> None:
    if not _table_exists():
        return
    if _is_sqlite():
        with op.batch_alter_table(
            _TABLE, copy_from=_reflected_table(), schema=None
        ) as batch:
            batch.create_check_constraint(
                "ck_model_draft_source_kind", _NEW_CHECK
            )
        return
    op.execute("ALTER TABLE model_drafts DROP CONSTRAINT IF EXISTS ck_model_draft_source_kind")
    op.execute(
        "ALTER TABLE model_drafts ADD CONSTRAINT ck_model_draft_source_kind CHECK ("
        + _NEW_CHECK + ")"
    )


def downgrade() -> None:
    if not _table_exists():
        return
    if _successful_trace_rows():
        raise RuntimeError(
            "cannot downgrade while successful_trace model drafts exist; "
            "migrate or archive them explicitly first"
        )
    if _is_sqlite():
        with op.batch_alter_table(
            _TABLE, copy_from=_reflected_table(), schema=None
        ) as batch:
            batch.create_check_constraint(
                "ck_model_draft_source_kind", _OLD_CHECK
            )
        return
    op.execute("ALTER TABLE model_drafts DROP CONSTRAINT IF EXISTS ck_model_draft_source_kind")
    op.execute(
        "ALTER TABLE model_drafts ADD CONSTRAINT ck_model_draft_source_kind CHECK ("
        + _OLD_CHECK + ")"
    )
