"""Shared fixtures for the stone-operations and finance suites."""

import uuid

from sqlalchemy import delete, select, text

from app.auth.security import create_access_token
from app.auth.service import auth_service
from app.database import crud
from app.database.database import Base, SessionLocal
from app.tenants.models import TenantCreate
from app.tenants.service import tenant_service

PASSWORD = "Pytest-Operations-1!"


class Workspace:
    """A throwaway company with an Owner, a Staff user and a customer."""

    def __init__(self, db, client, name="Ops"):
        self.db, self.client = db, client
        tag = uuid.uuid4().hex[:8]
        self.tenant = tenant_service.create(db, TenantCreate(name=f"{name} {tag}"))
        self.id = self.tenant.id
        self.owner = self._user("Owner", tag)
        self.owner_id = self.last_user.id
        self.staff = self._user("Staff", tag)
        self.customer = crud.create_customer(db, id=uuid.uuid4(), tenant_id=self.id, name=f"{name} Customer", email=None, phone=None)

    def _user(self, role, tag):
        user = self.last_user = auth_service.create_user(self.db, tenant_id=self.id, name=f"Pytest {role}", email=f"ops-{role.lower()}-{tag}@example.invalid",
                                        password=PASSWORD, role=role)
        return {"Authorization": "Bearer " + create_access_token(subject=str(user.id), tenant_id=str(self.id), token_version=user.token_version)}

    def call(self, method, path, *, expect=None, headers=None, **kwargs):
        r = self.client.request(method, f"/api/v1{path}", headers=headers or self.owner, **kwargs)
        if expect is not None:
            assert r.status_code == expect, f"{method} {path}: {r.status_code} {r.text[:600]}"
        return r

    def get(self, path, expect=200, **kw):
        return self.call("GET", path, expect=expect, **kw).json()

    def post(self, path, json=None, expect=201, **kw):
        return self.call("POST", path, expect=expect, json=json if json is not None else {}, **kw).json()

    def can_invoice(self):
        """Supplier details an invoice needs. Synthetic values only."""
        for key, value in {"legal_name": "Synthetic Stone Ltd", "address_line1": "1 Test Yard", "postcode": "TE1 1ST", "vat_registered": True, "vat_number": "GB000000000",
                           "payment_instructions": "Synthetic test data: do not pay", "payment_terms_days": 14, "invoice_prefix": "SYN"}.items():
            setattr(self.tenant, key, value)
        self.db.commit()

    def close(self):
        """Remove every row this workspace created, whatever table it is in."""
        self.db.rollback()
        session = SessionLocal()
        try:
            session.execute(text("SET LOCAL session_replication_role = replica"))
            for table in Base.metadata.sorted_tables:
                if "tenant_id" in table.c:
                    session.execute(delete(table).where(table.c.tenant_id == self.id))
            for table in reversed(Base.metadata.sorted_tables):
                for fk in (fk for c in table.c for fk in c.foreign_keys if "tenant_id" not in table.c and not c.nullable):
                    session.execute(delete(table).where(fk.parent.not_in(select(fk.column))))
            session.execute(delete(Base.metadata.tables["tenants"]).where(Base.metadata.tables["tenants"].c.id == self.id))
            session.commit()
        finally:
            session.close()


def kitchen(**overrides):
    """A small L-shaped kitchen used across the suites."""
    return {
        "materials": [{"key": "q", "name": "Test Quartz", "thickness_mm": 20, "finish": "polished", "slab_length_mm": 3200, "slab_width_mm": 1600}],
        "pieces": [{
            "key": "run", "label": "Kitchen run", "material": "q",
            "shape": {"type": "l_shape", "length_a": 3000, "depth_a": 600, "length_b": 2400, "depth_b": 600},
            "cutouts": [{"kind": "hob", "length": 560, "width": 490}],
        }],
        **overrides,
    }


def commercial(**overrides):
    return {
        "costs": [
            {"category": "material", "description": "Slabs", "quantity": 2, "unit": "slab", "unit_cost": "400"},
            {"category": "fabrication", "description": "Shop time", "unit_cost": "350"},
        ],
        "selling_price": "2000", "stages": [{"label": "Deposit", "percent": 50, "due": "On approval"}, {"label": "Balance", "due": "On completion"}],
        **overrides,
    }


def quote_from_estimate(ws, takeoff=None, pricing=None, expect=201):
    return ws.post("/estimating/quotes", {
        "customer_id": str(ws.customer.id), "site_address_line1": "1 Test Street", "postcode": "TE1 1ST",
        "takeoff": takeoff or kitchen(), "pricing": pricing or commercial(),
    }, expect=expect)
