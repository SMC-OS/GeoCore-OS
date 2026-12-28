"use client";

import { useCallback, useEffect, useState } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { TakeoffEditor } from "@/components/estimating/TakeoffEditor";
import { CompareRevisions } from "@/components/projects/CompareRevisions";
import { TakeoffSummary } from "@/components/estimating/TakeoffSummary";
import { ActionForm } from "@/components/ui/ActionForm";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, CardHeader, CardTitle, EmptyState } from "@/components/ui/Card";
import { Field, Input, Textarea } from "@/components/ui/Field";
import { api, problemText } from "@/lib/api";
import { amount, fromSpec, newTakeoff, toSpec, type TakeoffDraft } from "@/lib/takeoff";
import { formatDate } from "@/lib/utils";
import type { DrawingRevision, FabricationReadiness, ProjectDrawing, SlabReconciliation } from "@/types/stone";

const STATUS: Record<string, [string, "neutral" | "info" | "success" | "danger"]> = {
  draft: ["Draft", "neutral"], submitted: ["Waiting for approval", "info"], approved: ["Production drawing", "success"],
  rejected: ["Rejected", "danger"], superseded: ["Replaced", "neutral"], withdrawn: ["Withdrawn", "neutral"],
};
const OUTCOMES: Array<[string, string]> = [["no_price_change", "No price change"], ["variation_raised", "A variation was raised"], ["cost_absorbed", "We are absorbing the cost"]];

/** A new or revised drawing. Measurements are optional, but without them GeoCore cannot compare quantities. */
function DrawingForm({ drawing, onSave, onCancel }: { drawing: ProjectDrawing | null; onSave: (data: Record<string, unknown>) => Promise<void>; onCancel: () => void }) {
  const last = drawing?.revisions.reduce((a, b) => (b.number > a.number ? b : a));
  const [title, setTitle] = useState("");
  const [summary, setSummary] = useState("");
  const [notes, setNotes] = useState("");
  const [takeoff, setTakeoff] = useState<TakeoffDraft | null>(() => (last?.spec ? fromSpec(last.spec) : null));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onSave({ ...(drawing ? {} : { title: title.trim() }), change_summary: summary.trim() || null, internal_notes: notes.trim() || null, takeoff: takeoff ? toSpec(takeoff) : null });
    } catch (err) {
      setError(problemText(err, "The drawing could not be saved."));
      setBusy(false);
    }
  }
  return (
    <form onSubmit={submit} className="space-y-4" aria-label={drawing ? `New revision of ${drawing.title}` : "New drawing"}>
      <div className="grid gap-3 sm:grid-cols-2">
        {drawing
          ? <Field label="What changed" htmlFor="drawing-summary" required><Input id="drawing-summary" required value={summary} onChange={(e) => setSummary(e.target.value)} /></Field>
          : <Field label="Drawing name" htmlFor="drawing-title" required><Input id="drawing-title" required value={title} placeholder="e.g. Kitchen template" onChange={(e) => setTitle(e.target.value)} /></Field>}
        <Field label="Internal notes" htmlFor="drawing-notes" hint="Never shown to the customer."><Textarea id="drawing-notes" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} aria-describedby="drawing-notes-hint" /></Field>
      </div>
      {takeoff ? <TakeoffEditor value={takeoff} onChange={setTakeoff} /> : <Button variant="outline" size="sm" onClick={() => setTakeoff(newTakeoff())}>Add measurements</Button>}
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <div className="flex gap-2"><Button type="submit" disabled={busy}>{busy ? "Saving…" : drawing ? "Save revision" : "Save drawing"}</Button><Button variant="ghost" onClick={onCancel}>Cancel</Button></div>
    </form>
  );
}

