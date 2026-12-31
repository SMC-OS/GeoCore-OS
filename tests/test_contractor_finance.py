"""Invoices, payments and the project position. Expected figures are worked out
by hand in the comments, not taken from the code under test.

The job: 2,000 net + 400 VAT = 2,400, half as deposit. Estimated cost: 2 slabs
at 400 (material 800) and 350 fabrication = 1,150, so 850 profit, 42.5%."""

import csv
import io
import threading
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pypdf
import pytest

from app.database.database import SessionLocal
from app.database.models import CustomerInvoice, Payment, PurchaseOrder
from app.financials.money import PaymentIn, money_service
from tests.ops_helpers import Workspace, quote_from_estimate

TODAY = date.today()


@pytest.fixture()
def db():
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture()
def ws(client, db):
    workspace = Workspace(db, client, "Fin")
    workspace.can_invoice()
    yield workspace
    workspace.close()


@pytest.fixture()
def quote(ws):
    q = quote_from_estimate(ws)["quote_id"]
    ws.post(f"/quotes/{q}/approve", expect=200)
    return q


@pytest.fixture()
def job(ws, quote):
    return ws.post(f"/quotes/{quote}/handoff", expect=200)["id"]


def pos(ws, job):
    return ws.get(f"/projects/{job}/financials/position")


def key():
    return uuid.uuid4().hex


def invoice(ws, job, expect=201, **basis):
    made = ws.post(f"/projects/{job}/invoices", basis, expect=expect)
    return ws.post(f"/invoices/{made['id']}/issue", expect=200) if expect == 201 else made


def pay(ws, job, amount, expect=201, **target):
    return ws.post(f"/projects/{job}/payments", {"amount": amount, "paid_on": str(TODAY), "idempotency_key": key(), **target}, expect=expect)


def bill(ws, job, net, number, expect=201, **over):
    return ws.post(f"/projects/{job}/supplier-invoices", {
        "supplier_name": "Alpha Stone", "number": number, "net": net, "vat": str(Decimal(net) / 5), "invoice_date": str(TODAY), **over}, expect=expect)


def order(ws, job, unit_cost=400, quantity=2):
    po = ws.post("/purchase-orders", {"project_id": job, "vat_rate": 0.2, "items": [{"description": "Quartz slab", "quantity": quantity, "unit": "slab", "unit_cost": unit_cost}]})
    ws.post(f"/purchase-orders/{po['id']}/approve", expect=200)
    return ws.post(f"/purchase-orders/{po['id']}/order", expect=200)


def variation(ws, job, price=300):
    v = ws.post(f"/projects/{job}/variations", {"title": "Extra upstand", "vat_rate": 0.2, "items": [{"description": "Upstand", "quantity": 1, "unit": "item", "unit_price": price}]})
    ws.post(f"/variations/{v['id']}/send", expect=200)
    ws.post(f"/variations/{v['id']}/approve", expect=200)
    return v["id"]


# --- invoices and payments -------------------------------------------------


def test_deposit_to_final_payment(ws, job):
    start = pos(ws, job)
    assert start["contract"]["revised"] == {"net": "2000.00", "vat": "400.00", "total": "2400.00"}
    assert start["profit"]["estimated"] == {"profit": "850.00", "margin_percent": "42.50"}
    assert start["profit"]["to_date"]["profit"] is None and start["sales"]["still_to_invoice"] == "2400.00"

    deposit = invoice(ws, job, stage_index=0)
    assert deposit["number"] == "SYN-000001"
    invoice(ws, job, stage_index=0, expect=409)
    p = pay(ws, job, "1200", customer_invoice_id=deposit["id"])["position"]
    assert (p["sales"]["invoiced_net"], p["sales"]["received"], p["sales"]["outstanding"]) == ("1000.00", "1200.00", "0.00")

    extra = variation(ws, job)  # 300 + 60 VAT
    p = pos(ws, job)
    assert p["contract"]["revised"]["total"] == "2760.00" and p["contract"]["original"]["total"] == "2400.00"
    assert any(a["code"] == "unbilled_variation" for a in p["alerts"])
    invoice(ws, job, variation_id=extra)
    final = invoice(ws, job, remaining=True)
    assert final["position"]["sales"]["still_to_invoice"] == "0.00" and final["position"]["sales"]["outstanding"] == "1560.00"  # 360 + 1200
    invoice(ws, job, remaining=True, expect=409)
    invoice(ws, job, net="0.01", description="One more", expect=409)
    pay(ws, job, "1200.01", expect=409, customer_invoice_id=final["id"])
    pay(ws, job, "500", customer_invoice_id=final["id"])
    p = pay(ws, job, "700", customer_invoice_id=final["id"])["position"]
    assert p["sales"]["outstanding"] == "360.00" and p["cash"]["received"] == "2400.00"


