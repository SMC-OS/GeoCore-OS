"""Drawings, slab stock, supplier quotes, rejected goods and readiness to cut."""

import copy
import threading
import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.database import crud
from app.database.database import SessionLocal
from app.database.models import DrawingRevision, SlabReservation
from app.fabrication.slabs import ReserveIn, slab_service
from app.workflows.gates import evaluate_stage_gates
from tests.ops_helpers import Workspace, commercial, kitchen, quote_from_estimate


@pytest.fixture()
def db():
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture()
def ws(client, db):
    workspace = Workspace(db, client, "Fab")
    yield workspace
    workspace.close()


@pytest.fixture()
def rival(client, db):
    workspace = Workspace(db, client, "Rival")
    yield workspace
    workspace.close()


@pytest.fixture()
def job(ws):
    """A project won from a priced take-off."""
    quote = quote_from_estimate(ws)["quote_id"]
    ws.post(f"/quotes/{quote}/approve", expect=200)
    return ws.post(f"/quotes/{quote}/handoff", expect=200)["id"]


def longer(mm=3100):
    spec = copy.deepcopy(kitchen())
    spec["pieces"][0]["shape"]["length_a"] = mm
    return spec


def two_slabs():
    spec = copy.deepcopy(kitchen())
    spec["pieces"][0]["quantity"] = 4
    return spec


def approve(ws, revision):
    ws.post(f"/drawing-revisions/{revision}/submit", expect=200)
    ws.post(f"/drawing-revisions/{revision}/customer-decision", {
        "party": "customer", "decision": "approved", "decided_by_name": "Pat Customer", "evidence": "Signed copy on file"}, expect=200)
    return ws.post(f"/drawing-revisions/{revision}/contractor-decision", {"party": "contractor", "decision": "approved", "decided_by_name": "ignored"}, expect=200)


def slab(ws, **over):
    return ws.post("/slabs", {"material_name": "Test Quartz", "material_family": "quartz", "finish": "polished",
                              "thickness_mm": 20, "length_mm": 3200, "width_mm": 1600, **over})


# --- drawings -------------------------------------------------------------


def test_revision_history_and_production_drawing(ws, job):
    d = ws.post(f"/projects/{job}/drawings", {"title": "Kitchen", "takeoff": kitchen(), "internal_notes": "Watch the corner"})
    first = d["revisions"][0]
    assert (first["number"], first["status"]) == (1, "draft")
    d = approve(ws, first["id"])
    assert d["readiness"]["production_revision"] == 1 and d["revisions"][0]["review_status"] == "not_required"
    assert d["readiness"]["ready"] is True
    contractor = next(x for x in d["revisions"][0]["decisions"] if x["party"] == "contractor")
    assert contractor["decided_by_name"] == "Pytest Owner"  # the signed-in person, not the typed name

    d = ws.post(f"/drawings/{d['id']}/revisions", {"takeoff": longer(), "change_summary": "100 mm longer"})
    second = d["revisions"][0]
    assert second["number"] == 2
    # The approved drawing is untouched and still the one in production.
    assert d["readiness"]["production_revision"] == 1 and d["readiness"]["pending_revision"] == 2 and not d["readiness"]["ready"]
    old = d["revisions"][1]
    assert old["status"] == "approved" and old["spec"]["pieces"][0]["shape"]["length_a"] == first["spec"]["pieces"][0]["shape"]["length_a"]
    assert second["impact"]["known"] and second["impact"]["quantities_changed"] and second["impact"]["basis"] == "revision 1"
    ws.post(f"/drawings/{d['id']}/revisions", {"takeoff": longer()}, expect=409)  # one open revision at a time

    d = approve(ws, second["id"])
    assert d["readiness"]["production_revision"] == 2 and d["revisions"][1]["status"] == "superseded"
    assert not d["readiness"]["ready"] and "reviewed" in d["readiness"]["blockers"][0]
    d = ws.post(f"/drawing-revisions/{second['id']}/review", {"outcome": "cost_absorbed", "note": "Same slab count"}, expect=200)
    assert d["readiness"]["ready"] is True
    ws.post(f"/drawing-revisions/{second['id']}/review", {"outcome": "cost_absorbed", "note": "again"}, expect=409)
    diff = ws.get(f"/drawings/{d['id']}/compare?old=1&new=2")
    assert diff["quantities_changed"] is True


