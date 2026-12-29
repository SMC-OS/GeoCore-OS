# Release verification: PRs #80 to #85

29 December 2026. **Verdict: HOLD.** Nothing was merged, deployed or migrated outside a disposable database.

This is an independent re-check of the work described in [ENGINEERING_REPORT.md](ENGINEERING_REPORT.md).
PASS means it was executed and passed. BLOCKED means it could not be run here. NOT EXECUTED means nobody has run it.
"Local" means a disposable Linux container with PostgreSQL 16, Python 3.12 and synthetic data.

## Why HOLD

| # | Release-critical item | Status | Who can clear it |
| --- | --- | --- | --- |
| 1 | Stripe test-mode lifecycle | BLOCKED: no test keys available | Owner |
| 2 | Real inbox delivery | BLOCKED: no inbox or sender | Owner |
| 3 | Staging backup, restore and rollback | BLOCKED: needs authorisation | Owner |
| 4 | `dependency-audit` | FAIL on all six PRs | A fixed Pillow release, plus merging #85 |
| 5 | Acceptance, deploy-candidate and Stripe workflows against this code | NOT EXECUTED: pinned to `f503041` and migration `c7d8e9f0a1b2` | Engineering, after integration |
| 6 | Owner approval of the integration | Outstanding | Owner |

No defect found in this check corrupts money, stock or tenant data.

## Scope limit

