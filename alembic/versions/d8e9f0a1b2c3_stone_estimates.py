"""Stone take-off/costing versions and quote payment stages. Additive only:
one nullable quotes column and one new table; existing rows are unchanged."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "d8e9f0a1b2c3"
down_revision = "c7d8e9f0a1b2"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("quotes", sa.Column("payment_schedule", JSONB(), nullable=True))
    op.create_table(
        "stone_estimates",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=True), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("quote_id", UUID(as_uuid=True), sa.ForeignKey("quotes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("spec", JSONB(), nullable=False),
        sa.Column("takeoff", JSONB(), nullable=False),
        sa.Column("pricing", JSONB(), nullable=False),
        sa.Column("costing", JSONB(), nullable=False),
        sa.Column("created_by_user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("quote_id", "version", name="uq_stone_estimates_quote_version"),
    )
    op.create_index("ix_stone_estimates_tenant_id", "stone_estimates", ["tenant_id"])
    op.create_index("ix_stone_estimates_quote_id", "stone_estimates", ["quote_id"])


def downgrade():
    op.drop_table("stone_estimates")
    op.drop_column("quotes", "payment_schedule")
