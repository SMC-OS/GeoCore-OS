"""Turns a take-off plus the contractor's pricing into a stone quote."""

import uuid
from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.activity.models import ActivityEventCreate, ActivityType
from app.activity.service import activity_service
from app.database import crud
from app.database.models import Quote, StoneEstimate
from app.estimating.geometry import MM_PER_UNIT, TakeoffSpec, _Measured, calculate
from app.estimating.pricing import PricingRequest, price
from app.quotes.calculator import summarize_items
from app.quotes.models import ITEM_TYPES
from app.quotes.service import CustomerNotFoundError, QuoteEditStateError, QuoteNotFoundError, quote_service

_CUTOUT_WORDS = {
    "sink_undermount": "undermount sink", "sink_inset": "inset sink", "hob": "hob", "tap": "tap hole", "socket": "socket", "other": "other",
}


def copy_latest_estimate(db: Session, source_quote_id: uuid.UUID, target_quote_id: uuid.UUID, actor_user_id) -> None:
    """A quote revision starts from the measurements of the quote it revises."""
    source = latest_estimate(db, source_quote_id)
    if source is not None:
        db.add(StoneEstimate(tenant_id=source.tenant_id, quote_id=target_quote_id, version=1, spec=source.spec, takeoff=source.takeoff,
                             pricing=source.pricing, costing=source.costing, created_by_user_id=actor_user_id))


def latest_estimate(db: Session, quote_id: uuid.UUID) -> StoneEstimate | None:
    return db.scalar(select(StoneEstimate).where(StoneEstimate.quote_id == quote_id).order_by(StoneEstimate.version.desc()).limit(1))


def _piece_note(piece) -> str | None:
    """What the customer should see about the piece beyond its size."""
    parts = []
    if piece.shape.type != "rectangle":
        parts.append(piece.shape.type.replace("_", "-").capitalize() + " (overall size shown)")
    parts += [f"{c.quantity} x {_CUTOUT_WORDS[c.kind]} cut-out" for c in piece.cutouts]
    if piece.grooves:
        parts.append(f"{piece.grooves.count} drainage grooves")
    parts += [f"{e.profile} edge" for e in piece.edges]
    if piece.mitred_sides or piece.returns:
        parts.append("mitred")
    return "; ".join(dict.fromkeys(parts)) or None


def _quote_result(spec: TakeoffSpec, priced: dict, customer_name: str) -> dict:
    """The dict shape QuoteService persists. Decimals become the columns' own
    float type only here, after all arithmetic is finished."""
    c = priced["customer"]
    materials = {m.key: m for m in spec.materials}
    number = lambda key: None if c[key] is None else float(c[key])  # noqa: E731
    charges = sum(float(x["amount"]) for x in c["charges"])
    stone_price = None if c["subtotal"] is None else round(float(c["subtotal"]) - charges, 2)
    # One percentage can only be printed when it is the whole discount.
    shown_percent = float(c["discount_percent"]) if float(c["discount_percent"]) and not float(c["discount_fixed"]) else None
    rows = []
    for index, piece in enumerate(spec.pieces):
        m, bbox = materials[piece.material], _Measured(piece, MM_PER_UNIT[spec.unit]).bbox
        rows.append({
            "item_type": piece.kind if piece.kind in ITEM_TYPES else "other", "material": m.name,
            "thickness": f"{m.thickness_mm.normalize():f}mm" + (f" {m.finish}" if m.finish else ""), "quantity": piece.quantity,
            "length_mm": float(bbox[0]), "width_mm": float(bbox[1]), "thickness_mm": float(m.thickness_mm), "unit_input": spec.unit,
            "notes": _piece_note(piece), "price_per_slab": None, "slabs": None,
            "line_total": stone_price if index == 0 or stone_price is None else 0.0,
            "catalogue_snapshot": {"source": "manual_job_price", "discount_percent": shown_percent, "label": piece.label},
        })
    result = {"customer": customer_name, **summarize_items(rows)}
    rows += [{
        "line_kind": "other", "item_type": "other", "description": x["description"], "unit": "item", "unit_price": float(x["amount"]),
        "quantity": 1, "line_total": float(x["amount"]), "material": None, "thickness": None, "length_mm": None, "width_mm": None,
        "thickness_mm": None, "unit_input": "mm", "notes": None, "price_per_slab": None, "slabs": None,
    } for x in c["charges"]]
    return {
        **result, "items": rows, "subtotal": number("subtotal"), "discount_amount": number("discount"), "vat_rate": float(c["vat_rate"]),
        "price_before_vat": number("net"), "vat": number("vat"), "total": number("total"), "payment_schedule": c["stages"] or None,
    }


