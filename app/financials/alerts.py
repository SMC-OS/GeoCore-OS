"""Read-only warnings about money. Each one says what triggered it, the sum it
is based on, the records behind it, what is not known, and what to do. Nothing
here changes a record; a person decides."""

from datetime import date, timedelta
from decimal import Decimal

from app.estimating.pricing import money
from app.financials.position import OPEN_PO, ZERO, Facts, D

LOW_MARGIN = Decimal(15)       # same threshold as the existing margin-risk rule
MARGIN_DROP = Decimal(5)       # percentage points
OVERSPEND = Decimal("1.10")    # 10% over the estimate for one category


def _alert(pos, code, severity, title, trigger, calculation, records, action):
    return {"code": code, "severity": severity, "title": title, "project_id": pos["project_id"], "project": pos["project"], "currency": pos["currency"],
            "trigger": trigger, "calculation": calculation, "records": records, "missing": pos["missing"], "action": action}


def project_alerts(f: Facts, pos: dict, today: date) -> list[dict]:
    out, costs, profit = [], pos["costs"], pos["profit"]
    add = lambda *a: out.append(_alert(pos, *a))  # noqa: E731
    cost_records = [{"type": x["source"], "id": x["id"], "label": x["reference"], "amount": x["incurred"] + x["committed"] + x["budgeted"]} for x in pos["cost_lines"]]
    now, planned = profit["forecast"]["margin_percent"], profit["estimated"]["margin_percent"]
    net = pos["contract"]["revised"]["net"] if pos["contract"]["revised"] else None
    if now is not None and now < LOW_MARGIN:
        add("low_margin", "high", "Low forecast margin", f"Forecast margin is {now}%, below {LOW_MARGIN}%",
            f"({net} contract - {costs['forecast']} forecast cost) / {net} = {now}%", cost_records, "Review the largest costs and any unbilled extra work")
    if now is not None and planned is not None and planned - now >= MARGIN_DROP:
        add("margin_falling", "medium", "Margin is falling", f"The margin fell from {planned}% when quoted to {now}%",
            f"{planned}% - {now}% = {planned - now} points", cost_records, "Compare actual costs with the estimate line by line")
    if costs["variance"] is not None and costs["variance"] > 0:
        add("over_budget", "high" if costs["forecast"] > costs["estimated"] * OVERSPEND else "medium", "Over budget",
            f"Forecast cost is {costs['variance']} over the estimate", f"{costs['forecast']} forecast - {costs['estimated']} estimated = {costs['variance']}",
            cost_records, "Check whether the extra cost can be charged as a variation")
    for c in costs["categories"]:
        if c["estimated"] is not None and c["forecast"] > c["estimated"] * OVERSPEND:
            add(f"{c['category']}_cost_up", "medium", f"{c['category'].capitalize()} cost is higher than expected",
                f"{c['category'].capitalize()} is more than 10% over its estimate", f"{c['forecast']} forecast against {c['estimated']} estimated",
                [r for r, x in zip(cost_records, pos["cost_lines"]) if x["category"] == c["category"]], "Check these orders and invoices against the quote")
    if pos["missing"]:
        add("missing_information", "low", "Some costs are not known", pos["missing"][0], f"{len(pos['missing'])} thing(s) missing", [], "Add the missing records so the profit can be trusted")

    bills = pos["supplier_invoices"]
    for n, a in enumerate(bills):
        for b in bills[n + 1:]:
            if a["supplier"].strip().lower() == b["supplier"].strip().lower() and a["total"] == b["total"] and abs((a["invoice_date"] - b["invoice_date"]).days) <= 30:
                add("possible_duplicate", "medium", "Possible duplicate supplier invoice", f"{a['number']} and {b['number']} are from {a['supplier']} for the same amount",
                    f"{a['total']} = {b['total']}, {abs((a['invoice_date'] - b['invoice_date']).days)} day(s) apart",
                    [{"type": "supplier_invoice", "id": x["id"], "label": x["number"], "amount": x["total"]} for x in (a, b)], "Check both documents and void one if it was entered twice")
        for c in f.costs:
            if c.purchase_order_id is None and c.state == "actual" and a["cost_entry_id"] != c.id and D(c.total_cost) == a["net"] and a["net"] > 0 and not any(
                    x["cost_entry_id"] == c.id for x in bills):
                add("possible_duplicate", "medium", "Cost may be counted twice", f"'{c.description}' and invoice {a['number']} are the same amount",
                    f"{D(c.total_cost)} = {a['net']}", [{"type": "cost_entry", "id": c.id, "label": c.description, "amount": D(c.total_cost)},
                                                        {"type": "supplier_invoice", "id": a["id"], "label": a["number"], "amount": a["net"]}],
                    "If they are the same cost, void the invoice and record it again linked to the cost")
    for i in pos["invoices"]:
        if i["overdue"]:
            add("customer_overdue", "high", "Customer payment is overdue", f"{i['number']} was due on {i['due_date']}",
                f"{i['total']} - {i['credited']} credited - {i['paid']} paid + {i['refunded']} refunded = {i['balance']}, {(today - i['due_date']).days} day(s) late",
                [{"type": "customer_invoice", "id": i["id"] or i["quote_id"], "label": i["number"], "amount": i["balance"]}], "Contact the customer")
    for b in bills:
        if b["overdue"]:
            add("supplier_overdue", "medium", "Supplier payment is overdue", f"{b['number']} from {b['supplier']} was due on {b['due_date']}", f"{b['balance']} is still owed",
                [{"type": "supplier_invoice", "id": b["id"], "label": b["number"], "amount": b["balance"]}], "Pay it or agree a new date with the supplier")
    for o in f.orders:
        if o.status in OPEN_PO and o.expected_delivery_date and o.expected_delivery_date < today:
            add("late_delivery", "high", "Material is late", f"{o.reference} was expected on {o.expected_delivery_date}", f"{(today - o.expected_delivery_date).days} day(s) late",
                [{"type": "purchase_order", "id": o.id, "label": o.reference, "amount": D(o.subtotal)}], "Call the supplier and check the fabrication date")
    for v in pos["variations"]:
        if not v["invoiced"] and v["total"] > 0 and pos["sales"]["still_to_invoice"] > 0:
            add("unbilled_variation", "medium", "Approved variation is not invoiced", f"{v['reference']} is approved and has no invoice", f"{v['total']} including VAT",
                [{"type": "variation", "id": v["id"], "label": v["reference"], "amount": v["total"]}], "Create an invoice for it")
    return out