def test_approval_rules(ws, job):
    d = ws.post(f"/projects/{job}/drawings", {"title": "Kitchen", "takeoff": kitchen()})
    rev = d["revisions"][0]["id"]
    yes = {"party": "customer", "decision": "approved", "decided_by_name": "Pat", "evidence": "Email"}
    ws.post(f"/drawing-revisions/{rev}/customer-decision", yes, expect=409)  # not submitted
    ws.post(f"/drawing-revisions/{rev}/submit", expect=200)
    ws.post(f"/drawing-revisions/{rev}/customer-decision", {**yes, "evidence": None}, expect=409)
    # A staff member cannot give the contractor's approval, on either route.
    ws.post(f"/drawing-revisions/{rev}/contractor-decision", {**yes, "party": "contractor"}, expect=403, headers=ws.staff)
    ws.post(f"/drawing-revisions/{rev}/customer-decision", {**yes, "party": "contractor"}, expect=422, headers=ws.staff)
    ws.post(f"/drawing-revisions/{rev}/customer-decision", yes, expect=200, headers=ws.staff)
    ws.post(f"/drawing-revisions/{rev}/customer-decision", yes, expect=409)
    d = ws.get(f"/projects/{job}/drawings")[0]
    assert d["readiness"]["production_revision"] is None
    d = ws.post(f"/drawing-revisions/{rev}/contractor-decision", {"party": "contractor", "decision": "rejected", "decided_by_name": "x"}, expect=200)
    assert d["revisions"][0]["status"] == "rejected" and len(d["revisions"][0]["decisions"]) == 2