class EstimatingService:
    def save(self, db: Session, tenant_id, actor_user_id, *, spec: TakeoffSpec, pricing: PricingRequest, quote_id=None,
             customer_id=None, site_address_line1=None, postcode=None) -> tuple[Quote, StoneEstimate]:
        """Create a draft quote from an estimate, or add a version to a draft."""
        draft = None
        if quote_id is not None:
            draft = db.scalar(select(Quote).where(Quote.id == quote_id, Quote.tenant_id == tenant_id).with_for_update().execution_options(populate_existing=True))
            if draft is None:
                raise QuoteNotFoundError(quote_id)
            if draft.status != "draft" or draft.quote_kind != "stone":
                raise QuoteEditStateError("Only a draft stone quote can be re-estimated. Create a revision of an approved quote first.")
            if draft.invoice_number and draft.total is not None:
                raise QuoteEditStateError(f"Invoice {draft.invoice_number} has been issued for this quote, so its price cannot change. "
                                          "Approve the quote, then create a revision.")
            customer_id = customer_id or draft.customer_id
            site_address_line1 = site_address_line1 or draft.site_address_line1
            postcode = postcode or draft.site_postcode
        customer = crud.get_customer_by_id(db, customer_id, tenant_id) if customer_id else None
        if customer is None:
            raise CustomerNotFoundError(customer_id)

        takeoff, priced = calculate(spec), price(pricing)
        saved: dict = {}

        def add_version(session: Session, row: Quote) -> None:
            version = (session.scalar(select(func.max(StoneEstimate.version)).where(StoneEstimate.quote_id == row.id)) or 0) + 1
            saved["estimate"] = StoneEstimate(
                tenant_id=tenant_id, quote_id=row.id, version=version, spec=spec.model_dump(mode="json"), takeoff=takeoff,
                pricing=pricing.model_dump(mode="json"), costing=priced, created_by_user_id=actor_user_id,
            )
            session.add(saved["estimate"])
            activity_service.log(
                ActivityEventCreate(type=ActivityType.STONE_ESTIMATE_SAVED, title="Stone estimate saved",
                                    description=f"Quote {row.id} — estimate version {version}"),
                tenant_id=tenant_id, db=session,
            )

        header = SimpleNamespace(customer=customer.name, customer_id=customer.id, site_address_line1=site_address_line1, postcode=postcode)
        try:
            out = quote_service.save_stone(
                db, header, _quote_result(spec, priced, customer.name), tenant_id, replace=draft, before_commit=add_version
            )
        except Exception:
            db.rollback()
            raise
        db.refresh(saved["estimate"])
        return crud.get_quote_by_id(db, out["id"], tenant_id), saved["estimate"]

    def list(self, db: Session, tenant_id, quote_id) -> list[StoneEstimate]:
        if crud.get_quote_by_id(db, quote_id, tenant_id) is None:
            raise QuoteNotFoundError(quote_id)
        return list(db.scalars(
            select(StoneEstimate).where(StoneEstimate.quote_id == quote_id, StoneEstimate.tenant_id == tenant_id)
            .order_by(StoneEstimate.version.desc())
        ))


estimating_service = EstimatingService()