def cash_forecast(positions: list[dict], facts: list[Facts], today: date, weeks: int = 12) -> dict:
    """Dated money in and out by currency. The bank balance is not known here,
    so this shows movement, not what will be in the bank."""
    result = {}
    for pos, f in zip(positions, facts):
        c = result.setdefault(pos["currency"], {
            "weeks": [{"from": today + timedelta(days=7 * n), "in": ZERO, "out": ZERO} for n in range(weeks)], "overdue_in": ZERO, "overdue_out": ZERO,
            "later_in": ZERO, "later_out": ZERO, "undated_in": ZERO, "undated_out": ZERO, "records": []})

        def place(side, amount, due, kind, id_, label):
            if amount <= 0:
                return
            c["records"].append({"type": kind, "id": id_, "label": label, "side": side, "amount": amount, "due": due})
            if due is None:
                c[f"undated_{side}"] += amount
            elif due < today:
                c[f"overdue_{side}"] += amount
            elif (n := (due - today).days // 7) < weeks:
                c["weeks"][n][side] += amount
            else:
                c[f"later_{side}"] += amount

        for i in pos["invoices"]:
            place("in", i["balance"], i["due_date"], "customer_invoice", i["id"] or i["quote_id"], i["number"])
        for b in pos["supplier_invoices"]:
            place("out", b["balance"], b["due_date"], "supplier_invoice", b["id"], b["number"])
        orders = {o.id: o for o in f.orders}
        for x in pos["cost_lines"]:
            if x["committed"] > 0:
                o = orders.get(x["id"])
                # Committed cost excludes VAT in the ledger; the cash will not.
                gross = money(x["committed"] * (1 + Decimal(str(o.vat_rate)))) if o else x["committed"]
                place("out", gross, None, x["source"], x["id"], x["reference"])
    for c in result.values():
        running = lowest = ZERO
        # Late money in is not assumed to arrive; late money out is owed now.
        running -= c["overdue_out"]
        lowest = running
        for w in c["weeks"]:
            running += w["in"] - w["out"]
            w["cumulative"] = running
            lowest = min(lowest, running)
        c["lowest"] = lowest
    return result


def cash_alerts(forecast: dict) -> list[dict]:
    return [{
        "code": "cash_shortfall", "severity": "high", "title": "More money is due out than in", "project_id": None, "project": None, "currency": currency,
        "trigger": f"In the next {len(c['weeks'])} weeks, payments due out get ahead of payments due in by {-c['lowest']}",
        "calculation": f"Lowest running total of dated money in minus money out, starting with {c['overdue_out']} already overdue to suppliers",
        "records": [r for r in c["records"] if r["side"] == "out" and r["due"] is not None],
        "missing": ["GeoCore does not know your bank balance", f"{c['overdue_in']} of overdue customer money is not counted as coming in",
                    f"{c['undated_out']} is committed to suppliers without a payment date"],
        "action": "Check your bank balance, chase overdue invoices, or agree later dates with suppliers",
    } for currency, c in forecast.items() if c["lowest"] < 0]
