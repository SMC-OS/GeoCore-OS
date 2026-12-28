"""Supplier quotes: record, compare like with like, turn one into a draft PO."""

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.activity.models import ActivityEventCreate, ActivityType
from app.activity.service import activity_service
from app.database import crud
from app.database.models import SupplierQuote, SupplierQuoteItem
from app.procurement.models import PurchaseOrderCreate, PurchaseOrderItemIn
from app.procurement.service import RequirementLinkError, SupplierNotFoundError, procurement_service

CENT = Decimal("0.01")
Money = Annotated[Decimal, Field(ge=0, le=100_000_000, decimal_places=2, allow_inf_nan=False)]


class SupplierQuoteNotFound(Exception):
    pass


class SupplierQuoteState(Exception):
    pass


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SupplierQuoteItemIn(_In):
    material_requirement_id: uuid.UUID | None = None
    description: str = Field(min_length=1, max_length=500)
    quantity: Annotated[Decimal, Field(gt=0, le=1_000_000, decimal_places=4, allow_inf_nan=False)]
    unit: str = Field(min_length=1, max_length=20)
    unit_cost: Annotated[Decimal, Field(ge=0, le=100_000_000, decimal_places=4, allow_inf_nan=False)]


class SupplierQuoteIn(_In):
    supplier_name: str = Field(min_length=1, max_length=200)
    supplier_id: uuid.UUID | None = None
    reference: str | None = Field(default=None, max_length=120)
    valid_until: date | None = None
    lead_time_days: int | None = Field(default=None, ge=0, le=730)
    currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    vat_rate: Annotated[Decimal, Field(ge=0, le=1, decimal_places=4)] = Decimal("0.2")
    delivery_charge: Money = Decimal(0)
    notes: str | None = Field(default=None, max_length=2000)
    items: list[SupplierQuoteItemIn] = Field(min_length=1, max_length=200)


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


