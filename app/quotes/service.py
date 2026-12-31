"""QuoteService — the persistence seam Sprint 007 adds on top of the
existing pure QuoteCalculator/SlabCalculator. Every caller of a calculated
quote (POST /quote, POST /estimate) goes through here now, so persistence
and activity-logging happen once, not duplicated per route. Route-level
pattern (get_db() directly), same as app/customers/, app/projects/,
app/materials/ (ADR-019) — no repository interface, that pattern was for
the pre-database era (ADR-001).
"""

import uuid
from datetime import datetime, timezone
from sqlalchemy.orm import Session

from app.activity.models import ActivityEventCreate, ActivityType
from app.activity.service import activity_service
from app.automations.dispatcher import automation_dispatcher
from app.database import crud
from app.database.models import Project
from app.projects.models import ProjectStatus
from app.workflows.service import resolve_initial_binding
from app.quotes.calculator import QuoteCalculator
from app.quotes.general import (
    GeneralQuoteLineRequest,
    GeneralQuoteRequest,
    GeneralQuoteUpdate,
    price as price_general_quote,
)
from app.quotes.models import QuoteRequest
from app.quotes.pdf import build_line_items
from app.tenants.service import tenant_service
from app.trades.catalogue import default_quote_kind


class CustomerNotFoundError(Exception):
    """Raised by create() when quote.customer_id is set, the caller is
    authenticated (tenant_id is not None), and that customer doesn't
    belong to the caller's own tenant (Sprint 012, ADR-029) — otherwise a
    quote could be linked to another tenant's customer by guessing/knowing
    its id. Anonymous calls (tenant_id=None, ADR-023's public /quote and
    /estimate) skip this check: there's no tenant to validate ownership
    against, and the resulting quote is itself tenant_id=None — invisible
    to every tenant's authenticated browsing routes either way."""

class QuoteNotFoundError(Exception):
    pass


class QuoteApprovalStateError(Exception):
    pass


class QuoteKindError(Exception):
    """Raised when an operation is attempted against the wrong kind of
    quote — updating a stone quote through the general-quote endpoint, or
    vice versa. Sprint 036: the two kinds are priced by completely
    different code, and quietly applying one's rules to the other would
    silently corrupt a customer-facing price."""


class QuotePricingPendingError(Exception):
    """An unpriced specification cannot become a customer offer."""


class QuoteEditStateError(Exception):
    """Raised when a quote is edited after it has left draft. A quote that
    has been sent to a customer or approved is a document someone else is
    holding a copy of; changing its prices underneath them is a
    substitution, not an edit."""


class QuoteRecipientMissingError(Exception):
    """Raised by send_and_mark_sent (Sprint 038) when there is nobody to
    email — no linked customer, or a linked customer with no email on
    file. mark_sent()'s manual fallback (§9 below) is unaffected — this
    only blocks the real-send path."""

# Sprint 036. A tuple, not a set literal inline at the call site, so the
# lifecycle is stated in one readable place.
_APPROVABLE_STATUSES = frozenset({"draft", "sent"})


def build_handoff_notes(quote) -> str | None:
    """Snapshot the agreed work for the job team. The linked quote remains
    authoritative; private project notes are not exposed by the portal.
    Include line annotations so layout/extras do not vanish at handoff.
    """
    sections = []
    for field, label in [("scope_of_works", "Scope of works"), ("exclusions", "Exclusions"),
                         ("terms", "Terms"), ("notes", "Internal instructions")]:
        value = getattr(quote, field, None)
        if value:
            sections.append(f"{label}:\n{value}")
    if getattr(quote, "items", None):
        descriptions = [row["description"] for row in build_line_items(quote)]
        sections.append("Agreed quote items:\n" + "\n".join(descriptions))
    return "\n\n".join(sections) or None



class QuoteRevisionStateError(Exception):
    """Only an approved quote can be revised (a draft is simply edited)."""


_REVISION_SKIP_COLUMNS = {
    "id", "created_at", "status", "sent_at", "approved_at", "approved_by_user_id", "approved_amount",
    "invoice_number", "invoice_issued_at", "invoice_due_date", "invoice_snapshot", "revision_of_quote_id", "revision_number",
}


