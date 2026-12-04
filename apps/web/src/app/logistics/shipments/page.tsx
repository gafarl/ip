"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { DBadge } from "@/components/Delivery";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import {
  ATTENTION_LABELS,
  CONFIRMATION_LABELS,
  POD_LABELS,
  TRANSPORT_LABELS,
  type Attention,
  type Shipment,
} from "@/lib/delivery";
import type { Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: Paged<Shipment> };

const STATES = [
  { label: "Open", value: "open" },
  { label: "Closed", value: "closed" },
  { label: "All", value: "all" },
] as const;

const ATTENTION: Attention[] = ["overdue", "awaiting_confirmation", "discrepancy", "pod_missing", "pod_to_verify", "claim_open", "ready_to_close"];

export default function ShipmentsPage() {
  const { can } = useSession();
  const canRead = can("logistics.shipments.read");
  const [state, setState] = useState<(typeof STATES)[number]["value"]>("open");
  const [attention, setAttention] = useState<Attention | "">("");
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [page, setPage] = useState(1);
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    setLoad({ status: "loading" });
    try {
      const { data } = await api<Paged<Shipment>>("/shipments", {
        query: { state, attention: attention ? [attention] : undefined, q: applied, page, page_size: 25 },
      });
      setLoad({ status: "ok", data });
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, [state, attention, applied, page]);

  useEffect(() => {
    if (!canRead) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, canRead]);

  if (!canRead) return <NoAccess what="shipments" />;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Shipments</h1>
          <p className="muted">
            Goods on the road and what is still needed to close each one: customer confirmation, proof of delivery and any claim.
            Register a shipment from a dispatched dispatch.
          </p>
        </div>
      </div>
      <div className="row" style={{ marginBottom: 12, alignItems: "flex-end" }}>
        <div className="segmented" role="group" aria-label="Open or closed">
          {STATES.map((s) => (
            <button key={s.value} type="button" aria-pressed={state === s.value} onClick={() => { setPage(1); setState(s.value); }}>
              {s.label}
            </button>
          ))}
        </div>
        <label style={{ flex: "0 1 220px" }}>
          Needs attention
          <select value={attention} onChange={(e) => { setPage(1); setAttention(e.target.value as Attention | ""); }}>
            <option value="">Anything</option>
            {ATTENTION.map((a) => (
              <option key={a} value={a}>
                {ATTENTION_LABELS[a]}
              </option>
            ))}
          </select>
        </label>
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
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Shipment, dispatch, order, LR or customer" />
          </label>
          <button className="btn btn-secondary" type="submit">
            Search
          </button>
        </form>
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No shipments here." /> : null}
      {load.status === "ok" && load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Shipment</th>
                  <th>Transport</th>
                  <th>Customer</th>
                  <th>POD</th>
                  <th>Needs</th>
                  <th>Expected</th>
                </tr>
              </thead>
              <tbody>
                {load.data.items.map((s) => (
                  <tr key={s.id}>
                    <td>
                      <Link className="row-link" href={`/logistics/shipments/${s.id}`}>
                        <strong>{s.shipment_number}</strong>
                      </Link>
                      <span className="muted small"> · {s.dispatch_number}</span>
                      <div className="muted small">
                        {s.organisation_name} · {s.transporter_name}
                        {s.lr_number ? ` · LR ${s.lr_number}` : ""}
                      </div>
                    </td>
                    <td>
                      <DBadge status={s.status} label={TRANSPORT_LABELS[s.status]} />
                    </td>
                    <td>
                      <DBadge status={s.confirmation_status} label={CONFIRMATION_LABELS[s.confirmation_status]} />
                    </td>
                    <td>
                      <DBadge status={s.pod_status} label={POD_LABELS[s.pod_status]} />
                    </td>
                    <td>
                      <div className="chips">
                        {s.closed_at ? <span className="badge">Closed</span> : null}
                        {s.attention.map((a) => (
                          <DBadge key={a} status={a} label={ATTENTION_LABELS[a]} />
                        ))}
                      </div>
                    </td>
                    <td className="small" style={{ whiteSpace: "nowrap" }}>
                      {s.delivered_at ? `Delivered ${formatDateTime(s.delivered_at)}` : s.expected_delivery_at ? formatDateTime(s.expected_delivery_at) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="row" style={{ marginTop: 12, alignItems: "center" }}>
            <button className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Previous
            </button>
            <span className="muted small">
              Page {load.data.meta.page} · {load.data.meta.total} shipments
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
