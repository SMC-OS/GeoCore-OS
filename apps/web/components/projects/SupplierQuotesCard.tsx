"use client";

import { useCallback, useEffect, useState } from "react";

import { ActionForm } from "@/components/ui/ActionForm";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { api, problemText } from "@/lib/api";
import { amount } from "@/lib/takeoff";
import { formatDate } from "@/lib/utils";
import type { MaterialRequirement } from "@/types/procurement";
import type { SupplierQuoteComparison } from "@/types/stone";

/** What suppliers offered, side by side. Choosing one only prepares a draft
 * order: a person still approves it and sends it. */
export function SupplierQuotesCard({ projectId, requirements, onChanged }: { projectId: string; requirements: MaterialRequirement[]; onChanged: () => void }) {
  const [data, setData] = useState<SupplierQuoteComparison | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => api.getSupplierQuotes(projectId).then(setData).catch((err) => setError(problemText(err, "Could not load supplier quotes."))), [projectId]);
  useEffect(() => { void load(); }, [load]);

  async function act(work: () => Promise<string | null>) {
    setBusy(true); setError(null); setNote(null);
    try { setNote(await work()); await load(); onChanged(); } catch (err) { setError(problemText(err, "That did not work. Refresh and try again.")); } finally { setBusy(false); }
  }
  const open = requirements.filter((r) => (r.status === "planned" || r.status === "required") && r.required_quantity);

  return (
    <Card>
      <CardHeader className="flex flex-wrap items-center justify-between gap-3">
        <CardTitle>Supplier quotes</CardTitle>
        <Button variant="outline" size="sm" disabled={busy} onClick={() => act(async () => {
          const { created, surplus } = await api.requirementsFromTakeoff(projectId);
          const spare = surplus.map((s) => `${s.slabs} more ${s.material} than the drawing needs`).join("; ");
          return [created.length ? "Added the slabs the drawing needs." : "The list already has the slabs the drawing needs.", spare && `Listed: ${spare}.`].filter(Boolean).join(" ");
        })}>Add slabs from take-off</Button>
      </CardHeader>
      <CardContent className="space-y-3">
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
        <p aria-live="polite" className="text-sm text-muted empty:hidden">{note}</p>
        {data && data.quotes.length === 0 && <p className="text-sm text-muted">No supplier quotes recorded. Add what each supplier offered to compare them.</p>}
        <ul className="divide-y divide-border">
          {data?.quotes.map((q) => (
            <li key={q.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div className="min-w-0">
                <p className="text-sm font-medium text-foreground">{q.supplier_name} {q.id === data.lowest_comparable_id && <Badge tone="success">Lowest complete quote</Badge>} {q.status === "selected" && <Badge tone="accent">Chosen</Badge>}</p>
                <p className="text-xs text-muted">{amount(q.net, q.currency)} before VAT{Number(q.delivery_charge) > 0 ? `, with ${amount(q.delivery_charge, q.currency)} delivery` : ""}{q.lead_time_days !== null ? `, ${q.lead_time_days} days` : ""}{q.valid_until ? `, valid to ${formatDate(q.valid_until)}` : ""}</p>
                {q.status !== "selected" && q.issues.map((i) => <p key={i} className="text-xs text-warning">{i}</p>)}
              </div>
              {!q.purchase_order_id && q.status !== "declined" && open.length > 0 && <Button variant="outline" size="sm" disabled={busy} onClick={() => act(async () => { await api.purchaseOrderFromSupplierQuote(q.id); return `Draft order prepared for ${q.supplier_name}. Approve it below before sending it.`; })}>Prepare draft order</Button>}
            </li>
          ))}
        </ul>
        {adding ? (
          <ActionForm title="Supplier quote" submitLabel="Save quote" onCancel={() => setAdding(false)}
            fields={[{ name: "supplier_name", label: "Supplier", required: true }, { name: "reference", label: "Their reference" }, { name: "valid_until", label: "Valid until", type: "date" }, { name: "lead_time_days", label: "Lead time (days)", type: "number" },
              { name: "delivery_charge", label: "Delivery charge", type: "number", initial: "0" },
              ...open.map((r) => ({ name: `price:${r.id}`, label: `${r.description}: price per ${r.unit ?? "item"}`, type: "number" as const, hint: `${r.required_quantity} needed. Blank if not quoted.` }))]}
            onSubmit={async (v) => {
              const items = open.filter((r) => v[`price:${r.id}`]).map((r) => ({ material_requirement_id: r.id, description: r.description, quantity: String(r.required_quantity), unit: r.unit ?? "item", unit_cost: v[`price:${r.id}`] }));
              if (!items.length) { setError("Enter the price of at least one material."); return; }
              await api.recordSupplierQuote(projectId, { supplier_name: v.supplier_name, reference: v.reference || null, valid_until: v.valid_until || null, lead_time_days: v.lead_time_days ? Number(v.lead_time_days) : null, delivery_charge: v.delivery_charge || "0", items });
              setAdding(false); setError(null); await load();
            }} />
        ) : <Button variant="outline" size="sm" disabled={!open.length} onClick={() => setAdding(true)}>Add supplier quote</Button>}
        {!open.length && <p className="text-xs text-muted">{requirements.length ? "Every material on the list is already ordered or allocated." : "Add the materials this job needs first."}</p>}
      </CardContent>
    </Card>
  );
}
