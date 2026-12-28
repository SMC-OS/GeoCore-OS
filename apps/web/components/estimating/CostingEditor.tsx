"use client";

import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { Field, Input, Select } from "@/components/ui/Field";
import { PlusIcon, TrashIcon } from "@/components/ui/icons";
import { amount } from "@/lib/takeoff";
import type { Costing, PricingIn } from "@/types/stone";

const CATEGORIES = { material: "Material", fabrication: "Fabrication", labour: "Labour", transport: "Transport", installation: "Installation", subcontractor: "Subcontractor", other: "Other" };

export const EMPTY_PRICING: PricingIn = { costs: [], selling_price: null, charges: [], discount_percent: "0", discount_fixed: "0", vat_rate: "0.2", stages: [] };

/** Nothing here suggests a price: every amount is the contractor's own. */
export function CostingEditor({ value, onChange, result, currency }: { value: PricingIn; onChange: (value: PricingIn) => void; result: Costing | null; currency: string }) {
  const set = (change: Partial<PricingIn>) => onChange({ ...value, ...change });
  const edit = <K extends "costs" | "charges" | "stages">(name: K, index: number, change: Partial<PricingIn[K][number]> | null) =>
    set({ [name]: change === null ? value[name].filter((_, i) => i !== index) : value[name].map((r, i) => (i === index ? { ...r, ...change } : r)) } as Partial<PricingIn>);
  const remove = (label: string, onClick: () => void) => <Button variant="ghost" size="icon" aria-label={label} onClick={onClick}><TrashIcon className="h-4 w-4" /></Button>;
  const num = (id: string, label: string, v: string | null, on: (v: string) => void, hint?: string) => (
    <Field label={label} htmlFor={id} hint={hint}><Input id={id} type="number" inputMode="decimal" min="0" step="any" value={v ?? ""} onChange={(e) => on(e.target.value)} aria-describedby={hint ? `${id}-hint` : undefined} /></Field>
  );

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader><CardTitle>Your costs</CardTitle><p className="mt-1 text-sm text-muted">Only your team sees these. Leave a cost blank if you do not know it yet.</p></CardHeader>
        <CardContent className="space-y-3">
          {value.costs.map((c, i) => (
            <div key={i} className="grid grid-cols-2 items-end gap-3 border-b border-border pb-3 lg:grid-cols-[9rem_1fr_6rem_6rem_8rem_auto] lg:border-0 lg:pb-0">
              <Field label="Category" htmlFor={`cost-cat-${i}`}>
                <Select id={`cost-cat-${i}`} value={c.category} onChange={(e) => edit("costs", i, { category: e.target.value })}>
                  {Object.entries(CATEGORIES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </Select>
              </Field>
              <Field label="Description" htmlFor={`cost-desc-${i}`}><Input id={`cost-desc-${i}`} value={c.description} onChange={(e) => edit("costs", i, { description: e.target.value })} /></Field>
              {num(`cost-qty-${i}`, "Quantity", c.quantity, (quantity) => edit("costs", i, { quantity }))}
              <Field label="Unit" htmlFor={`cost-unit-${i}`}><Input id={`cost-unit-${i}`} value={c.unit} onChange={(e) => edit("costs", i, { unit: e.target.value })} /></Field>
              {num(`cost-unit-cost-${i}`, "Cost each", c.unit_cost, (v) => edit("costs", i, { unit_cost: v || null }))}
              {remove("Remove cost", () => edit("costs", i, null))}
            </div>
          ))}
          <Button variant="outline" size="sm" onClick={() => set({ costs: [...value.costs, { category: value.costs.length ? "fabrication" : "material", description: "", quantity: "1", unit: "item", unit_cost: null }] })}><PlusIcon className="h-4 w-4" />Add cost</Button>
        </CardContent>
      </Card>

      <Card>
        <CardHeader><CardTitle>Customer price</CardTitle></CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {num("selling-price", "Selling price, before VAT", value.selling_price, (v) => set({ selling_price: v || null }), "Blank keeps the quote as an unpriced draft.")}
            {num("discount-percent", "Discount (%)", value.discount_percent, (v) => set({ discount_percent: v || "0" }))}
            {num("discount-fixed", "Fixed discount", value.discount_fixed, (v) => set({ discount_fixed: v || "0" }))}
            {num("vat-percent", "VAT (%)", String(Number((Number(value.vat_rate) * 100).toFixed(2))), (v) => set({ vat_rate: String(Number((Number(v) / 100).toFixed(4))) }))}
          </div>
          {value.charges.map((c, i) => (
            <div key={i} className="grid grid-cols-[1fr_8rem_auto] items-end gap-3">
              <Field label="Extra charge" htmlFor={`charge-${i}`}><Input id={`charge-${i}`} value={c.description} onChange={(e) => edit("charges", i, { description: e.target.value })} /></Field>
              {num(`charge-amount-${i}`, "Amount", c.amount, (v) => edit("charges", i, { amount: v }))}
              {remove("Remove charge", () => edit("charges", i, null))}
            </div>
          ))}
          {value.stages.map((s, i) => (
            <div key={i} className="grid grid-cols-2 items-end gap-3 border-b border-border pb-3 lg:grid-cols-[1fr_1fr_8rem_auto] lg:border-0 lg:pb-0">
              <Field label="Payment stage" htmlFor={`stage-${i}`}><Input id={`stage-${i}`} value={s.label} onChange={(e) => edit("stages", i, { label: e.target.value })} /></Field>
              <Field label="When it is due" htmlFor={`stage-due-${i}`}><Input id={`stage-due-${i}`} value={s.due ?? ""} onChange={(e) => edit("stages", i, { due: e.target.value || null })} /></Field>
              {num(`stage-percent-${i}`, "Percent", s.percent, (v) => edit("stages", i, { percent: v || null, amount: null }), "Blank = the balance")}
              {remove("Remove stage", () => edit("stages", i, null))}
            </div>
          ))}
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" onClick={() => set({ charges: [...value.charges, { description: "", amount: "" }] })}><PlusIcon className="h-4 w-4" />Extra charge</Button>
            <Button variant="outline" size="sm" onClick={() => set({ stages: [...value.stages, { label: value.stages.length ? "Balance" : "Deposit", due: null, percent: null, amount: null }] })}><PlusIcon className="h-4 w-4" />Payment stage</Button>
          </div>
        </CardContent>
      </Card>

      {result && (
        <Card>
          <CardHeader><CardTitle>Price check</CardTitle></CardHeader>
          <CardContent className="grid gap-6 lg:grid-cols-2">
            <dl className="space-y-1.5 text-sm" aria-label="What the customer pays">
              {([["Price before VAT", result.customer.net], ["VAT", result.customer.vat], ["Customer pays", result.customer.total]] as const).map(([label, v]) => (
                <div key={label} className="flex justify-between gap-3 last:border-t last:border-border last:pt-2 last:font-semibold"><dt>{label}</dt><dd className="tabular-nums">{v === null ? "Not priced" : amount(v, currency)}</dd></div>
              ))}
              {result.customer.stages.map((s) => <div key={s.label} className="flex justify-between gap-3 text-muted"><dt>{s.label}</dt><dd className="tabular-nums">{amount(s.total, currency)}</dd></div>)}
            </dl>
            <dl className="space-y-1.5 rounded-lg bg-surface-raised p-3 text-sm" aria-label="Internal margin">
              <div className="flex justify-between gap-3"><dt>Cost to you</dt><dd className="tabular-nums">{amount(result.internal.total_cost, currency)}</dd></div>
              <div className="flex justify-between gap-3"><dt>Profit</dt><dd className="tabular-nums">{amount(result.internal.gross_profit, currency)}</dd></div>
              <div className="flex justify-between gap-3"><dt>Margin</dt><dd className="tabular-nums">{result.internal.margin_percent === null ? "Unknown" : `${result.internal.margin_percent}%`}</dd></div>
              {!result.internal.costs_complete && (
                <p className="pt-1 text-xs text-warning">{result.internal.missing_costs.length ? `Profit is unknown until you enter: ${result.internal.missing_costs.join(", ")}.` : "Profit is unknown until you add your costs."}</p>
              )}
            </dl>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
