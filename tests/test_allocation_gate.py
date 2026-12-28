"""An allocation must not open the materials gate unless the material is here
and there is enough of it."""

import uuid

import pytest

from tests.test_procurement import _cleanup_tenant, _make_owner_headers, _make_project, _make_tenant, db  # noqa: F401
from tests.test_procurement_stone_gate import _codes, _linked_po, _order, _receive, _requirement, _status


@pytest.fixture()
def job(client, db):  # noqa: F811
    tenant = _make_tenant(db, f"AllocGate{uuid.uuid4().hex[:6]}")
    headers, _ = _make_owner_headers(client, db, tenant, "allocgate")
    yield tenant, headers, _make_project(db, tenant)
    _cleanup_tenant(tenant.id)


def _allocate(client, headers, project, **body):
    return client.post(f"/api/v1/projects/{project.id}/allocations", json=body, headers=headers)


def test_allocating_material_that_never_arrived_does_not_open_the_gate(client, db, job):  # noqa: F811
    tenant, headers, project = job
    req = _requirement(client, headers, project, required_quantity=10, unit="m2")
    r = _allocate(client, headers, project, material_requirement_id=req["id"], quantity=10)
    assert r.status_code == 409, r.text
    assert _codes(db, project, tenant) == ["materials_ready"]


def test_a_part_allocation_does_not_open_the_gate(client, db, job):  # noqa: F811
    tenant, headers, project = job
    req = _requirement(client, headers, project, required_quantity=10, unit="m2")
    po = _linked_po(client, headers, project, req, 10)
    _order(client, headers, po["id"])
    line = po["items"][0]["id"]
    _receive(client, headers, po["id"], [(line, 4)])
    assert _allocate(client, headers, project, material_requirement_id=req["id"], purchase_order_item_id=line, quantity=4).status_code == 201
    assert _status(client, headers, project, req["id"]) == "partially_received"
    assert _codes(db, project, tenant) == ["materials_ready"]
    _receive(client, headers, po["id"], [(line, 6)])
    assert _allocate(client, headers, project, material_requirement_id=req["id"], purchase_order_item_id=line, quantity=6).status_code == 201
    assert _status(client, headers, project, req["id"]) == "allocated"
    assert _codes(db, project, tenant) == []


def test_the_same_delivered_stock_cannot_be_allocated_twice(client, db, job):  # noqa: F811
    tenant, headers, project = job
    req = _requirement(client, headers, project, required_quantity=10, unit="m2")
    po = _linked_po(client, headers, project, req, 10)
    _order(client, headers, po["id"])
    line = po["items"][0]["id"]
    _receive(client, headers, po["id"], [(line, 10)])
    other = _make_project(db, tenant, name="Second job")
    assert _allocate(client, headers, project, purchase_order_item_id=line, quantity=7).status_code == 201
    assert _allocate(client, headers, other, purchase_order_item_id=line, quantity=4).status_code == 409
    assert _allocate(client, headers, other, purchase_order_item_id=line, quantity=3).status_code == 201
