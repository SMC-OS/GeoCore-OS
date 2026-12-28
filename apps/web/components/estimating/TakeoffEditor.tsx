"use client";

import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { Checkbox, Field, Input, Select, Textarea } from "@/components/ui/Field";
import { PlusIcon, TrashIcon } from "@/components/ui/icons";
import {
  CUTOUT_KINDS, PIECE_KINDS, SHAPES, newMaterial, newPiece, sidesOf,
  type MaterialDraft, type PieceDraft, type TakeoffDraft,
} from "@/lib/takeoff";
import type { ShapeType, Unit } from "@/types/stone";

function Remove({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <Button variant="ghost" size="icon" aria-label={label} onClick={onClick}>
      <TrashIcon className="h-4 w-4" />
    </Button>
  );
}

function Num({ id, label, value, onChange, step = "any", className, hint }: {
  id: string; label: string; value: string; onChange: (value: string) => void; step?: string; className?: string; hint?: string;
}) {
  return (
    <Field label={label} htmlFor={id} className={className} hint={hint}>
      <Input id={id} type="number" inputMode="decimal" min="0" step={step} value={value} onChange={(e) => onChange(e.target.value)} aria-describedby={hint ? `${id}-hint` : undefined} />
    </Field>
  );
}

function Sides({ legend, options, value, onChange }: { legend: string; options: Array<[string, string]>; value: string[]; onChange: (value: string[]) => void }) {
  return (
    <fieldset className="min-w-0">
      <legend className="text-sm font-medium text-foreground">{legend}</legend>
      <div className="mt-1.5 flex flex-wrap gap-x-5 gap-y-2">
        {options.map(([side, label]) => (
          <Checkbox key={side} label={label} checked={value.includes(side)}
            onChange={(e) => onChange(e.target.checked ? [...value, side] : value.filter((s) => s !== side))} />
        ))}
        {options.length === 0 && <p className="text-sm text-muted">Enter the corners first.</p>}
      </div>
    </fieldset>
  );
}

