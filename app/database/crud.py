"""Minimal CRUD helpers backing the Postgres-backed repositories.

Sprint 002 added the operations app/activity and app/notifications need.
Sprint 003 added the small set app/auth needs against `users`. Sprint 004
added `customers` (app/customers/). Sprint 005 added `materials`
(app/materials/) — internal only, no API surface of its own. Sprint 006
added `projects` (app/projects/), including a status-update helper. Sprint
007 adds `quotes` (app/quotes/) — the last of the 7 tables to get real
CRUD, plus two aggregate helpers (count_quotes_today, sum_quotes_revenue)
backing the now-real /api/v1/dashboard. Sprint 008 adds `tenants`
(app/tenants/) — schema/CRUD only, no query above filters by tenant yet.
Sprint 011 adds `invitations` (app/invitations/) — the first table that
lets a tenant have more than one user.

Sprint 012 (ADR-029) — every customers/projects/quotes/activity_log/
notifications function below now takes a required `tenant_id` (except the
`create_*` helpers for quotes/activity_log/notifications, which keep it
optional — an anonymous /quote|/estimate call or a seed row has no
tenant) and filters/checks ownership by it. `materials` stays unfiltered
by design (shared reference catalogue, not tenant-owned data — see
docs/DECISIONS.md ADR-029). `tenants`/`invitations` CRUD is unchanged
(already correctly scoped or scoped at the router, respectively).
"""

import uuid
from datetime import date, datetime

from sqlalchemy import delete as sa_delete, func, or_ as sa_or, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.models import (
    ActivityLog,
    Appointment,
    Automation,
    AutomationRun,
    CatalogueBrand,
    CatalogueCollection,
    CatalogueManufacturer,
    CatalogueSupplier,
    CatalogueSurface,
    CatalogueSurfaceVariant,
    Communication,
    Customer,
    Document,
    EmailSuppression,
    EmailVerificationToken,
    Invitation,
    Material,
    Message,
    NotificationRecord,
    PasswordResetToken,
    PortalLink,
    ProcessedEmailEvent,
    ProcessedStripeEvent,
    Project,
    ProjectCostEntry,
    ProjectMaterialAllocation,
    ProjectMaterialRequirement,
    ProjectWorkflowHistory,
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseReceipt,
    PurchaseReceiptItem,
    Quote,
    QuoteItem,
    StoneSlab,
    Subscription,
    Task,
    Tenant,
    TenantCatalogueOverride,
    TenantSupplierAccount,
    User,
    Variation,
    VariationItem,
    WorkflowStage,
    WorkflowTemplate,
    WorkflowTransition,
)
from app.money import totals_by_currency
from app.catalogue import search_terms
from app.procurement.models import REQUIREMENT_BLOCKING_STATUSES, is_po_late


def create_activity_log(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    type: str,
    title: str,
    description: str | None,
    timestamp: datetime,
    commit: bool = True,
) -> ActivityLog:
    row = ActivityLog(
        id=id,
        tenant_id=tenant_id,
        type=type,
        title=title,
        description=description,
        timestamp=timestamp,
    )
    db.add(row)
    # Sprint 021 — commit=False lets a caller (currently only
    # ProjectService.convert_to_customer) fold this write into its own
    # transaction instead of committing here. Every existing caller keeps
    # the default, unchanged commit-here behavior.
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(row)
    return row


def list_activity_log(db: Session, tenant_id: uuid.UUID, limit: int = 20) -> list[ActivityLog]:
    stmt = (
        select(ActivityLog)
        .where(ActivityLog.tenant_id == tenant_id)
        .order_by(ActivityLog.timestamp.desc())
        .limit(limit)
    )
    return list(db.scalars(stmt))


def count_activity_log(db: Session) -> int:
    return db.query(ActivityLog).count()


def create_notification(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    title: str,
    message: str,
    type: str,
    timestamp: datetime,
    read: bool = False,
    recipient_user_id: uuid.UUID | None = None,
    source_type: str | None = None,
    source_id: uuid.UUID | None = None,
    dedupe_key: str | None = None,
    commit: bool = True,
) -> NotificationRecord:
    row = NotificationRecord(
        id=id,
        tenant_id=tenant_id,
        title=title,
        message=message,
        type=type,
        timestamp=timestamp,
        read=read,
        recipient_user_id=recipient_user_id,
        source_type=source_type,
        source_id=source_id,
        dedupe_key=dedupe_key,
    )
    db.add(row)
    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()
    return row


def get_notification_by_dedupe_key(db: Session, dedupe_key: str) -> NotificationRecord | None:
    stmt = select(NotificationRecord).where(NotificationRecord.dedupe_key == dedupe_key)
    return db.scalars(stmt).first()


def list_notifications(
    db: Session, tenant_id: uuid.UUID, user_id: uuid.UUID, limit: int = 50
) -> list[NotificationRecord]:
    # Sprint 024 — tenant-wide broadcasts (recipient_user_id IS NULL, the
    # only kind that existed before this sprint) stay visible to every
    # tenant member, unchanged; a set recipient_user_id scopes a row to
    # exactly that user (docs/SPRINTS/sprint-024.md §6).
    stmt = (
        select(NotificationRecord)
        .where(
            NotificationRecord.tenant_id == tenant_id,
            (NotificationRecord.recipient_user_id.is_(None))
            | (NotificationRecord.recipient_user_id == user_id),
        )
        .order_by(NotificationRecord.timestamp.desc())
        .limit(limit)
    )
    return list(db.scalars(stmt))


def count_notifications(db: Session) -> int:
    return db.query(NotificationRecord).count()


def mark_notification_read(
    db: Session, notification_id: uuid.UUID, tenant_id: uuid.UUID, user_id: uuid.UUID
) -> NotificationRecord | None:
    stmt = select(NotificationRecord).where(
        NotificationRecord.id == notification_id,
        NotificationRecord.tenant_id == tenant_id,
        (NotificationRecord.recipient_user_id.is_(None))
        | (NotificationRecord.recipient_user_id == user_id),
    )
    row = db.scalars(stmt).first()
    if row is None:
        return None
    row.read = True
    db.commit()
    db.refresh(row)
    return row


