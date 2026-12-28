import type { ShapeType, TakeoffSpec, Unit } from "@/types/stone";

/** What the take-off form holds: the text the user typed. All measuring is
 * done by the server; this file only translates to and from its format. */
export interface MaterialDraft {
  key: string;
  name: string;
  finish: string;
  thickness_mm: string;
  slab_length_mm: string;
  slab_width_mm: string;
  waste_percent: string;
}
export interface EdgeDraft { profile: string; sides: string[]; length: string }
export interface CutoutDraft { kind: string; round: boolean; length: string; width: string; diameter: string; quantity: string }
export interface PieceDraft {
  key: string;
  label: string;
  kind: string;
  material: string;
  quantity: string;
  shape: ShapeType;
  dims: Record<string, string>;
  /** Polygon corners, one "x, y" per line. */
  points: string;
  edges: EdgeDraft[];
  mitred: string[];
  returns: Array<{ side: string; drop: string }>;
  cutouts: CutoutDraft[];
  corners: Array<{ radius: string; count: string }>;
  grooveCount: string;
  grooveLength: string;
  onePiece: boolean;
  grainLocked: boolean;
}
export interface TakeoffDraft {
  unit: Unit;
  materials: MaterialDraft[];
  pieces: PieceDraft[];
  /** Server fields this form does not show, kept so that saving never drops them. */
  rest: Record<string, unknown>;
}

export const PIECE_KINDS: Record<string, string> = {
  worktop: "Worktop", island: "Island", peninsula: "Peninsula", waterfall_panel: "Waterfall panel", splashback: "Splashback",
  upstand: "Upstand", sill: "Sill", vanity_top: "Vanity top", stair_tread: "Stair tread", stair_riser: "Stair riser",
  hearth: "Hearth", fireplace_panel: "Fireplace panel", mantel: "Mantel", other: "Other",
};
export const CUTOUT_KINDS: Record<string, string> = {
  sink_undermount: "Undermount sink", sink_inset: "Inset sink", hob: "Hob", tap: "Tap hole", socket: "Socket", other: "Other",
};
export const SHAPES: Record<ShapeType, { label: string; fields: Array<[string, string]>; sides: Array<[string, string]> }> = {
  rectangle: { label: "Straight", fields: [["length", "Length"], ["width", "Depth"]], sides: [["front", "Front"], ["back", "Back"], ["left", "Left"], ["right", "Right"]] },
  l_shape: {
    label: "L-shape",
    fields: [["length_a", "Run A length"], ["depth_a", "Run A depth"], ["length_b", "Run B length"], ["depth_b", "Run B depth"]],
    sides: [["front_a", "Front A"], ["front_b", "Front B"], ["back_a", "Back A"], ["back_b", "Back B"], ["end_a", "End A"], ["end_b", "End B"]],
  },
  u_shape: {
    label: "U-shape",
    fields: [["length", "Back run length"], ["depth", "Back run depth"], ["left_length", "Left run length"], ["left_depth", "Left run depth"],
      ["right_length", "Right run length"], ["right_depth", "Right run depth"]],
    sides: [["front", "Front"], ["left_front", "Left front"], ["right_front", "Right front"], ["back", "Back"], ["left_back", "Left back"],
      ["right_back", "Right back"], ["left_end", "Left end"], ["right_end", "Right end"]],
  },
  polygon: { label: "Irregular", fields: [], sides: [] },
  circle: { label: "Round", fields: [["diameter", "Diameter"]], sides: [["perimeter", "All round"]] },
  ellipse: { label: "Oval", fields: [["length", "Length"], ["width", "Width"]], sides: [["perimeter", "All round"]] },
};

let made = 0;
const nextKey = (prefix: string) => `${prefix}-${Date.now().toString(36)}-${(made += 1)}`;

export const newMaterial = (): MaterialDraft => ({
  key: nextKey("m"), name: "", finish: "", thickness_mm: "", slab_length_mm: "", slab_width_mm: "", waste_percent: "15",
});
export const newPiece = (material: string): PieceDraft => ({
  key: nextKey("p"), label: "", kind: "worktop", material, quantity: "1", shape: "rectangle", dims: {}, points: "", edges: [], mitred: [],
  returns: [], cutouts: [], corners: [], grooveCount: "", grooveLength: "", onePiece: false, grainLocked: false,
});
export function newTakeoff(): TakeoffDraft {
  const material = newMaterial();
  return { unit: "mm", materials: [material], pieces: [newPiece(material.key)], rest: {} };
}

