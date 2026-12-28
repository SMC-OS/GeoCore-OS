"""Project position, invoices, payments, company overview and alerts.

Reading and preparing are for Owner and Staff, like the rest of the financial
area. Issuing, crediting, voiding and recording payments need financial
approval authority. Decimal amounts are returned as exact strings."""

import uuid
from contextlib import contextmanager
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.auth.dependencies import require_billing_access, require_financial_approver, require_role
from app.auth.models import UserRole
from app.database import crud
from app.database.database import get_db
from app.database.models import CustomerInvoice, User
from app.financials import overview
from app.financials.alerts import cash_alerts, cash_forecast, project_alerts
from app.financials.money import CreditIn, InvoiceIn, MoneyConflict, MoneyNotFound, PaymentIn, SupplierInvoiceIn, VoidIn, money_service
from app.financials.position import load, position
from app.quotes.pdf import PDFGenerator
from app.tenants import invoice_supplier

router = APIRouter(tags=["finance"], dependencies=[Depends(require_billing_access)])
_team = require_role(UserRole.OWNER, UserRole.STAFF)


@contextmanager
def _http():
    try:
        yield
    except MoneyNotFound as exc:
        raise HTTPException(404, str(exc))
    except MoneyConflict as exc:
        raise HTTPException(409, str(exc))
    except invoice_supplier.InvoiceSupplierIncomplete as exc:
        raise HTTPException(422, {"code": "invoice_supplier_incomplete", "message": "Complete the invoice supplier settings before issuing this invoice.", "missing": exc.missing})


def _position(db, user, project_id):
    db.expire_all()
    facts = load(db, user.tenant_id, project_id=project_id)
    if not facts:
        raise HTTPException(404, "Project not found")
    today = date.today()
    pos = position(facts[0], today)
    return {**pos, "alerts": project_alerts(facts[0], pos, today)}


