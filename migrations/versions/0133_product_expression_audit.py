"""产品表达治理审计（#qa25 组 A / ADR-0364）。

revision: 0133_product_expression_audit
down_revision: 0131_workflow_schedule_run_running_status

Additive 单表：``product_expression_audit`` 承载产品通道表达治理事件的
持久审计行——密度能力 opt-in 跳过（plan.skipped_capabilities）、聚类语义
压制 heatmap、候选浮层闭合。事件由 webgis_map_product 组装链 best-effort
写入（审计失败不阻断产品组装）；行只增不改（append-only 审计语义，
无删除通道——与生成文件交付线「不新增 GC」同纪律）。
"""
from alembic import op
import sqlalchemy as sa


revision: str = "0133_product_expression_audit"
down_revision = "0131_workflow_schedule_run_running_status"
branch_labels = None
depends_on = None


def _table_exists(name: str) -> bool:
    return name in set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    # §4 共存守卫（migration-protocol）：additive 新表若已由 create_all
    # 建出（无版本库/并行启动），不重复建。
    if _table_exists("product_expression_audit"):
        return
    op.create_table(
        "product_expression_audit",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                  primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.String(128), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("detail", sa.JSON, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
    )
    op.create_index("idx_product_expression_audit_session",
                    "product_expression_audit", ["session_id", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_product_expression_audit_session",
                  table_name="product_expression_audit")
    op.drop_table("product_expression_audit")
