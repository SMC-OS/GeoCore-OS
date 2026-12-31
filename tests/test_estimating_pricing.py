"""Commercial stage. Expected figures are worked by hand."""

from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from app.estimating.pricing import PricingRequest, price


def run(**data):
    return price(PricingRequest(**data))


def cost(category="material", unit_cost=100, **extra):
    return {"category": category, "description": category, "unit_cost": unit_cost, **extra}


def test_full_breakdown():
    r = run(costs=[cost(unit_cost="650", quantity=2), cost("fabrication", "480"), cost("installation", "220.50")],
            selling_price="3200", charges=[{"description": "Remove old worktops", "amount": "150"}],
            discount_percent=5, discount_fixed="50")
    c, i = r["customer"], r["internal"]
    # 3350 - 167.50 - 50 = 3132.50; VAT 626.50
    assert (c["subtotal"], c["discount"], c["net"], c["vat"], c["total"]) == ("3350.00", "217.50", "3132.50", "626.50", "3759.00")
    # 1300 + 480 + 220.50 = 2000.50; 3132.50 - 2000.50 = 1132; /3132.50 = 36.14%
    assert (i["total_cost"], i["gross_profit"], i["margin_percent"]) == ("2000.50", "1132.00", "36.14")


def test_missing_cost_is_unknown_not_zero():
    i = run(costs=[cost(), cost("transport", None)], selling_price=500)["internal"]
    assert i["known_cost"] == "100.00" and i["missing_costs"] == ["transport"]
    assert i["total_cost"] is i["gross_profit"] is i["margin_percent"] is None
    assert i["by_category"] == {"material": "100.00", "transport": None}


def test_no_costs_entered_gives_no_margin():
    assert run(selling_price=500)["internal"]["gross_profit"] is None


def test_no_price_is_ever_invented():
    c = run(costs=[cost()])["customer"]
    assert c["pricing_pending"] and c["total"] is None and c["net"] is None


def test_customer_section_never_contains_internal_figures():
    c = run(costs=[cost(unit_cost="123.45")], selling_price=500)["customer"]
    assert "123.45" not in str(c) and not {"cost", "margin_percent", "gross_profit"} & set(c)


def test_half_up_rounding():
    assert run(selling_price="0.125", vat_rate=0)["customer"]["net"] == "0.13"
    assert run(selling_price="10.025", vat_rate="0.2")["customer"]["vat"] == "2.01"  # 10.03 x 0.2 = 2.006


@pytest.mark.parametrize("stages,amounts", [
    ([{"label": "Deposit", "percent": 50}, {"label": "Balance"}], ["600.00", "600.00"]),
    ([{"label": "Deposit", "amount": "250"}, {"label": "Template", "percent": 25}, {"label": "Balance"}], ["250.00", "300.00", "650.00"]),
])
def test_stages(stages, amounts):
    c = run(selling_price=1000, stages=stages)["customer"]
    assert [s["total"] for s in c["stages"]] == amounts


@pytest.mark.parametrize("amount", ["100.005", "99.995", "0.014"])
def test_a_fixed_stage_is_rounded_before_the_balance_is_worked_out(amount):
    c = run(selling_price=200, vat_rate=0, stages=[{"label": "Deposit", "amount": amount}, {"label": "Balance"}])["customer"]
    assert sum(D(s["total"]) for s in c["stages"]) == D(c["total"]) == D("200.00")


def test_stage_pennies_always_reconcile():
    stages = [{"label": str(n), "percent": p} for n, p in enumerate(["33.33", "33.33", "33.34"])]
    for pennies in range(1, 400, 7):
        c = run(selling_price=D(pennies) / 100, stages=stages)["customer"]
        for field in ("net", "vat", "total"):
            assert sum(D(s[field]) for s in c["stages"]) == D(c[field])


@pytest.mark.parametrize("data", [
    {"selling_price": -1}, {"selling_price": "NaN"}, {"selling_price": 100, "discount_percent": 101},
    {"selling_price": 100, "discount_percent": 60, "discount_fixed": 60}, {"selling_price": 100, "vat_rate": 20},
    {"selling_price": 100, "stages": [{"label": "a", "percent": 50}]},
    {"selling_price": 100, "stages": [{"label": "a", "amount": 500}, {"label": "b"}]},
    {"selling_price": 100, "stages": [{"label": "a"}, {"label": "b", "percent": 10}]},
    {"selling_price": 100, "stages": [{"label": "a", "percent": 10, "amount": 1}, {"label": "b"}]},
    {"selling_price": 100, "costs": [{"category": "profit", "description": "x"}]},
])
def test_refused(data):
    with pytest.raises(ValidationError):
        run(**data)
