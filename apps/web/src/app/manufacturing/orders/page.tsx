"use client";

import { useMemo, useState } from "react";

import { BatchSelect, FacilitySelect, useFacilities, useVariants } from "@/components/Inventory";
import { MBadge, usePaged } from "@/components/Manufacturing";
import { ReasonButton } from "@/components/Sales";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api, newIdempotencyKey } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { formatQty } from "@/lib/inventory";
import {
  PRODUCTION_STATUS_LABELS,
  issueBody,
  issueLineProblem,
  materialsComplete,
  stillToIssue,
  type Bom,
  type IssueDraft,
  type ProductionOrder,
  type ProductionStatus,
} from "@/lib/manufacturing";
import { isDecimal } from "@/lib/sales";
import { useSession } from "@/lib/session";

const FILTERS: { label: string; statuses: ProductionStatus[] }[] = [
  { label: "Open", statuses: ["planned", "released", "in_progress"] },
  { label: "Completed", statuses: ["completed"] },
  { label: "Cancelled", statuses: ["cancelled"] },
  { label: "All", statuses: [] },
];

export default function ProductionOrdersPage() {
  const { can } = useSession();
  const canRead = can("manufacturing.read");
  const [filter, setFilter] = useState(0);
  const [creating, setCreating] = useState(false);
  const { load, refresh } = usePaged<ProductionOrder>("/manufacturing/production-orders", { status: FILTERS[filter]?.statuses, page_size: 50 }, canRead);
  if (!canRead) return <NoAccess what="production orders" />;
  return (
    <>
      <div className="page-header">
        <div>
          <h1>Production orders</h1>
          <p className="muted">Plan from an approved BOM, release, issue materials from stock, then complete. The output batch waits for QC tests and release by someone else.</p>
        </div>
        {can("manufacturing.production.manage") ? (
          <button className="btn btn-primary no-print" type="button" onClick={() => setCreating(!creating)}>
            New production order
          </button>
        ) : null}
      </div>
      {creating ? (
        <NewOrder
          onDone={() => {
            setCreating(false);
            setFilter(0);
            refresh();
          }}
          onCancel={() => setCreating(false)}
        />
      ) : null}
      <div className="segmented" role="group" aria-label="Filter orders" style={{ marginBottom: 12 }}>
        {FILTERS.map((f, i) => (
          <button key={f.label} type="button" aria-pressed={filter === i} onClick={() => setFilter(i)}>
            {f.label}
          </button>
        ))}
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No production orders here." /> : null}
      {load.status === "ok" ? (
        <div className="stack">
          {load.data.items.map((o) => (
            <OrderCard key={`${o.id}:${o.version}`} listed={o} onChange={() => void refresh()} />
          ))}
        </div>
      ) : null}
    </>
  );
}

