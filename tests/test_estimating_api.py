"""Estimate -> quote, through the real API and database."""

import io
import threading
import uuid
from types import SimpleNamespace

import pytest
from pypdf import PdfReader
from sqlalchemy import update

from app.database.database import SessionLocal
from app.database.models import Quote
from app.quotes.numbering import issue_invoice
from app.quotes.service import QuotePricingPendingError, quote_service
from tests.ops_helpers import Workspace, commercial, kitchen, quote_from_estimate


@pytest.fixture()
def ws(client, db):
    w = Workspace(db, client, "Estimating")
    yield w
    w.close()


def pdf_text(raw):
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(raw)).pages)


def test_estimate_creates_a_quote_with_the_contractors_price(ws):
    e = quote_from_estimate(ws)
    q = ws.get(f"/quotes/{e['quote_id']}")
    assert (q["price_before_vat"], q["vat"], q["total"], q["status"]) == (2000.0, 400.0, 2400.0, "draft")
    assert [s["total"] for s in q["payment_schedule"]] == ["1200.00", "1200.00"]
    assert e["version"] == 1 and e["takeoff"]["totals"]["material_area_m2"] == "2.8800"  # 3.0x0.6 + 1.8x0.6
    assert e["costing"]["internal"]["gross_profit"] == "850.00"  # 2000 - 800 - 350
    assert e["takeoff"]["fabrication_ready"] is False


def test_re_estimating_a_draft_keeps_every_version(ws):
    e = quote_from_estimate(ws)
    path = f"/quotes/{e['quote_id']}/estimates"
    second = ws.post(path, {"takeoff": kitchen(), "pricing": commercial(selling_price="2500")})
    assert second["version"] == 2
    assert [v["version"] for v in ws.get(path)] == [2, 1]
    assert ws.get(path)[1]["pricing"]["selling_price"] == "2000"
    assert ws.get(f"/quotes/{e['quote_id']}")["total"] == 3000.0


def test_approved_quote_cannot_be_re_estimated_but_its_revision_can(ws):
    e = quote_from_estimate(ws)
    ws.post(f"/quotes/{e['quote_id']}/approve", expect=200)
    body = {"takeoff": kitchen(), "pricing": commercial(selling_price="9999")}
    ws.post(f"/quotes/{e['quote_id']}/estimates", body, expect=409)
    assert ws.get(f"/quotes/{e['quote_id']}")["total"] == 2400.0
    revision = ws.call("POST", f"/quotes/{e['quote_id']}/revise").json()
    versions = ws.get(f"/quotes/{revision['id']}/estimates")
    assert versions[0]["takeoff"]["fingerprint"] == e["takeoff"]["fingerprint"]
    ws.post(f"/quotes/{revision['id']}/estimates", body)
    assert ws.get(f"/quotes/{e['quote_id']}")["total"] == 2400.0


def test_unpriced_estimate_cannot_be_approved(ws):
    e = quote_from_estimate(ws, pricing=commercial(selling_price=None))
    assert ws.get(f"/quotes/{e['quote_id']}")["total"] is None
    assert ws.call("POST", f"/quotes/{e['quote_id']}/approve").status_code in (409, 422)


def test_document_shows_price_stages_and_extras_but_no_internal_cost(ws):
    ws.call("PATCH", "/tenants/me", json={})
    pricing = commercial(charges=[{"description": "Remove old worktops", "amount": "150"}], discount_fixed="50", selling_price="2000.00",
                         costs=[{"category": "material", "description": "SECRET-SUPPLIER-COST", "unit_cost": "777.77"}])
    e = quote_from_estimate(ws, pricing=pricing)
    from app.database import crud
    from app.quotes.pdf import PDFGenerator, build_document_fields, build_line_items

    q = crud.get_quote_by_id(ws.db, e["quote_id"], ws.id)
    text = pdf_text(PDFGenerator().create({
        "id": q.id, "customer": "Ops", "line_items": build_line_items(q), **build_document_fields(q), "price_before_vat": q.price_before_vat,
        "vat": q.vat, "total": q.total, "created_at": q.created_at, "title": None, "currency": q.currency, "vat_rate": q.vat_rate,
        "discount_amount": q.discount_amount,
    }))
    # 2150 - 50 = 2100; VAT 420; total 2520; stages 1260 each
    for expected in ("£2,000.00", "£150.00", "£2,150.00", "-£50.00", "£420.00", "£2,520.00", "£1,260.00", "Deposit", "Remove old worktops", "hob cut-out"):
        assert expected in text, expected
    for secret in ("SECRET", "777", "margin", "profit", "\ufffd", "■"):
        assert secret not in text


def test_quote_api_does_not_leak_costs(ws):
    e = quote_from_estimate(ws, pricing=commercial(costs=[{"category": "material", "description": "HIDDEN", "unit_cost": "1"}]))
    assert "HIDDEN" not in ws.call("GET", f"/quotes/{e['quote_id']}").text


def test_impossible_geometry_and_bad_discount_are_422(ws):
    bad = kitchen()
    bad["pieces"][0]["cutouts"][0]["length"] = 9000
    quote_from_estimate(ws, takeoff=bad, expect=422)
    quote_from_estimate(ws, pricing=commercial(discount_fixed="99999"), expect=422)


