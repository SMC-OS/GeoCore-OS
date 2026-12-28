"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { AlertList } from "@/components/finance/AlertList";
import { ActionForm, type FormField } from "@/components/ui/ActionForm";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle, EmptyState } from "@/components/ui/Card";
import { api, problemText } from "@/lib/api";
import { amount } from "@/lib/takeoff";
import { formatDate } from "@/lib/utils";
import { COST_CATEGORIES, COST_CATEGORY_LABELS } from "@/types/financials";
import type { Amount, LedgerInvoice, ProjectPosition } from "@/types/finance";

const localDate = () => new Date().toLocaleDateString("en-CA");
type Open = { kind: "amount" } | { kind: "bill" } | { kind: "pay" | "refund" | "credit"; invoice: LedgerInvoice; supplier: boolean } | null;

/** The job's money in one place, straight from the server's position. */
export function ProjectMoneyPanel({ projectId, refresh = 0 }: { projectId: string; refresh?: number }) {
  const { canApproveFinancials } = useAuth();
  const [pos, setPos] = useState<ProjectPosition | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<Open>(null);
  // Sending the same payment again after a lost reply must not count it twice.
  const attempt = useRef<{ of: string; key: string } | null>(null);

  const load = useCallback(() => {
    api.getProjectPosition(projectId).then(setPos).catch((err) => setError(problemText(err, "Could not load this job's money.")));
  }, [projectId]);
  // `refresh` changes when a cost is added or removed in the ledger below.
  useEffect(load, [load, refresh]);

  if (!pos) return <p role={error ? "alert" : undefined} className={error ? "text-sm text-danger" : "text-sm text-muted"}>{error ?? "Loading…"}</p>;
  const cash = (v: Amount) => amount(v, pos.currency);

  async function act(work: () => Promise<{ position: ProjectPosition }>) {
    setBusy(true);
    setError(null);
    try {
      setPos((await work()).position);
    } catch (err) {
      setError(problemText(err, "That did not work. Refresh and try again."));
    } finally {
      setBusy(false);
    }
  }
  /** For a form: errors go back to the form, success closes it. */
  async function save(work: () => Promise<{ position: ProjectPosition }>) {
    setPos((await work()).position);
    setOpen(null);
    attempt.current = null;
  }
  function once(of: string) {
    if (attempt.current?.of !== of) attempt.current = { of, key: crypto.randomUUID() };
    return attempt.current.key;
  }

  const figures: Array<[string, string, string?]> = [
    ["Contract, before VAT", cash(pos.contract.revised?.net ?? null), pos.contract.variation_count ? `Includes ${pos.contract.variation_count} variation${pos.contract.variation_count === 1 ? "" : "s"}` : undefined],
    ["Forecast cost", cash(pos.costs.forecast), `${cash(pos.costs.incurred)} spent, ${cash(pos.costs.committed)} on order`],
    ["Forecast profit", cash(pos.profit.forecast.profit), pos.profit.forecast.margin_percent ? `${pos.profit.forecast.margin_percent}% margin` : undefined],
    ["Invoiced, with VAT", cash(pos.sales.invoiced_total), `${cash(pos.sales.still_to_invoice)} left to invoice`],
    ["Received", cash(pos.sales.received), `${cash(pos.sales.outstanding)} still owed`],
    ["Owed to suppliers", cash(pos.costs.owed_to_suppliers), `${cash(pos.costs.paid)} paid`],
  ];
  const unbilled = pos.variations.filter((v) => !v.invoiced);
  const canInvoiceMore = Number(pos.sales.still_to_invoice) > 0;
  const nextStages = canInvoiceMore ? pos.stages.filter((s) => !s.invoiced) : [];

  const invoiceRow = (i: LedgerInvoice, supplier: boolean) => (
    <li key={i.id ?? i.number} className="flex flex-wrap items-center justify-between gap-3 py-3">
      <div className="min-w-0">
        <p className="text-sm font-medium text-foreground">{i.number} <span className="font-normal text-muted">{supplier ? i.supplier : i.description}</span></p>
        <p className="text-xs text-muted">{cash(i.total)}{i.due_date ? `, due ${formatDate(i.due_date)}` : ""}{Number(i.credited) > 0 ? `, ${cash(i.credited)} credited` : ""}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={i.overdue ? "danger" : Number(i.balance) > 0 ? "warning" : Number(i.balance) < 0 ? "info" : "success"}>
          {i.overdue ? `${cash(i.balance)} overdue` : Number(i.balance) > 0 ? `${cash(i.balance)} to pay` : Number(i.balance) < 0 ? `${cash(i.balance.replace("-", ""))} to refund` : "Settled"}
        </Badge>
        {!supplier && (
          <Button variant="ghost" size="sm" disabled={busy} onClick={() => { setError(null); (i.quote_id ? api.downloadInvoice(i.quote_id) : api.downloadCustomerInvoice(i.id!, i.number)).catch((err) => setError(problemText(err, "Could not download the invoice."))); }}>PDF</Button>
        )}
        {canApproveFinancials && Number(i.balance) > 0 && <Button variant="outline" size="sm" onClick={() => setOpen({ kind: "pay", invoice: i, supplier })}>Record payment</Button>}
        {canApproveFinancials && Number(i.balance) < 0 && <Button variant="outline" size="sm" onClick={() => setOpen({ kind: "refund", invoice: i, supplier })}>Record refund</Button>}
        {canApproveFinancials && !supplier && !i.quote_id && <Button variant="ghost" size="sm" onClick={() => setOpen({ kind: "credit", invoice: i, supplier })}>Credit</Button>}
      </div>
    </li>
  );

  const paymentFields = (i: LedgerInvoice): FormField[] => [
    { name: "amount", label: "Amount", type: "number", required: true, initial: i.balance.replace("-", "") },
    { name: "paid_on", label: "Date", type: "date", required: true, initial: localDate() },
    { name: "method", label: "How it was paid" },
  ];

  return (
    <div className="space-y-4">
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <Card>
        <CardHeader><CardTitle>Position</CardTitle></CardHeader>
        <CardContent>
          <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {figures.map(([label, value, note]) => (
              <div key={label} className="rounded-lg bg-surface-raised p-3">
                <dt className="text-xs text-muted">{label}</dt>
                <dd className="mt-0.5 text-lg font-semibold tabular-nums text-foreground">{value}</dd>
                {note && <dd className="text-xs tabular-nums text-muted">{note}</dd>}
              </div>
            ))}
          </dl>
          {pos.missing.length > 0 && <div className="mt-4 text-sm text-warning"><p className="font-medium">These figures are incomplete</p><ul className="list-disc pl-5">{pos.missing.map((m) => <li key={m}>{m}</li>)}</ul></div>}
          {pos.costs.categories.length > 0 && (
            <div className="mt-4 overflow-x-auto" tabIndex={0} role="region" aria-label="Estimated and actual costs">
              <table className="w-full min-w-[30rem] text-right text-sm tabular-nums">
                <caption className="sr-only">Estimated and actual cost by category</caption>
                <thead className="text-xs text-muted"><tr><th scope="col" className="py-2 text-left font-medium">Cost</th>{["Estimated", "On order", "Spent", "Forecast"].map((h) => <th key={h} scope="col" className="py-2 pl-3 font-medium">{h}</th>)}</tr></thead>
                <tbody>
                  {pos.costs.categories.map((c) => (
                    <tr key={c.category} className="border-t border-border"><th scope="row" className="py-2 text-left font-normal first-letter:uppercase">{c.category}</th>
                      {[c.estimated, c.committed, c.incurred, c.forecast].map((v, i) => <td key={i} className="py-2 pl-3">{cash(v)}</td>)}</tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      {pos.alerts.length > 0 && <Card><CardHeader><CardTitle>Needs attention</CardTitle></CardHeader><CardContent><AlertList alerts={pos.alerts} /></CardContent></Card>}

      <Card>
        <CardHeader><CardTitle>Customer invoices</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          {pos.invoices.length === 0 && pos.drafts.length === 0 && <EmptyState className="py-4" title="Nothing invoiced yet" description="Prepare an invoice from a payment stage, an approved variation or the remaining balance." />}
          <ul className="divide-y divide-border">
            {pos.drafts.map((d) => (
              <li key={d.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                <div><p className="text-sm font-medium text-foreground">{d.description} <Badge>Draft</Badge></p><p className="text-xs text-muted">{cash(d.total)}</p></div>
                <div className="flex gap-2">
                  {canApproveFinancials ? <Button size="sm" disabled={busy} onClick={() => act(() => api.actOnInvoice(d.id, "issue"))}>Issue</Button> : <span className="text-xs text-muted">Waiting for approval</span>}
                  <Button variant="ghost" size="sm" disabled={busy} onClick={() => act(() => api.actOnInvoice(d.id, "discard"))}>Discard</Button>
                </div>
              </li>
            ))}
            {pos.invoices.map((i) => invoiceRow(i, false))}
            {pos.credit_notes.map((c) => (
              <li key={c.id} className="flex items-center justify-between gap-3 py-3 text-sm"><span>{c.number} <span className="text-muted">Credit note</span></span>
                <span className="flex items-center gap-2 tabular-nums">{cash(c.total)}<Button variant="ghost" size="sm" onClick={() => api.downloadCustomerInvoice(c.id, c.number).catch((err) => setError(problemText(err, "Could not download the credit note.")))}>PDF</Button></span></li>
            ))}
          </ul>
          {open && open.kind !== "bill" && !("supplier" in open && open.supplier) && moneyForm(open)}
          <div className="flex flex-wrap gap-2">
            {nextStages.slice(0, 1).map((s) => <Button key={s.index} variant="outline" size="sm" disabled={busy} onClick={() => act(() => api.draftInvoice(projectId, { stage_index: s.index }))}>Prepare {s.label.toLowerCase()} invoice, {cash(s.total)}</Button>)}
            {unbilled.map((v) => <Button key={v.id} variant="outline" size="sm" disabled={busy} onClick={() => act(() => api.draftInvoice(projectId, { variation_id: v.id }))}>Prepare {v.reference} invoice, {cash(v.total)}</Button>)}
            {canInvoiceMore && <Button variant="outline" size="sm" disabled={busy} onClick={() => act(() => api.draftInvoice(projectId, { remaining: true }))}>Prepare remaining balance</Button>}
            {canInvoiceMore && <Button variant="ghost" size="sm" onClick={() => setOpen({ kind: "amount" })}>Another amount</Button>}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>Supplier invoices</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          {pos.supplier_invoices.length === 0 && <p className="text-sm text-muted">No supplier invoices recorded.</p>}
          <ul className="divide-y divide-border">{pos.supplier_invoices.map((i) => invoiceRow(i, true))}</ul>
          {open && (open.kind === "bill" || ("supplier" in open && open.supplier)) && moneyForm(open)}
          <Button variant="outline" size="sm" onClick={() => setOpen({ kind: "bill" })}>Record supplier invoice</Button>
        </CardContent>
      </Card>

      {pos.payments.length > 0 && (
        <Card><CardHeader><CardTitle>Payments</CardTitle></CardHeader><CardContent>
          <ul className="divide-y divide-border text-sm">
            {pos.payments.map((p) => <li key={p.id} className="flex justify-between gap-3 py-2"><span>{formatDate(p.paid_on)} <span className="text-muted">{p.kind === "refund" ? "Refund" : p.direction === "in" ? "From customer" : "To supplier"}{p.method ? `, ${p.method}` : ""}</span></span>
              <span className="tabular-nums">{(p.direction === "in") === (p.kind === "payment") ? "+" : "−"}{cash(p.amount)}</span></li>)}
          </ul>
        </CardContent></Card>
      )}
    </div>
  );

  function moneyForm(form: NonNullable<Open>) {
    const cancel = () => setOpen(null);
    if (form.kind === "amount") {
      return <ActionForm key="amount" title="Invoice another amount" submitLabel="Prepare draft" onCancel={cancel}
        fields={[{ name: "description", label: "What it is for", required: true }, { name: "net", label: "Amount before VAT", type: "number", required: true }]}
        onSubmit={(v) => save(() => api.draftInvoice(projectId, v))} />;
    }
    if (form.kind === "bill") {
      return <ActionForm key="bill" title="Supplier invoice" submitLabel="Save invoice" onCancel={cancel}
        fields={[{ name: "supplier_name", label: "Supplier", required: true }, { name: "number", label: "Invoice number", required: true },
          { name: "category", label: "Category", type: "select", options: COST_CATEGORIES.map((c) => [c, COST_CATEGORY_LABELS[c]]) },
          { name: "net", label: "Before VAT", type: "number", required: true }, { name: "vat", label: "VAT", type: "number", initial: "0" },
          { name: "invoice_date", label: "Invoice date", type: "date", required: true, initial: localDate() }, { name: "due_date", label: "Due date", type: "date" },
          { name: "matches", label: "What it is for", type: "select", hint: "Matching stops the same cost counting twice.",
            options: [["", "Not matched"], ...pos!.cost_lines.filter((c) => c.source !== "supplier_invoice").map((c): [string, string] => [`${c.source}:${c.id}`, `${c.source === "purchase_order" ? "Order" : "Cost"}: ${c.reference}`])] }]}
        onSubmit={({ matches, vat, due_date, ...v }) => {
          const [source, id] = matches.split(":");
          return save(() => api.recordSupplierInvoice(projectId, { ...v, vat: vat || "0", due_date: due_date || null, ...(id ? { [source === "purchase_order" ? "purchase_order_id" : "cost_entry_id"]: id } : {}) }));
        }} />;
    }
    const { invoice, supplier } = form;
    if (form.kind === "credit") {
      return <ActionForm key={`credit-${invoice.number}`} title={`Credit note for ${invoice.number}`} submitLabel="Issue credit note" onCancel={cancel}
        fields={[{ name: "net", label: "Before VAT", type: "number", required: true }, { name: "vat", label: "VAT", type: "number", required: true }, { name: "reason", label: "Reason shown to the customer", required: true }]}
        onSubmit={(v) => save(() => api.actOnInvoice(invoice.id!, "credit-notes", { ...v, idempotency_key: once(JSON.stringify([invoice.id, v])) }))} />;
    }
    const target = supplier ? { supplier_invoice_id: invoice.id } : invoice.quote_id ? { quote_id: invoice.quote_id } : { customer_invoice_id: invoice.id };
    return <ActionForm key={`${form.kind}-${invoice.number}`} title={`${form.kind === "pay" ? "Payment" : "Refund"} for ${invoice.number}`} submitLabel="Save" onCancel={cancel} fields={paymentFields(invoice)}
      onSubmit={(v) => {
        const body = { ...target, kind: form.kind === "pay" ? "payment" : "refund", amount: v.amount, paid_on: v.paid_on, method: v.method || null };
        return save(() => api.recordPayment(projectId, { ...body, idempotency_key: once(JSON.stringify(body)) }));
      }} />;
  }
}
