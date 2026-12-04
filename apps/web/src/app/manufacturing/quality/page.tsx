"use client";

import { useCallback, useEffect, useState } from "react";

import { MBadge, usePaged } from "@/components/Manufacturing";
import { ReasonButton } from "@/components/Sales";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { BATCH_STATUS_LABELS, formatQty, type Batch } from "@/lib/inventory";
import { formatLimits, qcOutcomeProblem, type Genealogy, type QcSummary } from "@/lib/manufacturing";
import { isDecimal } from "@/lib/sales";
import { useSession } from "@/lib/session";

export default function BatchQualityPage() {
  const { can } = useSession();
  const canRead = can("manufacturing.read");
  const [onlyPending, setOnlyPending] = useState(true);
  const { load } = usePaged<Batch>("/batches", { status: onlyPending ? ["pending", "quarantined"] : undefined, page_size: 50 }, canRead);
  const [selected, setSelected] = useState<string | null>(null);
  if (!canRead) return <NoAccess what="batch quality" />;
  return (
    <>
      <div className="page-header">
        <div>
          <h1>Batch quality</h1>
          <p className="muted">Record QC tests, check where a batch came from, and release it. A batch made in production needs passing tests, and cannot be released by the person who completed its order.</p>
        </div>
      </div>
      <div className="segmented" role="group" aria-label="Filter batches" style={{ marginBottom: 12 }}>
        <button type="button" aria-pressed={onlyPending} onClick={() => setOnlyPending(true)}>
          Awaiting release
        </button>
        <button type="button" aria-pressed={!onlyPending} onClick={() => setOnlyPending(false)}>
          All batches
        </button>
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No batches here." /> : null}
      {load.status === "ok" ? (
        <div className="stack">
          {load.data.items.map((b) => (
            <section className="card stack-sm" key={b.id}>
              <div className="row" style={{ justifyContent: "space-between", alignItems: "baseline" }}>
                <h2 className="section" style={{ margin: 0 }}>
                  {b.batch_number} · {b.sku}
                </h2>
                <MBadge status={b.status === "released" ? "approved" : b.status === "rejected" ? "retired" : "draft"} label={BATCH_STATUS_LABELS[b.status]} />
              </div>
              <p className="muted small">{b.product_name}</p>
              <button className="btn btn-secondary no-print" type="button" onClick={() => setSelected(selected === b.id ? null : b.id)}>
                {selected === b.id ? "Hide quality details" : "Open quality details"}
              </button>
              {selected === b.id ? <BatchQuality batch={b} /> : null}
            </section>
          ))}
        </div>
      ) : null}
    </>
  );
}

