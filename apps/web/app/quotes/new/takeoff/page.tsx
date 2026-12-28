"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { CostingEditor, EMPTY_PRICING } from "@/components/estimating/CostingEditor";
import { TakeoffEditor } from "@/components/estimating/TakeoffEditor";
import { TakeoffSummary } from "@/components/estimating/TakeoffSummary";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/Card";
import { Field, Input, Select } from "@/components/ui/Field";
import { useWorkspace } from "@/components/workspace/WorkspaceProvider";
import { api, problemText } from "@/lib/api";
import { fromSpec, newTakeoff, toSpec } from "@/lib/takeoff";
import type { Customer } from "@/types/customer";
import type { Costing, TakeoffResult } from "@/types/stone";

function StoneTakeoff() {
  const params = useSearchParams();
  const router = useRouter();
  const quoteId = params.get("quote");
  const { isAuthenticated, isReady, role } = useAuth();
  const { currency } = useWorkspace();
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [customerId, setCustomerId] = useState(params.get("customer") ?? "");
  const [address, setAddress] = useState("");
  const [postcode, setPostcode] = useState("");
  const [draft, setDraft] = useState(newTakeoff);
  const [pricing, setPricing] = useState(EMPTY_PRICING);
  const [checked, setChecked] = useState<{ takeoff: TakeoffResult; costing: Costing; of: string } | null>(null);
  const [version, setVersion] = useState<number | null>(null);
  const [busy, setBusy] = useState<"check" | "save" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const allowed = role === "Owner" || role === "Staff";
  useEffect(() => {
    if (!isReady) return;
    if (!isAuthenticated) { router.replace("/login"); return; }
    if (!allowed) return;
    if (!quoteId) { api.getCustomers(200).then(setCustomers).catch((err) => setError(problemText(err, "Could not load your customers."))); return; }
    api.getQuoteEstimates(quoteId).then((saved) => {
      if (!saved.length) return;
      const latest = saved.reduce((a, b) => (b.version > a.version ? b : a));
      setDraft(fromSpec(latest.spec));
      setPricing({ ...EMPTY_PRICING, ...latest.pricing });
      setVersion(latest.version);
    }).catch((err) => setError(problemText(err, "Could not load the saved take-off.")));
  }, [isReady, isAuthenticated, allowed, quoteId, router]);

  if (!isReady || !isAuthenticated) return null;
  if (!allowed) return <p className="mx-auto max-w-5xl text-sm text-muted">Only the owner and staff can use the take-off.</p>;

  // The figures on screen always belong to the measurements on screen.
  const current = JSON.stringify([toSpec(draft), pricing]);
  const fresh = checked?.of === current;

  async function calculate(): Promise<boolean> {
    setError(null);
    try {
      const [takeoff, costing] = await Promise.all([api.previewTakeoff(toSpec(draft)), api.previewPrice(pricing)]);
      setChecked({ takeoff, costing, of: current });
      return true;
    } catch (err) {
      setError(problemText(err, "The take-off could not be calculated. Check the measurements and try again."));
      return false;
    }
  }

  async function check(event: React.FormEvent) {
    event.preventDefault();
    setBusy("check");
    await calculate();
    setBusy(null);
  }

  async function save() {
    if (!quoteId && (!customerId || !address.trim() || !postcode.trim())) { setError("Choose a customer and enter the site address and postcode before saving."); return; }
    setBusy("save");
    setError(null);
    try {
      const body = { takeoff: toSpec(draft), pricing };
      const saved = quoteId
        ? await api.saveQuoteEstimate(quoteId, body)
        : await api.createQuoteFromEstimate({ customer_id: customerId, site_address_line1: address.trim(), postcode: postcode.trim(), ...body });
      router.push(`/quotes/${saved.quote_id}`);
    } catch (err) {
      setError(problemText(err, "The quote could not be saved."));
      setBusy(null);
    }
  }

  return (
    <div className="mx-auto max-w-5xl">
      <Link href={quoteId ? `/quotes/${quoteId}` : "/quotes/new"} className="text-sm text-muted hover:text-foreground">&larr; {quoteId ? "Quote" : "New quote"}</Link>
      <h1 className="mt-2 text-2xl font-semibold tracking-tight text-foreground sm:text-3xl">Stone take-off</h1>
      <p className="mb-6 mt-1 text-sm text-muted">{version ? `Editing version ${version}. Saving makes version ${version + 1}.` : quoteId ? "This quote has no take-off yet. Saving one replaces its lines and price." : "Measure each piece, add your costs, then set your price."}</p>
      <form onSubmit={check} className="space-y-4">
        {!quoteId && (
          <Card>
            <CardHeader><CardTitle>Customer and site</CardTitle></CardHeader>
            <CardContent className="grid gap-3 sm:grid-cols-3">
              <Field label="Customer" htmlFor="takeoff-customer" required>
                <Select id="takeoff-customer" value={customerId} onChange={(e) => setCustomerId(e.target.value)}>
                  <option value="">Choose a customer</option>
                  {customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </Select>
              </Field>
              <Field label="Site address" htmlFor="takeoff-address" required><Input id="takeoff-address" value={address} onChange={(e) => setAddress(e.target.value)} /></Field>
              <Field label="Postcode" htmlFor="takeoff-postcode" required><Input id="takeoff-postcode" value={postcode} onChange={(e) => setPostcode(e.target.value)} /></Field>
            </CardContent>
          </Card>
        )}
        <TakeoffEditor value={draft} onChange={setDraft} />
        {checked && (
          <Card className={fresh ? undefined : "opacity-60"}>
            <CardHeader><CardTitle>Quantities</CardTitle></CardHeader>
            <CardContent><TakeoffSummary result={checked.takeoff} /></CardContent>
          </Card>
        )}
        <CostingEditor value={pricing} onChange={setPricing} result={fresh ? checked!.costing : null} currency={currency} />
        {error && <p role="alert" className="text-sm text-danger">{error}</p>}
        <p aria-live="polite" className="text-sm text-muted">{checked && !fresh ? "Something changed. Calculate again to update the figures." : ""}</p>
        <div className="flex flex-wrap gap-3">
          <Button type="submit" size="lg" variant={fresh ? "outline" : "primary"} disabled={busy !== null}>{busy === "check" ? "Calculating…" : "Calculate"}</Button>
          <Button size="lg" variant={fresh ? "primary" : "outline"} disabled={busy !== null || !fresh} onClick={save}>{busy === "save" ? "Saving…" : quoteId ? "Save new version" : "Save as quote"}</Button>
        </div>
      </form>
    </div>
  );
}

export default function StoneTakeoffPage() {
  return <Suspense fallback={null}><StoneTakeoff /></Suspense>;
}
