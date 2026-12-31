"""Production drawings: numbered revisions, approvals and readiness to cut.

Rules this module enforces:
* a saved revision's measurements and file never change; a change is a new revision
* the approved revision stays the production drawing until a newer one is approved
* approval needs both the customer and the contractor, and history is append-only
* if approval changes quantities, someone with financial authority must accept
  the consequence before the job counts as ready to cut
"""

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal

from fastapi import UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.activity.models import ActivityEventCreate, ActivityType
from app.activity.service import activity_service
from app.core.config import settings
from app.database import crud
from app.database.models import DrawingDecision, DrawingRevision, ProjectDrawing, ProjectMaterialRequirement
from app.documents.service import ALLOWED_EXTENSIONS, MAX_UPLOAD_BYTES, DisallowedFileTypeError, FileTooLargeError, media_type_for
from app.estimating.geometry import TakeoffSpec, calculate, compare
from app.estimating.service import latest_estimate

OPEN = ("draft", "submitted")
TAKEOFF_SOURCE = "stone_takeoff"


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RevisionIn(_In):
    takeoff: TakeoffSpec | None = None
    change_summary: str | None = Field(default=None, max_length=2000)
    internal_notes: str | None = Field(default=None, max_length=5000)


class DrawingIn(RevisionIn):
    title: str = Field(min_length=1, max_length=200)


class DecisionIn(_In):
    party: Literal["customer", "contractor"]
    decision: Literal["approved", "rejected"]
    decided_by_name: str = Field(min_length=1, max_length=200)
    evidence: str | None = Field(default=None, max_length=2000, description="How it was given: signed copy, email, meeting")


class ReviewIn(_In):
    outcome: Literal["no_price_change", "variation_raised", "cost_absorbed"]
    note: str = Field(min_length=1, max_length=2000)


def material_key(m: dict) -> str:
    return f"{m['name']} {m['thickness_mm']}mm" + (f" {m['finish']}" if m.get("finish") else "")


def slabs_by_material(takeoffs: list[dict]) -> dict[str, int | None]:
    """Slabs per material over several take-offs. None = a piece does not fit."""
    totals: dict[str, int | None] = {}
    for takeoff in takeoffs:
        for m in takeoff["materials"]:
            key, slabs = material_key(m), m["estimated_slabs"]
            totals[key] = None if slabs is None or (key in totals and totals[key] is None) else (totals.get(key) or 0) + slabs
    return totals


def material_cost_effect(before: dict, after: dict, costing: dict | None) -> str | None:
    """Estimated material cost change, only when the costing prices slabs by
    the slab in exactly one line and one stone is used before and after.
    Otherwise unknown, never a guess."""
    if len({material_key(m) for t in (before, after) for m in t["materials"]}) != 1:
        return None
    lines = [c for c in (costing or {}).get("internal", {}).get("costs", []) if c["category"] == "material"]
    old, new = before["totals"]["estimated_slabs"], after["totals"]["estimated_slabs"]
    if len(lines) != 1 or lines[0]["unit"].lower() not in {"slab", "slabs"} or lines[0]["unit_cost"] is None or None in (old, new):
        return None
    return str(((new - old) * Decimal(lines[0]["unit_cost"])).quantize(Decimal("0.01")))