export function ProjectDrawingsPanel({ projectId, currency = "GBP" }: { projectId: string; currency?: string }) {
  const { canApproveFinancials } = useAuth();
  const [drawings, setDrawings] = useState<ProjectDrawing[] | null>(null);
  const [ready, setReady] = useState<FabricationReadiness | null>(null);
  const [slabs, setSlabs] = useState<SlabReconciliation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<ProjectDrawing | "new" | null>(null);
  const [form, setForm] = useState<{ revision: string; kind: "file" | "customer" | "reject" | "review" } | null>(null);

  const load = useCallback(() =>
    Promise.all([api.getProjectDrawings(projectId), api.getFabricationReadiness(projectId), api.getSlabReconciliation(projectId)])
      .then(([d, r, s]) => { setDrawings(d); setReady(r); setSlabs(s); })
      .catch((err) => setError(problemText(err, "Could not load the drawings."))), [projectId]);
  useEffect(() => { void load(); }, [load]);

  async function act(work: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try { await work(); await load(); } catch (err) { setError(problemText(err, "That did not work. Refresh and try again.")); } finally { setBusy(false); }
  }
  async function save(work: () => Promise<unknown>) { await work(); setForm(null); setEditing(null); await load(); }

  if (!drawings) return <p role={error ? "alert" : undefined} className={error ? "text-sm text-danger" : "text-sm text-muted"}>{error ?? "Loading…"}</p>;

  function revisionRow(drawing: ProjectDrawing, r: DrawingRevision) {
    const [label, tone] = STATUS[r.status] ?? [r.status, "neutral"];
    const change = r.impact?.estimated_material_cost_change;
    const opened = form?.revision === r.id ? form.kind : null;
    const customerSaid = r.decisions.some((d) => d.party === "customer" && d.decision === "approved");
    return (
      <li key={r.id} className="space-y-3 border-t border-border py-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-sm font-medium text-foreground">Revision {r.number} <span className="font-normal text-muted">{formatDate(r.created_at)}</span></p>
          <Badge tone={tone}>{label}</Badge>
        </div>
        {r.change_summary && <p className="text-sm text-foreground">{r.change_summary}</p>}
        {r.internal_notes && <p className="text-sm text-muted">Internal: {r.internal_notes}</p>}
        {r.impact?.quantities_changed && <p className="rounded-lg bg-warning/12 px-3 py-2 text-sm text-warning">Quantities changed from {r.impact.basis}. Estimated material cost change: {amount(change, currency)}.</p>}
        {r.review_outcome && <p className="text-sm text-muted">Reviewed: {OUTCOMES.find(([k]) => k === r.review_outcome)?.[1]}. {r.review_note}</p>}
        {r.decisions.map((d) => <p key={`${d.party}-${d.created_at}`} className="text-sm text-muted">{d.decision === "approved" ? "Approved" : "Rejected"} by {d.decided_by_name} ({d.party}){d.evidence ? `: ${d.evidence}` : ""}</p>)}
        {r.takeoff && <details><summary className="cursor-pointer text-sm font-medium text-accent">Measured quantities</summary><div className="mt-3"><TakeoffSummary result={r.takeoff} /></div></details>}
        <div className="flex flex-wrap gap-2">
          {r.original_filename && <Button variant="outline" size="sm" onClick={() => act(() => api.downloadDrawingFile(r.id, r.original_filename!))}>Download {r.original_filename}</Button>}
          {r.status === "draft" && <>
            <Button variant="outline" size="sm" onClick={() => setForm({ revision: r.id, kind: "file" })}>{r.original_filename ? "Replace file" : "Upload file"}</Button>
            <Button size="sm" disabled={busy} onClick={() => act(() => api.actOnDrawing(r.id, "submit"))}>Send for approval</Button>
          </>}
          {r.status === "submitted" && <>
            {!customerSaid && <Button variant="outline" size="sm" onClick={() => setForm({ revision: r.id, kind: "customer" })}>Record customer decision</Button>}
            {canApproveFinancials && <Button size="sm" disabled={busy} onClick={() => act(() => api.actOnDrawing(r.id, "contractor-decision", { party: "contractor", decision: "approved", decided_by_name: "me" }))}>Approve for production</Button>}
            {canApproveFinancials && <Button variant="ghost" size="sm" onClick={() => setForm({ revision: r.id, kind: "reject" })}>Reject</Button>}
            <Button variant="ghost" size="sm" disabled={busy} onClick={() => act(() => api.actOnDrawing(r.id, "withdraw"))}>Withdraw</Button>
          </>}
          {r.status === "approved" && r.review_status === "pending" && (canApproveFinancials
            ? <Button size="sm" onClick={() => setForm({ revision: r.id, kind: "review" })}>Review the change</Button>
            : <span className="text-sm text-warning">The quantity change needs the owner&apos;s review.</span>)}
        </div>
        {opened === "file" && <ActionForm title="Drawing file" submitLabel="Upload" onCancel={() => setForm(null)} fields={[{ name: "file", label: "PDF or image", type: "file", required: true, accept: ".pdf,.png,.jpg,.jpeg" }]} onSubmit={(_, file) => save(() => api.uploadDrawingFile(r.id, file!))} />}
        {opened === "customer" && <ActionForm title="Customer decision" submitLabel="Record" onCancel={() => setForm(null)}
          fields={[{ name: "decision", label: "Decision", type: "select", options: [["approved", "Approved"], ["rejected", "Rejected"]] }, { name: "decided_by_name", label: "Who decided", required: true },
            { name: "evidence", label: "How they told you", required: true, hint: "Signed copy, email or meeting, with the date." }]}
          onSubmit={(v) => save(() => api.actOnDrawing(r.id, "customer-decision", { party: "customer", ...v }))} />}
        {opened === "reject" && <ActionForm title={`Reject revision ${r.number}`} submitLabel="Reject" onCancel={() => setForm(null)} fields={[{ name: "evidence", label: "Reason", required: true }]}
          onSubmit={(v) => save(() => api.actOnDrawing(r.id, "contractor-decision", { party: "contractor", decision: "rejected", decided_by_name: "me", ...v }))} />}
        {opened === "review" && <ActionForm title={`What happens about the change in ${drawing.title}?`} submitLabel="Save review" onCancel={() => setForm(null)}
          fields={[{ name: "outcome", label: "Decision", type: "select", options: OUTCOMES }, { name: "note", label: "Note", required: true }]} onSubmit={(v) => save(() => api.actOnDrawing(r.id, "review", v))} />}
      </li>
    );
  }

  return (
    <div className="space-y-4">
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      {ready && (
        <Card>
          <CardHeader className="flex items-center justify-between gap-3"><CardTitle>Ready to cut</CardTitle><Badge tone={ready.ready ? "success" : "warning"}>{ready.ready ? "Ready" : "Not ready"}</Badge></CardHeader>
          <CardContent>{ready.ready ? <p className="text-sm text-muted">The production drawing is approved and the material is here.</p> : <ul className="list-disc space-y-1 pl-5 text-sm text-foreground">{ready.blockers.map((b) => <li key={b}>{b}</li>)}</ul>}</CardContent>
        </Card>
      )}
      {drawings.map((d) => (
        <Card key={d.id}>
          <CardHeader className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="font-semibold text-foreground">{d.title}</h3>
            {editing === null && !d.revisions.some((r) => r.status === "draft" || r.status === "submitted") && <Button variant="outline" size="sm" onClick={() => setEditing(d)}>New revision</Button>}
          </CardHeader>
          <CardContent>
            {editing === d && <DrawingForm drawing={d} onCancel={() => setEditing(null)} onSave={(data) => save(() => api.reviseDrawing(d.id, data))} />}
            <ul>{[...d.revisions].sort((a, b) => b.number - a.number).map((r) => revisionRow(d, r))}</ul>
            <CompareRevisions drawing={d} />
          </CardContent>
        </Card>
      ))}
      {drawings.length === 0 && editing === null && <Card><EmptyState title="No drawings yet" description="Add the template drawing. Cutting starts only from a drawing that you and the customer approved." /></Card>}
      {editing === "new" ? <Card><CardContent><DrawingForm drawing={null} onCancel={() => setEditing(null)} onSave={(data) => save(() => api.createDrawing(projectId, data))} /></CardContent></Card>
        : editing === null && <Button onClick={() => setEditing("new")}>Add drawing</Button>}
      {slabs && slabs.materials.length > 0 && (
        <Card>
          <CardHeader><CardTitle>Slabs: estimated and used</CardTitle></CardHeader>
          <CardContent className="overflow-x-auto" tabIndex={0} role="region" aria-label="Slabs estimated and used">
            <table className="w-full min-w-[34rem] text-right text-sm tabular-nums">
              <thead className="text-xs text-muted"><tr><th scope="col" className="py-2 text-left font-medium">Material</th>{["Estimated", "Reserved", "Cut", "Kept as remnant", "Waste"].map((h) => <th key={h} scope="col" className="py-2 pl-3 font-medium">{h}</th>)}</tr></thead>
              <tbody>{slabs.materials.map((m) => <tr key={m.material} className="border-t border-border"><th scope="row" className="py-2 text-left font-normal">{m.material}</th><td>{m.estimated_slabs ?? "Unknown"}</td><td>{m.reserved_slabs}</td><td>{m.consumed_slabs}</td><td>{m.remnant_area_m2} m²</td><td>{m.waste_area_m2} m²{m.actual_waste_percent ? ` (${m.actual_waste_percent}%)` : ""}</td></tr>)}</tbody>
            </table>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