def test_drafts_owe_nothing_and_issuing_twice_is_one_invoice(ws, job):
    draft = ws.post(f"/projects/{job}/invoices", {"stage_index": 0}, headers=ws.staff)
    assert draft["position"]["sales"]["invoiced_total"] == "0.00" and len(draft["position"]["drafts"]) == 1
    ws.post(f"/invoices/{draft['id']}/issue", expect=403, headers=ws.staff)
    ws.call("GET", f"/invoices/{draft['id']}/pdf", expect=409)
    first, second = (ws.post(f"/invoices/{draft['id']}/issue", expect=200)["number"] for _ in range(2))
    assert first == second
    ws.post(f"/invoices/{draft['id']}/discard", expect=409)


def test_credit_note_refund_and_rebill(ws, job):
    inv = invoice(ws, job, stage_index=0)
    pay(ws, job, "1200", customer_invoice_id=inv["id"])
    credit = {"net": "250", "vat": "50", "reason": "Agreed reduction", "idempotency_key": key()}
    c = ws.post(f"/invoices/{inv['id']}/credit-notes", credit)
    assert c["number"] == "SYN-000002" and c["position"]["sales"]["owed_to_customer"] == "300.00" and c["position"]["sales"]["invoiced_net"] == "750.00"
    assert ws.post(f"/invoices/{inv['id']}/credit-notes", credit)["number"] == c["number"]  # a retry adds nothing
    ws.post(f"/invoices/{inv['id']}/credit-notes", {**credit, "net": "10"}, expect=409)
    ws.post(f"/invoices/{inv['id']}/credit-notes", {**credit, "net": "751", "idempotency_key": key()}, expect=409)
    pay(ws, job, "1200.01", expect=409, kind="refund", customer_invoice_id=inv["id"])
    p = pay(ws, job, "300", kind="refund", customer_invoice_id=inv["id"])["position"]
    assert p["sales"]["owed_to_customer"] == "0.00" and p["cash"]["received"] == "900.00"
    ws.post(f"/invoices/{inv['id']}/credit-notes", {"net": "750", "vat": "150", "reason": "Cancelled", "idempotency_key": key()})
    assert invoice(ws, job, stage_index=0)["number"] == "SYN-000004"  # a fully credited stage can be invoiced again


def test_whole_quote_invoice_and_stage_invoices_cannot_both_bill(ws, quote, job):
    ws.call("GET", f"/quotes/{quote}/invoice", expect=200)
    p = pos(ws, job)
    assert p["sales"]["invoiced_total"] == "2400.00" and p["invoices"][0]["number"] == "SYN-000001"
    invoice(ws, job, stage_index=0, expect=409)
    assert invoice(ws, job, variation_id=variation(ws, job))["number"] == "SYN-000002"
    assert pay(ws, job, "2400", quote_id=quote)["position"]["sales"]["outstanding"] == "360.00"


def test_stage_invoice_blocks_the_whole_quote_invoice(ws, quote, job):
    invoice(ws, job, stage_index=0)
    ws.call("GET", f"/quotes/{quote}/invoice", expect=409)
    # The public portal offers the same document and must refuse it the same way.
    token = ws.post("/portal-links", {"customer_id": str(ws.customer.id)})["token"]
    ws.call("GET", f"/portal-links/token/{token}/invoice/{quote}", expect=409, headers={"X-None": "1"})
    assert len(pos(ws, job)["invoices"]) == 1


