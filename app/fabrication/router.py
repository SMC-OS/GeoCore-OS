"""Drawings, slab stock, supplier quotes and readiness to cut. Internal only."""

import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.dependencies import require_billing_access, require_financial_approver, require_role
from app.auth.models import UserRole
from app.core.config import settings
from app.database import crud
from app.database.database import get_db
from app.database.models import Project, ProjectDrawing, User
from app.documents.service import DisallowedFileTypeError, FileTooLargeError
from app.fabrication.drawings import TAKEOFF_SOURCE, Conflict, DecisionIn, DrawingIn, NotFound, ReviewIn, RevisionIn, drawing_service, slabs_by_material
from app.fabrication.slabs import ConsumeIn, DamageIn, ReserveIn, SlabIn, slab_service
from app.procurement.models import REQUIREMENT_BLOCKING_STATUSES, MaterialRequirementIn
from app.procurement.router import _serialize_po
from app.procurement.service import RequirementLinkError, SupplierNotFoundError, procurement_service
from app.procurement.supplier_quotes import SupplierQuoteIn, SupplierQuoteNotFound, SupplierQuoteState, supplier_quote_service

router = APIRouter(tags=["fabrication"], dependencies=[Depends(require_billing_access)])
_team = require_role(UserRole.OWNER, UserRole.STAFF)


@contextmanager
def _http():
    try:
        yield
    except (NotFound, SupplierQuoteNotFound) as exc:
        raise HTTPException(404, str(exc))
    except (Conflict, SupplierQuoteState) as exc:
        raise HTTPException(409, str(exc))
    except (RequirementLinkError, SupplierNotFoundError):
        raise HTTPException(422, "A line refers to a requirement or supplier that is not available on this project")
    except DisallowedFileTypeError as exc:
        raise HTTPException(422, f"File type '{exc.extension}' is not allowed")
    except FileTooLargeError:
        raise HTTPException(413, "File exceeds the 20MB limit")


def _project_view(db, user, project_id):
    with _http():
        return drawing_service.view(db, project_id, user.tenant_id)


def _drawing_view(db, user, drawing):
    return next(d for d in _project_view(db, user, drawing.project_id) if d["id"] == drawing.id)


def _revision_view(db, user, revision):
    return _drawing_view(db, user, db.get(ProjectDrawing, revision.drawing_id))


# --- Drawings -------------------------------------------------------------