class SupplierQuoteService:
    def _items(self, db: Session, quote_id) -> list[SupplierQuoteItem]:
        return list(db.scalars(select(SupplierQuoteItem).where(SupplierQuoteItem.supplier_quote_id == quote_id).order_by(SupplierQuoteItem.position)))

    def _project(self, db, project_id, tenant_id):
        project = crud.get_project_by_id(db, project_id, tenant_id)
        if project is None:
            raise SupplierQuoteNotFound("Project not found")
        return project

    def record(self, db: Session, project_id, tenant_id, user_id, data: SupplierQuoteIn) -> dict:
        project = self._project(db, project_id, tenant_id)
        if data.supplier_id is not None and crud.get_catalogue_supplier_by_id(db, data.supplier_id) is None:
            raise SupplierNotFoundError(data.supplier_id)
        procurement_service._validate_requirement_links(db, tenant_id, project_id, data.items)
        row = SupplierQuote(id=uuid.uuid4(), tenant_id=tenant_id, project_id=project_id, status="received", created_by_user_id=user_id,
                            **{**data.model_dump(exclude={"items"}), "currency": data.currency or project.currency})
        db.add(row)
        db.flush()
        db.add_all(SupplierQuoteItem(id=uuid.uuid4(), tenant_id=tenant_id, supplier_quote_id=row.id, position=n, **i.model_dump()) for n, i in enumerate(data.items))
        activity_service.log(ActivityEventCreate(type=ActivityType.SUPPLIER_QUOTE_RECORDED, title="Supplier quote recorded",
                                                 description=f"{project.name} — {data.supplier_name}"), tenant_id=tenant_id, db=db)
        db.commit()
        return next(q for q in self.compare(db, project_id, tenant_id)["quotes"] if q["id"] == row.id)

    def compare(self, db: Session, project_id, tenant_id) -> dict:
        """Quotes side by side. A quote only competes on price when it covers
        every open requirement in full, in the project's currency, and is still
        valid. Nothing is chosen here."""
        project = self._project(db, project_id, tenant_id)
        needs = {r.id: r for r in crud.list_material_requirements_by_project(db, project_id, tenant_id) if r.status in {"planned", "required"}}
        quotes = []
        for q in db.scalars(select(SupplierQuote).where(SupplierQuote.project_id == project_id, SupplierQuote.tenant_id == tenant_id).order_by(SupplierQuote.created_at)):
            items = self._items(db, q.id)
            net = sum((_money(i.quantity * i.unit_cost) for i in items), Decimal(0)) + q.delivery_charge
            vat = _money(net * q.vat_rate)
            issues = []
            for rid, need in needs.items():
                offered = [i for i in items if i.material_requirement_id == rid]
                if not offered:
                    issues.append(f"Does not include {need.description}")
                elif need.unit and any(i.unit.lower() != need.unit.lower() for i in offered):
                    issues.append(f"{need.description}: quoted in {offered[0].unit}, needed in {need.unit}")
                elif need.required_quantity is not None and sum(i.quantity for i in offered) < Decimal(str(need.required_quantity)):
                    issues.append(f"{need.description}: {sum(i.quantity for i in offered):f} quoted, {need.required_quantity:g} needed")
            if q.currency != project.currency:
                issues.append(f"Priced in {q.currency}, not {project.currency}")
            if q.valid_until is not None and q.valid_until < date.today():
                issues.append("Expired")
            quotes.append({
                **{k: getattr(q, k) for k in ("id", "supplier_name", "supplier_id", "reference", "valid_until", "lead_time_days", "currency", "vat_rate",
                                              "delivery_charge", "notes", "status", "purchase_order_id", "created_at")},
                "items": [{**{k: getattr(i, k) for k in ("material_requirement_id", "description", "quantity", "unit", "unit_cost")},
                           "line_total": _money(i.quantity * i.unit_cost)} for i in items],
                "net": net, "vat": vat, "total": net + vat, "issues": issues, "comparable": not issues and q.status == "received",
            })
        fair = [q for q in quotes if q["comparable"]]
        return {
            "project_id": project_id, "currency": project.currency, "open_requirements": len(needs), "quotes": quotes,
            "lowest_comparable_id": min(fair, key=lambda q: q["net"])["id"] if len(fair) > 1 else None,
        }

    def select(self, db: Session, quote_id, tenant_id, user_id):
        """Creates a DRAFT purchase order. Approval and ordering stay with a
        person who has financial authority."""
        q = db.scalar(select(SupplierQuote).where(SupplierQuote.id == quote_id, SupplierQuote.tenant_id == tenant_id)
                      .with_for_update().execution_options(populate_existing=True))
        if q is None:
            raise SupplierQuoteNotFound("Supplier quote not found")
        project = self._project(db, q.project_id, tenant_id)
        problem = None
        if q.status != "received":
            problem = "This supplier quote has already been used"
        elif q.valid_until is not None and q.valid_until < date.today():
            problem = "This supplier quote has expired. Record the renewed quote first"
        elif q.currency != project.currency:
            problem = f"This quote is in {q.currency} and the project is in {project.currency}"
        if problem:
            db.rollback()
            raise SupplierQuoteState(problem)
        items = [PurchaseOrderItemIn(description=i.description, material_requirement_id=i.material_requirement_id, quantity=float(i.quantity),
                                     unit=i.unit, unit_cost=float(i.unit_cost)) for i in self._items(db, q.id)]
        if q.delivery_charge:
            items.append(PurchaseOrderItemIn(description="Delivery", quantity=1, unit="item", unit_cost=float(q.delivery_charge)))
        # Marked used inside the transaction that creates the PO, so a second
        # click waits for this lock and is then refused.
        q.status = "selected"
        try:
            po = procurement_service.create_purchase_order(db, tenant_id, user_id, PurchaseOrderCreate(
                project_id=q.project_id, supplier_id=q.supplier_id, vat_rate=float(q.vat_rate), items=items,
                notes=f"From {q.supplier_name} quote {q.reference or ''}".strip()))
        except Exception:
            db.rollback()
            raise
        q.purchase_order_id = po.id
        activity_service.log(ActivityEventCreate(type=ActivityType.SUPPLIER_QUOTE_SELECTED, title="Supplier quote selected",
                                                 description=f"{q.supplier_name} — draft {po.reference}"), tenant_id=tenant_id, db=db)
        db.commit()
        return po


supplier_quote_service = SupplierQuoteService()
__all__ = ["RequirementLinkError", "SupplierQuoteIn", "SupplierQuoteNotFound", "SupplierQuoteState", "supplier_quote_service"]
