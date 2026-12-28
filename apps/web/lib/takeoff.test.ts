import { describe, expect, it } from "vitest";

import { ApiError, problemText } from "./api";
import { amount, fromSpec, newTakeoff, toSpec } from "./takeoff";

const saved = {
  unit: "mm" as const, kerf_mm: "4", slab_trim_mm: "20",
  materials: [{ key: "q", name: "Synthetic Quartz", finish: "polished", thickness_mm: "20", slab_length_mm: "3200", slab_width_mm: "1600", waste_percent: "15" }],
  pieces: [
    { key: "run", label: "Main", kind: "worktop", material: "q", quantity: 1, shape: { type: "l_shape", length_a: "3000", depth_a: "600", length_b: "2400", depth_b: "600" },
      edges: [{ profile: "polished", sides: ["front_a", "front_b"], length: null }, { profile: "bullnose", sides: null, length: "750" }], mitred_sides: [], returns: [{ side: "end_a", drop: "60" }],
      cutouts: [{ kind: "sink_undermount", quantity: 1, length: "540", width: "440", diameter: null, polished: true }, { kind: "tap", quantity: 2, length: null, width: null, diameter: "35", polished: false }],
      rounded_corners: [{ radius: "50", count: 2 }], grooves: { count: 5, length: "400" }, one_piece: false, grain_locked: true },
    { key: "odd", label: "Hearth", kind: "hearth", material: "q", quantity: 1, shape: { type: "polygon", points: [{ x: "0", y: "0" }, { x: "900", y: "0" }, { x: "700", y: "500" }] },
      edges: [{ profile: "polished", sides: ["side_1"], length: null }], mitred_sides: ["side_2"], returns: [], cutouts: [], rounded_corners: [], grooves: null, one_piece: false, grain_locked: false },
  ],
};

describe("take-off form", () => {
  it("opens and saves a take-off without losing any measurement", () => {
    const again = toSpec(fromSpec(saved));
    expect(again).toMatchObject({ unit: "mm", kerf_mm: "4", slab_trim_mm: "20", materials: saved.materials });
    expect(again.pieces[0]).toMatchObject({
      shape: saved.pieces[0].shape, grain_locked: true, grooves: { count: 5, length: "400" }, rounded_corners: [{ radius: "50", count: 2 }], returns: [{ side: "end_a", drop: "60" }],
      edges: [{ profile: "polished", sides: ["front_a", "front_b"] }, { profile: "bullnose", length: "750" }],
      cutouts: [{ kind: "sink_undermount", length: "540", width: "440" }, { kind: "tap", diameter: "35", quantity: 2 }],
    });
    expect(again.pieces[1]).toMatchObject({ shape: saved.pieces[1].shape, mitred_sides: ["side_2"], edges: [{ sides: ["side_1"] }] });
  });

  it("drops sides that the new shape does not have", () => {
    const draft = fromSpec(saved);
    draft.pieces[0] = { ...draft.pieces[0], shape: "rectangle", dims: { length: "1000", width: "600" }, mitred: ["left", "end_b"] };
    expect(toSpec(draft).pieces[0]).toMatchObject({ mitred_sides: ["left"], returns: [], edges: [{ profile: "bullnose", length: "750" }], shape: { type: "rectangle", length: "1000", width: "600" } });
  });

  it("never suggests a slab size or a material", () => {
    const [material] = newTakeoff().materials;
    expect([material.name, material.slab_length_mm, material.slab_width_mm, material.thickness_mm]).toEqual(["", "", "", ""]);
  });
});

describe("what the user is told", () => {
  it("says an unknown amount is unknown, not zero", () => {
    expect(amount(null)).toBe("Unknown");
    expect(amount("0.00")).toBe("£0.00");
    expect(amount("5095.80")).toBe("£5,095.80");
  });

  it("uses the server's own explanation", () => {
    expect(problemText(new ApiError("x", 409, "Already paid"), "f")).toBe("Already paid");
    expect(problemText(new ApiError("x", 422, null, { detail: [{ loc: ["body"], msg: "Value error, The side runs overlap" }] }), "f")).toBe("The side runs overlap");
    expect(problemText(new ApiError("x", 422, null, { detail: [{ loc: ["body", "pieces", 0, "label"], msg: "Field required" }] }), "f")).toBe("label: Field required");
    expect(problemText(new ApiError("x", 422, null, { detail: { message: "Complete settings.", missing: ["VAT number"] } }), "f")).toBe("Complete settings. Missing: VAT number.");
    expect(problemText(new Error("boom"), "f")).toBe("f");
  });
});
