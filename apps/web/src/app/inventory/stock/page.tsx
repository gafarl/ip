"use client";

import { Fragment, useCallback, useEffect, useMemo, useState } from "react";

import { BatchSelect, Badge, FacilitySelect, VariantSelect, useFacilities, useVariants } from "@/components/Inventory";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api, newIdempotencyKey } from "@/lib/api";
import { BATCH_STATUS_LABELS, batchBlock, formatQty, isZero, type Availability, type StockRow } from "@/lib/inventory";
import { formatDate, isDecimal, type Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: Paged<StockRow> };
type Form = "receive" | "transfer" | null;

export default function StockPage() {
  const { can } = useSession();
  const canRead = can("inventory.read");
  const { facilities } = useFacilities();
  const [facility, setFacility] = useState("");
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [form, setForm] = useState<Form>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    setLoad({ status: "loading" });
    try {
      const { data } = await api<Paged<StockRow>>("/inventory/stock", { query: { facility_id: facility, q: applied, page, page_size: 50 } });
      setLoad({ status: "ok", data });
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, [facility, applied, page]);

  useEffect(() => {
    if (!canRead) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, canRead]);

  if (!canRead) return <NoAccess what="inventory" />;

  const done = (message: string) => {
    setForm(null);
    setNotice(message);
    void refresh();
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Stock</h1>
          <p className="muted">
            On hand by facility and pack, from the stock ledger. Reserved stock is held for planned dispatches; only released, unexpired
            batches count as available.
          </p>
        </div>
        <div className="row no-print">
          {can("inventory.stock.receive") ? (
            <button className="btn btn-primary" type="button" onClick={() => setForm(form === "receive" ? null : "receive")}>
              Receive stock
            </button>
          ) : null}
          {can("inventory.stock.transfer") ? (
            <button className="btn btn-secondary" type="button" onClick={() => setForm(form === "transfer" ? null : "transfer")}>
              Transfer
            </button>
          ) : null}
        </div>
      </div>
      {notice ? (
        <div className="notice notice-ok" role="status">
          {notice}
        </div>
      ) : null}
      {form === "receive" ? <ReceiveForm onDone={done} onCancel={() => setForm(null)} /> : null}
      {form === "transfer" ? <TransferForm onDone={done} onCancel={() => setForm(null)} /> : null}
      <div className="row" style={{ marginBottom: 12 }}>
        <div style={{ flex: "0 1 280px" }}>
          <FacilitySelect
            label="Facility"
            value={facility}
            facilities={facilities}
            required={false}
            allLabel="All facilities"
            onChange={(id) => {
              setPage(1);
              setFacility(id);
            }}
          />
        </div>
        <form
          className="row"
          style={{ flex: "1 1 260px", alignItems: "flex-end" }}
          onSubmit={(e) => {
            e.preventDefault();
            setPage(1);
            setApplied(query.trim());
          }}
        >
          <label style={{ flex: "1 1 200px" }}>
            Search
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="SKU or product name" />
          </label>
          <button className="btn btn-secondary" type="submit">
            Search
          </button>
        </form>
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? (
        <Empty title="No stock recorded here yet.">Receive stock to start the ledger.</Empty>
      ) : null}
      {load.status === "ok" && load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Product</th>
                  <th>Facility</th>
                  <th style={{ textAlign: "right" }}>On hand</th>
                  <th style={{ textAlign: "right" }}>Reserved</th>
                  <th style={{ textAlign: "right" }}>Available</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {load.data.items.map((r) => {
                  const key = `${r.facility_id}:${r.variant_id}`;
                  const tracked = r.batches.some((b) => b.batch_id);
                  return (
                    <Fragment key={key}>
                      <tr>
                        <td>
                          <strong>{r.sku}</strong>
                          <div className="muted small">
                            {r.product_name} · {r.variant_name}
                          </div>
                        </td>
                        <td className="small">{r.facility_name}</td>
                        <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatQty(r.on_hand)}</td>
                        <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{isZero(r.reserved) ? "—" : formatQty(r.reserved)}</td>
                        <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                          <strong>{formatQty(r.available)}</strong>
                        </td>
                        <td>
                          {tracked ? (
                            <button className="btn btn-link" type="button" aria-expanded={!!open[key]} onClick={() => setOpen({ ...open, [key]: !open[key] })}>
                              {open[key] ? "Hide batches" : `${r.batches.length} batch${r.batches.length === 1 ? "" : "es"}`}
                            </button>
                          ) : null}
                        </td>
                      </tr>
                      {open[key]
                        ? r.batches.map((b) => (
                            <tr key={`${key}:${b.batch_id}`} className="small">
                              <td style={{ paddingLeft: 28 }}>
                                Batch <strong>{b.batch_number}</strong>
                                {b.expiry_date ? <span className="muted"> · expires {formatDate(b.expiry_date)}</span> : null}
                              </td>
                              <td>{b.status ? <Badge status={b.expired ? "cancelled" : b.status} label={batchBlock(b) ?? BATCH_STATUS_LABELS[b.status]} /> : null}</td>
                              <td style={{ textAlign: "right" }}>{formatQty(b.on_hand)}</td>
                              <td style={{ textAlign: "right" }}>{isZero(b.reserved) ? "—" : formatQty(b.reserved)}</td>
                              <td style={{ textAlign: "right" }}>{formatQty(b.available)}</td>
                              <td />
                            </tr>
                          ))
                        : null}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="row" style={{ marginTop: 12, alignItems: "center" }}>
            <button className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Previous
            </button>
            <span className="muted small">
              Page {load.data.meta.page} · {load.data.meta.total} lines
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

function useStockForm() {
  const variants = useVariants();
  const [variantId, setVariantId] = useState("");
  const [batchId, setBatchId] = useState("");
  const [quantity, setQuantity] = useState("");
  const [notes, setNotes] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [key] = useState(newIdempotencyKey);
  const variant = useMemo(() => variants.find((v) => v.id === variantId), [variants, variantId]);
  return { variants, variant, variantId, setVariantId, batchId, setBatchId, quantity, setQuantity, notes, setNotes, busy, setBusy, error, setError, key };
}

function ReceiveForm({ onDone, onCancel }: { onDone: (message: string) => void; onCancel: () => void }) {
  const { facilities } = useFacilities();
  const f = useStockForm();
  const [facilityId, setFacilityId] = useState("");
  const [reference, setReference] = useState("");
  const valid = facilityId && f.variant && isDecimal(f.quantity) && Number(f.quantity) > 0 && reference.trim() && (!f.variant.batch_tracked || f.batchId);

  return (
    <form
      className="card stack-sm"
      style={{ marginBottom: 16 }}
      onSubmit={async (e) => {
        e.preventDefault();
        if (!valid || !f.variant) return;
        f.setBusy(true);
        f.setError(null);
        try {
          await api("/inventory/receipts", {
            method: "POST",
            idempotencyKey: f.key,
            body: {
              facility_id: facilityId,
              variant_id: f.variant.id,
              ...(f.batchId ? { batch_id: f.batchId } : {}),
              quantity: { value: f.quantity.trim() },
              reference: reference.trim(),
              ...(f.notes.trim() ? { notes: f.notes.trim() } : {}),
            },
          });
          onDone(`Received ${f.quantity.trim()} ${f.variant.sales_unit} of ${f.variant.sku}.`);
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          f.setError(err);
        } finally {
          f.setBusy(false);
        }
      }}
    >
      <h2 className="section">Receive stock</h2>
      <p className="muted small">Posts a receipt to the ledger straight away. Batches must be registered first (Batches page).</p>
      <div className="grid">
        <FacilitySelect label="Into facility" value={facilityId} onChange={setFacilityId} facilities={facilities} />
        <VariantSelect
          value={f.variantId}
          variants={f.variants}
          onChange={(id) => {
            f.setVariantId(id);
            f.setBatchId("");
          }}
        />
        {f.variant?.batch_tracked ? <BatchSelect productId={f.variant.product_id} value={f.batchId} onChange={f.setBatchId} /> : null}
        <label>
          Quantity{f.variant ? ` (${f.variant.sales_unit})` : ""}
          <input inputMode="decimal" value={f.quantity} onChange={(e) => f.setQuantity(e.target.value)} required />
        </label>
        <label>
          Reference
          <input value={reference} maxLength={200} onChange={(e) => setReference(e.target.value)} placeholder="GRN or supplier invoice number" required />
        </label>
        <label>
          Notes <span className="muted">(optional)</span>
          <input value={f.notes} maxLength={1000} onChange={(e) => f.setNotes(e.target.value)} />
        </label>
      </div>
      {f.error ? <ErrorNotice error={f.error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={!valid || f.busy}>
          {f.busy ? "Posting…" : "Post receipt"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function TransferForm({ onDone, onCancel }: { onDone: (message: string) => void; onCancel: () => void }) {
  const { facilities } = useFacilities();
  const f = useStockForm();
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [stock, setStock] = useState<Availability | null>(null);

  useEffect(() => {
    if (!from || !f.variantId) return;
    api<Availability>("/inventory/availability", { query: { variant_id: f.variantId, facility_id: from } })
      .then(({ data }) => setStock(data))
      .catch(() => setStock(null));
  }, [from, f.variantId]);

  const source = f.variant?.batch_tracked ? stock?.batches.find((b) => b.batch_id === f.batchId) : stock?.batches[0];
  const free = source ? Number(source.on_hand.value) - Number(source.reserved.value) : null;
  const valid = from && to && from !== to && f.variant && isDecimal(f.quantity) && Number(f.quantity) > 0 && (!f.variant.batch_tracked || f.batchId);

  return (
    <form
      className="card stack-sm"
      style={{ marginBottom: 16 }}
      onSubmit={async (e) => {
        e.preventDefault();
        if (!valid || !f.variant) return;
        f.setBusy(true);
        f.setError(null);
        try {
          await api("/inventory/transfers", {
            method: "POST",
            idempotencyKey: f.key,
            body: {
              from_facility_id: from,
              to_facility_id: to,
              variant_id: f.variant.id,
              ...(f.batchId ? { batch_id: f.batchId } : {}),
              quantity: { value: f.quantity.trim() },
              ...(f.notes.trim() ? { notes: f.notes.trim() } : {}),
            },
          });
          onDone(`Moved ${f.quantity.trim()} ${f.variant.sales_unit} of ${f.variant.sku}.`);
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          f.setError(err);
        } finally {
          f.setBusy(false);
        }
      }}
    >
      <h2 className="section">Transfer between facilities</h2>
      <p className="muted small">Posts a transfer out and a transfer in together. Reserved stock cannot be moved.</p>
      <div className="grid">
        <FacilitySelect label="From" value={from} onChange={setFrom} facilities={facilities} />
        <FacilitySelect label="To" value={to} onChange={setTo} facilities={facilities.filter((x) => x.id !== from)} />
        <VariantSelect
          value={f.variantId}
          variants={f.variants}
          onChange={(id) => {
            f.setVariantId(id);
            f.setBatchId("");
          }}
        />
        {f.variant?.batch_tracked ? <BatchSelect productId={f.variant.product_id} value={f.batchId} onChange={f.setBatchId} stock={from ? stock : null} /> : null}
        <label>
          Quantity{f.variant ? ` (${f.variant.sales_unit})` : ""}
          <input inputMode="decimal" value={f.quantity} onChange={(e) => f.setQuantity(e.target.value)} required />
          {free !== null ? <span className="muted small">Free to move: {free} {f.variant?.sales_unit}</span> : null}
        </label>
        <label>
          Notes <span className="muted">(optional)</span>
          <input value={f.notes} maxLength={1000} onChange={(e) => f.setNotes(e.target.value)} />
        </label>
      </div>
      {f.error ? <ErrorNotice error={f.error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={!valid || f.busy}>
          {f.busy ? "Posting…" : "Post transfer"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
