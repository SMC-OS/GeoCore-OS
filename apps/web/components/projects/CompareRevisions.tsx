"use client";

import { useState } from "react";

import { Field, Select } from "@/components/ui/Field";
import { api, problemText } from "@/lib/api";
import type { ProjectDrawing, RevisionComparison } from "@/types/stone";

const UNITS: Array<[string, string]> = [["_m2", "m²"], ["_lm", "m"], ["_mm", "mm"]];

/** "material.q.gross_area_m2" → "Gross area (m²), Quartz" */
export function quantityLabel(path: string, names: Record<string, string> = {}): string {
  const parts = path.split(".");
  let field = parts.at(-1)!;
  const unit = UNITS.find(([end]) => field.endsWith(end) || parts[0].endsWith(end))?.[1];
  for (const [end] of UNITS) field = field.replace(end, "");
  field = field.replaceAll("_", " ");
  if (parts[0].startsWith("edges")) field = `${field} edge`;
  if (parts[0] === "cutouts") field = `${field} cut-outs`;
  const label = field.charAt(0).toUpperCase() + field.slice(1) + (unit ? ` (${unit})` : "");
  return parts[0] === "material" ? `${label}, ${names[parts[1]] ?? parts[1]}` : label;
}

/** Any two measured revisions of one drawing, quantity by quantity. */
export function CompareRevisions({ drawing }: { drawing: ProjectDrawing }) {
  const measured = drawing.revisions.filter((r) => r.takeoff).sort((a, b) => a.number - b.number);
  const [pair, setPair] = useState<[string, string]>(["", ""]);
  const [result, setResult] = useState<RevisionComparison | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (measured.length < 2) return null;

  function choose(next: [string, string]) {
    setPair(next);
    setResult(null);
    setError(null);
    if (!next[0] || !next[1] || next[0] === next[1]) return;
    api.compareDrawingRevisions(drawing.id, next[0], next[1]).then(setResult).catch((err) => setError(problemText(err, "Could not compare these revisions.")));
  }
  const names = Object.fromEntries(measured.flatMap((r) => r.takeoff!.materials.map((m) => [m.key, m.name])));
  const pieces = result ? ([["Added", result.pieces_added], ["Removed", result.pieces_removed], ["Changed", result.pieces_changed]] as const).filter(([, keys]) => keys.length) : [];
  const pieceName = (key: string) => measured.flatMap((r) => r.takeoff!.pieces).find((p) => p.key === key)?.label ?? key;

  return (
    <details className="border-t border-border py-4">
      <summary className="cursor-pointer text-sm font-medium text-accent">Compare revisions</summary>
      <div className="mt-3 grid max-w-md grid-cols-2 gap-3">
        {(["From", "To"] as const).map((label, i) => (
          <Field key={label} label={label} htmlFor={`${drawing.id}-${label}`}>
            <Select id={`${drawing.id}-${label}`} value={pair[i]} onChange={(e) => choose(i ? [pair[0], e.target.value] : [e.target.value, pair[1]])}>
              <option value="">Choose</option>
              {measured.map((r) => <option key={r.id} value={r.number}>Revision {r.number}</option>)}
            </Select>
          </Field>
        ))}
      </div>
      {error && <p role="alert" className="mt-3 text-sm text-danger">{error}</p>}
      <div aria-live="polite" className="mt-3 space-y-2 text-sm">
        {result && result.changes.length === 0 && <p className="text-muted">The quantities are the same.</p>}
        {pieces.map(([label, keys]) => <p key={label}>{label}: {keys.map(pieceName).join(", ")}</p>)}
        {result && result.changes.length > 0 && (
          <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Changed quantities">
            <table className="w-full min-w-[24rem] text-right tabular-nums">
              <thead className="text-xs text-muted"><tr><th scope="col" className="py-2 text-left font-medium">Quantity</th><th scope="col" className="py-2 pl-3 font-medium">Before</th><th scope="col" className="py-2 pl-3 font-medium">After</th></tr></thead>
              <tbody>{result.changes.map((c) => <tr key={c.quantity} className="border-t border-border"><th scope="row" className="py-2 text-left font-normal">{quantityLabel(c.quantity, names)}</th><td className="py-2 pl-3">{c.before ?? "None"}</td><td className="py-2 pl-3">{c.after ?? "None"}</td></tr>)}</tbody>
            </table>
          </div>
        )}
      </div>
    </details>
  );
}