def test_invoice_needs_supplier_details(ws, job, db):
    ws.tenant.legal_name = None
    ws.db.commit()
    draft = ws.post(f"/projects/{job}/invoices", {"stage_index": 0})
    assert ws.post(f"/invoices/{draft['id']}/issue", expect=422)["detail"]["code"] == "invoice_supplier_incomplete"
    assert pos(ws, job)["invoices"] == []


def test_documents_show_the_right_totals_and_no_internal_cost(ws, job):
    inv = invoice(ws, job, stage_index=0)
    credit = ws.post(f"/invoices/{inv['id']}/credit-notes", {"net": "250", "vat": "50", "reason": "Agreed reduction", "idempotency_key": key()})
    text = lambda i: "".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(ws.call("GET", f"/invoices/{i}/pdf", expect=200).content)).pages)  # noqa: E731
    doc = text(inv["id"])
    assert "Invoice SYN-000001" in doc and "£1,000.00" in doc and "£200.00" in doc and "£1,200.00" in doc and "SYNTHETIC STONE LTD" in doc
    assert "■" not in doc and "Shop time" not in doc and "850" not in doc
    note = text(credit["id"])
    assert f"Credit note {credit['number']}" in note and "Credit note for SYN-000001" in note and "£300.00" in note and "payment reference" not in note


# --- costs are counted once -------------------------------------------------


def test_order_invoice_and_payment_are_one_cost(ws, job):
    po = order(ws, job)  # 800 net
    p = pos(ws, job)
    assert (p["costs"]["committed"], p["costs"]["incurred"], p["costs"]["forecast"]) == ("800.00", "0.00", "1150.00")
    b = bill(ws, job, "300", "A1", purchase_order_id=po["id"])
    assert (b["position"]["costs"]["committed"], b["position"]["costs"]["incurred"]) == ("500.00", "300.00")
    p = bill(ws, job, "550", "A2", purchase_order_id=po["id"])["position"]
    # 850 billed against 800 ordered: 50 over, nothing left committed.
    assert (p["costs"]["committed"], p["costs"]["incurred"], p["costs"]["forecast"], p["costs"]["variance"]) == ("0.00", "850.00", "1200.00", "50.00")
    p = pay(ws, job, "360", supplier_invoice_id=b["id"])["position"]
    assert (p["costs"]["incurred"], p["costs"]["paid"], p["costs"]["owed_to_suppliers"], p["cash"]["net"]) == ("850.00", "360.00", "660.00", "-360.00")
    # Goods arriving moves the ledger row to actual; the invoice still wins.
    ws.post(f"/purchase-orders/{po['id']}/receipts", {"items": [{"purchase_order_item_id": po["items"][0]["id"], "quantity_received": 2}], "received_at": f"{TODAY}T09:00:00Z"})
    assert pos(ws, job)["costs"]["incurred"] == "850.00"


def test_recorded_cost_is_replaced_by_its_invoice(ws, job):
    cost = ws.post(f"/projects/{job}/costs", {"category": "labour", "state": "actual", "description": "Fitter", "total_cost": 200})["id"]
    loose = bill(ws, job, "200", "F1", category="labour")
    assert loose["position"]["costs"]["incurred"] == "400.00"
    assert any(a["code"] == "possible_duplicate" for a in loose["position"]["alerts"])
    ws.post(f"/supplier-invoices/{loose['id']}/void", {"reason": "Entered twice"}, expect=200)
    linked = bill(ws, job, "210", "F1", cost_entry_id=cost)  # the voided number can be used again
    assert linked["position"]["costs"]["incurred"] == "210.00"
    assert not any(a["code"] == "possible_duplicate" for a in linked["position"]["alerts"])