function PieceFields({ piece, unit, materials, onChange, onRemove }: {
  piece: PieceDraft; unit: Unit; materials: MaterialDraft[]; onChange: (piece: PieceDraft) => void; onRemove?: () => void;
}) {
  const set = (change: Partial<PieceDraft>) => onChange({ ...piece, ...change });
  const id = (name: string) => `${piece.key}-${name}`;
  const sides = sidesOf(piece);
  /** Replace, or with `null` remove, one row of one of the piece's lists. */
  const row = <K extends "edges" | "cutouts" | "returns" | "corners">(name: K, index: number, change: Partial<PieceDraft[K][number]> | null) =>
    set({ [name]: change === null ? piece[name].filter((_, i) => i !== index) : piece[name].map((r, i) => (i === index ? { ...r, ...change } : r)) } as Partial<PieceDraft>);

  return (
    <li className="rounded-xl border border-border p-4">
      <div className="flex items-start justify-between gap-3">
        <h3 className="text-sm font-semibold text-foreground">{piece.label || PIECE_KINDS[piece.kind]}</h3>
        {onRemove && <Remove label={`Remove ${piece.label || "piece"}`} onClick={onRemove} />}
      </div>
      <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Name" htmlFor={id("label")} required>
          <Input id={id("label")} required value={piece.label} placeholder="e.g. Sink run" onChange={(e) => set({ label: e.target.value })} />
        </Field>
        <Field label="Type" htmlFor={id("kind")}>
          <Select id={id("kind")} value={piece.kind} onChange={(e) => set({ kind: e.target.value })}>
            {Object.entries(PIECE_KINDS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </Select>
        </Field>
        <Field label="Shape" htmlFor={id("shape")}>
          <Select id={id("shape")} value={piece.shape} onChange={(e) => set({ shape: e.target.value as ShapeType })}>
            {Object.entries(SHAPES).map(([key, shape]) => <option key={key} value={key}>{shape.label}</option>)}
          </Select>
        </Field>
        <Num id={id("quantity")} label="How many" step="1" value={piece.quantity} onChange={(quantity) => set({ quantity })} />
        {SHAPES[piece.shape].fields.map(([name, label]) => (
          <Num key={name} id={id(name)} label={`${label} (${unit})`} value={piece.dims[name] ?? ""} onChange={(v) => set({ dims: { ...piece.dims, [name]: v } })} />
        ))}
        {materials.length > 1 && (
          <Field label="Material" htmlFor={id("material")}>
            <Select id={id("material")} value={piece.material} onChange={(e) => set({ material: e.target.value })}>
              {materials.map((m, i) => <option key={m.key} value={m.key}>{m.name || `Material ${i + 1}`}</option>)}
            </Select>
          </Field>
        )}
      </div>
      {piece.shape === "l_shape" && <p className="mt-2 text-xs text-muted">Measure both runs into the corner, along the wall.</p>}
      {piece.shape === "polygon" && (
        <Field label={`Corners (${unit})`} htmlFor={id("points")} className="mt-3" hint="One corner per line as across, down. Go round the shape in order.">
          <Textarea id={id("points")} rows={5} value={piece.points} placeholder={"0, 0\n2400, 0\n2400, 600\n0, 600"} onChange={(e) => set({ points: e.target.value })} aria-describedby={id("points-hint")} />
        </Field>
      )}

      <div className="mt-4 space-y-4">
        {piece.edges.map((edge, i) => (
          <div key={i} className="grid grid-cols-[1fr_auto] items-start gap-3 rounded-lg bg-surface-raised p-3 lg:grid-cols-[12rem_1fr_auto]">
            <Field label="Edge finish" htmlFor={id(`edge-${i}`)}>
              <Input id={id(`edge-${i}`)} value={edge.profile} onChange={(e) => row("edges", i, { profile: e.target.value })} />
            </Field>
            <div className="order-last col-span-2 lg:order-none lg:col-span-1">
              {edge.length
                ? <Num id={id(`edge-length-${i}`)} label={`Measured length (${unit})`} value={edge.length} onChange={(length) => row("edges", i, { length })} />
                : <Sides legend="Finished sides" options={sides} value={edge.sides} onChange={(v) => row("edges", i, { sides: v })} />}
            </div>
            <Remove label="Remove edge finish" onClick={() => row("edges", i, null)} />
          </div>
        ))}
        {piece.cutouts.map((cut, i) => (
          <div key={i} className="grid grid-cols-2 items-end gap-3 rounded-lg bg-surface-raised p-3 lg:grid-cols-[1fr_7rem_1fr_1fr_5rem_auto]">
            <Field label="Cut-out" htmlFor={id(`cut-${i}`)}>
              <Select id={id(`cut-${i}`)} value={cut.kind} onChange={(e) => row("cutouts", i, { kind: e.target.value, round: e.target.value === "tap" || cut.round })}>
                {Object.entries(CUTOUT_KINDS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </Select>
            </Field>
            <Field label="Opening" htmlFor={id(`cut-shape-${i}`)}>
              <Select id={id(`cut-shape-${i}`)} value={cut.round ? "round" : "rect"} onChange={(e) => row("cutouts", i, { round: e.target.value === "round" })}>
                <option value="rect">Square</option><option value="round">Round</option>
              </Select>
            </Field>
            {cut.round
              ? <Num id={id(`cut-d-${i}`)} label={`Diameter (${unit})`} value={cut.diameter} onChange={(diameter) => row("cutouts", i, { diameter })} className="lg:col-span-2" />
              : <>
                  <Num id={id(`cut-l-${i}`)} label={`Length (${unit})`} value={cut.length} onChange={(length) => row("cutouts", i, { length })} />
                  <Num id={id(`cut-w-${i}`)} label={`Width (${unit})`} value={cut.width} onChange={(width) => row("cutouts", i, { width })} />
                </>}
            <Num id={id(`cut-q-${i}`)} label="Count" step="1" value={cut.quantity} onChange={(quantity) => row("cutouts", i, { quantity })} />
            <Remove label="Remove cut-out" onClick={() => row("cutouts", i, null)} />
          </div>
        ))}
        {piece.returns.map((ret, i) => (
          <div key={i} className="grid grid-cols-[1fr_1fr_auto] items-end gap-3 rounded-lg bg-surface-raised p-3">
            <Field label="Mitred return on" htmlFor={id(`ret-${i}`)}>
              <Select id={id(`ret-${i}`)} value={ret.side} onChange={(e) => row("returns", i, { side: e.target.value })}>
                {sides.map(([side, label]) => <option key={side} value={side}>{label}</option>)}
              </Select>
            </Field>
            <Num id={id(`ret-drop-${i}`)} label={`Drop (${unit})`} value={ret.drop} onChange={(drop) => row("returns", i, { drop })} />
            <Remove label="Remove mitred return" onClick={() => row("returns", i, null)} />
          </div>
        ))}
        {piece.corners.map((corner, i) => (
          <div key={i} className="grid grid-cols-[1fr_1fr_auto] items-end gap-3 rounded-lg bg-surface-raised p-3">
            <Num id={id(`rad-${i}`)} label={`Corner radius (${unit})`} value={corner.radius} onChange={(radius) => row("corners", i, { radius })} />
            <Num id={id(`rad-n-${i}`)} label="Corners" step="1" value={corner.count} onChange={(count) => row("corners", i, { count })} />
            <Remove label="Remove rounded corners" onClick={() => row("corners", i, null)} />
          </div>
        ))}
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" onClick={() => set({ edges: [...piece.edges, { profile: "polished", sides: [], length: "" }] })}><PlusIcon className="h-4 w-4" />Edge finish</Button>
          <Button variant="outline" size="sm" onClick={() => set({ cutouts: [...piece.cutouts, { kind: "sink_undermount", round: false, length: "", width: "", diameter: "", quantity: "1" }] })}><PlusIcon className="h-4 w-4" />Cut-out</Button>
          <Button variant="outline" size="sm" disabled={!sides.length} onClick={() => set({ returns: [...piece.returns, { side: sides[0][0], drop: "" }] })}><PlusIcon className="h-4 w-4" />Mitred return</Button>
          <Button variant="outline" size="sm" onClick={() => set({ corners: [...piece.corners, { radius: "", count: "1" }] })}><PlusIcon className="h-4 w-4" />Rounded corners</Button>
        </div>
        <details className="rounded-lg border border-border px-3 py-2">
          <summary className="cursor-pointer text-sm font-medium text-foreground">Mitres to another piece, drainage grooves and grain</summary>
          <div className="mt-3 space-y-4 pb-2">
            <Sides legend="Sides mitred to another piece, such as a waterfall panel" options={sides} value={piece.mitred} onChange={(mitred) => set({ mitred })} />
            <div className="grid grid-cols-2 gap-3">
              <Num id={id("groove-n")} label="Drainage grooves" step="1" value={piece.grooveCount} onChange={(grooveCount) => set({ grooveCount })} />
              <Num id={id("groove-l")} label={`Length of each (${unit})`} value={piece.grooveLength} onChange={(grooveLength) => set({ grooveLength })} />
            </div>
            <Checkbox label="Do not turn this piece on the slab (veining)" checked={piece.grainLocked} onChange={(e) => set({ grainLocked: e.target.checked })} />
            {(piece.shape === "l_shape" || piece.shape === "u_shape") && (
              <Checkbox label="Cut in one piece, with no joints" checked={piece.onePiece} onChange={(e) => set({ onePiece: e.target.checked })} />
            )}
          </div>
        </details>
      </div>
    </li>
  );
}

export function TakeoffEditor({ value, onChange }: { value: TakeoffDraft; onChange: (value: TakeoffDraft) => void }) {
  const setMaterial = (index: number, change: Partial<MaterialDraft>) =>
    onChange({ ...value, materials: value.materials.map((m, i) => (i === index ? { ...m, ...change } : m)) });

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader><CardTitle>Stone</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          {value.materials.map((m, i) => (
            <div key={m.key} className="grid grid-cols-2 items-end gap-3 lg:grid-cols-6">
              <Field label="Material" htmlFor={`${m.key}-name`} required className="col-span-2">
                <Input id={`${m.key}-name`} required value={m.name} placeholder="Name as the supplier gives it" onChange={(e) => setMaterial(i, { name: e.target.value })} />
              </Field>
              <Field label="Finish" htmlFor={`${m.key}-finish`}>
                <Input id={`${m.key}-finish`} value={m.finish} placeholder="polished" onChange={(e) => setMaterial(i, { finish: e.target.value })} />
              </Field>
              <Num id={`${m.key}-t`} label="Thickness (mm)" value={m.thickness_mm} onChange={(thickness_mm) => setMaterial(i, { thickness_mm })} />
              <Num id={`${m.key}-l`} label="Slab length (mm)" value={m.slab_length_mm} onChange={(slab_length_mm) => setMaterial(i, { slab_length_mm })} />
              <Num id={`${m.key}-w`} label="Slab width (mm)" value={m.slab_width_mm} onChange={(slab_width_mm) => setMaterial(i, { slab_width_mm })} />
              <Num id={`${m.key}-waste`} label="Waste (%)" value={m.waste_percent} onChange={(waste_percent) => setMaterial(i, { waste_percent })} />
              {value.materials.length > 1 && !value.pieces.some((p) => p.material === m.key) && (
                <Remove label={`Remove ${m.name || "material"}`} onClick={() => onChange({ ...value, materials: value.materials.filter((x) => x.key !== m.key) })} />
              )}
            </div>
          ))}
          <Button variant="outline" size="sm" onClick={() => onChange({ ...value, materials: [...value.materials, newMaterial()] })}><PlusIcon className="h-4 w-4" />Another material</Button>
        </CardContent>
      </Card>
      <Card>
        <CardHeader className="flex items-end justify-between gap-3">
          <CardTitle>Pieces</CardTitle>
          <Field label="Measured in" htmlFor="takeoff-unit" className="w-36">
            <Select id="takeoff-unit" value={value.unit} onChange={(e) => onChange({ ...value, unit: e.target.value as Unit })}>
              <option value="mm">Millimetres</option><option value="cm">Centimetres</option><option value="m">Metres</option>
            </Select>
          </Field>
        </CardHeader>
        <CardContent>
          <ul className="space-y-4">
            {value.pieces.map((piece, i) => (
              <PieceFields key={piece.key} piece={piece} unit={value.unit} materials={value.materials}
                onChange={(next) => onChange({ ...value, pieces: value.pieces.map((p, j) => (j === i ? next : p)) })}
                onRemove={value.pieces.length > 1 ? () => onChange({ ...value, pieces: value.pieces.filter((_, j) => j !== i) }) : undefined} />
            ))}
          </ul>
          <Button variant="outline" className="mt-4" onClick={() => onChange({ ...value, pieces: [...value.pieces, newPiece(value.materials[0].key)] })}><PlusIcon className="h-4 w-4" />Add piece</Button>
        </CardContent>
      </Card>
    </div>
  );
}
