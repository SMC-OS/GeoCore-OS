"use client";

import { useId, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Field, Input, Select, Textarea } from "@/components/ui/Field";
import { problemText } from "@/lib/api";

export interface FormField {
  name: string;
  label: string;
  type?: "text" | "number" | "date" | "textarea" | "select" | "file";
  options?: Array<[string, string]>;
  required?: boolean;
  hint?: string;
  initial?: string;
  accept?: string;
}

/** A short form for one action on a record. The server decides what is valid;
 * its answer is shown here and the typed values stay in place. */
export function ActionForm({ title, fields, submitLabel, onSubmit, onCancel }: {
  title: string;
  fields: FormField[];
  submitLabel: string;
  onSubmit: (values: Record<string, string>, file: File | null) => Promise<unknown>;
  onCancel: () => void;
}) {
  const uid = useId();
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(fields.map((f) => [f.name, f.initial ?? f.options?.[0]?.[0] ?? ""])));
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onSubmit(values, file);
    } catch (err) {
      setError(problemText(err, "That did not work. Check the details and try again."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} aria-label={title} className="space-y-3 rounded-lg border border-border bg-surface-raised p-4">
      <p className="text-sm font-semibold text-foreground">{title}</p>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {fields.map((f) => {
          const id = `${uid}-${f.name}`;
          const common = { id, required: f.required, "aria-describedby": f.hint ? `${id}-hint` : undefined };
          const change = (e: { target: { value: string } }) => setValues((v) => ({ ...v, [f.name]: e.target.value }));
          return (
            <Field key={f.name} label={f.label} htmlFor={id} hint={f.hint} required={f.required} className={f.type === "textarea" ? "sm:col-span-2 lg:col-span-3" : undefined}>
              {f.type === "select" ? (
                <Select {...common} value={values[f.name]} onChange={change}>{f.options?.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</Select>
              ) : f.type === "textarea" ? (
                <Textarea {...common} rows={2} value={values[f.name]} onChange={change} />
              ) : f.type === "file" ? (
                <Input {...common} type="file" accept={f.accept} className="py-1.5" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
              ) : (
                <Input {...common} type={f.type ?? "text"} {...(f.type === "number" ? { min: "0", step: "any", inputMode: "decimal" as const } : {})} value={values[f.name]} onChange={change} />
              )}
            </Field>
          );
        })}
      </div>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={busy}>{busy ? "Saving…" : submitLabel}</Button>
        <Button variant="ghost" size="sm" onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}
