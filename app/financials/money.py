"""Writes to customer invoices, credit notes, supplier invoices and payments.

Every write takes the workspace lock first, checks against the position read
under that lock, and commits with its audit entry. Nothing here moves money or
sends anything; it records what a person did."""

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.activity.models import ActivityEventCreate, ActivityType
from app.activity.service import activity_service
from app.database import crud
from app.database.models import CustomerInvoice, Payment, ProjectCostEntry, PurchaseOrder, SupplierInvoice
from app.estimating.pricing import money
from app.financials.models import COST_CATEGORIES
from app.financials.position import ZERO, D, customer_ledger, load, position, supplier_ledger
from app.quotes.numbering import lock_tenant, next_number
from app.tenants import invoice_supplier

Amount = Annotated[Decimal, Field(gt=0, le=100_000_000, decimal_places=2, allow_inf_nan=False)]
Tax = Annotated[Decimal, Field(ge=0, le=100_000_000, decimal_places=2, allow_inf_nan=False)]
Key = Annotated[str, Field(min_length=8, max_length=100)]


class MoneyNotFound(Exception):
    pass


class MoneyConflict(Exception):
    pass


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InvoiceIn(_In):
    """Exactly one of: a payment stage of the quote, an approved variation,
    everything not yet invoiced, or a net amount with a description."""

    stage_index: int | None = Field(default=None, ge=0, le=50)
    variation_id: uuid.UUID | None = None
    remaining: bool = False
    net: Amount | None = None
    description: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def _one_basis(self):
        if sum([self.stage_index is not None, self.variation_id is not None, self.remaining, self.net is not None]) != 1:
            raise ValueError("Choose one: a payment stage, a variation, the remaining balance, or an amount")
        if self.net is not None and not self.description:
            raise ValueError("Say what the amount is for")
        return self


class CreditIn(_In):
    net: Amount
    vat: Tax
    reason: str = Field(min_length=1, max_length=400)
    idempotency_key: Key