def test_other_workspace_sees_nothing(ws, client, db):
    e = quote_from_estimate(ws)
    other = Workspace(db, client, "Intruder")
    try:
        other.get(f"/quotes/{e['quote_id']}/estimates", expect=404)
        other.post(f"/quotes/{e['quote_id']}/estimates", {"takeoff": kitchen(), "pricing": commercial()}, expect=404)
        other.post("/estimating/quotes", {"customer_id": str(ws.customer.id), "site_address_line1": "x", "postcode": "x",
                                          "takeoff": kitchen(), "pricing": commercial()}, expect=404)
    finally:
        other.close()
    assert client.post("/api/v1/estimating/takeoff", json=kitchen()).status_code == 401


def supplier_details(ws, **extra):
    """What a workspace needs before it can issue an invoice."""
    for field, value in {"legal_name": "Synthetic Stone Ltd", "address_line1": "1 Yard", "postcode": "TE1 1ST", "vat_registered": True,
                         "vat_number": "GB000000000", "payment_instructions": "Bank transfer", "payment_terms_days": 30, **extra}.items():
        setattr(ws.tenant, field, value)
    ws.db.commit()


def test_an_issued_invoice_cannot_be_re_priced(ws):
    supplier_details(ws)
    e = quote_from_estimate(ws)
    path = f"/quotes/{e['quote_id']}"
    ws.call("GET", f"{path}/invoice", expect=200)
    number = ws.get(path)["invoice_number"]
    refused = ws.post(f"{path}/estimates", {"takeoff": kitchen(), "pricing": commercial(selling_price="2500")}, expect=409)
    assert number in refused["detail"]
    q = ws.get(path)
    assert (q["invoice_number"], q["total"]) == (number, 2400.0) and len(ws.get(f"{path}/estimates")) == 1
    # The way forward: approve it, then price a revision, which has no number yet.
    ws.post(f"{path}/approve", expect=200)
    revision = ws.call("POST", f"{path}/revise", expect=201).json()
    ws.post(f"/quotes/{revision['id']}/estimates", {"takeoff": kitchen(), "pricing": commercial(selling_price="2500")})
    assert ws.get(f"/quotes/{revision['id']}")["invoice_number"] is None


def test_re_estimating_keeps_the_quotes_currency(ws):
    ws.tenant.currency = "EUR"
    ws.db.commit()
    e = quote_from_estimate(ws)
    ws.tenant.currency = "GBP"
    ws.db.commit()
    ws.post(f"/quotes/{e['quote_id']}/estimates", {"takeoff": kitchen(), "pricing": commercial()})
    assert ws.get(f"/quotes/{e['quote_id']}")["currency"] == "EUR"
    assert ws.get(f"/quotes/{quote_from_estimate(ws)['quote_id']}")["currency"] == "GBP"


def test_an_estimated_draft_is_not_completed_with_other_stone(ws):
    e = quote_from_estimate(ws, pricing=commercial(selling_price=None))
    refused = ws.post("/quote", {
        "customer": "Ops", "customer_id": str(ws.customer.id), "site_address_line1": "1 Test Street", "postcode": "TE1 1ST",
        "pricing_mode": "manual", "manual_price": 900, "draft_id": e["quote_id"],
        "items": [{"material": "Other Granite", "thickness": "30mm", "length_mm": 1000, "width_mm": 600}],
    }, expect=409)
    assert "estimate" in refused["detail"]
    q = ws.get(f"/quotes/{e['quote_id']}")
    assert q["material"] == "Test Quartz" and q["total"] is None


def while_re_pricing(ws, quote_id, total, action):
    """Run `action` in another session while a re-price of the quote is still uncommitted, then let the re-price finish."""
    results = []

    def attempt():
        with SessionLocal() as other:
            try:
                results.append(action(other))
            except Exception as exc:
                results.append(exc)

    with SessionLocal() as pricing:
        pricing.execute(update(Quote).where(Quote.id == quote_id).values(total=total))
        worker = threading.Thread(target=attempt)
        worker.start()
        worker.join(timeout=1.5)
        assert worker.is_alive(), "the action did not wait for the re-price"
        pricing.commit()
    worker.join(timeout=20)
    assert not worker.is_alive()
    return results[0]


def test_sending_waits_for_a_re_price_and_refuses_an_unpriced_quote(ws):
    quote_id = uuid.UUID(quote_from_estimate(ws)["quote_id"])
    result = while_re_pricing(ws, quote_id, None, lambda db: quote_service.mark_sent(db, quote_id, ws.id))
    assert isinstance(result, QuotePricingPendingError)
    assert ws.get(f"/quotes/{quote_id}")["status"] == "draft"


def test_emailing_does_not_mark_a_quote_sent_after_its_price_is_removed(ws, monkeypatch):
    from app.communications.service import delivery_service

    ws.customer.email = "ops-customer@example.invalid"
    ws.db.commit()
    quote_id = uuid.UUID(quote_from_estimate(ws)["quote_id"])

    def deliver(db, **kwargs):
        # The price is removed while the provider is accepting the message.
        with SessionLocal() as other:
            other.execute(update(Quote).where(Quote.id == quote_id).values(total=None))
            other.commit()
        return SimpleNamespace(status="sent")

    monkeypatch.setattr(delivery_service, "send", deliver)
    quote, _ = quote_service.send_and_mark_sent(ws.db, quote_id, ws.id, sender_user_id=ws.owner_id)
    assert quote.status == "draft" and quote.sent_at is None


def test_issuing_an_invoice_waits_for_a_re_price(ws):
    supplier_details(ws)
    quote_id = uuid.UUID(quote_from_estimate(ws)["quote_id"])

    def issue(db):
        quote = db.get(Quote, quote_id)
        issue_invoice(db, quote)
        total = quote.total  # what the document about to be printed would show
        db.commit()
        return total

    assert while_re_pricing(ws, quote_id, 3000.0, issue) == 3000.0
