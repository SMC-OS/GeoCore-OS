import { CUTOUT_KINDS } from "@/lib/takeoff";
import type { TakeoffResult } from "@/types/stone";

/** Server-calculated quantities. Always labelled as an estimate: it is not a cutting list. */
export function TakeoffSummary({ result, compact = false }: { result: TakeoffResult; compact?: boolean }) {
  const { totals, fabrication } = result;
  const work: Array<[string, string]> = [
    ...Object.entries(fabrication.edges_lm).map(([name, length]): [string, string] => [`${name} edges`, `${length} m`]),
    ...([["Mitres (both faces)", fabrication.mitre_lm], ["Joints", fabrication.joint_lm], ["Drainage grooves", fabrication.drain_groove_lm],
      ["Polished openings", fabrication.cutout_polish_lm]] as const).filter(([, v]) => Number(v) > 0).map(([k, v]): [string, string] => [k, `${v} m`]),
    ...Object.entries(fabrication.cutouts).map(([kind, n]): [string, string] => [`${CUTOUT_KINDS[kind] ?? kind} cut-outs`, String(n)]),
  ];
  return (
    <div className="space-y-4">
      {result.warnings.map((warning) => <p key={warning} role="alert" className="rounded-lg bg-danger/12 px-3 py-2 text-sm text-danger">{warning}</p>)}
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {([["Finished stone", `${totals.finished_area_m2} m²`], ["Before cut-outs", `${totals.material_area_m2} m²`], ["With waste", `${totals.gross_area_m2} m²`],
          ["Estimated slabs", totals.estimated_slabs === null ? "Does not fit" : String(totals.estimated_slabs)]]).map(([label, value]) => (
          <div key={label} className="rounded-lg bg-surface-raised p-3">
            <dt className="text-xs text-muted">{label}</dt>
            <dd className="mt-0.5 font-semibold tabular-nums text-foreground">{value}</dd>
          </div>
        ))}
      </dl>
      <dl className="grid grid-cols-1 gap-x-6 sm:grid-cols-2">
        {work.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-3 border-b border-border py-1.5 text-sm">
            <dt className="first-letter:uppercase text-muted">{label}</dt><dd className="tabular-nums text-foreground">{value}</dd>
          </div>
        ))}
      </dl>
      {!compact && (
        <details>
          <summary className="cursor-pointer text-sm font-medium text-accent">How each piece was measured</summary>
          <ul className="mt-2 space-y-2 text-sm">
            {result.pieces.map((p) => (
              <li key={p.key}><span className="font-medium text-foreground">{p.label}</span> <span className="tabular-nums text-muted">{p.finished_area_m2} m², from {p.working}</span></li>
            ))}
          </ul>
        </details>
      )}
      <p className="text-xs text-muted">{result.notice}</p>
    </div>
  );
}
