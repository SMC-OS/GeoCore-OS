import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ProjectPosition } from "@/types/finance";

const mocks = vi.hoisted(() => ({ approver: true, position: vi.fn(), pay: vi.fn(), invoice: vi.fn(), draft: vi.fn() }));
vi.mock("@/components/auth/AuthProvider", () => ({ useAuth: () => ({ canApproveFinancials: mocks.approver }) }));
vi.mock("@/lib/api", async () => ({
  ...(await vi.importActual<typeof import("@/lib/api")>("@/lib/api")),
  api: { getProjectPosition: mocks.position, recordPayment: mocks.pay, actOnInvoice: mocks.invoice, draftInvoice: mocks.draft },
}));
import { ApiError } from "@/lib/api";
import { ProjectMoneyPanel } from "./ProjectMoneyPanel";

const invoice = { id: "inv-1", quote_id: null, number: "SYN-000001", description: "Deposit", due_date: "2026-01-01", net: "100.00", vat: "20.00", total: "120.00", credited: "0.00", paid: "0.00", balance: "120.00", overdue: true };
const position = {
  project_id: "p", currency: "GBP", contract: { original: null, variations: { net: "0", vat: "0", total: "0" }, variation_count: 0, revised: { net: "1000.00", vat: "200.00", total: "1200.00" } },
  sales: { invoiced_net: "100.00", invoiced_total: "120.00", received: "0.00", outstanding: "120.00", owed_to_customer: "0.00", overdue: "120.00", still_to_invoice: "900.00" },
  costs: { estimated: null, budgeted: "0.00", committed: "0.00", incurred: "50.00", paid: "0.00", owed_to_suppliers: "0.00", forecast: null, remaining: null, variance: null, categories: [] },
  profit: { estimated: { profit: null, margin_percent: null }, forecast: { profit: null, margin_percent: null }, to_date: { profit: null, margin_percent: null } },
  cash: { received: "0", paid: "0", net: "0" }, complete: false, missing: ["No estimated cost is recorded"], invoices: [invoice], cost_lines: [],
  drafts: [{ id: "d-1", description: "Before fitting", net: "50.00", vat: "10.00", total: "60.00" }], credit_notes: [], supplier_invoices: [], payments: [], stages: [], variations: [],
  alerts: [{ code: "customer_overdue", severity: "high", title: "Customer payment overdue", project_id: "p", project: "Job", currency: "GBP", trigger: "SYN-000001 is overdue", calculation: "120.00 - 0.00 = 120.00", records: [], missing: [], action: "Contact the customer" }],
} as unknown as ProjectPosition;

describe("ProjectMoneyPanel", () => {
  beforeEach(() => { vi.clearAllMocks(); mocks.approver = true; mocks.position.mockResolvedValue(position); });
  afterEach(cleanup);

  it("says what is not known and explains each alert", async () => {
    render(<ProjectMoneyPanel projectId="p" />);
    const profit = (await screen.findByText("Forecast profit")).parentElement!;
    expect(within(profit).getByText("Unknown")).toBeInTheDocument();
    expect(screen.getByText("No estimated cost is recorded")).toBeInTheDocument();
    expect(screen.getByText("120.00 - 0.00 = 120.00")).toBeInTheDocument();
  });

  it("sends the same key again when a payment is retried after an error", async () => {
    mocks.pay.mockRejectedValueOnce(new ApiError("x", 0)).mockResolvedValueOnce({ position });
    render(<ProjectMoneyPanel projectId="p" />);
    fireEvent.click(await screen.findByRole("button", { name: "Record payment" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be reached");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(mocks.pay).toHaveBeenCalledTimes(2));
    const [first, second] = mocks.pay.mock.calls.map((c) => c[1]);
    expect(first).toMatchObject({ customer_invoice_id: "inv-1", kind: "payment", amount: "120.00" });
    expect(second.idempotency_key).toBe(first.idempotency_key);
  });

  it("reloads when the cost ledger changes", async () => {
    const { rerender } = render(<ProjectMoneyPanel projectId="p" refresh={0} />);
    await screen.findByText("Forecast profit");
    rerender(<ProjectMoneyPanel projectId="p" refresh={1} />);
    await waitFor(() => expect(mocks.position).toHaveBeenCalledTimes(2));
  });

  it("offers issuing and payments only to someone who can approve money", async () => {
    mocks.approver = false;
    render(<ProjectMoneyPanel projectId="p" />);
    await screen.findByText("Waiting for approval");
    for (const name of ["Issue", "Record payment", "Credit"]) expect(screen.queryByRole("button", { name })).toBeNull();
  });
});
