"""0113: add private model-draft evidence bindings.

Revision ID: 0113_model_draft_evidence_json
Revises: 0112_model_draft_successful_trace
Create Date: 2026-12-02

The JSON envelope is draft-local audit state: source session/ref anchors and
validation input/output anchors. It is never part of ModelDocument fingerprints
or portable exports.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0113_model_draft_evidence_json"
down_revision: Union[str, Sequence[str], None] = "0112_model_draft_successful_trace"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "model_drafts"


def _table_exists() -> bool:
    return _TABLE in set(sa.inspect(op.get_bind()).get_table_names())


def _columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_TABLE)}


def upgrade() -> None:
    if not _table_exists() or "evidence_json" in _columns():
        return
    op.add_column(_TABLE, sa.Column("evidence_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    if not _table_exists() or "evidence_json" not in _columns():
        return
    rows = int(op.get_bind().execute(sa.text(
        "SELECT COUNT(*) FROM model_drafts WHERE source_kind = 'successful_trace'"
    )).scalar_one())
    if rows:
        raise RuntimeError(
            "cannot drop evidence_json while successful_trace model drafts exist; "
            "migrate or archive them explicitly first"
        )
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_column("evidence_json")
        return
    op.drop_column(_TABLE, "evidence_json")