def create_user(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    name: str,
    email: str,
    password_hash: str,
    role: str | None = None,
    email_verified_at: datetime | None = None,
) -> User:
    row = User(
        id=id,
        tenant_id=tenant_id,
        name=name,
        email=email,
        password_hash=password_hash,
        role=role,
        email_verified_at=email_verified_at,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_user_by_email(db: Session, email: str) -> User | None:
    stmt = select(User).where(User.email == email)
    return db.scalars(stmt).first()


def get_user_by_id(db: Session, user_id: uuid.UUID) -> User | None:
    return db.get(User, user_id)


def count_users(db: Session) -> int:
    return db.query(User).count()


def list_users_by_tenant(db: Session, tenant_id: uuid.UUID) -> list[User]:
    stmt = select(User).where(User.tenant_id == tenant_id).order_by(User.created_at)
    return list(db.scalars(stmt))


def update_user_active(db: Session, user_id: uuid.UUID, is_active: bool) -> User | None:
    row = db.get(User, user_id)
    if row is None:
        return None
    row.is_active = is_active
    db.commit()
    db.refresh(row)
    return row


def set_user_email_verified_at(db: Session, user_id: uuid.UUID, verified_at: datetime) -> User | None:
    row = db.get(User, user_id)
    if row is None:
        return None
    row.email_verified_at = verified_at
    db.commit()
    db.refresh(row)
    return row


def set_user_password(db: Session, user_id: uuid.UUID, *, password_hash: str) -> User | None:
    row = db.get(User, user_id)
    if row is None:
        return None
    row.password_hash = password_hash
    # Revokes every existing session — see User.token_version's own
    # docstring for why this is an integer counter, not a timestamp.
    row.token_version += 1
    db.commit()
    db.refresh(row)
    return row


def create_email_verification_token(
    db: Session,
    *,
    id: uuid.UUID,
    user_id: uuid.UUID,
    token_hash: str,
    expires_at: datetime,
) -> EmailVerificationToken:
    row = EmailVerificationToken(
        id=id, user_id=user_id, token_hash=token_hash, expires_at=expires_at
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def create_password_reset_token(
    db: Session,
    *,
    id: uuid.UUID,
    user_id: uuid.UUID,
    token_hash: str,
    expires_at: datetime,
) -> PasswordResetToken:
    row = PasswordResetToken(id=id, user_id=user_id, token_hash=token_hash, expires_at=expires_at)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_email_verification_token_by_hash(db: Session, token_hash: str) -> EmailVerificationToken | None:
    stmt = select(EmailVerificationToken).where(EmailVerificationToken.token_hash == token_hash)
    return db.scalars(stmt).first()


def mark_email_verification_token_used(
    db: Session, token_id: uuid.UUID, used_at: datetime
) -> EmailVerificationToken | None:
    row = db.get(EmailVerificationToken, token_id)
    if row is None:
        return None
    row.used_at = used_at
    db.commit()
    db.refresh(row)
    return row


def get_password_reset_token_by_hash(db: Session, token_hash: str) -> PasswordResetToken | None:
    stmt = select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash)
    return db.scalars(stmt).first()


def mark_password_reset_token_used(
    db: Session, token_id: uuid.UUID, used_at: datetime
) -> PasswordResetToken | None:
    row = db.get(PasswordResetToken, token_id)
    if row is None:
        return None
    row.used_at = used_at
    db.commit()
    db.refresh(row)
    return row


def create_customer(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    name: str,
    email: str | None = None,
    phone: str | None = None,
    # Sprint 036 (Workstream D) — the construction customer record. Every
    # one is keyword-only with a default, so every existing caller
    # (CustomerService.create, ProjectService.convert_to_customer) keeps
    # working untouched and a three-field customer stays a valid customer.
    customer_type: str = "individual",
    company_name: str | None = None,
    address_line1: str | None = None,
    address_line2: str | None = None,
    city: str | None = None,
    postcode: str | None = None,
    notes: str | None = None,
    commit: bool = True,
) -> Customer:
    row = Customer(
        id=id,
        tenant_id=tenant_id,
        name=name,
        email=email,
        phone=phone,
        customer_type=customer_type,
        company_name=company_name,
        address_line1=address_line1,
        address_line2=address_line2,
        city=city,
        postcode=postcode,
        notes=notes,
    )
    db.add(row)
    # Sprint 021 — commit=False lets a caller (currently only
    # ProjectService.convert_to_customer) fold this write into its own
    # transaction instead of committing here. Every existing caller keeps
    # the default, unchanged commit-here behavior. flush() still runs so
    # row.created_at (server_default) and row.id are populated for the
    # caller before its own commit.
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(row)
    return row


def get_customer_by_id(db: Session, customer_id: uuid.UUID, tenant_id: uuid.UUID) -> Customer | None:
    stmt = select(Customer).where(Customer.id == customer_id, Customer.tenant_id == tenant_id)
    return db.scalars(stmt).first()


def list_customers(db: Session, tenant_id: uuid.UUID, limit: int = 20) -> list[Customer]:
    stmt = (
        select(Customer)
        .where(Customer.tenant_id == tenant_id)
        .order_by(Customer.created_at.desc())
        .limit(limit)
    )
    return list(db.scalars(stmt))


def count_customers(db: Session, tenant_id: uuid.UUID) -> int:
    return db.query(Customer).filter(Customer.tenant_id == tenant_id).count()


def create_material(
    db: Session,
    *,
    id: uuid.UUID,
    name: str,
    category: str | None,
    thickness: str | None,
    slab_size: str | None,
    finish: str | None,
    price: float | None,
) -> Material:
    row = Material(
        id=id,
        name=name,
        category=category,
        thickness=thickness,
        slab_size=slab_size,
        finish=finish,
        price=price,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_materials(db: Session) -> list[Material]:
    stmt = select(Material).order_by(Material.category, Material.name, Material.thickness)
    return list(db.scalars(stmt))


def get_material_by_name_and_thickness(db: Session, name: str, thickness: str) -> Material | None:
    stmt = select(Material).where(
        func.lower(Material.name) == name.lower(),
        func.lower(Material.thickness) == thickness.lower(),
    )
    return db.scalars(stmt).first()


def count_materials(db: Session) -> int:
    return db.query(Material).count()


def create_project(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    name: str,
    customer_id: uuid.UUID | None,
    notes: str | None,
    status: str,
    quote_id: uuid.UUID | None = None,
    currency: str | None = None,
    # Sprint 036 (Workstream F). Keyword-only with defaults, so the
    # quote-handoff caller and every existing test keep working with the
    # original signature.
    project_type: str | None = None,
    description: str | None = None,
    site_address_line1: str | None = None,
    site_address_line2: str | None = None,
    site_city: str | None = None,
    site_postcode: str | None = None,
    start_date=None,
    target_completion_date=None,
    estimated_value: float | None = None,
    # GeoCore Premium OS Plan 01 (Sprint 040) — required (no default):
    # projects.workflow_template_id/workflow_stage_id are NOT NULL, so
    # every caller must resolve a real binding (see
    # app.workflows.service.resolve_initial_binding) before calling this.
    # Only two callers exist (ProjectService.create, QuoteService.handoff)
    # and both do so.
    workflow_template_id: uuid.UUID,
    workflow_stage_id: uuid.UUID,
    commit: bool = True,
) -> Project:
    row = Project(
        id=id,
        tenant_id=tenant_id,
        name=name,
        customer_id=customer_id,
        notes=notes,
        status=status,
        quote_id=quote_id,
        currency=currency or tenant_currency(db, tenant_id),
        project_type=project_type,
        description=description,
        site_address_line1=site_address_line1,
        site_address_line2=site_address_line2,
        site_city=site_city,
        site_postcode=site_postcode,
        start_date=start_date,
        target_completion_date=target_completion_date,
        estimated_value=estimated_value,
        workflow_template_id=workflow_template_id,
        workflow_stage_id=workflow_stage_id,
    )
    db.add(row)
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(row)
    return row


# Sprint 036 (Workstream D/F) — the first partial-update helpers in this
# module. Both take an already-validated dict of column -> value from
# their service and apply only the keys present, so "field omitted" and
# "field explicitly set to null" stay distinguishable all the way from the
# HTTP body to the row (see CustomerUpdate/ProjectUpdate's
# model_dump(exclude_unset=True)).
#
# The allowlists are the point: a caller cannot reach tenant_id, id,
# created_at or status through these, so no partial update can move a row
# between tenants or bypass the status-transition rules in
# ProjectService.update_status.
_CUSTOMER_UPDATABLE = frozenset(
    {
        "name",
        "email",
        "phone",
        "customer_type",
        "company_name",
        "address_line1",
        "address_line2",
        "city",
        "postcode",
        "notes",
    }
)

_PROJECT_UPDATABLE = frozenset(
    {
        "name",
        "notes",
        "customer_id",
        "project_type",
        "description",
        "site_address_line1",
        "site_address_line2",
        "site_city",
        "site_postcode",
        "start_date",
        "target_completion_date",
        "estimated_value",
    }
)


def update_customer(
    db: Session, customer_id: uuid.UUID, tenant_id: uuid.UUID, changes: dict
) -> Customer | None:
    row = get_customer_by_id(db, customer_id, tenant_id)
    if row is None:
        return None
    for field, value in changes.items():
        if field in _CUSTOMER_UPDATABLE:
            setattr(row, field, value)
    db.commit()
    db.refresh(row)
    return row


def update_project(
    db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID, changes: dict
) -> Project | None:
    row = get_project_by_id(db, project_id, tenant_id)
    if row is None:
        return None
    for field, value in changes.items():
        if field in _PROJECT_UPDATABLE:
            setattr(row, field, value)
    db.commit()
    db.refresh(row)
    return row


def get_project_by_id(db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID) -> Project | None:
    stmt = select(Project).where(Project.id == project_id, Project.tenant_id == tenant_id)
    return db.scalars(stmt).first()


def get_project_by_quote_id(db: Session, quote_id: uuid.UUID, tenant_id: uuid.UUID) -> Project | None:
    stmt = select(Project).where(Project.quote_id == quote_id, Project.tenant_id == tenant_id)
    return db.scalars(stmt).first()


def list_projects(db: Session, tenant_id: uuid.UUID, limit: int = 20) -> list[Project]:
    stmt = (
        select(Project)
        .where(Project.tenant_id == tenant_id)
        .order_by(Project.created_at.desc())
        .limit(limit)
    )
    return list(db.scalars(stmt))


def list_projects_by_status(db: Session, status: str) -> list[Project]:
    """Sprint 024 (docs/SPRINTS/sprint-024.md) — deliberately not
    tenant-scoped: the follow-up automation is an internal job that scans
    every tenant, tagging each created notification with that Project's
    own tenant_id (never the caller's, since there is no caller)."""
    stmt = select(Project).where(Project.status == status)
    return list(db.scalars(stmt))


def count_projects(db: Session, tenant_id: uuid.UUID) -> int:
    return db.query(Project).filter(Project.tenant_id == tenant_id).count()


def update_project_status(
    db: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    status: str,
    *,
    commit: bool = True,
) -> Project | None:
    stmt = select(Project).where(Project.id == project_id, Project.tenant_id == tenant_id)
    row = db.scalars(stmt).first()
    if row is None:
        return None
    row.status = status
    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()
    return row


def update_project_assignment(
    db: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    assigned_user_id: uuid.UUID | None,
    *,
    commit: bool = True,
) -> Project | None:
    stmt = select(Project).where(Project.id == project_id, Project.tenant_id == tenant_id)
    row = db.scalars(stmt).first()
    if row is None:
        return None
    row.assigned_user_id = assigned_user_id
    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()
    return row


def update_project_customer(
    db: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID,
    commit: bool = True,
) -> Project | None:
    stmt = select(Project).where(Project.id == project_id, Project.tenant_id == tenant_id)
    row = db.scalars(stmt).first()
    if row is None:
        return None
    row.customer_id = customer_id
    # Sprint 021 — commit=False lets a caller (currently only
    # ProjectService.convert_to_customer) fold this write into its own
    # transaction instead of committing here. Every existing caller keeps
    # the default, unchanged commit-here behavior.
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(row)
    return row


def create_general_quote(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID | None,
    currency: str,
    fields: dict,
    commit: bool = True,
) -> Quote:
    """Sprint 036 (Workstream E) — the general construction quote's own
    INSERT, separate from create_quote() above rather than adding a dozen
    more keyword arguments to it.

    They are separate because they write genuinely different rows.
    create_quote() writes a stone quote: every slab column populated,
    quote_kind 'stone'. This writes a general quote: every slab column
    left NULL, quote_kind 'general'. Folding both into one function with
    twenty-odd optional parameters would make it possible to construct a
    row that is neither — a "general" quote carrying a half-populated
    material, or a stone quote with no dimensions — which is exactly the
    state the quote_kind discriminator exists to make unrepresentable.

    `fields` is a dict of already-validated column values from
    QuoteService, filtered through _GENERAL_QUOTE_COLUMNS so a caller
    cannot reach tenant_id, status or a slab column through it.
    """
    row = Quote(
        id=id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        quote_kind="general",
        currency=currency,
        # The pre-Sprint-036 flag columns are frozen at their stone
        # meaning and are not part of a general quote at all. They are
        # set explicitly rather than left to the server default so it is
        # visible here that their absence is a decision, not an oversight.
        island=False,
        waterfall=0,
        splashback=False,
        upstands=False,
        **{key: value for key, value in fields.items() if key in _GENERAL_QUOTE_COLUMNS},
    )
    db.add(row)
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(row)
    return row


# The only columns a general-quote create/update may write. Everything
# else on `quotes` — tenant_id, customer_id, quote_kind, status,
# approved_*, and every slab column — is either set explicitly by the
# service or off limits to a client-supplied payload entirely.
_GENERAL_QUOTE_COLUMNS = frozenset(
    {
        "title",
        "trade",
        "site_address_line1",
        "site_address_line2",
        "site_city",
        "site_postcode",
        "scope_of_works",
        "notes",
        "exclusions",
        "terms",
        "valid_until",
        "postcode",
        "vat_rate",
        "subtotal",
        "discount_amount",
        "price_before_vat",
        "vat",
        "total",
    }
)


def update_general_quote(
    db: Session, quote_id: uuid.UUID, tenant_id: uuid.UUID, changes: dict
) -> Quote | None:
    """Sprint 036 — partial update of a general quote's envelope and
    recomputed totals. Same allowlist as create: `customer_id` is applied
    separately by the service (it needs a tenant-ownership check the
    allowlist cannot express), and no key outside
    _GENERAL_QUOTE_COLUMNS can be written through here at all."""
    row = get_quote_by_id(db, quote_id, tenant_id)
    if row is None:
        return None
    for field, value in changes.items():
        if field in _GENERAL_QUOTE_COLUMNS or field == "customer_id":
            setattr(row, field, value)
    db.commit()
    db.refresh(row)
    return row


def replace_quote_items(db: Session, quote: Quote, items: list[dict], *, commit: bool = True) -> None:
    """Sprint 036 — wholesale replacement of a quote's line items.

    Uses the existing `Quote.items` relationship with its
    delete-orphan cascade (the one relationship() in this schema) rather
    than a bulk DELETE, so ordering, the cascade and the identity map stay
    consistent with how items are read everywhere else. One commit, so a
    failed replacement leaves the previous set intact rather than a quote
    with no lines.
    """
    quote.items.clear()
    db.flush()
    for index, item in enumerate(items):
        quote.items.append(QuoteItem(id=uuid.uuid4(), position=index, **item))
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(quote)


def mark_quote_sent(
    db: Session, quote_id: uuid.UUID, tenant_id: uuid.UUID, sent_at: datetime
) -> Quote | None:
    row = get_quote_by_id(db, quote_id, tenant_id)
    if row is None:
        return None
    row.status = "sent"
    row.sent_at = sent_at
    db.commit()
    db.refresh(row)
    return row


def list_projects_with_start_date(db: Session) -> list[Project]:
    """Sprint 036 — every project that has a start date at all, for the
    automation scan. Deliberately not tenant-scoped, same rationale as
    list_projects_by_status (Sprint 024): the job has no caller. The scan
    itself groups rules by tenant and only ever evaluates a project
    against its own workspace's rules."""
    stmt = select(Project).where(Project.start_date.is_not(None))
    return list(db.scalars(stmt))


def list_projects_in_date_window(
    db: Session, tenant_id: uuid.UUID, start: date, end: date
) -> list[Project]:
    """Sprint 036 (Workstream K) — projects whose start OR target
    completion date falls in the window. Both are returned by the same
    query so the calendar makes one round trip and then emits one item per
    date it finds, rather than two queries the caller has to merge."""
    stmt = (
        select(Project)
        .where(
            Project.tenant_id == tenant_id,
            sa_or(
                Project.start_date.between(start, end),
                Project.target_completion_date.between(start, end),
            ),
        )
        .order_by(Project.start_date.asc().nullslast())
    )
    return list(db.scalars(stmt))


def list_quotes_expiring_in_window(
    db: Session, tenant_id: uuid.UUID, start: date, end: date
) -> list[Quote]:
    stmt = (
        select(Quote)
        .where(
            Quote.tenant_id == tenant_id,
            Quote.valid_until.is_not(None),
            Quote.valid_until.between(start, end),
        )
        .order_by(Quote.valid_until.asc())
    )
    return list(db.scalars(stmt))


def list_appointments_in_window(
    db: Session, tenant_id: uuid.UUID, start: datetime, end: datetime
) -> list[Appointment]:
    stmt = (
        select(Appointment)
        .where(
            Appointment.tenant_id == tenant_id,
            Appointment.scheduled_at >= start,
            Appointment.scheduled_at <= end,
        )
        .order_by(Appointment.scheduled_at.asc())
    )
    return list(db.scalars(stmt))


def list_quotes_by_status(db: Session, status: str) -> list[Quote]:
    """Sprint 036 — deliberately NOT tenant-scoped, for exactly the same
    reason as list_projects_by_status (Sprint 024): the automation scan job
    has no caller and therefore no tenant, and tags every side effect with
    the subject row's own tenant_id."""
    stmt = select(Quote).where(Quote.status == status)
    return list(db.scalars(stmt))


def create_quote(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    customer_id: uuid.UUID | None,
    material: str,
    thickness: str,
    kitchen_length: float,
    quantity: int,
    length_mm: float,
    width_mm: float,
    thickness_mm: float | None,
    unit_input: str,
    island: bool,
    waterfall: int,
    splashback: bool,
    splashback_length_mm: float | None,
    upstands: bool,
    upstands_length_mm: float | None,
    postcode: str | None,
    price_per_slab: float,
    price_before_vat: float,
    vat: float,
    total: float,
    # Sprint 036 — keyword-only with defaults so every existing caller and
    # test that predates this sprint keeps working with the old signature.
    currency: str = "GBP",
    subtotal: float | None = None,
    discount_amount: float | None = None,
    vat_rate: float = 0.20,
    site_address_line1: str | None = None,
    site_postcode: str | None = None,
    replace_pending: Quote | None = None,
    commit: bool = True,
) -> Quote:
    row = Quote(
        id=id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        site_address_line1=site_address_line1,
        site_postcode=site_postcode,
        quote_kind="stone",
        # GeoCore Premium OS Plan 01 (Sprint 040) — this function only
        # ever creates a stone quote (quote_kind is hardcoded above), so
        # `trade` is too; this was the one real pre-existing gap Task 4
        # found: quote.trade was silently left None for every stone
        # quote, which made ProjectService.handoff's `project_type=
        # quote.trade` produce a tradeless project even for a stone job.
        trade="stone",
        currency=currency,
        subtotal=subtotal,
        discount_amount=discount_amount,
        vat_rate=vat_rate,
        material=material,
        thickness=thickness,
        kitchen_length=kitchen_length,
        quantity=quantity,
        length_mm=length_mm,
        width_mm=width_mm,
        thickness_mm=thickness_mm,
        unit_input=unit_input,
        island=island,
        waterfall=waterfall,
        splashback=splashback,
        splashback_length_mm=splashback_length_mm,
        upstands=upstands,
        upstands_length_mm=upstands_length_mm,
        postcode=postcode,
        price_per_slab=price_per_slab,
        price_before_vat=price_before_vat,
        vat=vat,
        total=total,
    )
    if replace_pending is not None:
        for key, value in row.__dict__.items():
            if not key.startswith("_"):
                setattr(replace_pending, key, value)
        db.execute(sa_delete(QuoteItem).where(QuoteItem.quote_id == replace_pending.id))
        row = replace_pending
        db.expire(row, ["items"])
    else:
        db.add(row)
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(row)
    return row


def create_quote_items(db: Session, items: list[dict], *, commit: bool = True) -> list[QuoteItem]:
    """Bulk-creates the QuoteItem rows for a just-created Quote (Sprint
    033, Workstream C). Each dict must include `quote_id`; `id`/
    `created_at` are filled in if not already present. One commit for
    the whole batch — callers create the Quote header first, in the same
    request, so there's nothing to roll back independently here."""
    rows = []
    for item in items:
        item = {**item}
        item.setdefault("id", uuid.uuid4())
        rows.append(QuoteItem(**item))
    db.add_all(rows)
    if commit:
        db.commit()
    else:
        db.flush()
    for row in rows:
        db.refresh(row)
    return rows


def get_quote_by_id(db: Session, quote_id: uuid.UUID, tenant_id: uuid.UUID) -> Quote | None:
    stmt = select(Quote).where(Quote.id == quote_id, Quote.tenant_id == tenant_id)
    return db.scalars(stmt).first()


def list_quotes(db: Session, tenant_id: uuid.UUID, limit: int = 20) -> list[Quote]:
    stmt = (
        select(Quote)
        .where(Quote.tenant_id == tenant_id)
        .order_by(Quote.created_at.desc())
        .limit(limit)
    )
    return list(db.scalars(stmt))


def count_quotes_today(db: Session, tenant_id: uuid.UUID) -> int:
    return (
        db.query(Quote)
        .filter(Quote.tenant_id == tenant_id, func.date(Quote.created_at) == date.today())
        .count()
    )


def quote_values_by_currency(db: Session, tenant_id: uuid.UUID, status: str | None = None) -> dict[str, float]:
    query = db.query(Quote.currency, func.sum(Quote.total)).filter(Quote.tenant_id == tenant_id)
    if status is not None:
        query = query.filter(Quote.status == status)
    return totals_by_currency(query.group_by(Quote.currency).all())


def tenant_currency(db: Session, tenant_id: uuid.UUID) -> str:
    tenant = get_tenant_by_id(db, tenant_id)
    return tenant.currency if tenant is not None else 'GBP'


def sum_quotes_revenue(db: Session, tenant_id: uuid.UUID) -> float:
    # Legacy scalar is explicitly the workspace denomination only.
    return quote_values_by_currency(db, tenant_id).get(tenant_currency(db, tenant_id), 0.0)


# Sprint 025 (docs/SPRINTS/sprint-025.md) — Business Command Centre
# aggregates. Each is a single grouped/aggregate SQL query, never a
# per-row Python loop, so none of these introduce an N+1 pattern
# regardless of how many Projects/Quotes/Appointments a tenant has.


def count_projects_by_status(db: Session, tenant_id: uuid.UUID) -> dict[str, int]:
    rows = (
        db.query(Project.status, func.count())
        .filter(Project.tenant_id == tenant_id)
        .group_by(Project.status)
        .all()
    )
    return {status: count for status, count in rows}


def count_projects_by_role(db: Session, tenant_id: uuid.UUID) -> dict[str, int]:
    """GeoCore Premium OS Plan 01 (Sprint 040, Task 7) — the semantic-role
    sibling of count_projects_by_status above: one grouped aggregate query
    (never a per-row Python loop, same O(1)-queries contract as every
    other Command Centre count), joined against each project's own
    workflow_stage_id so a stone project's "Fabrication" and an
    electrical project's "First Fix" count under the one shared
    IN_PROGRESS role instead of needing 27 separate trade-shaped buckets."""
    rows = (
        db.query(WorkflowStage.role, func.count())
        .select_from(Project)
        .join(WorkflowStage, WorkflowStage.id == Project.workflow_stage_id)
        .filter(Project.tenant_id == tenant_id)
        .group_by(WorkflowStage.role)
        .all()
    )
    return {role: count for role, count in rows}


def count_quotes_by_status(db: Session, tenant_id: uuid.UUID) -> dict[str, int]:
    rows = (
        db.query(Quote.status, func.count())
        .filter(Quote.tenant_id == tenant_id)
        .group_by(Quote.status)
        .all()
    )
    return {status: count for status, count in rows}


def count_handed_off_projects(db: Session, tenant_id: uuid.UUID) -> int:
    # Project.quote_id is a nullable, unique FK (Sprint 020) — set exactly
    # when a quote has been handed off into this Project (docs/SPRINTS/
    # sprint-025.md §1). A single indexed count, no join to quotes needed.
    return (
        db.query(Project)
        .filter(Project.tenant_id == tenant_id, Project.quote_id.isnot(None))
        .count()
    )


def sum_approved_quotes_value(db: Session, tenant_id: uuid.UUID) -> float:
    return quote_values_by_currency(db, tenant_id, 'approved').get(tenant_currency(db, tenant_id), 0.0)


def count_appointments_by_status(db: Session, tenant_id: uuid.UUID) -> dict[str, int]:
    rows = (
        db.query(Appointment.status, func.count())
        .filter(Appointment.tenant_id == tenant_id)
        .group_by(Appointment.status)
        .all()
    )
    return {status: count for status, count in rows}


def count_unread_follow_up_notifications(db: Session, tenant_id: uuid.UUID) -> int:
    # Tenant-wide, not scoped to a single recipient (docs/SPRINTS/
    # sprint-025.md §1/§3) — an operational "how much is outstanding
    # across the team" count, not a personal inbox count.
    return (
        db.query(NotificationRecord)
        .filter(
            NotificationRecord.tenant_id == tenant_id,
            NotificationRecord.source_type == "project",
            NotificationRecord.read.is_(False),
        )
        .count()
    )


def create_tenant(
    db: Session,
    *,
    id: uuid.UUID,
    name: str,
    slug: str,
    status: str = "active",
) -> Tenant:
    row = Tenant(id=id, name=name, slug=slug, status=status)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_tenant_by_id(db: Session, tenant_id: uuid.UUID) -> Tenant | None:
    return db.get(Tenant, tenant_id)


def get_tenant_by_slug(db: Session, slug: str) -> Tenant | None:
    stmt = select(Tenant).where(Tenant.slug == slug)
    return db.scalars(stmt).first()


def list_tenants(db: Session, limit: int = 20) -> list[Tenant]:
    stmt = select(Tenant).order_by(Tenant.created_at.desc()).limit(limit)
    return list(db.scalars(stmt))


def create_invitation(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    invited_by_user_id: uuid.UUID,
    email: str,
    role: str,
    token_hash: str,
    expires_at: datetime,
    status: str = "pending",
) -> Invitation:
    row = Invitation(
        id=id,
        tenant_id=tenant_id,
        invited_by_user_id=invited_by_user_id,
        email=email,
        role=role,
        token_hash=token_hash,
        expires_at=expires_at,
        status=status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_invitation_by_id(db: Session, invitation_id: uuid.UUID) -> Invitation | None:
    return db.get(Invitation, invitation_id)


def get_invitation_by_token_hash(db: Session, token_hash: str) -> Invitation | None:
    stmt = select(Invitation).where(Invitation.token_hash == token_hash)
    return db.scalars(stmt).first()


def list_invitations(
    db: Session, tenant_id: uuid.UUID, status: str | None = None, limit: int = 50
) -> list[Invitation]:
    stmt = select(Invitation).where(Invitation.tenant_id == tenant_id)
    if status is not None:
        stmt = stmt.where(Invitation.status == status)
    stmt = stmt.order_by(Invitation.created_at.desc()).limit(limit)
    return list(db.scalars(stmt))


def get_pending_invitation(db: Session, tenant_id: uuid.UUID, email: str) -> Invitation | None:
    stmt = select(Invitation).where(
        Invitation.tenant_id == tenant_id,
        Invitation.email == email,
        Invitation.status == "pending",
    )
    return db.scalars(stmt).first()


def update_invitation_status(db: Session, invitation_id: uuid.UUID, status: str) -> Invitation | None:
    row = db.get(Invitation, invitation_id)
    if row is None:
        return None
    row.status = status
    db.commit()
    db.refresh(row)
    return row


def create_portal_link(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID,
    created_by_user_id: uuid.UUID,
    token_hash: str,
    expires_at: datetime,
    status: str = "active",
) -> PortalLink:
    row = PortalLink(
        id=id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        created_by_user_id=created_by_user_id,
        token_hash=token_hash,
        expires_at=expires_at,
        status=status,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_portal_link_by_id(db: Session, portal_link_id: uuid.UUID) -> PortalLink | None:
    return db.get(PortalLink, portal_link_id)


def get_portal_link_by_token_hash(db: Session, token_hash: str) -> PortalLink | None:
    stmt = select(PortalLink).where(PortalLink.token_hash == token_hash)
    return db.scalars(stmt).first()


def list_portal_links(
    db: Session, tenant_id: uuid.UUID, customer_id: uuid.UUID | None = None
) -> list[PortalLink]:
    stmt = select(PortalLink).where(PortalLink.tenant_id == tenant_id)
    if customer_id is not None:
        stmt = stmt.where(PortalLink.customer_id == customer_id)
    stmt = stmt.order_by(PortalLink.created_at.desc())
    return list(db.scalars(stmt))


def update_portal_link_status(db: Session, portal_link_id: uuid.UUID, status: str) -> PortalLink | None:
    row = db.get(PortalLink, portal_link_id)
    if row is None:
        return None
    row.status = status
    db.commit()
    db.refresh(row)
    return row


def create_document(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID,
    uploaded_by_user_id: uuid.UUID,
    original_filename: str,
    storage_filename: str,
    content_type: str,
    size_bytes: int,
) -> Document:
    row = Document(
        id=id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        uploaded_by_user_id=uploaded_by_user_id,
        original_filename=original_filename,
        storage_filename=storage_filename,
        content_type=content_type,
        size_bytes=size_bytes,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_document_by_id(db: Session, document_id: uuid.UUID) -> Document | None:
    return db.get(Document, document_id)


def list_documents(
    db: Session, tenant_id: uuid.UUID, customer_id: uuid.UUID | None = None
) -> list[Document]:
    stmt = select(Document).where(Document.tenant_id == tenant_id)
    if customer_id is not None:
        stmt = stmt.where(Document.customer_id == customer_id)
    stmt = stmt.order_by(Document.created_at.desc())
    return list(db.scalars(stmt))


def create_message(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID,
    sender_type: str,
    body: str,
    sender_user_id: uuid.UUID | None = None,
) -> Message:
    row = Message(
        id=id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        sender_user_id=sender_user_id,
        sender_type=sender_type,
        body=body,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_messages_by_customer(
    db: Session, tenant_id: uuid.UUID, customer_id: uuid.UUID
) -> list[Message]:
    # Ascending, unlike list_documents/list_portal_links' newest-first
    # convention — a message thread reads top-to-bottom chronologically.
    stmt = (
        select(Message)
        .where(Message.tenant_id == tenant_id, Message.customer_id == customer_id)
        .order_by(Message.created_at.asc())
    )
    return list(db.scalars(stmt))


def list_projects_by_customer(
    db: Session, tenant_id: uuid.UUID, customer_id: uuid.UUID
) -> list[Project]:
    stmt = (
        select(Project)
        .where(Project.tenant_id == tenant_id, Project.customer_id == customer_id)
        .order_by(Project.created_at.desc())
    )
    return list(db.scalars(stmt))


def list_quotes_by_customer(db: Session, tenant_id: uuid.UUID, customer_id: uuid.UUID) -> list[Quote]:
    stmt = (
        select(Quote)
        .where(Quote.tenant_id == tenant_id, Quote.customer_id == customer_id)
        .order_by(Quote.created_at.desc())
    )
    return list(db.scalars(stmt))


def create_appointment(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    created_by_user_id: uuid.UUID,
    scheduled_at: datetime,
    notes: str | None = None,
    kind: str = "site_visit",
    commit: bool = True,
) -> Appointment:
    row = Appointment(
        id=id,
        tenant_id=tenant_id,
        project_id=project_id,
        created_by_user_id=created_by_user_id,
        scheduled_at=scheduled_at,
        notes=notes,
        kind=kind,
    )
    db.add(row)
    # Sprint 022 — commit=False lets a caller (ProjectService's Sprint 021
    # convention, reused by AppointmentService) fold this write into its
    # own transaction instead of committing here. Every existing caller
    # keeps the default, unchanged commit-here behavior.
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(row)
    return row


def get_appointment_by_id(
    db: Session, appointment_id: uuid.UUID, tenant_id: uuid.UUID
) -> Appointment | None:
    stmt = select(Appointment).where(
        Appointment.id == appointment_id, Appointment.tenant_id == tenant_id
    )
    return db.scalars(stmt).first()


def list_appointments_by_project(
    db: Session, tenant_id: uuid.UUID, project_id: uuid.UUID
) -> list[Appointment]:
    stmt = (
        select(Appointment)
        .where(Appointment.tenant_id == tenant_id, Appointment.project_id == project_id)
        .order_by(Appointment.scheduled_at.asc())
    )
    return list(db.scalars(stmt))


def update_appointment_status(
    db: Session,
    appointment_id: uuid.UUID,
    tenant_id: uuid.UUID,
    status: str,
    commit: bool = True,
) -> Appointment | None:
    stmt = select(Appointment).where(
        Appointment.id == appointment_id, Appointment.tenant_id == tenant_id
    )
    row = db.scalars(stmt).first()
    if row is None:
        return None
    row.status = status
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(row)
    return row


# Sprint 032 (Workstream A) — subscriptions/billing.


def get_subscription_by_tenant_id(db: Session, tenant_id: uuid.UUID) -> Subscription | None:
    stmt = select(Subscription).where(Subscription.tenant_id == tenant_id)
    return db.scalars(stmt).first()


def get_subscription_by_stripe_subscription_id(
    db: Session, stripe_subscription_id: str
) -> Subscription | None:
    stmt = select(Subscription).where(Subscription.stripe_subscription_id == stripe_subscription_id)
    return db.scalars(stmt).first()


def get_subscription_by_stripe_customer_id(
    db: Session, stripe_customer_id: str
) -> Subscription | None:
    stmt = select(Subscription).where(Subscription.stripe_customer_id == stripe_customer_id)
    return db.scalars(stmt).first()


def upsert_subscription(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    plan: str,
    billing_period: str,
    status: str,
    stripe_customer_id: str | None = None,
    stripe_subscription_id: str | None = None,
    stripe_price_id: str | None = None,
    current_period_end=None,
    cancel_at_period_end: bool = False,
    trial_start=None,
    trial_end=None,
    legacy_grandfathered: bool | None = None,
    commit: bool = True,
) -> Subscription:
    row = get_subscription_by_tenant_id(db, tenant_id)
    if row is None:
        row = Subscription(id=uuid.uuid4(), tenant_id=tenant_id)
        db.add(row)

    row.plan = plan
    row.billing_period = billing_period
    row.status = status
    if stripe_customer_id is not None:
        row.stripe_customer_id = stripe_customer_id
    if stripe_subscription_id is not None:
        row.stripe_subscription_id = stripe_subscription_id
    if stripe_price_id is not None:
        row.stripe_price_id = stripe_price_id
    row.current_period_end = current_period_end
    row.cancel_at_period_end = cancel_at_period_end
    # Sprint 039 Blocker 3 — trial_start/trial_end are set exactly once,
    # by app/billing/trial.py's start_trial_if_eligible(); every later
    # upsert (a real checkout, a webhook sync) must never overwrite an
    # already-recorded trial window with None, so — unlike the Stripe id
    # fields above, which are genuinely optional per call — these only
    # apply when the caller actually passes a value.
    # Phase B: keep the EARLIEST trial_start. A workspace that subscribes
    # during its no-card trial gets a Stripe subscription whose own
    # trial_start is the checkout time; overwriting would erase when the
    # free trial really began. trial_end still follows Stripe.
    if trial_start is not None and (row.trial_start is None or trial_start < row.trial_start):
        row.trial_start = trial_start
    if trial_end is not None:
        row.trial_end = trial_end
    # Sprint 039 final auth + trial gate — same "only apply when the
    # caller actually passes a value" rule as trial_start/trial_end
    # above: a routine Stripe webhook sync must never silently clear a
    # grandfathered tenant's exemption, and a fresh row defaults to
    # False via the Subscription column's own default, not here.
    if legacy_grandfathered is not None:
        row.legacy_grandfathered = legacy_grandfathered

    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(row)
    return row


def mark_stripe_event_processed(db: Session, event_id: str, event_type: str) -> bool:
    """Returns True if this call recorded the event (first delivery),
    False if it was already processed (a retried webhook delivery) — the
    caller must skip re-applying side effects in the False case.

    The marker is only flushed, not committed: the caller commits it in the
    same transaction as the event's effect, so a handler failure rolls the
    marker back too and Stripe's retry can still apply the event. A
    concurrent duplicate delivery hits the primary key and is reported as
    already processed."""
    if db.get(ProcessedStripeEvent, event_id) is not None:
        return False
    db.add(ProcessedStripeEvent(id=event_id, event_type=event_type))
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return False
    return True


# ---------------------------------------------------------------------
# Sprint 036 — tasks, automations and automation runs.
# ---------------------------------------------------------------------


def create_task(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    title: str,
    body: str | None = None,
    status: str = "open",
    due_at: datetime | None = None,
    assigned_user_id: uuid.UUID | None = None,
    created_by_user_id: uuid.UUID | None = None,
    source_type: str | None = None,
    source_id: uuid.UUID | None = None,
    dedupe_key: str | None = None,
) -> Task:
    row = Task(
        id=id,
        tenant_id=tenant_id,
        title=title,
        body=body,
        status=status,
        due_at=due_at,
        assigned_user_id=assigned_user_id,
        created_by_user_id=created_by_user_id,
        source_type=source_type,
        source_id=source_id,
        dedupe_key=dedupe_key,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_task_by_id(db: Session, task_id: uuid.UUID, tenant_id: uuid.UUID) -> Task | None:
    stmt = select(Task).where(Task.id == task_id, Task.tenant_id == tenant_id)
    return db.scalars(stmt).first()


def get_task_by_dedupe_key(db: Session, dedupe_key: str) -> Task | None:
    """Not tenant-scoped, exactly like get_notification_by_dedupe_key
    (Sprint 024): dedupe_key is globally unique by construction (it embeds
    the automation id, which embeds the tenant), and the constraint being
    global is what makes it a real backstop."""
    return db.scalars(select(Task).where(Task.dedupe_key == dedupe_key)).first()


def list_tasks(
    db: Session,
    tenant_id: uuid.UUID,
    *,
    status: str | None = None,
    limit: int = 50,
) -> list[Task]:
    stmt = select(Task).where(Task.tenant_id == tenant_id)
    if status is not None:
        stmt = stmt.where(Task.status == status)
    # Due first (soonest at the top), then newest. NULLS LAST so an
    # undated task never outranks one that is actually due.
    stmt = stmt.order_by(Task.due_at.asc().nullslast(), Task.created_at.desc()).limit(limit)
    return list(db.scalars(stmt))


def list_tasks_in_window(
    db: Session, tenant_id: uuid.UUID, start: datetime, end: datetime
) -> list[Task]:
    stmt = (
        select(Task)
        .where(
            Task.tenant_id == tenant_id,
            Task.due_at.is_not(None),
            Task.due_at >= start,
            Task.due_at <= end,
        )
        .order_by(Task.due_at.asc())
    )
    return list(db.scalars(stmt))


def count_open_tasks(db: Session, tenant_id: uuid.UUID) -> int:
    return (
        db.query(Task)
        .filter(Task.tenant_id == tenant_id, Task.status == "open")
        .count()
    )


def update_task_status(
    db: Session,
    task_id: uuid.UUID,
    tenant_id: uuid.UUID,
    status: str,
    completed_at: datetime | None,
) -> Task | None:
    row = get_task_by_id(db, task_id, tenant_id)
    if row is None:
        return None
    row.status = status
    row.completed_at = completed_at
    db.commit()
    db.refresh(row)
    return row


def create_automation(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    name: str,
    description: str | None,
    trigger_type: str,
    conditions: list,
    actions: list,
    enabled: bool = True,
    template_key: str | None = None,
    created_by_user_id: uuid.UUID | None = None,
) -> Automation:
    row = Automation(
        id=id,
        tenant_id=tenant_id,
        name=name,
        description=description,
        trigger_type=trigger_type,
        conditions=conditions,
        actions=actions,
        enabled=enabled,
        template_key=template_key,
        created_by_user_id=created_by_user_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_automation_by_id(
    db: Session, automation_id: uuid.UUID, tenant_id: uuid.UUID
) -> Automation | None:
    stmt = select(Automation).where(
        Automation.id == automation_id, Automation.tenant_id == tenant_id
    )
    return db.scalars(stmt).first()


def list_automations(db: Session, tenant_id: uuid.UUID, limit: int = 100) -> list[Automation]:
    stmt = (
        select(Automation)
        .where(Automation.tenant_id == tenant_id)
        .order_by(Automation.created_at.desc())
        .limit(limit)
    )
    return list(db.scalars(stmt))


def list_enabled_automations_for_trigger(
    db: Session, tenant_id: uuid.UUID, trigger_type: str
) -> list[Automation]:
    """The dispatch query. Tenant-scoped and enabled-only, both in SQL
    rather than filtered in Python: an automation belonging to another
    tenant must never be loaded at all, not merely skipped after loading."""
    stmt = (
        select(Automation)
        .where(
            Automation.tenant_id == tenant_id,
            Automation.trigger_type == trigger_type,
            Automation.enabled.is_(True),
        )
        .order_by(Automation.created_at.asc())
    )
    return list(db.scalars(stmt))


def list_enabled_automations_by_trigger_all_tenants(
    db: Session, trigger_type: str
) -> list[Automation]:
    """Deliberately NOT tenant-scoped — the same rationale as
    list_projects_by_status (Sprint 024): the scan job has no caller and
    therefore no tenant. Every side effect it creates is tagged with the
    subject row's own tenant_id, never a caller's."""
    stmt = select(Automation).where(
        Automation.trigger_type == trigger_type, Automation.enabled.is_(True)
    )
    return list(db.scalars(stmt))


def update_automation(
    db: Session, automation_id: uuid.UUID, tenant_id: uuid.UUID, changes: dict
) -> Automation | None:
    row = get_automation_by_id(db, automation_id, tenant_id)
    if row is None:
        return None
    for field, value in changes.items():
        if field in _AUTOMATION_UPDATABLE:
            setattr(row, field, value)
    db.commit()
    db.refresh(row)
    return row


_AUTOMATION_UPDATABLE = frozenset(
    {"name", "description", "trigger_type", "conditions", "actions", "enabled"}
)


def delete_automation(db: Session, automation_id: uuid.UUID, tenant_id: uuid.UUID) -> bool:
    row = get_automation_by_id(db, automation_id, tenant_id)
    if row is None:
        return False
    # Runs are deleted first: automation_runs.automation_id is a NOT NULL
    # FK, so the parent cannot go while history references it. The history
    # of a deleted rule has no reader — the rule it explains is gone — so
    # cascading is correct here rather than orphaning it.
    db.query(AutomationRun).filter(AutomationRun.automation_id == automation_id).delete()
    db.delete(row)
    db.commit()
    return True


def create_automation_run(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    automation_id: uuid.UUID,
    trigger_type: str,
    subject_type: str | None,
    subject_id: uuid.UUID | None,
    status: str,
    detail: str | None,
    dedupe_key: str | None,
) -> AutomationRun:
    row = AutomationRun(
        id=id,
        tenant_id=tenant_id,
        automation_id=automation_id,
        trigger_type=trigger_type,
        subject_type=subject_type,
        subject_id=subject_id,
        status=status,
        detail=detail,
        dedupe_key=dedupe_key,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_automation_run_by_dedupe_key(db: Session, dedupe_key: str) -> AutomationRun | None:
    return db.scalars(
        select(AutomationRun).where(AutomationRun.dedupe_key == dedupe_key)
    ).first()


def list_automation_runs(
    db: Session,
    tenant_id: uuid.UUID,
    *,
    automation_id: uuid.UUID | None = None,
    limit: int = 50,
) -> list[AutomationRun]:
    stmt = select(AutomationRun).where(AutomationRun.tenant_id == tenant_id)
    if automation_id is not None:
        stmt = stmt.where(AutomationRun.automation_id == automation_id)
    stmt = stmt.order_by(AutomationRun.created_at.desc()).limit(limit)
    return list(db.scalars(stmt))


# Sprint 038 — communications (outbound email ledger). See
# app/database/models.py's Communication docstring for why this isn't
# named `Message`/`get_message_*` (that name is app/messages's portal-chat
# feature already).


def create_communication(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    message_type: str,
    recipient: str,
    sender_identity: str,
    subject: str,
    body_html: str,
    body_text: str,
    dedupe_key: str,
    channel: str = "email",
    direction: str = "outbound",
    status: str = "draft",
    customer_id: uuid.UUID | None = None,
    quote_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    invitation_id: uuid.UUID | None = None,
    automation_id: uuid.UUID | None = None,
    automation_run_id: uuid.UUID | None = None,
) -> Communication:
    row = Communication(
        id=id,
        tenant_id=tenant_id,
        message_type=message_type,
        recipient=recipient,
        sender_identity=sender_identity,
        subject=subject,
        body_html=body_html,
        body_text=body_text,
        dedupe_key=dedupe_key,
        channel=channel,
        direction=direction,
        status=status,
        customer_id=customer_id,
        quote_id=quote_id,
        project_id=project_id,
        invitation_id=invitation_id,
        automation_id=automation_id,
        automation_run_id=automation_run_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_communication_by_dedupe_key(
    db: Session, tenant_id: uuid.UUID, dedupe_key: str
) -> Communication | None:
    stmt = select(Communication).where(
        Communication.tenant_id == tenant_id, Communication.dedupe_key == dedupe_key
    )
    return db.scalars(stmt).first()


def update_communication_result(
    db: Session,
    communication_id: uuid.UUID,
    *,
    status: str,
    provider: str | None = None,
    provider_message_id: str | None = None,
    failure_category: str | None = None,
    failure_detail: str | None = None,
    last_attempted_at: datetime | None = None,
    increment_attempt: bool = True,
) -> Communication | None:
    row = db.get(Communication, communication_id)
    if row is None:
        return None
    row.status = status
    if provider is not None:
        row.provider = provider
    row.provider_message_id = provider_message_id
    row.failure_category = failure_category
    row.failure_detail = failure_detail
    if last_attempted_at is not None:
        row.last_attempted_at = last_attempted_at
    if increment_attempt:
        row.attempt_count += 1
    db.commit()
    db.refresh(row)
    return row


def list_communications(
    db: Session,
    tenant_id: uuid.UUID,
    *,
    customer_id: uuid.UUID | None = None,
    quote_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    invitation_id: uuid.UUID | None = None,
    limit: int = 50,
) -> list[Communication]:
    stmt = select(Communication).where(Communication.tenant_id == tenant_id)
    if customer_id is not None:
        stmt = stmt.where(Communication.customer_id == customer_id)
    if quote_id is not None:
        stmt = stmt.where(Communication.quote_id == quote_id)
    if project_id is not None:
        stmt = stmt.where(Communication.project_id == project_id)
    if invitation_id is not None:
        stmt = stmt.where(Communication.invitation_id == invitation_id)
    stmt = stmt.order_by(Communication.created_at.desc()).limit(limit)
    return list(db.scalars(stmt))


def get_latest_communication_for_invitation(
    db: Session, tenant_id: uuid.UUID, invitation_id: uuid.UUID
) -> Communication | None:
    stmt = (
        select(Communication)
        .where(Communication.tenant_id == tenant_id, Communication.invitation_id == invitation_id)
        .order_by(Communication.created_at.desc())
        .limit(1)
    )
    return db.scalars(stmt).first()


def get_email_suppression(db: Session, tenant_id: uuid.UUID, email: str) -> EmailSuppression | None:
    stmt = select(EmailSuppression).where(
        EmailSuppression.tenant_id == tenant_id, EmailSuppression.email == email
    )
    return db.scalars(stmt).first()


def create_email_suppression(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    email: str,
    reason: str,
    source_communication_id: uuid.UUID | None = None,
) -> EmailSuppression:
    row = EmailSuppression(
        id=id,
        tenant_id=tenant_id,
        email=email,
        reason=reason,
        source_communication_id=source_communication_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_email_suppressions(db: Session, tenant_id: uuid.UUID, limit: int = 100) -> list[EmailSuppression]:
    stmt = (
        select(EmailSuppression)
        .where(EmailSuppression.tenant_id == tenant_id)
        .order_by(EmailSuppression.created_at.desc())
        .limit(limit)
    )
    return list(db.scalars(stmt))


def get_communication_by_provider_message_id(db: Session, provider_message_id: str) -> Communication | None:
    """Not tenant-scoped at lookup — the webhook that calls this doesn't
    know a tenant. Safe: `provider_message_id` is the provider's own
    globally-unique id for one specific send, generated once and never
    guessable/shared, so at most one row can ever match; the caller reads
    `tenant_id` off the row it finds rather than assuming one."""
    stmt = select(Communication).where(Communication.provider_message_id == provider_message_id)
    return db.scalars(stmt).first()


def mark_email_event_processed(db: Session, event_id: str, event_type: str) -> bool:
    """Returns True if this call recorded the event (first delivery),
    False if it was already processed (a retried webhook delivery) — the
    caller must skip re-applying side effects in the False case. Same
    shape as mark_stripe_event_processed."""
    if db.get(ProcessedEmailEvent, event_id) is not None:
        return False
    db.add(ProcessedEmailEvent(id=event_id, event_type=event_type))
    db.commit()
    return True


def list_retryable_communications(db: Session, *, limit: int = 100) -> list[Communication]:
    """Failed sends a retry worker should attempt again — `transient`
    (the provider itself signalled "try later") or `unavailable` (no
    provider was configured at send time, which may no longer be true).
    Deliberately excludes `permanent` (a retry cannot fix a rejected
    request) and `suppressed` (retrying would defeat the suppression
    list's purpose). Not tenant-scoped — this is a scheduled job with no
    caller, same rationale as list_quotes_by_status/
    list_projects_with_start_date; each row still carries its own
    tenant_id for the retry itself to use."""
    stmt = (
        select(Communication)
        .where(
            Communication.status == "failed",
            Communication.failure_category.in_(["transient", "unavailable"]),
        )
        .order_by(Communication.last_attempted_at.asc())
        .limit(limit)
    )
    return list(db.scalars(stmt))


# --- GeoCore Premium OS Plan 01 (Sprint 040) — trade-adaptive workflow
# engine. Every lookup below that resolves a *tenant's own* workflow
# (get_workflow_template with a non-None tenant_id) is tenant-scoped;
# system templates (tenant_id IS NULL) are global reference data, the
# same "globally readable, tenant data is not" split as `materials`. ---


def get_workflow_template(db: Session, template_id: uuid.UUID) -> WorkflowTemplate | None:
    """No tenant filter: a project's `workflow_template_id` may point at
    either a system template (tenant_id NULL) or, in a later plan, a
    tenant-owned clone — the *project* row is already tenant-scoped by
    its own tenant_id, so re-checking here would only reject legitimate
    system-template reads."""
    return db.get(WorkflowTemplate, template_id)


def get_system_workflow_template_by_key(db: Session, key: str) -> WorkflowTemplate | None:
    stmt = select(WorkflowTemplate).where(
        WorkflowTemplate.key == key, WorkflowTemplate.tenant_id.is_(None), WorkflowTemplate.is_system.is_(True)
    )
    return db.scalars(stmt).first()


def get_workflow_stage(db: Session, stage_id: uuid.UUID) -> WorkflowStage | None:
    return db.get(WorkflowStage, stage_id)


def list_workflow_stages(db: Session, template_id: uuid.UUID) -> list[WorkflowStage]:
    stmt = (
        select(WorkflowStage)
        .where(WorkflowStage.workflow_template_id == template_id)
        .order_by(WorkflowStage.position)
    )
    return list(db.scalars(stmt))


def get_workflow_stage_by_key(db: Session, template_id: uuid.UUID, key: str) -> WorkflowStage | None:
    stmt = select(WorkflowStage).where(
        WorkflowStage.workflow_template_id == template_id, WorkflowStage.key == key
    )
    return db.scalars(stmt).first()


def list_allowed_transitions(db: Session, template_id: uuid.UUID, from_stage_id: uuid.UUID) -> list[WorkflowTransition]:
    stmt = select(WorkflowTransition).where(
        WorkflowTransition.workflow_template_id == template_id,
        WorkflowTransition.from_stage_id == from_stage_id,
    )
    return list(db.scalars(stmt))


def get_workflow_transition(
    db: Session, template_id: uuid.UUID, from_stage_id: uuid.UUID, to_stage_id: uuid.UUID
) -> WorkflowTransition | None:
    stmt = select(WorkflowTransition).where(
        WorkflowTransition.workflow_template_id == template_id,
        WorkflowTransition.from_stage_id == from_stage_id,
        WorkflowTransition.to_stage_id == to_stage_id,
    )
    return db.scalars(stmt).first()


def create_project_workflow_history(
    db: Session,
    *,
    id: uuid.UUID,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    from_stage_id: uuid.UUID | None,
    to_stage_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    reason: str | None,
    commit: bool = True,
) -> ProjectWorkflowHistory:
    row = ProjectWorkflowHistory(
        id=id,
        tenant_id=tenant_id,
        project_id=project_id,
        from_stage_id=from_stage_id,
        to_stage_id=to_stage_id,
        actor_user_id=actor_user_id,
        reason=reason,
    )
    db.add(row)
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(row)
    return row


def list_project_workflow_history(
    db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID
) -> list[ProjectWorkflowHistory]:
    stmt = (
        select(ProjectWorkflowHistory)
        .where(
            ProjectWorkflowHistory.project_id == project_id,
            ProjectWorkflowHistory.tenant_id == tenant_id,
        )
        .order_by(ProjectWorkflowHistory.created_at)
    )
    return list(db.scalars(stmt))


def update_project_workflow(
    db: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    *,
    workflow_stage_id: uuid.UUID,
    workflow_previous_active_stage_id: uuid.UUID | None,
    commit: bool = True,
) -> Project | None:
    project = get_project_by_id(db, project_id, tenant_id)
    if project is None:
        return None
    project.workflow_stage_id = workflow_stage_id
    project.workflow_previous_active_stage_id = workflow_previous_active_stage_id
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(project)
    return project


def update_project_workflow_binding(
    db: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
    *,
    workflow_template_id: uuid.UUID,
    workflow_stage_id: uuid.UUID,
    commit: bool = True,
) -> Project | None:
    """Sets a project's *initial* workflow binding (template + stage) —
    used only at project creation / quote handoff, never during a normal
    transition (see update_project_workflow above, which only ever moves
    the stage within the already-bound template)."""
    project = get_project_by_id(db, project_id, tenant_id)
    if project is None:
        return None
    project.workflow_template_id = workflow_template_id
    project.workflow_stage_id = workflow_stage_id
    if commit:
        db.commit()
    else:
        db.flush()
    db.refresh(project)
    return project


# --- Master Materials & Supplier Catalogue (Sprint 042, Plan 03) ----------


def create_catalogue_supplier(db: Session, **fields) -> CatalogueSupplier:
    row = CatalogueSupplier(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def create_catalogue_manufacturer(db: Session, **fields) -> CatalogueManufacturer:
    row = CatalogueManufacturer(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def create_catalogue_brand(db: Session, **fields) -> CatalogueBrand:
    row = CatalogueBrand(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def create_catalogue_collection(db: Session, **fields) -> CatalogueCollection:
    row = CatalogueCollection(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def create_catalogue_surface(db: Session, **fields) -> CatalogueSurface:
    row = CatalogueSurface(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def create_catalogue_surface_variant(db: Session, **fields) -> CatalogueSurfaceVariant:
    row = CatalogueSurfaceVariant(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_catalogue_surface_by_id(
    db: Session, surface_id: uuid.UUID, tenant_id: uuid.UUID | None
) -> CatalogueSurface | None:
    """Global rows (tenant_id IS NULL) are readable by anyone; a
    tenant-private row is only readable by its own tenant — never
    leaked across tenants."""
    row = db.get(CatalogueSurface, surface_id)
    if row is None:
        return None
    if row.tenant_id is not None and row.tenant_id != tenant_id:
        return None
    return row


def list_catalogue_surface_variants(db: Session, surface_id: uuid.UUID) -> list[CatalogueSurfaceVariant]:
    stmt = (
        select(CatalogueSurfaceVariant)
        .where(CatalogueSurfaceVariant.surface_id == surface_id, CatalogueSurfaceVariant.active.is_(True))
        .order_by(CatalogueSurfaceVariant.thickness_mm)
    )
    return list(db.scalars(stmt))


def _supplier_sources_surface(tenant_id: uuid.UUID | None, supplier_condition):
    """Supplier-search semantics (Phase A). A supplier is *where a
    surface is bought from*, not what the surface is, so a supplier
    matches a surface only when that supplier genuinely sources it:

    - it is the surface's own catalogue supplier (a distributor-listed
      or tenant-private row), or
    - it is this tenant's preferred supplier for the surface, recorded
      on the tenant's own TenantCatalogueOverride.

    A supplier never matches a surface merely because both exist, and
    one tenant's preferred-supplier choice never affects another
    tenant's results. Returned as an EXISTS clause so a surface with
    several variant-level overrides is still returned once."""
    catalogue_supplier = (
        select(CatalogueSupplier.id)
        .where(CatalogueSupplier.id == CatalogueSurface.supplier_id, supplier_condition)
        .exists()
    )
    if tenant_id is None:
        return catalogue_supplier
    preferred_supplier = (
        select(TenantCatalogueOverride.id)
        .join(CatalogueSupplier, CatalogueSupplier.id == TenantCatalogueOverride.preferred_supplier_id)
        .where(
            TenantCatalogueOverride.tenant_id == tenant_id,
            TenantCatalogueOverride.surface_id == CatalogueSurface.id,
            supplier_condition,
        )
        .exists()
    )
    return sa_or(catalogue_supplier, preferred_supplier)


def count_visible_catalogue_surfaces(db: Session, tenant_id: uuid.UUID | None) -> dict[str, int]:
    """How many active surfaces this tenant can see at all, split into
    global reference data and its own private rows. Lets the UI tell
    "the catalogue is empty" apart from "nothing matched your search"."""
    base = select(func.count(CatalogueSurface.id)).where(CatalogueSurface.discontinued.is_(False))
    global_count = db.scalar(base.where(CatalogueSurface.tenant_id.is_(None))) or 0
    tenant_count = 0
    if tenant_id is not None:
        tenant_count = db.scalar(base.where(CatalogueSurface.tenant_id == tenant_id)) or 0
    return {"global_surfaces": global_count, "tenant_surfaces": tenant_count}


def search_catalogue_surfaces(
    db: Session,
    *,
    tenant_id: uuid.UUID | None,
    query: str | None = None,
    material_family: str | None = None,
    supplier_id: uuid.UUID | None = None,
    manufacturer_id: uuid.UUID | None = None,
    brand_id: uuid.UUID | None = None,
    collection_id: uuid.UUID | None = None,
    colour_family: str | None = None,
    include_discontinued: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> list[CatalogueSurface]:
    """Every tenant sees every global (tenant_id IS NULL) surface, plus
    only their own private ones — never another tenant's. Same
    `limit`-only pagination idiom as list_quotes/list_automation_runs;
    filters are appended only when supplied (Task 4)."""
    stmt = select(CatalogueSurface).where(
        sa_or(CatalogueSurface.tenant_id.is_(None), CatalogueSurface.tenant_id == tenant_id)
    )
    if not include_discontinued:
        stmt = stmt.where(CatalogueSurface.discontinued.is_(False))
    tokens = search_terms.tokenize(query)
    if tokens:
        # Phase A — every typed word must match *something* about the
        # surface (AND across words, OR across fields), so "white quartz"
        # narrows to white quartz rather than returning every white
        # surface plus every quartz. A word can match the surface's own
        # name, its brand or manufacturer, its material family or colour
        # by meaning (app/catalogue/search_terms.py), or a supplier that
        # actually sources it for this tenant (_supplier_sources_surface).
        stmt = stmt.outerjoin(CatalogueBrand, CatalogueSurface.brand_id == CatalogueBrand.id)
        stmt = stmt.outerjoin(CatalogueManufacturer, CatalogueSurface.manufacturer_id == CatalogueManufacturer.id)
        for token in tokens:
            like = f"%{token}%"
            matches = [
                *[CatalogueSurface.canonical_name.ilike(f"%{spelling}%") for spelling in search_terms.name_spellings_for(token)],
                CatalogueBrand.name.ilike(like),
                CatalogueManufacturer.name.ilike(like),
                _supplier_sources_surface(tenant_id, CatalogueSupplier.name.ilike(like)),
            ]
            families = search_terms.families_for(token)
            if families:
                matches.append(CatalogueSurface.material_family.in_(families))
            colours = search_terms.colours_for(token)
            if colours:
                matches.append(CatalogueSurface.colour_family.in_(colours))
            stmt = stmt.where(sa_or(*matches))
    if material_family:
        stmt = stmt.where(CatalogueSurface.material_family == material_family)
    if supplier_id:
        stmt = stmt.where(_supplier_sources_surface(tenant_id, CatalogueSupplier.id == supplier_id))
    if manufacturer_id:
        stmt = stmt.where(CatalogueSurface.manufacturer_id == manufacturer_id)
    if brand_id:
        stmt = stmt.where(CatalogueSurface.brand_id == brand_id)
    if collection_id:
        stmt = stmt.where(CatalogueSurface.collection_id == collection_id)
    if colour_family:
        stmt = stmt.where(CatalogueSurface.colour_family == colour_family)
    stmt = stmt.order_by(CatalogueSurface.canonical_name, CatalogueSurface.id).offset(offset).limit(limit)
    return list(db.scalars(stmt))


def get_tenant_catalogue_override(
    db: Session, tenant_id: uuid.UUID, surface_id: uuid.UUID, surface_variant_id: uuid.UUID | None = None
) -> TenantCatalogueOverride | None:
    stmt = select(TenantCatalogueOverride).where(
        TenantCatalogueOverride.tenant_id == tenant_id,
        TenantCatalogueOverride.surface_id == surface_id,
        TenantCatalogueOverride.surface_variant_id == surface_variant_id,
    )
    return db.scalars(stmt).first()


def upsert_tenant_catalogue_override(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    surface_id: uuid.UUID,
    surface_variant_id: uuid.UUID | None,
    **fields,
) -> TenantCatalogueOverride:
    """Enforces "one override row per (tenant, surface, variant)" at
    the service layer (see TenantCatalogueOverride's own docstring for
    why this isn't a DB constraint) — an explicit lookup-then-update-or-
    insert, never a blind create."""
    existing = get_tenant_catalogue_override(db, tenant_id, surface_id, surface_variant_id)
    if existing is not None:
        for key, value in fields.items():
            setattr(existing, key, value)
        db.add(existing)
        db.commit()
        db.refresh(existing)
        return existing

    row = TenantCatalogueOverride(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        surface_id=surface_id,
        surface_variant_id=surface_variant_id,
        **fields,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# ---------------------------------------------------------------------------
# GeoCore Premium OS Plan 04 (Sprint 043) — job financials + variations.
# ---------------------------------------------------------------------------


def create_project_cost_entry(db: Session, **fields) -> ProjectCostEntry:
    row = ProjectCostEntry(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_project_cost_entry_by_id(
    db: Session, cost_entry_id: uuid.UUID, project_id: uuid.UUID, tenant_id: uuid.UUID
) -> ProjectCostEntry | None:
    stmt = select(ProjectCostEntry).where(
        ProjectCostEntry.id == cost_entry_id,
        ProjectCostEntry.project_id == project_id,
        ProjectCostEntry.tenant_id == tenant_id,
    )
    return db.scalars(stmt).first()


def list_project_cost_entries(
    db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID
) -> list[ProjectCostEntry]:
    stmt = (
        select(ProjectCostEntry)
        .where(ProjectCostEntry.project_id == project_id, ProjectCostEntry.tenant_id == tenant_id)
        .order_by(ProjectCostEntry.created_at)
    )
    return list(db.scalars(stmt).all())


def update_project_cost_entry(
    db: Session, entry: ProjectCostEntry, fields: dict, *, commit: bool = True
) -> ProjectCostEntry:
    for key, value in fields.items():
        setattr(entry, key, value)
    db.add(entry)
    _commit_or_flush(db, entry, commit)
    return entry


def delete_project_cost_entry(db: Session, entry: ProjectCostEntry, *, commit: bool = True) -> None:
    db.delete(entry)
    if commit:
        db.commit()
    else:
        db.flush()


def sum_cost_by_state(db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID) -> dict[str, float]:
    """One grouped query — {state: total_cost_sum}, only states with at
    least one row present (financials service fills in the zeroes)."""
    rows = (
        db.query(ProjectCostEntry.state, func.sum(ProjectCostEntry.total_cost))
        .filter(ProjectCostEntry.project_id == project_id, ProjectCostEntry.tenant_id == tenant_id)
        .group_by(ProjectCostEntry.state)
        .all()
    )
    return {state: float(total) for state, total in rows}


def count_project_cost_entries(db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID) -> int:
    return (
        db.query(func.count(ProjectCostEntry.id))
        .filter(ProjectCostEntry.project_id == project_id, ProjectCostEntry.tenant_id == tenant_id)
        .scalar()
        or 0
    )


def create_variation(db: Session, **fields) -> Variation:
    row = Variation(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_variation_by_id(db: Session, variation_id: uuid.UUID, tenant_id: uuid.UUID) -> Variation | None:
    stmt = select(Variation).where(Variation.id == variation_id, Variation.tenant_id == tenant_id)
    return db.scalars(stmt).first()


def list_variations_by_project(
    db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID
) -> list[Variation]:
    stmt = (
        select(Variation)
        .where(Variation.project_id == project_id, Variation.tenant_id == tenant_id)
        .order_by(Variation.created_at)
    )
    return list(db.scalars(stmt).all())


def count_variations_for_project(db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID) -> int:
    return (
        db.query(func.count(Variation.id))
        .filter(Variation.project_id == project_id, Variation.tenant_id == tenant_id)
        .scalar()
        or 0
    )


def update_variation(db: Session, variation: Variation, fields: dict) -> Variation:
    for key, value in fields.items():
        setattr(variation, key, value)
    db.add(variation)
    db.commit()
    db.refresh(variation)
    return variation


def sum_approved_variations_total(db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID) -> float:
    total = (
        db.query(func.sum(Variation.total))
        .filter(
            Variation.project_id == project_id,
            Variation.tenant_id == tenant_id,
            Variation.status == "approved",
        )
        .scalar()
    )
    return float(total) if total is not None else 0.0



def sum_approved_variations_vat(db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID) -> float:
    """Only approved, same-tenant variation VAT contributes to contract VAT."""
    value = db.query(func.sum(Variation.vat)).filter(
        Variation.project_id == project_id,
        Variation.tenant_id == tenant_id,
        Variation.status == "approved",
    ).scalar()
    return float(value) if value is not None else 0.0


def approved_variations_by_currency(db: Session, tenant_id: uuid.UUID) -> dict[str, float]:
    currency = Project.currency
    rows = (db.query(currency, func.sum(Variation.total)).select_from(Variation)
        .join(Project, (Project.id == Variation.project_id) & (Project.tenant_id == tenant_id))
        .filter(Variation.tenant_id == tenant_id, Variation.status == 'approved')
        .group_by(currency).all())
    return totals_by_currency(rows)


def sum_approved_variations_total_for_tenant(db: Session, tenant_id: uuid.UUID) -> float:
    return approved_variations_by_currency(db, tenant_id).get(tenant_currency(db, tenant_id), 0.0)


def replace_variation_items(db: Session, variation_id: uuid.UUID, items: list[dict]) -> list[VariationItem]:
    """Wholesale replace, same convention as
    crud.replace_quote_items/GeneralQuoteBuilder's own lines — a
    variation's items are edited as a set, never patched one at a time."""
    db.execute(sa_delete(VariationItem).where(VariationItem.variation_id == variation_id))
    rows = [
        VariationItem(id=uuid.uuid4(), variation_id=variation_id, position=index, **item)
        for index, item in enumerate(items)
    ]
    db.add_all(rows)
    db.commit()
    for row in rows:
        db.refresh(row)
    return rows


def list_variation_items(db: Session, variation_id: uuid.UUID) -> list[VariationItem]:
    stmt = (
        select(VariationItem)
        .where(VariationItem.variation_id == variation_id)
        .order_by(VariationItem.position)
    )
    return list(db.scalars(stmt).all())


def list_cost_entries_by_purchase_order(db: Session, purchase_order_id: uuid.UUID) -> list[ProjectCostEntry]:
    """GeoCore Premium OS Plan 05 — every committed/actual cost row this
    PO's approval created, keyed by `purchase_order_id`. Used to prove
    idempotency (no duplicate row is ever created for the same PO item)
    and to clean up committed cost on cancellation (see ADR-050)."""
    stmt = select(ProjectCostEntry).where(ProjectCostEntry.purchase_order_id == purchase_order_id)
    return list(db.scalars(stmt).all())


def get_cost_entry_by_purchase_order_item(
    db: Session, purchase_order_item_id: uuid.UUID
) -> ProjectCostEntry | None:
    stmt = select(ProjectCostEntry).where(ProjectCostEntry.purchase_order_item_id == purchase_order_item_id)
    return db.scalars(stmt).first()


def list_projects_with_a_base_contract(db: Session, tenant_id: uuid.UUID) -> list[Project]:
    """Every project with a linked quote (always approved — see
    QuoteService.handoff) — the population app/dashboard/service.py's
    Command Centre financial signals iterates to compute margin risk /
    missing-cost-data counts. Deliberately not a single SQL aggregate:
    those two figures need the same per-project financials_service logic
    used everywhere else, not a re-derivation in raw SQL — see
    docs/SPRINTS/sprint-043.md for why this is a bounded Python loop
    rather than the O(1)-query convention docs/SPRINTS/sprint-025.md set,
    and why that is an acceptable, documented trade-off at V1's scale."""
    stmt = select(Project).where(Project.tenant_id == tenant_id, Project.quote_id.is_not(None))
    return list(db.scalars(stmt).all())


# ---------------------------------------------------------------------------
# GeoCore Premium OS Plan 05 (Sprint 044) — procurement + materials operations.
# ---------------------------------------------------------------------------


def list_catalogue_suppliers(db: Session, *, active_only: bool = True) -> list[CatalogueSupplier]:
    stmt = select(CatalogueSupplier).order_by(CatalogueSupplier.name)
    if active_only:
        stmt = stmt.where(CatalogueSupplier.active.is_(True))
    return list(db.scalars(stmt).all())


def get_catalogue_supplier_by_id(db: Session, supplier_id: uuid.UUID) -> CatalogueSupplier | None:
    return db.get(CatalogueSupplier, supplier_id)


def create_material_requirement(db: Session, **fields) -> ProjectMaterialRequirement:
    row = ProjectMaterialRequirement(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_material_requirement_by_id(
    db: Session, requirement_id: uuid.UUID, tenant_id: uuid.UUID
) -> ProjectMaterialRequirement | None:
    stmt = select(ProjectMaterialRequirement).where(
        ProjectMaterialRequirement.id == requirement_id, ProjectMaterialRequirement.tenant_id == tenant_id
    )
    return db.scalars(stmt).first()


def list_material_requirements_by_project(
    db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID
) -> list[ProjectMaterialRequirement]:
    stmt = (
        select(ProjectMaterialRequirement)
        .where(
            ProjectMaterialRequirement.project_id == project_id,
            ProjectMaterialRequirement.tenant_id == tenant_id,
        )
        .order_by(ProjectMaterialRequirement.created_at)
    )
    return list(db.scalars(stmt).all())


def update_material_requirement(
    db: Session, requirement: ProjectMaterialRequirement, fields: dict, *, commit: bool = True
) -> ProjectMaterialRequirement:
    for key, value in fields.items():
        setattr(requirement, key, value)
    db.add(requirement)
    _commit_or_flush(db, requirement, commit)
    return requirement


def get_tenant_supplier_account(
    db: Session, tenant_id: uuid.UUID, supplier_id: uuid.UUID
) -> TenantSupplierAccount | None:
    stmt = select(TenantSupplierAccount).where(
        TenantSupplierAccount.tenant_id == tenant_id, TenantSupplierAccount.supplier_id == supplier_id
    )
    return db.scalars(stmt).first()


def list_tenant_supplier_accounts(db: Session, tenant_id: uuid.UUID) -> list[TenantSupplierAccount]:
    stmt = select(TenantSupplierAccount).where(TenantSupplierAccount.tenant_id == tenant_id)
    return list(db.scalars(stmt).all())


def upsert_tenant_supplier_account(
    db: Session, *, tenant_id: uuid.UUID, supplier_id: uuid.UUID, fields: dict
) -> TenantSupplierAccount:
    """Same get-or-create-then-update convention as
    upsert_tenant_catalogue_override — one account profile per
    (tenant, supplier), enforced here and backstopped by the table's own
    UNIQUE(tenant_id, supplier_id) constraint."""
    existing = get_tenant_supplier_account(db, tenant_id, supplier_id)
    if existing is not None:
        for key, value in fields.items():
            setattr(existing, key, value)
        db.add(existing)
        db.commit()
        db.refresh(existing)
        return existing
    row = TenantSupplierAccount(id=uuid.uuid4(), tenant_id=tenant_id, supplier_id=supplier_id, **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def count_purchase_orders_for_tenant(db: Session, tenant_id: uuid.UUID) -> int:
    return db.query(func.count(PurchaseOrder.id)).filter(PurchaseOrder.tenant_id == tenant_id).scalar() or 0


def create_purchase_order(db: Session, **fields) -> PurchaseOrder:
    row = PurchaseOrder(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_purchase_order_by_id(db: Session, purchase_order_id: uuid.UUID, tenant_id: uuid.UUID) -> PurchaseOrder | None:
    stmt = select(PurchaseOrder).where(PurchaseOrder.id == purchase_order_id, PurchaseOrder.tenant_id == tenant_id)
    return db.scalars(stmt).first()


def lock_purchase_order(db: Session, purchase_order_id: uuid.UUID, tenant_id: uuid.UUID) -> PurchaseOrder | None:
    """Row-locks a PO until the next commit, so two concurrent deliveries
    cannot both pass the over-receipt check."""
    stmt = (
        select(PurchaseOrder)
        .where(PurchaseOrder.id == purchase_order_id, PurchaseOrder.tenant_id == tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return db.scalars(stmt).first()


def get_purchase_receipt_by_idempotency_key(db: Session, tenant_id: uuid.UUID, key: str) -> PurchaseReceipt | None:
    stmt = select(PurchaseReceipt).where(
        PurchaseReceipt.tenant_id == tenant_id, PurchaseReceipt.idempotency_key == key
    )
    return db.scalars(stmt).first()


def list_requirement_po_lines(
    db: Session, requirement_id: uuid.UUID, tenant_id: uuid.UUID
) -> list[tuple[PurchaseOrderItem, str]]:
    """Every PO line linked to a requirement, with its PO's status."""
    stmt = (
        select(PurchaseOrderItem, PurchaseOrder.status)
        .join(PurchaseOrder, PurchaseOrderItem.purchase_order_id == PurchaseOrder.id)
        .where(PurchaseOrderItem.material_requirement_id == requirement_id, PurchaseOrder.tenant_id == tenant_id)
    )
    return [(item, po_status) for item, po_status in db.execute(stmt).all()]


def list_purchase_orders(
    db: Session,
    tenant_id: uuid.UUID,
    *,
    project_id: uuid.UUID | None = None,
    supplier_id: uuid.UUID | None = None,
    status: str | None = None,
    late_only: bool = False,
    limit: int = 50,
) -> list[PurchaseOrder]:
    """Backend filtering (Task 32) — never load-everything-then-filter-
    client-side. `late_only` is applied in Python after the query (Task
    26's rule needs "today", which SQL could also express, but the
    project's list sizes at V1 scale make a second round trip to avoid a
    plain per-row comparison unnecessary complexity)."""
    stmt = select(PurchaseOrder).where(PurchaseOrder.tenant_id == tenant_id)
    if project_id is not None:
        stmt = stmt.where(PurchaseOrder.project_id == project_id)
    if supplier_id is not None:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    if status is not None:
        stmt = stmt.where(PurchaseOrder.status == status)
    stmt = stmt.order_by(PurchaseOrder.created_at.desc()).limit(limit)
    rows = list(db.scalars(stmt).all())
    if late_only:
        today = date.today()
        rows = [row for row in rows if is_po_late(row.status, row.expected_delivery_date, today)]
    return rows


def update_purchase_order(
    db: Session, purchase_order: PurchaseOrder, fields: dict, *, commit: bool = True
) -> PurchaseOrder:
    for key, value in fields.items():
        setattr(purchase_order, key, value)
    db.add(purchase_order)
    _commit_or_flush(db, purchase_order, commit)
    return purchase_order


def replace_purchase_order_items(
    db: Session, purchase_order_id: uuid.UUID, items: list[dict]
) -> list[PurchaseOrderItem]:
    db.execute(sa_delete(PurchaseOrderItem).where(PurchaseOrderItem.purchase_order_id == purchase_order_id))
    rows = [
        PurchaseOrderItem(id=uuid.uuid4(), purchase_order_id=purchase_order_id, position=index, **item)
        for index, item in enumerate(items)
    ]
    db.add_all(rows)
    db.commit()
    for row in rows:
        db.refresh(row)
    return rows


def list_purchase_order_items(db: Session, purchase_order_id: uuid.UUID) -> list[PurchaseOrderItem]:
    stmt = (
        select(PurchaseOrderItem)
        .where(PurchaseOrderItem.purchase_order_id == purchase_order_id)
        .order_by(PurchaseOrderItem.position)
    )
    return list(db.scalars(stmt).all())


def get_purchase_order_item_by_id(db: Session, item_id: uuid.UUID) -> PurchaseOrderItem | None:
    return db.get(PurchaseOrderItem, item_id)


def sum_received_quantity_for_item(db: Session, purchase_order_item_id: uuid.UUID) -> float:
    total = (
        db.query(func.sum(PurchaseReceiptItem.quantity_received))
        .filter(PurchaseReceiptItem.purchase_order_item_id == purchase_order_item_id)
        .scalar()
    )
    return float(total) if total is not None else 0.0


def sum_rejected_quantity_for_item(db: Session, purchase_order_item_id: uuid.UUID) -> float:
    return float(db.scalar(
        select(func.coalesce(func.sum(PurchaseReceiptItem.quantity_rejected), 0))
        .where(PurchaseReceiptItem.purchase_order_item_id == purchase_order_item_id)
    ))


def sum_allocated_quantity(db: Session, tenant_id: uuid.UUID, *, purchase_order_item_id=None, material_requirement_id=None) -> float:
    stmt = select(func.coalesce(func.sum(ProjectMaterialAllocation.quantity), 0)).where(ProjectMaterialAllocation.tenant_id == tenant_id)
    if purchase_order_item_id is not None:
        stmt = stmt.where(ProjectMaterialAllocation.purchase_order_item_id == purchase_order_item_id)
    if material_requirement_id is not None:
        stmt = stmt.where(ProjectMaterialAllocation.material_requirement_id == material_requirement_id)
    return float(db.scalar(stmt))


def count_booked_slabs(db: Session, purchase_order_item_id: uuid.UUID, *, status: str | None = None) -> int:
    """Slabs booked into stock from one order line, optionally in one status."""
    stmt = select(func.count()).select_from(StoneSlab).where(StoneSlab.purchase_order_item_id == purchase_order_item_id)
    if status is not None:
        stmt = stmt.where(StoneSlab.status == status)
    return db.scalar(stmt)


def create_purchase_receipt(db: Session, *, items: list[dict], commit: bool = True, **fields) -> PurchaseReceipt:
    receipt = PurchaseReceipt(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(receipt)
    db.flush()
    rows = [
        PurchaseReceiptItem(id=uuid.uuid4(), purchase_receipt_id=receipt.id, **item) for item in items
    ]
    db.add_all(rows)
    _commit_or_flush(db, receipt, commit)
    return receipt


def _commit_or_flush(db: Session, row, commit: bool) -> None:
    """commit=False lets a service fold several writes into one transaction
    (the session has autoflush off, so later reads in that transaction need
    the explicit flush to see these rows)."""
    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()


def list_purchase_receipts(db: Session, purchase_order_id: uuid.UUID) -> list[PurchaseReceipt]:
    stmt = (
        select(PurchaseReceipt)
        .where(PurchaseReceipt.purchase_order_id == purchase_order_id)
        .order_by(PurchaseReceipt.received_at)
    )
    return list(db.scalars(stmt).all())


def list_purchase_receipt_items(db: Session, purchase_receipt_id: uuid.UUID) -> list[PurchaseReceiptItem]:
    stmt = select(PurchaseReceiptItem).where(PurchaseReceiptItem.purchase_receipt_id == purchase_receipt_id)
    return list(db.scalars(stmt).all())


def create_material_allocation(db: Session, *, commit: bool = True, **fields) -> ProjectMaterialAllocation:
    row = ProjectMaterialAllocation(id=fields.pop("id", uuid.uuid4()), **fields)
    db.add(row)
    _commit_or_flush(db, row, commit)
    return row


def list_purchase_orders_with_expected_delivery(db: Session) -> list[PurchaseOrder]:
    """Every PO with an expected delivery date, for the automation scan
    (Task 26/28) — not tenant-scoped, same rationale as
    list_projects_with_start_date: the job has no caller, and the scan
    groups rules by tenant before evaluating any row."""
    stmt = select(PurchaseOrder).where(PurchaseOrder.expected_delivery_date.is_not(None))
    return list(db.scalars(stmt))


def count_material_requirements_outstanding(db: Session, tenant_id: uuid.UUID) -> int:
    """GeoCore Premium OS Plan 05, Task 25 — requirements still short of
    the material actually arriving (planned/required/ordered/
    partially_received), same blocking-status set the materials_ready
    workflow gate uses."""
    return (
        db.query(func.count(ProjectMaterialRequirement.id))
        .filter(
            ProjectMaterialRequirement.tenant_id == tenant_id,
            ProjectMaterialRequirement.status.in_(REQUIREMENT_BLOCKING_STATUSES),
        )
        .scalar()
        or 0
    )


def count_purchase_orders_by_status(db: Session, tenant_id: uuid.UUID) -> dict[str, int]:
    rows = (
        db.query(PurchaseOrder.status, func.count())
        .filter(PurchaseOrder.tenant_id == tenant_id)
        .group_by(PurchaseOrder.status)
        .all()
    )
    return {status: count for status, count in rows}


def count_late_purchase_orders(db: Session, tenant_id: uuid.UUID, today: date) -> int:
    """Task 26's rule expressed directly in SQL: a real expected date
    that has passed, on a PO not yet received/cancelled."""
    return (
        db.query(func.count(PurchaseOrder.id))
        .filter(
            PurchaseOrder.tenant_id == tenant_id,
            PurchaseOrder.expected_delivery_date.is_not(None),
            PurchaseOrder.expected_delivery_date < today,
            PurchaseOrder.status.notin_(["received", "cancelled"]),
        )
        .scalar()
        or 0
    )


def count_purchase_orders_due_this_week(db: Session, tenant_id: uuid.UUID, today: date, week_ahead: date) -> int:
    return (
        db.query(func.count(PurchaseOrder.id))
        .filter(
            PurchaseOrder.tenant_id == tenant_id,
            PurchaseOrder.expected_delivery_date.is_not(None),
            PurchaseOrder.expected_delivery_date >= today,
            PurchaseOrder.expected_delivery_date <= week_ahead,
            PurchaseOrder.status.notin_(["received", "cancelled"]),
        )
        .scalar()
        or 0
    )


def list_projects_with_blocking_material_requirements(db: Session, tenant_id: uuid.UUID) -> list[Project]:
    """Task 25's "Projects Blocked by Materials" population — bounded,
    same documented per-project-loop exception to the O(1)-query
    convention that app/dashboard/service.py's margin-risk signal already
    uses (docs/SPRINTS/sprint-043.md), because confirming a project is
    *actually* gate-blocked (not merely "has an outstanding requirement")
    needs a real evaluate_stage_gates() call against its current stage."""
    project_ids = (
        db.query(ProjectMaterialRequirement.project_id)
        .filter(
            ProjectMaterialRequirement.tenant_id == tenant_id,
            ProjectMaterialRequirement.status.in_(REQUIREMENT_BLOCKING_STATUSES),
        )
        .distinct()
        .all()
    )
    ids = [row[0] for row in project_ids]
    if not ids:
        return []
    stmt = select(Project).where(Project.id.in_(ids))
    return list(db.scalars(stmt).all())


def list_material_allocations_by_project(
    db: Session, project_id: uuid.UUID, tenant_id: uuid.UUID
) -> list[ProjectMaterialAllocation]:
    stmt = (
        select(ProjectMaterialAllocation)
        .where(ProjectMaterialAllocation.project_id == project_id, ProjectMaterialAllocation.tenant_id == tenant_id)
        .order_by(ProjectMaterialAllocation.created_at)
    )
    return list(db.scalars(stmt).all())
