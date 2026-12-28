"""P3.1: registration to final payment through the API, compared with results
worked out by hand beforehand (docs/pilot/KITCHEN_WORKED_EXAMPLE.md)."""

import io
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pypdf
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.database.database import SessionLocal
from app.database.models import DrawingRevision, User
from scripts.qa import stone_journey
from scripts.qa.seed_demo_kitchen import main as seed_demo
from tests.ops_helpers import Workspace

EXPECTED = json.loads((Path(__file__).parent / "data" / "kitchen_journey_expected.json").read_text(encoding="utf-8"))


@pytest.fixture()
def owner(client, tmp_path, monkeypatch):
    """Step 1: a real registration. Only the emailed link is replaced: the test
    marks the address verified, because no inbox exists here."""
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    email = f"journey-{uuid.uuid4().hex[:8]}@example.invalid"
    r = client.post("/api/v1/auth/signup", json={"company_name": f"SYNTHETIC Stone {uuid.uuid4().hex[:6]}", "name": "Synthetic Owner", "email": email, "password": "Synthetic-Journey-1!"})
    assert r.status_code == 201, r.text
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    db = SessionLocal()
    user = db.scalar(select(User).where(User.email == email))
    user.email_verified_at = datetime.now(timezone.utc)
    db.commit()
    ws = Workspace.__new__(Workspace)
    ws.db, ws.id, ws.client = db, user.tenant_id, client

    def call(method, path, status, **kw):
        r = client.request(method, f"/api/v1{path}", headers=headers, **kw)
        assert r.status_code == status, f"{method} {path}: {r.status_code} {r.text[:600]}"
        return r

    call("PATCH", "/tenants/me/profile", 200, json={
        "legal_name": "Synthetic Stone Ltd", "address_line1": "1 Synthetic Yard", "postcode": "TE1 1ST", "vat_registered": True, "vat_number": "GB000000000",
        "payment_instructions": "Synthetic: do not pay", "payment_terms_days": 14, "invoice_prefix": "SYN", "invoice_next_number": 1})
    yield call
    ws.close()
    db.close()


