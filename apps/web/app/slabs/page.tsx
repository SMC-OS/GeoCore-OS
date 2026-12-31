"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { ActionForm } from "@/components/ui/ActionForm";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardContent, EmptyState } from "@/components/ui/Card";
import { Field, Input, Select } from "@/components/ui/Field";
import { api, problemText } from "@/lib/api";
import type { Project } from "@/types/project";
import type { Slab } from "@/types/stone";

const STATUS = { available: ["Available", "success"], reserved: ["Reserved", "info"], consumed: ["Cut", "neutral"], damaged: ["Damaged", "danger"] } as const;
const FAMILIES: Array<[string, string]> = [["quartz", "Quartz"], ["granite", "Granite"], ["marble", "Marble"], ["porcelain", "Porcelain"], ["sintered", "Sintered stone"], ["quartzite", "Quartzite"], ["other", "Other"]];
type Action = "reserve" | "consume" | "damage";

export default function SlabsPage() {
  const router = useRouter();
  const { isAuthenticated, isReady, role } = useAuth();
  const [slabs, setSlabs] = useState<Slab[] | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [status, setStatus] = useState("");
  const [material, setMaterial] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState<{ id: string; action: Action } | null>(null);
  const allowed = role === "Owner" || role === "Staff";

  const load = useCallback(() => api.getSlabs({ status, material }).then((rows) => { setSlabs(rows); setError(null); }).catch((err) => setError(problemText(err, "Could not load slab stock."))), [status, material]);
  useEffect(() => {
    if (isReady && !isAuthenticated) router.replace("/login");
    if (!isReady || !isAuthenticated || !allowed) return;
    const wait = setTimeout(load, material ? 250 : 0);
    return () => clearTimeout(wait);
  }, [isReady, isAuthenticated, allowed, load, material, router]);
  useEffect(() => { if (isAuthenticated && allowed) api.getProjects(200).then(setProjects).catch(() => {}); }, [isAuthenticated, allowed]);

  if (!isReady || !isAuthenticated) return null;
  if (!allowed) return <p className="text-sm text-muted">Only the owner and staff can see slab stock.</p>;
  const name = (id: string | null) => projects.find((p) => p.id === id)?.name ?? "this job";
  const done = async (work: Promise<unknown>) => { await work; setForm(null); setAdding(false); await load(); };

  return (
    <div className="mx-auto max-w-5xl">
      <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div><h1 className="text-2xl font-semibold tracking-tight text-foreground sm:text-3xl">Slab stock</h1><p className="mt-1 text-sm text-muted">Every slab and remnant you hold, and the job it is kept for.</p></div>
        {!adding && <Button size="lg" onClick={() => setAdding(true)}>Add slabs</Button>}
      </div>
      {adding && (
        <div className="mb-4"><ActionForm title="Add slabs" submitLabel="Add to stock" onCancel={() => setAdding(false)}
          fields={[{ name: "material_name", label: "Material", required: true }, { name: "material_family", label: "Type of stone", type: "select", options: FAMILIES }, { name: "finish", label: "Finish" },
            { name: "thickness_mm", label: "Thickness (mm)", type: "number", required: true }, { name: "length_mm", label: "Length (mm)", type: "number", required: true }, { name: "width_mm", label: "Width (mm)", type: "number", required: true },
            { name: "quantity", label: "How many", type: "number", initial: "1", required: true }, { name: "location", label: "Where it is kept" }, { name: "supplier_name", label: "Supplier" }, { name: "supplier_reference", label: "Batch or slab number" }, { name: "unit_cost", label: "Cost each", type: "number" }]}
          onSubmit={(v) => done(api.addSlabs({ ...Object.fromEntries(Object.entries(v).map(([k, x]) => [k, x || null])), quantity: Number(v.quantity) }))} /></div>
      )}
      <div className="mb-4 grid gap-3 sm:grid-cols-[1fr_12rem]">
        <Field label="Find a material" htmlFor="slab-search"><Input id="slab-search" type="search" value={material} onChange={(e) => setMaterial(e.target.value)} /></Field>
        <Field label="Status" htmlFor="slab-status"><Select id="slab-status" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option>{Object.entries(STATUS).map(([k, [label]]) => <option key={k} value={k}>{label}</option>)}</Select></Field>
      </div>
      {error && <p role="alert" className="mb-3 text-sm text-danger">{error}</p>}
      {slabs === null && !error && <p className="text-sm text-muted">Loading…</p>}
      {slabs?.length === 0 && <Card><EmptyState title={status || material ? "No slabs match" : "No slabs in stock"} description={status || material ? "Try another material or status." : "Add the slabs you hold so that each one can be kept for a job."} /></Card>}
      <ul className="space-y-3">
        {slabs?.map((s) => (
          <li key={s.id}><Card><CardContent className="space-y-3">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="font-medium text-foreground">{s.material_name} {s.is_remnant && <Badge tone="champagne">Remnant</Badge>}</p>
                <p className="text-sm tabular-nums text-muted">{s.reference}, {Number(s.length_mm)} x {Number(s.width_mm)} x {Number(s.thickness_mm)} mm, {s.area_m2} m²{s.finish ? `, ${s.finish}` : ""}{s.location ? `, ${s.location}` : ""}</p>
                {s.project_id && <p className="text-sm">{s.status === "consumed" ? "Cut for" : "Kept for"} <Link className="text-accent hover:underline" href={`/projects/${s.project_id}`}>{name(s.project_id)}</Link></p>}
              </div>
              <Badge tone={STATUS[s.status][1]}>{STATUS[s.status][0]}</Badge>
            </div>
            <div className="flex flex-wrap gap-2 empty:hidden">
              {s.status === "available" && <Button variant="outline" size="sm" onClick={() => setForm({ id: s.id, action: "reserve" })}>Reserve</Button>}
              {s.status === "reserved" && <>
                <Button variant="outline" size="sm" onClick={() => setForm({ id: s.id, action: "consume" })}>Record cutting</Button>
                <Button variant="ghost" size="sm" onClick={() => api.actOnSlab(s.id, "release").then(load).catch((err) => setError(problemText(err, "Could not release the slab.")))}>Release</Button>
              </>}
              {(s.status === "available" || s.status === "reserved") && <Button variant="ghost" size="sm" onClick={() => setForm({ id: s.id, action: "damage" })}>Report damage</Button>}
            </div>
            {form?.id === s.id && form.action === "reserve" && <ActionForm title={`Reserve ${s.reference}`} submitLabel="Reserve" onCancel={() => setForm(null)} fields={[{ name: "project_id", label: "Job", type: "select", required: true, options: [["", "Choose a job"], ...projects.filter((p) => p.status !== "complete").map((p): [string, string] => [p.id, p.name])] }]} onSubmit={(v) => done(api.actOnSlab(s.id, "reserve", v))} />}
            {form?.id === s.id && form.action === "consume" && <ActionForm title={`Cutting ${s.reference}`} submitLabel="Save" onCancel={() => setForm(null)}
              fields={[{ name: "used_area_m2", label: "Stone used (m²)", type: "number", required: true }, { name: "length_mm", label: "Remnant length (mm)", type: "number", hint: "Blank if nothing is worth keeping." }, { name: "width_mm", label: "Remnant width (mm)", type: "number" }]}
              onSubmit={(v) => done(api.actOnSlab(s.id, "consume", { used_area_m2: v.used_area_m2, remnants: v.length_mm || v.width_mm ? [{ length_mm: v.length_mm, width_mm: v.width_mm }] : [] }))} />}
            {form?.id === s.id && form.action === "damage" && <ActionForm title={`Damage to ${s.reference}`} submitLabel="Save" onCancel={() => setForm(null)} fields={[{ name: "reason", label: "What happened", required: true }]} onSubmit={(v) => done(api.actOnSlab(s.id, "damage", v))} />}
          </CardContent></Card></li>
        ))}
      </ul>
    </div>
  );
}
