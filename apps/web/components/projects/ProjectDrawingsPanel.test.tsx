import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ approver: true, drawings: vi.fn(), ready: vi.fn(), act: vi.fn() }));
vi.mock("@/components/auth/AuthProvider", () => ({ useAuth: () => ({ canApproveFinancials: mocks.approver }) }));
vi.mock("@/lib/api", async () => ({
  ...(await vi.importActual<typeof import("@/lib/api")>("@/lib/api")),
  api: { getProjectDrawings: mocks.drawings, getFabricationReadiness: mocks.ready, getSlabReconciliation: () => Promise.resolve({ basis: "", materials: [] }), actOnDrawing: mocks.act },
}));
import { ProjectDrawingsPanel } from "./ProjectDrawingsPanel";

const revision = (number: number, status: string, extra = {}) => ({
  id: `r${number}`, number, status, spec: null, takeoff: null, change_summary: null, internal_notes: null, original_filename: null, impact: null,
  review_status: "not_required", review_outcome: null, review_note: null, created_at: "2026-12-01T00:00:00Z", decisions: [], ...extra,
});
const show = (...revisions: unknown[]) => mocks.drawings.mockResolvedValue([{ id: "d", title: "Kitchen", readiness: {}, revisions }]);

describe("ProjectDrawingsPanel", () => {
  beforeEach(() => { vi.clearAllMocks(); mocks.approver = true; mocks.ready.mockResolvedValue({ ready: false, blockers: ["Kitchen: no approved drawing"] }); mocks.act.mockResolvedValue({}); });
  afterEach(cleanup);

  it("keeps the production drawing in view while a revision waits", async () => {
    show(revision(1, "approved"), revision(2, "submitted"));
    render(<ProjectDrawingsPanel projectId="p" />);
    expect(await screen.findByText("Production drawing")).toBeInTheDocument();
    expect(screen.getByText("Waiting for approval")).toBeInTheDocument();
    expect(screen.getByText("Kitchen: no approved drawing")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New revision" })).toBeNull();
  });

  it("asks for the evidence of a customer decision", async () => {
    show(revision(1, "submitted"));
    render(<ProjectDrawingsPanel projectId="p" />);
    fireEvent.click(await screen.findByRole("button", { name: "Record customer decision" }));
    fireEvent.change(screen.getByLabelText("Who decided"), { target: { value: "Synthetic Customer" } });
    expect(screen.getByLabelText("How they told you")).toBeRequired();
    fireEvent.change(screen.getByLabelText("How they told you"), { target: { value: "Signed copy" } });
    fireEvent.click(screen.getByRole("button", { name: "Record" }));
    await waitFor(() => expect(mocks.act).toHaveBeenCalledWith("r1", "customer-decision", { party: "customer", decision: "approved", decided_by_name: "Synthetic Customer", evidence: "Signed copy" }));
  });

  it("does not let staff approve for production", async () => {
    mocks.approver = false;
    show(revision(1, "submitted"));
    render(<ProjectDrawingsPanel projectId="p" />);
    await screen.findByText("Waiting for approval");
    expect(screen.queryByRole("button", { name: "Approve for production" })).toBeNull();
  });
});
