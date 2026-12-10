"""0117: atlas templates — reusable atlas submission presets (ADR-0336 WP1).

Revision ID: 0117_atlas_templates
Revises: 0116_workflow_schedule_runs_run_lineage
Create Date: 2026-12-10

Additive single-table DDL (0110 idempotent template): ``atlas_templates``
rows = reusable atlas submission presets (policy projection + optional
parameter schema with ``{{param}}`` markers). Owner columns mirror the
durable-job ownership triple (creator_id/owner_token); no FK to users —
anonymous owner_token identity is a first-class creator there and here.

Pure create_table DDL, safe on every dialect; ``_table_exists`` guard
makes the migration re-runnable next to ``create_all`` dev/test databases.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0117_atlas_templates"
down_revision: Union[str, Sequence[str], None] = "0116_workflow_schedule_runs_run_lineage"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def _index_exists(name: str, table: str) -> bool:
    return name in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def upgrade() -> None:
    if not _table_exists("atlas_templates"):
        op.create_table(
            "atlas_templates",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("name", sa.String(160), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("policy", sa.JSON(), nullable=False),
            sa.Column("param_schema", sa.JSON(), nullable=True),
            sa.Column("created_by", sa.String(255), nullable=True),
            sa.Column("owner_token", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
            sa.CheckConstraint("length(name) > 0", name="ck_atlas_template_name"),
        )
        op.create_index(
            "idx_atlas_template_owner", "atlas_templates", ["created_by", "owner_token"]
        )


def downgrade() -> None:
    if _table_exists("atlas_templates"):
        if _index_exists("idx_atlas_template_owner", "atlas_templates"):
            op.drop_index("idx_atlas_template_owner", table_name="atlas_templates")
        op.drop_table("atlas_templates")
