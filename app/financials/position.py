"""The financial position of a project: one read model over the records that
already exist. Nothing here writes, and no figure is stored.

Where each figure comes from
* contract: the approved quote plus approved variations
* invoiced: issued customer invoices and credit notes, plus the whole-quote invoice
* received / paid: recorded payments only
* estimated cost: the costing saved with the quoted take-off
* committed and incurred cost: the project cost ledger. Once a supplier invoice
  is linked to a purchase order or a recorded cost, the invoice replaces that
  amount, so a PO, its invoice and its payment are one cost, not three

Profit figures exclude VAT. Cash and balances include it. A figure that cannot
be known is None, with the reason in `missing`; it is never shown as zero.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import (
    CatalogueSupplier, Customer, CustomerInvoice, Payment, Project, ProjectCostEntry, PurchaseOrder, Quote, StoneEstimate, SupplierInvoice, Variation,
)
from app.estimating.pricing import money

ZERO = Decimal("0.00")
OPEN_PO = ("approved", "ordered", "partially_received")


def D(value) -> Decimal:
    return money(Decimal(str(value or 0)))


def percent(part: Decimal, whole: Decimal) -> Decimal | None:
    return money(part / whole * 100) if whole > 0 else None


def total_of(rows, key):
    return sum((r[key] for r in rows), ZERO)


@dataclass
class Facts:
    project: Project
    customer: str | None = None
    quote: Quote | None = None
    estimate: StoneEstimate | None = None
    variations: list = field(default_factory=list)
    costs: list = field(default_factory=list)
    orders: list = field(default_factory=list)
    invoices: list = field(default_factory=list)
    supplier_invoices: list = field(default_factory=list)
    payments: list = field(default_factory=list)
    suppliers: dict = field(default_factory=dict)


def load(db: Session, tenant_id: uuid.UUID, *, project_id=None, customer_id=None) -> list[Facts]:
    """Everything needed, in a fixed number of queries however many projects."""
    stmt = select(Project).where(Project.tenant_id == tenant_id).order_by(Project.created_at.desc())
    if project_id:
        stmt = stmt.where(Project.id == project_id)
    if customer_id:
        stmt = stmt.where(Project.customer_id == customer_id)
    projects = list(db.scalars(stmt))
    ids = [p.id for p in projects]
    quote_ids = [p.quote_id for p in projects if p.quote_id]
    if not ids:
        return []

    def by_project(model, *where):
        rows = defaultdict(list)
        for row in db.scalars(select(model).where(model.tenant_id == tenant_id, model.project_id.in_(ids), *where).order_by(model.created_at)):
            rows[row.project_id].append(row)
        return rows

    names = dict(db.execute(select(Customer.id, Customer.name).where(Customer.tenant_id == tenant_id)).all())
    quotes = {q.id: q for q in db.scalars(select(Quote).where(Quote.tenant_id == tenant_id, Quote.id.in_(quote_ids)))}
    estimates = {e.quote_id: e for e in db.scalars(
        select(StoneEstimate).where(StoneEstimate.tenant_id == tenant_id, StoneEstimate.quote_id.in_(quote_ids)).order_by(StoneEstimate.version))}
    variations = by_project(Variation, Variation.status == "approved")
    costs, orders = by_project(ProjectCostEntry), by_project(PurchaseOrder, PurchaseOrder.status.not_in(("draft", "cancelled")))
    invoices, bills = by_project(CustomerInvoice, CustomerInvoice.status != "void"), by_project(SupplierInvoice, SupplierInvoice.status != "void")
    payments = by_project(Payment, Payment.status != "void")
    supplier_ids = {o.supplier_id for rows in orders.values() for o in rows if o.supplier_id}
    suppliers = dict(db.execute(select(CatalogueSupplier.id, CatalogueSupplier.name).where(CatalogueSupplier.id.in_(supplier_ids))).all()) if supplier_ids else {}
    return [Facts(
        project=p, customer=names.get(p.customer_id), quote=quotes.get(p.quote_id), estimate=estimates.get(p.quote_id), variations=variations[p.id],
        costs=costs[p.id], orders=orders[p.id], invoices=invoices[p.id], supplier_invoices=bills[p.id], payments=payments[p.id], suppliers=suppliers,
    ) for p in projects]


def _settle(total: Decimal, credited: Decimal, payments: list) -> dict:
    paid = sum((p.amount for p in payments if p.kind == "payment"), ZERO)
    refunded = sum((p.amount for p in payments if p.kind == "refund"), ZERO)
    return {"credited": credited, "paid": paid, "refunded": refunded, "balance": total - credited - paid + refunded}


def customer_ledger(f: Facts, today: date) -> list[dict]:
    """Every issued invoice with what is still owed on it."""
    rows = []
    if f.quote is not None and f.quote.invoice_number:
        q = f.quote
        rows.append({"id": None, "quote_id": q.id, "number": q.invoice_number, "description": "Whole quote", "status": "issued", "stage_index": None, "variation_id": None,
                     "issued_on": q.invoice_issued_at.date() if q.invoice_issued_at else None, "due_date": q.invoice_due_date,
                     "net": D(q.total) - D(q.vat), "vat": D(q.vat), "total": D(q.total),
                     **_settle(D(q.total), ZERO, [p for p in f.payments if p.quote_id == q.id])})
    for i in f.invoices:
        if i.kind != "invoice" or i.status == "draft":
            continue
        credits = [c for c in f.invoices if c.credits_invoice_id == i.id]
        rows.append({"id": i.id, "quote_id": None, "number": i.number, "description": i.description, "status": i.status, "stage_index": i.stage_index,
                     "variation_id": i.variation_id, "issued_on": i.issued_at.date(), "due_date": i.due_date, "net": i.net, "vat": i.vat, "total": i.total,
                     "credited_net": sum((c.net for c in credits), ZERO),
                     **_settle(i.total, sum((c.total for c in credits), ZERO), [p for p in f.payments if p.customer_invoice_id == i.id])})
    for r in rows:
        r.setdefault("credited_net", ZERO)
        r["overdue"] = r["balance"] > 0 and r["due_date"] is not None and r["due_date"] < today
    return rows


def supplier_ledger(f: Facts, today: date) -> list[dict]:
    rows = []
    for i in f.supplier_invoices:
        if i.kind != "invoice":
            continue
        credits = [c for c in f.supplier_invoices if c.credits_invoice_id == i.id]
        row = {"id": i.id, "number": i.number, "supplier": i.supplier_name, "category": i.category, "purchase_order_id": i.purchase_order_id,
               "cost_entry_id": i.cost_entry_id, "invoice_date": i.invoice_date, "due_date": i.due_date, "net": i.net, "vat": i.vat, "total": i.total,
               "credited_net": sum((c.net for c in credits), ZERO),
               **_settle(i.total, sum((c.total for c in credits), ZERO), [p for p in f.payments if p.supplier_invoice_id == i.id])}
        row["overdue"] = row["balance"] > 0 and i.due_date is not None and i.due_date < today
        rows.append(row)
    return rows


def cost_lines(f: Facts) -> list[dict]:
    """One line per real cost, each in exactly one record."""
    def billed(rows):
        return sum((r.net if r.kind == "invoice" else -r.net for r in rows), ZERO)

    def line(source, id_, reference, category, *, budgeted=ZERO, committed=ZERO, incurred=ZERO, supplier=None):
        return {"source": source, "id": id_, "reference": reference, "category": category, "supplier": supplier, "budgeted": budgeted, "committed": committed, "incurred": incurred}

    originals = {i.id: i for i in f.supplier_invoices}
    link = lambda i, name: getattr(originals.get(i.credits_invoice_id, i), name)  # noqa: E731 - a credit follows its invoice
    by_po, by_cost, loose = defaultdict(list), defaultdict(list), []
    entries = {c.id for c in f.costs}
    for i in f.supplier_invoices:
        if link(i, "purchase_order_id"):
            by_po[link(i, "purchase_order_id")].append(i)
        elif link(i, "cost_entry_id") in entries:
            by_cost[link(i, "cost_entry_id")].append(i)
        else:
            loose.append(i)

    out, po_rows = [], defaultdict(list)
    for c in f.costs:
        if c.purchase_order_id:
            po_rows[c.purchase_order_id].append(c)
            continue
        amount = D(c.total_cost)
        if c.id in by_cost:
            invoiced = billed(by_cost[c.id])
            left = max(amount - invoiced, ZERO) if c.state != "actual" else ZERO
            out.append(line("cost_entry", c.id, c.description, c.category, supplier=c.supplier_or_payee, incurred=invoiced,
                            **({c.state: left} if c.state != "actual" else {})))
        else:
            out.append(line("cost_entry", c.id, c.description, c.category, supplier=c.supplier_or_payee, **{"incurred" if c.state == "actual" else c.state: amount}))
    orders = {o.id: o for o in f.orders}
    for po_id in po_rows.keys() | by_po.keys():
        rows, order = po_rows[po_id], orders.get(po_id)
        recorded = sum((D(c.total_cost) for c in rows), ZERO)
        arrived = sum((D(c.total_cost) for c in rows if c.state == "actual"), ZERO)
        incurred = billed(by_po[po_id]) if by_po[po_id] else arrived
        name = f.suppliers.get(order.supplier_id) if order else None
        out.append(line("purchase_order", po_id, order.reference if order else "Purchase order", rows[0].category if rows else "material",
                        supplier=name or (by_po[po_id][0].supplier_name if by_po[po_id] else None), incurred=incurred, committed=max(recorded - incurred, ZERO)))
    for i in loose:
        out.append(line("supplier_invoice", i.id, i.number, i.category, supplier=i.supplier_name, incurred=i.net if i.kind == "invoice" else -i.net))
    return out


def position(f: Facts, today: date) -> dict:
    q, missing = f.quote, []
    original = {"net": D(q.total) - D(q.vat), "vat": D(q.vat), "total": D(q.total)} if q is not None and q.total is not None else None
    changes = {k: sum((D(getattr(v, a)) for v in f.variations), ZERO) for k, a in (("net", "subtotal"), ("vat", "vat"), ("total", "total"))}
    revised = {k: original[k] + changes[k] for k in original} if original else None
    if original is None:
        missing.append("There is no approved quote, so the contract value is not known")

    invoices, bills = customer_ledger(f, today), supplier_ledger(f, today)
    invoiced_net = total_of(invoices, "net") - total_of(invoices, "credited_net")
    invoiced_total = total_of(invoices, "total") - total_of(invoices, "credited")
    received, paid = (total_of(rows, "paid") - total_of(rows, "refunded") for rows in (invoices, bills))

    lines = cost_lines(f)
    internal = (f.estimate.costing or {}).get("internal") if f.estimate else None
    estimate = {k: None if v is None else Decimal(v) for k, v in (internal or {}).get("by_category", {}).items()}
    estimate_total = Decimal(internal["total_cost"]) if internal and internal["total_cost"] is not None else None
    if not estimate:
        missing.append("No cost estimate was saved with the quote")
    elif estimate_total is None:
        missing.append("The estimate has no cost for: " + ", ".join(internal["missing_costs"]))
    if estimate and f.variations:
        missing.append("The estimate does not include the cost of approved variations")
    if not lines:
        missing.append("No costs have been recorded on this job")

    categories = []
    for name in sorted(set(estimate) | {x["category"] for x in lines}):
        own = [x for x in lines if x["category"] == name]
        budgeted, committed, incurred = (total_of(own, k) for k in ("budgeted", "committed", "incurred"))
        known = budgeted + committed + incurred
        planned = estimate.get(name)
        # A job is never forecast below its estimate until it is finished.
        done = f.project.workflow_stage_ref is not None and f.project.workflow_stage_ref.role == "completed"
        forecast = known if done and own else max(planned or ZERO, known)
        categories.append({"category": name, "estimated": planned, "budgeted": budgeted, "committed": committed, "incurred": incurred,
                           "forecast": forecast, "variance": forecast - planned if planned is not None else None})
        if done and not own and planned:
            missing.append(f"The job is finished but no {name} cost was recorded")
    forecast = total_of(categories, "forecast") if categories else None
    incurred, committed = total_of(lines, "incurred"), total_of(lines, "committed")
    unproven = [x for x in lines if x["source"] != "supplier_invoice" and x["incurred"] > 0 and not any(
        b["purchase_order_id"] == x["id"] or b["cost_entry_id"] == x["id"] for b in bills)]
    if unproven:
        missing.append(f"{len(unproven)} incurred cost(s) have no supplier invoice, so whether they were paid is not known")

    def profit(revenue, cost):
        return {"profit": revenue - cost, "margin_percent": percent(revenue - cost, revenue)} if revenue is not None and cost is not None else {"profit": None, "margin_percent": None}

    net = revised["net"] if revised else None
    return {
        "project_id": f.project.id, "project": f.project.name, "customer_id": f.project.customer_id, "customer": f.customer, "currency": f.project.currency,
        "contract": {"original": original, "variations": changes, "variation_count": len(f.variations), "revised": revised},
        "sales": {"invoiced_net": invoiced_net, "invoiced_total": invoiced_total, "received": received, "outstanding": sum((max(i["balance"], ZERO) for i in invoices), ZERO),
                  "owed_to_customer": sum((max(-i["balance"], ZERO) for i in invoices), ZERO), "overdue": sum((i["balance"] for i in invoices if i["overdue"]), ZERO),
                  "still_to_invoice": revised["total"] - invoiced_total if revised else None},
        "costs": {"estimated": estimate_total, "budgeted": total_of(lines, "budgeted"), "committed": committed, "incurred": incurred, "paid": paid,
                  "owed_to_suppliers": sum((max(b["balance"], ZERO) for b in bills), ZERO), "forecast": forecast,
                  "remaining": forecast - incurred if forecast is not None else None,
                  "variance": forecast - estimate_total if forecast is not None and estimate_total is not None else None, "categories": categories},
        "profit": {"estimated": profit(original["net"] if original else None, estimate_total), "forecast": profit(net, forecast),
                   # Work invoiced so far against cost incurred so far.
                   "to_date": profit(invoiced_net if invoices else None, incurred if lines else None)},
        "cash": {"received": received, "paid": paid, "net": received - paid},
        "complete": not missing, "missing": missing, "invoices": invoices, "supplier_invoices": bills, "cost_lines": lines,
        "drafts": [{"id": i.id, "description": i.description, "net": i.net, "vat": i.vat, "total": i.total, "stage_index": i.stage_index, "variation_id": i.variation_id}
                   for i in f.invoices if i.status == "draft"],
        "credit_notes": [{"id": i.id, "number": i.number, "credits_invoice_id": i.credits_invoice_id, "description": i.description, "net": i.net, "vat": i.vat,
                          "total": i.total, "issued_on": i.issued_at.date()} for i in f.invoices if i.kind == "credit_note"],
        "supplier_credits": [{"id": i.id, "number": i.number, "credits_invoice_id": i.credits_invoice_id, "net": i.net, "vat": i.vat, "total": i.total, "invoice_date": i.invoice_date}
                             for i in f.supplier_invoices if i.kind == "credit_note"],
        "payments": [{"id": p.id, "direction": p.direction, "kind": p.kind, "customer_invoice_id": p.customer_invoice_id, "quote_id": p.quote_id,
                      "supplier_invoice_id": p.supplier_invoice_id, "amount": p.amount, "paid_on": p.paid_on, "method": p.method, "reference": p.reference} for p in f.payments],
        "stages": [{"index": n, **s, "invoiced": any(i.stage_index == n and i.kind == "invoice" and i.status in ("draft", "issued") for i in f.invoices)}
                   for n, s in enumerate((q.payment_schedule if q is not None else None) or [])],
        "variations": [{"id": v.id, "reference": v.reference, "title": v.title, "total": D(v.total),
                        "invoiced": any(i.variation_id == v.id and i.kind == "invoice" and i.status in ("draft", "issued") for i in f.invoices)} for v in f.variations],
    }