class SupplierInvoiceIn(_In):
    supplier_name: str = Field(min_length=1, max_length=200)
    number: str = Field(min_length=1, max_length=120)
    category: str = "material"
    net: Amount
    vat: Tax = ZERO
    invoice_date: date
    due_date: date | None = None
    purchase_order_id: uuid.UUID | None = None
    cost_entry_id: uuid.UUID | None = None
    credits_invoice_id: uuid.UUID | None = Field(default=None, description="Set when this is the supplier's credit note")
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("supplier_name", "number")
    @classmethod
    def _strip(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("This cannot be blank")
        return value.strip()

    @field_validator("category")
    @classmethod
    def _known(cls, value: str) -> str:
        if value not in COST_CATEGORIES:
            raise ValueError(f"category must be one of {sorted(COST_CATEGORIES)}")
        return value

    @model_validator(mode="after")
    def _one_link(self):
        if sum(x is not None for x in (self.purchase_order_id, self.cost_entry_id, self.credits_invoice_id)) > 1:
            raise ValueError("Link the invoice to one thing only")
        return self


class PaymentIn(_In):
    customer_invoice_id: uuid.UUID | None = None
    quote_id: uuid.UUID | None = Field(default=None, description="For the whole-quote invoice")
    supplier_invoice_id: uuid.UUID | None = None
    kind: Literal["payment", "refund"] = "payment"
    amount: Amount
    paid_on: date
    method: str | None = Field(default=None, max_length=60)
    reference: str | None = Field(default=None, max_length=200)
    idempotency_key: Key

    @model_validator(mode="after")
    def _one_target(self):
        if sum(x is not None for x in (self.customer_invoice_id, self.quote_id, self.supplier_invoice_id)) != 1:
            raise ValueError("Choose the invoice this payment is for")
        return self


class VoidIn(_In):
    reason: str = Field(min_length=1, max_length=500)


class MoneyService:
    # --- shared ----------------------------------------------------------

    def _facts(self, db: Session, project_id, tenant_id):
        found = load(db, tenant_id, project_id=project_id)
        if not found:
            raise MoneyNotFound("Project not found")
        return found[0]

    def _lock(self, db: Session, tenant_id):
        tenant = lock_tenant(db, tenant_id)
        db.expire_all()  # what was read before the lock may be out of date
        return tenant

    def _get(self, db: Session, model, id_, tenant_id):
        row = db.scalar(select(model).where(model.id == id_, model.tenant_id == tenant_id))
        if row is None:
            raise MoneyNotFound("Record not found")
        return row

    def _log(self, db, tenant_id, kind, title, description):
        activity_service.log(ActivityEventCreate(type=kind, title=title, description=description), tenant_id=tenant_id, db=db)

    def _refuse(self, db, message):
        db.rollback()
        raise MoneyConflict(message)

    # --- customer invoices -----------------------------------------------

    def draft(self, db: Session, project_id, tenant_id, user_id, data: InvoiceIn) -> CustomerInvoice:
        self._lock(db, tenant_id)
        f = self._facts(db, project_id, tenant_id)
        pos = position(f, date.today())
        if pos["contract"]["revised"] is None:
            self._refuse(db, "This job has no approved quote to invoice against")
        contract, q = pos["contract"]["revised"], f.quote
        live = [i for i in f.invoices if i.kind == "invoice" and i.status == "draft"]
        billed = {"net": pos["sales"]["invoiced_net"] + sum((i.net for i in live), ZERO), "total": pos["sales"]["invoiced_total"] + sum((i.total for i in live), ZERO)}
        rate = Decimal(str(q.vat_rate)) if q.vat_rate is not None else (D(q.vat) / (D(q.total) - D(q.vat)) if D(q.total) > D(q.vat) else ZERO)
        stage, variation, label = None, None, data.description
        if data.stage_index is not None:
            stages = pos["stages"]
            if data.stage_index >= len(stages):
                self._refuse(db, "The quote has no such payment stage")
            stage = stages[data.stage_index]
            if stage["invoiced"]:
                self._refuse(db, f"'{stage['label']}' has already been invoiced")
            net, vat, label = Decimal(stage["net"]), Decimal(stage["vat"]), label or stage["label"]
        elif data.variation_id is not None:
            variation = next((v for v in f.variations if v.id == data.variation_id), None)
            if variation is None:
                db.rollback()
                raise MoneyNotFound("There is no approved variation with that id on this job")
            if any(i.variation_id == variation.id and i.kind == "invoice" and i.status in ("draft", "issued") for i in f.invoices):
                self._refuse(db, f"{variation.reference} has already been invoiced")
            net, vat, rate = D(variation.subtotal), D(variation.vat), Decimal(str(variation.vat_rate))
            label = label or f"{variation.reference} {variation.title}"
        elif data.remaining:
            net, vat = contract["net"] - billed["net"], contract["vat"] - (billed["total"] - billed["net"])
            label = label or "Final balance"
        else:
            net = data.net
            vat = money(net * rate)
        if net <= 0 or vat < 0:
            self._refuse(db, "There is nothing left to invoice here. Use a credit note to reduce an invoice")
        if billed["total"] + net + vat > contract["total"]:
            self._refuse(db, f"This would invoice {billed['total'] + net + vat} against a contract of {contract['total']}. Approve a variation first")
        row = CustomerInvoice(id=uuid.uuid4(), tenant_id=tenant_id, project_id=project_id, kind="invoice", status="draft", stage_index=data.stage_index,
                              variation_id=data.variation_id, description=label[:500], net=net, vat=vat, total=net + vat, vat_rate=rate.quantize(Decimal("0.0001")),
                              currency=f.project.currency, created_by_user_id=user_id)
        self._add(db, row)
        self._log(db, tenant_id, ActivityType.CUSTOMER_INVOICE_DRAFTED, "Invoice drafted", f"{f.project.name} — {label} ({row.total})")
        db.commit()
        return row

    def _add(self, db, row, duplicate="This was already recorded"):
        """The unique indexes have the last word on duplicates."""
        db.add(row)
        try:
            db.flush()
        except IntegrityError:
            self._refuse(db, duplicate)

    def issue(self, db: Session, invoice_id, tenant_id, user_id) -> CustomerInvoice:
        tenant = self._lock(db, tenant_id)
        row = self._get(db, CustomerInvoice, invoice_id, tenant_id)
        if row.status == "issued":  # a repeated click changes nothing
            db.rollback()
            return self._get(db, CustomerInvoice, invoice_id, tenant_id)
        if row.status != "draft":
            self._refuse(db, "Only a draft invoice can be issued")
        problems = invoice_supplier.validate(tenant, float(row.vat))
        if problems:
            db.rollback()
            raise invoice_supplier.InvoiceSupplierIncomplete(problems)
        row.issued_at = datetime.now(timezone.utc)
        row.snapshot = invoice_supplier.build_snapshot(tenant, row.issued_at)
        row.due_date = invoice_supplier.due_date_from_snapshot(row.snapshot)
        row.number, row.status, row.issued_by_user_id = next_number(db, tenant), "issued", user_id
        self._log(db, tenant_id, ActivityType.CUSTOMER_INVOICE_ISSUED, "Invoice issued", f"{row.number} — {row.description} ({row.total})")
        db.commit()
        return row

    def discard(self, db: Session, invoice_id, tenant_id) -> CustomerInvoice:
        self._lock(db, tenant_id)
        row = self._get(db, CustomerInvoice, invoice_id, tenant_id)
        if row.status != "draft":
            self._refuse(db, "An issued invoice cannot be removed. Issue a credit note instead")
        row.status = "void"
        self._log(db, tenant_id, ActivityType.CUSTOMER_INVOICE_VOIDED, "Draft invoice discarded", row.description)
        db.commit()
        return row

    def credit(self, db: Session, invoice_id, tenant_id, user_id, data: CreditIn) -> CustomerInvoice:
        tenant = self._lock(db, tenant_id)
        again = db.scalar(select(CustomerInvoice).where(CustomerInvoice.tenant_id == tenant_id, CustomerInvoice.idempotency_key == data.idempotency_key))
        if again is not None:
            if (again.credits_invoice_id, again.net, again.vat) != (invoice_id, data.net, data.vat):
                self._refuse(db, "This request key was already used for a different credit note")
            return again
        original = self._get(db, CustomerInvoice, invoice_id, tenant_id)
        if original.kind != "invoice" or original.status != "issued":
            self._refuse(db, "Only an issued invoice can be credited")
        earlier = list(db.scalars(select(CustomerInvoice).where(CustomerInvoice.credits_invoice_id == original.id)))
        net_left, vat_left = original.net - sum((c.net for c in earlier), ZERO), original.vat - sum((c.vat for c in earlier), ZERO)
        if data.net > net_left or data.vat > vat_left:
            self._refuse(db, f"At most {net_left} net and {vat_left} VAT is left to credit on {original.number}")
        issued = datetime.now(timezone.utc)
        row = CustomerInvoice(id=uuid.uuid4(), tenant_id=tenant_id, project_id=original.project_id, kind="credit_note", status="issued", credits_invoice_id=original.id,
                              number=next_number(db, tenant), description=data.reason, net=data.net, vat=data.vat, total=data.net + data.vat, vat_rate=original.vat_rate,
                              currency=original.currency, issued_at=issued, snapshot=invoice_supplier.build_snapshot(tenant, issued), idempotency_key=data.idempotency_key,
                              created_by_user_id=user_id, issued_by_user_id=user_id)
        self._add(db, row)
        if data.net == net_left and data.vat == vat_left:
            original.status = "credited"  # its stage or variation can be invoiced again
        self._log(db, tenant_id, ActivityType.CREDIT_NOTE_ISSUED, "Credit note issued", f"{row.number} against {original.number} ({row.total})")
        db.commit()
        return row

    # --- supplier invoices -----------------------------------------------

    def record_bill(self, db: Session, project_id, tenant_id, user_id, data: SupplierInvoiceIn) -> SupplierInvoice:
        self._lock(db, tenant_id)
        project = crud.get_project_by_id(db, project_id, tenant_id)
        if project is None:
            db.rollback()
            raise MoneyNotFound("Project not found")
        fields = data.model_dump()
        if data.purchase_order_id is not None:
            po = db.scalar(select(PurchaseOrder).where(PurchaseOrder.id == data.purchase_order_id, PurchaseOrder.tenant_id == tenant_id, PurchaseOrder.project_id == project_id))
            if po is None:
                db.rollback()
                raise MoneyNotFound("Purchase order not found on this job")
            if po.status in ("draft", "cancelled"):
                self._refuse(db, f"{po.reference} is {po.status}. Only an approved order can be invoiced")
            category = db.scalar(select(ProjectCostEntry.category).where(ProjectCostEntry.purchase_order_id == po.id).limit(1))
            fields["category"] = category or data.category
        if data.cost_entry_id is not None:
            entry = db.scalar(select(ProjectCostEntry).where(ProjectCostEntry.id == data.cost_entry_id, ProjectCostEntry.tenant_id == tenant_id, ProjectCostEntry.project_id == project_id))
            if entry is None:
                db.rollback()
                raise MoneyNotFound("Cost not found on this job")
            if entry.purchase_order_id is not None:
                self._refuse(db, "This cost comes from a purchase order. Link the invoice to the order")
            fields["category"] = entry.category
        if data.credits_invoice_id is not None:
            original = self._get(db, SupplierInvoice, data.credits_invoice_id, tenant_id)
            if original.project_id != project_id or original.kind != "invoice" or original.status == "void":
                self._refuse(db, "A credit note must belong to an invoice on this job")
            earlier = list(db.scalars(select(SupplierInvoice).where(SupplierInvoice.credits_invoice_id == original.id, SupplierInvoice.status != "void")))
            if data.net + sum((c.net for c in earlier), ZERO) > original.net or data.vat + sum((c.vat for c in earlier), ZERO) > original.vat:
                self._refuse(db, f"This credits more than {original.number} was for")
            fields["category"] = original.category
        kind = "credit_note" if data.credits_invoice_id else "invoice"
        row = SupplierInvoice(id=uuid.uuid4(), tenant_id=tenant_id, project_id=project_id, kind=kind, status="recorded", total=data.net + data.vat, created_by_user_id=user_id, **fields)
        self._add(db, row, f"Invoice {data.number} from {data.supplier_name} is already recorded")
        self._log(db, tenant_id, ActivityType.SUPPLIER_INVOICE_RECORDED, "Supplier invoice recorded", f"{project.name} — {data.supplier_name} {data.number} ({row.total})")
        db.commit()
        return row

    def void_bill(self, db: Session, bill_id, tenant_id, data: VoidIn) -> SupplierInvoice:
        self._lock(db, tenant_id)
        row = self._get(db, SupplierInvoice, bill_id, tenant_id)
        used = db.scalar(select(Payment.id).where(Payment.supplier_invoice_id == row.id, Payment.status != "void").limit(1)) or db.scalar(
            select(SupplierInvoice.id).where(SupplierInvoice.credits_invoice_id == row.id, SupplierInvoice.status != "void").limit(1))
        if row.status == "void" or used:
            self._refuse(db, "This invoice is already void" if row.status == "void" else "Void its payments and credit notes first")
        row.status, row.void_reason = "void", data.reason
        self._log(db, tenant_id, ActivityType.SUPPLIER_INVOICE_VOIDED, "Supplier invoice voided", f"{row.supplier_name} {row.number} — {data.reason}")
        db.commit()
        return row

    # --- payments --------------------------------------------------------

    def pay(self, db: Session, project_id, tenant_id, user_id, data: PaymentIn) -> Payment:
        self._lock(db, tenant_id)
        target = {k: getattr(data, k) for k in ("customer_invoice_id", "quote_id", "supplier_invoice_id")}
        again = db.scalar(select(Payment).where(Payment.tenant_id == tenant_id, Payment.idempotency_key == data.idempotency_key))
        if again is not None:
            if (again.project_id, again.amount, again.kind, {k: getattr(again, k) for k in target}) != (project_id, data.amount, data.kind, target):
                self._refuse(db, "This request key was already used for a different payment")
            return again
        f, today = self._facts(db, project_id, tenant_id), date.today()
        if data.paid_on > today:
            self._refuse(db, "A payment can only be recorded once it has been made")
        direction = "out" if data.supplier_invoice_id else "in"
        ledger = supplier_ledger(f, today) if direction == "out" else customer_ledger(f, today)
        wanted = data.supplier_invoice_id or data.customer_invoice_id
        invoice = next((i for i in ledger if (wanted and i["id"] == wanted) or (data.quote_id and i.get("quote_id") == data.quote_id)), None)
        if invoice is None:
            db.rollback()
            raise MoneyNotFound("There is no issued invoice with that id on this job")
        limit = invoice["balance"] if data.kind == "payment" else invoice["paid"] - invoice["refunded"]
        if data.amount > limit:
            self._refuse(db, f"{invoice['number']} has only {max(limit, ZERO)} " + ("left to pay" if data.kind == "payment" else "that can be refunded"))
        row = Payment(id=uuid.uuid4(), tenant_id=tenant_id, project_id=project_id, direction=direction, status="recorded", created_by_user_id=user_id, **data.model_dump())
        self._add(db, row)
        self._log(db, tenant_id, ActivityType.PAYMENT_RECORDED, f"{data.kind.capitalize()} recorded", f"{f.project.name} — {invoice['number']} ({data.amount})")
        db.commit()
        return row

    def void_payment(self, db: Session, payment_id, tenant_id, data: VoidIn) -> Payment:
        self._lock(db, tenant_id)
        row = self._get(db, Payment, payment_id, tenant_id)
        if row.status == "void":
            self._refuse(db, "This payment is already void")
        if row.kind == "payment":
            f, today = self._facts(db, row.project_id, tenant_id), date.today()
            ledger = supplier_ledger(f, today) if row.direction == "out" else customer_ledger(f, today)
            invoice = next(i for i in ledger if i["id"] == (row.supplier_invoice_id or row.customer_invoice_id) and i.get("quote_id") == row.quote_id)
            if invoice["paid"] - row.amount < invoice["refunded"]:
                self._refuse(db, "Void the refund first")
        row.status, row.void_reason = "void", data.reason
        self._log(db, tenant_id, ActivityType.PAYMENT_VOIDED, "Payment voided", f"{row.amount} — {data.reason}")
        db.commit()
        return row


money_service = MoneyService()
__all__ = ["CreditIn", "InvoiceIn", "MoneyConflict", "MoneyNotFound", "PaymentIn", "SupplierInvoiceIn", "VoidIn", "money_service"]