@router.get("/projects/{project_id}/financials/position", response_model=Any)
def get_position(project_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    return _position(db, current_user, project_id)


@router.post("/projects/{project_id}/invoices", status_code=201, response_model=Any)
def draft_invoice(project_id: uuid.UUID, data: InvoiceIn, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        row = money_service.draft(db, project_id, current_user.tenant_id, current_user.id, data)
        return {"id": row.id, "position": _position(db, current_user, project_id)}


@router.post("/invoices/{invoice_id}/issue", response_model=Any)
def issue_customer_invoice(invoice_id: uuid.UUID, current_user: User = Depends(require_financial_approver), db: Session = Depends(get_db)):
    with _http():
        row = money_service.issue(db, invoice_id, current_user.tenant_id, current_user.id)
        return {"id": row.id, "number": row.number, "position": _position(db, current_user, row.project_id)}


@router.post("/invoices/{invoice_id}/discard", response_model=Any)
def discard_draft_invoice(invoice_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        row = money_service.discard(db, invoice_id, current_user.tenant_id)
        return {"id": row.id, "position": _position(db, current_user, row.project_id)}


@router.post("/invoices/{invoice_id}/credit-notes", status_code=201, response_model=Any)
def credit_customer_invoice(invoice_id: uuid.UUID, data: CreditIn, current_user: User = Depends(require_financial_approver), db: Session = Depends(get_db)):
    with _http():
        row = money_service.credit(db, invoice_id, current_user.tenant_id, current_user.id, data)
        return {"id": row.id, "number": row.number, "position": _position(db, current_user, row.project_id)}


@router.get("/invoices/{invoice_id}/pdf")
def customer_invoice_pdf(invoice_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        row = money_service._get(db, CustomerInvoice, invoice_id, current_user.tenant_id)
    if row.number is None:
        raise HTTPException(409, "Issue the invoice first")
    project = crud.get_project_by_id(db, row.project_id, current_user.tenant_id)
    customer = crud.get_customer_by_id(db, project.customer_id, current_user.tenant_id) if project.customer_id else None
    credit = row.kind == "credit_note"
    original = db.get(CustomerInvoice, row.credits_invoice_id) if credit else None
    pdf = PDFGenerator().create({
        "id": row.id, "invoice_number": row.number, "document_type": "Credit note" if credit else "Invoice", "title": f"Credit note for {original.number}" if credit else project.name,
        "customer": customer.name if customer else "No customer linked", "company": invoice_supplier.identity_from_snapshot(row.snapshot) if row.snapshot else None,
        "payment": None if credit else (row.snapshot or {}).get("payment"), "due_date": row.due_date, "created_at": row.issued_at,
        "site_address": ", ".join(x for x in (project.site_address_line1, project.site_address_line2, project.site_city, project.site_postcode) if x),
        "line_items": [{"description": row.description, "amount": float(row.net)}], "price_before_vat": float(row.net), "vat": float(row.vat), "total": float(row.total),
        "vat_rate": float(row.vat_rate) if row.vat_rate is not None else None, "currency": row.currency,
    })
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{row.number}.pdf"'})


@router.post("/projects/{project_id}/supplier-invoices", status_code=201, response_model=Any)
def record_supplier_invoice(project_id: uuid.UUID, data: SupplierInvoiceIn, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        row = money_service.record_bill(db, project_id, current_user.tenant_id, current_user.id, data)
        return {"id": row.id, "position": _position(db, current_user, project_id)}


@router.post("/supplier-invoices/{supplier_invoice_id}/void", response_model=Any)
def void_supplier_invoice(supplier_invoice_id: uuid.UUID, data: VoidIn, current_user: User = Depends(require_financial_approver), db: Session = Depends(get_db)):
    with _http():
        row = money_service.void_bill(db, supplier_invoice_id, current_user.tenant_id, data)
        return {"id": row.id, "position": _position(db, current_user, row.project_id)}


@router.post("/projects/{project_id}/payments", status_code=201, response_model=Any)
def record_payment(project_id: uuid.UUID, data: PaymentIn, current_user: User = Depends(require_financial_approver), db: Session = Depends(get_db)):
    with _http():
        row = money_service.pay(db, project_id, current_user.tenant_id, current_user.id, data)
        return {"id": row.id, "position": _position(db, current_user, project_id)}


@router.post("/payments/{payment_id}/void", response_model=Any)
def void_payment(payment_id: uuid.UUID, data: VoidIn, current_user: User = Depends(require_financial_approver), db: Session = Depends(get_db)):
    with _http():
        row = money_service.void_payment(db, payment_id, current_user.tenant_id, data)
        return {"id": row.id, "position": _position(db, current_user, row.project_id)}


@router.get("/financials/overview", response_model=Any)
def financial_overview(date_from: date | None = None, date_to: date | None = None, project_id: uuid.UUID | None = None, customer_id: uuid.UUID | None = None,
                       current_user: User = Depends(_team), db: Session = Depends(get_db)):
    """`date_from`/`date_to` filter the monthly activity. The project figures
    are always the position today."""
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "The start date is after the end date")
    today = date.today()
    facts = load(db, current_user.tenant_id, project_id=project_id, customer_id=customer_id)
    positions = [position(f, today) for f in facts]
    rows = [overview.row(p) for p in positions]
    forecast = cash_forecast(positions, facts, today)
    alerts = cash_alerts(forecast) + [a for f, p in zip(facts, positions) for a in project_alerts(f, p, today)]
    order = {"high": 0, "medium": 1, "low": 2}
    return {
        "as_of": today, "totals": overview.totals(rows), "projects": rows, "months": overview.period(positions, date_from, date_to),
        "suppliers": overview.supplier_exposure(positions, facts), "cash_forecast": forecast, "alerts": sorted(alerts, key=lambda a: order[a["severity"]]),
        "notice": "Management figures from the records in GeoCore. They do not replace your statutory accounts.",
    }


@router.get("/financials/export.csv")
def export_financials(project_id: uuid.UUID | None = Query(default=None), customer_id: uuid.UUID | None = Query(default=None),
                      current_user: User = Depends(_team), db: Session = Depends(get_db)):
    today = date.today()
    rows = [overview.row(position(f, today)) for f in load(db, current_user.tenant_id, project_id=project_id, customer_id=customer_id)]
    return Response("\ufeff" + overview.to_csv(rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="geocore-financials-{today}.csv"'})