The text of the original P1, P2 and P3 master command is not in the repository, and could not be found elsewhere.
Criteria were checked against the requirements table in the engineering report and the plan in
[PR #78](https://github.com/SMC-OS/GeoCore-OS/pull/78). Anything only in the original command has not been traced.

## Repository and stack

`SMC-OS/GeoCore-OS`, default branch `main` at `73ad227`. Integration branch `qa/geocore-closure-20261105` at
`631477bbb1`, which is also the head of [PR #69](https://github.com/SMC-OS/GeoCore-OS/pull/69), a draft marked do not merge.

| PR | Base branch | Head | Backend in CI | frontend, e2e, secret-scan | dependency-audit |
| --- | --- | --- | --- | --- | --- |
| [#80](https://github.com/SMC-OS/GeoCore-OS/pull/80) | `qa/geocore-closure-20261105` | `611bd74ca` | 1,981 passed, 28 skipped | PASS | FAIL |
| [#81](https://github.com/SMC-OS/GeoCore-OS/pull/81) | `feat/stone-estimating-geometry` | `c8126744c` | 2,020 passed, 28 skipped | PASS | FAIL |
| [#82](https://github.com/SMC-OS/GeoCore-OS/pull/82) | `feat/stone-fabrication-control` | `e590d3b04` | 2,048 passed, 28 skipped | PASS | FAIL |
| [#83](https://github.com/SMC-OS/GeoCore-OS/pull/83) | `feat/contractor-finance` | `3cdb01b9d` | 2,051 passed, 28 skipped | PASS | FAIL |
| [#84](https://github.com/SMC-OS/GeoCore-OS/pull/84) | `feat/pilot-readiness` | `2c066db0c` | 2,051 passed, 28 skipped | PASS | FAIL |
| [#85](https://github.com/SMC-OS/GeoCore-OS/pull/85) | `qa/geocore-closure-20261105` | `ea8342c2e` | 1,910 passed, 28 skipped | PASS | FAIL |

`2c066db0c` replaces `3b48887`. It changes one table label and one report line, and fixes the two end-to-end failures on
`3b48887`. CI runs 52381178617 and 52381175527: 77 of 77 end-to-end tests passed. All six PRs are open, draft and unmerged.

## Checks run for this report, on `2c066db0c`

| Check | Result |
| --- | --- |
| Backend suite, in four parts | PASS: 2,048 passed, 0 failed, 3 skipped (need PowerShell; pass in CI) |
| Writer-barrier rehearsal, the 28 tests CI always skips | PASS: 28 of 28 |
| Web unit tests | PASS: 459 of 459 |
| Web and marketing contract tests, 12 files | PASS: 64 of 64 |
| Lint, type-check, production build | PASS. The first build compiled, then stopped on a Next.js security notice; the repeat succeeded |
| Customer-to-payment pilot over HTTP | PASS: 110 of 110 valid checks. One further check called a quote PDF address that does not exist; the portal check below replaces it |
| Customer portal: no internal cost, and no whole-quote invoice on a staged job | PASS |
| Role matrix and isolation script | PASS: 95 of 95 |
| Backup and restore drill, database and files | PASS: 64 tables, 1,539 rows, 4 files; 3.4 s in total |
| Upload integrity | PASS: no missing, orphaned or altered file |
| Phone flows by touch (iPhone 13 size) | PASS: 22 of 22 |
| 27 pages and all 10 job tabs at 375, 390, 768, 1280 and 1440 px | PASS: 235 checks, no sideways overflow |
| WCAG A and AA rules, light and dark, at 390 px | New screens: nothing found. Existing screens: see defects 6 and 7 |
| Keyboard focus, first 25 stops on each page | PASS. Job tabs were not covered |
| Screen reader | NOT EXECUTED |
| #85 merged onto #84, suites that read PDFs, pypdf 7.2.0 | PASS: 48 passed. The full suite was not run on this combination |
| `main` merged onto #84 and #85 | No conflicts. Not tested further |

## Pilot scenario

A synthetic kitchen went from customer to final payment. Every figure matched the expectation written down beforehand,
and was reconciled again with direct SQL.

| Figure | Value |
| --- | --- |
| Slabs estimated, reserved and used | 3 |
| Contract, invoiced and received, with VAT | £5,311.80 |
| Actual cost | £2,499.10 |
| Profit and margin | £1,927.40, 43.54% |
| Paid to supplier | £1,566.00 |
| Net cash | £3,745.80 |

It also covered manual pricing (a blank price invents nothing and cannot be sent), supplier quotes, purchase and receipt,
drawing revisions, slab reservation, a variation, stage invoices, a credit note and a refund. Eight simultaneous requests
could not double-issue, double-draft, double-pay or double-reserve. A second company got 404 and an anonymous caller
401 or 403 on 25 endpoints. Staff without authority got 403 on six finance operations.

## Requirements

| Requirement | Result | Note |
| --- | --- | --- |
| P1 geometry, manual pricing, hidden costs, slab estimate labelled as an estimate | PASS | |
| P1 drawing revisions, comparison and change review | PASS | Revision and review were driven on a phone. Comparison has API and component tests only |
| P1 customer approves drawings online | NOT BUILT | Staff record the decision with evidence |
| P1 slab allocation, purchasing, receipts, no autonomous buying | PASS | |
| P2 position, stages, credits, refunds, alerts, overview, export | PASS | |
| P2 concurrency, retries, tenant isolation and roles | PASS | |
| P3 pilot journey, demo data, guides | PASS | |
| P3 local recovery | PASS | Does not stand in for staging |
| P3 Stripe, real email, staging recovery | BLOCKED | 99 mocked billing tests pass; they are not a substitute |
| P3 accessibility | PARTIAL | Screen reader not executed; two issues on existing pages |
| PR #78: crew time entries with approval | NOT BUILT | Labour is entered as a cost. Decide whether the pilot needs it |

## Defects still open

| # | Severity | Defect | Origin |
| --- | --- | --- | --- |
| 1 | High, rollback only | An older build will not start on the upgraded database. See Rollback | This stack, by design |
| 2 | Medium | A finished job still shows customers "Booked" in the portal. `Project.status` is set at handover and never follows the workflow | Existing |
| 3 | Medium | Next.js 16.4.1 has seven moderate advisories, fixed in 16.4.5. The code has no edge routes, `use cache` or `unstable_cache`, which rules out five. The image-optimiser one (GHSA-7qx7-33qx-rqx2) and the self-hosted response one (GHSA-pc58-hwjq-p385) need the upgrade or a closer look | Existing |
| 4 | Low | From midnight to 1 am in British Summer Time, a payment dated today is refused, because the server compares with the UTC date. Reproduced with a date one day ahead: 409 | #82 |
| 5 | Low | The invoice prefix field in Settings has a pattern browsers reject, so its browser-side check does nothing | Existing |
| 6 | Low | Links inside text on login, signup and privacy controls differ by colour only (1.92:1, needs 3:1) | Existing |
| 7 | Low | One small label on the pricing page has 3.63:1 contrast, needs 4.5:1 | Existing |
| 8 | Low | Development tools include two critical advisories, `cross-spawn` (Windows) and `vite` (exposed dev server). CI audits production packages only | Existing |

## Pillow advisory

| Question | Answer |
| --- | --- |
| Identifier | CVE-2026-137940, GHSA-rr9w-vmjp-9cg9 |
| Fault | `ImageMath` integer division or modulo of the lowest 32-bit value by -1 kills the process. Denial of service only |
| Affected | 13.0.0, which GeoCore pins, and the 12.0.0 and 12.1.0 releases checked |
| Fixed release | None on PyPI. The fix is merged upstream (python-pillow/Pillow pull request 10641) but not released |
| Reproduced | Yes, on the installed package |
| Reachable in GeoCore | Not in current code. Only ReportLab uses Pillow. Neither it nor GeoCore refers to `ImageMath`, and starting the app does not load it |

| Option | Assessment |
| --- | --- |
| Stay on 13.0.0, keep the check red, upgrade on release | **Recommended** |
| Written owner exception for this one identifier, with an end date | Acceptable if the red check would hide a new problem |
| Downgrade | Rejected: older releases checked are affected too, and carry other advisories |
| Build a patched package | Possible, but GeoCore would own its supply chain and upkeep |

**Owner decision, 29 December 2026: keep the audit red until a fixed Pillow is released.** No exception is in place.

The audit was not suppressed. [#85](https://github.com/SMC-OS/GeoCore-OS/pull/85) clears the pypdf finding
(CVE-2026-150312). With it applied, Pillow is the only Python finding left, so the check stays red.

## Windows-only failures

Baseline on Windows at `631477b`: 1,904 passed, 5 failed, 1 collection error. Linux CI on the same commit: 1,910 passed, 0 failed.

- **Collection error: confirmed.** `tests/test_writer_barrier_rehearsal.py` imports `pwd`, which Windows does not have. Linux CI collects the file but skips its 28 tests, so CI alone never proved them. They were run here and pass.
- **Five failures: platform-only, exact names inferred.** Linux has no failures at all. The five are most likely `tests/test_qa_restore_pin.py`, which has exactly five tests that all call `bash`. The Windows run did not record the names.

## Migrations

| Order | Revision | PR | Changes |
| --- | --- | --- | --- |
| Base | `c7d8e9f0a1b2` | | |
| 1 | `d8e9f0a1b2c3` | #80 | Stone estimates; payment schedule on quotes |
| 2 | `e9f0a1b2c3d4` | #81 | Drawings, slabs, supplier quotes; rejected quantities; drawings gate on stone jobs |
| 3 | `f0a1b2c3d4e5` | #82 | Customer invoices, supplier invoices, payments |

Each upgrade, downgrade and second upgrade gave identical schemas. `alembic check` reports 18 differences from the
models, the same 18 before and after this stack: they are existing drift. **The container upgrades the database when it
starts, so deploying is migrating.**

## Merge order, once approved

Use merge commits, not squash: squashing one PR makes the next ones conflict.

1. Record a backup and its restore test for the target environment.
2. Confirm in Railway which branch deploys staging. The production runbook says `main`; PR #69 says `fix/launch-quote-repeat-save-20261031`.
3. Merge #85 into `qa/geocore-closure-20261105`.
4. Merge #80 into the same branch, then change the base of #81 to it.
5. Repeat for #81, #82, #83 and #84: change the base, wait for CI, merge.
6. Run full CI on the result, and re-pin the QA workflows to its SHA and to `f0a1b2c3d4e5`. This is the first time all six run together.
7. Run staging recovery, Stripe and email checks on that SHA.
8. Treat [#69](https://github.com/SMC-OS/GeoCore-OS/pull/69), [#68](https://github.com/SMC-OS/GeoCore-OS/pull/68) and production as separate approvals.

Merging into the integration branch starts a public smoke workflow. No deployment workflow listens to it. It also adds
all this work to #69, so evidence gathered for #69 at `631477b` no longer covers it.

## Rollback

**Redeploying the previous version is not enough.** Both effects were reproduced on an upgraded database:

- the previous version stops at start-up: `Can't locate revision identified by 'f0a1b2c3d4e5'`;
- if started without that step, it fails when a stone job reaches fabrication.

1. Stop writes and take a backup of the database and uploads together.
2. Export invoices and payments. **The downgrade deletes all invoices, payments, drawings, slabs, supplier quotes and estimates recorded since the upgrade.**
3. Using the **new** version's image, run `alembic downgrade c7d8e9f0a1b2`. The old image does not contain these migrations.
4. Deploy the previous version and check sign-in, a quote and a job.

Rehearsed on a copy of the pilot data: 0.6 s, no rows lost from any earlier table, the previous version worked, and the
upgrade could be reapplied. Once real invoices exist, prefer fixing forward.

If only the code is not yet deployed, reverting the merge commits newest first is enough.

## Disk clean-up

The owner's computer was not reachable, so nothing there was measured or deleted. These can be rebuilt:

| Safe once no process is using them | Rebuild with |
| --- | --- |
| `apps/*/.next` (129 MB here) | `pnpm build` |
| `node_modules` (776 MB here), in worktrees not in use | `pnpm install` |
| `__pycache__`, `.pytest_cache`, `test-results`, `playwright-report` | Automatic |
| pnpm store, pip cache, old Playwright browsers | Downloaded again |

Keep unless the owner approves: `.env` files, uploads, database volumes and dumps, recovery evidence, and every Git
worktree until `git status` and unpushed commits have been checked in it.
