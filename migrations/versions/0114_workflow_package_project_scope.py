"""0114: scope workflow package identity to its project.

Revision ID: 0114_workflow_package_project_scope
Revises: 0113_model_draft_evidence_json
Create Date: 2026-12-03

Model slugs are project-scoped. The package registry must not collapse the same
slug/version in two projects, otherwise one project can resolve or deprecate
another project's package. Existing rows keep their identity; only the unique
boundary gains ``project_id``.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0114_workflow_package_project_scope"
down_revision: Union[str, Sequence[str], None] = "0113_model_draft_evidence_json"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "workflow_packages"
_OLD = "uq_wf_pkg_owner_id_ver"
_NEW = "uq_wf_pkg_owner_project_id_ver"


def _table_exists() -> bool:
    return _TABLE in set(sa.inspect(op.get_bind()).get_table_names())


def _unique_names() -> set[str]:
    return {row["name"] for row in sa.inspect(op.get_bind()).get_unique_constraints(_TABLE)}


def upgrade() -> None:
    if not _table_exists():
        return
    names = _unique_names()
    op.execute("UPDATE workflow_packages SET project_id = '' WHERE project_id IS NULL")
    with op.batch_alter_table(_TABLE) as batch:
        batch.alter_column(
            "project_id", existing_type=sa.String(255),
            nullable=False, server_default="",
        )
        if _OLD in names:
            batch.drop_constraint(_OLD, type_="unique")
        if _NEW not in names:
            batch.create_unique_constraint(
                _NEW, ["owner_scope", "project_id", "package_id", "version"])


def downgrade() -> None:
    if not _table_exists():
        return
    connection = op.get_bind()
    packages = sa.Table(_TABLE, sa.MetaData(), autoload_with=connection)
    duplicate = sa.select(
        packages.c.owner_scope, packages.c.package_id, packages.c.version,
    ).group_by(
        packages.c.owner_scope, packages.c.package_id, packages.c.version,
    ).having(sa.func.count() > 1)
    if connection.execute(duplicate.limit(1)).first() is not None:
        raise RuntimeError(
            "cannot downgrade while the same owner/package/version exists in "
            "multiple projects; reconcile those rows explicitly first")
    names = _unique_names()
    with op.batch_alter_table(_TABLE) as batch:
        if _NEW in names:
            batch.drop_constraint(_NEW, type_="unique")
        batch.create_unique_constraint(
            _OLD, ["owner_scope", "package_id", "version"])
        batch.alter_column(
            "project_id", existing_type=sa.String(255),
            nullable=True, server_default=None,
        )