def test_supplier_invoice_rules(ws, job):
    b = bill(ws, job, "100", "INV-7")
    assert "already recorded" in bill(ws, job, "100", "inv-7", expect=409, supplier_name="ALPHA STONE")["detail"]
    bill(ws, job, "101", "CN1", expect=409, credits_invoice_id=b["id"])
    p = bill(ws, job, "40", "CN1", credits_invoice_id=b["id"])["position"]
    assert p["costs"]["incurred"] == "60.00" and p["costs"]["owed_to_suppliers"] == "72.00"
    pay(ws, job, "72.01", expect=409, supplier_invoice_id=b["id"])
    paid = pay(ws, job, "72", supplier_invoice_id=b["id"])
    ws.post(f"/supplier-invoices/{b['id']}/void", {"reason": "x"}, expect=409)
    p = ws.post(f"/payments/{paid['id']}/void", {"reason": "Bank returned it"}, expect=200)["position"]
    assert p["costs"]["paid"] == "0.00" and p["costs"]["owed_to_suppliers"] == "72.00"


def test_position_agrees_with_the_existing_summary(ws, job):
    order(ws, job)
    ws.post(f"/projects/{job}/costs", {"category": "labour", "state": "actual", "description": "Fitter", "total_cost": 200.35})
    old, new = ws.get(f"/projects/{job}/financials/summary"), pos(ws, job)
    assert Decimal(str(old["contract"]["net_contract_value"])) == Decimal(new["contract"]["revised"]["net"])
    assert Decimal(str(old["costs"]["forecast_cost"])) == Decimal(new["costs"]["committed"]) + Decimal(new["costs"]["incurred"]) + Decimal(new["costs"]["budgeted"])


def test_unknown_is_never_zero(ws, db):
    from tests.ops_helpers import commercial

    q = quote_from_estimate(ws, pricing=commercial(costs=[{"category": "material", "description": "Slabs", "unit_cost": None}]))["quote_id"]
    ws.post(f"/quotes/{q}/approve", expect=200)
    p = pos(ws, ws.post(f"/quotes/{q}/handoff", expect=200)["id"])
    assert p["costs"]["estimated"] is None and p["profit"]["estimated"]["profit"] is None and p["complete"] is False
    assert any("Slabs" in m for m in p["missing"]) and any("No costs" in m for m in p["missing"])


# --- races and access -------------------------------------------------------


