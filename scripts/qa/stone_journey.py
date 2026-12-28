"""The pilot kitchen, from enquiry to final payment, through the public API only.

Used by tests/test_kitchen_journey.py, and by scripts/qa/seed_demo_kitchen.py to
fill a demonstration workspace. All names and prices are made up. `call(method,
path, status, **kwargs)` performs one authenticated request, checks its status
and returns the response. Results go back as plain facts; this file never says
what they should be (see tests/data/kitchen_journey_expected.json)."""

import uuid
from datetime import date, datetime, timedelta, timezone

QUARTZ = {"key": "q", "name": "Synthetic Quartz", "thickness_mm": 20, "finish": "polished", "slab_length_mm": 3200, "slab_width_mm": 1600, "waste_percent": 15}
PDF = b"%PDF-1.4\n% synthetic template drawing\n%%EOF\n"

TAKEOFF = {
    "materials": [QUARTZ],
    "pieces": [
        {"key": "run", "label": "Main worktop", "kind": "worktop", "material": "q",
         "shape": {"type": "l_shape", "length_a": 3000, "depth_a": 600, "length_b": 2400, "depth_b": 600},
         "edges": [{"profile": "polished", "sides": ["front_a", "front_b"]}],
         "cutouts": [{"kind": "sink_undermount", "length": 540, "width": 440}, {"kind": "hob", "length": 560, "width": 490}]},
        {"key": "island", "label": "Island", "kind": "island", "material": "q", "shape": {"type": "rectangle", "length": 2400, "width": 1000},
         "edges": [{"profile": "polished", "sides": ["front", "back"]}], "mitred_sides": ["left", "right"]},
        {"key": "waterfall", "label": "Waterfall panel", "kind": "waterfall_panel", "material": "q", "quantity": 2,
         "shape": {"type": "rectangle", "length": 900, "width": 1000}, "edges": [{"profile": "polished", "sides": ["front", "back"]}], "mitred_sides": ["left"]},
        {"key": "splash", "label": "Splashback", "kind": "splashback", "material": "q", "shape": {"type": "rectangle", "length": 3000, "width": 600}},
    ],
}

PRICING = {
    "costs": [
        {"category": "material", "description": "Quartz slabs", "quantity": 3, "unit": "slab", "unit_cost": "420.00"},
        {"category": "fabrication", "description": "Edge polishing", "quantity": "12.6", "unit": "m", "unit_cost": "28.50"},
        {"category": "fabrication", "description": "Cut-outs", "quantity": 2, "unit": "each", "unit_cost": "45.00"},
        {"category": "labour", "description": "Templating visit", "unit_cost": "150.00"},
        {"category": "transport", "description": "Van to site", "unit_cost": "95.00"},
        {"category": "installation", "description": "Two fitters, one day", "quantity": 2, "unit": "day", "unit_cost": "240.00"},
    ],
    "selling_price": "4350.00", "charges": [{"description": "Old worktop removal", "amount": "120.00"}], "discount_percent": 5, "vat_rate": "0.2",
    "stages": [{"label": "Deposit", "percent": 40, "due": "On approval"}, {"label": "Before installation", "percent": 40, "due": "Before fitting"},
               {"label": "Balance", "due": "On completion"}],
}


