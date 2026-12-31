"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { AlertList } from "@/components/finance/AlertList";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle, EmptyState } from "@/components/ui/Card";
import { Field, Input, Select } from "@/components/ui/Field";
import { api, problemText } from "@/lib/api";
import { amount } from "@/lib/takeoff";
import { formatDate } from "@/lib/utils";
import type { Customer } from "@/types/customer";
import type { Amount, FinanceOverview, FinanceTotals } from "@/types/finance";
import type { Project } from "@/types/project";

const FIGURES: Array<[keyof FinanceTotals & string, string]> = [
  ["contract_net", "Contracts, before VAT"], ["forecast_cost", "Forecast cost"], ["forecast_profit", "Forecast profit"], ["committed_cost", "On order"],
  ["invoiced_total", "Invoiced, with VAT"], ["received", "Received"], ["outstanding", "Customers owe you"], ["owed_to_suppliers", "You owe suppliers"],
];

function Table({ caption, head, rows }: { caption: string; head: string[]; rows: Array<{ key: string; cells: React.ReactNode[] }> }) {
  return (
    <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={caption}>
      <table className="w-full min-w-[36rem] text-right text-sm tabular-nums">
        <thead className="text-xs text-muted"><tr>{head.map((h, i) => <th key={h} scope="col" className={i ? "py-2 pl-4 font-medium" : "py-2 text-left font-medium"}>{h}</th>)}</tr></thead>
        <tbody>{rows.map((r) => <tr key={r.key} className="border-t border-border">{r.cells.map((c, i) => i ? <td key={i} className="py-2.5 pl-4">{c}</td> : <th key={i} scope="row" className="py-2.5 text-left font-normal">{c}</th>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

export default function FinancePage() {
  const router = useRouter();
  const { isAuthenticated, isReady, role } = useAuth();
  const [filters, setFilters] = useState({ date_from: "", date_to: "", customer_id: "", project_id: "" });
  const [data, setData] = useState<FinanceOverview | null>(null);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [error, setError] = useState<string | null>(null);
  const allowed = role === "Owner" || role === "Staff";

  useEffect(() => {
    if (isReady && !isAuthenticated) router.replace("/login");
    if (!isReady || !isAuthenticated || !allowed) return;
    let latest = true;
    api.getFinanceOverview(filters).then((d) => { if (latest) { setData(d); setError(null); } }).catch((err) => { if (latest) setError(problemText(err, "Could not load the finance overview.")); });
    return () => { latest = false; };
  }, [isReady, isAuthenticated, allowed, filters, router]);
  useEffect(() => {
    if (!isAuthenticated || !allowed) return;
    api.getCustomers(200).then(setCustomers).catch(() => {});
    api.getProjects(200).then(setProjects).catch(() => {});
  }, [isAuthenticated, allowed]);

  if (!isReady || !isAuthenticated) return null;
  if (!allowed) return <p className="text-sm text-muted">Only the owner and staff can see finance.</p>;
  const filter = (name: keyof typeof filters) => (e: { target: { value: string } }) => setFilters((f) => ({ ...f, [name]: e.target.value }));

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div><h1 className="text-2xl font-semibold tracking-tight text-foreground sm:text-3xl">Finance</h1><p className="mt-1 text-sm text-muted">What your jobs earn, cost and are owed.</p></div>
        <Button variant="outline" onClick={() => api.downloadFinanceCsv(filters).catch((err) => setError(problemText(err, "Could not export.")))}>Export CSV</Button>
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Customer" htmlFor="f-customer"><Select id="f-customer" value={filters.customer_id} onChange={filter("customer_id")}><option value="">All customers</option>{customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></Field>
        <Field label="Job" htmlFor="f-project"><Select id="f-project" value={filters.project_id} onChange={filter("project_id")}><option value="">All jobs</option>{projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
        <Field label="Months from" htmlFor="f-from" hint="Dates change the monthly figures only."><Input id="f-from" type="date" value={filters.date_from} onChange={filter("date_from")} aria-describedby="f-from-hint" /></Field>
        <Field label="Months to" htmlFor="f-to"><Input id="f-to" type="date" value={filters.date_to} onChange={filter("date_to")} /></Field>
      </div>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      {!data && !error && <p className="text-sm text-muted">Loading…</p>}
      {data && data.projects.length === 0 && <Card><EmptyState title="No jobs to show" description="Figures appear here when a quote is approved and turned into a project." /></Card>}
      {data?.totals.map((t) => (
        <Card key={t.currency}>
          <CardHeader><CardTitle>{data.totals.length > 1 ? `Overview, ${t.currency}` : "Overview"}</CardTitle></CardHeader>
          <CardContent>
            <dl className="grid grid-cols-1 gap-3 min-[420px]:grid-cols-2 lg:grid-cols-4">
              {FIGURES.map(([key, label]) => (
                <div key={key} className="rounded-lg bg-surface-raised p-3">
                  <dt className="text-xs text-muted">{label}</dt>
                  <dd className="mt-0.5 text-lg font-semibold tabular-nums text-foreground">{amount(t[key] as Amount, t.currency)}</dd>
                  {key === "outstanding" && Number(t.overdue) > 0 && <dd className="text-xs text-danger">{amount(t.overdue, t.currency)} overdue</dd>}
                  {t.unknown[key] > 0 && <dd className="text-xs text-warning">Not known for {t.unknown[key]} of {t.projects} jobs</dd>}
                </div>
              ))}
            </dl>
          </CardContent>
        </Card>
      ))}
      {data && data.alerts.length > 0 && <Card><CardHeader><CardTitle>Needs attention</CardTitle></CardHeader><CardContent><AlertList alerts={data.alerts} linkProjects /></CardContent></Card>}
      {data && data.projects.length > 0 && (
        <Card><CardHeader><CardTitle>Jobs</CardTitle></CardHeader><CardContent>
          <Table caption="Profit by job" head={["Job", "Contract", "Estimated cost", "Forecast cost", "Forecast profit", "Margin", "Owed"]} rows={data.projects.map((p) => ({ key: p.project_id, cells: [
            <span key="n"><Link href={`/projects/${p.project_id}`} className="font-medium text-accent hover:underline">{p.project}</Link>{!p.complete && <Badge tone="warning" className="ml-2" title={p.missing.join("; ")}>Incomplete</Badge>}</span>,
            ...[p.contract_net, p.estimated_cost, p.forecast_cost, p.forecast_profit].map((v) => amount(v, p.currency)), p.forecast_margin_percent ? `${p.forecast_margin_percent}%` : "Unknown", amount(p.outstanding, p.currency)] }))} />
        </CardContent></Card>
      )}
      {data && Object.entries(data.cash_forecast).map(([currency, f]) => (
        <Card key={currency}><CardHeader><CardTitle>Cash expected{data.totals.length > 1 ? `, ${currency}` : ""}</CardTitle><p className="mt-1 text-sm text-muted">From due dates on invoices and orders. It does not include your bank balance.</p></CardHeader><CardContent>
          <Table caption="Cash expected by week" head={["Week from", "In", "Out", "Running total"]} rows={f.weeks.filter((w) => Number(w.in) || Number(w.out)).map((w) => ({ key: w.from, cells: [formatDate(w.from), amount(w.in, currency), amount(w.out, currency), amount(w.cumulative, currency)] }))} />
          <p className="mt-2 text-sm text-muted">Already overdue: {amount(f.overdue_in, currency)} in, {amount(f.overdue_out, currency)} out. No date: {amount(f.undated_in, currency)} in, {amount(f.undated_out, currency)} out.</p>
        </CardContent></Card>
      ))}
      {data && data.months.length > 0 && <Card><CardHeader><CardTitle>By month</CardTitle></CardHeader><CardContent><Table caption="Money by month" head={["Month", "Invoiced, before VAT", "Received", "Supplier invoices, before VAT", "Paid out"]} rows={data.months.map((m) => ({ key: `${m.currency}-${m.month}`, cells: [new Date(`${m.month}-01T00:00`).toLocaleDateString("en-GB", { month: "long", year: "numeric" }), ...[m.invoiced_net, m.received, m.supplier_invoices_net, m.paid].map((v) => amount(v, m.currency))] }))} /></CardContent></Card>}
      {data && data.suppliers.length > 0 && <Card><CardHeader><CardTitle>Suppliers</CardTitle></CardHeader><CardContent><Table caption="What is committed to each supplier" head={["Supplier", "On order, before VAT", "You owe"]} rows={data.suppliers.map((s) => ({ key: `${s.currency}-${s.supplier}`, cells: [s.supplier, amount(s.committed_net, s.currency), amount(s.owed, s.currency)] }))} /></CardContent></Card>}
      {data && <p className="text-xs text-muted">{data.notice}</p>}
    </div>
  );
}