def test_two_people_paying_at_once_cannot_overpay(ws, job, db):
    inv = invoice(ws, job, stage_index=0)["id"]
    gate, results = threading.Barrier(3), []

    def attempt():
        session = SessionLocal()
        try:
            gate.wait()
            money_service.pay(session, uuid.UUID(job), ws.id, None, PaymentIn(customer_invoice_id=inv, amount="800", paid_on=TODAY, idempotency_key=key()))
            results.append("ok")
        except Exception as exc:
            results.append(type(exc).__name__)
        finally:
            session.close()

    threads = [threading.Thread(target=attempt) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["MoneyConflict", "MoneyConflict", "ok"]
    assert db.query(Payment).filter_by(customer_invoice_id=uuid.UUID(inv)).count() == 1


def test_payment_retry_is_one_payment(ws, job, db):
    inv = invoice(ws, job, stage_index=0)["id"]
    body = {"customer_invoice_id": inv, "amount": "100", "paid_on": str(TODAY), "idempotency_key": key()}
    assert ws.post(f"/projects/{job}/payments", body)["id"] == ws.post(f"/projects/{job}/payments", body)["id"]
    ws.post(f"/projects/{job}/payments", {**body, "amount": "101"}, expect=409)
    ws.post(f"/projects/{job}/payments", {**body, "idempotency_key": key(), "paid_on": str(TODAY + timedelta(days=1))}, expect=409)
    ws.post(f"/projects/{job}/payments", {**body, "idempotency_key": key()}, expect=403, headers=ws.staff)


def test_other_companies_are_shut_out(ws, client, db, job):
    inv = invoice(ws, job, stage_index=0)["id"]
    b = bill(ws, job, "100", "Z1")["id"]
    p = pay(ws, job, "10", customer_invoice_id=inv)["id"]
    rival = Workspace(db, client, "Rival")
    try:
        rival.get(f"/projects/{job}/financials/position", expect=404)
        rival.call("GET", f"/invoices/{inv}/pdf", expect=404)
        rival.post(f"/projects/{job}/invoices", {"stage_index": 1}, expect=404)
        rival.post(f"/invoices/{inv}/issue", expect=404)
        rival.post(f"/invoices/{inv}/discard", expect=404)
        rival.post(f"/invoices/{inv}/credit-notes", {"net": "1", "vat": "0", "reason": "x", "idempotency_key": key()}, expect=404)
        rival.post(f"/supplier-invoices/{b}/void", {"reason": "x"}, expect=404)
        rival.post(f"/payments/{p}/void", {"reason": "x"}, expect=404)
        bill(rival, job, "1", "Z", expect=404)
        pay(rival, job, "1", expect=404, customer_invoice_id=inv)
        assert rival.get("/financials/overview")["projects"] == []
        assert ws.customer.name not in rival.call("GET", "/financials/export.csv", expect=200).text
    finally:
        rival.close()


# --- company view and alerts ------------------------------------------------


def test_overview_alerts_and_export(ws, job, db):
    inv = invoice(ws, job, stage_index=0)["id"]
    row = db.get(CustomerInvoice, uuid.UUID(inv))
    row.due_date = TODAY - timedelta(days=5)
    po = order(ws, job, unit_cost=950)  # 1,900 material against 800 estimated
    db.get(PurchaseOrder, uuid.UUID(po["id"])).expected_delivery_date = TODAY - timedelta(days=2)
    ws.customer.name = '=HYPERLINK("x")'
    ws.db.commit()
    db.commit()
    bill(ws, job, "500", "B1", category="labour", due_date=str(TODAY + timedelta(days=10)))
    before = pos(ws, job)
    o = ws.get("/financials/overview")
    total = o["totals"][0]
    assert (total["currency"], total["projects"], total["overdue"], total["committed_cost"]) == ("GBP", 1, "1200.00", "1900.00")
    # Forecast: material 1,900 + labour 500 + fabrication 350 = 2,750 against 2,000.
    assert (total["forecast_cost"], total["forecast_profit"]) == ("2750.00", "-750.00")
    codes = {a["code"] for a in o["alerts"]}
    assert {"low_margin", "margin_falling", "over_budget", "material_cost_up", "customer_overdue", "late_delivery", "cash_shortfall"} <= codes
    assert all(a["trigger"] and a["calculation"] and a["action"] for a in o["alerts"])
    late = next(a for a in o["alerts"] if a["code"] == "customer_overdue")
    assert "5 day(s) late" in late["calculation"] and late["records"][0]["id"] == inv
    cash = o["cash_forecast"]["GBP"]
    # Overdue customer money is not assumed; 600 goes out in week 2; the order (1,900 + VAT) has no date.
    assert (cash["overdue_in"], cash["weeks"][1]["out"], cash["lowest"], cash["undated_out"]) == ("1200.00", "600.00", "-600.00", "2280.00")
    assert {s["supplier"] for s in o["suppliers"]} == {"Alpha Stone", "Supplier not recorded"}
    month = f"{TODAY:%Y-%m}"
    assert o["months"] == [{"currency": "GBP", "month": month, "invoiced_net": "1000.00", "received": "0.00", "supplier_invoices_net": "500.00", "paid": "0.00"}]
    assert ws.get(f"/financials/overview?date_to={TODAY - timedelta(days=1)}")["months"] == []
    ws.get("/financials/overview?date_from=2026-02-01&date_to=2026-01-01", expect=422)
    assert pos(ws, job) == before  # looking changes nothing
    text = ws.call("GET", "/financials/export.csv", expect=200).content.decode("utf-8-sig")
    line = list(csv.DictReader(io.StringIO(text)))[0]
    assert line["customer"].startswith("'=") and line["forecast_cost"] == "2750.00"
    assert ws.get("/financials/overview", headers=ws.staff)["totals"]
