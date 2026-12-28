"""Production drawings, slab stock, supplier quotes, rejected deliveries and
appointment kinds. Additive: new tables and defaulted columns only.

Also adds the `drawings_approved` gate to the system stone workflow. It never
blocks a job that has no drawings. Roll back with `alembic downgrade` before
running an older build: older code refuses gate types it does not know."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "e9f0a1b2c3d4"
down_revision = "d8e9f0a1b2c3"
branch_labels = None
depends_on = None

TABLES = ["project_drawings", "drawing_revisions", "drawing_decisions", "stone_slabs", "slab_reservations", "supplier_quotes", "supplier_quote_items"]


def _fk(name, target, nullable=False, index=False, **kw):
    return sa.Column(name, UUID(as_uuid=True), sa.ForeignKey(f"{target}.id", **kw), nullable=nullable, index=index)


def _table(name, *columns, user="created_by_user_id"):
    op.create_table(
        name, sa.Column("id", UUID(as_uuid=True), primary_key=True), _fk("tenant_id", "tenants", index=True), *columns,
        *([_fk(user, "users", True)] if user else []),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def _s(name, length=None, nullable=True, **kw):
    return sa.Column(name, sa.String(length) if length else sa.String(), nullable=nullable, **kw)


def _n(name, p, s, nullable=False):
    return sa.Column(name, sa.Numeric(p, s), nullable=nullable)


GATE = "WHERE key = 'fabrication' AND workflow_template_id IN (SELECT id FROM workflow_templates WHERE key = 'stone_v1' AND tenant_id IS NULL)"


def upgrade():
    _table("project_drawings", _fk("project_id", "projects", index=True), _s("title", 200, False))
    _table(
        "drawing_revisions", _fk("drawing_id", "project_drawings", index=True), sa.Column("number", sa.Integer(), nullable=False),
        _s("status", 20, False, server_default="draft"), sa.Column("spec", JSONB()), sa.Column("takeoff", JSONB()),
        sa.Column("change_summary", sa.Text()), sa.Column("internal_notes", sa.Text()), _s("original_filename"), _s("storage_filename"),
        _s("content_type"), sa.Column("size_bytes", sa.Integer()), sa.Column("impact", JSONB()), _s("review_status", 20, False, server_default="pending"),
        _s("review_outcome", 30), sa.Column("review_note", sa.Text()), _fk("reviewed_by_user_id", "users", True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)), sa.UniqueConstraint("drawing_id", "number", name="uq_drawing_revisions_number"),
    )
    op.create_index("uq_drawing_revisions_one_approved", "drawing_revisions", ["drawing_id"], unique=True, postgresql_where=sa.text("status = 'approved'"))
    _table("drawing_decisions", _fk("revision_id", "drawing_revisions", index=True), _s("party", 20, False), _s("decision", 20, False),
           _s("decided_by_name", 200, False), sa.Column("evidence", sa.Text()), user="recorded_by_user_id")
    _table(
        "stone_slabs", _s("reference", 60, False), _s("material_name", 200, False), _s("material_family", 30, False), _s("finish", 100),
        _n("thickness_mm", 10, 2), _n("length_mm", 10, 2), _n("width_mm", 10, 2), _s("location", 120), _s("supplier_name", 200),
        _s("supplier_reference", 120), _n("unit_cost", 14, 2, True), _s("status", 20, False, server_default="available", index=True),
        _fk("parent_slab_id", "stone_slabs", True), _fk("purchase_order_item_id", "purchase_order_items", True, True), sa.Column("notes", sa.Text()),
        sa.UniqueConstraint("tenant_id", "reference", name="uq_stone_slabs_reference"),
    )
    _table(
        "slab_reservations", _fk("slab_id", "stone_slabs", index=True), _fk("project_id", "projects", index=True),
        _fk("material_requirement_id", "project_material_requirements", True, True), _s("status", 20, False, server_default="active"),
        _n("used_area_m2", 12, 4, True), _n("remnant_area_m2", 12, 4, True), _n("waste_area_m2", 12, 4, True), sa.Column("closed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("uq_slab_reservations_live", "slab_reservations", ["slab_id"], unique=True, postgresql_where=sa.text("status = 'active'"))
    _table(
        "supplier_quotes", _fk("project_id", "projects", index=True), _fk("supplier_id", "catalogue_suppliers", True), _s("supplier_name", 200, False),
        _s("reference", 120), sa.Column("valid_until", sa.Date()), sa.Column("lead_time_days", sa.Integer()), _s("currency", 3, False),
        _n("vat_rate", 6, 4), _n("delivery_charge", 14, 2), sa.Column("notes", sa.Text()), _s("status", 20, False, server_default="received"),
        _fk("purchase_order_id", "purchase_orders", True),
    )
    op.create_table(
        "supplier_quote_items", sa.Column("id", UUID(as_uuid=True), primary_key=True), _fk("tenant_id", "tenants", index=True),
        _fk("supplier_quote_id", "supplier_quotes", index=True, ondelete="CASCADE"), _fk("material_requirement_id", "project_material_requirements", True),
        sa.Column("position", sa.Integer(), nullable=False), _s("description", 500, False), _n("quantity", 14, 4), _s("unit", 20, False), _n("unit_cost", 14, 4),
    )
    op.add_column("purchase_receipt_items", sa.Column("quantity_rejected", sa.Float(), nullable=False, server_default="0"))
    op.add_column("purchase_receipt_items", _s("rejection_reason", 500))
    op.add_column("appointments", _s("kind", 20, False, server_default="site_visit"))
    op.execute(f"UPDATE workflow_stages SET gate_definitions = COALESCE(gate_definitions, '[]'::jsonb) || '[{{\"type\": \"drawings_approved\"}}]'::jsonb {GATE}")


def downgrade():
    op.execute("UPDATE workflow_stages SET gate_definitions = (SELECT jsonb_agg(g) FROM jsonb_array_elements(gate_definitions) g "
               f"WHERE g->>'type' <> 'drawings_approved') {GATE}")
    op.drop_column("appointments", "kind")
    op.drop_column("purchase_receipt_items", "rejection_reason")
    op.drop_column("purchase_receipt_items", "quantity_rejected")
    for name in reversed(TABLES):
        op.drop_table(name)
