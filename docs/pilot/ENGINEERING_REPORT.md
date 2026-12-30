# GeoCore stone and finance programme: engineering report

28 December 2026, CI and Pillow updated 30 December. **Production release stays on HOLD.** Only PR #85 is merged, into the QA branch. Nothing was deployed.

Statuses: PASS means the whole requirement was checked with evidence. FAIL, BLOCKED and NOT EXECUTED mean what they say.
A requirement checked only in part is not marked PASS.

## Where it stands

The estimating, fabrication, purchasing and finance work is built, tested and open as draft pull requests.
The pilot cannot be approved yet: Stripe, real email and staging recovery are blocked on the owner.
All CI checks pass, with one temporary audit exception for Pillow.

## Baseline and PR #78

- Base: `631477b` (`qa/geocore-closure-20261105`, the head of PR #69), 165 commits ahead of `main` at `73ad227`.
- Full backend run on the base, on Windows: 1,904 passed, 5 failed, 1 collection error. All six are Windows-only problems in recovery tooling tests.
- PR #78 (`ca86938`) is one planning document with green CI. It has no code to continue. It asked for separate reviewable PRs, for regression tests around the materials gate and partial receipts first, and for no change to ledger meaning without a design. This work follows all three: the existing cost ledger is unchanged and the new position reads from it.

## Pull requests

Review #80 to #84 in this order. Each is a draft and is based on the one before it. #85 is merged into the QA branch
(`d8ca292`), and #80 to #84 were updated from it.

| PR | Contents | Head |
| --- | --- | --- |
| [#80](https://github.com/SMC-OS/GeoCore-OS/pull/80) | Take-off geometry and pricing | `c933113` |
| [#81](https://github.com/SMC-OS/GeoCore-OS/pull/81) | Drawings, slabs, supplier quotes, rejected goods | `cc1be73` |
| [#82](https://github.com/SMC-OS/GeoCore-OS/pull/82) | Job position, invoices, payments, alerts, overview | `6385aec` |
| [#83](https://github.com/SMC-OS/GeoCore-OS/pull/83) | Worked kitchen journey, demo data, recovery drill | `1692900` |
| [#84](https://github.com/SMC-OS/GeoCore-OS/pull/84) | All screens, guides, this report | `9dbb9d4`, then the commit with this update |
| [#85](https://github.com/SMC-OS/GeoCore-OS/pull/85) | pypdf security update and the Pillow audit exception. Merged | `5a96d18` |

## CI on those heads

Each head ran twice, for the push and for the pull request. Both runs passed every check.

| PR | Head | backend | frontend | e2e | secret-scan | dependency-audit | Runs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| #80 | `c933113` | PASS | PASS | PASS | PASS | PASS | 52859079181, 52859085878 |
| #81 | `cc1be73` | PASS | PASS | PASS | PASS | PASS | 52859079171, 52859086589 |
| #82 | `6385aec` | PASS | PASS | PASS | PASS | PASS | 52859079876, 52859086680 |
| #83 | `1692900` | PASS | PASS | PASS | PASS | PASS | 52859080837, 52859088700 |
| #84 | `9dbb9d4` | PASS | PASS | PASS | PASS | PASS | 52859079866, 52859084602 |
| #85 | `5a96d18` | PASS | PASS | PASS | PASS | PASS | 52849320159, 52849327224 |
| QA branch | `d8ca292` | PASS | PASS | PASS | PASS | PASS | 52859015193, 52859025294 |

On `9dbb9d4`: 2,051 backend tests passed with 28 skipped, 459 web tests passed, and all 77 end-to-end tests passed.
The result of the commit with this update is on the pull request, not in this table.

- **dependency-audit** failed on every branch until PR #85, because of new advisories in packages the base already used. It passes now with one exception, described under Security advisories.
- **e2e on #84** failed on two earlier commits. On `ca411d5` it failed in one of two runs: the new position panel shows the same contract total as the older ledger, so a test found two matches when the panel loaded first. On `3b48887` two tests failed in both runs, because the name given to the new cost table matched the test's "Category" field. Both are fixed: the position now refreshes with the ledger, the test looks for the exact ledger figure, and the table has a distinct name.

## Requirements

### Priority 1: estimating and procurement

| Requirement | Status | Evidence or gap |
| --- | --- | --- |
| Deterministic, independently testable geometry | PASS | `tests/test_estimating_geometry.py`, and a kitchen worked by hand before the first run |
| Estimated slabs kept apart from fabrication-ready nesting | PASS | Every result is labelled an estimate. There is no nesting feature |
| Contractor-controlled prices, no invented prices | PASS | A blank price saves an unpriced draft |
| Internal costs hidden from customer documents | PASS | Text checks on generated PDFs |
| Approved drawing kept when a revision is made, change reviewed | PASS | `tests/test_fabrication_control.py` |
| Customer approves a drawing in the portal | NOT EXECUTED | Not built. Staff record the decision with evidence |
| Drawing comparison | PASS | Any two measured revisions, quantity by quantity. API and component tests. This last addition was not clicked through in a browser |
| A reserved slab cannot be allocated twice | PASS | Concurrent reservation test |
| Discrepancies found before fabrication | PASS | Materials and drawings gates |
| Orders reconcile with deliveries and costs, rejected goods stay on order | PASS | Journey and `tests/test_allocation_gate.py` |
| No autonomous purchasing | PASS | Choosing a supplier creates a draft only |

### Priority 2: financial intelligence

| Requirement | Status | Evidence or gap |
| --- | --- | --- |
| One position per job from existing records | PASS | `test_position_agrees_with_the_existing_summary` |
| Partial payments, credit notes, refunds, staged invoices | PASS | `tests/test_contractor_finance.py` |
| No double payment or over-invoicing under concurrency or retry | PASS | Two-people and retry tests |
| Alerts explain trigger, records, calculation, gaps and action | PASS | Read-only |
| Unknown is never shown as zero | PASS | API and screen tests |
| Tenant isolation and roles, by direct API request | PASS | Role matrix, unauthenticated sweep, second-company tests |
| Overview with filters, drill-down and CSV | PASS | Tests, and a browser run that opened the page and exported the file |

### Priority 3: pilot readiness

| Requirement | Status | Evidence or gap |
| --- | --- | --- |
| Synthetic kitchen, customer to final payment | PASS | Every expected figure matched on the first complete run: cost 2,499.10, profit 1,927.40, margin 43.54%, 3 slabs |
| Stripe subscription lifecycle in test mode | BLOCKED | Needs `GEOCORE_QA_STRIPE_SECRET_KEY` and `GEOCORE_QA_STRIPE_WEBHOOK_SECRET`. The repository's own mocked billing tests are not a substitute |
| Real inbox delivery | BLOCKED | Needs an owner-provided inbox and sender |
| Local backup and restore, isolated | PASS | Backup 0.6 s, restore 3.6 s, 14.5 s in total, drawings and isolation checked. Synthetic data only |
| Staging or production recovery | BLOCKED | Needs owner authorisation. The local result does not stand in for it |
| New screens at 375, 390, 768, 1280 and 1440 px | PASS | No sideways overflow on 8 screens |
| Accessibility of the new screens | FAIL | Automated WCAG A and AA rules find nothing at 375 and 1280 px. Screen reader, full keyboard and dark-mode checks were not done |
| Existing screens at all widths | NOT EXECUTED | Only the project and quote pages were covered |
| Demo workspace, onboarding checklist, operator guide | PASS | `docs/pilot`, `scripts/qa/seed_demo_kitchen.py` |

### Browser run

A real browser, API and PostgreSQL database, with synthetic data: sign in, measure and price a piece, save it as a quote,
reopen it, add a slab, reserve and release it, upload a drawing, send it, record the customer's approval, approve it for
production, see why a whole-quote document is refused, and export the finance CSV. All steps passed. Invoice PDFs were
also read by eye.

## Database changes

Three migrations, checked upgrade, downgrade and upgrade again, with no difference from the models:
`d8e9f0a1b2c3` (estimates), `e9f0a1b2c3d4` (drawings, slabs, supplier quotes), `f0a1b2c3d4e5` (invoices, payments).

**To roll back, downgrade the database before the code.** Older builds do not recognise the new drawings gate.
Downgrading removes the data in the new tables.

## Defects found and fixed on the way

- The customer portal could issue a whole-quote invoice for a job already invoiced in stages. It is now refused.
- Workspace deletion did not cover the new records. It does now.
- The money screen offered a balance invoice after everything was invoiced. The server refused it, but the button misled.
- The Materials tab suggested buying each measured piece as well as the whole slabs, which could have ordered the stone twice.
- The job position did not refresh when a cost was added to the ledger below it.
- Stage invoices did not carry the word "Invoice".
- Badge colours were below the contrast minimum, and the account button had no name on phones. Both were already in the app.

## Known limits

- Supplier delivery charges are counted as material cost.
- Work on a job that was handed over starts at Enquiry, as before.
- Three QA workflows are pinned to an older candidate and to migration `c7d8e9f0a1b2`: acceptance, deploy-candidate and Stripe. They need new pins before they can test this work.
- The web unit suite stalled when run as a whole on the development computer, which was short of memory and disk. All 56 files (454 tests) passed one at a time, and files changed later were run again, and CI runs the whole suite.

## Security advisories in existing packages

- **pypdf 6.21.4**, high: fixed by PR #85, which moves it to 7.2.0. Used only in tests.
- **Pillow 13.0.0**, medium, GHSA-rr9w-vmjp-9cg9: no fixed release exists. It affects `ImageMath`, which neither GeoCore nor ReportLab uses.
  The owner accepted a temporary exception on 30 December 2026. `ci.yml` ignores only this advisory (CVE-2026-137940), and any other Python advisory still fails the check. Remove the exception when Pillow releases a fix, or before any code starts using `ImageMath`.
- **JavaScript packages**: 9 moderate findings, none high, so this part of the gate passes. The Next.js 16.4.1 command line also reports a known vulnerability. The version was not changed here.

## Decisions for the owner

1. Provide Stripe test-mode keys as repository secrets.
2. Authorise a staging recovery exercise and name an inbox for the email check.
3. Whether customers must approve drawings online before the pilot.
4. The release itself.