def test_database_refuses_two_production_revisions(ws, job, db):
    from sqlalchemy.exc import IntegrityError

    d = ws.post(f"/projects/{job}/drawings", {"title": "Kitchen", "takeoff": kitchen()})
    approve(ws, d["revisions"][0]["id"])
    db.add(DrawingRevision(id=uuid.uuid4(), tenant_id=ws.id, drawing_id=uuid.UUID(d["id"]), number=9, status="approved"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_drawing_file_is_write_once_and_private(ws, rival, job, tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    d = ws.post(f"/projects/{job}/drawings", {"title": "Template"})
    rev = d["revisions"][0]["id"]
    ws.post(f"/drawing-revisions/{rev}/submit", expect=409)  # nothing to approve yet
    url = f"/drawing-revisions/{rev}/file"
    ws.call("POST", url, expect=422, files={"file": ("x.exe", b"MZ")})
    ws.call("POST", url, expect=200, files={"file": ("plan.pdf", b"%PDF-1.4 plan")})
    ws.call("POST", url, expect=409, files={"file": ("plan2.pdf", b"%PDF-1.4 other")})
    assert ws.call("GET", url, expect=200).content == b"%PDF-1.4 plan"
    rival.call("GET", url, expect=404)
    assert len(list(tmp_path.iterdir())) == 1
    # Without measurements the effect on cost is unknown, never "no change".
    d = approve(ws, rev)
    assert d["revisions"][0]["impact"]["known"] is False and d["revisions"][0]["review_status"] == "pending"


def test_gate_blocks_only_jobs_with_unapproved_drawings(ws, job, db):
    stage = SimpleNamespace(gate_definitions=[{"type": "drawings_approved"}])
    codes = lambda: [b.code for b in evaluate_stage_gates(db, crud.get_project_by_id(db, uuid.UUID(job), ws.id), ws.id, stage)]  # noqa: E731
    assert codes() == []
    d = ws.post(f"/projects/{job}/drawings", {"title": "Kitchen", "takeoff": kitchen()})
    db.expire_all()
    assert codes() == ["drawings_approved"]
    approve(ws, d["revisions"][0]["id"])
    db.expire_all()
    assert codes() == []


# --- materials from the take-off -------------------------------------------


def test_requirements_follow_the_approved_drawing(ws, job):
    first = ws.post(f"/projects/{job}/requirements/from-takeoff")
    assert first["basis"] == "quoted_takeoff" and [r["required_quantity"] for r in first["created"]] == [1.0]
    assert ws.post(f"/projects/{job}/requirements/from-takeoff")["created"] == []
    d = ws.post(f"/projects/{job}/drawings", {"title": "Kitchen", "takeoff": two_slabs()})
    rev = d["revisions"][0]
    needed = rev["takeoff"]["totals"]["estimated_slabs"]
    assert needed > 1 and rev["impact"]["estimated_material_cost_change"] == f"{(needed - 1) * 400}.00"
    approve(ws, rev["id"])
    ws.post(f"/drawing-revisions/{rev['id']}/review", {"outcome": "variation_raised", "note": "VO1"}, expect=200)
    # Reviewed, but the materials list is still short: found before cutting.
    ready = ws.get(f"/projects/{job}/fabrication-readiness")
    assert not ready["ready"] and any(f"need {needed} slab" in b for b in ready["blockers"])
    again = ws.post(f"/projects/{job}/requirements/from-takeoff")
    assert again["basis"] == "approved_drawings" and [r["required_quantity"] for r in again["created"]] == [needed - 1]
    assert not any("materials list" in b for b in ws.get(f"/projects/{job}/fabrication-readiness")["blockers"])


# --- slabs ----------------------------------------------------------------


def test_slab_lifecycle_and_reconciliation(ws, job, db):
    req = ws.post(f"/projects/{job}/requirements/from-takeoff")["created"][0]["id"]
    s = slab(ws, unit_cost="410.50")[0]
    assert s["reference"] == "SLB-0001" and s["area_m2"] == "5.1200"
    out = ws.post(f"/slabs/{s['id']}/reserve", {"project_id": job, "material_requirement_id": req}, expect=200)
    assert out["status"] == "reserved" and out["project_id"] == job
    status = lambda: next(r["status"] for r in ws.get(f"/projects/{job}/requirements") if r["id"] == req)  # noqa: E731
    assert status() == "allocated"
    ws.post(f"/slabs/{s['id']}/release", expect=200)
    assert status() == "required"
    ws.post(f"/slabs/{s['id']}/reserve", {"project_id": job, "material_requirement_id": req}, expect=200)
    ws.post(f"/slabs/{s['id']}/damage", {"reason": "Cracked in transit"}, expect=200)
    assert status() == "required"
    ws.post(f"/slabs/{s['id']}/reserve", {"project_id": job}, expect=409)

    s2 = slab(ws)[0]
    ws.post(f"/slabs/{s2['id']}/reserve", {"project_id": job, "material_requirement_id": req}, expect=200)
    ws.post(f"/slabs/{s2['id']}/consume", {"used_area_m2": 5, "remnants": [{"length_mm": 1000, "width_mm": 600}]}, expect=409)
    done = ws.post(f"/slabs/{s2['id']}/consume", {"used_area_m2": "3.24", "remnants": [{"length_mm": 1000, "width_mm": 600}]}, expect=200)
    # 5.12 - 3.24 - 0.60
    assert done["waste_area_m2"] == "1.2800" and status() == "allocated"
    remnant = next(x for x in ws.get("/slabs?status=available") if x["is_remnant"])
    assert remnant["reference"] == f"{s2['reference']}-R1" and remnant["unit_cost"] is None
    row = ws.get(f"/projects/{job}/slab-reconciliation")["materials"][0]
    assert (row["estimated_slabs"], row["consumed_slabs"], row["slab_variance"], row["actual_waste_percent"]) == (1, 1, 0, "25.00")


def test_unready_drawing_stops_cutting(ws, job):
    s = slab(ws)[0]
    ws.post(f"/slabs/{s['id']}/reserve", {"project_id": job}, expect=200)
    ws.post(f"/projects/{job}/drawings", {"title": "Kitchen", "takeoff": kitchen()})
    r = ws.post(f"/slabs/{s['id']}/consume", {"used_area_m2": 1}, expect=409)
    assert "no approved drawing" in r["detail"]
    assert ws.get("/slabs?status=reserved")[0]["id"] == s["id"]


def test_two_people_cannot_reserve_the_same_slab(ws, job, db):
    s = slab(ws)[0]
    gate, results = threading.Barrier(4), []

    def attempt():
        session = SessionLocal()
        try:
            gate.wait()
            slab_service.reserve(session, uuid.UUID(s["id"]), ws.id, None, ReserveIn(project_id=job))
            results.append("ok")
        except Exception as exc:
            results.append(type(exc).__name__)
        finally:
            session.close()

    threads = [threading.Thread(target=attempt) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["Conflict", "Conflict", "Conflict", "ok"]
    assert db.query(SlabReservation).filter_by(slab_id=uuid.UUID(s["id"]), status="active").count() == 1


# --- supplier quotes, deliveries -------------------------------------------


def supplier_quote(ws, job, req, name, unit_cost, **over):
    return ws.post(f"/projects/{job}/supplier-quotes", {
        "supplier_name": name, "items": [{"material_requirement_id": req, "description": "Test Quartz", "quantity": 1, "unit": "slab", "unit_cost": unit_cost}], **over})


def test_supplier_comparison_never_ranks_unlike_offers(ws, job):
    req = ws.post(f"/projects/{job}/requirements/from-takeoff")["created"][0]["id"]
    a = supplier_quote(ws, job, req, "Alpha", "400", delivery_charge="50")
    b = supplier_quote(ws, job, req, "Beta", "430")
    old = supplier_quote(ws, job, req, "Expired", "100", valid_until=str(date.today() - timedelta(days=1)))
    supplier_quote(ws, job, req, "Dollars", "100", currency="USD")
    supplier_quote(ws, job, None, "Partial", "100")
    table = ws.get(f"/projects/{job}/supplier-quotes")
    by = {q["supplier_name"]: q for q in table["quotes"]}
    assert (a["net"], a["vat"], a["total"]) == ("450.00", "90.00", "540.00")
    assert table["lowest_comparable_id"] == b["id"]
    assert not by["Expired"]["comparable"] and not by["Dollars"]["comparable"] and "Does not include" in by["Partial"]["issues"][0]
    ws.post(f"/supplier-quotes/{old['id']}/create-purchase-order", expect=409)

    po = ws.post(f"/supplier-quotes/{a['id']}/create-purchase-order")
    assert po["status"] == "draft" and po["subtotal"] == 450 and po["total"] == 540
    ws.post(f"/supplier-quotes/{a['id']}/create-purchase-order", expect=409)
    # Nothing is bought until a person with authority approves it.
    ws.post(f"/purchase-orders/{po['id']}/approve", expect=403, headers=ws.staff)


def test_rejected_goods_keep_the_order_open(ws, job):
    req = ws.post(f"/projects/{job}/requirements/from-takeoff")["created"][0]["id"]
    q = supplier_quote(ws, job, req, "Alpha", "400")
    po = ws.post(f"/supplier-quotes/{q['id']}/create-purchase-order")
    ws.post(f"/purchase-orders/{po['id']}/approve", expect=200)
    ws.post(f"/purchase-orders/{po['id']}/order", expect=200)
    line = po["items"][0]["id"]
    item = {"purchase_order_item_id": line, "quantity_received": 0, "quantity_rejected": 1}
    receive = lambda i, expect: ws.post(f"/purchase-orders/{po['id']}/receipts", {"items": [i], "idempotency_key": str(uuid.uuid4()), "received_at": "2026-12-28T09:00:00Z"}, expect=expect)  # noqa: E731
    receive(item, 422)  # no reason given
    receive({**item, "rejection_reason": "Broken corner"}, 201)
    now = ws.get(f"/purchase-orders/{po['id']}")
    assert now["items"][0]["quantity_received"] == 0 and now["items"][0]["quantity_rejected"] == 1 and now["status"] != "received"
    assert "Material not here yet" in ws.get(f"/projects/{job}/fabrication-readiness")["blockers"][0]
    r = ws.post("/slabs", {"material_name": "Test Quartz", "material_family": "quartz", "thickness_mm": 20, "length_mm": 3200, "width_mm": 1600,
                           "purchase_order_item_id": line}, expect=409)
    assert "Only 0" in r["detail"]
    receive({"purchase_order_item_id": line, "quantity_received": 1}, 201)
    assert ws.get(f"/purchase-orders/{po['id']}")["status"] == "received"
    assert slab(ws, purchase_order_item_id=line)[0]["unit_cost"] == "400.00"
    slab_again = {"material_name": "Test Quartz", "material_family": "quartz", "thickness_mm": 20, "length_mm": 3200, "width_mm": 1600, "purchase_order_item_id": line}
    ws.post("/slabs", slab_again, expect=409)  # one accepted slab, one booked in


def test_installation_is_scheduled_as_an_installation(ws, job):
    a = ws.post(f"/projects/{job}/appointments", {"kind": "installation", "scheduled_at": "2027-02-01T09:00:00Z"})
    assert a["kind"] == "installation"
    assert ws.post(f"/projects/{job}/appointments", {"scheduled_at": "2027-02-01T09:00:00Z"})["kind"] == "site_visit"


def test_other_companies_see_nothing(ws, rival, job):
    req = ws.post(f"/projects/{job}/requirements/from-takeoff")["created"][0]["id"]
    d = ws.post(f"/projects/{job}/drawings", {"title": "Kitchen", "takeoff": kitchen()})
    rev, s = d["revisions"][0]["id"], slab(ws)[0]["id"]
    q = supplier_quote(ws, job, req, "Alpha", "400")["id"]
    decision = {"party": "contractor", "decision": "approved", "decided_by_name": "x"}
    for path in (f"/projects/{job}/drawings", f"/drawings/{d['id']}/compare?old=1&new=1", f"/projects/{job}/fabrication-readiness",
                 f"/projects/{job}/slab-reconciliation", f"/projects/{job}/supplier-quotes"):
        rival.get(path, expect=404)
    for path, body in ((f"/projects/{job}/drawings", {"title": "x"}), (f"/drawings/{d['id']}/revisions", {}), (f"/drawing-revisions/{rev}/submit", {}),
                       (f"/drawing-revisions/{rev}/withdraw", {}), (f"/drawing-revisions/{rev}/contractor-decision", decision),
                       (f"/drawing-revisions/{rev}/review", {"outcome": "cost_absorbed", "note": "x"}), (f"/projects/{job}/requirements/from-takeoff", {}),
                       (f"/slabs/{s}/reserve", {"project_id": job}), (f"/slabs/{s}/release", {}), (f"/slabs/{s}/consume", {"used_area_m2": 1}),
                       (f"/slabs/{s}/damage", {"reason": "x"}), (f"/supplier-quotes/{q}/create-purchase-order", {})):
        rival.post(path, body, expect=404)
    assert rival.get("/slabs") == []
    mine = slab(rival)[0]["id"]
    rival.post(f"/slabs/{mine}/reserve", {"project_id": job}, expect=404)


# --- the right stone, once, at the right price ------------------------------


def need_status(ws, job, req):
    return next(r["status"] for r in ws.get(f"/projects/{job}/requirements") if r["id"] == req)


def delivered_slab(ws, job, req):
    """One slab ordered for a requirement and accepted. Returns the order line."""
    po = ws.post(f"/supplier-quotes/{supplier_quote(ws, job, req, 'Alpha', '400')['id']}/create-purchase-order")
    ws.post(f"/purchase-orders/{po['id']}/approve", expect=200)
    ws.post(f"/purchase-orders/{po['id']}/order", expect=200)
    line = po["items"][0]["id"]
    ws.post(f"/purchase-orders/{po['id']}/receipts", {"items": [{"purchase_order_item_id": line, "quantity_received": 1}], "received_at": "2026-12-28T09:00:00Z"})
    return line


@pytest.mark.parametrize("wrong", [
    {"material_name": "Carrara Marble", "material_family": "marble"}, {"thickness_mm": 30}, {"finish": "honed"},
])
def test_a_slab_of_the_wrong_stone_is_not_held_for_a_requirement(ws, job, wrong):
    req = ws.post(f"/projects/{job}/requirements/from-takeoff")["created"][0]["id"]
    s = slab(ws, **wrong)[0]
    refused = ws.post(f"/slabs/{s['id']}/reserve", {"project_id": job, "material_requirement_id": req}, expect=409)
    assert "Test Quartz 20mm polished" in refused["detail"]
    assert need_status(ws, job, req) == "required" and ws.get("/slabs?status=available")[0]["id"] == s["id"]


@pytest.mark.parametrize("same", [{"material_name": "test quartz"}, {"finish": None}])
def test_case_and_an_unrecorded_finish_do_not_make_a_slab_the_wrong_stone(ws, job, same):
    req = ws.post(f"/projects/{job}/requirements/from-takeoff")["created"][0]["id"]
    ws.post(f"/slabs/{slab(ws, **same)[0]['id']}/reserve", {"project_id": job, "material_requirement_id": req}, expect=200)
    assert need_status(ws, job, req) == "allocated"


def test_a_typed_material_name_is_checked_and_an_unnamed_need_is_not(ws, job):
    named, unnamed = (ws.post(f"/projects/{job}/requirements", {"description": "Island", "custom_material_name": name, "required_quantity": 1, "unit": "slab"})["id"]
                      for name in ("Carrara Marble honed", None))
    s = slab(ws)[0]
    ws.post(f"/slabs/{s['id']}/reserve", {"project_id": job, "material_requirement_id": named}, expect=409)
    ws.post(f"/slabs/{s['id']}/reserve", {"project_id": job, "material_requirement_id": unnamed}, expect=200)
    marble = slab(ws, material_name="Carrara Marble", material_family="marble")[0]
    ws.post(f"/slabs/{marble['id']}/reserve", {"project_id": job, "material_requirement_id": named}, expect=200)


def test_a_stone_picked_from_the_catalogue_is_checked_too(ws, db, job):
    surface = crud.create_catalogue_surface(db, id=uuid.uuid4(), tenant_id=ws.id, canonical_name="Carrara Marble", slug=f"carrara-{uuid.uuid4().hex[:8]}",
                                            material_family="marble")
    req = ws.post(f"/projects/{job}/requirements", {"description": "Island", "catalogue_surface_id": str(surface.id), "required_quantity": 1, "unit": "slab"})["id"]
    refused = ws.post(f"/slabs/{slab(ws)[0]['id']}/reserve", {"project_id": job, "material_requirement_id": req}, expect=409)
    assert "Carrara Marble" in refused["detail"]


def test_an_offcut_does_not_count_as_a_whole_slab(ws, job):
    req = ws.post(f"/projects/{job}/requirements/from-takeoff")["created"][0]["id"]
    s = slab(ws)[0]
    ws.post(f"/slabs/{s['id']}/reserve", {"project_id": job}, expect=200)
    ws.post(f"/slabs/{s['id']}/consume", {"used_area_m2": 1, "remnants": [{"length_mm": 1000, "width_mm": 600}]}, expect=200)
    offcut = next(x for x in ws.get("/slabs?status=available") if x["is_remnant"])
    ws.post(f"/slabs/{offcut['id']}/reserve", {"project_id": job, "material_requirement_id": req}, expect=200)
    assert need_status(ws, job, req) == "required"


def test_an_allocated_delivery_cannot_also_be_booked_into_stock(ws, job):
    req = ws.post(f"/projects/{job}/requirements/from-takeoff")["created"][0]["id"]
    line = delivered_slab(ws, job, req)
    ws.post(f"/projects/{job}/allocations", {"material_requirement_id": req, "purchase_order_item_id": line, "quantity": 1})
    body = {"material_name": "Test Quartz", "material_family": "quartz", "thickness_mm": 20, "length_mm": 3200, "width_mm": 1600, "purchase_order_item_id": line}
    assert "Only 0" in ws.post("/slabs", body, expect=409)["detail"]


def test_a_delivery_booked_into_stock_cannot_also_be_allocated(ws, job):
    req = ws.post(f"/projects/{job}/requirements/from-takeoff")["created"][0]["id"]
    line = delivered_slab(ws, job, req)
    slab(ws, purchase_order_item_id=line)
    refused = ws.post(f"/projects/{job}/allocations", {"purchase_order_item_id": line, "quantity": 1}, expect=409)
    assert "Only 0" in refused["detail"]


@pytest.mark.parametrize("reserved", [False, True])
def test_damage_to_a_delivered_slab_reopens_the_need_it_was_bought_for(ws, job, reserved):
    req = ws.post(f"/projects/{job}/requirements/from-takeoff")["created"][0]["id"]
    s = slab(ws, purchase_order_item_id=delivered_slab(ws, job, req))[0]
    if reserved:  # held for the job, but not tied to the requirement
        ws.post(f"/slabs/{s['id']}/reserve", {"project_id": job}, expect=200)
    assert need_status(ws, job, req) == "received"
    ws.post(f"/slabs/{s['id']}/damage", {"reason": "Dropped"}, expect=200)
    assert need_status(ws, job, req) == "required"


def test_a_replacement_must_arrive_before_a_damaged_slabs_need_is_met(ws, job):
    req = ws.post(f"/projects/{job}/requirements/from-takeoff")["created"][0]["id"]
    s = slab(ws, purchase_order_item_id=delivered_slab(ws, job, req))[0]
    ws.post(f"/slabs/{s['id']}/damage", {"reason": "Dropped"}, expect=200)
    po = ws.post(f"/supplier-quotes/{supplier_quote(ws, job, req, 'Beta', '430')['id']}/create-purchase-order")
    ws.post(f"/purchase-orders/{po['id']}/approve", expect=200)
    ws.post(f"/purchase-orders/{po['id']}/order", expect=200)
    assert need_status(ws, job, req) == "ordered"
    ws.post(f"/purchase-orders/{po['id']}/receipts", {"items": [{"purchase_order_item_id": po["items"][0]["id"], "quantity_received": 1}], "received_at": "2026-12-29T09:00:00Z"})
    assert need_status(ws, job, req) == "received"


def test_re_issuing_a_drawing_does_not_skip_its_cost_review(ws, job):
    d = approve(ws, ws.post(f"/projects/{job}/drawings", {"title": "Kitchen", "takeoff": two_slabs()})["revisions"][0]["id"])
    assert d["revisions"][0]["review_status"] == "pending"
    d = approve(ws, ws.post(f"/drawings/{d['id']}/revisions", {"takeoff": two_slabs()})["revisions"][0]["id"])
    second = d["revisions"][0]
    assert second["review_status"] == "pending" and second["impact"]["basis"].startswith("quoted take-off")
    assert "reviewed" in d["readiness"]["blockers"][0]
    ws.post(f"/drawing-revisions/{second['id']}/review", {"outcome": "variation_raised", "note": "VO1"}, expect=200)
    # Once accepted, the same measurements need no second review.
    d = approve(ws, ws.post(f"/drawings/{d['id']}/revisions", {"takeoff": two_slabs()})["revisions"][0]["id"])
    assert d["revisions"][0]["review_status"] == "not_required" and d["revisions"][0]["impact"]["basis"] == "revision 2"


def test_cost_change_is_unknown_when_a_job_uses_more_than_one_stone(ws):
    spec = kitchen()
    spec["materials"].append({"key": "m", "name": "Test Marble", "thickness_mm": 30, "slab_length_mm": 3200, "slab_width_mm": 1600})
    spec["pieces"].append({"key": "island", "label": "Island", "material": "m", "shape": {"type": "rectangle", "length": 2400, "width": 900}})
    pricing = commercial(costs=[{"category": "material", "description": "Quartz slab", "quantity": 1, "unit": "slab", "unit_cost": "400"}])
    quote = quote_from_estimate(ws, takeoff=spec, pricing=pricing)["quote_id"]
    ws.post(f"/quotes/{quote}/approve", expect=200)
    job = ws.post(f"/quotes/{quote}/handoff", expect=200)["id"]
    more_marble = copy.deepcopy(spec)
    more_marble["pieces"][1]["quantity"] = 4
    impact = ws.post(f"/projects/{job}/drawings", {"title": "Kitchen", "takeoff": more_marble})["revisions"][0]["impact"]
    assert impact["quantities_changed"] and impact["estimated_material_cost_change"] is None


def test_cost_change_is_unknown_when_the_stone_itself_changes(ws, job):
    spec = kitchen()
    spec["materials"][0]["name"] = "Test Marble"
    spec["pieces"][0]["quantity"] = 4
    impact = ws.post(f"/projects/{job}/drawings", {"title": "Kitchen", "takeoff": spec})["revisions"][0]["impact"]
    assert impact["estimated_material_cost_change"] is None
