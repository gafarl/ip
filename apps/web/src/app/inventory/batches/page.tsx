"use client";

import { useCallback, useEffect, useState } from "react";

import { Badge, FacilitySelect, useFacilities } from "@/components/Inventory";
import { ReasonButton } from "@/components/Sales";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { BATCH_STATUS_LABELS, type Batch, type BatchStatus } from "@/lib/inventory";
import { formatDate, type Paged, type Product } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: Paged<Batch> };

const FILTERS: { label: string; statuses: BatchStatus[] }[] = [
  { label: "Awaiting release", statuses: ["pending"] },
  { label: "Released", statuses: ["released"] },
  { label: "Quarantined", statuses: ["quarantined"] },
  { label: "Rejected", statuses: ["rejected"] },
  { label: "All", statuses: [] },
];

export default function BatchesPage() {
  const { can } = useSession();
  const canRead = can("inventory.read");
  const [filter, setFilter] = useState(4);
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    setLoad({ status: "loading" });
    try {
      const { data } = await api<Paged<Batch>>("/batches", { query: { status: FILTERS[filter]?.statuses, q: applied, page, page_size: 25 } });
      setLoad({ status: "ok", data });
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, [filter, applied, page]);

  useEffect(() => {
    if (!canRead) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, canRead]);

  if (!canRead) return <NoAccess what="batches" />;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Batches</h1>
          <p className="muted">New batches wait for quality release. Only released, unexpired batches can be reserved or dispatched.</p>
        </div>
        {can("inventory.batches.manage") ? (
          <button className="btn btn-primary no-print" type="button" onClick={() => setCreating(!creating)}>
            Register batch
          </button>
        ) : null}
      </div>
      {creating ? (
        <NewBatch
          onDone={() => {
            setCreating(false);
            setFilter(0);
            void refresh();
          }}
          onCancel={() => setCreating(false)}
        />
      ) : null}
      <div className="row" style={{ marginBottom: 12 }}>
        <div className="segmented" role="group" aria-label="Filter batches">
          {FILTERS.map((f, i) => (
            <button
              key={f.label}
              type="button"
              aria-pressed={filter === i}
              onClick={() => {
                setPage(1);
                setFilter(i);
              }}
            >
              {f.label}
            </button>
          ))}
        </div>
        <form
          className="row"
          style={{ flex: "1 1 260px" }}
          onSubmit={(e) => {
            e.preventDefault();
            setPage(1);
            setApplied(query.trim());
          }}
        >
          <label style={{ flex: "1 1 200px" }}>
            <span className="sr-only">Search</span>
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Batch number or product" />
          </label>
          <button className="btn btn-secondary" type="submit">
            Search
          </button>
        </form>
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No batches here." /> : null}
      {load.status === "ok" && load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Batch</th>
                  <th>Product</th>
                  <th>Made</th>
                  <th>Expires</th>
                  <th>Quality</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {load.data.items.map((b) => (
                  <BatchRow key={`${b.id}:${b.version}`} batch={b} onChange={() => void refresh()} />
                ))}
              </tbody>
            </table>
          </div>
          <div className="row" style={{ marginTop: 12, alignItems: "center" }}>
            <button className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Previous
            </button>
            <span className="muted small">
              Page {load.data.meta.page} · {load.data.meta.total} batches
            </span>
            <button className="btn btn-secondary" disabled={!load.data.meta.has_more} onClick={() => setPage(page + 1)}>
              Next
            </button>
          </div>
        </>
      ) : null}
    </>
  );
}

