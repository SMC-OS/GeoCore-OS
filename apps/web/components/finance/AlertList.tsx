import Link from "next/link";

import { Badge } from "@/components/ui/Badge";
import type { FinanceAlert } from "@/types/finance";

const TONE = { high: "danger", medium: "warning", low: "info" } as const;

/** Read-only. Each alert says what set it off and how it was worked out. */
export function AlertList({ alerts, linkProjects = false }: { alerts: FinanceAlert[]; linkProjects?: boolean }) {
  return (
    <ul className="divide-y divide-border">
      {alerts.map((a, i) => (
        <li key={`${a.code}-${a.project_id}-${i}`} className="py-3 first:pt-0 last:pb-0">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={TONE[a.severity] ?? "neutral"}>{a.title}</Badge>
            {linkProjects && a.project_id && <Link href={`/projects/${a.project_id}`} className="text-sm font-medium text-accent hover:underline">{a.project}</Link>}
          </div>
          <p className="mt-1.5 text-sm text-foreground">{a.trigger}</p>
          <p className="mt-0.5 text-sm text-muted">{a.action}</p>
          <details className="mt-1 text-sm">
            <summary className="cursor-pointer text-accent">How this was worked out</summary>
            <p className="mt-1 break-words tabular-nums text-muted">{a.calculation}</p>
            {a.records.length > 0 && <ul className="mt-1 list-disc pl-5 text-muted">{a.records.map((r) => <li key={`${r.type}-${r.id}`}>{r.label}{r.amount ? `: ${r.amount}` : ""}</li>)}</ul>}
            {a.missing.length > 0 && <p className="mt-1 text-warning">Not known: {a.missing.join("; ")}</p>}
          </details>
        </li>
      ))}
    </ul>
  );
}
