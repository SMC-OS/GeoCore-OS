"""Slab stock: what is in the yard, what is held for which job, what was cut."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.activity.models import ActivityEventCreate, ActivityType
from app.activity.service import activity_service
from app.database import crud
from app.database.models import ProjectMaterialRequirement, SlabReservation, StoneSlab, Tenant
from app.fabrication.drawings import TAKEOFF_SOURCE, Conflict, NotFound, drawing_service, material_key, slabs_by_material
from app.procurement.models import QUANTITY_TOLERANCE, REQUIREMENT_BLOCKING_STATUSES
from app.procurement.service import procurement_service

FAMILIES = Literal["marble", "granite", "quartz", "quartzite", "porcelain", "sintered", "other"]
SLAB_UNITS = {"slab", "slabs"}
Mm = Annotated[Decimal, Field(gt=0, le=10_000, decimal_places=2, allow_inf_nan=False)]
Area = Annotated[Decimal, Field(gt=0, le=100, decimal_places=4, allow_inf_nan=False)]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SlabIn(_In):
    material_name: str = Field(min_length=1, max_length=200)
    material_family: FAMILIES
    finish: str | None = Field(default=None, max_length=100)
    thickness_mm: Mm
    length_mm: Mm
    width_mm: Mm
    quantity: int = Field(default=1, ge=1, le=100)
    location: str | None = Field(default=None, max_length=120)
    supplier_name: str | None = Field(default=None, max_length=200)
    supplier_reference: str | None = Field(default=None, max_length=120)
    unit_cost: Annotated[Decimal, Field(ge=0, le=1_000_000, decimal_places=2, allow_inf_nan=False)] | None = None
    purchase_order_item_id: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=2000)


class ReserveIn(_In):
    project_id: uuid.UUID
    material_requirement_id: uuid.UUID | None = None


class Remnant(_In):
    length_mm: Mm
    width_mm: Mm


class ConsumeIn(_In):
    used_area_m2: Area
    remnants: list[Remnant] = Field(default_factory=list, max_length=20)


class DamageIn(_In):
    reason: str = Field(min_length=1, max_length=500)


def area_m2(length, width) -> Decimal:
    return (Decimal(length) * Decimal(width) / 1_000_000).quantize(Decimal("0.0001"), ROUND_HALF_UP)


def slab_key(slab: StoneSlab, *, finish: bool = True) -> str:
    return material_key({"name": slab.material_name, "thickness_mm": f"{slab.thickness_mm.normalize():f}", "finish": slab.finish if finish else None})


def needed_stone(db: Session, requirement: ProjectMaterialRequirement) -> str | None:
    """The stone a need asks for: as typed, or else as picked from the catalogue."""
    if (requirement.custom_material_name or "").strip():
        return requirement.custom_material_name.strip()
    surface = crud.get_catalogue_surface_by_id(db, requirement.catalogue_surface_id, requirement.tenant_id) if requirement.catalogue_surface_id else None
    return surface.canonical_name if surface else None


def is_stone(slab: StoneSlab, needed: str, *, from_takeoff: bool) -> bool:
    """Take-off needs name the stone, thickness and finish, so all three must
    agree; a finish recorded on only one side is not a mismatch. Other needs
    are free text or a catalogue name, so only the name is compared."""
    needed = needed.casefold()
    if not from_takeoff:
        name = slab.material_name.strip().casefold()
        return name in needed or needed in name
    plain = slab_key(slab, finish=False).casefold()
    return needed in (plain, slab_key(slab).casefold()) or (not slab.finish and needed.startswith(f"{plain} "))


class SlabService:
    def _lock(self, db: Session, slab_id, tenant_id) -> StoneSlab:
        slab = db.scalar(select(StoneSlab).where(StoneSlab.id == slab_id, StoneSlab.tenant_id == tenant_id)
                         .with_for_update().execution_options(populate_existing=True))
        if slab is None:
            raise NotFound("Slab not found")
        return slab

    def _live(self, db: Session, slab_id) -> SlabReservation | None:
        return db.scalar(select(SlabReservation).where(SlabReservation.slab_id == slab_id, SlabReservation.status == "active"))

    def _log(self, db, tenant_id, kind, title, description):
        activity_service.log(ActivityEventCreate(type=kind, title=title, description=description), tenant_id=tenant_id, db=db)

    def list(self, db: Session, tenant_id, *, status=None, material=None, project_id=None, limit=200) -> list[dict]:
        stmt = (
            select(StoneSlab, SlabReservation).outerjoin(
                SlabReservation, (SlabReservation.slab_id == StoneSlab.id) & (SlabReservation.status != "released"))
            .where(StoneSlab.tenant_id == tenant_id).order_by(StoneSlab.created_at.desc(), StoneSlab.reference).limit(limit)
        )
        if status:
            stmt = stmt.where(StoneSlab.status == status)
        if material:
            stmt = stmt.where(StoneSlab.material_name.icontains(material, autoescape=True))
        if project_id:
            stmt = stmt.where(SlabReservation.project_id == project_id)
        return [self.out(slab, reservation) for slab, reservation in db.execute(stmt)]

    @staticmethod
    def out(slab: StoneSlab, reservation: SlabReservation | None) -> dict:
        return {
            **{k: getattr(slab, k) for k in (
                "id", "reference", "material_name", "material_family", "finish", "thickness_mm", "length_mm", "width_mm", "location", "supplier_name",
                "supplier_reference", "unit_cost", "status", "parent_slab_id", "purchase_order_item_id", "notes", "created_at")},
            "area_m2": area_m2(slab.length_mm, slab.width_mm), "is_remnant": slab.parent_slab_id is not None,
            "project_id": reservation.project_id if reservation else None,
            "material_requirement_id": reservation.material_requirement_id if reservation else None,
        }

    def add(self, db: Session, tenant_id, user_id, data: SlabIn) -> list[dict]:
        # The tenant row serialises reference numbering and the PO check below.
        db.scalar(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())
        unit_cost = data.unit_cost
        if data.purchase_order_item_id is not None:
            item = crud.get_purchase_order_item_by_id(db, data.purchase_order_item_id)
            po = crud.lock_purchase_order(db, item.purchase_order_id, tenant_id) if item else None
            if po is None:
                raise NotFound("Purchase order line not found")
            # Allocated straight from the delivery means already given to a job.
            left = (crud.sum_received_quantity_for_item(db, item.id) - crud.count_booked_slabs(db, item.id)
                    - crud.sum_allocated_quantity(db, tenant_id, purchase_order_item_id=item.id))
            if item.unit.lower() not in SLAB_UNITS or data.quantity > left + QUANTITY_TOLERANCE:
                db.rollback()
                raise Conflict(f"Only {max(left, 0):g} accepted slab(s) from this order line are left to book in"
                               if item.unit.lower() in SLAB_UNITS else "This order line is not measured in slabs")
            unit_cost = unit_cost if unit_cost is not None else Decimal(str(item.unit_cost))
        number = db.scalar(select(func.count()).select_from(StoneSlab).where(StoneSlab.tenant_id == tenant_id, StoneSlab.parent_slab_id.is_(None)))
        fields = data.model_dump(exclude={"quantity", "unit_cost"})
        slabs = [StoneSlab(id=uuid.uuid4(), tenant_id=tenant_id, reference=f"SLB-{number + n + 1:04d}", unit_cost=unit_cost, created_by_user_id=user_id, **fields)
                 for n in range(data.quantity)]
        db.add_all(slabs)
        self._log(db, tenant_id, ActivityType.SLAB_ADDED, "Slabs added to stock", f"{data.quantity} x {data.material_name}")
        db.commit()
        return [self.out(s, None) for s in slabs]

    def reserve(self, db: Session, slab_id, tenant_id, user_id, data: ReserveIn) -> dict:
        slab = self._lock(db, slab_id, tenant_id)
        project = crud.get_project_by_id(db, data.project_id, tenant_id)
        requirement = crud.get_material_requirement_by_id(db, data.material_requirement_id, tenant_id) if data.material_requirement_id else None
        if project is None or (data.material_requirement_id and (requirement is None or requirement.project_id != project.id or requirement.status == "cancelled")):
            db.rollback()
            raise NotFound("Project or requirement not found")
        if slab.status != "available":
            db.rollback()
            raise Conflict(f"Slab {slab.reference} is {slab.status}, not available")
        needed = needed_stone(db, requirement) if requirement else None
        if needed and not is_stone(slab, needed, from_takeoff=requirement.source_type == TAKEOFF_SOURCE):
            db.rollback()
            raise Conflict(f"Slab {slab.reference} is {slab_key(slab)}, but this requirement is for {needed}")
        reservation = SlabReservation(id=uuid.uuid4(), tenant_id=tenant_id, slab_id=slab.id, project_id=project.id,
                                      material_requirement_id=data.material_requirement_id, status="active", created_by_user_id=user_id)
        slab.status = "reserved"
        db.add(reservation)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise Conflict("This slab is already reserved")
        self._sync(db, requirement)
        self._log(db, tenant_id, ActivityType.SLAB_RESERVED, "Slab reserved", f"{slab.reference} for {project.name}")
        db.commit()
        return self.out(slab, reservation)

    def release(self, db: Session, slab_id, tenant_id) -> dict:
        slab = self._lock(db, slab_id, tenant_id)
        self._close(db, slab, "released", "available")
        self._log(db, tenant_id, ActivityType.SLAB_RELEASED, "Slab released", slab.reference)
        db.commit()
        return self.out(slab, None)

    def damage(self, db: Session, slab_id, tenant_id, data: DamageIn) -> dict:
        """A damaged slab leaves its job, which reopens the material need."""
        slab = self._lock(db, slab_id, tenant_id)
        if slab.status == "available":
            slab.status = "damaged"
        else:
            self._close(db, slab, "released", "damaged")
        self._reopen_purchase(db, slab)
        slab.notes = f"{slab.notes}\n{data.reason}" if slab.notes else data.reason
        self._log(db, tenant_id, ActivityType.SLAB_DAMAGED, "Slab damaged", f"{slab.reference} — {data.reason}")
        db.commit()
        return self.out(slab, None)

    def _reopen_purchase(self, db: Session, slab: StoneSlab) -> None:
        """A delivered slab was counted towards the need it was bought for,
        whether or not it was reserved for it. Damaged, it no longer is."""
        db.flush()
        item = crud.get_purchase_order_item_by_id(db, slab.purchase_order_item_id) if slab.purchase_order_item_id else None
        requirement = crud.get_material_requirement_by_id(db, item.material_requirement_id, slab.tenant_id) if item and item.material_requirement_id else None
        if requirement is not None and requirement.status in ("received", "partially_received"):
            requirement.status = "required"
            db.flush()
            procurement_service._sync_requirement(db, requirement.id, slab.tenant_id, commit=False)

    def _close(self, db, slab, reservation_status, slab_status) -> SlabReservation:
        reservation = self._live(db, slab.id)
        if slab.status != "reserved" or reservation is None:
            db.rollback()
            raise Conflict(f"Slab {slab.reference} is {slab.status}, not reserved")
        reservation.status, reservation.closed_at, slab.status = reservation_status, datetime.now(timezone.utc), slab_status
        db.flush()
        if reservation.material_requirement_id:
            self._sync(db, crud.get_material_requirement_by_id(db, reservation.material_requirement_id, slab.tenant_id))
        return reservation

    def consume(self, db: Session, slab_id, tenant_id, user_id, data: ConsumeIn) -> dict:
        slab = self._lock(db, slab_id, tenant_id)
        reservation = self._live(db, slab.id)
        blockers = [b for d in drawing_service.readiness(db, reservation.project_id, tenant_id) for b in d["blockers"]] if reservation else []
        total = area_m2(slab.length_mm, slab.width_mm)
        kept = sum((area_m2(r.length_mm, r.width_mm) for r in data.remnants), Decimal(0))
        problem = "Not ready to cut: " + "; ".join(blockers) if blockers else (
            f"Used area and remnants come to {data.used_area_m2 + kept} m2 but the slab is {total} m2" if data.used_area_m2 + kept > total else None)
        if problem:
            db.rollback()
            raise Conflict(problem)
        reservation = self._close(db, slab, "consumed", "consumed")
        reservation.used_area_m2, reservation.remnant_area_m2, reservation.waste_area_m2 = data.used_area_m2, kept, total - data.used_area_m2 - kept
        for n, r in enumerate(data.remnants, start=1):
            # No value is put on a remnant: its cost stayed with the job.
            db.add(StoneSlab(
                id=uuid.uuid4(), tenant_id=tenant_id, reference=f"{slab.reference}-R{n}", material_name=slab.material_name, material_family=slab.material_family,
                finish=slab.finish, thickness_mm=slab.thickness_mm, length_mm=r.length_mm, width_mm=r.width_mm, location=slab.location,
                supplier_name=slab.supplier_name, supplier_reference=slab.supplier_reference, parent_slab_id=slab.id, created_by_user_id=user_id))
        self._log(db, tenant_id, ActivityType.SLAB_CONSUMED, "Slab cut", f"{slab.reference}: used {data.used_area_m2} m2, waste {reservation.waste_area_m2} m2")
        db.commit()
        return {**self.out(slab, reservation), "used_area_m2": data.used_area_m2, "remnant_area_m2": kept, "waste_area_m2": reservation.waste_area_m2}

    def _sync(self, db: Session, requirement: ProjectMaterialRequirement | None) -> None:
        """Stock held for a requirement measured in slabs satisfies it once
        there are enough whole slabs; losing one reopens it. An offcut can be
        held too, but does not stand in for a slab."""
        if requirement is None or requirement.required_quantity is None or (requirement.unit or "").lower() not in SLAB_UNITS:
            return
        held = db.scalar(select(func.count()).select_from(SlabReservation).join(StoneSlab, StoneSlab.id == SlabReservation.slab_id).where(
            StoneSlab.parent_slab_id.is_(None),
            SlabReservation.material_requirement_id == requirement.id, SlabReservation.status.in_(("active", "consumed"))))
        enough = held >= requirement.required_quantity - QUANTITY_TOLERANCE
        if enough and requirement.status in REQUIREMENT_BLOCKING_STATUSES | {"received"}:
            requirement.status = "allocated"
        elif not enough and requirement.status == "allocated":
            if crud.sum_allocated_quantity(db, requirement.tenant_id, material_requirement_id=requirement.id) < requirement.required_quantity:
                requirement.status = "required"
                db.flush()
                procurement_service._sync_requirement(db, requirement.id, requirement.tenant_id, commit=False)
                # Delivered but no longer held for the job: the need is open again.
                if requirement.status == "received":
                    requirement.status = "required"
        db.flush()

    def reconciliation(self, db: Session, project_id, tenant_id) -> dict:
        project = crud.get_project_by_id(db, project_id, tenant_id)
        if project is None:
            raise NotFound("Project not found")
        basis, takeoffs = drawing_service.takeoffs(db, project, tenant_id)
        estimated = slabs_by_material(takeoffs)
        waste = {material_key(m): m for t in takeoffs for m in t["materials"]}
        rows: dict[str, dict] = {}
        for slab, r in db.execute(select(StoneSlab, SlabReservation).join(SlabReservation, SlabReservation.slab_id == StoneSlab.id).where(
                SlabReservation.project_id == project_id, SlabReservation.tenant_id == tenant_id, SlabReservation.status != "released")):
            key = slab_key(slab)
            row = rows.setdefault(key, {"reserved_slabs": 0, "consumed_slabs": 0, "slab_area_m2": Decimal(0), "used_area_m2": Decimal(0),
                                        "remnant_area_m2": Decimal(0), "waste_area_m2": Decimal(0)})
            if r.status == "active":
                row["reserved_slabs"] += 1
                continue
            row["consumed_slabs"] += 1
            row["slab_area_m2"] += area_m2(slab.length_mm, slab.width_mm)
            for field in ("used_area_m2", "remnant_area_m2", "waste_area_m2"):
                row[field] += getattr(r, field)
        empty = {"reserved_slabs": 0, "consumed_slabs": 0, "slab_area_m2": Decimal(0), "used_area_m2": Decimal(0), "remnant_area_m2": Decimal(0), "waste_area_m2": Decimal(0)}
        out = []
        for key in sorted(set(estimated) | set(rows)):
            row, slabs = rows.get(key, empty), estimated.get(key)
            out.append({
                "material": key, "estimated_slabs": slabs, "estimated_waste_percent": waste[key]["waste_percent"] if key in waste else None, **row,
                "actual_waste_percent": (row["waste_area_m2"] / row["slab_area_m2"] * 100).quantize(Decimal("0.01"), ROUND_HALF_UP) if row["slab_area_m2"] else None,
                "slab_variance": row["consumed_slabs"] - slabs if slabs is not None and row["consumed_slabs"] else None,
            })
        return {"project_id": project_id, "basis": basis if takeoffs else None, "materials": out}


slab_service = SlabService()