def run(call, *, label="SYNTHETIC", note=lambda step: None) -> dict:
    today, facts = date.today(), {}
    get = lambda path, status=200: call("GET", path, status).json()  # noqa: E731
    post = lambda path, body=None, status=201: call("POST", path, status, json=body or {}).json()  # noqa: E731
    key = lambda: uuid.uuid4().hex  # noqa: E731
    move = lambda job, stage, status=200: post(f"/projects/{job}/workflow/transition", {"target_stage_key": stage}, status)  # noqa: E731

    note("2 enquiry")
    enquiry = post("/projects", {"name": f"{label} kitchen enquiry", "project_type": "stone", "notes": "L-shaped worktop, island with waterfall ends, full splashback"})["id"]
    note("3 customer and site survey")
    customer = post(f"/projects/{enquiry}/convert-to-customer", {"name": f"{label} Customer", "email": None, "phone": None}, 200)["id"]
    visit = post(f"/projects/{enquiry}/appointments", {"kind": "site_visit", "scheduled_at": datetime.now(timezone.utc).isoformat(), "notes": "Measure"})
    call("PATCH", f"/appointments/{visit['id']}/status", 200, json={"status": "completed"})

    note("4-8 measurements, material, costing and quote")
    facts["takeoff"] = post("/estimating/takeoff", TAKEOFF, 200)
    saved = post("/estimating/quotes", {"customer_id": customer, "site_address_line1": "1 Synthetic Street", "postcode": "TE1 1ST", "takeoff": TAKEOFF, "pricing": PRICING})
    quote = facts["quote_id"] = saved["quote_id"]
    facts["estimate"] = get(f"/quotes/{quote}/estimates")[0]
    facts["quote"] = get(f"/quotes/{quote}")
    note("9 customer approves the quote")
    post(f"/quotes/{quote}/send", status=200)
    post(f"/quotes/{quote}/approve", status=200)
    job = facts["project_id"] = post(f"/quotes/{quote}/handoff", status=200)["id"]

    note("10-11 deposit invoice and payment")
    def bill(**basis):
        draft = post(f"/projects/{job}/invoices", basis)["id"]
        return post(f"/invoices/{draft}/issue", status=200)

    def receive(invoice):
        owed = next(i for i in invoice["position"]["invoices"] if i["id"] == invoice["id"])["balance"]
        post(f"/projects/{job}/payments", {"customer_invoice_id": invoice["id"], "amount": owed, "paid_on": str(today), "method": "Synthetic", "idempotency_key": key()})

    invoices = [bill(stage_index=0)]
    receive(invoices[0])
    # A job made from a quote starts at Enquiry, so walk it to where it is.
    for stage in ("measure_site_visit", "quote", "approved", "deposit"):
        move(job, stage)

    note("12 requirements, supplier quotes, purchase order")
    need = post(f"/projects/{job}/requirements/from-takeoff")["created"][0]
    offer = lambda name, price, delivery: post(f"/projects/{job}/supplier-quotes", {  # noqa: E731
        "supplier_name": name, "delivery_charge": delivery, "lead_time_days": 7, "valid_until": str(today + timedelta(days=30)),
        "items": [{"material_requirement_id": need["id"], "description": "Synthetic Quartz 20mm slab", "quantity": need["required_quantity"], "unit": "slab", "unit_cost": price}]})
    alpha = offer("Alpha (synthetic)", "415.00", "60.00")
    offer("Beta (synthetic)", "440.00", "0")
    facts["comparison"] = get(f"/projects/{job}/supplier-quotes")
    order = facts["order"] = post(f"/supplier-quotes/{alpha['id']}/create-purchase-order")
    post(f"/purchase-orders/{order['id']}/approve", status=200)
    post(f"/purchase-orders/{order['id']}/order", status=200)
    move(job, "material_ordered_reserved")
    move(job, "template")

    note("13 template drawing and approvals")
    drawing = post(f"/projects/{job}/drawings", {"title": "Kitchen template", "takeoff": TAKEOFF, "internal_notes": "Check wall is straight"})
    revision = drawing["revisions"][0]["id"]
    call("POST", f"/drawing-revisions/{revision}/file", 200, files={"file": ("template.pdf", PDF)})
    facts["fabrication_before"] = move(job, "fabrication", 409)
    post(f"/drawing-revisions/{revision}/submit", status=200)
    post(f"/drawing-revisions/{revision}/customer-decision", {"party": "customer", "decision": "approved", "decided_by_name": f"{label} Customer", "evidence": "Synthetic signed copy"}, 200)
    post(f"/drawing-revisions/{revision}/contractor-decision", {"party": "contractor", "decision": "approved", "decided_by_name": "owner"}, 200)

    note("14 part delivery with one rejected slab, then the rest")
    slab_line, delivery_line = (i["id"] for i in order["items"])
    receipt = lambda items: post(f"/purchase-orders/{order['id']}/receipts", {"received_at": datetime.now(timezone.utc).isoformat(), "idempotency_key": key(), "items": items})  # noqa: E731
    receipt([{"purchase_order_item_id": slab_line, "quantity_received": 2, "quantity_rejected": 1, "rejection_reason": "Cracked corner"},
             {"purchase_order_item_id": delivery_line, "quantity_received": 1}])
    facts["fabrication_part_delivered"] = move(job, "fabrication", 409)
    receipt([{"purchase_order_item_id": slab_line, "quantity_received": 1}])

    note("15 slabs into stock, reserved, fabrication approved, cut")
    size = {k: QUARTZ[k] for k in ("thickness_mm", "finish")} | {"length_mm": 3200, "width_mm": 1600}
    slabs = post("/slabs", {"material_name": QUARTZ["name"], "material_family": "quartz", "quantity": 3, "purchase_order_item_id": slab_line, "supplier_name": "Alpha (synthetic)", **size})
    for slab in slabs:
        post(f"/slabs/{slab['id']}/reserve", {"project_id": job, "material_requirement_id": need["id"]}, 200)
    facts["readiness"] = get(f"/projects/{job}/fabrication-readiness")
    move(job, "fabrication")
    for slab, used, remnants in zip(slabs, ("3.60", "2.40", "2.88"), ([], [{"length_mm": 2400, "width_mm": 500}], [])):
        post(f"/slabs/{slab['id']}/consume", {"used_area_m2": used, "remnants": remnants}, 200)
    facts["slabs"] = get(f"/projects/{job}/slab-reconciliation")
    move(job, "qc")

    note("16 installation")
    invoices.append(bill(stage_index=1))
    receive(invoices[1])
    fit = post(f"/projects/{job}/appointments", {"kind": "installation", "scheduled_at": datetime.now(timezone.utc).isoformat()})
    move(job, "installation")
    call("PATCH", f"/appointments/{fit['id']}/status", 200, json={"status": "completed"})

    note("17 approved variation")
    extra = post(f"/projects/{job}/variations", {"title": "Extra upstand", "vat_rate": 0.2, "items": [{"description": "Upstand behind island", "quantity": 1, "unit": "item", "unit_price": 180}]})["id"]
    post(f"/variations/{extra}/send", status=200)
    post(f"/variations/{extra}/approve", status=200)
    facts["unbilled"] = [a["code"] for a in get(f"/projects/{job}/financials/position")["alerts"]]

    note("costs and the supplier's invoice")
    paid = post(f"/projects/{job}/supplier-invoices", {"supplier_name": "Alpha (synthetic)", "number": "ALPHA-1", "net": "1305.00", "vat": "261.00", "invoice_date": str(today),
                                                       "due_date": str(today + timedelta(days=30)), "purchase_order_id": order["id"]})["id"]
    post(f"/projects/{job}/payments", {"supplier_invoice_id": paid, "amount": "1566.00", "paid_on": str(today), "idempotency_key": key()})
    for category, description, cost in (("fabrication", "Edge polishing and cut-outs", 449.10), ("labour", "Templating visit", 150), ("transport", "Van to site", 95),
                                        ("installation", "Two fitters", 500)):
        post(f"/projects/{job}/costs", {"category": category, "state": "actual", "description": description, "total_cost": cost})

    note("18-19 final invoices and payment")
    invoices += [bill(variation_id=extra), bill(remaining=True)]
    receive(invoices[2])
    receive(invoices[3])
    facts["invoice_ids"] = [i["id"] for i in invoices]
    facts["invoice_numbers"] = [i["number"] for i in invoices]

    note("20 close the job and reconcile")
    move(job, "snagging")
    move(job, "complete")
    facts["workflow"] = get(f"/projects/{job}/workflow")
    facts["position"] = get(f"/projects/{job}/financials/position")
    facts["overview"] = get(f"/financials/overview?project_id={job}")
    return facts