function BatchQuality({ batch }: { batch: Batch }) {
  const { can } = useSession();
  const [summary, setSummary] = useState<QcSummary | null>(null);
  const [tree, setTree] = useState<Genealogy | null>(null);
  const [current, setCurrent] = useState(batch);
  const [error, setError] = useState<ApiError | null>(null);

  const reload = useCallback(async () => {
    try {
      const [s, g, b] = await Promise.all([
        api<QcSummary>(`/batches/${batch.id}/qc-tests`),
        api<Genealogy>(`/batches/${batch.id}/genealogy`),
        api<Batch>(`/batches/${batch.id}`),
      ]);
      setSummary(s.data);
      setTree(g.data);
      setCurrent(b.data);
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    }
  }, [batch.id]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void reload();
  }, [reload]);

  async function decide(status: "released" | "quarantined" | "rejected", note: string) {
    setError(null);
    try {
      await api(`/batches/${batch.id}/quality`, { method: "POST", body: { status, ...(note ? { note } : {}) }, ifMatch: `"${current.version}"` });
      await reload();
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    }
  }

  if (!summary || !tree) return error ? <ErrorNotice error={error} /> : <Loading />;
  return (
    <div className="stack-sm">
      <h3 className="section">Where it came from</h3>
      {tree.produced_by ? (
        <>
          <p>
            Made in {tree.produced_by.production_order_number} from:
          </p>
          <ul>
            {tree.inputs.map((i, n) => (
              <li key={n}>
                {formatQty(i.quantity)} of {i.sku}
                {i.batch_number ? ` (batch ${i.batch_number})` : ""}
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="muted small">Not made in production (received or opening stock).</p>
      )}
      {tree.used_in.length > 0 ? (
        <p className="small">
          Used as an input in: {tree.used_in.map((o) => `${o.production_order_number}${o.output_batch_number ? ` → ${o.output_batch_number}` : ""}`).join(", ")}
        </p>
      ) : null}
      <h3 className="section">QC tests</h3>
      {summary.tests.length === 0 ? <p className="muted small">No tests recorded.</p> : null}
      {summary.tests.length > 0 ? (
        <table className="table">
          <thead>
            <tr>
              <th>Parameter</th>
              <th>Limits</th>
              <th>Result</th>
              <th>Outcome</th>
              <th>By</th>
            </tr>
          </thead>
          <tbody>
            {summary.tests.map((t) => (
              <tr key={t.id} style={t.superseded ? { opacity: 0.55 } : undefined}>
                <td>{t.parameter}</td>
                <td>{formatLimits(t)}</td>
                <td>
                  {t.result_value ?? t.result_text}
                  {t.result_value && t.unit ? ` ${t.unit}` : ""}
                </td>
                <td>
                  <MBadge status={t.outcome} label={t.outcome === "pass" ? "Pass" : "Fail"} />
                  {t.superseded ? " (replaced)" : ""}
                </td>
                <td>
                  {t.tested_by?.full_name ?? "—"} · {formatDateTime(t.tested_at)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      {summary.blockers.map((b) => (
        <p className="field-error" key={b}>
          {b}
        </p>
      ))}
      {can("manufacturing.qc.record") ? <NewTest batchId={batch.id} onDone={() => void reload()} /> : null}
      {can("inventory.batches.quality") ? (
        <div className="row no-print">
          {current.status !== "released" ? (
            <button className="btn btn-primary" type="button" onClick={() => void decide("released", "")}>
              Release batch
            </button>
          ) : null}
          {current.status !== "quarantined" ? <ReasonButton label="Quarantine" prompt="Why is this batch quarantined?" onConfirm={(r) => decide("quarantined", r)} /> : null}
          {current.status !== "rejected" ? <ReasonButton label="Reject" danger prompt="Why is this batch rejected?" onConfirm={(r) => decide("rejected", r)} /> : null}
        </div>
      ) : null}
      {error ? <ErrorNotice error={error} /> : null}
    </div>
  );
}

function NewTest({ batchId, onDone }: { batchId: string; onDone: () => void }) {
  const [f, setF] = useState({ parameter: "", unit: "", spec_min: "", spec_max: "", result_value: "", result_text: "", outcome: "pass" as "pass" | "fail" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const numeric = (v: string) => v.trim() === "" || isDecimal(v, 6) || /^-?\d+(\.\d{1,6})?$/.test(v.trim());
  const mismatch = qcOutcomeProblem(f);
  const valid = f.parameter.trim() && (f.result_value.trim() || f.result_text.trim()) && numeric(f.result_value) && numeric(f.spec_min) && numeric(f.spec_max) && !mismatch;
  const text = (name: keyof typeof f, label: string, mode?: "decimal") => (
    <label>
      {label}
      <input inputMode={mode} value={f[name]} onChange={(e) => setF({ ...f, [name]: e.target.value })} />
    </label>
  );
  return (
    <form
      className="card stack-sm"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!valid) return;
        setBusy(true);
        setError(null);
        const clean = (v: string) => (v.trim() === "" ? undefined : v.trim());
        try {
          await api(`/batches/${batchId}/qc-tests`, {
            method: "POST",
            body: {
              parameter: f.parameter.trim(),
              unit: clean(f.unit),
              spec_min: clean(f.spec_min),
              spec_max: clean(f.spec_max),
              result_value: clean(f.result_value),
              result_text: clean(f.result_text),
              outcome: f.outcome,
            },
          });
          setF({ ...f, parameter: "", result_value: "", result_text: "" });
          onDone();
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          setError(err);
        } finally {
          setBusy(false);
        }
      }}
    >
      <h3 className="section">Record a test</h3>
      <p className="muted small">Enter the limits that apply to this test; they are not preset. A correction is a new test of the same parameter — the latest one counts.</p>
      <div className="grid">
        {text("parameter", "Parameter")}
        {text("unit", "Unit")}
        {text("spec_min", "Lower limit", "decimal")}
        {text("spec_max", "Upper limit", "decimal")}
        {text("result_value", "Result (number)", "decimal")}
        {text("result_text", "Result (text)")}
        <label>
          Outcome
          <select value={f.outcome} onChange={(e) => setF({ ...f, outcome: e.target.value as "pass" | "fail" })}>
            <option value="pass">Pass</option>
            <option value="fail">Fail</option>
          </select>
        </label>
      </div>
      {mismatch ? <p className="field-error">{mismatch}</p> : null}
      {error ? <ErrorNotice error={error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={!valid || busy}>
          {busy ? "Saving…" : "Record test"}
        </button>
      </div>
    </form>
  );
}