const corners = (points: string) =>
  points.split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
    const [x = "", y = ""] = line.split(/[,;\s]+/);
    return { x, y };
  });

export function sidesOf(piece: PieceDraft): Array<[string, string]> {
  if (piece.shape !== "polygon") return SHAPES[piece.shape].sides;
  return corners(piece.points).map((_, i) => [`side_${i + 1}`, `Side ${i + 1}`]);
}

export function toSpec(draft: TakeoffDraft): TakeoffSpec {
  return {
    ...draft.rest,
    unit: draft.unit,
    materials: draft.materials.map((m) => ({ ...m, name: m.name.trim(), finish: m.finish.trim() || null })),
    pieces: draft.pieces.map((p) => {
      // A side ticked before the shape was changed no longer exists.
      const known = new Set(sidesOf(p).map(([side]) => side));
      return {
        key: p.key,
        label: p.label.trim(),
        kind: p.kind,
        material: p.material,
        quantity: Number(p.quantity),
        shape: p.shape === "polygon"
          ? { type: p.shape, points: corners(p.points) }
          : { type: p.shape, ...Object.fromEntries(SHAPES[p.shape].fields.map(([name]) => [name, p.dims[name] ?? ""])) },
        edges: p.edges
          .map((e) => (e.length ? { profile: e.profile, length: e.length } : { profile: e.profile, sides: e.sides.filter((s) => known.has(s)) }))
          .filter((e) => !("sides" in e) || e.sides!.length > 0),
        mitred_sides: p.mitred.filter((s) => known.has(s)),
        returns: p.returns.filter((r) => known.has(r.side)),
        cutouts: p.cutouts.map((c) => ({
          kind: c.kind, quantity: Number(c.quantity), ...(c.round ? { diameter: c.diameter } : { length: c.length, width: c.width }),
        })),
        rounded_corners: p.corners.map((c) => ({ radius: c.radius, count: Number(c.count) })),
        grooves: p.grooveCount ? { count: Number(p.grooveCount), length: p.grooveLength } : null,
        one_piece: p.onePiece,
        grain_locked: p.grainLocked,
      };
    }),
  };
}

const text = (value: unknown) => (value === null || value === undefined ? "" : String(value));
type Loose = Record<string, unknown>;
const list = (value: unknown) => (Array.isArray(value) ? (value as Loose[]) : []);

export function fromSpec(spec: TakeoffSpec): TakeoffDraft {
  const { unit, materials, pieces, ...rest } = spec;
  return {
    unit: unit ?? "mm",
    rest,
    materials: materials.map((m) => ({
      key: text(m.key), name: text(m.name), finish: text(m.finish), thickness_mm: text(m.thickness_mm),
      slab_length_mm: text(m.slab_length_mm), slab_width_mm: text(m.slab_width_mm), waste_percent: text(m.waste_percent),
    })),
    pieces: pieces.map((p) => {
      const { type, points, ...dims } = p.shape as Loose & { type: ShapeType };
      const grooves = p.grooves as Loose | null;
      return {
        key: text(p.key), label: text(p.label), kind: text(p.kind), material: text(p.material), quantity: text(p.quantity), shape: type,
        dims: Object.fromEntries(Object.entries(dims).map(([k, v]) => [k, text(v)])),
        points: list(points).map((q) => `${text(q.x)}, ${text(q.y)}`).join("\n"),
        edges: list(p.edges).map((e) => ({ profile: text(e.profile), sides: (e.sides as string[] | null) ?? [], length: text(e.length) })),
        mitred: (p.mitred_sides as string[] | undefined) ?? [],
        returns: list(p.returns).map((r) => ({ side: text(r.side), drop: text(r.drop) })),
        cutouts: list(p.cutouts).map((c) => ({
          kind: text(c.kind), round: Boolean(c.diameter), length: text(c.length), width: text(c.width), diameter: text(c.diameter), quantity: text(c.quantity),
        })),
        corners: list(p.rounded_corners).map((c) => ({ radius: text(c.radius), count: text(c.count) })),
        grooveCount: text(grooves?.count), grooveLength: text(grooves?.length),
        onePiece: Boolean(p.one_piece), grainLocked: Boolean(p.grain_locked),
      };
    }),
  };
}

/** For amounts that arrive as exact strings. Unknown is said, never shown as 0. */
export function amount(value: string | null | undefined, currency = "GBP"): string {
  if (value === null || value === undefined) return "Unknown";
  return new Intl.NumberFormat("en-GB", { style: "currency", currency, minimumFractionDigits: 2 }).format(Number(value));
}