function BatchRow({ batch: b, onChange }: { batch: Batch; onChange: () => void }) {
  const { can } = useSession();
  const [error, setError] = useState<ApiError | null>(null);

  async function decide(status: Exclude<BatchStatus, "pending">, note?: string) {
    setError(null);
    try {
      await api(`/batches/${b.id}/quality`, { method: "POST", body: { status, ...(note ? { note } : {}) }, ifMatch: `"${b.version}"` });
      onChange();
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    }
  }

  return (
    <tr>
      <td>
        <strong>{b.batch_number}</strong>
        {b.notes ? <div className="muted small">{b.notes}</div> : null}
      </td>
      <td>
        {b.sku}
        <div className="muted small">{b.product_name}</div>
      </td>
      <td className="small">{formatDate(b.manufacture_date)}</td>
      <td className="small">
        {formatDate(b.expiry_date)}
        {b.expired ? (
          <div>
            <Badge status="cancelled" label="Expired" />
          </div>
        ) : null}
      </td>
      <td className="small">
        <Badge status={b.status} label={BATCH_STATUS_LABELS[b.status]} />
        {b.quality_decided_by ? (
          <div className="muted">
            {b.quality_decided_by.full_name}
            {b.quality_note ? ` · ${b.quality_note}` : ""}
          </div>
        ) : null}
      </td>
      <td className="no-print" style={{ minWidth: 200 }}>
        {can("inventory.batches.quality") && b.status !== "rejected" ? (
          <div className="row">
            {b.status !== "released" ? (
              <button className="btn btn-primary" type="button" onClick={() => void decide("released")}>
                Release
              </button>
            ) : null}
            {b.status !== "quarantined" ? (
              <ReasonButton label="Quarantine" prompt="Why is this batch quarantined?" onConfirm={(note) => decide("quarantined", note)} />
            ) : null}
            <ReasonButton label="Reject" danger prompt="Why is this batch rejected? This cannot be undone." onConfirm={(note) => decide("rejected", note)} />
          </div>
        ) : null}
        {error ? <ErrorNotice error={error} /> : null}
      </td>
    </tr>
  );
}

function NewBatch({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const { facilities } = useFacilities();
  const [products, setProducts] = useState<Product[]>([]);
  const [productId, setProductId] = useState("");
  const [number, setNumber] = useState("");
  const [facilityId, setFacilityId] = useState("");
  const [made, setMade] = useState("");
  const [expires, setExpires] = useState("");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => {
    api<Paged<Product>>("/products", { query: { page_size: 100, active: true } })
      .then(({ data }) => setProducts(data.items.filter((p) => p.batch_tracked)))
      .catch(() => setProducts([]));
  }, []);

  const datesOk = !made || !expires || expires >= made;
  return (
    <form
      className="card stack-sm"
      style={{ marginBottom: 16 }}
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
          await api("/batches", {
            method: "POST",
            body: {
              product_id: productId,
              batch_number: number.trim(),
              ...(facilityId ? { manufacturing_facility_id: facilityId } : {}),
              ...(made ? { manufacture_date: made } : {}),
              ...(expires ? { expiry_date: expires } : {}),
              ...(notes.trim() ? { notes: notes.trim() } : {}),
            },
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
      <h2 className="section">Register a batch</h2>
      <div className="grid">
        <label>
          Product
          <select value={productId} onChange={(e) => setProductId(e.target.value)} required>
            <option value="">Choose a batch-tracked product</option>
            {products.map((p) => (
              <option key={p.id} value={p.id}>
                {p.sku} — {p.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Batch number
          <input value={number} maxLength={60} onChange={(e) => setNumber(e.target.value)} required />
        </label>
        <FacilitySelect label="Made at (optional)" value={facilityId} onChange={setFacilityId} facilities={facilities} required={false} allLabel="Not recorded" />
        <label>
          Manufacture date
          <input type="date" value={made} onChange={(e) => setMade(e.target.value)} />
        </label>
        <label>
          Expiry date
          <input type="date" value={expires} onChange={(e) => setExpires(e.target.value)} aria-invalid={!datesOk} />
          {!datesOk ? <span className="small" style={{ color: "var(--danger, #b42318)" }}>Expiry cannot be before manufacture.</span> : null}
        </label>
        <label>
          Notes <span className="muted">(optional)</span>
          <input value={notes} maxLength={1000} onChange={(e) => setNotes(e.target.value)} />
        </label>
      </div>
      {error ? <ErrorNotice error={error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={busy || !productId || !number.trim() || !datesOk}>
          {busy ? "Saving…" : "Register batch"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
