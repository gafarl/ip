"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";

import { FacilitySelect, useFacilities } from "@/components/Inventory";
import { ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api, newIdempotencyKey } from "@/lib/api";
import {
  batchBlock,
  dispatchBody,
  dispatchLineProblem,
  formatQty,
  isZero,
  type Availability,
  type Dispatch,
  type DraftDispatchLine,
  type Fulfilment,
} from "@/lib/inventory";
import { useSession } from "@/lib/session";

export default function NewDispatchPage() {
  return (
    <Suspense fallback={<Loading />}>
      <NewDispatch />
    </Suspense>
  );
}

function NewDispatch() {
  const orderId = useSearchParams().get("order") ?? "";
  const router = useRouter();
  const { can } = useSession();
  const canManage = can("logistics.dispatches.manage");
  const { facilities } = useFacilities();
  const [fulfilment, setFulfilment] = useState<Fulfilment | null>(null);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [facilityId, setFacilityId] = useState("");
  const [stock, setStock] = useState<Record<string, Availability>>({});
  const [lines, setLines] = useState<DraftDispatchLine[]>([]);
  const [extra, setExtra] = useState({ dispatch_date: "", invoice_reference: "", eway_bill_number: "", notes: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [key] = useState(newIdempotencyKey);

  useEffect(() => {
    if (!orderId || !canManage) return;
    api<Fulfilment>(`/sales-orders/${orderId}/fulfilment`)
      .then(({ data }) => {
        setFulfilment(data);
        setLines(data.lines.filter((l) => !isZero(l.remaining)).map((l) => ({ orderItemId: l.order_item_id, quantity: l.remaining.value, batchId: "" })));
      })
      .catch((err) => {
        if (err instanceof ApiError) setLoadError(err);
        else throw err;
      });
  }, [orderId, canManage]);

  // Single facility: choose it.
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (!facilityId && facilities.length === 1 && facilities[0]) setFacilityId(facilities[0].id);
  }, [facilities, facilityId]);

  const variantIds = useMemo(() => [...new Set(fulfilment?.lines.map((l) => l.variant_id) ?? [])], [fulfilment]);
  useEffect(() => {
    if (!facilityId || variantIds.length === 0) return;
    Promise.all(
      variantIds.map((v) => api<Availability>("/inventory/availability", { query: { variant_id: v, facility_id: facilityId } }).then(({ data }) => [v, data] as const)),
    )
      .then((pairs) => setStock(Object.fromEntries(pairs)))
      .catch(() => setStock({}));
  }, [facilityId, variantIds]);

  if (!canManage) return <NoAccess what="dispatch planning" />;
  if (!orderId) {
    return (
      <div className="notice notice-warn" role="alert">
        <strong>Choose an order first.</strong>
        <p>
          Start from <Link href="/logistics/queue">Ready to dispatch</Link> or an order page.
        </p>
      </div>
    );
  }
  if (loadError) return <ErrorNotice error={loadError} />;
  if (!fulfilment) return <Loading />;

  const byItem = new Map(fulfilment.lines.map((l) => [l.order_item_id, l]));
  const availableFor = (line: DraftDispatchLine): string | undefined => {
    const f = byItem.get(line.orderItemId);
    const s = f ? stock[f.variant_id] : undefined;
    if (!f || !s) return undefined;
    if (f.batch_tracked) return line.batchId ? (s.batches.find((b) => b.batch_id === line.batchId)?.available.value ?? "0") : undefined;
    return s.available.value;
  };
  const problems = lines.map((l) => dispatchLineProblem(l, byItem.get(l.orderItemId), facilityId ? availableFor(l) : undefined));
  const anyQty = lines.some((l) => l.quantity.trim());
  const valid = facilityId && anyQty && problems.every((p) => p === null);
  const update = (i: number, patch: Partial<DraftDispatchLine>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));

  return (
    <>
      <div className="page-header">
        <div>
          <p className="small">
            <Link href="/logistics/queue">Ready to dispatch</Link>
          </p>
          <h1>Plan a dispatch</h1>
          <p className="muted">
            <Link href={`/sales/orders/${fulfilment.order_id}`}>{fulfilment.order_number}</Link> · {fulfilment.organisation_name}
          </p>
        </div>
      </div>
      {!fulfilment.dispatchable ? (
        <div className="notice notice-warn" role="alert">
          <strong>This order cannot be dispatched now.</strong>
          <p>Only confirmed or part-fulfilled orders can be dispatched. Orders on hold must be released first.</p>
        </div>
      ) : null}
      <form
        className="stack"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!valid) return;
          setBusy(true);
          setError(null);
          try {
            const { data } = await api<Dispatch>("/dispatches", { method: "POST", idempotencyKey: key, body: dispatchBody(fulfilment.order_id, facilityId, lines, extra) });
            router.push(`/logistics/dispatches/${data.id}`);
          } catch (err) {
            if (!(err instanceof ApiError)) throw err;
            setError(err);
            setBusy(false);
          }
        }}
      >
        <section className="card stack-sm">
          <div className="grid">
            <FacilitySelect label="Dispatch from" value={facilityId} onChange={setFacilityId} facilities={facilities} />
            <label>
              Dispatch date <span className="muted">(optional)</span>
              <input type="date" value={extra.dispatch_date} onChange={(e) => setExtra({ ...extra, dispatch_date: e.target.value })} />
            </label>
            <label>
              Tally invoice reference <span className="muted">(optional)</span>
              <input value={extra.invoice_reference} maxLength={60} onChange={(e) => setExtra({ ...extra, invoice_reference: e.target.value })} />
            </label>
            <label>
              E-way bill number <span className="muted">(optional)</span>
              <input value={extra.eway_bill_number} maxLength={60} onChange={(e) => setExtra({ ...extra, eway_bill_number: e.target.value })} />
            </label>
          </div>
          <label>
            Notes <span className="muted">(optional)</span>
            <textarea rows={2} maxLength={1000} value={extra.notes} onChange={(e) => setExtra({ ...extra, notes: e.target.value })} />
          </label>
        </section>
        <section className="card">
          <h2 className="section">Lines</h2>
          <p className="muted small">Leave a quantity blank to keep that line for a later dispatch. Only released, unexpired batches are offered.</p>
          {lines.length === 0 ? <p className="muted">Every line is already planned or dispatched.</p> : null}
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Item</th>
                  <th style={{ textAlign: "right" }}>Left to dispatch</th>
                  <th>Batch</th>
                  <th>Quantity</th>
                </tr>
              </thead>
              <tbody>
                {lines.map((line, i) => {
                  const f = byItem.get(line.orderItemId);
                  if (!f) return null;
                  const s = stock[f.variant_id];
                  return (
                    <tr key={line.orderItemId}>
                      <td>
                        <strong>{f.sku}</strong>
                        <div className="muted small">{f.description}</div>
                      </td>
                      <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatQty(f.remaining)}</td>
                      <td style={{ minWidth: 200 }}>
                        {f.batch_tracked ? (
                          <select aria-label={`Batch for ${f.sku}`} value={line.batchId} onChange={(e) => update(i, { batchId: e.target.value })} disabled={!facilityId}>
                            <option value="">{facilityId ? "Choose a batch" : "Choose a facility first"}</option>
                            {(s?.batches ?? [])
                              .filter((b) => b.batch_id && !batchBlock(b) && !isZero(b.available))
                              .map((b) => (
                                <option key={b.batch_id} value={b.batch_id}>
                                  {b.batch_number}
                                  {b.expiry_date ? ` · exp ${b.expiry_date}` : ""} · {formatQty(b.available)} available
                                </option>
                              ))}
                          </select>
                        ) : (
                          <span className="muted small">{s ? `${formatQty(s.available)} available` : "Not batch-tracked"}</span>
                        )}
                      </td>
                      <td style={{ minWidth: 140 }}>
                        <input aria-label={`Quantity for ${f.sku}`} inputMode="decimal" value={line.quantity} onChange={(e) => update(i, { quantity: e.target.value })} aria-invalid={!!problems[i]} />
                        {problems[i] ? (
                          <div className="small" style={{ color: "var(--danger, #b42318)" }}>
                            {problems[i]}
                          </div>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
        {error ? <ErrorNotice error={error} /> : null}
        <div className="row">
          <button className="btn btn-primary" type="submit" disabled={!valid || busy || !fulfilment.dispatchable}>
            {busy ? "Reserving…" : "Plan dispatch and reserve stock"}
          </button>
          <Link className="btn btn-secondary" href={`/sales/orders/${fulfilment.order_id}`}>
            Cancel
          </Link>
        </div>
      </form>
    </>
  );
}
