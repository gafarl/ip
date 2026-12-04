"use client";

// Shared pieces for shipments, POD and claims screens (phase 4b).

import { useState } from "react";

import { ErrorNotice } from "@/components/States";
import { ApiError, api, newIdempotencyKey } from "@/lib/api";
import { ACCEPTED_FILES, MAX_FILE_BYTES, deliveryTone, openFile, type Shipment, type StoredFile } from "@/lib/delivery";

export function DBadge({ status, label }: { status: string; label: string }) {
  return <span className={`badge ${deliveryTone(status)}`}>{label}</span>;
}

/** Local datetime-input value ("YYYY-MM-DDTHH:mm") for now. */
export function nowLocal(): string {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
}

/** datetime-local value → ISO string with the browser's offset, or undefined when empty. */
export function toIso(local: string): string | undefined {
  return local ? new Date(local).toISOString() : undefined;
}

export function FileLink({ file }: { file: StoredFile }) {
  const [error, setError] = useState<string | null>(null);
  return (
    <>
      <button
        type="button"
        className="link-button"
        onClick={() => openFile(file.id, file.file_name).catch((e: unknown) => setError(e instanceof ApiError ? e.message : "Download failed."))}
      >
        {file.file_name}
      </button>
      {error ? <span className="small" style={{ color: "var(--error-text)" }}> {error}</span> : null}
    </>
  );
}

/** A file input that checks type and size before anything is uploaded. */
export function FilePicker({ label, onChange }: { label: string; onChange: (file: File | null, problem: string | null) => void }) {
  return (
    <label>
      {label}
      <input
        type="file"
        accept={ACCEPTED_FILES}
        onChange={(e) => {
          const file = e.target.files?.[0] ?? null;
          if (!file) return onChange(null, null);
          if (file.size > MAX_FILE_BYTES) return onChange(null, "Files can be at most 10 MB.");
          if (!ACCEPTED_FILES.split(",").includes(file.type)) return onChange(null, "Use a PDF, JPEG, PNG or WebP file.");
          onChange(file, null);
        }}
      />
      <span className="muted small">PDF, JPEG, PNG or WebP, up to 10 MB.</span>
    </label>
  );
}

const MODES: [string, string][] = [
  ["road", "Road"],
  ["courier", "Courier"],
  ["rail", "Rail"],
  ["air", "Air"],
  ["sea", "Sea"],
  ["other", "Other"],
];

/** Register the shipment for a dispatched dispatch (one shipment per dispatch, ADR 0008). */
export function ShipmentForm({ dispatchId, onCreated }: { dispatchId: string; onCreated: (s: Shipment) => void }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({
    transporter_name: "",
    transport_mode: "road",
    vehicle_number: "",
    driver_phone: "",
    lr_number: "",
    tracking_reference: "",
    expected_delivery_at: "",
    notes: "",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [key] = useState(newIdempotencyKey);

  if (!open) {
    return (
      <button type="button" className="btn btn-primary" onClick={() => setOpen(true)}>
        Register shipment
      </button>
    );
  }
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  return (
    <form
      className="stack-sm"
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
          const body: Record<string, string> = { transporter_name: form.transporter_name.trim(), transport_mode: form.transport_mode, tracking_mode: "manual" };
          for (const k of ["vehicle_number", "driver_phone", "lr_number", "tracking_reference", "notes"] as const) {
            if (form[k].trim()) body[k] = form[k].trim();
          }
          const expected = toIso(form.expected_delivery_at);
          if (expected) body.expected_delivery_at = expected;
          const { data } = await api<Shipment>(`/dispatches/${dispatchId}/shipments`, { method: "POST", body, idempotencyKey: key });
          onCreated(data);
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          setError(err);
        } finally {
          setBusy(false);
        }
      }}
    >
      <label>
        Transporter
        <input value={form.transporter_name} maxLength={120} required onChange={set("transporter_name")} />
      </label>
      <div className="grid">
        <label>
          Mode
          <select value={form.transport_mode} onChange={set("transport_mode")}>
            {MODES.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </label>
        <label>
          LR / docket number
          <input value={form.lr_number} maxLength={60} onChange={set("lr_number")} />
        </label>
        <label>
          Vehicle number
          <input value={form.vehicle_number} maxLength={60} onChange={set("vehicle_number")} />
        </label>
        <label>
          Driver phone
          <input value={form.driver_phone} inputMode="tel" maxLength={20} onChange={set("driver_phone")} />
        </label>
        <label>
          Tracking reference
          <input value={form.tracking_reference} maxLength={60} onChange={set("tracking_reference")} />
        </label>
        <label>
          Expected delivery
          <input type="datetime-local" value={form.expected_delivery_at} onChange={set("expected_delivery_at")} />
        </label>
      </div>
      <label>
        Notes
        <textarea rows={2} maxLength={1000} value={form.notes} onChange={set("notes")} />
      </label>
      <p className="muted small">Tracking is manual for now: staff record each update from the transporter.</p>
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={busy || !form.transporter_name.trim()}>
          {busy ? "Saving…" : "Register shipment"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
      {error ? <ErrorNotice error={error} /> : null}
    </form>
  );
}
