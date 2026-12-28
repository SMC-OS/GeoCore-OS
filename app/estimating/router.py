"""Stone take-off and costing. Internal: Owner and Staff only. No customer or
portal route may import from here."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth.dependencies import require_billing_access, require_role
from app.auth.models import UserRole
from app.database.database import get_db
from app.database.models import User
from app.estimating.geometry import TakeoffSpec, calculate
from app.estimating.pricing import PricingRequest, price
from app.estimating.service import estimating_service
from app.quotes.service import CustomerNotFoundError, QuoteEditStateError, QuoteNotFoundError

router = APIRouter(tags=["estimating"], dependencies=[Depends(require_billing_access)])
_team = require_role(UserRole.OWNER, UserRole.STAFF)


class EstimateSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    takeoff: TakeoffSpec
    pricing: PricingRequest


class EstimateQuoteCreate(EstimateSave):
    customer_id: uuid.UUID
    site_address_line1: str = Field(min_length=1, max_length=500)
    postcode: str = Field(min_length=1, max_length=20)


class EstimateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    quote_id: uuid.UUID
    version: int
    spec: dict
    takeoff: dict
    pricing: dict
    costing: dict
    created_by_user_id: uuid.UUID | None
    created_at: datetime


def _save(db, user, **kwargs):
    try:
        _, estimate = estimating_service.save(db, user.tenant_id, user.id, **kwargs)
        return estimate
    except QuoteNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Quote not found")
    except CustomerNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Customer not found")
    except QuoteEditStateError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))


@router.post("/estimating/takeoff")
def preview_takeoff(data: TakeoffSpec, current_user: User = Depends(_team)):
    """Quantities only. Nothing is saved."""
    return calculate(data)


@router.post("/estimating/price")
def preview_price(data: PricingRequest, current_user: User = Depends(_team)):
    """Costs, margin and customer price. Nothing is saved."""
    return price(data)


@router.post("/estimating/quotes", response_model=EstimateOut, status_code=status.HTTP_201_CREATED)
def create_quote_from_estimate(data: EstimateQuoteCreate, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    return _save(db, current_user, spec=data.takeoff, pricing=data.pricing, customer_id=data.customer_id,
                 site_address_line1=data.site_address_line1, postcode=data.postcode)


@router.get("/quotes/{quote_id}/estimates", response_model=list[EstimateOut])
def list_estimates(quote_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    try:
        return estimating_service.list(db, current_user.tenant_id, quote_id)
    except QuoteNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Quote not found")


@router.post("/quotes/{quote_id}/estimates", response_model=EstimateOut, status_code=status.HTTP_201_CREATED)
def save_estimate_version(quote_id: uuid.UUID, data: EstimateSave, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    return _save(db, current_user, spec=data.takeoff, pricing=data.pricing, quote_id=quote_id)
