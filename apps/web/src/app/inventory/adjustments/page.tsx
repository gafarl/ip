"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { Badge, BatchSelect, FacilitySelect, VariantSelect, useFacilities, useVariants } from "@/components/Inventory";
import { ReasonButton } from "@/components/Sales";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api, newIdempotencyKey } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { ADJUSTMENT_STATUS_LABELS, formatQty, type Adjustment, type AdjustmentStatus } from "@/lib/inventory";
import { isDecimal, type Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: Paged<Adjustment> };

const FILTERS: { label: string; statuses: AdjustmentStatus[] }[] = [
  { label: "Awaiting approval", statuses: ["pending"] },
  { label: "Decided", statuses: ["approved", "rejected", "cancelled"] },
  { label: "All", statuses: [] },
];

export default function AdjustmentsPage() {
  const { can } = useSession();
  const canRead = can("inventory.read");
  const [filter, setFilter] = useState(0);
  const [page, setPage] = useState(1);
  const [creating, setCreating] = useState(false);
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    setLoad({ status: "loading" });
    try {
      const { data } = await api<Paged<Adjustment>>("/inventory/adjustments", { query: { status: FILTERS[filter]?.statuses, page, page_size: 25 } });
      setLoad({ status: "ok", data });
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, [filter, page]);

  useEffect(() => {
    if (!canRead) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, canRead]);

  if (!canRead) return <NoAccess what="stock adjustments" />;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Stock adjustments</h1>
          <p className="muted">Count differences, damage and write-offs. Nothing moves until someone other than the requester approves.</p>
        </div>
        {can("inventory.adjustments.request") ? (
          <button className="btn btn-primary no-print" type="button" onClick={() => setCreating(!creating)}>
            Request adjustment
          </button>
        ) : null}
      </div>
      {creating ? (
        <NewAdjustment
          onDone={() => {
            setCreating(false);
            setFilter(0);
            void refresh();
          }}
          onCancel={() => setCreating(false)}
        />
      ) : null}
      <div className="segmented" role="group" aria-label="Filter adjustments" style={{ marginBottom: 12 }}>
        {FILTERS.map((f, i) => (
          <button key={f.label} type="button" aria-pressed={filter === i} onClick={() => { setPage(1); setFilter(i); }}>
            {f.label}
          </button>
        ))}
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No adjustments here." /> : null}
      {load.status === "ok" && load.data.items.length > 0 ? (
        <div className="stack">
          {load.data.items.map((a) => (
            <AdjustmentCard key={`${a.id}:${a.version}`} adjustment={a} onChange={() => void refresh()} />
          ))}
          <div className="row" style={{ alignItems: "center" }}>
            <button className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Previous
            </button>
            <span className="muted small">
              Page {load.data.meta.page} · {load.data.meta.total} adjustments
            </span>
            <button className="btn btn-secondary" disabled={!load.data.meta.has_more} onClick={() => setPage(page + 1)}>
              Next
            </button>
          </div>
        </div>
      ) : null}
    </>
  );
}

function AdjustmentCard({ adjustment: a, onChange }: { adjustment: Adjustment; onChange: () => void }) {
  const { can, state } = useSession();
  const me = state.status === "signed-in" ? state.me.employee_id : null;
  const own = me !== null && a.requested_by?.id === me;
  const [error, setError] = useState<ApiError | null>(null);

  async function act(path: string, body?: unknown) {
    setError(null);
    try {
      await api(`/inventory/adjustments/${a.id}/${path}`, { method: "POST", body, ifMatch: `"${a.version}"` });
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
          {a.adjustment_number} · {a.direction === "in" ? "Add" : "Remove"} {formatQty(a.quantity)}
        </h2>
        <Badge status={a.status} label={ADJUSTMENT_STATUS_LABELS[a.status]} />
      </div>
      <dl className="kv">
        <dt>Product</dt>
        <dd>
          {a.sku} — {a.product_name}, {a.variant_name}
          {a.batch_number ? ` · batch ${a.batch_number}` : ""}
        </dd>
        <dt>Facility</dt>
        <dd>{a.facility_name}</dd>
        <dt>Reason</dt>
        <dd style={{ whiteSpace: "pre-wrap" }}>{a.reason}</dd>
        <dt>Requested</dt>
        <dd>
          {formatDateTime(a.requested_at)} · {a.requested_by?.full_name ?? "—"}
        </dd>
        {a.decided_at ? (
          <>
            <dt>Decided</dt>
            <dd>
              {formatDateTime(a.decided_at)} · {a.decided_by?.full_name ?? "—"}
              {a.decision_note ? ` · ${a.decision_note}` : ""}
            </dd>
          </>
        ) : null}
      </dl>
      {a.status === "pending" ? (
        <div className="row no-print">
          {can("inventory.adjustments.approve") && !own ? (
            <>
              <ReasonButton label="Approve and post" prompt="Note (optional)" required={false} onConfirm={(note) => act("decide", { decision: "approve", ...(note ? { note } : {}) })} />
              <ReasonButton label="Reject" danger prompt="Why is this rejected?" onConfirm={(note) => act("decide", { decision: "reject", note })} />
            </>
          ) : null}
          {own ? (
            <>
              <span className="muted small">Your request — someone else must approve it.</span>
              <button className="btn btn-secondary" type="button" onClick={() => void act("cancel")}>
                Withdraw
              </button>
            </>
          ) : null}
        </div>
      ) : null}
      {error ? <ErrorNotice error={error} /> : null}
    </section>
  );
}

function NewAdjustment({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const { facilities } = useFacilities();
  const variants = useVariants();
  const [facilityId, setFacilityId] = useState("");
  const [variantId, setVariantId] = useState("");
  const [batchId, setBatchId] = useState("");
  const [direction, setDirection] = useState<"in" | "out">("out");
  const [quantity, setQuantity] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [key] = useState(newIdempotencyKey);
  const variant = useMemo(() => variants.find((v) => v.id === variantId), [variants, variantId]);
  const valid = facilityId && variant && isDecimal(quantity) && Number(quantity) > 0 && reason.trim() && (!variant.batch_tracked || batchId);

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
          await api("/inventory/adjustments", {
            method: "POST",
            idempotencyKey: key,
            body: {
              facility_id: facilityId,
              variant_id: variantId,
              ...(batchId ? { batch_id: batchId } : {}),
              direction,
              quantity: { value: quantity.trim() },
              reason: reason.trim(),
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
      <h2 className="section">Request a stock adjustment</h2>
      <div className="grid">
        <FacilitySelect label="Facility" value={facilityId} onChange={setFacilityId} facilities={facilities} />
        <VariantSelect value={variantId} variants={variants} onChange={(id) => { setVariantId(id); setBatchId(""); }} />
        {variant?.batch_tracked ? <BatchSelect productId={variant.product_id} value={batchId} onChange={setBatchId} /> : null}
        <label>
          Direction
          <select value={direction} onChange={(e) => setDirection(e.target.value as "in" | "out")}>
            <option value="out">Remove stock</option>
            <option value="in">Add stock</option>
          </select>
        </label>
        <label>
          Quantity{variant ? ` (${variant.sales_unit})` : ""}
          <input inputMode="decimal" value={quantity} onChange={(e) => setQuantity(e.target.value)} required />
        </label>
      </div>
      <label>
        Reason
        <textarea rows={2} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="What was found, and where" required />
      </label>
      {error ? <ErrorNotice error={error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={!valid || busy}>
          {busy ? "Sending…" : "Send for approval"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
