import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ProjectDrawing } from "@/types/stone";

const compare = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", async () => ({ ...(await vi.importActual<typeof import("@/lib/api")>("@/lib/api")), api: { compareDrawingRevisions: compare } }));
import { CompareRevisions, quantityLabel } from "./CompareRevisions";

const revision = (number: number) => ({ id: `r${number}`, number, takeoff: { materials: [{ key: "q", name: "Quartz" }], pieces: [{ key: "run", label: "Sink run" }] } });
const drawing = (...numbers: number[]) => ({ id: "d", title: "Kitchen", revisions: numbers.map(revision) }) as unknown as ProjectDrawing;

describe("CompareRevisions", () => {
  afterEach(cleanup);

  it("shows what changed in plain words", async () => {
    compare.mockResolvedValue({ changes: [{ quantity: "material.q.estimated_slabs", before: 2, after: 3 }], pieces_added: [], pieces_removed: [], pieces_changed: ["run"], quantities_changed: true });
    render(<CompareRevisions drawing={drawing(1, 2)} />);
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "1" } });
    expect(compare).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2" } });
    expect(await screen.findByText("Estimated slabs, Quartz")).toBeInTheDocument();
    expect(screen.getByText("Changed: Sink run")).toBeInTheDocument();
    expect(compare).toHaveBeenCalledWith("d", "1", "2");
  });

  it("needs two measured revisions", () => {
    const { container } = render(<CompareRevisions drawing={drawing(1)} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("names every kind of quantity", () => {
    expect(quantityLabel("mitre_lm")).toBe("Mitre (m)");
    expect(quantityLabel("edges_lm.polished")).toBe("Polished edge (m)");
    expect(quantityLabel("cutouts.hob")).toBe("Hob cut-outs");
    expect(quantityLabel("material.q.gross_area_m2", { q: "Quartz" })).toBe("Gross area (m²), Quartz");
  });
});
