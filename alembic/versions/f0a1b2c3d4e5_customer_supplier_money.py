"""Customer invoices and credit notes, supplier invoices, and payments.

Additive: three new tables, no change to existing rows. The whole-quote
invoice on `quotes` stays where it is and is read alongside these."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "f0a1b2c3d4e5"
down_revision = "e9f0a1b2c3d4"
branch_labels = None
depends_on = None


def _fk(name, target, nullable=True, index=False, **kw):
    return sa.Column(name, UUID(as_uuid=True), sa.ForeignKey(f"{target}.id", **kw), nullable=nullable, index=index)


def _s(name, length, nullable=True, **kw):
    return sa.Column(name, sa.String(length), nullable=nullable, **kw)


def _m(name):
    return sa.Column(name, sa.Numeric(14, 2), nullable=False)


def _table(name, *rest):
    op.create_table(
        name, sa.Column("id", UUID(as_uuid=True), primary_key=True), _fk("tenant_id", "tenants", False, True), _fk("project_id", "projects", False, True),
        *rest, _fk("created_by_user_id", "users"), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def upgrade():
    _table(
        "customer_invoices", _s("kind", 20, False), _s("status", 20, False), _s("number", 60), sa.Column("stage_index", sa.Integer()),
        _fk("variation_id", "variations"), _fk("credits_invoice_id", "customer_invoices", index=True), _s("description", 500, False),
        _m("net"), _m("vat"), _m("total"), sa.Column("vat_rate", sa.Numeric(6, 4)), _s("currency", 3, False),
        sa.Column("issued_at", sa.DateTime(timezone=True)), sa.Column("due_date", sa.Date()), sa.Column("snapshot", JSONB()),
        _s("idempotency_key", 100), _fk("issued_by_user_id", "users"),
        sa.UniqueConstraint("tenant_id", "number", name="uq_customer_invoices_number"),
        sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_customer_invoices_idempotency"),
    )
    op.create_index("uq_customer_invoices_stage", "customer_invoices", ["project_id", "stage_index"], unique=True,
                    postgresql_where=sa.text("status IN ('draft', 'issued') AND stage_index IS NOT NULL"))
    op.create_index("uq_customer_invoices_variation", "customer_invoices", ["variation_id"], unique=True,
                    postgresql_where=sa.text("status IN ('draft', 'issued') AND variation_id IS NOT NULL"))
    _table(
        "supplier_invoices", _s("kind", 20, False), _s("status", 20, False, server_default="recorded"), _s("supplier_name", 200, False),
        _s("number", 120, False), _s("category", 30, False), _fk("purchase_order_id", "purchase_orders", index=True),
        _fk("cost_entry_id", "project_cost_entries", index=True, ondelete="SET NULL"), _fk("credits_invoice_id", "supplier_invoices", index=True),
        _m("net"), _m("vat"), _m("total"), sa.Column("invoice_date", sa.Date(), nullable=False), sa.Column("due_date", sa.Date()),
        sa.Column("notes", sa.Text()), _s("void_reason", 500),
    )
    op.create_index("uq_supplier_invoices_number", "supplier_invoices",
                    ["tenant_id", sa.text("lower(supplier_name)"), sa.text("lower(number)"), "kind"], unique=True, postgresql_where=sa.text("status <> 'void'"))
    _table(
        "payments", _s("direction", 3, False), _s("kind", 20, False), _s("status", 20, False, server_default="recorded"),
        _fk("customer_invoice_id", "customer_invoices", index=True), _fk("quote_id", "quotes", index=True), _fk("supplier_invoice_id", "supplier_invoices", index=True),
        _m("amount"), sa.Column("paid_on", sa.Date(), nullable=False), _s("method", 60), _s("reference", 200), _s("void_reason", 500),
        _s("idempotency_key", 100, False), sa.UniqueConstraint("tenant_id", "idempotency_key", name="uq_payments_idempotency"),
    )


def downgrade():
    op.drop_table("payments")
    op.drop_table("supplier_invoices")
    op.drop_table("customer_invoices")
