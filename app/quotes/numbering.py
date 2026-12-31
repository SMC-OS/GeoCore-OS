"""Allocate stable per-workspace invoice references under a database lock, and freeze the supplier snapshot."""
from datetime import datetime, timezone

from sqlalchemy import select

from app.database.models import CustomerInvoice, Project, Quote, Tenant
from app.tenants import invoice_supplier


class InvoicedInStages(Exception):
    """This job is already being invoiced in stages, so the whole-quote invoice would bill it twice."""


def lock_tenant(db, tenant_id):
    """Every write that numbers or settles money takes this lock first, so invoices, credits and payments in one
    workspace happen one at a time."""
    return db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update().execution_options(populate_existing=True))


def next_number(db, tenant) -> str:
    """The next unused reference in the workspace's one invoice sequence. The caller holds the tenant lock."""
    prefix, number = tenant.invoice_prefix.strip(), tenant.invoice_next_number
    while True:
        reference = f"{prefix}-{number:06d}"
        used = db.scalar(select(Quote.id).where(Quote.tenant_id == tenant.id, Quote.invoice_number == reference)) or db.scalar(
            select(CustomerInvoice.id).where(CustomerInvoice.tenant_id == tenant.id, CustomerInvoice.number == reference))
        if used is None:
            break
        number += 1
    tenant.invoice_next_number = number + 1
    return reference


def issue_invoice(db, quote):
    """Return (reference, snapshot). The first call issues the invoice: validates the workspace's supplier settings,
    allocates the next number and freezes the snapshot. Later calls return the stored values unchanged."""
    # The quote first, so the document cannot be numbered at a price that is being changed. Quote before workspace is
    # the order every quote write uses. key_share leaves room for rows that only refer to this quote.
    db.refresh(quote, with_for_update={"key_share": True})
    # Serialises both concurrent first downloads and sequence-setting changes.
    tenant = lock_tenant(db, quote.tenant_id)
    if tenant is None:
        raise ValueError("Invoice requires a workspace")
    if quote.invoice_number:
        return quote.invoice_number, quote.invoice_snapshot
    staged = db.scalar(select(CustomerInvoice.id).join(Project, Project.id == CustomerInvoice.project_id).where(
        Project.quote_id == quote.id, Project.tenant_id == quote.tenant_id, CustomerInvoice.variation_id.is_(None),
        CustomerInvoice.kind == "invoice", CustomerInvoice.status.in_(("draft", "issued"))).limit(1))
    if staged is not None:
        db.rollback()
        raise InvoicedInStages("This job is invoiced in stages. Use the project's Financials tab for its invoices.")
    problems = invoice_supplier.validate(tenant, quote.vat)
    if problems:
        db.rollback()
        raise invoice_supplier.InvoiceSupplierIncomplete(problems)
    issued_at = datetime.now(timezone.utc)
    snapshot = invoice_supplier.build_snapshot(tenant, issued_at)
    quote.invoice_number = next_number(db, tenant)
    quote.invoice_issued_at = issued_at
    quote.invoice_due_date = invoice_supplier.due_date_from_snapshot(snapshot)
    quote.invoice_snapshot = snapshot
    db.flush()
    return quote.invoice_number, quote.invoice_snapshot


def invoice_reference(db, quote):
    """The stable reference only (issues the invoice on first use)."""
    return issue_invoice(db, quote)[0]