function OrderCard({ listed, onChange }: { listed: ProductionOrder; onChange: () => void }) {
  const { can } = useSession();
  const [detail, setDetail] = useState<ProductionOrder | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const o = detail ?? listed;
  const manage = can("manufacturing.production.manage");

  async function open() {
    try {
      const { data } = await api<ProductionOrder>(`/manufacturing/production-orders/${listed.id}`);
      setDetail(data);
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    }
  }
  async function act(path: string, body?: unknown) {
    setError(null);
    try {
      await api(`/manufacturing/production-orders/${o.id}/${path}`, { method: "POST", body, ifMatch: `"${o.version}"` });
      onChange();
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    }
  }

  return (
    <section className="card stack-sm">
      <div className="row" style={{ justifyContent: "space-between", alignItems: "baseline" }}>
        <h2 className="section" style={{ margin: 0 }}>
          {o.production_order_number} · {formatQty(o.planned_quantity)}
        </h2>
        <MBadge status={o.status} label={PRODUCTION_STATUS_LABELS[o.status]} />
      </div>
      <dl className="kv">
        <dt>Product</dt>
        <dd>
          {o.sku} — {o.name} (BOM {o.bom_version})
        </dd>
        <dt>Plant</dt>
        <dd>{o.facility_name}</dd>
        {o.output_batch_number ? (
          <>
            <dt>Output</dt>
            <dd>
              {formatQty(o.actual_output)} in batch {o.output_batch_number} — release it on the Batch quality page
            </dd>
          </>
        ) : null}
        {o.cancel_reason ? (
          <>
            <dt>Cancelled</dt>
            <dd>{o.cancel_reason}</dd>
          </>
        ) : null}
        <dt>Created</dt>
        <dd>
          {formatDateTime(o.created_at)} · {o.created_by?.full_name ?? "—"}
        </dd>
      </dl>
      {detail === null ? (
        <button className="btn btn-secondary no-print" type="button" onClick={() => void open()}>
          Show materials
        </button>
      ) : (
        <>
          <table className="table">
            <thead>
              <tr>
                <th>Material</th>
                <th>Needed</th>
                <th>Issued</th>
              </tr>
            </thead>
            <tbody>
              {o.materials.map((m) => (
                <tr key={m.bom_item_id}>
                  <td>
                    {m.sku} — {m.name}
                  </td>
                  <td>{formatQty(m.required)}</td>
                  <td>{formatQty(m.issued)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {o.issues.length > 0 ? (
            <ul className="muted small">
              {o.issues.map((i) => (
                <li key={i.id}>
                  {formatQty(i.quantity)} of {i.sku}
                  {i.batch_number ? ` from batch ${i.batch_number}` : ""} · {i.issued_by?.full_name ?? "—"} · {formatDateTime(i.issued_at)}
                </li>
              ))}
            </ul>
          ) : null}
        </>
      )}
      {manage ? (
        <div className="row no-print">
          {o.status === "planned" ? (
            <button className="btn btn-primary" type="button" onClick={() => void act("release")}>
              Release
            </button>
          ) : null}
          {o.status === "planned" || o.status === "released" ? (
            <ReasonButton label="Cancel order" danger prompt="Why is this order cancelled?" onConfirm={(reason) => act("cancel", { reason })} />
          ) : null}
        </div>
      ) : null}
      {manage && detail && (o.status === "released" || o.status === "in_progress") ? <IssueForm order={o} onDone={onChange} /> : null}
      {manage && detail && o.status === "in_progress" ? <CompleteForm order={o} onDone={onChange} /> : null}
      {error ? <ErrorNotice error={error} /> : null}
    </section>
  );
}

function IssueForm({ order, onDone }: { order: ProductionOrder; onDone: () => void }) {
  const variants = useVariants();
  const [drafts, setDrafts] = useState<IssueDraft[]>(order.materials.map((m) => ({ bomItemId: m.bom_item_id, batchId: "", quantity: "" })));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [key] = useState(newIdempotencyKey);
  const set = (i: number, patch: Partial<IssueDraft>) => setDrafts(drafts.map((d, j) => (j === i ? { ...d, ...patch } : d)));
  const problems = drafts.map((d, i) => issueLineProblem(d, variants.find((v) => v.id === order.materials[i]?.input_variant_id)?.batch_tracked ?? true));
  const body = issueBody(drafts);
  const valid = body.lines.length > 0 && problems.every((p) => p === null);
  return (
    <form
      className="card stack-sm"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!valid) return;
        setBusy(true);
        setError(null);
        try {
          await api(`/manufacturing/production-orders/${order.id}/issue-materials`, { method: "POST", idempotencyKey: key, body });
          onDone();
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          setError(err);
        } finally {
          setBusy(false);
        }
      }}
    >
      <h3 className="section">Issue materials</h3>
      <p className="muted small">Leave a quantity blank to skip that line. Stock is taken from this plant, from released, unexpired batches only.</p>
      {order.materials.map((m, i) => {
        const variant = variants.find((v) => v.id === m.input_variant_id);
        const left = stillToIssue(m);
        return (
          <div className="grid" key={m.bom_item_id}>
            {variant?.batch_tracked ? (
              <BatchSelect productId={variant.product_id} usableOnly value={drafts[i]?.batchId ?? ""} onChange={(id) => set(i, { batchId: id })} label={`${m.sku} batch`} />
            ) : (
              <div>
                <span className="muted small">{m.sku}</span>
              </div>
            )}
            <label>
              Quantity ({m.required.unit}){left > 0 ? ` · ${left} still needed` : ""}
              <input inputMode="decimal" value={drafts[i]?.quantity ?? ""} onChange={(e) => set(i, { quantity: e.target.value })} />
            </label>
            {problems[i] ? <span className="field-error">{problems[i]}</span> : null}
          </div>
        );
      })}
      {error ? <ErrorNotice error={error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={!valid || busy}>
          {busy ? "Issuing…" : "Issue materials"}
        </button>
      </div>
    </form>
  );
}

function CompleteForm({ order, onDone }: { order: ProductionOrder; onDone: () => void }) {
  const [output, setOutput] = useState("");
  const [batchNumber, setBatchNumber] = useState("");
  const [made, setMade] = useState("");
  const [expiry, setExpiry] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [key] = useState(newIdempotencyKey);
  const ready = materialsComplete(order);
  const valid = ready && isDecimal(output) && Number(output) > 0 && batchNumber.trim() && made;
  return (
    <form
      className="card stack-sm"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!valid) return;
        setBusy(true);
        setError(null);
        try {
          await api(`/manufacturing/production-orders/${order.id}/complete`, {
            method: "POST",
            idempotencyKey: key,
            body: { actual_output: { value: output.trim() }, batch_number: batchNumber.trim(), manufacture_date: made, ...(expiry ? { expiry_date: expiry } : {}) },
          });
          onDone();
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          setError(err);
        } finally {
          setBusy(false);
        }
      }}
    >
      <h3 className="section">Complete production</h3>
      {!ready ? <p className="muted small">Every BOM line needs some material issued before the order can be completed.</p> : null}
      <div className="grid">
        <label>
          Actual output ({order.planned_quantity.unit})
          <input inputMode="decimal" value={output} onChange={(e) => setOutput(e.target.value)} required />
        </label>
        <label>
          Batch number
          <input value={batchNumber} onChange={(e) => setBatchNumber(e.target.value)} required />
        </label>
        <label>
          Manufactured on
          <input type="date" value={made} onChange={(e) => setMade(e.target.value)} required />
        </label>
        <label>
          Expiry date
          <input type="date" value={expiry} onChange={(e) => setExpiry(e.target.value)} />
        </label>
      </div>
      {error ? <ErrorNotice error={error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={!valid || busy}>
          {busy ? "Completing…" : "Complete and create batch"}
        </button>
      </div>
    </form>
  );
}

function NewOrder({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const { facilities } = useFacilities();
  const plants = useMemo(() => facilities.filter((f) => f.facility_type === "manufacturing" || f.facility_type === "combined"), [facilities]);
  const { load } = usePaged<Bom>("/manufacturing/boms", { status: ["approved"], page_size: 100 }, true);
  const [facilityId, setFacilityId] = useState("");
  const [bomId, setBomId] = useState("");
  const [quantity, setQuantity] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const boms = load.status === "ok" ? load.data.items : [];
  const bom = boms.find((b) => b.id === bomId);
  const valid = facilityId && bom && isDecimal(quantity) && Number(quantity) > 0;
  return (
    <form
      className="card stack-sm"
      style={{ marginBottom: 16 }}
      onSubmit={async (e) => {
        e.preventDefault();
        if (!valid) return;
        setBusy(true);
        setError(null);
        try {
          await api("/manufacturing/production-orders", { method: "POST", body: { facility_id: facilityId, bom_id: bomId, planned_quantity: { value: quantity.trim() } } });
          onDone();
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          setError(err);
        } finally {
          setBusy(false);
        }
      }}
    >
      <h2 className="section">New production order</h2>
      <div className="grid">
        <FacilitySelect label="Plant" value={facilityId} onChange={setFacilityId} facilities={plants} />
        <label>
          Approved BOM
          <select value={bomId} onChange={(e) => setBomId(e.target.value)} required>
            <option value="">Choose a BOM</option>
            {boms.map((b) => (
              <option key={b.id} value={b.id}>
                {b.output_sku} {b.bom_version} — makes {formatQty(b.output_quantity)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Quantity to make{bom ? ` (${bom.output_quantity.unit})` : ""}
          <input inputMode="decimal" value={quantity} onChange={(e) => setQuantity(e.target.value)} required />
        </label>
      </div>
      {error ? <ErrorNotice error={error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={!valid || busy}>
          {busy ? "Saving…" : "Create order"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
