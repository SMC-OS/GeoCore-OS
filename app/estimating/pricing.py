"""Commercial stage between take-off and quote review. Pure, decimal, no database.

The contractor sets every figure. Nothing here holds, looks up or suggests a
market price. Internal costs and margins are returned under `internal` and the
customer's price under `customer`; only `customer` may reach a document.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CENT = Decimal("0.01")
CostCategory = Literal["material", "fabrication", "labour", "transport", "installation", "subcontractor", "other"]
MAX_MONEY = Decimal(100_000_000)
Money = Annotated[Decimal, Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)]
Percent = Annotated[Decimal, Field(ge=0, le=100, allow_inf_nan=False)]


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CostLine(_Strict):
    category: CostCategory
    description: str = Field(min_length=1, max_length=300)
    quantity: Annotated[Decimal, Field(gt=0, le=Decimal(1_000_000), allow_inf_nan=False)] = Decimal(1)
    unit: str = Field(default="item", min_length=1, max_length=20)
    # None = not known yet. It is reported as missing, never counted as zero.
    unit_cost: Money | None = None


class Charge(_Strict):
    """An extra the customer sees and pays for, e.g. removal of old worktops."""

    description: str = Field(min_length=1, max_length=300)
    amount: Money


class Stage(_Strict):
    """A payment stage: a percentage, a fixed amount, or neither (= the balance)."""

    label: str = Field(min_length=1, max_length=120)
    due: str | None = Field(default=None, max_length=200)
    percent: Annotated[Decimal, Field(gt=0, le=100, allow_inf_nan=False)] | None = None
    amount: Annotated[Decimal, Field(gt=0, le=MAX_MONEY, allow_inf_nan=False)] | None = None

    @model_validator(mode="after")
    def _one_basis(self):
        if self.percent is not None and self.amount is not None:
            raise ValueError("A payment stage is either a percentage or an amount, not both")
        return self


class PricingRequest(_Strict):
    costs: list[CostLine] = Field(default_factory=list, max_length=200)
    # Net of VAT. None keeps the quote as an unpriced draft.
    selling_price: Money | None = None
    charges: list[Charge] = Field(default_factory=list, max_length=50)
    discount_percent: Percent = Decimal(0)
    discount_fixed: Money = Decimal(0)
    vat_rate: Annotated[Decimal, Field(ge=0, le=1, allow_inf_nan=False)] = Decimal("0.20")
    stages: list[Stage] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def _consistent(self):
        price(self)
        return self


def split_stages(stages: list[Stage], total: Decimal, vat: Decimal) -> list[dict]:
    """Stage amounts that always add up to exactly `total`, with VAT split so
    the stage VAT adds up to exactly `vat`."""
    if not stages:
        return []
    balance = [i for i, s in enumerate(stages) if s.percent is None and s.amount is None]
    if len(balance) > 1:
        raise ValueError("Only one payment stage can be the balance")
    if balance and balance[0] != len(stages) - 1:
        raise ValueError("The balance must be the last payment stage")
    amounts = [money(s.amount) if s.amount is not None else money(total * s.percent / 100) if s.percent else None for s in stages]
    if balance:
        amounts[-1] = total - sum(amounts[:-1], Decimal(0))
        if amounts[-1] < 0:
            raise ValueError("The payment stages add up to more than the total")
    elif all(s.percent is not None for s in stages):
        if sum(s.percent for s in stages) != 100:
            raise ValueError("Payment stage percentages must add up to 100%, or end with a balance stage")
        amounts[-1] = total - sum(amounts[:-1], Decimal(0))  # absorbs the odd penny
    elif sum(amounts, Decimal(0)) != total:
        raise ValueError("The payment stages do not add up to the total; end with a balance stage")
    rows, running, vat_done = [], Decimal(0), Decimal(0)
    for stage, amount in zip(stages, amounts):
        running += amount
        vat_to_date = money(vat * running / total) if total else Decimal(0)
        stage_vat = vat_to_date - vat_done
        vat_done = vat_to_date
        rows.append({
            "label": stage.label, "due": stage.due, "percent": str(stage.percent) if stage.percent else None,
            "net": str(money(amount - stage_vat)), "vat": str(money(stage_vat)), "total": str(money(amount)),
        })
    return rows


def price(data: PricingRequest) -> dict:
    lines, by_category, missing, known = [], {}, [], Decimal(0)
    for line in data.costs:
        total = None if line.unit_cost is None else money(line.quantity * line.unit_cost)
        lines.append({
            "category": line.category, "description": line.description, "quantity": str(line.quantity),
            "unit": line.unit, "unit_cost": None if line.unit_cost is None else str(line.unit_cost),
            "total": None if total is None else str(total),
        })
        if total is None:
            missing.append(line.description)
            by_category[line.category] = None
        else:
            known += total
            if line.category not in by_category:
                by_category[line.category] = total
            elif by_category[line.category] is not None:
                by_category[line.category] += total
    complete = bool(lines) and not missing

    customer: dict = {
        "pricing_pending": data.selling_price is None, "vat_rate": str(data.vat_rate),
        "charges": [{"description": c.description, "amount": str(money(c.amount))} for c in data.charges],
        "discount_percent": str(data.discount_percent), "discount_fixed": str(money(data.discount_fixed)),
        "subtotal": None, "discount": None, "net": None, "vat": None, "total": None, "stages": [],
    }
    net = None
    if data.selling_price is not None:
        subtotal = money(data.selling_price) + sum((money(c.amount) for c in data.charges), Decimal(0))
        discount = money(subtotal * data.discount_percent / 100) + money(data.discount_fixed)
        if discount > subtotal:
            raise ValueError("The discount is larger than the price")
        net = subtotal - discount
        vat = money(net * data.vat_rate)
        customer.update(subtotal=str(subtotal), discount=str(discount), net=str(net), vat=str(vat), total=str(net + vat),
                        stages=split_stages(data.stages, net + vat, vat))
    profit = net - known if net is not None and complete else None
    return {
        "customer": customer,
        "internal": {
            "costs": lines, "missing_costs": missing, "costs_complete": complete,
            "by_category": {k: None if v is None else str(v) for k, v in by_category.items()},
            "known_cost": str(known), "total_cost": str(known) if complete else None,
            "gross_profit": None if profit is None else str(profit),
            "margin_percent": None if profit is None or not net else str(money(profit / net * 100)),
        },
    }