class DrawingService:
    # --- lookups ---------------------------------------------------------

    def _project(self, db: Session, project_id, tenant_id):
        project = crud.get_project_by_id(db, project_id, tenant_id)
        if project is None:
            raise NotFound("Project not found")
        return project

    def _lock_drawing(self, db: Session, drawing_id, tenant_id) -> ProjectDrawing:
        drawing = db.scalar(
            select(ProjectDrawing).where(ProjectDrawing.id == drawing_id, ProjectDrawing.tenant_id == tenant_id)
            .with_for_update().execution_options(populate_existing=True)
        )
        if drawing is None:
            raise NotFound("Drawing not found")
        return drawing

    def revision(self, db: Session, revision_id, tenant_id, *, lock: bool = False) -> DrawingRevision:
        row = db.scalar(select(DrawingRevision).where(DrawingRevision.id == revision_id, DrawingRevision.tenant_id == tenant_id))
        if row is None:
            raise NotFound("Drawing revision not found")
        if lock:
            self._lock_drawing(db, row.drawing_id, tenant_id)
            db.refresh(row)
        return row

    def _revisions(self, db: Session, drawing_id) -> list[DrawingRevision]:
        return list(db.scalars(select(DrawingRevision).where(DrawingRevision.drawing_id == drawing_id).order_by(DrawingRevision.number.desc())))

    def _drawings(self, db: Session, project_id, tenant_id) -> list[ProjectDrawing]:
        return list(db.scalars(
            select(ProjectDrawing).where(ProjectDrawing.project_id == project_id, ProjectDrawing.tenant_id == tenant_id).order_by(ProjectDrawing.created_at)
        ))

    def _log(self, db, tenant_id, kind, title, description):
        activity_service.log(ActivityEventCreate(type=kind, title=title, description=description), tenant_id=tenant_id, db=db)

    # --- revisions -------------------------------------------------------

    def create(self, db: Session, project_id, tenant_id, user_id, data: DrawingIn) -> ProjectDrawing:
        project = self._project(db, project_id, tenant_id)
        drawing = ProjectDrawing(id=uuid.uuid4(), tenant_id=tenant_id, project_id=project.id, title=data.title.strip(), created_by_user_id=user_id)
        db.add(drawing)
        db.flush()
        self._add_revision(db, drawing, 1, user_id, data)
        db.commit()
        return drawing

    def revise(self, db: Session, drawing_id, tenant_id, user_id, data: RevisionIn) -> ProjectDrawing:
        drawing = self._lock_drawing(db, drawing_id, tenant_id)
        revisions = self._revisions(db, drawing.id)
        pending = next((r for r in revisions if r.status in OPEN), None)
        if pending is not None:
            db.rollback()
            raise Conflict(f"Revision {pending.number} is still open. Decide or withdraw it before starting another")
        self._add_revision(db, drawing, revisions[0].number + 1, user_id, data)
        db.commit()
        return drawing

    def _add_revision(self, db, drawing, number, user_id, data: RevisionIn) -> None:
        takeoff = calculate(data.takeoff) if data.takeoff else None
        row = DrawingRevision(
            id=uuid.uuid4(), tenant_id=drawing.tenant_id, drawing_id=drawing.id, number=number, status="draft",
            spec=data.takeoff.model_dump(mode="json") if data.takeoff else None, takeoff=takeoff,
            change_summary=data.change_summary, internal_notes=data.internal_notes, created_by_user_id=user_id,
        )
        db.add(row)
        db.flush()
        row.impact = self._impact(db, drawing, row)
        self._log(db, drawing.tenant_id, ActivityType.DRAWING_REVISED, "Drawing revision created", f"{drawing.title} — revision {number}")

    def _impact(self, db: Session, drawing: ProjectDrawing, revision: DrawingRevision) -> dict:
        """What this revision changes, against the last revision whose costs
        were accepted or, when there is none, against what was quoted. A
        revision still awaiting review is no baseline: comparing with it would
        let its unaccepted changes through."""
        project = crud.get_project_by_id(db, drawing.project_id, drawing.tenant_id)
        estimate = latest_estimate(db, project.quote_id) if project.quote_id else None
        previous = db.scalar(
            select(DrawingRevision).where(
                DrawingRevision.drawing_id == drawing.id, DrawingRevision.id != revision.id,
                DrawingRevision.status.in_(("approved", "superseded")), DrawingRevision.review_status != "pending")
            .order_by(DrawingRevision.number.desc()).limit(1))
        if revision.takeoff is None:
            return {"known": False, "basis": None, "reason": "This drawing has no measurements, so its quantities cannot be checked"}
        if previous is not None:
            if previous.takeoff is None:
                return {"known": False, "basis": None, "reason": f"Revision {previous.number} has no measurements to compare with"}
            base, basis = previous.takeoff, f"revision {previous.number}"
        elif estimate is None:
            return {"known": False, "basis": None, "reason": "There is no quoted take-off to compare with"}
        elif len(self._drawings(db, drawing.project_id, drawing.tenant_id)) > 1:
            return {"known": False, "basis": None, "reason": "The job has several drawings, so one drawing cannot be compared with the whole quote"}
        else:
            base, basis = estimate.takeoff, f"quoted take-off version {estimate.version}"
        effect = material_cost_effect(base, revision.takeoff, estimate.costing if estimate else None)
        return {"known": True, "basis": basis, **compare(base, revision.takeoff), "estimated_material_cost_change": effect}

    def attach_file(self, db: Session, revision_id, tenant_id, file: UploadFile) -> DrawingRevision:
        row = self.revision(db, revision_id, tenant_id, lock=True)
        if row.status != "draft" or row.storage_filename:
            db.rollback()
            raise Conflict("A file can be added once, while the revision is a draft. Create a new revision to change it")
        name = Path(file.filename or "drawing").name
        extension = Path(name).suffix.lower()
        if extension not in ALLOWED_EXTENSIONS:
            db.rollback()
            raise DisallowedFileTypeError(extension)
        folder = Path(settings.upload_dir)
        folder.mkdir(parents=True, exist_ok=True)
        stored = f"{uuid.uuid4()}{extension}"
        size = 0
        try:
            with (folder / stored).open("wb") as out:
                while chunk := file.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise FileTooLargeError(size)
                    out.write(chunk)
            row.original_filename, row.storage_filename = name, stored
            row.content_type, row.size_bytes = media_type_for(stored), size
            db.commit()
        except BaseException:
            # Keep the bytes only if the row that points at them was saved.
            try:
                db.rollback()
                saved = db.scalar(select(DrawingRevision.storage_filename).where(DrawingRevision.id == revision_id)) == stored
            except Exception:
                saved = True
            if not saved:
                (folder / stored).unlink(missing_ok=True)
            raise
        return row

    # --- lifecycle -------------------------------------------------------

    def submit(self, db: Session, revision_id, tenant_id) -> DrawingRevision:
        row = self.revision(db, revision_id, tenant_id, lock=True)
        if row.status != "draft":
            db.rollback()
            raise Conflict("Only a draft revision can be sent for approval")
        if row.takeoff is None and row.storage_filename is None:
            db.rollback()
            raise Conflict("Add measurements or a drawing file before sending this for approval")
        row.status = "submitted"
        self._log(db, tenant_id, ActivityType.DRAWING_REVISED, "Drawing sent for approval", f"Revision {row.number}")
        db.commit()
        return row

    def withdraw(self, db: Session, revision_id, tenant_id) -> DrawingRevision:
        row = self.revision(db, revision_id, tenant_id, lock=True)
        if row.status not in OPEN:
            db.rollback()
            raise Conflict("Only an open revision can be withdrawn")
        row.status = "withdrawn"
        self._log(db, tenant_id, ActivityType.DRAWING_REVISED, "Drawing revision withdrawn", f"Revision {row.number}")
        db.commit()
        return row

    def decide(self, db: Session, revision_id, tenant_id, user_id, data: DecisionIn) -> DrawingRevision:
        row = self.revision(db, revision_id, tenant_id, lock=True)
        given = {d.party for d in db.scalars(select(DrawingDecision).where(DrawingDecision.revision_id == row.id))}
        problem = None
        if row.status != "submitted":
            problem = "Only a revision sent for approval can be approved or rejected"
        elif data.party in given:
            problem = f"The {data.party} has already decided on this revision"
        elif data.party == "customer" and not (data.evidence or "").strip():
            problem = "Record how the customer gave their decision, for example a signed copy or an email"
        if problem:
            db.rollback()
            raise Conflict(problem)
        db.add(DrawingDecision(id=uuid.uuid4(), tenant_id=tenant_id, revision_id=row.id, recorded_by_user_id=user_id, **data.model_dump()))
        drawing = db.get(ProjectDrawing, row.drawing_id)
        if data.decision == "rejected":
            row.status = "rejected"
        elif given | {data.party} == {"customer", "contractor"}:
            row.impact = self._impact(db, drawing, row)
            unchanged = row.impact["known"] and not row.impact["quantities_changed"]
            row.review_status = "not_required" if unchanged else "pending"
            previous = db.scalar(select(DrawingRevision).where(DrawingRevision.drawing_id == drawing.id, DrawingRevision.status == "approved"))
            if previous is not None:
                previous.status = "superseded"
                db.flush()
            row.status = "approved"
        self._log(db, tenant_id, ActivityType.DRAWING_DECISION, f"Drawing {data.decision} by {data.party}",
                  f"{drawing.title} — revision {row.number}, {data.decided_by_name}")
        db.commit()
        return row

    def review(self, db: Session, revision_id, tenant_id, user_id, data: ReviewIn) -> DrawingRevision:
        row = self.revision(db, revision_id, tenant_id, lock=True)
        if row.status != "approved" or row.review_status != "pending":
            db.rollback()
            raise Conflict("This revision has no outstanding cost review")
        row.review_status, row.review_outcome, row.review_note = "reviewed", data.outcome, data.note
        row.reviewed_by_user_id, row.reviewed_at = user_id, datetime.now(timezone.utc)
        self._log(db, tenant_id, ActivityType.DRAWING_REVIEWED, "Drawing cost review completed", f"Revision {row.number} — {data.outcome}")
        db.commit()
        return row

    def compare(self, db: Session, drawing_id, tenant_id, old: int, new: int) -> dict:
        drawing = db.scalar(select(ProjectDrawing).where(ProjectDrawing.id == drawing_id, ProjectDrawing.tenant_id == tenant_id))
        rows = {r.number: r for r in self._revisions(db, drawing.id)} if drawing else {}
        if old not in rows or new not in rows:
            raise NotFound("Drawing revision not found")
        if rows[old].takeoff is None or rows[new].takeoff is None:
            raise Conflict("Both revisions need measurements to be compared")
        return compare(rows[old].takeoff, rows[new].takeoff)

    # --- views -----------------------------------------------------------

    def readiness(self, db: Session, project_id, tenant_id) -> list[dict]:
        out = []
        for drawing in self._drawings(db, project_id, tenant_id):
            revisions = self._revisions(db, drawing.id)
            approved = next((r for r in revisions if r.status == "approved"), None)
            pending = next((r for r in revisions if r.status in OPEN), None)
            blockers = []
            if approved is None:
                blockers.append(f"'{drawing.title}' has no approved drawing")
            elif approved.review_status == "pending":
                blockers.append(f"'{drawing.title}' revision {approved.number} needs its quantity and cost changes reviewed")
            if pending is not None and approved is not None:
                blockers.append(f"'{drawing.title}' revision {pending.number} is still open")
            out.append({
                "drawing_id": drawing.id, "title": drawing.title, "production_revision": approved.number if approved else None,
                "pending_revision": pending.number if pending else None, "ready": not blockers, "blockers": blockers,
            })
        if out and not any(d["blockers"] for d in out):
            out[0]["blockers"] += self.quantity_discrepancies(db, project_id, tenant_id)
            out[0]["ready"] = not out[0]["blockers"]
        return out

    def takeoffs(self, db: Session, project, tenant_id) -> tuple[str, list[dict]]:
        """The measurements to buy and cut from: approved drawings when the job
        has them, otherwise the quoted take-off."""
        drawings = self._drawings(db, project.id, tenant_id)
        if drawings:
            return "approved_drawings", [
                r.takeoff for d in drawings for r in self._revisions(db, d.id) if r.status == "approved" and r.takeoff is not None
            ]
        estimate = latest_estimate(db, project.quote_id) if project.quote_id else None
        return "quoted_takeoff", [estimate.takeoff] if estimate else []

    def listed_slabs(self, db: Session, project_id, tenant_id) -> dict[str, float]:
        rows = db.execute(
            select(ProjectMaterialRequirement.custom_material_name, func.sum(ProjectMaterialRequirement.required_quantity))
            .where(ProjectMaterialRequirement.project_id == project_id, ProjectMaterialRequirement.tenant_id == tenant_id,
                   ProjectMaterialRequirement.source_type == TAKEOFF_SOURCE, ProjectMaterialRequirement.status != "cancelled")
            .group_by(ProjectMaterialRequirement.custom_material_name)
        )
        return {name: float(quantity or 0) for name, quantity in rows}

    def quantity_discrepancies(self, db: Session, project_id, tenant_id) -> list[str]:
        """Only for jobs whose materials list came from a take-off."""
        listed = self.listed_slabs(db, project_id, tenant_id)
        if not listed:
            return []
        needed = slabs_by_material(self.takeoffs(db, self._project(db, project_id, tenant_id), tenant_id)[1])
        return [
            f"{name}: a piece does not fit the slab" if slabs is None
            else f"{name}: the approved drawings need {slabs} slab(s) but the materials list has {listed.get(name, 0):g}"
            for name, slabs in needed.items() if slabs is None or slabs > listed.get(name, 0)
        ]

    def view(self, db: Session, project_id, tenant_id) -> list[dict]:
        self._project(db, project_id, tenant_id)
        ready = {r["drawing_id"]: r for r in self.readiness(db, project_id, tenant_id)}
        out = []
        for drawing in self._drawings(db, project_id, tenant_id):
            revisions = []
            for r in self._revisions(db, drawing.id):
                decisions = db.scalars(select(DrawingDecision).where(DrawingDecision.revision_id == r.id).order_by(DrawingDecision.created_at))
                revisions.append({
                    **{k: getattr(r, k) for k in (
                        "id", "number", "status", "spec", "takeoff", "change_summary", "internal_notes", "original_filename", "size_bytes",
                        "impact", "review_status", "review_outcome", "review_note", "reviewed_at", "created_at")},
                    "decisions": [{k: getattr(d, k) for k in ("party", "decision", "decided_by_name", "evidence", "created_at")} for d in decisions],
                })
            out.append({"id": drawing.id, "title": drawing.title, "created_at": drawing.created_at, "readiness": ready[drawing.id], "revisions": revisions})
        return out


drawing_service = DrawingService()