class QuoteService:
    def __init__(self) -> None:
        self.calculator = QuoteCalculator()

    def revise(self, db: Session, quote_id: uuid.UUID, tenant_id: uuid.UUID, actor_user_id: uuid.UUID):
        """Create a new DRAFT revision derived from an approved quote. The approved original is never touched:
        same customer, scope, lines and totals are copied; approval, invoice number and issued-invoice snapshot are
        not. Revision numbers run 2, 3, ... on one flat chain rooted at the original."""
        from sqlalchemy import select, func
        from app.database.models import Quote, QuoteItem

        source = crud.get_quote_by_id(db, quote_id, tenant_id)
        if source is None:
            raise QuoteNotFoundError(quote_id)
        if source.status != "approved":
            raise QuoteRevisionStateError(source.status)
        root_id = source.revision_of_quote_id or source.id
        latest = db.scalar(
            select(func.max(Quote.revision_number)).where(
                Quote.tenant_id == tenant_id, (Quote.id == root_id) | (Quote.revision_of_quote_id == root_id)
            )
        ) or 1
        values = {c.name: getattr(source, c.name) for c in Quote.__table__.columns if c.name not in _REVISION_SKIP_COLUMNS}
        revision = Quote(**values, status="draft", revision_of_quote_id=root_id, revision_number=latest + 1)
        db.add(revision)
        db.flush()
        for item in source.items:
            copied = {c.name: getattr(item, c.name) for c in QuoteItem.__table__.columns if c.name not in {"id", "quote_id"}}
            db.add(QuoteItem(**copied, quote_id=revision.id))
        from app.estimating.service import copy_latest_estimate

        copy_latest_estimate(db, source.id, revision.id, actor_user_id)
        activity_service.log(
            ActivityEventCreate(
                type=ActivityType.QUOTE_CREATED,
                title="Quote revision created",
                description=f"Revision {revision.revision_number} of quote {root_id}",
            ),
            tenant_id=tenant_id,
            db=db,
        )
        db.commit()
        db.refresh(revision)
        return revision

    def revisions(self, db: Session, quote_id: uuid.UUID, tenant_id: uuid.UUID):
        from sqlalchemy import select
        from app.database.models import Quote

        source = crud.get_quote_by_id(db, quote_id, tenant_id)
        if source is None:
            raise QuoteNotFoundError(quote_id)
        root_id = source.revision_of_quote_id or source.id
        return list(
            db.scalars(
                select(Quote)
                .where(Quote.tenant_id == tenant_id, (Quote.id == root_id) | (Quote.revision_of_quote_id == root_id))
                .order_by(Quote.revision_number)
            )
        )
    def approve(
        self,
        db: Session,
        quote_id: uuid.UUID,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID,
    ):
        quote = crud.get_quote_by_id(db, quote_id, tenant_id)
        if quote is None:
            raise QuoteNotFoundError(quote_id)
        if quote.total is None:
            raise QuotePricingPendingError("Add material prices before sending or approving this quote.")
        # Locked so a draft cannot be re-priced between reading its total and
        # recording that total as the approved amount.
        db.refresh(quote, with_for_update=True)
        if quote.total is None:
            raise QuotePricingPendingError("Add material prices before sending or approving this quote.")

        # Sprint 036 — "sent" joins "draft" as an approvable state. This
        # is a widening: everything approvable before this sprint is still
        # approvable, and a quote the customer has actually received is
        # the one most likely to be approved next.
        if quote.status not in _APPROVABLE_STATUSES:
            raise QuoteApprovalStateError(quote.status)

        quote.status = "approved"
        quote.approved_at = datetime.now(timezone.utc)
        quote.approved_by_user_id = actor_user_id
        quote.approved_amount = quote.total

        # Same backend-logs-its-own-ActivityEvent pattern as create() above.
        activity_service.log(
            ActivityEventCreate(
                type=ActivityType.QUOTE_APPROVED,
                title="Quote approved",
                description=f"Quote {quote.id}",
            ),
            tenant_id=tenant_id,
            db=db,
        )
        db.commit()
        db.refresh(quote)

        # Sprint 036 (Workstream G) — dispatched here rather than from the
        # route, so the trigger fires wherever a quote is approved rather
        # than wherever someone remembered to add the call. Total by
        # construction: a broken rule records a failed run and is
        # swallowed, so approving can never fail because of one.
        automation_dispatcher.dispatch_quote_approved(db, quote)

        return quote

    def handoff(
        self,
        db: Session,
        quote_id: uuid.UUID,
        tenant_id: uuid.UUID,
    ) -> Project:
        quote = crud.get_quote_by_id(db, quote_id, tenant_id)
        if quote is None:
            raise QuoteNotFoundError(quote_id)

        if quote.status != "approved":
            raise QuoteApprovalStateError(quote.status)

        existing = crud.get_project_by_quote_id(db, quote.id, tenant_id)
        if existing is not None:
            return existing

        customer = (
            crud.get_customer_by_id(db, quote.customer_id, tenant_id)
            if quote.customer_id is not None
            else None
        )
        name = customer.name if customer is not None else f"Quote {quote.id}"

        # GeoCore Premium OS Plan 01 (Sprint 040) — the resulting project
        # binds to the workflow for the *quote's own* trade, never a
        # guess — the entire point of carrying `quote.trade` through to
        # `project_type` two lines below, now also driving which workflow
        # the project is born on.
        workflow_template_id, workflow_stage_id = resolve_initial_binding(db, quote.trade)

        project = crud.create_project(
            db,
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            name=name,
            customer_id=quote.customer_id,
            notes=build_handoff_notes(quote),
            status=ProjectStatus.BOOKED.value,
            quote_id=quote.id,
            currency=quote.currency,
            workflow_template_id=workflow_template_id,
            workflow_stage_id=workflow_stage_id,
            # Sprint 036 (Workstream F) — carry what the quote already
            # knows onto the project it becomes, rather than making
            # someone retype the site address and the value of a job they
            # just approved. All five are None for a quote that didn't
            # capture them (every quote created before this sprint), so
            # the resulting project is exactly what it was before.
            #
            # `name` is deliberately still the customer's name, unchanged:
            # existing tests and the projects list both depend on that,
            # and a quote title is a description of work rather than a
            # project label.
            project_type=quote.trade,
            site_address_line1=quote.site_address_line1,
            site_address_line2=quote.site_address_line2,
            site_city=quote.site_city,
            site_postcode=quote.site_postcode,
            estimated_value=quote.total,
            commit=False,
        )

        # Same backend-logs-its-own-ActivityEvent pattern as approve() above.
        activity_service.log(
            ActivityEventCreate(
                type=ActivityType.QUOTE_HANDED_OFF,
                title="Quote handed off",
                description=f"Quote {quote.id} to project {project.id}",
            ),
            tenant_id=tenant_id,
            db=db,
        )
        db.commit()
        db.refresh(project)

        return project

    @staticmethod
    def _require_unpriced_draft(quote) -> None:
        if quote.quote_kind != "stone" or quote.status != "draft" or quote.total is not None:
            raise QuoteEditStateError("Only an unpriced stone draft can be completed here.")

    def create(self, db: Session, quote: QuoteRequest, tenant_id: uuid.UUID | None = None) -> dict:
        if (
            quote.customer_id is not None
            and tenant_id is not None
            and crud.get_customer_by_id(db, quote.customer_id, tenant_id) is None
        ):
            raise CustomerNotFoundError(quote.customer_id)

        pending = None
        if quote.draft_id is not None:
            if tenant_id is None:
                raise QuoteNotFoundError(quote.draft_id)
            pending = crud.get_quote_by_id(db, quote.draft_id, tenant_id)
            if pending is None:
                raise QuoteNotFoundError(quote.draft_id)
            self._require_unpriced_draft(pending)
            db.refresh(pending, with_for_update=True)
            self._require_unpriced_draft(pending)
            from app.estimating.service import latest_estimate

            if latest_estimate(db, pending.id) is not None:
                raise QuoteEditStateError("This draft was priced from a take-off estimate. Save a new version of the estimate instead.")
        result = self.calculator.calculate(db, quote, tenant_id=tenant_id)
        return self.save_stone(db, quote, result, tenant_id, replace=pending)

    def save_stone(self, db: Session, quote, result: dict, tenant_id: uuid.UUID | None, *, replace=None, before_commit=None) -> dict:
        """Persist an already-priced stone quote. `quote` supplies customer,
        customer_id, site_address_line1 and postcode. `before_commit(db, row)`
        lets a caller add rows to the same transaction."""
        pending = replace
        first_item = result["items"][0]

        row = crud.create_quote(
            db,
            id=pending.id if pending else uuid.uuid4(),
            replace_pending=pending,
            commit=False,
            tenant_id=tenant_id,
            customer_id=quote.customer_id,
            # Sprint 033 (Workstream C) — these columns are now a
            # best-effort single-item *summary* of `items` below, kept
            # for every reader that predates multi-item quotes (see
            # app/database/models.py's Quote docstring and
            # QuoteCalculator.summarize_items()). `items` is the source
            # of truth.
            material=result["material"],
            thickness=result["thickness"],
            kitchen_length=first_item["length_mm"] / 1000,
            quantity=first_item["quantity"],
            length_mm=first_item["length_mm"],
            width_mm=first_item["width_mm"],
            thickness_mm=first_item["thickness_mm"],
            unit_input=first_item["unit_input"],
            # The old per-quote flags are frozen at their Sprint-032
            # meaning — a new quote's real extras are independent items
            # (see QuoteItem), never these columns.
            island=False,
            waterfall=0,
            splashback=False,
            splashback_length_mm=None,
            upstands=False,
            upstands_length_mm=None,
            postcode=quote.postcode,
            price_per_slab=result["price_per_slab"],
            price_before_vat=result["price_before_vat"],
            vat=result["vat"],
            total=result["total"],
            # Sprint 036 — denominate the document in the issuing
            # workspace's own currency, captured now rather than read
            # live, so changing a workspace's currency later never
            # re-prices a quote a customer already holds. An anonymous
            # quote (ADR-023, tenant_id=None) has no workspace to ask,
            # and falls back to the column default.
            # A replaced draft keeps the currency it was created in.
            currency=pending.currency if pending else self._tenant_currency(db, tenant_id),
            subtotal=result.get("subtotal", result["price_before_vat"]),
            discount_amount=result.get("discount_amount"),
            vat_rate=result.get("vat_rate", 0.20),
            site_address_line1=quote.site_address_line1,
            site_postcode=quote.postcode,
        )
        row.payment_schedule = result.get("payment_schedule")

        crud.create_quote_items(
            db,
            [
                {
                    "quote_id": row.id,
                    "position": index,
                    "item_type": item["item_type"],
                    "material": item["material"],
                    "thickness": item["thickness"],
                    "quantity": item["quantity"],
                    "length_mm": item["length_mm"],
                    "width_mm": item["width_mm"],
                    "thickness_mm": item["thickness_mm"],
                    "unit_input": item["unit_input"],
                    "notes": item["notes"],
                    "price_per_slab": item["price_per_slab"],
                    "slabs": item["slabs"],
                    "line_total": item["line_total"],
                    "catalogue_surface_id": item.get("catalogue_surface_id"),
                    "catalogue_variant_id": item.get("catalogue_variant_id"),
                    "catalogue_snapshot": item.get("catalogue_snapshot"),
                    "line_kind": item.get("line_kind", "stone"),
                    "description": item.get("description"),
                    "unit": item.get("unit"),
                    "unit_price": item.get("unit_price"),
                }
                for index, item in enumerate(result["items"])
            ],
            commit=False,
        )
        # Keep the audit event in the quote transaction. Opening a second
        # session while this one holds a connection starves the pool under
        # concurrent saves and can report failure after saving the quote.
        activity_service.log(
            ActivityEventCreate(
                type=ActivityType.QUOTE_CREATED,
                title="New quote created",
                description=f"{quote.customer} — {result['material']}, " + ("pricing pending" if result["total"] is None else f"£{result['total']:,.2f}"),
            ),
            tenant_id=tenant_id,
            db=db,
        )
        if before_commit is not None:
            before_commit(db, row)
        db.commit()
        db.expire(row, ["items"])
        db.refresh(row)

        # Sprint 036 — a stone quote fires quote.created exactly like a
        # general one. Dispatching from the service rather than the route
        # is what makes that true: this path has three entry points
        # (POST /quote, POST /estimate, and the AI draft flow that feeds
        # them), and a rule that fired for some kinds of quote and
        # silently not for others is precisely the "quietly does nothing"
        # failure this feature exists to avoid. An anonymous quote has no
        # tenant, so the dispatcher no-ops for it.
        if result["total"] is not None:
            automation_dispatcher.dispatch_quote_created(db, row)

        return {
            **result,
            "id": row.id,
            "customer_id": row.customer_id,
            "created_at": row.created_at,
        }


    # ------------------------------------------------------------------
    # Sprint 036, Workstream E — general construction quoting.
    #
    # Everything below is the general path. It shares this service (and
    # therefore the approve/handoff/activity behaviour) with the stone
    # path deliberately: a quote's *lifecycle* is identical whatever trade
    # it is for, and only its *pricing* differs. What is NOT shared is the
    # pricing itself — a general quote never touches QuoteCalculator, the
    # material catalogue or the slab maths.
    # ------------------------------------------------------------------

    def _tenant_currency(self, db: Session, tenant_id: uuid.UUID | None) -> str:
        """The issuing workspace's currency, or GBP when there is no
        workspace to ask (an anonymous quote, ADR-023). Never another
        tenant's currency, and never a value read at render time — the
        caller stores the result on the quote row."""
        if tenant_id is None:
            return "GBP"
        tenant = tenant_service.get(db, tenant_id)
        return getattr(tenant, "currency", None) or "GBP"

    @staticmethod
    def _line_rows(
        lines: list[GeneralQuoteLineRequest], line_totals: list[float]
    ) -> list[dict]:
        """Map validated request lines onto QuoteItem column values.

        Every slab column is left None: a general line has no material,
        thickness or dimensions, and writing a placeholder into one would
        make it indistinguishable from a real stone line to every reader
        downstream (the PDF, the portal, the dashboard).

        `item_type` is pinned to "other" rather than mirroring line_kind.
        ITEM_TYPES is the stone vocabulary (worktop/island/splashback/...)
        and a labour line is none of them; "other" is the honest answer
        and keeps the column's existing NOT NULL contract intact.
        """
        return [
            {
                "line_kind": line.line_kind,
                "item_type": "other",
                "description": line.description,
                "unit": line.unit,
                "unit_price": line.unit_price,
                "quantity": line.quantity,
                "notes": line.notes,
                "line_total": line_total,
                "material": None,
                "thickness": None,
                "length_mm": None,
                "width_mm": None,
                "thickness_mm": None,
            }
            for line, line_total in zip(lines, line_totals, strict=True)
        ]

    def create_general(
        self,
        db: Session,
        data: GeneralQuoteRequest,
        tenant_id: uuid.UUID,
        actor_user_id: uuid.UUID | None = None,
    ):
        if data.customer_id is not None and crud.get_customer_by_id(
            db, data.customer_id, tenant_id
        ) is None:
            raise CustomerNotFoundError(data.customer_id)

        totals = price_general_quote(
            data.lines, vat_rate=data.vat_rate, discount_amount=data.discount_amount
        )

        fields = data.model_dump(exclude={"lines", "customer_id"})
        fields.update(
            {
                "subtotal": totals.subtotal,
                "discount_amount": totals.discount_amount,
                "price_before_vat": totals.price_before_vat,
                "vat": totals.vat,
                "total": totals.total,
                # The quote's own postcode column predates this sprint and
                # is what the dashboard and portal already read; mirror the
                # site postcode into it so a general quote is not invisible
                # to them.
                "postcode": data.site_postcode,
            }
        )

        row = crud.create_general_quote(
            db,
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            customer_id=data.customer_id,
            currency=self._tenant_currency(db, tenant_id),
            fields=fields,
            commit=False,
        )
        crud.replace_quote_items(db, row, self._line_rows(data.lines, totals.line_totals), commit=False)

        activity_service.log(
            ActivityEventCreate(
                type=ActivityType.QUOTE_CREATED,
                title="New quote created",
                description=f"{data.title} — {row.currency} {totals.total:,.2f}",
            ),
            tenant_id=tenant_id,
            db=db,
        )
        db.commit()
        db.refresh(row)
        automation_dispatcher.dispatch_quote_created(db, row)
        return row

    def update_general(
        self,
        db: Session,
        quote_id: uuid.UUID,
        tenant_id: uuid.UUID,
        data: GeneralQuoteUpdate,
    ):
        quote = crud.get_quote_by_id(db, quote_id, tenant_id)
        if quote is None:
            raise QuoteNotFoundError(quote_id)
        if quote.quote_kind != "general":
            raise QuoteKindError(quote.quote_kind)
        if quote.status != "draft":
            raise QuoteEditStateError(quote.status)

        changes = data.model_dump(exclude_unset=True)
        new_lines = changes.pop("lines", None)

        if changes.get("customer_id") is not None and crud.get_customer_by_id(
            db, changes["customer_id"], tenant_id
        ) is None:
            raise CustomerNotFoundError(changes["customer_id"])

        # Re-price against the values that will be stored, not the ones
        # that were: an update that changes only the VAT rate or only the
        # discount must still produce a correct total.
        lines = (
            [GeneralQuoteLineRequest(**line) for line in new_lines]
            if new_lines is not None
            else [
                GeneralQuoteLineRequest(
                    line_kind=item.line_kind if item.line_kind in {"labour", "material", "other"} else "other",
                    description=item.description or "Line item",
                    quantity=item.quantity,
                    unit=item.unit or "item",
                    unit_price=item.unit_price or 0.0,
                    notes=item.notes,
                )
                for item in quote.items
            ]
        )
        vat_rate = changes.get("vat_rate", quote.vat_rate)
        discount = (
            changes["discount_amount"]
            if "discount_amount" in changes
            else quote.discount_amount
        )
        totals = price_general_quote(lines, vat_rate=vat_rate, discount_amount=discount)

        changes.update(
            {
                "vat_rate": vat_rate,
                "subtotal": totals.subtotal,
                "discount_amount": totals.discount_amount,
                "price_before_vat": totals.price_before_vat,
                "vat": totals.vat,
                "total": totals.total,
            }
        )
        if "site_postcode" in changes:
            changes["postcode"] = changes["site_postcode"]

        updated = crud.update_general_quote(db, quote_id, tenant_id, changes)
        if new_lines is not None:
            crud.replace_quote_items(
                db, updated, self._line_rows(lines, totals.line_totals)
            )
        return updated

    def mark_sent(self, db: Session, quote_id: uuid.UUID, tenant_id: uuid.UUID):
        """Record that this quote has been given to the customer.

        GeoCore has no outbound email, SMS or messaging infrastructure, so
        this endpoint does NOT transmit anything — the user sends the PDF
        or the portal link themselves and marks it here. That is stated in
        the UI copy too. What it buys is real: a "sent" quote is the one
        worth chasing, and it is what the quote.sent automation trigger and
        the unanswered-quote follow-up template key off.

        Idempotent — marking an already-sent quote as sent is a no-op
        rather than an error, so a double-click cannot produce a spurious
        second automation run.
        """
        quote = crud.get_quote_by_id(db, quote_id, tenant_id)
        if quote is None:
            raise QuoteNotFoundError(quote_id)
        if quote.total is None:
            raise QuotePricingPendingError("Add material prices before sending or approving this quote.")
        # Locked, as in approve(), so the quote cannot be re-priced between
        # these checks and being marked as sent.
        db.refresh(quote, with_for_update=True)
        if quote.total is None:
            raise QuotePricingPendingError("Add material prices before sending or approving this quote.")
        if quote.status == "sent":
            return quote
        if quote.status != "draft":
            raise QuoteApprovalStateError(quote.status)

        sent = crud.mark_quote_sent(db, quote_id, tenant_id, datetime.now(timezone.utc))
        automation_dispatcher.dispatch_quote_sent(db, sent)
        return sent

    def send_and_mark_sent(
        self, db: Session, quote_id: uuid.UUID, tenant_id: uuid.UUID, *, sender_user_id: uuid.UUID
    ):
        """Actually email the quote to its customer via DeliveryService,
        and mark it sent only on a confirmed provider-accepted send
        (contract: docs/SPRINTS/sprint-038.md §3.4 — never mark "sent" on
        a failed delivery). Additive alongside mark_sent() above, which is
        unchanged and stays available as the manual "I already sent this
        myself" fallback the sprint's own contract requires regardless of
        whether real delivery is configured.

        Returns (quote, communication). quote.status only becomes "sent"
        when communication.status == "sent" — any other outcome (failed,
        suppressed) leaves the quote exactly where it was, so the caller
        shows the real reason rather than a state this schema doesn't
        have ("delivery pending").

        A retry of an already-attempted, still-retryable failure (a
        transient provider error, or "wasn't configured yet") goes
        through DeliveryService.retry() rather than send() — send()'s own
        dedupe_key check would otherwise just return the stale failed row
        forever, since the key is fixed per quote. A click on an already
        succeeded/suppressed/permanently-failed send is a true no-op.
        """
        from app.communications.models import CommunicationType
        from app.communications.service import delivery_service
        from app.communications.templates import render_quote_sent
        from app.core.config import settings
        from app.portal.service import portal_service

        quote = crud.get_quote_by_id(db, quote_id, tenant_id)
        if quote is None:
            raise QuoteNotFoundError(quote_id)
        if quote.total is None:
            raise QuotePricingPendingError("Add material prices before sending or approving this quote.")
        if quote.status not in ("draft", "sent"):
            raise QuoteApprovalStateError(quote.status)
        if quote.customer_id is None:
            raise QuoteRecipientMissingError("This quote has no linked customer.")

        customer = crud.get_customer_by_id(db, quote.customer_id, tenant_id)
        if customer is None or not customer.email:
            raise QuoteRecipientMissingError("The linked customer has no email address on file.")

        dedupe_key = f"quote_sent:{quote.id}"
        existing = crud.get_communication_by_dedupe_key(db, tenant_id, dedupe_key)

        if existing is not None:
            communication = delivery_service.retry(db, existing.id)
        else:
            tenant = crud.get_tenant_by_id(db, tenant_id)
            _portal_link, raw_token = portal_service.create_link(
                db, tenant_id=tenant_id, created_by_user_id=sender_user_id, customer_id=customer.id
            )
            portal_url = f"{settings.frontend_base_url}/portal/{raw_token}"
            rendered = render_quote_sent(
                tenant_display_name=tenant.name if tenant is not None else "",
                customer_name=customer.name,
                quote_title=quote.title or "your quote",
                portal_url=portal_url,
            )
            communication = delivery_service.send(
                db,
                tenant=tenant,
                message_type=CommunicationType.QUOTE_SENT,
                recipient=customer.email,
                subject=rendered.subject,
                html=rendered.html,
                text=rendered.text,
                dedupe_key=dedupe_key,
                customer_id=customer.id,
                quote_id=quote.id,
            )

        # Sending commits, so nothing above still holds. Look again, locked:
        # a quote approved or left without a price meanwhile keeps its state.
        db.refresh(quote, with_for_update=True)
        if communication.status == "sent" and quote.status == "draft" and quote.total is not None:
            quote = crud.mark_quote_sent(db, quote_id, tenant_id, datetime.now(timezone.utc))
            automation_dispatcher.dispatch_quote_sent(db, quote)

        return quote, communication


quote_service = QuoteService()
