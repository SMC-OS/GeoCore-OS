"""Company-wide money: totals by currency, a period view and CSV export."""

import csv
import io
from collections import defaultdict
from datetime import date

from app.financials.position import OPEN_PO, ZERO

SUMMARY = [
    ("contract_net", lambda p: p["contract"]["revised"]["net"] if p["contract"]["revised"] else None),
    ("invoiced_net", lambda p: p["sales"]["invoiced_net"]), ("invoiced_total", lambda p: p["sales"]["invoiced_total"]),
    ("received", lambda p: p["sales"]["received"]), ("outstanding", lambda p: p["sales"]["outstanding"]), ("overdue", lambda p: p["sales"]["overdue"]),
    ("still_to_invoice", lambda p: p["sales"]["still_to_invoice"]), ("estimated_cost", lambda p: p["costs"]["estimated"]),
    ("committed_cost", lambda p: p["costs"]["committed"]), ("incurred_cost", lambda p: p["costs"]["incurred"]), ("forecast_cost", lambda p: p["costs"]["forecast"]),
    ("paid_to_suppliers", lambda p: p["costs"]["paid"]), ("owed_to_suppliers", lambda p: p["costs"]["owed_to_suppliers"]),
    ("forecast_profit", lambda p: p["profit"]["forecast"]["profit"]),
]


def row(p: dict) -> dict:
    return {"project_id": p["project_id"], "project": p["project"], "customer_id": p["customer_id"], "customer": p["customer"], "currency": p["currency"],
            **{k: get(p) for k, get in SUMMARY}, "forecast_margin_percent": p["profit"]["forecast"]["margin_percent"], "complete": p["complete"], "missing": p["missing"]}


def totals(rows: list[dict]) -> list[dict]:
    """Never adds two currencies together, and says how many jobs a total leaves out."""
    groups = defaultdict(list)
    for r in rows:
        groups[r["currency"]].append(r)
    return [{"currency": c, "projects": len(g), "incomplete_projects": sum(not r["complete"] for r in g),
             **{k: sum((r[k] for r in g if r[k] is not None), ZERO) for k, _ in SUMMARY},
             "unknown": {k: n for k, _ in SUMMARY if (n := sum(r[k] is None for r in g))}} for c, g in sorted(groups.items())]


def period(positions: list[dict], start: date | None, end: date | None) -> list[dict]:
    """What happened month by month, from the dates on the records."""
    months = defaultdict(lambda: {"invoiced_net": ZERO, "received": ZERO, "supplier_invoices_net": ZERO, "paid": ZERO})

    def add(p, when, key, amount):
        if when and (start is None or when >= start) and (end is None or when <= end):
            months[p["currency"], f"{when:%Y-%m}"][key] += amount

    for p in positions:
        for i in p["invoices"]:
            add(p, i["issued_on"], "invoiced_net", i["net"])
        for c in p["credit_notes"]:
            add(p, c["issued_on"], "invoiced_net", -c["net"])
        for b in p["supplier_invoices"]:
            add(p, b["invoice_date"], "supplier_invoices_net", b["net"])
        for c in p["supplier_credits"]:
            add(p, c["invoice_date"], "supplier_invoices_net", -c["net"])
        for x in p["payments"]:
            add(p, x["paid_on"], "received" if x["direction"] == "in" else "paid", x["amount"] if x["kind"] == "payment" else -x["amount"])
    return [{"currency": c, "month": m, **v} for (c, m), v in sorted(months.items())]


def supplier_exposure(positions: list[dict], facts) -> list[dict]:
    out = defaultdict(lambda: {"committed_net": ZERO, "owed": ZERO, "open_orders": 0})
    for p, f in zip(positions, facts):
        status = {o.id: o.status for o in f.orders}
        for x in p["cost_lines"]:
            if x["committed"] > 0:
                e = out[p["currency"], (x["supplier"] or "Supplier not recorded").strip()]
                e["committed_net"] += x["committed"]
                e["open_orders"] += status.get(x["id"]) in OPEN_PO
        for b in p["supplier_invoices"]:
            if b["balance"] > 0:
                out[p["currency"], b["supplier"].strip()]["owed"] += b["balance"]
    return [{"currency": c, "supplier": s, **v} for (c, s), v in sorted(out.items(), key=lambda kv: -(kv[1]["committed_net"] + kv[1]["owed"]))]


def _cell(value):
    if value is None:
        return "unknown"
    text = "; ".join(value) if isinstance(value, list) else str(value)
    # A name such as "=cmd()" must open in a spreadsheet as text.
    return "'" + text if isinstance(value, (str, list)) and text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def to_csv(rows: list[dict]) -> str:
    out = io.StringIO()
    fields = ["project", "customer", "currency", *[k for k, _ in SUMMARY], "forecast_margin_percent", "complete", "missing"]
    writer = csv.writer(out)
    writer.writerow(fields)
    writer.writerows([[_cell(r[k]) for k in fields] for r in rows])
    return out.getvalue()