def test_kitchen_from_registration_to_final_payment(owner):
    f = stone_journey.run(owner)
    e = EXPECTED["takeoff"]
    t, fab = f["takeoff"]["totals"], f["takeoff"]["fabrication"]
    assert {k: t[k] for k in ("material_area_m2", "finished_area_m2", "waste_allowance_m2", "gross_area_m2", "estimated_slabs")} == {
        k: e[k] for k in ("material_area_m2", "finished_area_m2", "waste_allowance_m2", "gross_area_m2", "estimated_slabs")}
    assert [Decimal(x) for x in (fab["edges_lm"]["polished"], fab["mitre_lm"], fab["joint_lm"], fab["cutout_polish_lm"])] == [
        Decimal(e[k]) for k in ("polished_edge_lm", "mitre_lm", "joint_lm", "sink_polish_lm")]
    assert fab["cutouts"] == e["cutouts"] and f["takeoff"]["fabrication_ready"] is False

    e, p = EXPECTED["quote"], f["position"]
    assert p["contract"]["original"] == {k: e[k] for k in ("net", "vat", "total")}
    assert [s["total"] for s in p["stages"]] == e["stages"]
    assert (p["costs"]["estimated"], p["profit"]["estimated"]["profit"], p["profit"]["estimated"]["margin_percent"]) == (e["estimated_cost"], e["estimated_profit"], e["estimated_margin"])

    e = EXPECTED["purchase"]
    cheapest = next(q for q in f["comparison"]["quotes"] if q["id"] == f["comparison"]["lowest_comparable_id"])
    assert cheapest["supplier_name"] == e["cheapest"]
    assert (Decimal(str(f["order"]["subtotal"])), Decimal(str(f["order"]["total"])), f["order"]["status"]) == (Decimal(e["order_net"]), Decimal(e["order_total"]), "draft")

    # Fabrication stays shut without the material and an approved drawing.
    first, second = json.dumps(f["fabrication_before"]), json.dumps(f["fabrication_part_delivered"])
    assert "no approved drawing" in first and "materials_ready" in first
    assert "materials_ready" in second and "drawings_approved" not in second
    assert f["readiness"]["ready"] is True
    e, row = EXPECTED["slabs"], f["slabs"]["materials"][0]
    assert (row["consumed_slabs"], row["used_area_m2"], row["remnant_area_m2"], row["waste_area_m2"], row["actual_waste_percent"], row["slab_variance"]) == (
        e["consumed"], e["used_m2"], e["remnant_m2"], e["waste_m2"], e["waste_percent"], 0)

    assert "unbilled_variation" in f["unbilled"]
    e = EXPECTED["final"]
    got = {
        "revised_net": p["contract"]["revised"]["net"], "revised_total": p["contract"]["revised"]["total"], "invoiced_net": p["sales"]["invoiced_net"],
        "received": p["sales"]["received"], "outstanding": p["sales"]["outstanding"], "still_to_invoice": p["sales"]["still_to_invoice"],
        "committed": p["costs"]["committed"], "incurred": p["costs"]["incurred"], "forecast_cost": p["costs"]["forecast"],
        "profit": p["profit"]["forecast"]["profit"], "margin": p["profit"]["forecast"]["margin_percent"], "paid_to_suppliers": p["costs"]["paid"], "cash_net": p["cash"]["net"],
        "invoice_numbers": f["invoice_numbers"],
    }
    assert got == e
    assert p["profit"]["to_date"] == p["profit"]["forecast"]  # all invoiced and all costs in
    assert any("whether they were paid is not known" in m for m in p["missing"])
    assert f["overview"]["totals"][0]["forecast_profit"] == e["profit"]
    assert f["workflow"]["stage_key"] == "complete" and f["workflow"]["is_terminal"] is True

    # What the customer receives: right totals, nothing internal.
    documents = [owner("GET", f"/invoices/{i}/pdf", 200).content for i in f["invoice_ids"]]
    texts = ["".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(d)).pages) for d in documents]
    assert "£2,038.32" in texts[0] and "£216.00" in texts[2] and "£1,019.16" in texts[3]
    for text in texts:
        assert "■" not in text and "\ufffd" not in text
        for private in ("2,434.10", "1,812.40", "1,260.00", "420.00", "Check wall is straight", "Edge polishing"):
            assert private not in text


def test_uploaded_drawings_are_known_to_the_file_check(owner, tmp_path, capsys):
    """Otherwise the recovery drill would call every drawing an orphan file."""
    from scripts.qa.uploads_integrity_check import main

    f = stone_journey.run(owner)
    with SessionLocal() as db:
        name = db.scalar(select(DrawingRevision.storage_filename).where(DrawingRevision.storage_filename.is_not(None), DrawingRevision.tenant_id == _tenant(db, f)))
    assert (tmp_path / name).is_file()
    main(["--min-age-minutes", "0"])
    out = json.loads(capsys.readouterr().out)
    assert name not in out["orphan_files"] and name not in out["missing_files"]


def _tenant(db, facts):
    from app.database.models import Project

    return db.get(Project, uuid.UUID(facts["project_id"])).tenant_id


def test_demo_seed_refuses_a_workspace_that_is_not_a_demo(monkeypatch):
    from scripts.qa import seed_demo_kitchen as seed

    monkeypatch.setenv("GEOCORE_DEMO_EMAIL", "x@example.invalid")
    monkeypatch.setenv("GEOCORE_DEMO_PASSWORD", "not-a-real-password")
    replies = {"/auth/login": {"access_token": "t"}, "/tenants/me/profile": {"name": "Real Stone Ltd"}}
    monkeypatch.setattr(seed.Api, "__call__", lambda self, m, path, s, **kw: type("R", (), {"json": staticmethod(lambda: replies[path])}))
    monkeypatch.setattr(stone_journey, "run", lambda *a, **k: pytest.fail("must not run"))
    for given in ("Real Stone Ltd", "Demo"):
        with pytest.raises(SystemExit, match="Refused"):
            seed_demo(["--api", "http://127.0.0.1:1", "--confirm-demo-workspace", given])