@router.get("/projects/{project_id}/drawings")
def list_drawings(project_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    return _project_view(db, current_user, project_id)


@router.post("/projects/{project_id}/drawings", status_code=201)
def create_drawing(project_id: uuid.UUID, data: DrawingIn, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return _drawing_view(db, current_user, drawing_service.create(db, project_id, current_user.tenant_id, current_user.id, data))


@router.post("/drawings/{drawing_id}/revisions", status_code=201)
def create_drawing_revision(drawing_id: uuid.UUID, data: RevisionIn, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return _drawing_view(db, current_user, drawing_service.revise(db, drawing_id, current_user.tenant_id, current_user.id, data))


@router.get("/drawings/{drawing_id}/compare")
def compare_drawing_revisions(drawing_id: uuid.UUID, old: int = Query(ge=1), new: int = Query(ge=1),
                              current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return drawing_service.compare(db, drawing_id, current_user.tenant_id, old, new)


@router.post("/drawing-revisions/{revision_id}/file")
def upload_drawing_file(revision_id: uuid.UUID, file: UploadFile = File(...), current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return _revision_view(db, current_user, drawing_service.attach_file(db, revision_id, current_user.tenant_id, file))


@router.get("/drawing-revisions/{revision_id}/file")
def download_drawing_file(revision_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        row = drawing_service.revision(db, revision_id, current_user.tenant_id)
    path = Path(settings.upload_dir) / row.storage_filename if row.storage_filename else None
    if path is None or not path.is_file():
        raise HTTPException(404, "This revision has no file")
    return FileResponse(path, media_type=row.content_type, filename=row.original_filename, headers={"X-Content-Type-Options": "nosniff"})


@router.post("/drawing-revisions/{revision_id}/submit")
def submit_drawing(revision_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return _revision_view(db, current_user, drawing_service.submit(db, revision_id, current_user.tenant_id))


@router.post("/drawing-revisions/{revision_id}/withdraw")
def withdraw_drawing(revision_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return _revision_view(db, current_user, drawing_service.withdraw(db, revision_id, current_user.tenant_id))


@router.post("/drawing-revisions/{revision_id}/customer-decision")
def record_customer_decision(revision_id: uuid.UUID, data: DecisionIn, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    """The customer's decision, recorded by the team with its evidence."""
    if data.party != "customer":
        raise HTTPException(422, "Use contractor-decision for the contractor's own approval")
    with _http():
        return _revision_view(db, current_user, drawing_service.decide(db, revision_id, current_user.tenant_id, current_user.id, data))


@router.post("/drawing-revisions/{revision_id}/contractor-decision")
def record_contractor_decision(revision_id: uuid.UUID, data: DecisionIn, current_user: User = Depends(require_financial_approver), db: Session = Depends(get_db)):
    if data.party != "contractor":
        raise HTTPException(422, "Use customer-decision for the customer's approval")
    # The approver is the signed-in person, never a typed name.
    data = data.model_copy(update={"decided_by_name": current_user.name})
    with _http():
        return _revision_view(db, current_user, drawing_service.decide(db, revision_id, current_user.tenant_id, current_user.id, data))


@router.post("/drawing-revisions/{revision_id}/review")
def review_drawing_impact(revision_id: uuid.UUID, data: ReviewIn, current_user: User = Depends(require_financial_approver), db: Session = Depends(get_db)):
    with _http():
        return _revision_view(db, current_user, drawing_service.review(db, revision_id, current_user.tenant_id, current_user.id, data))


@router.get("/projects/{project_id}/fabrication-readiness")
def fabrication_readiness(project_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    tenant_id = current_user.tenant_id
    if crud.get_project_by_id(db, project_id, tenant_id) is None:
        raise HTTPException(404, "Project not found")
    drawings = drawing_service.readiness(db, project_id, tenant_id)
    waiting = [r.description for r in crud.list_material_requirements_by_project(db, project_id, tenant_id) if r.status in REQUIREMENT_BLOCKING_STATUSES]
    blockers = [b for d in drawings for b in d["blockers"]] + [f"Material not here yet: {w}" for w in waiting]
    if not drawings:
        blockers.append("No production drawing has been added to this job")
    return {"project_id": project_id, "ready": not blockers, "blockers": blockers, "drawings": drawings}


@router.post("/projects/{project_id}/requirements/from-takeoff", status_code=201)
def requirements_from_takeoff(project_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    """Add the slabs the take-off needs and the materials list lacks. Running
    it again after a drawing change adds only the difference."""
    tenant_id = current_user.tenant_id
    project = crud.get_project_by_id(db, project_id, tenant_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    basis, takeoffs = drawing_service.takeoffs(db, project, tenant_id)
    needed = slabs_by_material(takeoffs)
    if not needed:
        raise HTTPException(409, "There is no approved drawing or quoted take-off with measurements on this job")
    if None in needed.values():
        raise HTTPException(409, "A piece does not fit its slab. Correct the take-off before ordering material")
    created = []
    for name, slabs in needed.items():
        # Locked and re-read for each material, because creating one commits:
        # a double click finds the first click's row and adds nothing.
        db.scalar(select(Project.id).where(Project.id == project_id).with_for_update())
        listed = drawing_service.listed_slabs(db, project_id, tenant_id)
        if slabs > listed.get(name, 0):
            created.append(procurement_service.create_requirement(db, project_id, tenant_id, current_user.id, MaterialRequirementIn(
                description=name if name not in listed else f"{name} (extra after drawing change)", custom_material_name=name,
                required_quantity=slabs - listed.get(name, 0), unit="slab", source_type=TAKEOFF_SOURCE)))
    listed = drawing_service.listed_slabs(db, project_id, tenant_id)
    return {
        "basis": basis, "created": [{"id": r.id, "description": r.description, "required_quantity": r.required_quantity, "unit": r.unit} for r in created],
        "surplus": [{"material": n, "slabs": q - (needed.get(n) or 0)} for n, q in listed.items() if q > (needed.get(n) or 0)],
    }


# `response_model=Any` keeps Decimal amounts and areas exact, as strings.

# --- Slab stock -----------------------------------------------------------


@router.get("/slabs", response_model=Any)
def list_slabs(status: str | None = Query(default=None, pattern="^(available|reserved|consumed|damaged)$"), material: str | None = Query(default=None, max_length=200),
               project_id: uuid.UUID | None = None, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    return slab_service.list(db, current_user.tenant_id, status=status, material=material, project_id=project_id)


@router.post("/slabs", response_model=Any, status_code=201)
def add_slabs(data: SlabIn, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return slab_service.add(db, current_user.tenant_id, current_user.id, data)


@router.post("/slabs/{slab_id}/reserve", response_model=Any)
def reserve_slab(slab_id: uuid.UUID, data: ReserveIn, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return slab_service.reserve(db, slab_id, current_user.tenant_id, current_user.id, data)


@router.post("/slabs/{slab_id}/release", response_model=Any)
def release_slab(slab_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return slab_service.release(db, slab_id, current_user.tenant_id)


@router.post("/slabs/{slab_id}/consume", response_model=Any)
def consume_slab(slab_id: uuid.UUID, data: ConsumeIn, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return slab_service.consume(db, slab_id, current_user.tenant_id, current_user.id, data)


@router.post("/slabs/{slab_id}/damage", response_model=Any)
def damage_slab(slab_id: uuid.UUID, data: DamageIn, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return slab_service.damage(db, slab_id, current_user.tenant_id, data)


@router.get("/projects/{project_id}/slab-reconciliation", response_model=Any)
def slab_reconciliation(project_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return slab_service.reconciliation(db, project_id, current_user.tenant_id)


# --- Supplier quotes ------------------------------------------------------


@router.get("/projects/{project_id}/supplier-quotes", response_model=Any)
def compare_supplier_quotes(project_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return supplier_quote_service.compare(db, project_id, current_user.tenant_id)


@router.post("/projects/{project_id}/supplier-quotes", response_model=Any, status_code=201)
def record_supplier_quote(project_id: uuid.UUID, data: SupplierQuoteIn, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return supplier_quote_service.record(db, project_id, current_user.tenant_id, current_user.id, data)


@router.post("/supplier-quotes/{quote_id}/create-purchase-order", response_model=Any, status_code=201)
def purchase_order_from_supplier_quote(quote_id: uuid.UUID, current_user: User = Depends(_team), db: Session = Depends(get_db)):
    with _http():
        return _serialize_po(db, supplier_quote_service.select(db, quote_id, current_user.tenant_id, current_user.id))
